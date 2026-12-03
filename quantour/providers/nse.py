"""Discover and inspect NSE financial XBRL from permitted catalogs and local documents."""

from __future__ import annotations

from calendar import monthrange
from collections.abc import Iterator
import csv
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import io
from pathlib import Path
import re
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

from quantour.providers.cache import Acquisition, HttpTransport, ProviderCache, ProviderError

_XBRLI = "{http://www.xbrl.org/2003/instance}"
_NSE_HOSTS = {"nsearchives.nseindia.com", "nsearchives.nseindia.in", "archives.nseindia.com"}
_NSE_PUBLIC_HOSTS = _NSE_HOSTS | {
    "nseindia.in", "nseindia.com", "www.nseindia.in", "www.nseindia.com", "betanseapi.nseindia.com",
}


def _date(value: str) -> date:
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(value.strip(), fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Unrecognized NSE filing date: {value!r}.")


def _catalog_rows(payload: bytes) -> list[dict[str, str]]:
    rows = csv.DictReader(io.StringIO(payload.decode("utf-8-sig")))
    headers = {h.strip().lower() for h in rows.fieldnames or []}
    if not ({"symbol", "xbrl", "quarter end date"} <= headers
            or {"company_id", "source_type", "document_url", "period_id"} <= headers):
        raise ValueError("Expected an NSE Integrated Filing CSV with XBRL links or a Quantour source manifest.")
    return [{k.strip().lower(): (v or "").strip() for k, v in row.items() if k} for row in rows]


def _archive_url(url: str) -> bool:
    parsed = urlsplit(url)
    return (
        parsed.scheme == "https" and parsed.netloc in _NSE_HOSTS
        and parsed.path.lower().endswith((".xml", ".xbrl"))
    )


def _scope(label: str) -> str:
    value = label.lower()
    if re.search(r"\bconsolidated\b", value):
        return "consolidated"
    if re.search(r"\bstandalone\b", value):
        return "standalone"
    return "unknown"


class NseXbrlProvider:
    def __init__(self, cache: ProviderCache, *, transport: HttpTransport | None = None) -> None:
        self.cache = cache
        self._transport = transport or HttpTransport()

    def discover(
        self, catalog: Path | str, symbol: str, *, start: date | None = None,
        end: date | None = None, offline: bool = False, refresh: bool = False,
    ) -> Acquisition:
        """Find all matching filings in an NSE export or legacy Quantour manifest."""
        if isinstance(catalog, str) and catalog.startswith("https://"):
            parsed = urlsplit(catalog)
            if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ValueError("Use a permitted HTTPS CSV feed without embedded credentials or query parameters.")
            if parsed.hostname.rstrip(".") in _NSE_PUBLIC_HOSTS:
                raise ValueError("Import an NSE export locally or use an authorized delivery feed.")
            source = catalog

            def load() -> bytes:
                return self._transport.get(source, user_agent="Quantour/0.1 financial provider", accept="text/csv")
        else:
            path = Path(catalog).resolve()
            source = path.as_uri()

            def load() -> bytes:
                try:
                    return path.read_bytes()
                except OSError as exc:
                    raise ProviderError(f"Unable to read local NSE catalog {path}.") from exc
        symbol = symbol.strip().upper()
        if not symbol or (start and end and start > end):
            raise ValueError("Supply a symbol and an ascending optional date range.")

        artifact = self.cache.acquire("nse", {"catalog": source}, source,
                                      load, _catalog_rows, offline=offline, refresh=refresh)
        filings = []
        for row in _catalog_rows(artifact.read()):
            if row.get("source_type") and row["source_type"] != "nse_xbrl_filing":
                continue
            if (row.get("symbol") or row.get("company_id") or "").upper() != symbol:
                continue
            url = row.get("xbrl") or row.get("document_url", "")
            if not _archive_url(url):
                continue
            period_end = row.get("quarter end date")
            if period_end:
                ending = _date(period_end)
            else:
                match = re.fullmatch(r"(\d{4})-Q([1-4])", row.get("period_id", ""))
                if not match:
                    raise ProviderError(f"Missing reporting period in NSE row for {url}.")
                year, month = int(match[1]), int(match[2]) * 3
                ending = date(year, month, monthrange(year, month)[1])
            if (start and ending < start) or (end and ending > end):
                continue
            filings.append({
                "entity_id": symbol, "filing_url": url, "period_end": ending.isoformat(),
                "exchange_symbol": row.get("symbol") or None,
                "scope": _scope(row.get("consolidated / standalone") or row.get("title", "")),
                "company_name": row.get("company name") or None,
                "filed_at": row.get("broadcast date/time") or row.get("publication_date") or None,
                "revised_at": row.get("revised date/time") or None,
                "submission_type": row.get("type of submission") or None,
                "source_id": row.get("source_id"),
                "catalog_sha256": artifact.sha256,
                "local_path": row.get("local_path") or None,
                "sha256_checksum": row.get("sha256_checksum") or None,
            })
        return Acquisition("nse", "filings", symbol, (artifact,), filings, restricted=True)

    def facts(
        self, filing: dict, path: Path | str, *, concept: str | None = None,
        offline: bool = False, refresh: bool = False,
    ) -> Acquisition:
        """Import a lawfully obtained XBRL instance without contacting NSE."""
        path = Path(path)
        url = filing["filing_url"]
        if not _archive_url(url):
            raise ValueError("Expected an NSE archive XBRL URL in the filing record.")

        def fetch() -> bytes:
            try:
                return path.read_bytes()
            except OSError as exc:
                raise ProviderError(f"Unable to read local NSE XBRL {path}.") from exc

        def parse(payload: bytes) -> ET.Element:
            # Reject document type declarations before parsing external input.
            if b"<!DOCTYPE" in payload.upper().replace(b"\x00", b""):
                raise ValueError("NSE XBRL must be an instance without a DTD.")
            try:
                root = ET.fromstring(payload)
            except ET.ParseError as exc:
                raise ValueError("Invalid NSE XBRL XML.") from exc
            if root.tag != _XBRLI + "xbrl":
                raise ValueError("Expected an NSE XBRL instance.")
            return root

        checksum = filing.get("sha256_checksum")

        def validate(payload: bytes) -> None:
            if checksum and sha256(payload).hexdigest() != checksum:
                raise ValueError("NSE XBRL does not match the catalog checksum.")
            root = parse(payload)
            symbols = {e.text.strip().upper() for e in root if e.tag.endswith("}Symbol") and e.text}
            exchange_symbol = filing.get("exchange_symbol")
            if exchange_symbol and symbols and exchange_symbol.upper() not in symbols:
                raise ValueError("XBRL issuer symbol does not match the selected NSE filing.")
            scopes = {
                _scope(e.text) for e in root
                if e.tag.endswith("}NatureOfReportStandaloneConsolidated") and e.text
            } - {"unknown"}
            if scopes and filing["scope"] != "unknown" and filing["scope"] not in scopes:
                raise ValueError("XBRL accounting scope does not match the selected NSE filing.")
            dates = {
                el.text for ctx in root.findall(_XBRLI + "context")
                for el in ctx.findall(_XBRLI + "period/*")
                if el.tag in {_XBRLI + "endDate", _XBRLI + "instant"}
            }
            if filing["period_end"] not in dates:
                raise ValueError("XBRL has no reporting context ending on the selected period date.")

        artifact = self.cache.acquire(
            "nse", {"filing_url": url, "expected_sha256": checksum}, url,
            fetch, validate, offline=offline, refresh=refresh,
        )
        facts = list(_facts_from_xml(parse(artifact.read()), filing, artifact.sha256, concept))
        if not facts and concept is None:
            raise ProviderError("NSE XBRL instance contains no numeric facts with reporting contexts.")
        return Acquisition("nse", "facts", filing["entity_id"], (artifact,), facts, restricted=True)


def _facts_from_xml(root: ET.Element, filing: dict, digest: str, concept: str | None) -> Iterator[dict]:
    contexts = {el.attrib["id"]: el for el in root.findall(_XBRLI + "context") if "id" in el.attrib}
    units = {el.attrib["id"]: el for el in root.findall(_XBRLI + "unit") if "id" in el.attrib}
    for el in root:
        name = el.tag.split("}")[-1]
        if concept is not None and concept != name:
            continue
        context_id = el.get("contextRef")
        context = contexts.get(context_id)
        unit = units.get(el.get("unitRef"))
        if context is None or unit is None or not el.text:
            continue
        try:
            number = Decimal(el.text.strip())
        except InvalidOperation:
            continue
        if not number.is_finite():
            continue
        measures = [m.text for m in unit.iter(_XBRLI + "measure") if m.text]
        currency = next((m.split(":", 1)[1] for m in measures if m.startswith("iso4217:")), None)
        divide = unit.find(_XBRLI + "divide")
        unit_label = "*".join(measures)
        if divide is not None:
            unit_label = "/".join(
                "*".join(m.text for m in side.iter(_XBRLI + "measure") if m.text) for side in divide
            )
        period = context.find(_XBRLI + "period")
        if period is None:
            continue
        start = period.findtext(_XBRLI + "startDate")
        instant = period.findtext(_XBRLI + "instant")
        end = instant or period.findtext(_XBRLI + "endDate")
        if not end:
            continue
        dimensions = {
            m.get("dimension"): m.text
            for m in context.iter("{http://xbrl.org/2006/xbrldi}explicitMember") if m.get("dimension")
        }
        dimensions.update({
            m.get("dimension"): "".join(ET.tostring(child, encoding="unicode") for child in m)
            for m in context.iter("{http://xbrl.org/2006/xbrldi}typedMember") if m.get("dimension")
        })
        identifier = context.find(f"{_XBRLI}entity/{_XBRLI}identifier")
        yield {
            "entity_id": filing["entity_id"], "taxonomy": el.tag.rpartition("}")[0].removeprefix("{"),
            "metric": name, "value": str(number), "unit": unit_label, "currency": currency,
            "decimals": el.get("decimals"), "scope": filing["scope"], "dimensions": dimensions,
            "period_start": start, "period_end": end, "period_type": "instant" if instant else "duration",
            "context_id": context_id, "filing_url": filing["filing_url"], "filed_at": filing["filed_at"],
            "filing_entity_identifier": identifier.text if identifier is not None else None,
            "filing_entity_scheme": identifier.get("scheme") if identifier is not None else None,
            "catalog_sha256": filing["catalog_sha256"], "source_sha256": digest,
        }
