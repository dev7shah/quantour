"""SEC EDGAR corporate filing adapter (reuses quantour.providers.edgar.EdgarProvider)."""

from __future__ import annotations

from datetime import UTC, date, datetime
import os
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from quantour.corporate.classifier import (
    DeterministicAnnouncementClassifier,
    normalize_announcement_title,
)
from quantour.corporate.models import (
    AttachmentRef,
    CorporateAnnouncementRecord,
    CorporateDocumentRecord,
    CorporateEntitySpec,
    ProviderConfigSpec,
    ProviderHealthStatus,
)
from quantour.corporate.providers.base import (
    BaseCorporateProvider,
    CorporateProviderError,
    ProviderFetchResult,
    assert_allowed_url,
    make_stable_id,
    parse_date_flexible,
    parse_exchange_datetime,
)
from quantour.providers.cache import ProviderCache, ProviderError
from quantour.providers.edgar import EdgarProvider

US_EASTERN = ZoneInfo("America/New_York")

_FORM_CATEGORY_MAP = {
    "20-F": "annual_report",
    "20-F/A": "annual_report",
    "6-K": "material_disclosure",
    "6-K/A": "material_disclosure",
    "10-K": "annual_report",
    "10-Q": "financial_results",
    "8-K": "material_disclosure",
    "424B2": "financing",
    "424B5": "financing",
    "F-3": "financing",
    "F-3ASR": "financing",
}


