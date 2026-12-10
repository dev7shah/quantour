"""Official Reserve Bank of India (RBI) acquisition provider for Part 3.

Supports verified official sources without CAPTCHA circumvention:
- ReferenceRateArchive.aspx + HBS Table 223 + WSS 5T (FBIL/RBI daily FX reference rates)
- HBS Table 40 + WSS 5T + Annualpolicy.aspx (Monetary Policy effective rates & MPC events/PDFs)
- BS_PressReleaseDisplay.aspx Money Market Operations + HBS 225/174/175 + WSS 1T/5T (Liquidity & Money Markets)
- HBS 177/178/218/219/220 + WSS 5T (SGL secondary yields, FBIL 10Y par yield, and primary auction cutoffs)
- HBS 165/167/215 + WSS 2T/4T/5T/6T/7T (SCB Banking System Aggregates, M0/M3, FX Reserves)
- Data_Sectoral_Deployment.aspx (SIBC*.xlsx) + HBS 168/169 (Sectoral Deployment of Bank Credit)
- HBS 158/159/162/163/191 (Secondary macro indicators: Real GDP, IIP, WPI, CPI, Trade)
- Authorized manual CSV/JSON/XLSX import (including user-supplied FBIL exports)
"""

from __future__ import annotations

import calendar
import csv
from datetime import UTC, date, datetime, timedelta
import io
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup
import httpx

from quantour.regulatory.models import (
    MonetaryPolicyEventRecord,
    RegulatoryDocumentRecord,
    RegulatoryFetchResult,
    RegulatoryObservationRecord,
    RegulatoryProviderHealth,
)
from quantour.regulatory.providers.base import (
    DEFAULT_REG_UA,
    RegulatoryProviderError,
    assert_allowed_regulatory_url,
    compute_sha256,
    excel_serial_to_date,
    fetch_verified_bytes,
    make_stable_reg_id,
    parse_date_flexible,
    parse_float_clean,
    read_xlsx_sheets,
    to_period_id,
)
from quantour.ops.paths import default_regulatory_cache_dir
from quantour.regulatory.registry import RegulatoryRegistry, get_regulatory_registry

RBI_BASE = "https://www.rbi.org.in"
RBI_SCRIPTS = "https://www.rbi.org.in/Scripts"
RBI_FX_ARCHIVE_URL = f"{RBI_SCRIPTS}/ReferenceRateArchive.aspx"
RBI_HBS_URL = f"{RBI_SCRIPTS}/AnnualPublications.aspx?head=Handbook+of+Statistics+on+Indian+Economy"
RBI_WSS_SECTION_URL = f"{RBI_SCRIPTS}/WSSViewDetail.aspx?TYPE=Section&PARAM1={{section}}"
RBI_ANNUAL_POLICY_URL = f"{RBI_SCRIPTS}/Annualpolicy.aspx"
RBI_PR_LIST_URL = f"{RBI_SCRIPTS}/BS_PressReleaseDisplay.aspx"
RBI_PR_DETAIL_URL = f"{RBI_SCRIPTS}/BS_PressReleaseDisplay.aspx?prid={{prid}}"
RBI_SIBC_URL = f"{RBI_SCRIPTS}/Data_Sectoral_Deployment.aspx"

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_RBI_CACHE_DIR = default_regulatory_cache_dir() / "rbi"

_FY_MONTH_NUM = {
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
}


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _fy_month_to_date(fy_label: str, month_label: str) -> date | None:
    m_fy = re.search(r"(\d{4})\s*[-–]\s*(\d{2,4})", str(fy_label or ""))
    if not m_fy:
        return None
    start_year = int(m_fy.group(1))
    m_key = re.sub(r"[^a-z]", "", str(month_label or "").lower())
    month_num = _FY_MONTH_NUM.get(m_key)
    if month_num is None:
        return None
    cal_year = start_year if month_num >= 4 else start_year + 1
    return _month_end(cal_year, month_num)


def _fy_quarter_to_date(fy_label: str, q_label: str) -> date | None:
    m_fy = re.search(r"(\d{4})\s*[-–]\s*(\d{2,4})", str(fy_label or ""))
    if not m_fy:
        return None
    start_year = int(m_fy.group(1))
    q_up = str(q_label or "").strip().upper()
    if q_up == "Q1":
        return date(start_year, 6, 30)
    if q_up == "Q2":
        return date(start_year, 9, 30)
    if q_up == "Q3":
        return date(start_year, 12, 31)
    if q_up == "Q4":
        return date(start_year + 1, 3, 31)
    return None


def _clean_text(raw: str) -> str:
    return " ".join(str(raw or "").replace("\xa0", " ").split())


