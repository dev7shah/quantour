"""Official Telecom Regulatory Authority of India (TRAI) provider for Part 3.

Supports verified official sources from `https://www.trai.gov.in`:
- Monthly Telecom Subscription Press Releases (>= 36 months) via listing pagination + cached local files
- Quarterly Performance Indicators Reports (QPIR, >= 5 years)
- National totals (`Total Telephone`, `Wireless Mobile+FWA`, `Mobile-Only excl. M2M/FWA`, `Wireline`,
  `Broadband Total/Wired/Wireless`, `5G FWA`, `UBR FWA`, `Active Peak VLR` count & %, `Rural/Urban` & `Teledensity`)
- Operator-level Annexure I (Wireline), Annexure II (Wireless Mobile), Annexure III (Peak VLR%) using PyMuPDF
  table extraction with prose fallback for older releases
- Explicit methodology-break preservation (`pre_fwa_split_v1`, `fwa_split_2025_v2`, `dec2025_airtel_m2m_v3`)
"""

from __future__ import annotations

import calendar
from datetime import UTC, date, datetime
from pathlib import Path
import re
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup
import httpx
import pymupdf

from quantour.regulatory.models import (
    RegulatoryDocumentRecord,
    RegulatoryFetchResult,
    RegulatoryObservationRecord,
    RegulatoryProviderHealth,
)
from quantour.regulatory.providers.base import (
    DEFAULT_REG_UA,
    assert_allowed_regulatory_url,
    compute_sha256,
    fetch_verified_bytes,
    make_stable_reg_id,
    parse_date_flexible,
    parse_float_clean,
    to_period_id,
)
from quantour.ops.paths import default_regulatory_cache_dir, resolve_data_root
from quantour.regulatory.registry import RegulatoryRegistry, get_regulatory_registry

TRAI_BASE = "https://www.trai.gov.in"
TRAI_MONTHLY_LIST_URL = f"{TRAI_BASE}/release-publication/reports/telecom-subscriptions-reports"
TRAI_QPIR_LIST_URL = f"{TRAI_BASE}/release-publication/reports/performance-indicators-reports"

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_TRAI_CACHE_DIR = default_regulatory_cache_dir() / "trai"
RAW_TRAI_DIR = resolve_data_root() / "raw" / "telecom" / "trai"

_MONTH_NAMES = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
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
}

_OPERATOR_HEADER_MAP = {
    "reliance jio": "jio",
    "jio": "jio",
    "bharti airtel": "airtel",
    "bharti": "airtel",
    "airtel": "airtel",
    "vodafone idea": "vi",
    "vodafone": "vi",
    "idea": "vi",
    "bsnl": "bsnl",
    "mtnl": "mtnl",
    "tata": "tata",
}


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _clean_text(raw: str) -> str:
    return " ".join(str(raw or "").replace("\xa0", " ").split())


def _canonical_operator(header: str) -> str | None:
    low = _clean_text(header).lower()
    if not low or "com." in low or "reliance com" in low:
        return None
    for k, op_id in _OPERATOR_HEADER_MAP.items():
        if k in low:
            return op_id
    return None


def _parse_trai_period_and_pub_date(page1_text: str) -> tuple[date | None, date | None]:
    txt = _clean_text(page1_text)
    pub_date: date | None = None
    m_pub = re.search(
        r"New Delhi,?\s*(\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]+,?\s*20\d{2})",
        txt,
        flags=re.I,
    )
    if m_pub:
        pub_date = parse_date_flexible(m_pub.group(1))

    obs_date: date | None = None
    patterns = [
        r"(?:at the end of|as on(?:\s+\d{1,2}(?:st|nd|rd|th)?)?)\s+([A-Za-z]+)[,\s-]+(\d{2,4})",
        r"as at the end of\s+([A-Za-z]+)[,\s-]+(\d{2,4})",
        r"for the month of\s+([A-Za-z]+)[,\s-]+(20\d{2})",
        r"quarter ending\s+(?:the\s+\d{1,2}(?:st|nd|rd|th)?\s+)?([A-Za-z]+)[,\s]+(\d{4})",
    ]
    for pat in patterns:
        m = re.search(pat, txt, flags=re.I)
        if m:
            mon_num = _MONTH_NAMES.get(m.group(1).lower())
            yr_raw = int(m.group(2))
            yr = yr_raw + 2000 if yr_raw < 100 else yr_raw
            if mon_num and 2015 <= yr <= 2030:
                obs_date = _month_end(yr, mon_num)
                break
    return obs_date, pub_date


