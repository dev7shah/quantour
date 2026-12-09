"""Base HTTP transport, host allowlist security, and coordinate-safe XLSX/date parsers for Part 3 providers."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import hashlib
import io
import re
import time
from typing import Any
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET
import zipfile

import httpx

ALLOWED_REGULATORY_HOSTS: tuple[str, ...] = (
    "www.rbi.org.in",
    "rbi.org.in",
    "rbidocs.rbi.org.in",
    "www.trai.gov.in",
    "trai.gov.in",
)

DEFAULT_REG_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class RegulatoryProviderError(RuntimeError):
    """Raised when an official regulatory fetch fails or violates security/content policies."""


def assert_allowed_regulatory_url(url: str, allowed_hosts: tuple[str, ...] = ALLOWED_REGULATORY_HOSTS) -> str:
    parsed = urlsplit(str(url or "").strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise RegulatoryProviderError(f"Only HTTPS official regulatory URLs are permitted: {url!r}")
    host = parsed.hostname.lower().rstrip(".")
    if host not in {h.lower() for h in allowed_hosts}:
        raise RegulatoryProviderError(f"Blocked unapproved regulatory host {host!r} for URL {url!r}")
    if parsed.username or parsed.password:
        raise RegulatoryProviderError("Embedded credentials in URL are prohibited.")
    return str(url).strip()


def compute_sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def make_stable_reg_id(prefix: str, *parts: Any) -> str:
    raw = "|".join(str(p or "") for p in parts)
    return f"{prefix}_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]}"


def fetch_verified_bytes(
    client: httpx.Client,
    url: str,
    *,
    referer: str | None = None,
    max_bytes: int = 40 * 1024 * 1024,
    retries: int = 3,
    allowed_hosts: tuple[str, ...] = ALLOWED_REGULATORY_HOSTS,
) -> bytes:
    """Download HTTPS payload enforcing host validation on URL and final redirect + size cap."""
    target = assert_allowed_regulatory_url(url, allowed_hosts)
    hdrs: dict[str, str] = {"User-Agent": DEFAULT_REG_UA, "Accept": "*/*"}
    if referer:
        hdrs["Referer"] = referer
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            resp = client.get(target, headers=hdrs)
            assert_allowed_regulatory_url(str(resp.url), allowed_hosts)
            if resp.status_code in {403, 429} or resp.status_code >= 500:
                last_exc = RegulatoryProviderError(f"HTTP {resp.status_code} from {target}")
                if attempt < retries - 1:
                    time.sleep(0.75 * (2**attempt))
                    continue
                raise last_exc
            resp.raise_for_status()
            if len(resp.content) > max_bytes:
                raise RegulatoryProviderError(f"Payload exceeds {max_bytes} bytes limit for {target}")
            return resp.content
        except httpx.HTTPError as exc:
            last_exc = exc
            if attempt < retries - 1:
                time.sleep(0.75 * (2**attempt))
                continue
            raise RegulatoryProviderError(f"HTTP error fetching {target}: {exc}") from exc
    raise RegulatoryProviderError(f"Failed fetching {target}: {last_exc}")


def excel_serial_to_date(value: str | float | int) -> date | None:
    try:
        num = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    if not (20000 <= num <= 70000):
        return None
    # Excel 1900 date serial epoch (1899-12-30 accounts for Excel 1900 leap-year bug)
    return date(1899, 12, 30) + timedelta(days=int(round(num)))


def parse_date_flexible(raw: Any) -> date | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    txt = " ".join(str(raw).strip().replace("\xa0", " ").split())
    if not txt or txt in {"-", "--", "..", "NA", "N/A"}:
        return None
    if re.fullmatch(r"\d{5}(?:\.\d+)?", txt):
        d_ser = excel_serial_to_date(txt)
        if d_ser is not None:
            return d_ser
    txt_clean = re.sub(r"^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun),?\s*", "", txt, flags=re.I)
    txt_clean = re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", txt_clean, flags=re.I)
    txt_clean = txt_clean.replace("Sept.", "Sep").replace("Sept ", "Sep ").replace(".", " ").strip()
    txt_clean = " ".join(txt_clean.split())
    for fmt in (
        "%d/%m/%Y",
        "%Y-%m-%d",
        "%d-%m-%Y",
        "%d-%b-%Y",
        "%d %b %Y",
        "%d %B %Y",
        "%b %d, %Y",
        "%B %d, %Y",
        "%b %d %Y",
        "%B %d %Y",
        "%d %b, %Y",
        "%d %B, %Y",
    ):
        try:
            return datetime.strptime(txt_clean, fmt).date()
        except ValueError:
            continue
    return None


def parse_float_clean(raw: Any) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        v = float(raw)
        return v if v == v else None
    txt = str(raw).strip().replace(",", "").replace("%", "").replace("\xa0", "")
    if not txt or txt in {"-", "–", "—", "..", "...", "NA", "N/A", "nil", "Nil"}:
        return None
    try:
        return float(txt)
    except ValueError:
        return None


def to_period_id(d: date, frequency: str) -> str:
    if frequency == "daily":
        return d.isoformat()
    if frequency == "weekly" or frequency == "fortnightly":
        return d.isoformat()
    if frequency == "monthly":
        return f"{d.year:04d}-{d.month:02d}"
    if frequency == "quarterly":
        q = ((d.month - 1) // 3) + 1
        return f"{d.year:04d}-Q{q}"
    if frequency == "annual":
        return f"{d.year:04d}"
    return d.isoformat()


def read_xlsx_sheets(raw_bytes: bytes) -> dict[str, list[list[str]]]:
    """Read `.xlsx` worksheets into coordinate-aligned row lists using stdlib `zipfile` + `xml`."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    sheets_out: dict[str, list[list[str]]] = {}
    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        sst: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root_s = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            sst = [
                "".join(t.text or "" for t in si.findall(".//m:t", ns))
                for si in root_s.findall(".//m:si", ns)
            ]
        sheet_names = sorted(
            n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
        )
        for sh_path in sheet_names:
            root = ET.fromstring(zf.read(sh_path))
            rows: list[list[str]] = []
            for row_el in root.findall(".//m:sheetData/m:row", ns):
                row_map: dict[int, str] = {}
                max_col = -1
                for cell in row_el.findall("m:c", ns):
                    ref = cell.attrib.get("r", "")
                    letters = "".join(ch for ch in ref if ch.isalpha())
                    if letters:
                        col_idx = 0
                        for ch in letters:
                            col_idx = col_idx * 26 + (ord(ch.upper()) - ord("A") + 1)
                        col_idx -= 1
                    else:
                        col_idx = max_col + 1
                    max_col = max(max_col, col_idx)
                    ctype = cell.attrib.get("t", "")
                    val_txt = ""
                    if ctype == "inlineStr":
                        is_el = cell.find("m:is", ns)
                        if is_el is not None:
                            val_txt = "".join(t.text or "" for t in is_el.findall(".//m:t", ns))
                    else:
                        v_el = cell.find("m:v", ns)
                        if v_el is not None and v_el.text is not None:
                            if ctype == "s":
                                idx = int(v_el.text)
                                val_txt = sst[idx] if 0 <= idx < len(sst) else v_el.text
                            else:
                                val_txt = v_el.text
                    row_map[col_idx] = val_txt.strip()
                if max_col >= 0:
                    aligned = [row_map.get(i, "") for i in range(max_col + 1)]
                    if any(aligned):
                        rows.append(aligned)
            sheets_out[sh_path] = rows
    return sheets_out