class EdgarCorporateProvider(BaseCorporateProvider):
    """SEC EDGAR corporate disclosure adapter reusing existing EdgarProvider and SEC UA validation."""

    def __init__(
        self,
        config: ProviderConfigSpec,
        *,
        user_agent: str | None = None,
        transport: Any | None = None,
        classifier: DeterministicAnnouncementClassifier | None = None,
        cache_root: Path | None = None,
    ) -> None:
        super().__init__(config, cache_root=cache_root)
        self.user_agent = user_agent or os.environ.get("QUANTOUR_SEC_USER_AGENT", "").strip()
        self.transport = transport
        self.classifier = classifier or DeterministicAnnouncementClassifier()
        self._cache = ProviderCache(self.cache_root / "edgar")

    def _build_edgar_client(self) -> EdgarProvider:
        if not self.user_agent:
            raise CorporateProviderError(
                "QUANTOUR_SEC_USER_AGENT is not configured (SEC EDGAR requires 'Org ContactEmail')."
            )
        try:
            return EdgarProvider(
                self._cache,
                user_agent=self.user_agent,
                transport=self.transport,
            )
        except ProviderError as exc:
            raise CorporateProviderError(str(exc)) from exc

    def health_check(self) -> ProviderHealthStatus:
        now = datetime.now(UTC)
        if not self.user_agent:
            return ProviderHealthStatus(
                provider_id=self.provider_id,
                status="unconfigured",
                http_status=None,
                checked_at_utc=now,
                message="Set QUANTOUR_SEC_USER_AGENT with a valid contact email to enable SEC EDGAR requests.",
                capabilities=self.config.supported_capabilities,
            )
        try:
            client = self._build_edgar_client()
            client.submissions("0001103838", refresh=False)
            return ProviderHealthStatus(
                provider_id=self.provider_id,
                status="healthy",
                http_status=200,
                checked_at_utc=now,
                message="SEC EDGAR submissions API reachable and User-Agent validated.",
                capabilities=self.config.supported_capabilities,
            )
        except Exception as exc:
            return ProviderHealthStatus(
                provider_id=self.provider_id,
                status="degraded",
                http_status=None,
                checked_at_utc=now,
                message=f"SEC EDGAR check error: {exc}",
                capabilities=self.config.supported_capabilities,
            )

    def fetch_entity(
        self,
        entity: CorporateEntitySpec,
        *,
        from_date: date | None = None,
        to_date: date | None = None,
        max_filings: int = 80,
    ) -> ProviderFetchResult:
        res = ProviderFetchResult(provider_id=self.provider_id)
        if not entity.sec_cik:
            return res
        if not self.user_agent:
            msg = f"sec_edgar ({entity.entity_id}): skipped because QUANTOUR_SEC_USER_AGENT is unset."
            res.warnings.append(msg)
            res.mark_failed("announcements", msg)
            return res

        try:
            client = self._build_edgar_client()
            acq = client.submissions(entity.sec_cik, refresh=False)
            res.requests_made += 1
            res.mark_succeeded("announcements")
        except (CorporateProviderError, ProviderError) as exc:
            msg = f"sec_edgar ({entity.entity_id}): {exc}"
            res.warnings.append(msg)
            res.mark_failed("announcements", msg)
            return res

        records = acq.records if isinstance(acq.records, list) else []
        cik_int = str(int(entity.sec_cik))
        now = datetime.now(UTC)

        for row in records[:max_filings]:
            if not isinstance(row, dict):
                continue
            form = str(row.get("form") or "").strip()
            f_date = parse_date_flexible(row.get("filingDate"))
            if f_date is None:
                continue
            if from_date and f_date < from_date:
                continue
            if to_date and f_date > to_date:
                continue
            acc_no = str(row.get("accessionNumber") or "").strip()
            prim_doc = str(row.get("primaryDocument") or "").strip()
            desc = str(row.get("primaryDocDescription") or "").strip()
            rep_d = parse_date_flexible(row.get("reportDate"))

            acc_nodash = acc_no.replace("-", "")
            doc_url = (
                f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/{prim_doc}"
                if acc_nodash and prim_doc
                else None
            )
            if doc_url:
                try:
                    doc_url = assert_allowed_url(doc_url, self.config.allowed_hosts)
                except CorporateProviderError:
                    doc_url = None

            title = f"{entity.display_name} SEC Form {form}" + (f" - {desc}" if desc else "")
            pub_utc, pub_ex = parse_exchange_datetime(f_date, tz=US_EASTERN, fallback_date=f_date)
            decision = self.classifier.classify(
                title=title,
                original_category=f"SEC {form}",
                description=desc,
            )
            mapped_cat = _FORM_CATEGORY_MAP.get(form, decision.primary_category)
            period = f"{rep_d.year}-Q{(rep_d.month - 1) // 3 + 1}" if rep_d else None
            fmt = "html" if (doc_url and doc_url.lower().endswith((".htm", ".html"))) else ("xml" if doc_url and doc_url.lower().endswith(".xml") else "pdf")
            if mapped_cat not in decision.multi_label_categories:
                cats = [mapped_cat, *decision.multi_label_categories]  # type: ignore[list-item]
            else:
                cats = decision.multi_label_categories

            ann_id = make_stable_id("ann", self.provider_id, entity.entity_id, acc_no or title)
            res.announcements.append(
                CorporateAnnouncementRecord(
                    announcement_id=ann_id,
                    entity_id=entity.entity_id,
                    company_id=entity.company_id,
                    instrument_id=entity.instrument_id,
                    provider=self.provider_id,
                    exchange="SEC",
                    original_source_id=acc_no or make_stable_id("sec", entity.sec_cik, form, str(f_date)),
                    original_title=title,
                    normalized_title=normalize_announcement_title(title),
                    original_category=f"SEC Form {form}",
                    normalized_category=mapped_cat,  # type: ignore[arg-type]
                    multi_label_categories=cats[:4],
                    classification_status="classified" if len(cats) == 1 else "multi_label",
                    publication_timestamp_utc=pub_utc,
                    publication_timestamp_exchange=pub_ex,
                    source_timezone="America/New_York",
                    event_date=f_date,
                    first_discovered_at_utc=now,
                    acquired_at_utc=now,
                    last_updated_at_utc=now,
                    original_description=desc or None,
                    source_url=doc_url,
                    attachment_count=1 if doc_url else 0,
                    attachments=(
                        [AttachmentRef(url=doc_url, file_format=fmt, title=title)] if doc_url else []
                    ),
                    reporting_period=period,
                    materiality=decision.materiality,
                    raw_payload={"form": form, "accession_number": acc_no, "report_date": str(rep_d or "")},
                )
            )
            if doc_url:
                res.documents.append(
                    CorporateDocumentRecord(
                        document_id=make_stable_id("doc", entity.entity_id, self.provider_id, doc_url),
                        entity_id=entity.entity_id,
                        company_id=entity.company_id,
                        provider=self.provider_id,
                        document_type=mapped_cat,
                        file_format=fmt,  # type: ignore[arg-type]
                        title=title,
                        source_url=doc_url,
                        publication_date=f_date,
                        reporting_period=period,
                        announcement_id=ann_id,
                        lifecycle_status="discovered",
                    )
                )

        return res