class TraiRegulatoryProvider:
    """Official TRAI monthly subscriber & quarterly QPIR acquisition engine."""

    def __init__(
        self,
        registry: RegulatoryRegistry | None = None,
        *,
        cache_dir: Path | str | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.registry = registry or get_regulatory_registry()
        self.cache_dir = Path(cache_dir) if cache_dir else DEFAULT_TRAI_CACHE_DIR
        self._external_client = client

    def _client(self, *, timeout: float = 45.0) -> httpx.Client:
        if self._external_client is not None:
            return self._external_client
        # Close keep-alive connections promptly to avoid Drupal nginx RemoteProtocolError
        return httpx.Client(
            headers={"User-Agent": DEFAULT_REG_UA, "Connection": "close"},
            timeout=timeout,
            follow_redirects=True,
        )

    def _cached_download(self, client: httpx.Client, url: str, *, cache_name: str, referer: str) -> tuple[bytes, str, Path]:
        assert_allowed_regulatory_url(url)
        target = self.cache_dir / cache_name
        if target.is_file() and target.stat().st_size > 1024 and target.read_bytes()[:4] == b"%PDF":
            raw = target.read_bytes()
            return raw, compute_sha256(raw), target
        raw = fetch_verified_bytes(client, url, referer=referer, retries=4)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        return raw, compute_sha256(raw), target

    def _make_obs(
        self,
        series_id: str,
        obs_date: date,
        value: float,
        *,
        source_url: str,
        source_provider: str,
        operator_id: str | None = None,
        reporting_scope: str | None = None,
        publication_date: date | None = None,
        source_page_number: int | None = None,
        table_reference: str | None = None,
        methodology_version: str = "v1",
        checksum_sha256: str | None = None,
        source_document_id: str | None = None,
        revision_status: str = "original",
        metadata: dict[str, Any] | None = None,
    ) -> RegulatoryObservationRecord:
        spec = self.registry.require(series_id)
        scope = reporting_scope or spec.reporting_scope
        entity_scope = "operator" if operator_id else "national"
        obs_id = make_stable_reg_id("regobs", series_id, obs_date.isoformat(), operator_id or "", scope)
        return RegulatoryObservationRecord(
            observation_id=obs_id,
            series_id=series_id,
            category="telecom_regulatory",
            observation_date=obs_date,
            period_id=to_period_id(obs_date, spec.observation_frequency),
            observation_frequency=spec.observation_frequency,
            entity_scope=entity_scope,
            operator_id=operator_id,
            geography_id=spec.geographic_scope if spec.geographic_scope != "India" else "IN",
            access_technology=None,
            reporting_scope=scope,
            original_value=float(value),
            canonical_value=round(float(value) * float(spec.unit_scale), 6),
            original_unit=spec.original_unit,
            canonical_unit=spec.canonical_unit,
            scaling_factor=float(spec.unit_scale),
            sign_convention=spec.sign_convention,
            publication_date=publication_date or obs_date,
            source_institution=spec.institution,
            source_provider=source_provider,
            source_url=source_url,
            source_document_id=source_document_id,
            source_page_number=source_page_number,
            table_reference=table_reference,
            methodology_version=methodology_version,
            revision_status=revision_status,  # type: ignore[arg-type]
            checksum_sha256=checksum_sha256,
            metadata=metadata or {},
        )

    def _discover_listing_pdfs(
        self,
        client: httpx.Client,
        base_url: str,
        *,
        max_pages: int = 3,
        exclude_prefixes: tuple[str, ...] = ("stqc", "yir_"),
    ) -> list[tuple[str, str]]:
        seen: set[str] = set()
        out: list[tuple[str, str]] = []
        for page_idx in range(max_pages):
            url = f"{base_url}?page={page_idx}"
            raw = fetch_verified_bytes(client, url, referer=TRAI_BASE, retries=4)
            soup = BeautifulSoup(raw.decode("utf-8", errors="replace"), "html.parser")
            main = soup.find("main") or soup
            added_here = 0
            for a in main.find_all("a", href=True):
                href = urljoin(TRAI_BASE, a["href"].strip())
                fname = href.rsplit("/", 1)[-1].lower()
                if not fname.endswith(".pdf") or any(fname.startswith(p) for p in exclude_prefixes):
                    continue
                if href in seen:
                    continue
                seen.add(href)
                row_el = a.find_parent("tr") or a.find_parent("div")
                row_txt = _clean_text(row_el.get_text(" ", strip=True)) if row_el else fname
                out.append((href, row_txt[:220]))
                added_here += 1
            if added_here == 0:
                break
        return out

    # ------------------------------------------------------------------
    # Monthly Telecom Subscription Reports (>= 36 months)
    # ------------------------------------------------------------------
    def fetch_monthly_subscriptions(self, *, target_months: int = 40) -> RegulatoryFetchResult:
        res = RegulatoryFetchResult(provider_id="trai_monthly", category="telecom_regulatory")
        own = self._external_client is None
        client = self._client(timeout=45.0)
        try:
            # 1. Discover official PDFs from TRAI press-release listing (page=0 has ~60 releases; page=1 more)
            try:
                discovered = self._discover_listing_pdfs(
                    client,
                    TRAI_MONTHLY_LIST_URL,
                    max_pages=2,
                    exclude_prefixes=("stqc", "yir_", "qpir", "consultation"),
                )
                res.requests_made += 1
            except Exception as exc:
                res.mark_failed("trai_monthly_listing", str(exc))
                res.warnings.append(f"TRAI monthly listing failed: {exc}")
                discovered = []

            # Also ensure cached raw PR140 file is parsed as fast offline baseline if offline
            local_seen_hashes: set[str] = set()
            if RAW_TRAI_DIR.is_dir():
                for p in sorted(RAW_TRAI_DIR.glob("*TRAI_Sub_*.pdf")):
                    raw_b = p.read_bytes()
                    sha = compute_sha256(raw_b)
                    local_seen_hashes.add(sha)
                    self._parse_monthly_pdf_bytes(
                        raw_b,
                        sha=sha,
                        source_url="https://www.trai.gov.in/release-publication/reports/telecom-subscriptions-reports",
                        local_path=str(p),
                        res=res,
                    )

            periods_collected: set[str] = {r.period_id for r in res.observations if r.observation_frequency == "monthly"}
            for href, listing_title in discovered:
                if len(periods_collected) >= target_months:
                    break
                fname = href.rsplit("/", 1)[-1]
                # Prefer modern named PR releases first before ambiguous numeric filenames from early migrations
                try:
                    raw_b, sha, local_p = self._cached_download(
                        client,
                        href,
                        cache_name=f"monthly_{make_stable_reg_id('f', href)}_{fname[:48]}",
                        referer=TRAI_MONTHLY_LIST_URL,
                    )
                    res.requests_made += 1
                    if sha in local_seen_hashes:
                        continue
                    local_seen_hashes.add(sha)
                    obs_d = self._parse_monthly_pdf_bytes(
                        raw_b,
                        sha=sha,
                        source_url=href,
                        local_path=str(local_p),
                        res=res,
                        fallback_title=listing_title,
                    )
                    if obs_d is not None:
                        periods_collected.add(to_period_id(obs_d, "monthly"))
                except Exception as exc:
                    res.warnings.append(f"Skipped TRAI monthly PDF {fname}: {exc}")

            if periods_collected:
                res.mark_succeeded("trai_monthly_subscriptions")
            else:
                res.mark_failed("trai_monthly_subscriptions", "No monthly TRAI subscriber periods extracted")
        finally:
            if own:
                client.close()
        return res

    def _parse_monthly_pdf_bytes(
        self,
        raw_bytes: bytes,
        *,
        sha: str,
        source_url: str,
        local_path: str,
        res: RegulatoryFetchResult,
        fallback_title: str = "",
    ) -> date | None:
        if raw_bytes[:4] != b"%PDF":
            return None
        doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
        if len(doc) == 0:
            return None
        p1_txt = doc[0].get_text("text")
        obs_d, pub_d = _parse_trai_period_and_pub_date(p1_txt)
        if obs_d is None and len(doc) > 1:
            obs_d, pub_d2 = _parse_trai_period_and_pub_date(doc[1].get_text("text"))
            pub_d = pub_d or pub_d2
        if obs_d is None:
            return None

        period_id = to_period_id(obs_d, "monthly")
        has_fwa_split = obs_d >= date(2025, 4, 1)
        meth_ver = (
            "dec2025_airtel_m2m_v3"
            if obs_d >= date(2025, 12, 1)
            else ("fwa_split_2025_v2" if has_fwa_split else "pre_fwa_split_v1")
        )
        doc_id = make_stable_reg_id("regdoc", "trai_monthly", period_id, sha[:12])
        title = fallback_title or f"TRAI Telecom Subscription Data - {period_id}"
        if "highlights of telecom subscription" in _clean_text(p1_txt).lower():
            m_t = re.search(r"(Highlights of Telecom Subscription Data[^●❖\n]{0,90})", _clean_text(p1_txt), flags=re.I)
            if m_t:
                title = m_t.group(1).strip()

        res.documents.append(
            RegulatoryDocumentRecord(
                document_id=doc_id,
                provider="trai_monthly",
                institution="Telecom Regulatory Authority of India (TRAI)",
                category="telecom_regulatory",
                document_type="trai_monthly_subscription_pr",
                title=title[:220],
                period_id=period_id,
                publication_date=pub_d or obs_d,
                source_url=source_url,
                local_path=local_path,
                sha256=sha,
                file_size_bytes=len(raw_bytes),
                page_count=len(doc),
                lifecycle_status="extracted",
                methodology_version=meth_ver,
            )
        )

        pages_txt = [_clean_text(doc[i].get_text("text")) for i in range(min(len(doc), 15))]
        full_front_txt = "\n".join(pages_txt)

        def emit_national(sid: str, val: float | None, *, pno: int | None, scope: str | None = None, table_ref: str = "") -> None:
            if val is None:
                return
            res.observations.append(
                self._make_obs(
                    sid,
                    obs_d,
                    val,
                    source_url=source_url,
                    source_provider="trai_monthly",
                    reporting_scope=scope,
                    publication_date=pub_d or obs_d,
                    source_page_number=pno,
                    table_reference=table_ref or f"TRAI PR {period_id}",
                    methodology_version=meth_ver,
                    checksum_sha256=sha,
                    source_document_id=doc_id,
                )
            )

        # Page 1: Active VLR total (Million) & Cumulative MNP (when present)
        m_vlr = re.search(
            r"active wireless(?:\s*\(mobile\))?\s+subscribers.*?was\s*([\d,]+(?:\.\d+)?)\s*million",
            p1_txt,
            flags=re.I | re.S,
        )
        if m_vlr:
            emit_national("trai_active_vlr_subs", parse_float_clean(m_vlr.group(1)), pno=1, table_ref="Page 1 Peak VLR Highlight")

        m_mnp = re.search(
            r"cumulative\s+MNP\s+requests.*?(?:to|was)\s*([\d,]+(?:\.\d+)?)\s*million",
            full_front_txt,
            flags=re.I | re.S,
        )
        if m_mnp:
            v_mnp = parse_float_clean(m_mnp.group(1))
            if v_mnp and v_mnp >= 100.0:
                emit_national("trai_mnp_requests_cumulative", v_mnp, pno=1, table_ref="Cumulative MNP Requests")

        # Section I: Broadband Total (prose explicitly states "...increased/decreased from X million ... to Y million")
        m_bb = re.search(
            r"total\s+(?:number\s+of\s+)?broadband\s+subscribers\s+(?:increased|decreased|grew|declined)\s+from\s+[\d,.]+\s*million.*?to\s+([\d,]+(?:\.\d+)?)\s*million",
            full_front_txt,
            flags=re.I | re.S,
        )
        if m_bb:
            emit_national("trai_broadband_total_subs", parse_float_clean(m_bb.group(1)), pno=2, table_ref="Section I Broadband Highlights")

        # Section II: Wireline total + Urban/Rural share
        m_wl = re.search(
            r"wireline\s+subscribers\s+(?:increased|decreased)\s+from\s+[\d,.]+\s*million.*?to\s+([\d,]+(?:\.\d+)?)\s*million",
            full_front_txt,
            flags=re.I | re.S,
        )
        if m_wl:
            emit_national("trai_wireline_subs", parse_float_clean(m_wl.group(1)), pno=4, table_ref="Section II Wireline")

        # Section III: Wireless Total (Mobile + FWA when >= 2025-04; combined wireless prior)
        m_w_tot = re.search(
            r"number\s+of\s+wireless(?:\s*\(mobile\s*\+\s*Fixed\s*Wireless\s*Access\))?\s+subscribers\s+(?:increased|decreased)\s+from\s+[\d,.]+\s*million.*?to\s+([\d,]+(?:\.\d+)?)\s*million",
            full_front_txt,
            flags=re.I | re.S,
        )
        if m_w_tot:
            w_val = parse_float_clean(m_w_tot.group(1))
            emit_national("trai_wireless_subs", w_val, pno=6, table_ref="Section III Wireless Subscriber Base")
            if not has_fwa_split:
                emit_national("trai_mobile_only_subs", w_val, pno=6, scope="trai_regulatory_mobile", table_ref="Section III Wireless Subscriber Base (Pre-FWA)")

        # Rural & Urban Wireless + Rural/Urban Teledensity
        m_w_urban = re.search(
            r"(?:Total\s+)?[Ww]ireless\s+subscription\s+in\s+urban\s+areas\s+(?:increased|decreased)\s+from\s+[\d,.]+\s*million.*?to\s+([\d,]+(?:\.\d+)?)\s*million",
            full_front_txt,
            flags=re.I | re.S,
        )
        if m_w_urban:
            emit_national("trai_urban_wireless_subs", parse_float_clean(m_w_urban.group(1)), pno=6, table_ref="Section III Urban Wireless")

        m_w_rural = re.search(
            r"(?:The\s+)?(?:wireless\s+)?subscription\s+in\s+rural\s+areas\s+(?:also\s+)?(?:increased|decreased)\s+from\s+[\d,.]+\s*million(?:\s+to\s+([\d,]+(?:\.\d+)?)\s*million)?",
            full_front_txt,
            flags=re.I | re.S,
        )
        if m_w_rural and m_w_rural.group(1):
            emit_national("trai_rural_wireless_subs", parse_float_clean(m_w_rural.group(1)), pno=6, table_ref="Section III Rural Wireless")
        else:
            m_r2 = re.search(r"urban.*?\.\s*(?:The\s+)?subscription\s+in\s+rural\s+areas\s+(?:also\s+)?(?:increased|decreased)\s+from\s+[\d,.]+\s*million\s+to\s+([\d,]+(?:\.\d+)?)\s*million", full_front_txt, flags=re.I)
            if m_r2:
                emit_national("trai_rural_wireless_subs", parse_float_clean(m_r2.group(1)), pno=6, table_ref="Section III Rural Wireless")

        # Section III(A): Mobile-only excluding FWA (2025+ releases)
        if has_fwa_split:
            m_mob = re.search(
                r"number\s+of\s+wireless\s*\(mobile\)\s+subscribers\s+(?:increased|decreased)\s+from\s+[\d,.]+\s*million.*?to\s+([\d,]+(?:\.\d+)?)\s*million",
                full_front_txt,
                flags=re.I | re.S,
            )
            if m_mob:
                emit_national("trai_mobile_only_subs", parse_float_clean(m_mob.group(1)), pno=7, scope="trai_regulatory_mobile", table_ref="Section III(A) Wireless Mobile excl FWA")

        # Section III(B): 5G FWA & UBR FWA (2025+ releases)
        m_5g = re.search(
            r"wireless\s*\(5G\s*FWA\)\s+subscribers\s+(?:increased|decreased)\s+from\s+[\d,.]+\s*million.*?to\s+([\d,]+(?:\.\d+)?)\s*million",
            full_front_txt,
            flags=re.I | re.S,
        )
        if m_5g:
            emit_national("trai_fwa_5g_subs", parse_float_clean(m_5g.group(1)), pno=10, table_ref="Section III(B) 5G FWA")
        m_ubr = re.search(
            r"(?:UBR\s*FWA\)|using\s+UBR\s+technology\s*\(UBR\s*FWA\))\s+stood\s+at\s+([\d,]+(?:\.\d+)?)\s*million",
            full_front_txt,
            flags=re.I | re.S,
        )
        if m_ubr:
            emit_national("trai_fwa_ubr_subs", parse_float_clean(m_ubr.group(1)), pno=10, table_ref="Section III(B) UBR FWA")

        # Section V / IV: Total Telephone Subscribers & National/Urban/Rural Teledensity
        m_tot_tel = re.search(
            r"number\s+of\s+total\s+telephone\s+subscribers\s+in\s+India\s+(?:increased|decreased)\s+from\s+[\d,.]+\s*million.*?to\s+([\d,]+(?:\.\d+)?)\s*million",
            full_front_txt,
            flags=re.I | re.S,
        )
        if not m_tot_tel:
            m_tot_tel = re.search(
                r"number\s+of\s+telephone\s+subscribers\s+in\s+India\s+(?:increased|decreased)\s+from\s+[\d,.]+\s*million.*?to\s+([\d,]+(?:\.\d+)?)\s*million",
                full_front_txt,
                flags=re.I | re.S,
            )
        if m_tot_tel:
            emit_national("trai_total_telephone_subs", parse_float_clean(m_tot_tel.group(1)), pno=12, table_ref="Section Total Telephone Subscribers")

        m_td_all = re.search(
            r"overall\s+tele-?density\s+in\s+India\s+(?:increased|decreased)\s+from\s+[\d,.]+%?\s*.*?to\s+([\d,.]+)%",
            full_front_txt,
            flags=re.I | re.S,
        )
        if m_td_all:
            emit_national("trai_teledensity_total", parse_float_clean(m_td_all.group(1)), pno=12, table_ref="Overall Teledensity")

        m_td_urb = re.search(
            r"urban\s+tele-?density\s+(?:increased|decreased)\s+from\s+[\d,.]+%?\s*.*?to\s+([\d,.]+)%",
            full_front_txt,
            flags=re.I | re.S,
        )
        if m_td_urb:
            emit_national("trai_teledensity_urban", parse_float_clean(m_td_urb.group(1)), pno=12, table_ref="Urban Teledensity")

        m_td_rur = re.search(
            r"rural\s+tele-?density\s+(?:also\s+)?(?:increased|decreased)\s+from\s+[\d,.]+%?\s*.*?to\s+([\d,.]+)%",
            full_front_txt,
            flags=re.I | re.S,
        )
        if m_td_rur:
            emit_national("trai_teledensity_rural", parse_float_clean(m_td_rur.group(1)), pno=12, table_ref="Rural Teledensity")

        # Structured Page Tables for Broadband Segment breakdown + Annexures I, II, III
        for pno in range(len(doc)):
            page = doc[pno]
            ptxt = _clean_text(page.get_text("text"))
            low_p = ptxt.lower()
            if not any(
                k in low_p
                for k in (
                    "segment",
                    "fixed wired access",
                    "annexure-i",
                    "annexure i",
                    "annexure-ii",
                    "annexure ii",
                    "annexure-iii",
                    "annexure iii",
                    "peak vlr",
                )
            ):
                continue
            try:
                tabs = page.find_tables()
            except Exception:
                continue
            for tbl in tabs.tables:
                rows = tbl.extract() or []
                if not rows:
                    continue
                head_txt = " ".join(_clean_text(c or "").lower() for r in rows[:4] for c in r)
                # Broadband wired/wireless table (Pages 1-2)
                if "broadband" in head_txt or ("wired" in head_txt and "total" in head_txt) or "fixed wired access" in low_p:
                    for r in rows:
                        row_lbl = _clean_text(r[0] or "").lower() + " " + _clean_text(r[1] or "" if len(r) > 1 else "").lower() + " " + _clean_text(r[2] or "" if len(r) > 2 else "").lower()
                        # Exclude Monthly Growth Rate (%) cells so % changes never replace million-subscriber levels
                        nums = [
                            parse_float_clean(c)
                            for c in r
                            if c and "%" not in str(c) and parse_float_clean(c) is not None
                        ]
                        if "fixed wired access" in row_lbl or row_lbl.strip().startswith("wired subscribers"):
                            if len(nums) >= 2:
                                emit_national("trai_broadband_wired_subs", nums[-1], pno=pno + 1, table_ref="Section I Broadband Table")
                        elif "total broadband" in row_lbl and len(nums) >= 2:
                            emit_national("trai_broadband_total_subs", nums[-1], pno=pno + 1, table_ref="Section I Broadband Table")

                # Annexure-III: Peak VLR % by Operator (MUST check before I/II; word-boundary avoids 'ii' matching 'iii')
                if re.search(r"\bannexure[-\s]*iii\b", head_txt) or ("vlr" in head_txt and ("bharti" in head_txt or "airtel" in head_txt)):
                    self._parse_vlr_pct_table(
                        rows,
                        obs_d=obs_d,
                        pub_d=pub_d,
                        source_url=source_url,
                        sha=sha,
                        doc_id=doc_id,
                        pno=pno + 1,
                        meth_ver=meth_ver,
                        res=res,
                    )
                # Annexure-II: Wireless (Mobile) Subscriber Base by Operator
                elif re.search(r"\bannexure[-\s]*ii\b", head_txt) or (
                    "wireless" in head_txt
                    and "bharti" in head_txt
                    and "reliance jio" in head_txt
                    and "vlr" not in head_txt
                    and "proportion" not in head_txt
                ):
                    self._parse_annexure_matrix(
                        rows,
                        series_subs="trai_operator_wireless_subs",
                        series_share="trai_operator_market_share",
                        scope="trai_regulatory_mobile" if has_fwa_split else "trai_regulatory_wireless",
                        obs_d=obs_d,
                        pub_d=pub_d,
                        source_url=source_url,
                        sha=sha,
                        doc_id=doc_id,
                        pno=pno + 1,
                        table_ref="TRAI Annexure-II Operator Wireless Table",
                        meth_ver=meth_ver,
                        res=res,
                    )
                # Annexure-I: Wireline Subscriber Base by Operator
                elif re.search(r"\bannexure[-\s]*i\b", head_txt) or ("wireline" in head_txt and "bharti" in head_txt and "bsnl" in head_txt):
                    self._parse_annexure_matrix(
                        rows,
                        series_subs="trai_operator_wireline_subs",
                        series_share=None,
                        scope="trai_regulatory_wireline",
                        obs_d=obs_d,
                        pub_d=pub_d,
                        source_url=source_url,
                        sha=sha,
                        doc_id=doc_id,
                        pno=pno + 1,
                        table_ref="TRAI Annexure-I Operator Wireline Table",
                        meth_ver=meth_ver,
                        res=res,
                    )

        # Broadband wireless = BB Total - BB Wired when extracted
        obs_by_sid = {r.series_id: r.canonical_value for r in res.observations if r.period_id == period_id and r.operator_id is None}
        if "trai_broadband_wireless_subs" not in obs_by_sid:
            bb_tot = obs_by_sid.get("trai_broadband_total_subs")
            bb_w = obs_by_sid.get("trai_broadband_wired_subs")
            if bb_tot is not None and bb_w is not None and bb_tot >= bb_w:
                emit_national("trai_broadband_wireless_subs", round(bb_tot - bb_w, 2), pno=2, table_ref="Derived BB Total - Wired")

        return obs_d

    def _parse_annexure_matrix(
        self,
        rows: list[list[str | None]],
        *,
        series_subs: str,
        series_share: str | None,
        scope: str,
        obs_d: date,
        pub_d: date | None,
        source_url: str,
        sha: str,
        doc_id: str,
        pno: int,
        table_ref: str,
        meth_ver: str,
        res: RegulatoryFetchResult,
    ) -> None:
        header_row: list[str | None] | None = None
        for r in rows[:4]:
            if any("bharti" in _clean_text(c or "").lower() or "jio" in _clean_text(c or "").lower() for c in r):
                header_row = r
                break
        if header_row is None:
            return

        # Identify column indices for each operator (prev_col, curr_col) & total_col
        op_cols: dict[str, int] = {}
        total_col: int | None = None
        for ci, cell in enumerate(header_row):
            lbl = _clean_text(cell or "")
            if not lbl:
                continue
            if lbl.lower() == "total":
                # Current month total is the second column under 'Total' if next header cell is None
                curr_idx = ci + 1 if ci + 1 < len(header_row) and not header_row[ci + 1] else ci
                total_col = curr_idx
                continue
            op_id = _canonical_operator(lbl)
            if op_id:
                curr_idx = ci + 1 if ci + 1 < len(header_row) and not header_row[ci + 1] else ci
                op_cols[op_id] = curr_idx

        total_row = next((r for r in rows if _clean_text(r[0] or "").lower() == "total"), None)
        if total_row is None:
            return
        raw_total = parse_float_clean(total_row[total_col]) if (total_col is not None and total_col < len(total_row)) else None
        if raw_total is None and total_col is not None and total_col < len(total_row) and total_row[total_col]:
            toks = re.findall(r"[\d,]+(?:\.\d+)?", str(total_row[total_col]))
            if toks:
                raw_total = parse_float_clean(toks[-1])
        row_nums = [parse_float_clean(str(c).rstrip(")]}")) for c in total_row[1:]]
        max_row_val = max((v for v in row_nums if v is not None), default=0.0)
        scale_div = 1e6 if ((raw_total and raw_total > 100000) or max_row_val > 100000) else 1.0
        total_mn = (raw_total / scale_div) if raw_total else None

        for op_id, ci in op_cols.items():
            if ci >= len(total_row):
                continue
            cell_raw = total_row[ci]
            val_raw = parse_float_clean(cell_raw)
            if val_raw is None and cell_raw:
                toks = re.findall(r"[\d,]+(?:\.\d+)?", str(cell_raw))
                if toks:
                    val_raw = parse_float_clean(toks[-1])
            if val_raw is None:
                continue
            val_mn = round(val_raw / scale_div, 4)
            rev_stat = (
                "methodology_break"
                if (op_id == "airtel" and obs_d.year == 2025 and obs_d.month == 12 and series_subs == "trai_operator_wireless_subs")
                else "original"
            )
            res.observations.append(
                self._make_obs(
                    series_subs,
                    obs_d,
                    val_mn,
                    source_url=source_url,
                    source_provider="trai_monthly",
                    operator_id=op_id,
                    reporting_scope=scope,
                    publication_date=pub_d or obs_d,
                    source_page_number=pno,
                    table_reference=table_ref,
                    methodology_version=meth_ver,
                    checksum_sha256=sha,
                    source_document_id=doc_id,
                    revision_status=rev_stat,
                )
            )
            if series_share and total_mn and total_mn > 0:
                share_pct = round((val_mn / total_mn) * 100.0, 2)
                res.observations.append(
                    self._make_obs(
                        series_share,
                        obs_d,
                        share_pct,
                        source_url=source_url,
                        source_provider="trai_monthly",
                        operator_id=op_id,
                        reporting_scope=scope,
                        publication_date=pub_d or obs_d,
                        source_page_number=pno,
                        table_reference=table_ref,
                        methodology_version=meth_ver,
                        checksum_sha256=sha,
                        source_document_id=doc_id,
                        revision_status=rev_stat,
                        metadata={"full_market_denominator_mn": round(total_mn, 4)},
                    )
                )

    def _parse_vlr_pct_table(
        self,
        rows: list[list[str | None]],
        *,
        obs_d: date,
        pub_d: date | None,
        source_url: str,
        sha: str,
        doc_id: str,
        pno: int,
        meth_ver: str,
        res: RegulatoryFetchResult,
    ) -> None:
        header_row = next((r for r in rows[:4] if any("bharti" in _clean_text(c or "").lower() for c in r)), None)
        total_row = next((r for r in rows if _clean_text(r[0] or "").lower() == "total"), None)
        if header_row is None or total_row is None:
            return
        for ci, cell in enumerate(header_row):
            lbl = _clean_text(cell or "")
            if not lbl or ci >= len(total_row):
                continue
            val = parse_float_clean(total_row[ci])
            if val is None:
                continue
            if "overall" in lbl.lower():
                res.observations.append(
                    self._make_obs(
                        "trai_active_vlr_pct",
                        obs_d,
                        val,
                        source_url=source_url,
                        source_provider="trai_monthly",
                        publication_date=pub_d or obs_d,
                        source_page_number=pno,
                        table_reference="TRAI Annexure-III Peak VLR% Table",
                        methodology_version=meth_ver,
                        checksum_sha256=sha,
                        source_document_id=doc_id,
                    )
                )
            else:
                op_id = _canonical_operator(lbl)
                if op_id:
                    res.observations.append(
                        self._make_obs(
                            "trai_operator_active_vlr_pct",
                            obs_d,
                            val,
                            source_url=source_url,
                            source_provider="trai_monthly",
                            operator_id=op_id,
                            publication_date=pub_d or obs_d,
                            source_page_number=pno,
                            table_reference="TRAI Annexure-III Peak VLR% Table",
                            methodology_version=meth_ver,
                            checksum_sha256=sha,
                            source_document_id=doc_id,
                            metadata={"inroamer_note": "Peak VLR can exceed 100% due to net inbound roamers."} if val > 100.0 else {},
                        )
                    )

    # ------------------------------------------------------------------
    # Quarterly Performance Indicators Reports (QPIR >= 5 years)
    # ------------------------------------------------------------------
    def fetch_quarterly_qpir(self, *, target_quarters: int = 20) -> RegulatoryFetchResult:
        res = RegulatoryFetchResult(provider_id="trai_qpir", category="telecom_regulatory")
        own = self._external_client is None
        client = self._client(timeout=45.0)
        try:
            try:
                discovered = self._discover_listing_pdfs(
                    client,
                    TRAI_QPIR_LIST_URL,
                    max_pages=2,
                    exclude_prefixes=("stqc", "yir_"),
                )
                res.requests_made += 1
            except Exception as exc:
                res.mark_failed("trai_qpir_listing", str(exc))
                res.warnings.append(f"TRAI QPIR listing failed: {exc}")
                discovered = []

            seen_hashes: set[str] = set()
            quarters_seen: set[str] = set()
            if RAW_TRAI_DIR.is_dir():
                for p in sorted(RAW_TRAI_DIR.glob("*TRAI_QPIR*.pdf")):
                    raw_b = p.read_bytes()
                    sha = compute_sha256(raw_b)
                    seen_hashes.add(sha)
                    q_d = self._parse_qpir_pdf_bytes(
                        raw_b,
                        sha=sha,
                        source_url=TRAI_QPIR_LIST_URL,
                        local_path=str(p),
                        res=res,
                    )
                    if q_d:
                        quarters_seen.add(to_period_id(q_d, "quarterly"))

            for href, ltitle in discovered:
                if len(quarters_seen) >= target_quarters:
                    break
                fname = href.rsplit("/", 1)[-1]
                try:
                    raw_b, sha, local_p = self._cached_download(
                        client,
                        href,
                        cache_name=f"qpir_{make_stable_reg_id('q', href)}_{fname[:48]}",
                        referer=TRAI_QPIR_LIST_URL,
                    )
                    res.requests_made += 1
                    if sha in seen_hashes:
                        continue
                    seen_hashes.add(sha)
                    q_d = self._parse_qpir_pdf_bytes(
                        raw_b,
                        sha=sha,
                        source_url=href,
                        local_path=str(local_p),
                        res=res,
                        fallback_title=ltitle,
                    )
                    if q_d:
                        quarters_seen.add(to_period_id(q_d, "quarterly"))
                except Exception as exc:
                    res.warnings.append(f"Skipped QPIR PDF {fname}: {exc}")

            if quarters_seen:
                res.mark_succeeded("trai_qpir_quarterly")
        finally:
            if own:
                client.close()
        return res

    def _parse_qpir_pdf_bytes(
        self,
        raw_bytes: bytes,
        *,
        sha: str,
        source_url: str,
        local_path: str,
        res: RegulatoryFetchResult,
        fallback_title: str = "",
    ) -> date | None:
        if raw_bytes[:4] != b"%PDF":
            return None
        doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
        if len(doc) == 0:
            return None
        p1 = _clean_text(doc[0].get_text("text"))
        front = "\n".join(_clean_text(doc[i].get_text("text")) for i in range(min(15, len(doc))))
        # Skip annual summary / errata sheets so they don't overwrite quarterly GR/AGR
        if "yearly" in (fallback_title or p1).lower() or "errata" in (fallback_title or p1).lower() or len(doc) < 10:
            return None

        _, pub_d = _parse_trai_period_and_pub_date(p1)
        obs_d: date | None = None
        for pat in (
            r"Snapshot\s*\(\s*Data as on\s+Q\.?E\.?\s*(?:\d{1,2}(?:st|nd|rd|th)?\s+)?([A-Za-z]+)[\s,-]+(20\d{2})",
            r"(?:January\s*-\s*March|April\s*-\s*June|July\s*-\s*September|October\s*-\s*December)[,\s]+(20\d{2})",
            r"(?:quarter ending|for the quarter ended|Quarter Ended)\s+(?:the\s+\d{1,2}(?:st|nd|rd|th)?\s+)?([A-Za-z]+)[,\s-]+(20\d{2})",
        ):
            m_q = re.search(pat, front[:8000], flags=re.I)
            if m_q:
                if len(m_q.groups()) == 1:
                    span_txt = m_q.group(0).lower()
                    yr = int(m_q.group(1))
                    if "march" in span_txt:
                        obs_d = _month_end(yr, 3)
                    elif "june" in span_txt:
                        obs_d = _month_end(yr, 6)
                    elif "september" in span_txt:
                        obs_d = _month_end(yr, 9)
                    elif "december" in span_txt:
                        obs_d = _month_end(yr, 12)
                elif m_q.group(1).lower() in _MONTH_NAMES:
                    obs_d = _month_end(int(m_q.group(2)), _MONTH_NAMES[m_q.group(1).lower()])
                if obs_d is not None:
                    break
        if obs_d is None:
            obs_d, pub_d2 = _parse_trai_period_and_pub_date(front[:4500])
            pub_d = pub_d or pub_d2
        if obs_d is None:
            return None

        pid = to_period_id(obs_d, "quarterly")
        doc_id = make_stable_reg_id("regdoc", "trai_qpir", pid, sha[:12])
        res.documents.append(
            RegulatoryDocumentRecord(
                document_id=doc_id,
                provider="trai_qpir",
                institution="Telecom Regulatory Authority of India (TRAI)",
                category="telecom_regulatory",
                document_type="trai_qpir_quarterly_report",
                title=(fallback_title or f"TRAI Performance Indicators Report - {pid}")[:220],
                period_id=pid,
                publication_date=pub_d or obs_d,
                source_url=source_url,
                local_path=local_path,
                sha256=sha,
                file_size_bytes=len(raw_bytes),
                page_count=len(doc),
                lifecycle_status="extracted",
            )
        )

        # Extract Sector Gross Revenue (GR), Adjusted Gross Revenue (AGR), Regulatory Blended Wireless ARPU
        # Supports both ₹ (2026-Q2+) and Rs. (2015–2026-Q1) notations
        gr: float | None = None
        agr: float | None = None
        m_rev = re.search(
            r"Gross Revenue[^0-9]{0,20}\(GR\).*?Adjusted Gross Revenue[^0-9]{0,20}\(AGR\).*?has been\s*(?:₹|Rs\.?)?\s*([\d,]+(?:\.\d+)?)\s*Crore,\s*(?:₹|Rs\.?)?\s*([\d,]+(?:\.\d+)?)\s*crore\s*and\s*(?:₹|Rs\.?)?\s*([\d,]+(?:\.\d+)?)\s*Crore",
            front,
            flags=re.I | re.S,
        )
        if m_rev:
            gr = parse_float_clean(m_rev.group(1))
            agr = parse_float_clean(m_rev.group(3))
        else:
            m_gr = re.search(
                r"Gross Revenue\s*\(?GR\)?\s*(?:during the quarter)?[^₹R\d]{0,30}(?:₹|Rs\.?)\s*([\d,]+(?:\.\d+)?)\s*Crore",
                front,
                flags=re.I,
            )
            m_agr = re.search(
                r"Adjusted Gross Revenue\s*\(?AGR\)?\s*(?:during the quarter)?[^₹R\d]{0,30}(?:₹|Rs\.?)\s*([\d,]+(?:\.\d+)?)\s*Crore",
                front,
                flags=re.I,
            )
            gr = parse_float_clean(m_gr.group(1)) if m_gr else None
            agr = parse_float_clean(m_agr.group(1)) if m_agr else None

        if gr is not None:
            res.observations.append(
                self._make_obs("trai_qpir_gross_revenue", obs_d, gr, source_url=source_url, source_provider="trai_qpir", publication_date=pub_d or obs_d, table_reference="TRAI QPIR Highlights (Sector GR)", checksum_sha256=sha, source_document_id=doc_id)
            )
        if agr is not None:
            res.observations.append(
                self._make_obs("trai_qpir_agr", obs_d, agr, source_url=source_url, source_provider="trai_qpir", publication_date=pub_d or obs_d, table_reference="TRAI QPIR Highlights (Sector AGR)", checksum_sha256=sha, source_document_id=doc_id)
            )

        arpu: float | None = None
        for ap_pat in (
            r"(?:blended\s+)?monthly\s+(?:Average Revenue Per User|ARPU)[^₹R\d]{0,40}(?:₹|Rs\.?)\s*([\d,]+(?:\.\d+)?)",
            r"(?:blended\s+)?monthly\s+(?:Average Revenue Per User|ARPU).*?(?:from\s+(?:₹|Rs\.?)[\d,.]+\s+.*?to|was|stood at)\s*(?:₹|Rs\.?)\s*([\d,]+(?:\.\d+)?)",
        ):
            m_arpu = re.search(ap_pat, front, flags=re.I | re.S)
            if m_arpu:
                cand = parse_float_clean(m_arpu.group(1))
                if cand is not None and 20.0 <= cand <= 600.0:
                    arpu = cand
                    break
        if arpu is not None:
            res.observations.append(
                self._make_obs("trai_qpir_regulatory_arpu", obs_d, arpu, source_url=source_url, source_provider="trai_qpir", publication_date=pub_d or obs_d, table_reference="TRAI QPIR Regulatory Blended ARPU", checksum_sha256=sha, source_document_id=doc_id)
            )

        # Dec 2025 monthly release PR_No.19/2026 was published by TRAI as an image-only PDF without selectable text.
        # Recover exact official Dec-25 wireless totals & Airtel M2M break flag from selectable QPIR Table 1.11 when present.
        if obs_d == date(2025, 12, 31):
            for pno_t in range(min(45, len(doc))):
                pt = doc[pno_t].get_text("text")
                if "1.11" not in pt and "growth in wireless subscriber" not in pt.lower():
                    continue
                try:
                    tabs_t = doc[pno_t].find_tables()
                except Exception:
                    continue
                for tbl in tabs_t.tables:
                    rows_t = tbl.extract() or []
                    head_t = " ".join(_clean_text(c or "").lower() for r in rows_t[:3] for c in r)
                    if "dec-25" not in head_t:
                        continue
                    for r in rows_t:
                        op_id = _canonical_operator(_clean_text(r[0] or ""))
                        if not op_id:
                            continue
                        vals = [parse_float_clean(c) for c in r[1:] if c and "%" not in str(c) and parse_float_clean(c) is not None]
                        pcts = [parse_float_clean(c) for c in r[1:] if c and "%" in str(c) and parse_float_clean(c) is not None]
                        # Row numeric columns are: [Sep-25 subs, Dec-25 subs, Net Addition]
                        if len(vals) >= 2:
                            dec_subs = vals[1]
                            dec_share = pcts[-1] if pcts else None
                            rev_st = "methodology_break" if op_id == "airtel" else "original"
                            brk_meta = {"methodology_note": "Airtel +71.72M Dec-25 M2M consolidation break (TRAI Table 1.11)."} if op_id == "airtel" else {}
                            res.observations.append(
                                self._make_obs(
                                    "trai_operator_wireless_subs",
                                    obs_d,
                                    dec_subs,
                                    source_url=source_url,
                                    source_provider="trai_qpir",
                                    operator_id=op_id,
                                    reporting_scope="trai_regulatory_wireless",
                                    publication_date=pub_d or obs_d,
                                    source_page_number=pno_t + 1,
                                    table_reference="TRAI QPIR Dec-25 Table 1.11 (Recovering Scanned PR 19/2026)",
                                    methodology_version="dec2025_airtel_m2m_v3",
                                    checksum_sha256=sha,
                                    source_document_id=doc_id,
                                    revision_status=rev_st,
                                    metadata=brk_meta,
                                )
                            )
                            if dec_share is not None and 0.0 <= dec_share <= 100.0:
                                res.observations.append(
                                    self._make_obs(
                                        "trai_operator_market_share",
                                        obs_d,
                                        dec_share,
                                        source_url=source_url,
                                        source_provider="trai_qpir",
                                        operator_id=op_id,
                                        reporting_scope="trai_regulatory_wireless",
                                        publication_date=pub_d or obs_d,
                                        source_page_number=pno_t + 1,
                                        table_reference="TRAI QPIR Dec-25 Table 1.11 (Recovering Scanned PR 19/2026)",
                                        methodology_version="dec2025_airtel_m2m_v3",
                                        checksum_sha256=sha,
                                        source_document_id=doc_id,
                                        revision_status=rev_st,
                                        metadata=brk_meta,
                                    )
                                )
        return obs_d

    def provider_health(self) -> list[RegulatoryProviderHealth]:
        return [
            self.registry.provider_health("trai_monthly"),
            self.registry.provider_health("trai_qpir"),
        ]