def _extract_hidden_asp_inputs(html: str) -> dict[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    data: dict[str, str] = {}
    for inp in soup.find_all("input"):
        name = inp.get("name")
        if name:
            itype = (inp.get("type") or "").lower()
            if itype in {"hidden", "text"}:
                data[name] = inp.get("value") or ""
    return data


def _parse_fx_archive_table(html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    rows_out: list[dict[str, Any]] = []
    for table in soup.find_all("table"):
        trs = table.find_all("tr")
        if len(trs) < 2:
            continue
        headers = [_clean_text(td.get_text(" ", strip=True)).lower() for td in trs[0].find_all(["th", "td"])]
        if not any("date" in h for h in headers) or not any("usd" in h or "dollar" in h for h in headers):
            continue
        col_map: dict[str, int] = {}
        for idx, h in enumerate(headers):
            if "date" in h and "date" not in col_map:
                col_map["date"] = idx
            elif "usd" in h or "dollar" in h:
                col_map["USD"] = idx
            elif "gbp" in h or "pound" in h:
                col_map["GBP"] = idx
            elif "eur" in h or "euro" in h:
                col_map["EUR"] = idx
            elif "jpy" in h or "yen" in h:
                col_map["JPY"] = idx
            elif "aed" in h or "dirham" in h:
                col_map["AED"] = idx
        if "date" not in col_map:
            continue
        for tr in trs[1:]:
            cells = [_clean_text(td.get_text(" ", strip=True)) for td in tr.find_all(["th", "td"])]
            if len(cells) <= col_map["date"]:
                continue
            d = parse_date_flexible(cells[col_map["date"]])
            if d is None:
                continue
            rec: dict[str, Any] = {"date": d}
            for ccy in ("USD", "GBP", "EUR", "JPY", "AED"):
                idx = col_map.get(ccy)
                if idx is not None and idx < len(cells):
                    val = parse_float_clean(cells[idx])
                    if val is not None:
                        rec[ccy] = val
            if len(rec) > 1:
                rows_out.append(rec)
    return rows_out


def _parse_xlsx_date_cell(raw: str) -> date | None:
    s = _clean_text(raw)
    if not s or s.lower().startswith("note") or s.lower().startswith("source"):
        return None
    if re.fullmatch(r"\d{5}(?:\.\d+)?", s):
        return excel_serial_to_date(s)
    # Handles "18.Oct,2024", "31.Mar,2026", "Jul 25, 2025", "Nov. 15, 2026"
    norm = s.replace(",", " ").replace(".", " ")
    return parse_date_flexible(norm)


def _extract_rbi_pr_date(html: str) -> date | None:
    """Extract the official release date printed on an RBI Press Release detail HTML page."""
    m = re.search(r"Date\s*[:\-]\s*([A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})", html, re.IGNORECASE)
    if m:
        parsed = parse_date_flexible(m.group(1))
        if parsed is not None:
            return parsed
    text = _clean_text(BeautifulSoup(html, "html.parser").get_text(" ", strip=True))
    m2 = re.search(r"\bDate\s*[:\-]\s*([A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})", text, re.IGNORECASE)
    return parse_date_flexible(m2.group(1)) if m2 else None


def _extract_rbi_url_date(url: str) -> date | None:
    """Extract release/compilation dates encoded in RBI HBS (HBIE<DDMMYYYY>) or SIBC (<DDMMYY[YY]>) filenames."""
    stem = Path(url.split("?", 1)[0]).stem
    m_hb = re.search(r"HBIE(\d{2})(\d{2})(20\d{2})", stem, re.IGNORECASE)
    if m_hb:
        dd, mm, yyyy = int(m_hb.group(1)), int(m_hb.group(2)), int(m_hb.group(3))
        try:
            return date(yyyy, mm, dd)
        except ValueError:
            pass
    m8 = re.search(r"(\d{2})(\d{2})(20\d{2})(?:[A-Za-z]+(?:_S?\d+)?|_S?\d+)?$", stem, re.IGNORECASE)
    if m8:
        dd, mm, yyyy = int(m8.group(1)), int(m8.group(2)), int(m8.group(3))
        try:
            return date(yyyy, mm, dd)
        except ValueError:
            pass
    m6 = re.search(r"(\d{2})(\d{2})(\d{2})[A-Za-z]*$", stem)
    if m6:
        dd, mm, yy = int(m6.group(1)), int(m6.group(2)), int(m6.group(3))
        try:
            return date(2000 + yy, mm, dd)
        except ValueError:
            pass
    return None


def _match_sectoral_series(label: str) -> str | None:
    """Map SIBC / HBS 168 / HBS 169 hierarchy labels strictly without collapsing parent and child rows."""
    txt = _clean_text(label).lower()
    if not txt:
        return None
    # Priority sector memo section 5 in HBS 168 repeats housing/education/agri -> skip section 5 rows!
    if re.match(r"^5(?:\.\d+)?\b", txt):
        return None
    if txt.startswith("i. bank credit") or txt == "bank credit" or "gross bank credit" in txt:
        return "sectoral_gross_bank_credit"
    if "non-food credit" in txt or "non food credit" in txt:
        return "sectoral_non_food_credit"
    if re.match(r"^1\.?\s+agriculture", txt):
        return "sectoral_agriculture"
    if re.match(r"^2\.?\s+industry\b", txt) or txt == "2. industry":
        return "sectoral_industry"
    if "2.1" in txt and "micro" in txt:
        return "sectoral_industry_micro_small"
    if re.match(r"^2\.2\.?\s+medium\b", txt):
        return "sectoral_industry_medium"
    if re.match(r"^2\.3\.?\s+large\b", txt):
        return "sectoral_industry_large"
    if "2.4" in txt and "textiles" in txt:
        return "sectoral_industry_textiles"
    if "2.9" in txt and "chemicals" in txt:
        return "sectoral_industry_chemicals"
    if "2.13" in txt and "basic metal" in txt:
        return "sectoral_industry_metals"
    if "2.14" in txt and "engineering" in txt:
        return "sectoral_industry_engineering"
    if "2.17" in txt and "construction" in txt:
        return "sectoral_industry_construction"
    if "2.18" in txt and "infrastructure" in txt and not txt.startswith("2.18."):
        return "sectoral_industry_infrastructure"
    if "2.18.1" in txt and "power" in txt:
        return "sectoral_industry_power"
    if "2.18.2" in txt and "telecom" in txt:
        return "sectoral_industry_telecom"
    if "2.18.3" in txt and "roads" in txt:
        return "sectoral_industry_roads"
    if re.match(r"^3\.?\s+services\b", txt):
        return "sectoral_services"
    if re.match(r"^3\.1\.?\s+transport", txt):
        return "sectoral_services_transport"
    if re.match(r"^3\.7\.?\s+trade\b", txt):
        return "sectoral_services_trade"
    if re.match(r"^3\.8\.?\s+commercial real estate", txt):
        return "sectoral_services_cre"
    if re.match(r"^3\.9\.?\s+non-banking financial", txt):
        return "sectoral_services_nbfc"
    if re.match(r"^4\.?\s+personal loans\b", txt):
        return "sectoral_personal_loans"
    if re.match(r"^4\.1\.?\s+consumer durables", txt):
        return "sectoral_personal_durables"
    if re.match(r"^4\.2\.?\s+housing", txt):
        return "sectoral_personal_housing"
    if re.match(r"^4\.5\.?\s+credit card", txt):
        return "sectoral_personal_credit_cards"
    if re.match(r"^4\.6\.?\s+education", txt):
        return "sectoral_personal_education"
    if re.match(r"^4\.7\.?\s+vehicle", txt):
        return "sectoral_personal_vehicle"
    if re.match(r"^4\.8\.?\s+loan against gold", txt):
        return "sectoral_personal_gold"
    return None


class RbiRegulatoryProvider:
    """Official Reserve Bank of India regulatory & macro dataset acquisition engine."""

    def __init__(
        self,
        registry: RegulatoryRegistry | None = None,
        *,
        cache_dir: Path | str | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.registry = registry or get_regulatory_registry()
        self.cache_dir = Path(cache_dir) if cache_dir else DEFAULT_RBI_CACHE_DIR
        self._external_client = client
        self._hbs_links_cache: dict[str, str] | None = None
        self._wss_links_cache: dict[str, list[tuple[str, str]]] = {}

    def _client(self, *, timeout: float = 45.0) -> httpx.Client:
        if self._external_client is not None:
            return self._external_client
        return httpx.Client(
            headers={"User-Agent": DEFAULT_REG_UA, "Referer": f"{RBI_BASE}/"},
            timeout=timeout,
            follow_redirects=True,
        )

    def _cached_download(
        self,
        client: httpx.Client,
        url: str,
        *,
        cache_name: str,
        referer: str = f"{RBI_BASE}/",
    ) -> tuple[bytes, str]:
        assert_allowed_regulatory_url(url)
        target = self.cache_dir / cache_name
        if target.is_file() and target.stat().st_size > 128:
            raw = target.read_bytes()
            return raw, compute_sha256(raw)
        raw = fetch_verified_bytes(client, url, referer=referer)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        return raw, compute_sha256(raw)

    def _make_obs(
        self,
        series_id: str,
        obs_date: date,
        original_value: float,
        *,
        source_url: str,
        source_provider: str | None = None,
        reporting_scope: str | None = None,
        publication_date: date | None = None,
        table_reference: str | None = None,
        methodology_version: str | None = None,
        revision_status: str = "original",
        checksum_sha256: str | None = None,
        source_document_id: str | None = None,
        source_institution: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> RegulatoryObservationRecord:
        spec = self.registry.require(series_id)
        scope = reporting_scope or spec.reporting_scope
        meth = methodology_version or spec.methodology_version
        canonical_val = round(float(original_value) * float(spec.unit_scale), 6)
        obs_id = make_stable_reg_id("regobs", series_id, obs_date.isoformat(), "", scope)
        return RegulatoryObservationRecord(
            observation_id=obs_id,
            series_id=series_id,
            category=spec.category,
            observation_date=obs_date,
            period_id=to_period_id(obs_date, spec.observation_frequency),
            observation_frequency=spec.observation_frequency,
            entity_scope="system",
            operator_id=None,
            geography_id="IN",
            access_technology=None,
            reporting_scope=scope,
            original_value=float(original_value),
            canonical_value=canonical_val,
            original_unit=spec.original_unit,
            canonical_unit=spec.canonical_unit,
            scaling_factor=float(spec.unit_scale),
            sign_convention=spec.sign_convention,
            publication_date=publication_date or obs_date,
            source_institution=source_institution or spec.institution,
            source_provider=source_provider or spec.provider_id,
            source_url=source_url,
            source_document_id=source_document_id,
            table_reference=table_reference,
            methodology_version=meth,
            revision_status=revision_status,  # type: ignore[arg-type]
            checksum_sha256=checksum_sha256,
            metadata=metadata or {},
        )

    def _discover_hbs_links(self, client: httpx.Client) -> dict[str, str]:
        if self._hbs_links_cache is not None:
            return self._hbs_links_cache
        raw = fetch_verified_bytes(client, RBI_HBS_URL, referer=f"{RBI_BASE}/")
        soup = BeautifulSoup(raw.decode("utf-8", errors="replace"), "html.parser")
        links: dict[str, str] = {}
        for a in soup.find_all("a", href=True):
            href = urljoin(RBI_BASE, a["href"].strip())
            if ".XLSX" in href.upper() and "T_" in href.upper():
                code = href.rsplit("/", 1)[-1].split("T_", 1)[0]
                if code not in links:
                    links[code] = href
        self._hbs_links_cache = links
        return links

    def _discover_wss_links(self, client: httpx.Client, section_param: str, *, limit: int = 120) -> list[tuple[date | None, str]]:
        if section_param in self._wss_links_cache:
            raw_list = self._wss_links_cache[section_param]
        else:
            url = RBI_WSS_SECTION_URL.format(section=section_param)
            raw = fetch_verified_bytes(client, url, referer=f"{RBI_BASE}/")
            soup = BeautifulSoup(raw.decode("utf-8", errors="replace"), "html.parser")
            items: list[tuple[str, str]] = []
            seen: set[str] = set()
            for a in soup.find_all("a", href=True):
                href = urljoin(RBI_BASE, a["href"].strip())
                if ".XLSX" in href.upper() and href not in seen:
                    seen.add(href)
                    m_dt = re.search(r"_(\d{8})", href)
                    dt_str = m_dt.group(1) if m_dt else ""
                    items.append((dt_str, href))
            self._wss_links_cache[section_param] = items
            raw_list = items
        out: list[tuple[date | None, str]] = []
        for dt_str, href in raw_list[:limit]:
            pub_d = None
            if len(dt_str) == 8:
                try:
                    pub_d = datetime.strptime(dt_str, "%d%m%Y").date()
                except ValueError:
                    pub_d = None
            out.append((pub_d, href))
        return out

    # ------------------------------------------------------------------
    # 1. Foreign Exchange Official Reference Rates
    # ------------------------------------------------------------------
    def fetch_fx(
        self,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
        include_hbs_223: bool = True,
    ) -> RegulatoryFetchResult:
        res = RegulatoryFetchResult(provider_id="rbi_fx", category="fx")
        end_d = end_date or date.today()
        start_d = start_date or (end_d - timedelta(days=365 * 5))
        own = self._external_client is None
        client = self._client(timeout=45.0)
        try:
            # 1a. HBS Table 223 Daily Exchange Rate (multi-panel workbook)
            if include_hbs_223:
                try:
                    hbs = self._discover_hbs_links(client)
                    if "223" in hbs:
                        url223 = hbs["223"]
                        raw, sha = self._cached_download(client, url223, cache_name=url223.rsplit("/", 1)[-1])
                        res.requests_made += 1
                        sheets = read_xlsx_sheets(raw)
                        ccy_map = {1: "fx_usd_inr_ref", 2: "fx_gbp_inr_ref", 3: "fx_eur_inr_ref", 4: "fx_jpy_inr_ref"}
                        for _, rows in sheets.items():
                            for row in rows:
                                for base_col in (1, 6):
                                    if len(row) <= base_col + 4:
                                        continue
                                    d = _parse_xlsx_date_cell(row[base_col])
                                    if d is None:
                                        continue
                                    for offset, sid in ccy_map.items():
                                        val = parse_float_clean(row[base_col + offset])
                                        if val is not None:
                                            res.observations.append(
                                                self._make_obs(
                                                    sid,
                                                    d,
                                                    val,
                                                    source_url=url223,
                                                    publication_date=d,
                                                    table_reference="RBI HBS Table 223",
                                                    checksum_sha256=sha,
                                                )
                                            )
                        res.mark_succeeded("hbs_223_daily_fx")
                except Exception as exc:
                    res.mark_failed("hbs_223_daily_fx", str(exc))
                    res.warnings.append(f"HBS 223 FX unavailable: {exc}")

            # 1b. RBI ReferenceRateArchive.aspx ASP.NET full-range query (authoritative 2022-present history)
            try:
                page_raw = fetch_verified_bytes(client, RBI_FX_ARCHIVE_URL, referer=f"{RBI_BASE}/")
                res.requests_made += 1
                hidden = _extract_hidden_asp_inputs(page_raw.decode("utf-8", errors="replace"))
                payload = {
                    **hidden,
                    "txtFromDate": start_d.strftime("%d/%m/%Y"),
                    "txtToDate": end_d.strftime("%d/%m/%Y"),
                    "chkAll": "on",
                    "chkUSD": "on",
                    "chkGBP": "on",
                    "chkEURO": "on",
                    "chkYEN": "on",
                    "chkAED": "on",
                    "btnSubmit": " GO ",
                }
                post_resp = client.post(
                    RBI_FX_ARCHIVE_URL,
                    data=payload,
                    headers={"User-Agent": DEFAULT_REG_UA, "Referer": RBI_FX_ARCHIVE_URL},
                )
                res.requests_made += 1
                post_resp.raise_for_status()
                html = post_resp.text
                sha_chunk = compute_sha256(post_resp.content)
                rows = _parse_fx_archive_table(html)
                parsed_count = 0
                for item in rows:
                    d = item["date"]
                    for key, sid in (
                        ("USD", "fx_usd_inr_ref"),
                        ("EUR", "fx_eur_inr_ref"),
                        ("GBP", "fx_gbp_inr_ref"),
                        ("JPY", "fx_jpy_inr_ref"),
                        ("AED", "fx_aed_inr_ref"),
                    ):
                        if key in item:
                            parsed_count += 1
                            res.observations.append(
                                self._make_obs(
                                    sid,
                                    d,
                                    float(item[key]),
                                    source_url=RBI_FX_ARCHIVE_URL,
                                    publication_date=d,
                                    table_reference="RBI ReferenceRateArchive (FBIL Reference Rate)",
                                    checksum_sha256=sha_chunk,
                                    metadata={"official_source": "FBIL via RBI ReferenceRateArchive"},
                                )
                            )
                if parsed_count > 0:
                    res.mark_succeeded("rbi_reference_rate_archive")
                else:
                    res.warnings.append("RBI ReferenceRateArchive returned 0 rows for requested range.")
            except Exception as exc:
                res.mark_failed("rbi_reference_rate_archive", str(exc))
                res.warnings.append(f"RBI ReferenceRateArchive failed: {exc}")
        finally:
            if own:
                client.close()
        return res

    # ------------------------------------------------------------------
    # 2. Monetary Policy Rates, Policy Events & MPC Documents
    # ------------------------------------------------------------------
    def fetch_monetary_policy(self, *, max_mpc_docs: int = 18) -> RegulatoryFetchResult:
        res = RegulatoryFetchResult(provider_id="rbi_policy", category="monetary_policy")
        own = self._external_client is None
        client = self._client(timeout=60.0)
        try:
            # 2a. HBS Table 40 (Major Monetary Policy Rates 2008-Jul 2026, Sheet 1 & Sheet 2)
            try:
                hbs = self._discover_hbs_links(client)
                if "40" in hbs:
                    url40 = hbs["40"]
                    raw40, sha40 = self._cached_download(client, url40, cache_name=url40.rsplit("/", 1)[-1])
                    res.requests_made += 1
                    sheets = read_xlsx_sheets(raw40)
                    col_to_series = {
                        2: "bank_rate",
                        3: "policy_repo_rate",
                        4: "reverse_repo_rate",
                        5: "sdf_rate",
                        6: "msf_rate",
                        7: "crr_ratio",
                        8: "slr_ratio",
                    }
                    prev_vals: dict[str, float] = {}
                    rows_parsed: list[tuple[date, dict[str, float]]] = []
                    for _, rows in sheets.items():
                        for row in rows:
                            if len(row) < 3:
                                continue
                            d = _parse_xlsx_date_cell(row[1])
                            if d is None:
                                continue
                            vals: dict[str, float] = {}
                            for cidx, sid in col_to_series.items():
                                if cidx < len(row):
                                    v = parse_float_clean(row[cidx])
                                    if v is not None:
                                        vals[sid] = v
                            if vals:
                                rows_parsed.append((d, vals))
                    rows_parsed.sort(key=lambda x: x[0])
                    for d, vals in rows_parsed:
                        for sid, v in vals.items():
                            res.observations.append(
                                self._make_obs(
                                    sid,
                                    d,
                                    v,
                                    source_url=url40,
                                    publication_date=d,
                                    table_reference="RBI HBS Table 40 (Effective Date)",
                                    checksum_sha256=sha40,
                                    metadata={"effective_date": d.isoformat()},
                                )
                            )
                            prev_v = prev_vals.get(sid)
                            if sid == "policy_repo_rate":
                                chg_bps = round((v - prev_v) * 100.0, 2) if prev_v is not None else None
                                res.policy_events.append(
                                    MonetaryPolicyEventRecord(
                                        event_id=make_stable_reg_id("mpcevt", sid, d.isoformat(), str(v)),
                                        event_type="policy_rate_change",
                                        policy_instrument="Policy Repo Rate",
                                        announcement_date=d,
                                        effective_date=d,
                                        previous_rate=prev_v,
                                        new_rate=v,
                                        change_bps=chg_bps,
                                        confirmation_status="completed",
                                        title=f"Policy Repo Rate effective {d.isoformat()}: {v:.2f}%",
                                        summary=(
                                            f"Effective {d.isoformat()}, Policy Repo Rate changed from "
                                            f"{prev_v:.2f}% to {v:.2f}% ({chg_bps:+.0f} bps)."
                                            if chg_bps is not None
                                            else f"Effective {d.isoformat()}, Policy Repo Rate recorded at {v:.2f}%."
                                        ),
                                        source_url=url40,
                                        checksum_sha256=sha40,
                                    )
                                )
                            prev_vals[sid] = v
                    res.mark_succeeded("hbs_40_policy_rates")
            except Exception as exc:
                res.mark_failed("hbs_40_policy_rates", str(exc))
                res.warnings.append(f"HBS 40 monetary policy failed: {exc}")

            # 2b. Latest WSS 5T weekly policy rates (extends beyond HBS publication cutoff)
            try:
                wss5 = self._discover_wss_links(client, "4", limit=26)
                res.requests_made += 1
                self._extract_wss_5t_policy(client, wss5, res)
                res.mark_succeeded("wss_5t_policy_rates")
            except Exception as exc:
                res.mark_failed("wss_5t_policy_rates", str(exc))
                res.warnings.append(f"WSS 5T policy rates failed: {exc}")

            # 2c. Annualpolicy.aspx MPC resolutions, Governor statements & minutes
            try:
                ap_raw = fetch_verified_bytes(client, RBI_ANNUAL_POLICY_URL, referer=f"{RBI_BASE}/")
                res.requests_made += 1
                soup = BeautifulSoup(ap_raw.decode("utf-8", errors="replace"), "html.parser")
                seen_urls: set[str] = set()
                doc_count = 0
                cur_date: date | None = None
                for el in soup.find_all(["h2", "h3", "tr", "li", "p", "a"]):
                    txt = _clean_text(el.get_text(" ", strip=True))
                    maybe_d = parse_date_flexible(txt[:25])
                    if maybe_d and 2016 <= maybe_d.year <= 2030:
                        cur_date = maybe_d
                    if el.name != "a" or not el.get("href"):
                        continue
                    href = urljoin(RBI_BASE, el["href"].strip())
                    if href in seen_urls or ("prid=" not in href.lower() and ".pdf" not in href.lower()):
                        continue
                    low = txt.lower()
                    if not any(
                        k in low
                        for k in (
                            "monetary policy committee",
                            "resolution of the mpc",
                            "governor",
                            "minutes of the monetary policy",
                            "bi-monthly monetary policy",
                            "monetary policy statement",
                        )
                    ):
                        continue
                    seen_urls.add(href)
                    d_pub = cur_date or date.today()
                    if "minutes" in low:
                        etype = "mpc_minutes"
                    elif "governor" in low:
                        etype = "governor_statement"
                    else:
                        etype = "mpc_resolution"
                    doc_id = make_stable_reg_id("regdoc", "rbi_policy", href)
                    evt_id = make_stable_reg_id("mpcevt", etype, href)
                    res.policy_events.append(
                        MonetaryPolicyEventRecord(
                            event_id=evt_id,
                            event_type=etype,  # type: ignore[arg-type]
                            policy_instrument="MPC",
                            announcement_date=d_pub,
                            effective_date=d_pub,
                            confirmation_status="completed",
                            title=txt[:220],
                            summary=txt[:400],
                            source_url=href,
                            pdf_url=href if ".pdf" in href.lower() else None,
                            document_id=doc_id,
                        )
                    )
                    res.documents.append(
                        RegulatoryDocumentRecord(
                            document_id=doc_id,
                            provider="rbi_policy",
                            institution="Reserve Bank of India",
                            category="monetary_policy",
                            document_type=etype,
                            title=txt[:220],
                            period_id=to_period_id(d_pub, "monthly"),
                            publication_date=d_pub,
                            source_url=href,
                            lifecycle_status="discovered",
                        )
                    )
                    doc_count += 1
                    if doc_count >= max_mpc_docs:
                        break
                res.mark_succeeded("rbi_annual_policy_mpc")
            except Exception as exc:
                res.mark_failed("rbi_annual_policy_mpc", str(exc))
                res.warnings.append(f"Annualpolicy.aspx MPC discovery failed: {exc}")
        finally:
            if own:
                client.close()
        return res

    def _extract_wss_5t_policy(
        self,
        client: httpx.Client,
        wss5_links: list[tuple[date | None, str]],
        res: RegulatoryFetchResult,
    ) -> None:
        label_map = {
            "policy repo rate": "policy_repo_rate",
            "fixed reverse repo rate": "reverse_repo_rate",
            "standing deposit facility": "sdf_rate",
            "marginal standing facility": "msf_rate",
            "bank rate": "bank_rate",
            "cash reserve ratio": "crr_ratio",
            "statutory liquidity ratio": "slr_ratio",
            "call money rate": "wacr_call_rate",
            "91-day treasury bill": "tbill_91d_yield",
            "182-day treasury bill": "tbill_182d_yield",
            "364-day treasury bill": "tbill_364d_yield",
            "10-year g-sec par yield": "gsec_10y_par_yield",
            "us $": "fx_usd_inr_ref",
        }
        for pub_d, href in wss5_links:
            raw, sha = self._cached_download(client, href, cache_name=href.rsplit("/", 1)[-1])
            res.requests_made += 1
            sheets = read_xlsx_sheets(raw)
            for _, rows in sheets.items():
                # Find row containing week-ended date header ("Week Ended")
                week_dates: list[tuple[int, date]] = []
                for idx, row in enumerate(rows[:20]):
                    joined = " ".join(_clean_text(c).lower() for c in row)
                    if "week ended" in joined:
                        # Scan next rows for years & month+day columns
                        yr_row = rows[idx]
                        dt_row = rows[idx + 1] if idx + 1 < len(rows) else []
                        current_year: int | None = None
                        for cidx in range(2, max(len(yr_row), len(dt_row))):
                            y_txt = _clean_text(yr_row[cidx]) if cidx < len(yr_row) else ""
                            if re.fullmatch(r"20\d{2}", y_txt):
                                current_year = int(y_txt)
                            d_txt = _clean_text(dt_row[cidx]) if cidx < len(dt_row) else ""
                            if current_year and d_txt:
                                parsed_d = parse_date_flexible(f"{d_txt} {current_year}")
                                if parsed_d:
                                    week_dates.append((cidx, parsed_d))
                        break
                if not week_dates:
                    continue
                for row in rows:
                    label = _clean_text(row[1] if len(row) > 1 else "").lower()
                    if not label:
                        continue
                    matched_sid = next((sid for key, sid in label_map.items() if key in label), None)
                    if matched_sid is None:
                        continue
                    scope_override = None
                    if matched_sid.startswith("tbill_"):
                        scope_override = "primary_auction_cutoff"
                    elif matched_sid == "fx_usd_inr_ref":
                        scope_override = "wss_friday_spot"
                    for cidx, obs_d in week_dates:
                        if cidx >= len(row):
                            continue
                        val = parse_float_clean(row[cidx])
                        if val is not None:
                            res.observations.append(
                                self._make_obs(
                                    matched_sid,
                                    obs_d,
                                    val,
                                    source_url=href,
                                    source_provider="rbi_wss",
                                    reporting_scope=scope_override,
                                    publication_date=pub_d or obs_d,
                                    table_reference="RBI WSS Table 5 (Ratios & Rates)",
                                    checksum_sha256=sha,
                                )
                            )

    # ------------------------------------------------------------------
    # 3. Banking System Liquidity & Overnight Money Markets
    # ------------------------------------------------------------------
    def fetch_liquidity(self, *, months_back: int = 4, max_mmo_releases: int = 45) -> RegulatoryFetchResult:
        res = RegulatoryFetchResult(provider_id="rbi_liquidity", category="liquidity")
        own = self._external_client is None
        client = self._client(timeout=45.0)
        try:
            # 3a. HBS Table 225 (Daily Call Money WACR & Turnover, multi-panel) + 174 (Monthly) + 175 (OMO Monthly)
            try:
                hbs = self._discover_hbs_links(client)
                if "225" in hbs:
                    u225 = hbs["225"]
                    raw225, sha225 = self._cached_download(client, u225, cache_name=u225.rsplit("/", 1)[-1])
                    res.requests_made += 1
                    for _, rows in read_xlsx_sheets(raw225).items():
                        for row in rows:
                            for base_col in (1, 9):
                                if len(row) <= base_col + 7:
                                    continue
                                d = _parse_xlsx_date_cell(row[base_col])
                                if d is None:
                                    continue
                                wacr = parse_float_clean(row[base_col + 3])
                                turnover = parse_float_clean(row[base_col + 7])
                                if wacr is not None:
                                    hbs_pub_225 = _extract_rbi_url_date(u225)
                                    res.observations.append(
                                        self._make_obs(
                                            "wacr_call_rate",
                                            d,
                                            wacr,
                                            source_url=u225,
                                            publication_date=max(d, hbs_pub_225) if hbs_pub_225 else d,
                                            table_reference="RBI HBS Table 225 Daily Call Money",
                                            checksum_sha256=sha225,
                                        )
                                    )
                                if turnover is not None:
                                    hbs_pub_225 = _extract_rbi_url_date(u225)
                                    # Table 225 Total Turnover is two-leg; one-leg MMO is separate scope!
                                    res.observations.append(
                                        self._make_obs(
                                            "call_money_volume",
                                            d,
                                            turnover,
                                            source_url=u225,
                                            reporting_scope="call_money_two_leg_turnover_hbs225",
                                            publication_date=max(d, hbs_pub_225) if hbs_pub_225 else d,
                                            table_reference="RBI HBS Table 225 Daily Call Money (Two-Leg Turnover)",
                                            checksum_sha256=sha225,
                                        )
                                    )
                if "175" in hbs:
                    u175 = hbs["175"]
                    raw175, sha175 = self._cached_download(client, u175, cache_name=u175.rsplit("/", 1)[-1])
                    res.requests_made += 1
                    cur_fy = ""
                    for _, rows in read_xlsx_sheets(raw175).items():
                        for row in rows:
                            c1 = _clean_text(row[1] if len(row) > 1 else "")
                            if re.fullmatch(r"\d{4}\s*[-–]\s*\d{2,4}", c1):
                                cur_fy = c1
                                continue
                            if not cur_fy or len(row) < 5:
                                continue
                            obs_d = _fy_month_to_date(cur_fy, c1)
                            if obs_d is None:
                                continue
                            net_omo = parse_float_clean(row[4])
                            if net_omo is not None:
                                hbs_pub_175 = _extract_rbi_url_date(u175)
                                res.observations.append(
                                    self._make_obs(
                                        "omo_net_purchase_monthly",
                                        obs_d,
                                        net_omo,
                                        source_url=u175,
                                        publication_date=max(obs_d, hbs_pub_175) if hbs_pub_175 else obs_d,
                                        table_reference="RBI HBS Table 175 Monthly OMO",
                                        checksum_sha256=sha175,
                                    )
                                )
                res.mark_succeeded("hbs_225_175_liquidity")
            except Exception as exc:
                res.mark_failed("hbs_225_175_liquidity", str(exc))
                res.warnings.append(f"HBS 225/175 liquidity failed: {exc}")

            # 3b. Daily Money Market Operations Press Releases (last N months via BS_PressReleaseDisplay.aspx)
            try:
                pr_page = fetch_verified_bytes(client, RBI_PR_LIST_URL, referer=f"{RBI_BASE}/")
                res.requests_made += 1
                hidden = _extract_hidden_asp_inputs(pr_page.decode("utf-8", errors="replace"))
                mmo_links: list[tuple[date | None, str, str]] = []
                today = date.today()
                for m_offset in range(months_back):
                    # Step back month-by-month
                    yr = today.year
                    mo = today.month - m_offset
                    while mo <= 0:
                        mo += 12
                        yr -= 1
                    payload = {**hidden, "hdnYear": str(yr), "hdnMonth": str(mo)}
                    resp = client.post(
                        RBI_PR_LIST_URL,
                        data=payload,
                        headers={"User-Agent": DEFAULT_REG_UA, "Referer": RBI_PR_LIST_URL},
                    )
                    res.requests_made += 1
                    if resp.status_code != 200:
                        continue
                    soup = BeautifulSoup(resp.text, "html.parser")
                    hidden = _extract_hidden_asp_inputs(resp.text) or hidden
                    for a in soup.find_all("a", href=True):
                        title = _clean_text(a.get_text(" ", strip=True))
                        if "money market operations" not in title.lower():
                            continue
                        href = urljoin(RBI_SCRIPTS + "/", a["href"].strip())
                        d_m = parse_date_flexible(title.split("as on")[-1]) if "as on" in title.lower() else None
                        mmo_links.append((d_m, title, href))
                        if len(mmo_links) >= max_mmo_releases:
                            break
                    if len(mmo_links) >= max_mmo_releases:
                        break

                parsed_mmo = 0
                for d_obs, title, href in mmo_links:
                    m_prid = re.search(r"prid=(\d+)", href, flags=re.I)
                    cname = f"mmo_prid_{m_prid.group(1)}.html" if m_prid else f"mmo_{make_stable_reg_id('h', href)}.html"
                    raw_html, sha_html = self._cached_download(client, href, cache_name=cname, referer=RBI_PR_LIST_URL)
                    res.requests_made += 1
                    recs = self._parse_mmo_html(raw_html.decode("utf-8", errors="replace"), d_obs, href, sha_html)
                    res.observations.extend(recs)
                    parsed_mmo += len(recs)
                if parsed_mmo > 0:
                    res.mark_succeeded("rbi_mmo_press_releases")
                else:
                    res.warnings.append("No MMO press release tables extracted.")
            except Exception as exc:
                res.mark_failed("rbi_mmo_press_releases", str(exc))
                res.warnings.append(f"RBI MMO press releases failed: {exc}")
        finally:
            if own:
                client.close()
        return res

    def _parse_mmo_html(
        self,
        html: str,
        default_date: date | None,
        source_url: str,
        sha256: str,
    ) -> list[RegulatoryObservationRecord]:
        soup = BeautifulSoup(html, "html.parser")
        obs_date = default_date
        if obs_date is None:
            for tr in soup.find_all("tr")[:8]:
                txt = _clean_text(tr.get_text(" ", strip=True))
                if "as on" in txt.lower():
                    obs_date = parse_date_flexible(txt.split("as on")[-1])
                    if obs_date:
                        break
        if obs_date is None:
            return []
        pub_date = obs_date + timedelta(days=1)
        out: list[RegulatoryObservationRecord] = []
        for tr in soup.find_all("tr"):
            # Skip outer wrapper table rows that contain nested tables
            if tr.find("table") is not None:
                continue
            cells = [_clean_text(td.get_text(" ", strip=True)) for td in tr.find_all(["th", "td"])]
            if len(cells) < 2:
                continue
            label = cells[0].lower()
            if label == "i. call money" and len(cells) >= 3:
                vol = parse_float_clean(cells[1])
                wacr = parse_float_clean(cells[2])
                if vol is not None:
                    out.append(self._make_obs("call_money_volume", obs_date, vol, source_url=source_url, publication_date=pub_date, table_reference="RBI MMO Overnight Call Money", checksum_sha256=sha256))
                if wacr is not None:
                    out.append(self._make_obs("wacr_call_rate", obs_date, wacr, source_url=source_url, publication_date=pub_date, table_reference="RBI MMO Overnight Call Money", checksum_sha256=sha256))
            elif label == "ii. triparty repo" and len(cells) >= 3:
                vol = parse_float_clean(cells[1])
                rate = parse_float_clean(cells[2])
                if vol is not None:
                    out.append(self._make_obs("treps_overnight_volume", obs_date, vol, source_url=source_url, publication_date=pub_date, table_reference="RBI MMO Triparty Repo (TREPS)", checksum_sha256=sha256))
                if rate is not None:
                    out.append(self._make_obs("treps_overnight_rate", obs_date, rate, source_url=source_url, publication_date=pub_date, table_reference="RBI MMO Triparty Repo (TREPS)", checksum_sha256=sha256))
            elif label == "iii. market repo" and len(cells) >= 3:
                rate = parse_float_clean(cells[2])
                if rate is not None:
                    out.append(self._make_obs("market_repo_overnight_rate", obs_date, rate, source_url=source_url, publication_date=pub_date, table_reference="RBI MMO Market Repo", checksum_sha256=sha256))
            elif "(a) repo operation" in label and len(cells) >= 6 and parse_date_flexible(cells[1]):
                amt = parse_float_clean(cells[4])
                if amt is not None and amt >= 0:
                    out.append(self._make_obs("vrr_repo_injection_amount", obs_date, amt, source_url=source_url, publication_date=pub_date, table_reference="RBI MMO LAF VRR", checksum_sha256=sha256))
            elif "(b) reverse repo operation" in label and len(cells) >= 6 and parse_date_flexible(cells[1]):
                amt = parse_float_clean(cells[4])
                if amt is not None and amt >= 0:
                    out.append(self._make_obs("vrrr_reverse_repo_amount", obs_date, amt, source_url=source_url, publication_date=pub_date, table_reference="RBI MMO LAF VRRR", checksum_sha256=sha256))
            elif "3. msf" in label and len(cells) >= 6 and parse_date_flexible(cells[1]):
                amt = parse_float_clean(cells[4])
                if amt is not None and amt >= 0:
                    out.append(self._make_obs("msf_injection_amount", obs_date, amt, source_url=source_url, publication_date=pub_date, table_reference="RBI MMO LAF MSF", checksum_sha256=sha256))
            elif "4. sdf" in label and len(cells) >= 6 and parse_date_flexible(cells[1]):
                amt = parse_float_clean(cells[4])
                if amt is not None and amt >= 0:
                    out.append(self._make_obs("sdf_absorption_balance", obs_date, amt, source_url=source_url, publication_date=pub_date, table_reference="RBI MMO LAF SDF", checksum_sha256=sha256))
            elif "5. net liquidity injected from today" in label:
                amt = next((parse_float_clean(c) for c in reversed(cells[1:]) if parse_float_clean(c) is not None), None)
                if amt is not None:
                    out.append(self._make_obs("net_liquidity_todays_ops", obs_date, amt, source_url=source_url, publication_date=pub_date, table_reference="RBI MMO Section C.5", checksum_sha256=sha256))
            elif label.startswith("f. net liquidity injected"):
                amt = next((parse_float_clean(c) for c in reversed(cells[1:]) if parse_float_clean(c) is not None), None)
                if amt is not None:
                    out.append(self._make_obs("net_liquidity_outstanding", obs_date, amt, source_url=source_url, publication_date=pub_date, table_reference="RBI MMO Section F (Outstanding Net Liquidity)", checksum_sha256=sha256))
            elif label.startswith("(i) cash balances with rbi") and len(cells) >= 3:
                amt = parse_float_clean(cells[-1])
                d_row = parse_date_flexible(cells[-2]) or obs_date
                if amt is not None:
                    out.append(self._make_obs("scb_cash_with_rbi", d_row, amt, source_url=source_url, publication_date=pub_date, table_reference="RBI MMO Section G(i)", checksum_sha256=sha256))
            elif label.startswith("h. government of india surplus") and len(cells) >= 3:
                amt = parse_float_clean(cells[-1])
                d_row = parse_date_flexible(cells[-2]) or obs_date
                if amt is not None:
                    out.append(self._make_obs("govt_surplus_cash_balance", d_row, amt, source_url=source_url, publication_date=pub_date, table_reference="RBI MMO Section H", checksum_sha256=sha256))
            elif label.startswith("i. net durable liquidity") and len(cells) >= 3:
                amt = parse_float_clean(cells[-1])
                d_row = parse_date_flexible(cells[-2])
                if amt is not None and d_row is not None:
                    out.append(self._make_obs("net_durable_liquidity", d_row, amt, source_url=source_url, publication_date=pub_date, table_reference="RBI MMO Section I (+ surplus / - deficit)", checksum_sha256=sha256))
        return out

    # ------------------------------------------------------------------
    # 4. Government Securities & Treasury Bill Yields
    # ------------------------------------------------------------------
    def fetch_yields(self, *, max_wss_weeks: int = 52) -> RegulatoryFetchResult:
        res = RegulatoryFetchResult(provider_id="rbi_yields", category="yields")
        own = self._external_client is None
        client = self._client(timeout=60.0)
        try:
            hbs = self._discover_hbs_links(client)
            # 4a. HBS 177 Monthly SGL T-Bill Secondary Yields
            try:
                if "177" in hbs:
                    u177 = hbs["177"]
                    raw177, sha177 = self._cached_download(client, u177, cache_name=u177.rsplit("/", 1)[-1])
                    res.requests_made += 1
                    term_map = {"15-91": "tbill_91d_yield", "92-182": "tbill_182d_yield", "183-364": "tbill_364d_yield"}
                    for _, rows in read_xlsx_sheets(raw177).items():
                        month_cols: dict[int, str] = {}
                        cur_fy = ""
                        for row in rows:
                            c1 = _clean_text(row[1] if len(row) > 1 else "")
                            if "term to maturity" in c1.lower():
                                month_cols = {ci: _clean_text(row[ci]) for ci in range(2, len(row)) if _clean_text(row[ci])}
                                continue
                            if re.fullmatch(r"\d{4}\s*[-–]\s*\d{2,4}", c1):
                                cur_fy = c1
                                continue
                            sid = term_map.get(c1)
                            if sid and cur_fy:
                                for ci, m_lbl in month_cols.items():
                                    if ci < len(row):
                                        v = parse_float_clean(row[ci])
                                        d_m = _fy_month_to_date(cur_fy, m_lbl)
                                        if v is not None and d_m is not None:
                                            hbs_pub_177 = _extract_rbi_url_date(u177)
                                            res.observations.append(
                                                self._make_obs(sid, d_m, v, source_url=u177, reporting_scope="sgl_secondary_market", publication_date=max(d_m, hbs_pub_177) if hbs_pub_177 else d_m, table_reference="RBI HBS Table 177", checksum_sha256=sha177)
                                            )
                res.mark_succeeded("hbs_177_tbill_sgl")
            except Exception as exc:
                res.mark_failed("hbs_177_tbill_sgl", str(exc))
                res.warnings.append(f"HBS 177 T-Bill SGL failed: {exc}")

            # 4b. HBS 178 Month-End SGL G-Sec Yields (1Y, 2Y, 5Y, 10Y, 15Y, 30Y)
            try:
                if "178" in hbs:
                    u178 = hbs["178"]
                    raw178, sha178 = self._cached_download(client, u178, cache_name=u178.rsplit("/", 1)[-1])
                    res.requests_made += 1
                    tenor_map = {
                        "1": "gsec_1y_sgl_yield",
                        "2": "gsec_2y_sgl_yield",
                        "5": "gsec_5y_sgl_yield",
                        "10": "gsec_10y_sgl_yield",
                        "15": "gsec_15y_sgl_yield",
                        "30": "gsec_30y_sgl_yield",
                    }
                    for _, rows in read_xlsx_sheets(raw178).items():
                        month_cols: dict[int, str] = {}
                        cur_fy = ""
                        for row in rows:
                            c1 = _clean_text(row[1] if len(row) > 1 else "")
                            if "term to maturity" in c1.lower():
                                month_cols = {ci: _clean_text(row[ci]) for ci in range(2, len(row)) if _clean_text(row[ci])}
                                continue
                            if re.fullmatch(r"\d{4}\s*[-–]\s*\d{2,4}", c1):
                                cur_fy = c1
                                continue
                            sid = tenor_map.get(c1)
                            if sid and cur_fy:
                                for ci, m_lbl in month_cols.items():
                                    if ci < len(row):
                                        v = parse_float_clean(row[ci])
                                        d_m = _fy_month_to_date(cur_fy, m_lbl)
                                        if v is not None and d_m is not None:
                                            hbs_pub_178 = _extract_rbi_url_date(u178)
                                            res.observations.append(
                                                self._make_obs(sid, d_m, v, source_url=u178, reporting_scope="sgl_secondary_market", publication_date=max(d_m, hbs_pub_178) if hbs_pub_178 else d_m, table_reference="RBI HBS Table 178", checksum_sha256=sha178)
                                            )
                res.mark_succeeded("hbs_178_gsec_sgl")
            except Exception as exc:
                res.mark_failed("hbs_178_gsec_sgl", str(exc))
                res.warnings.append(f"HBS 178 G-Sec SGL failed: {exc}")

            # 4c. HBS 218/219/220 Weekly T-Bill Primary Auction Cutoffs
            try:
                for code, sid in (("218", "tbill_91d_yield"), ("219", "tbill_182d_yield"), ("220", "tbill_364d_yield")):
                    if code not in hbs:
                        continue
                    u_auc = hbs[code]
                    raw_a, sha_a = self._cached_download(client, u_auc, cache_name=u_auc.rsplit("/", 1)[-1])
                    res.requests_made += 1
                    for _, rows in read_xlsx_sheets(raw_a).items():
                        for row in rows:
                            if len(row) < 13:
                                continue
                            d_auc = _parse_xlsx_date_cell(row[1])
                            y_cut = parse_float_clean(row[12])
                            if d_auc and y_cut is not None:
                                hbs_pub_auc = _extract_rbi_url_date(u_auc)
                                res.observations.append(
                                    self._make_obs(
                                        sid,
                                        d_auc,
                                        y_cut,
                                        source_url=u_auc,
                                        reporting_scope="primary_auction_cutoff",
                                        publication_date=max(d_auc, hbs_pub_auc) if hbs_pub_auc else d_auc,
                                        table_reference=f"RBI HBS Table {code} T-Bill Auctions",
                                        checksum_sha256=sha_a,
                                    )
                                )
                res.mark_succeeded("hbs_218_220_auctions")
            except Exception as exc:
                res.mark_failed("hbs_218_220_auctions", str(exc))
                res.warnings.append(f"HBS 218-220 T-Bill Auctions failed: {exc}")

            # 4d. WSS 5T weekly 10Y FBIL Par Yield + T-Bill cutoffs
            try:
                wss5 = self._discover_wss_links(client, "4", limit=max_wss_weeks)
                self._extract_wss_5t_policy(client, wss5, res)
                res.mark_succeeded("wss_5t_par_yield")
            except Exception as exc:
                res.mark_failed("wss_5t_par_yield", str(exc))
                res.warnings.append(f"WSS 5T yields failed: {exc}")
        finally:
            if own:
                client.close()
        return res

    # ------------------------------------------------------------------
    # 5. SCB Banking System Aggregates, M0/M3, FX Reserves
    # ------------------------------------------------------------------
    def fetch_banking_and_aggregates(self, *, max_wss_weeks: int = 104) -> RegulatoryFetchResult:
        res = RegulatoryFetchResult(provider_id="rbi_wss", category="banking_system")
        own = self._external_client is None
        client = self._client(timeout=60.0)
        try:
            hbs = self._discover_hbs_links(client)
            # 5a. HBS 167 Monthly SCB Select Aggregates (Deposits, Credit, Investments, Cash)
            try:
                if "167" in hbs:
                    u167 = hbs["167"]
                    raw167, sha167 = self._cached_download(client, u167, cache_name=u167.rsplit("/", 1)[-1])
                    res.requests_made += 1
                    for _, rows in read_xlsx_sheets(raw167).items():
                        cur_yr: int | None = None
                        for row in rows:
                            c1 = _clean_text(row[1] if len(row) > 1 else "")
                            if re.fullmatch(r"20\d{2}", c1):
                                cur_yr = int(c1)
                                continue
                            m_num = _FY_MONTH_NUM.get(re.sub(r"[^a-z]", "", c1.lower()))
                            if cur_yr is None or m_num is None or len(row) < 16:
                                continue
                            obs_d = _month_end(cur_yr, m_num)
                            vals_map = {
                                "scb_demand_deposits": parse_float_clean(row[2]),
                                "scb_time_deposits": parse_float_clean(row[3]),
                                "scb_aggregate_deposits": parse_float_clean(row[4]),
                                "scb_investments_gsec": parse_float_clean(row[8]),
                                "scb_food_credit": parse_float_clean(row[11]),
                                "scb_non_food_credit": parse_float_clean(row[12]),
                                "scb_bank_credit": parse_float_clean(row[13]),
                            }
                            cash_h = parse_float_clean(row[14]) or 0.0
                            bal_rbi = parse_float_clean(row[15]) or 0.0
                            if parse_float_clean(row[14]) is not None or parse_float_clean(row[15]) is not None:
                                vals_map["scb_cash_balances"] = cash_h + bal_rbi
                            if vals_map["scb_bank_credit"] and vals_map["scb_aggregate_deposits"]:
                                vals_map["scb_cd_ratio"] = round(
                                    (vals_map["scb_bank_credit"] / vals_map["scb_aggregate_deposits"]) * 100.0, 2
                                )
                            for sid, v in vals_map.items():
                                if v is not None:
                                    hbs_pub_167 = _extract_rbi_url_date(u167)
                                    res.observations.append(
                                        self._make_obs(
                                            sid,
                                            obs_d,
                                            v,
                                            source_url=u167,
                                            source_provider="rbi_hbs",
                                            reporting_scope="scheduled_commercial_banks_monthly_hbs" if sid == "scb_cd_ratio" else None,
                                            publication_date=max(obs_d, hbs_pub_167) if hbs_pub_167 else obs_d,
                                            table_reference="RBI HBS Table 167 (SCB Aggregates)",
                                            checksum_sha256=sha167,
                                        )
                                    )
                res.mark_succeeded("hbs_167_scb_aggregates")
            except Exception as exc:
                res.mark_failed("hbs_167_scb_aggregates", str(exc))
                res.warnings.append(f"HBS 167 SCB aggregates failed: {exc}")

            # 5b. HBS 165 Monthly Money Stock (M0, M3, Currency with Public, Currency in Circulation)
            try:
                if "165" in hbs:
                    u165 = hbs["165"]
                    raw165, sha165 = self._cached_download(client, u165, cache_name=u165.rsplit("/", 1)[-1])
                    res.requests_made += 1
                    for _, rows in read_xlsx_sheets(raw165).items():
                        cur_fy = ""
                        for row in rows:
                            c1 = _clean_text(row[1] if len(row) > 1 else "")
                            if re.fullmatch(r"\d{4}\s*[-–]\s*\d{2,4}", c1):
                                cur_fy = c1
                                continue
                            obs_d = _fy_month_to_date(cur_fy, c1) if cur_fy else None
                            if obs_d is None or len(row) < 12:
                                continue
                            m_map = {
                                "currency_in_circulation": parse_float_clean(row[2]),
                                "currency_with_public": parse_float_clean(row[4]),
                                "reserve_money_m0": parse_float_clean(row[9]),
                                "broad_money_m3": parse_float_clean(row[11]),
                            }
                            for sid, v in m_map.items():
                                if v is not None:
                                    hbs_pub_165 = _extract_rbi_url_date(u165)
                                    res.observations.append(
                                        self._make_obs(sid, obs_d, v, source_url=u165, source_provider="rbi_hbs", publication_date=max(obs_d, hbs_pub_165) if hbs_pub_165 else obs_d, table_reference="RBI HBS Table 165 Money Stock", checksum_sha256=sha165)
                                    )
                res.mark_succeeded("hbs_165_monetary_aggregates")
            except Exception as exc:
                res.mark_failed("hbs_165_monetary_aggregates", str(exc))
                res.warnings.append(f"HBS 165 Money Stock failed: {exc}")

            # 5c. HBS 215 Weekly FX Reserves (US$ Million)
            try:
                if "215" in hbs:
                    u215 = hbs["215"]
                    raw215, sha215 = self._cached_download(client, u215, cache_name=u215.rsplit("/", 1)[-1])
                    res.requests_made += 1
                    for _, rows in read_xlsx_sheets(raw215).items():
                        for row in rows:
                            if len(row) < 12:
                                continue
                            d = _parse_xlsx_date_cell(row[1])
                            if d is None:
                                continue
                            fx_res_map = {
                                "fx_reserves_sdr_usd": parse_float_clean(row[3]),
                                "fx_reserves_gold_usd": parse_float_clean(row[5]),
                                "fx_reserves_fca_usd": parse_float_clean(row[7]),
                                "fx_reserves_imf_usd": parse_float_clean(row[9]),
                                "fx_reserves_total_usd": parse_float_clean(row[11]),
                            }
                            for sid, v in fx_res_map.items():
                                if v is not None:
                                    hbs_pub_215 = _extract_rbi_url_date(u215)
                                    res.observations.append(
                                        self._make_obs(sid, d, v, source_url=u215, source_provider="rbi_hbs", publication_date=max(d, hbs_pub_215) if hbs_pub_215 else d, table_reference="RBI HBS Table 215 FX Reserves", checksum_sha256=sha215)
                                    )
                res.mark_succeeded("hbs_215_fx_reserves")
            except Exception as exc:
                res.mark_failed("hbs_215_fx_reserves", str(exc))
                res.warnings.append(f"HBS 215 FX Reserves failed: {exc}")

            # 5d. Live WSS Sections 4T (SCBs Business), 5T (CD Ratio), 6T (M3), 7T (M0), 2T (FX Reserves)
            for sec, handler in (
                ("3", self._extract_wss_4t),
                ("4", self._extract_wss_5t_ratios),
                ("7", self._extract_wss_6t),
                ("8", self._extract_wss_7t),
                ("2", self._extract_wss_2t),
            ):
                try:
                    links = self._discover_wss_links(client, sec, limit=max_wss_weeks)
                    handler(client, links, res)
                    res.mark_succeeded(f"wss_param_{sec}")
                except Exception as exc:
                    res.mark_failed(f"wss_param_{sec}", str(exc))
                    res.warnings.append(f"WSS PARAM1={sec} failed: {exc}")
        finally:
            if own:
                client.close()
        return res

    def _extract_wss_4t(self, client: httpx.Client, links: list[tuple[date | None, str]], res: RegulatoryFetchResult) -> None:
        label_map = {
            "2.1 aggregate deposits": "scb_aggregate_deposits",
            "2.1.1 demand": "scb_demand_deposits",
            "2.1.2 time": "scb_time_deposits",
            "4 cash in hand and balances": "scb_cash_balances",
            "6.1 government securities": "scb_investments_gsec",
            "7 bank credit": "scb_bank_credit",
            "7a.1 food credit": "scb_food_credit",
            "7a.2 non-food credit": "scb_non_food_credit",
        }
        for pub_d, href in links:
            raw, sha = self._cached_download(client, href, cache_name=href.rsplit("/", 1)[-1])
            res.requests_made += 1
            for _, rows in read_xlsx_sheets(raw).items():
                obs_d: date | None = None
                for row in rows[:8]:
                    txt = _clean_text(row[2] if len(row) > 2 else "")
                    if "outstanding as on" in txt.lower():
                        obs_d = parse_date_flexible(txt.split("on", 1)[-1])
                        if obs_d:
                            break
                if obs_d is None:
                    obs_d = pub_d
                if obs_d is None:
                    continue
                for row in rows:
                    lbl = _clean_text(row[1] if len(row) > 1 else "").lower()
                    sid = next((v for k, v in label_map.items() if lbl.startswith(k)), None)
                    if sid and len(row) > 2:
                        val = parse_float_clean(row[2])
                        if val is not None:
                            res.observations.append(
                                self._make_obs(sid, obs_d, val, source_url=href, source_provider="rbi_wss", publication_date=pub_d or obs_d, table_reference="RBI WSS Table 4 (SCBs Fortnightly)", checksum_sha256=sha)
                            )

    def _extract_wss_5t_ratios(self, client: httpx.Client, links: list[tuple[date | None, str]], res: RegulatoryFetchResult) -> None:
        for pub_d, href in links:
            raw, sha = self._cached_download(client, href, cache_name=href.rsplit("/", 1)[-1])
            res.requests_made += 1
            for _, rows in read_xlsx_sheets(raw).items():
                fortnight_dates: list[tuple[int, date]] = []
                for idx, row in enumerate(rows[:10]):
                    joined = " ".join(_clean_text(c).lower() for c in row)
                    if "fortnight ended" in joined:
                        dt_row = rows[idx + 1] if idx + 1 < len(rows) else []
                        cur_yr: int | None = None
                        for ci in range(2, max(len(row), len(dt_row))):
                            y_txt = _clean_text(row[ci]) if ci < len(row) else ""
                            if re.fullmatch(r"20\d{2}", y_txt):
                                cur_yr = int(y_txt)
                            d_txt = _clean_text(dt_row[ci]) if ci < len(dt_row) else ""
                            if cur_yr and d_txt:
                                pd = parse_date_flexible(f"{d_txt} {cur_yr}")
                                if pd:
                                    fortnight_dates.append((ci, pd))
                        break
                for row in rows[:14]:
                    lbl = _clean_text(row[1] if len(row) > 1 else "").lower()
                    if "credit-deposit ratio" in lbl and not lbl.startswith("incremental"):
                        for ci, obs_d in fortnight_dates:
                            if ci < len(row):
                                v = parse_float_clean(row[ci])
                                if v is not None:
                                    res.observations.append(
                                        self._make_obs("scb_cd_ratio", obs_d, v, source_url=href, source_provider="rbi_wss", publication_date=pub_d or obs_d, table_reference="RBI WSS Table 5 Ratios", checksum_sha256=sha)
                                    )

    def _extract_wss_6t(self, client: httpx.Client, links: list[tuple[date | None, str]], res: RegulatoryFetchResult) -> None:
        for pub_d, href in links:
            raw, sha = self._cached_download(client, href, cache_name=href.rsplit("/", 1)[-1])
            res.requests_made += 1
            for _, rows in read_xlsx_sheets(raw).items():
                yr_txt = _clean_text(rows[3][2]) if len(rows) > 3 and len(rows[3]) > 2 else ""
                m_txt = _clean_text(rows[5][3]) if len(rows) > 5 and len(rows[5]) > 3 else ""
                obs_d = parse_date_flexible(f"{m_txt} {yr_txt}") or pub_d
                if obs_d is None:
                    continue
                for row in rows:
                    lbl = _clean_text(row[1] if len(row) > 1 else "").lower()
                    if lbl == "m3" and len(row) > 3:
                        v = parse_float_clean(row[3])
                        if v is not None:
                            res.observations.append(self._make_obs("broad_money_m3", obs_d, v, source_url=href, source_provider="rbi_wss", publication_date=pub_d or obs_d, table_reference="RBI WSS Table 6 Money Stock", checksum_sha256=sha))
                    elif lbl.startswith("1.1 currency with the public") and len(row) > 3:
                        v = parse_float_clean(row[3])
                        if v is not None:
                            res.observations.append(self._make_obs("currency_with_public", obs_d, v, source_url=href, source_provider="rbi_wss", publication_date=pub_d or obs_d, table_reference="RBI WSS Table 6 Money Stock", checksum_sha256=sha))

    def _extract_wss_7t(self, client: httpx.Client, links: list[tuple[date | None, str]], res: RegulatoryFetchResult) -> None:
        for pub_d, href in links:
            raw, sha = self._cached_download(client, href, cache_name=href.rsplit("/", 1)[-1])
            res.requests_made += 1
            for _, rows in read_xlsx_sheets(raw).items():
                yr_txt = _clean_text(rows[3][2]) if len(rows) > 3 and len(rows[3]) > 2 else ""
                m_txt = _clean_text(rows[5][3]) if len(rows) > 5 and len(rows[5]) > 3 else ""
                obs_d = parse_date_flexible(f"{m_txt} {yr_txt}") or pub_d
                if obs_d is None:
                    continue
                for row in rows:
                    lbl = _clean_text(row[1] if len(row) > 1 else "").lower()
                    if lbl == "reserve money" and len(row) > 3:
                        v = parse_float_clean(row[3])
                        if v is not None:
                            res.observations.append(self._make_obs("reserve_money_m0", obs_d, v, source_url=href, source_provider="rbi_wss", publication_date=pub_d or obs_d, table_reference="RBI WSS Table 7 Reserve Money", checksum_sha256=sha))
                    elif lbl.startswith("1.1 currency in circulation") and len(row) > 3:
                        v = parse_float_clean(row[3])
                        if v is not None:
                            res.observations.append(self._make_obs("currency_in_circulation", obs_d, v, source_url=href, source_provider="rbi_wss", publication_date=pub_d or obs_d, table_reference="RBI WSS Table 7 Reserve Money", checksum_sha256=sha))

    def _extract_wss_2t(self, client: httpx.Client, links: list[tuple[date | None, str]], res: RegulatoryFetchResult) -> None:
        map_lbl = {
            "1 total reserves": "fx_reserves_total_usd",
            "1.1 foreign currency assets": "fx_reserves_fca_usd",
            "1.2 gold": "fx_reserves_gold_usd",
            "1.3 sdrs": "fx_reserves_sdr_usd",
            "1.4 reserve position in the imf": "fx_reserves_imf_usd",
        }
        for pub_d, href in links:
            raw, sha = self._cached_download(client, href, cache_name=href.rsplit("/", 1)[-1])
            res.requests_made += 1
            for _, rows in read_xlsx_sheets(raw).items():
                as_on_txt = _clean_text(rows[1][2]) if len(rows) > 1 and len(rows[1]) > 2 else ""
                obs_d = parse_date_flexible(as_on_txt.split("on", 1)[-1]) if "on" in as_on_txt.lower() else None
                obs_d = obs_d or pub_d
                if obs_d is None:
                    continue
                for row in rows:
                    lbl = _clean_text(row[1] if len(row) > 1 else "").lower()
                    sid = next((v for k, v in map_lbl.items() if lbl.startswith(k)), None)
                    if sid and len(row) > 3:
                        v = parse_float_clean(row[3])
                        if v is not None:
                            res.observations.append(self._make_obs(sid, obs_d, v, source_url=href, source_provider="rbi_wss", publication_date=pub_d or obs_d, table_reference="RBI WSS Table 2 FX Reserves", checksum_sha256=sha))

    # ------------------------------------------------------------------
    # 6. Sectoral Deployment of Bank Credit (SIBC + HBS 168/169)
    # ------------------------------------------------------------------
    def fetch_sectoral_credit(self, *, years: list[int] | None = None, max_releases_per_year: int = 12) -> RegulatoryFetchResult:
        res = RegulatoryFetchResult(provider_id="rbi_sectoral", category="sectoral_credit")
        own = self._external_client is None
        client = self._client(timeout=45.0)
        curr_y = date.today().year
        target_years = years or list(range(curr_y, max(2019, curr_y - 6), -1))
        try:
            # 6a. HBS 168 & 169
            try:
                hbs = self._discover_hbs_links(client)
                for code in ("168", "169"):
                    if code not in hbs:
                        continue
                    url_h = hbs[code]
                    raw_h, sha_h = self._cached_download(client, url_h, cache_name=url_h.rsplit("/", 1)[-1])
                    res.requests_made += 1
                    for _, rows in read_xlsx_sheets(raw_h).items():
                        date_cols: dict[int, date] = {}
                        for row in rows:
                            # Header row has empty col 1 label and multiple text dates ("Jul 25, 2025", etc.)
                            if not _clean_text(row[1] if len(row) > 1 else ""):
                                parsed_dates = {
                                    ci: _parse_xlsx_date_cell(cell)
                                    for ci, cell in enumerate(row[2:], start=2)
                                    if not re.fullmatch(r"[\d,.]+", _clean_text(cell))
                                }
                                valid_dates = {ci: d for ci, d in parsed_dates.items() if d is not None and 2010 <= d.year <= 2030}
                                if len(valid_dates) >= 2:
                                    date_cols = valid_dates
                                    continue
                            if not date_cols or len(row) < 3:
                                continue
                            sid = _match_sectoral_series(row[1])
                            if sid:
                                for ci, d_obs in date_cols.items():
                                    if ci < len(row):
                                        v = parse_float_clean(row[ci])
                                        if v is not None:
                                            hbs_pub_h = _extract_rbi_url_date(url_h)
                                            res.observations.append(
                                                self._make_obs(sid, d_obs, v, source_url=url_h, publication_date=max(d_obs, hbs_pub_h) if hbs_pub_h else d_obs, table_reference=f"RBI HBS Table {code}", checksum_sha256=sha_h)
                                            )
                res.mark_succeeded("hbs_168_169_sectoral")
            except Exception as exc:
                res.mark_failed("hbs_168_169_sectoral", str(exc))
                res.warnings.append(f"HBS 168/169 sectoral failed: {exc}")

            # 6b. Official Monthly Sectoral Deployment Archive (Data_Sectoral_Deployment.aspx -> SIBC*.xlsx)
            try:
                base_raw = fetch_verified_bytes(client, RBI_SIBC_URL, referer=f"{RBI_BASE}/")
                res.requests_made += 1
                hidden = _extract_hidden_asp_inputs(base_raw.decode("utf-8", errors="replace"))
                xlsx_seen: set[str] = set()
                sibc_releases: list[tuple[date, str, bytes, str]] = []
                for yr in target_years:
                    post = client.post(
                        RBI_SIBC_URL,
                        data={**hidden, "hdnYear": str(yr), "hdnMonth": "0"},
                        headers={"User-Agent": DEFAULT_REG_UA, "Referer": RBI_SIBC_URL},
                    )
                    res.requests_made += 1
                    if post.status_code != 200:
                        continue
                    hidden = _extract_hidden_asp_inputs(post.text) or hidden
                    soup = BeautifulSoup(post.text, "html.parser")
                    pr_urls = [
                        urljoin(RBI_SCRIPTS + "/", a["href"].strip())
                        for a in soup.find_all("a", href=True)
                        if "prid=" in a["href"].lower()
                    ]
                    for pr_url in pr_urls[:max_releases_per_year]:
                        pr_html = fetch_verified_bytes(client, pr_url, referer=RBI_SIBC_URL).decode("utf-8", errors="replace")
                        res.requests_made += 1
                        pr_pub_date = _extract_rbi_pr_date(pr_html)
                        pr_soup = BeautifulSoup(pr_html, "html.parser")
                        for ax in pr_soup.find_all("a", href=True):
                            xh = urljoin(RBI_BASE, ax["href"].strip())
                            if not xh.lower().endswith(".xlsx") or xh in xlsx_seen:
                                continue
                            xlsx_seen.add(xh)
                            raw_x, sha_x = self._cached_download(client, xh, cache_name=xh.rsplit("/", 1)[-1], referer=pr_url)
                            res.requests_made += 1
                            eff_pub = pr_pub_date or _extract_rbi_url_date(xh) or date.min
                            sibc_releases.append((eff_pub, xh, raw_x, sha_x))
                # Replay SIBC releases chronologically so each month preserves its initial official press release date
                sibc_releases.sort(key=lambda item: (item[0], item[1]))
                for eff_pub, xh, raw_x, sha_x in sibc_releases:
                    release_pub = None if eff_pub == date.min else eff_pub
                    for _, rows in read_xlsx_sheets(raw_x).items():
                        date_cols: dict[int, date] = {}
                        for row in rows:
                            # SIBC puts dates in cols 1..5 on subheader rows where col 0 is empty and cells contain month names/text (never numeric credit data!)
                            if not _clean_text(row[0] if row else ""):
                                parsed_dates = {
                                    ci: _parse_xlsx_date_cell(cell)
                                    for ci, cell in enumerate(row[1:], start=1)
                                    if "/" not in str(cell) and not re.fullmatch(r"[\d,.]+", _clean_text(cell))
                                }
                                valid_dates = {ci: d for ci, d in parsed_dates.items() if d is not None and 2010 <= d.year <= 2030}
                                if len(valid_dates) >= 2:
                                    date_cols = valid_dates
                                    continue
                            if not date_cols or not row:
                                continue
                            sid = _match_sectoral_series(row[0])
                            if sid:
                                for ci, d_obs in date_cols.items():
                                    if ci < len(row):
                                        v = parse_float_clean(row[ci])
                                        if v is not None:
                                            res.observations.append(
                                                self._make_obs(
                                                    sid,
                                                    d_obs,
                                                    v,
                                                    source_url=xh,
                                                    publication_date=max(d_obs, release_pub) if release_pub else d_obs,
                                                    table_reference="RBI Monthly SIBC Press Release",
                                                    checksum_sha256=sha_x,
                                                )
                                            )
                if xlsx_seen:
                    res.mark_succeeded("rbi_sibc_monthly")
            except Exception as exc:
                res.mark_failed("rbi_sibc_monthly", str(exc))
                res.warnings.append(f"RBI SIBC monthly discovery failed: {exc}")
        finally:
            if own:
                client.close()
        return res

    # ------------------------------------------------------------------
    # 7. Secondary Macro Context (GDP, IIP, WPI, CPI, Trade via HBS)
    # ------------------------------------------------------------------
    def fetch_macro_context(self) -> RegulatoryFetchResult:
        res = RegulatoryFetchResult(provider_id="rbi_macro", category="macro_context")
        own = self._external_client is None
        client = self._client(timeout=45.0)
        try:
            hbs = self._discover_hbs_links(client)
            # HBS 158 Quarterly Real GDP (Row: "9. Gross Domestic Product")
            if "158" in hbs:
                u158 = hbs["158"]
                raw158, sha158 = self._cached_download(client, u158, cache_name=u158.rsplit("/", 1)[-1])
                res.requests_made += 1
                for _, rows in read_xlsx_sheets(raw158).items():
                    fy_by_col: dict[int, str] = {}
                    q_by_col: dict[int, str] = {}
                    for idx, row in enumerate(rows[:6]):
                        if any(re.fullmatch(r"\d{4}-\d{2}", _clean_text(c)) for c in row):
                            cur_fy = ""
                            for ci in range(2, len(row)):
                                t = _clean_text(row[ci])
                                if re.fullmatch(r"\d{4}-\d{2}", t):
                                    cur_fy = t
                                if cur_fy:
                                    fy_by_col[ci] = cur_fy
                            q_row = rows[idx + 1] if idx + 1 < len(rows) else []
                            for ci in range(2, len(q_row)):
                                q_by_col[ci] = _clean_text(q_row[ci])
                            break
                    for row in rows:
                        lbl = _clean_text(row[1] if len(row) > 1 else "").lower()
                        if "gross domestic product" in lbl:
                            for ci, q_lbl in q_by_col.items():
                                fy_lbl = fy_by_col.get(ci, "")
                                obs_d = _fy_quarter_to_date(fy_lbl, q_lbl)
                                if obs_d and ci < len(row):
                                    v = parse_float_clean(row[ci])
                                    if v is not None:
                                        hbs_pub_158 = _extract_rbi_url_date(u158)
                                        res.observations.append(
                                            self._make_obs("gdp_real_quarterly", obs_d, v, source_url=u158, publication_date=max(obs_d, hbs_pub_158) if hbs_pub_158 else obs_d, table_reference="RBI HBS Table 158 (NSO Constant Prices)", checksum_sha256=sha158)
                                        )
            # HBS 159 (IIP General), HBS 162 (WPI All Commodities), HBS 163 (CPI Combined)
            for code, sid, sec_match, keep_base in (
                ("159", "iip_general_index", "general", "2022"),
                ("162", "wpi_all_commodities_index", "all commodities", "2011-12"),
                ("163", "cpi_combined_index", "cpi combined: all india general", "2024"),
            ):
                if code not in hbs:
                    continue
                u_m = hbs[code]
                raw_m, sha_m = self._cached_download(client, u_m, cache_name=u_m.rsplit("/", 1)[-1])
                res.requests_made += 1
                for _, rows in read_xlsx_sheets(raw_m).items():
                    m_cols: dict[int, str] = {}
                    in_target = False
                    active_base = ""
                    for row in rows:
                        c1 = _clean_text(row[1] if len(row) > 1 else "").lower()
                        c2 = _clean_text(row[2] if len(row) > 2 else "").lower()
                        if "apr" in " ".join(_clean_text(c).lower() for c in row[2:6]):
                            m_cols = {ci: _clean_text(row[ci]) for ci in range(2, len(row)) if _clean_text(row[ci])}
                            continue
                        if sec_match in c1:
                            in_target = True
                            if "base" in c2:
                                active_base = c2
                            continue
                        elif in_target and c1 and not re.fullmatch(r"\d{4}\s*[-–]\s*\d{2,4}", c1):
                            in_target = False
                        elif in_target and "base" in c2:
                            active_base = c2
                            continue
                        if in_target and re.fullmatch(r"\d{4}\s*[-–]\s*\d{2,4}", c1) and m_cols:
                            # Explicitly isolate CPI 2012=100 vs 2024=100 and WPI base revisions via reporting_scope!
                            scope = None
                            if sid == "cpi_combined_index":
                                scope = "base_2012_100" if "2012" in active_base else "india_cpi_combined"
                            elif sid == "wpi_all_commodities_index" and active_base and "2011-12" not in active_base:
                                scope = re.sub(r"[^a-z0-9]+", "_", active_base).strip("_")
                            for ci, m_lbl in m_cols.items():
                                obs_d = _fy_month_to_date(c1, m_lbl)
                                if obs_d and ci < len(row):
                                    v = parse_float_clean(row[ci])
                                    if v is not None:
                                        hbs_pub_m = _extract_rbi_url_date(u_m)
                                        res.observations.append(
                                            self._make_obs(
                                                sid,
                                                obs_d,
                                                v,
                                                source_url=u_m,
                                                reporting_scope=scope,
                                                publication_date=max(obs_d, hbs_pub_m) if hbs_pub_m else obs_d,
                                                methodology_version=active_base or "v1",
                                                table_reference=f"RBI HBS Table {code}",
                                                checksum_sha256=sha_m,
                                            )
                                        )
            # HBS 191 Merchandise Trade (Exports & Imports)
            if "191" in hbs:
                u191 = hbs["191"]
                raw191, sha191 = self._cached_download(client, u191, cache_name=u191.rsplit("/", 1)[-1])
                res.requests_made += 1
                for _, rows in read_xlsx_sheets(raw191).items():
                    col_meta: dict[int, tuple[str, str]] = {}
                    for idx, row in enumerate(rows[:5]):
                        if any(re.fullmatch(r"\d{4}-\d{2}", _clean_text(c)) for c in row):
                            sub = rows[idx + 1] if idx + 1 < len(rows) else []
                            cur_fy = ""
                            for ci in range(2, len(row)):
                                t = _clean_text(row[ci])
                                if re.fullmatch(r"\d{4}-\d{2}", t):
                                    cur_fy = t
                                kind = _clean_text(sub[ci]).lower() if ci < len(sub) else ""
                                if cur_fy and kind in {"exports", "imports"}:
                                    col_meta[ci] = (cur_fy, kind)
                            break
                    for row in rows:
                        m_lbl = _clean_text(row[1] if len(row) > 1 else "")
                        if m_lbl.lower() == "annual":
                            continue
                        for ci, (fy_lbl, kind) in col_meta.items():
                            obs_d = _fy_month_to_date(fy_lbl, m_lbl)
                            if obs_d and ci < len(row):
                                v = parse_float_clean(row[ci])
                                if v is not None:
                                    sid = "merchandise_exports_usd" if kind == "exports" else "merchandise_imports_usd"
                                    hbs_pub_191 = _extract_rbi_url_date(u191)
                                    res.observations.append(
                                        self._make_obs(sid, obs_d, v, source_url=u191, publication_date=max(obs_d, hbs_pub_191) if hbs_pub_191 else obs_d, table_reference="RBI HBS Table 191 (DGCI&S)", checksum_sha256=sha191)
                                    )
            res.mark_succeeded("hbs_macro_context")
        except Exception as exc:
            res.mark_failed("hbs_macro_context", str(exc))
            res.warnings.append(f"HBS secondary macro failed: {exc}")
        finally:
            if own:
                client.close()
        return res

    # ------------------------------------------------------------------
    # 8. Authorized Manual Import (FBIL / RBI CSV / JSON)
    # ------------------------------------------------------------------
    def import_manual_file(
        self,
        *,
        file_path: Path | None = None,
        payload_text: str | None = None,
        source_url: str = "manual://authorized_rbi_fbil_import",
        provider_id: str = "manual_import",
    ) -> RegulatoryFetchResult:
        res = RegulatoryFetchResult(provider_id=provider_id, category="fx")
        if file_path is not None:
            raw_bytes = Path(file_path).read_bytes()
            sha = compute_sha256(raw_bytes)
            txt = raw_bytes.decode("utf-8-sig")
            ext = Path(file_path).suffix.lower()
        elif payload_text is not None:
            sha = compute_sha256(payload_text.encode("utf-8"))
            txt = payload_text
            ext = ".json" if txt.lstrip().startswith(("[", "{")) else ".csv"
        else:
            raise RegulatoryProviderError("Provide either file_path or payload_text for manual regulatory import.")

        rows: list[dict[str, Any]]
        if ext == ".json":
            loaded = json.loads(txt)
            rows = loaded if isinstance(loaded, list) else loaded.get("observations", [])
        else:
            rows = list(csv.DictReader(io.StringIO(txt)))

        for row in rows:
            sid = str(row.get("series_id") or "").strip()
            obs_d = parse_date_flexible(row.get("observation_date") or row.get("date"))
            val = parse_float_clean(row.get("original_value") if row.get("original_value") is not None else row.get("value"))
            if not sid or obs_d is None or val is None:
                continue
            spec = self.registry.get(sid)
            if spec is None:
                res.warnings.append(f"Skipped unknown series_id in manual import: {sid}")
                continue
            res.observations.append(
                self._make_obs(
                    sid,
                    obs_d,
                    val,
                    source_url=str(row.get("source_url") or source_url),
                    source_provider=provider_id,
                    reporting_scope=str(row.get("reporting_scope") or "") or None,
                    publication_date=parse_date_flexible(row.get("publication_date")) or obs_d,
                    table_reference=str(row.get("table_reference") or "Authorized Manual Import"),
                    checksum_sha256=sha,
                )
            )
        if res.observations:
            res.mark_succeeded("manual_import")
        return res

    def provider_health(self) -> list[RegulatoryProviderHealth]:
        return [
            self.registry.provider_health("rbi_fx"),
            self.registry.provider_health("fbil_reference_rate"),
            self.registry.provider_health("rbi_policy"),
            self.registry.provider_health("rbi_liquidity"),
            self.registry.provider_health("rbi_yields"),
            self.registry.provider_health("rbi_wss"),
            self.registry.provider_health("rbi_sectoral"),
        ]
