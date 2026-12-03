"""Public SEC EDGAR Company Facts and Submissions adapters."""

from __future__ import annotations

import json
import re
from typing import Any

from quantour.providers.cache import Acquisition, Artifact, HttpTransport, ProviderCache, ProviderError

_SEC_DATA = "https://data.sec.gov"
_CURRENCY_UNIT = re.compile(r"([A-Z]{3})(?:/shares)?$")


class EdgarProvider:
    def __init__(
        self, cache: ProviderCache, *, user_agent: str | None = None,
        transport: HttpTransport | None = None,
    ) -> None:
        self.cache = cache
        self.user_agent = user_agent
        self._transport = transport or HttpTransport()

    @staticmethod
    def _cik(cik: str | int) -> str:
        text = str(cik).strip()
        if not re.fullmatch(r"[0-9]{1,10}", text) or int(text) == 0:
            raise ValueError("Supply an SEC CIK containing one to ten digits.")
        return text.zfill(10)

    def _load(
        self, cik: str, dataset: str, *, offline: bool, refresh: bool,
    ) -> tuple[Artifact, dict[str, Any]]:
        url = (
            f"{_SEC_DATA}/api/xbrl/companyfacts/CIK{cik}.json"
            if dataset == "facts" else f"{_SEC_DATA}/submissions/CIK{cik}.json"
        )

        def fetch() -> bytes:
            if not self.user_agent or not re.search(r"[^\s@]+@[^\s@]+\.[^\s@]+", self.user_agent):
                raise ProviderError("Set QUANTOUR_SEC_USER_AGENT to your name or organization and contact email.")
            return self._transport.get(url, user_agent=self.user_agent)

        def parse(payload: bytes) -> dict[str, Any]:
            data = json.loads(payload)
            field = "facts" if dataset == "facts" else "filings"
            if (not isinstance(data, dict) or not isinstance(data.get(field), dict)
                    or str(data.get("cik", "")).zfill(10) != cik):
                raise ValueError(f"Expected SEC {field} data for CIK {cik}.")
            if dataset == "submissions":
                columns = data["filings"].get("recent")
                if not isinstance(columns, dict) or not isinstance(columns.get("accessionNumber"), list):
                    raise ValueError("SEC Submissions response has no recent filing columns.")
                count = len(columns["accessionNumber"])
                if any(not isinstance(values, list) or len(values) != count for values in columns.values()):
                    raise ValueError("SEC Submissions returned mismatched filing columns.")
            else:
                try:
                    for concepts in data["facts"].values():
                        for fact in concepts.values():
                            for entries in fact["units"].values():
                                if not isinstance(entries, list) or any(
                                    not isinstance(row, dict) or "val" not in row or not row.get("end")
                                    for row in entries
                                ):
                                    raise ValueError("SEC Company Facts returned a malformed observation.")
                except (AttributeError, KeyError, TypeError) as exc:
                    raise ValueError("SEC Company Facts returned an invalid taxonomy structure.") from exc
            return data

        artifact = self.cache.acquire("edgar", {"cik": cik, "dataset": dataset}, url,
                                      fetch, parse, offline=offline, refresh=refresh)
        return artifact, parse(artifact.read())

    def facts(
        self, cik: str | int, *, concept: str | None = None, taxonomy: str | None = None,
        offline: bool = False, refresh: bool = False,
    ) -> Acquisition:
        cik = self._cik(cik)
        artifact, data = self._load(cik, "facts", offline=offline, refresh=refresh)
        records: list[dict[str, Any]] = []
        for namespace, concepts in data["facts"].items():
            if taxonomy is not None and taxonomy != namespace:
                continue
            for name, fact in concepts.items():
                if concept is not None and concept != name:
                    continue
                for unit, entries in fact["units"].items():
                    currency = _CURRENCY_UNIT.fullmatch(unit)
                    for row in entries:
                        accession = row.get("accn")
                        records.append({
                            "entity_id": cik, "entity_name": data.get("entityName"),
                            "taxonomy": namespace, "metric": name,
                            "value": row["val"], "unit": unit, "currency": currency[1] if currency else None,
                            "scope": "filing_entity", "period_start": row.get("start"), "period_end": row["end"],
                            "period_type": "duration" if row.get("start") else "instant",
                            "filing_url": _filing_url(cik, accession),
                            "accession": accession, "source_sha256": artifact.sha256,
                            "form": row.get("form"), "filed_at": row.get("filed"),
                            "fiscal_year": row.get("fy"), "fiscal_period": row.get("fp"), "frame": row.get("frame"),
                        })
        return Acquisition("edgar", "facts", cik, (artifact,), records)

    def submissions(
        self, cik: str | int, *, offline: bool = False, refresh: bool = False,
    ) -> Acquisition:
        cik = self._cik(cik)
        artifact, data = self._load(cik, "submissions", offline=offline, refresh=refresh)
        columns = data["filings"]["recent"]
        accessions = columns["accessionNumber"]
        records = [
            {
                **{key: values[index] for key, values in columns.items()},
                "entity_id": cik, "source_sha256": artifact.sha256,
                "filing_url": _filing_url(cik, accession), "scope": None,
            }
            for index, accession in enumerate(accessions)
        ]
        return Acquisition("edgar", "submissions", cik, (artifact,), records)


def _filing_url(cik: str, accession: str | None) -> str | None:
    if not accession or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession):
        return None
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/{accession}-index.html"
