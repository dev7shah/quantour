"""NSE corporate disclosure, financial results, integrated filings, annual reports, actions, and calendar provider."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
import re
from typing import Any

from quantour.corporate.classifier import (
    DeterministicAnnouncementClassifier,
    normalize_announcement_title,
)
from quantour.corporate.models import (
    ActionType,
    AttachmentRef,
    CorporateActionRecord,
    CorporateAnnouncementRecord,
    EarningsCalendarEventRecord,
    CorporateDocumentRecord,
    CorporateEntitySpec,
    EarningsReleaseRecord,
    ProviderConfigSpec,
    ProviderHealthStatus,
)
from quantour.corporate.providers.base import (
    DEFAULT_USER_AGENT,
    BaseCorporateProvider,
    CorporateProviderError,
    ProviderBlockedError,
    ProviderFetchResult,
    assert_allowed_url,
    compute_sha256,
    make_stable_id,
    parse_date_flexible,
    parse_exchange_datetime,
    validate_xml_no_dtd,
)

NSE_BASE_URL = "https://www.nseindia.com"
NSE_WARMUP_URL = "https://www.nseindia.com/companies-listing/corporate-filings-announcements"

_SPLIT_PAT = re.compile(
    r"(?:face\s*value\s*)?split.*?from\s*(?:rs\.?|re\.?)?\s*(\d+(?:\.\d+)?)\s*(?:/-|per\s*share)?\s*(?:each)?\s*to\s*(?:rs\.?|re\.?)?\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_DIV_PAT = re.compile(
    r"(?:interim|final|special)?\s*div(?:idend)?\s*(?:-|of|:)?\s*(?:rs\.?|re\.?|inr)?\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_BONUS_PAT = re.compile(r"bonus\s*(\d+\s*:\s*\d+)", re.IGNORECASE)
_RIGHTS_PAT = re.compile(
    r"rights?\s*(\d+\s*:\s*\d+)(?:.*?@\s*(?:premium\s*)?(?:rs\.?|re\.?)?\s*(\d+(?:\.\d+)?))?",
    re.IGNORECASE,
)
_BUYBACK_PAT = re.compile(r"buyback.*?(?:rs\.?|re\.?)?\s*(\d+(?:\.\d+)?)", re.IGNORECASE)


def _guess_format(url: str | None, default: str = "pdf") -> str:
    if not url:
        return default
    low = url.lower().split("?", 1)[0]
    if low.endswith(".xml"):
        return "xbrl"
    if low.endswith(".html") or low.endswith(".htm"):
        return "html"
    if low.endswith(".xlsx"):
        return "xlsx"
    if low.endswith(".csv"):
        return "csv"
    if low.endswith(".txt"):
        return "txt"
    if low.endswith(".pdf"):
        return "pdf"
    return default


def _parse_audit_status(raw: Any) -> str:
    low = str(raw or "").strip().lower()
    if not low:
        return "unknown"
    if "un-audit" in low or "unaudit" in low:
        return "unaudited"
    if "limited" in low:
        return "limited_review"
    if "audit" in low:
        return "audited"
    return "unknown"


def _parse_relating_to(raw: Any, to_date_val: date | None) -> tuple[str, str, str]:
    """Derive (financial_year, fiscal_quarter, calendar_period) from NSE metadata."""
    text = str(raw or "").lower()
    q_map = {
        "first": "Q1",
        "1st": "Q1",
        "q1": "Q1",
        "second": "Q2",
        "2nd": "Q2",
        "q2": "Q2",
        "half": "Q2",
        "third": "Q3",
        "3rd": "Q3",
        "q3": "Q3",
        "fourth": "Q4",
        "4th": "Q4",
        "q4": "Q4",
        "annual": "Q4",
        "full year": "Q4",
    }
    fq = None
    for tok, q in q_map.items():
        if tok in text:
            fq = q
            break
    if to_date_val is not None:
        cal_q = (to_date_val.month - 1) // 3 + 1
        calendar_period = f"{to_date_val.year}-Q{cal_q}"
        if to_date_val.month in (4, 5, 6):
            fq = fq or "Q1"
            fy_end_short = (to_date_val.year + 1) % 100
        elif to_date_val.month in (7, 8, 9):
            fq = fq or "Q2"
            fy_end_short = (to_date_val.year + 1) % 100
        elif to_date_val.month in (10, 11, 12):
            fq = fq or "Q3"
            fy_end_short = (to_date_val.year + 1) % 100
        else:
            fq = fq or "Q4"
            fy_end_short = to_date_val.year % 100
        return f"FY{fy_end_short:02d}", fq, calendar_period
    return "FY00", fq or "Q1", "unknown"


def _parse_nse_action_subject(subject: str) -> tuple[ActionType, dict[str, Any]]:
    text = str(subject or "").strip()
    low = text.lower()
    extra: dict[str, Any] = {}

    if "interim" in low and "div" in low:
        action_type: ActionType = "interim_dividend"
    elif "special" in low and "div" in low:
        action_type = "special_dividend"
    elif "final" in low and "div" in low:
        action_type = "final_dividend"
    elif "div" in low or "re " in low or "rs " in low:
        # Handle subjects like "Dividend - Rs 13 Per Share" or "Annual General Meeting/ Dividend - Re 1 Per Share"
        if "div" in low:
            action_type = "dividend"
        elif "demerg" in low:
            action_type = "demerger"
        elif "split" in low:
            action_type = "stock_split"
        else:
            action_type = "other"
    elif "split" in low or "sub-division" in low or "sub division" in low:
        action_type = "stock_split"
    elif "bonus" in low:
        action_type = "bonus_issue"
    elif "right" in low:
        action_type = "rights_issue"
    elif "buyback" in low or "buy back" in low:
        action_type = "buyback"
    elif "demerg" in low:
        action_type = "demerger"
    elif "merg" in low or "amalgamation" in low:
        action_type = "merger"
    elif "capital reduction" in low:
        action_type = "capital_reduction"
    else:
        action_type = "other"

    if m_div := _DIV_PAT.search(text):
        extra["dividend_amount"] = float(m_div.group(1))
        extra["dividend_currency"] = "INR"
    if m_split := _SPLIT_PAT.search(text):
        old_fv = float(m_split.group(1))
        new_fv = float(m_split.group(2))
        if old_fv > 0 and new_fv > 0:
            extra["split_numerator"] = old_fv
            extra["split_denominator"] = new_fv
    if m_bonus := _BONUS_PAT.search(text):
        extra["bonus_ratio"] = m_bonus.group(1).replace(" ", "")
    if m_rights := _RIGHTS_PAT.search(text):
        extra["rights_ratio"] = m_rights.group(1).replace(" ", "")
        if m_rights.group(2):
            extra["rights_subscription_price"] = float(m_rights.group(2))
    if m_buyback := _BUYBACK_PAT.search(text):
        extra["buyback_price"] = float(m_buyback.group(1))
    return action_type, extra


class NseCorporateProvider(BaseCorporateProvider):
    """Official NSE corporate announcements, financial results, actions, and calendar client."""

    def __init__(
        self,
        config: ProviderConfigSpec,
        *,
        classifier: DeterministicAnnouncementClassifier | None = None,
        session=None,
        cache_root: Path | None = None,
    ) -> None:
        super().__init__(config, session=session, cache_root=cache_root)
        self.classifier = classifier or DeterministicAnnouncementClassifier()
        self._warmed_up = False

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": DEFAULT_USER_AGENT,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": f"{NSE_BASE_URL}/",
        }

    def _ensure_session(self) -> None:
        if self._warmed_up:
            return
        try:
            self._request(NSE_WARMUP_URL, headers=self._headers(), allow_403=True)
            self._warmed_up = True
        except CorporateProviderError:
            self._warmed_up = False

    def _get_json(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        self._ensure_session()
        url = f"{NSE_BASE_URL}{path}"
        resp = self._request(url, headers=self._headers(), params=params, allow_403=False)
        try:
            return resp.json()
        except ValueError as exc:
            raise CorporateProviderError(f"nse_corporate returned non-JSON body from {path}") from exc

    def health_check(self) -> ProviderHealthStatus:
        now = datetime.now(UTC)
        try:
            self._ensure_session()
            resp = self._request(
                f"{NSE_BASE_URL}/api/corporate-announcements",
                headers=self._headers(),
                params={"index": "equities", "symbol": "HDFCBANK"},
                allow_403=True,
            )
            if resp.status_code == 403:
                return ProviderHealthStatus(
                    provider_id=self.provider_id,
                    status="blocked_403",
                    http_status=403,
                    checked_at_utc=now,
                    message="NSE API returned HTTP 403; cookie warmup or rate limits may be blocking requests.",
                    capabilities=self.config.supported_capabilities,
                )
            return ProviderHealthStatus(
                provider_id=self.provider_id,
                status="healthy",
                http_status=resp.status_code,
                checked_at_utc=now,
                message="NSE corporate JSON API and nsearchives attachment endpoints reachable.",
                capabilities=self.config.supported_capabilities,
            )
        except Exception as exc:
            return ProviderHealthStatus(
                provider_id=self.provider_id,
                status="degraded",
                http_status=None,
                checked_at_utc=now,
                message=f"NSE corporate check error: {type(exc).__name__}",
                capabilities=self.config.supported_capabilities,
            )

    def fetch_announcements(
        self,
        entity: CorporateEntitySpec,
        *,
        from_date: date,
        to_date: date,
    ) -> tuple[list[CorporateAnnouncementRecord], list[CorporateDocumentRecord], int]:
        if not entity.nse_symbol:
            return [], [], 0
        now = datetime.now(UTC)
        all_rows: list[dict[str, Any]] = []
        reqs = 0

        # Chunk into <=180-day spans so large 24m+ windows never hit server pagination caps
        cursor_start = from_date
        while cursor_start <= to_date:
            cursor_end = min(to_date, cursor_start + timedelta(days=179))
            params = {
                "index": "equities",
                "symbol": entity.nse_symbol,
                "from_date": cursor_start.strftime("%d-%m-%Y"),
                "to_date": cursor_end.strftime("%d-%m-%Y"),
            }
            payload = self._get_json("/api/corporate-announcements", params=params)
            reqs += 1
            if isinstance(payload, list):
                all_rows.extend(r for r in payload if isinstance(r, dict))
            elif isinstance(payload, dict) and isinstance(payload.get("data"), list):
                all_rows.extend(r for r in payload["data"] if isinstance(r, dict))
            cursor_start = cursor_end + timedelta(days=1)

        seen_seq: set[str] = set()
        announcements: list[CorporateAnnouncementRecord] = []
        documents: list[CorporateDocumentRecord] = []

        for row in all_rows:
            seq_id = str(row.get("seq_id") or "").strip()
            desc = str(row.get("desc") or "").strip()
            att_text = str(row.get("attchmntText") or "").strip()
            raw_title = desc or att_text or "NSE Corporate Announcement"
            dt_str = row.get("an_dt") or row.get("exchdisstime") or row.get("sort_date")
            pub_utc, pub_ex = parse_exchange_datetime(dt_str)
            event_d = parse_date_flexible(dt_str)

            orig_source_id = seq_id or make_stable_id("seq", entity.nse_symbol, raw_title, pub_ex)
            if orig_source_id in seen_seq:
                continue
            seen_seq.add(orig_source_id)

            att_url = str(row.get("attchmntFile") or row.get("attFilePath") or "").strip() or None
            if att_url:
                try:
                    att_url = assert_allowed_url(att_url, self.config.allowed_hosts)
                except CorporateProviderError:
                    att_url = None

            fmt = _guess_format(att_url, default="pdf") if att_url else "pdf"
            attachments = (
                [AttachmentRef(url=att_url, file_format=fmt, title=raw_title, attachment_kind="primary")]
                if att_url
                else []
            )
            decision = self.classifier.classify(
                title=raw_title,
                original_category=desc or "corporate_announcement",
                description=att_text,
            )
            inferred_period = decision.reporting_period
            inferred_scope = decision.reporting_scope
            ann_id = make_stable_id("ann", self.provider_id, entity.entity_id, orig_source_id)

            ann = CorporateAnnouncementRecord(
                announcement_id=ann_id,
                entity_id=entity.entity_id,
                company_id=entity.company_id,
                instrument_id=entity.instrument_id,
                provider=self.provider_id,
                exchange="NSE",
                original_source_id=orig_source_id,
                original_title=raw_title,
                normalized_title=normalize_announcement_title(raw_title),
                original_category=desc or "Announcement",
                normalized_category=decision.primary_category,
                multi_label_categories=decision.multi_label_categories,
                classification_status=decision.classification_status,
                classification_rule_version=decision.rule_version,
                publication_timestamp_utc=pub_utc,
                publication_timestamp_exchange=pub_ex,
                source_timezone="Asia/Kolkata",
                event_date=event_d,
                first_discovered_at_utc=now,
                acquired_at_utc=now,
                last_updated_at_utc=now,
                original_description=att_text or None,
                source_url=att_url,
                attachment_count=len(attachments),
                attachments=attachments,
                reporting_period=inferred_period,
                reporting_scope=inferred_scope,
                materiality=decision.materiality,
                revision_status="revised" if "corrigend" in raw_title.lower() or "revis" in raw_title.lower() else "original",
                processing_status="discovered",
                acquisition_status="acquired",
                validation_status="validated",
                raw_payload=row,
            )
            announcements.append(ann)

            if att_url:
                doc_id = make_stable_id("doc", entity.entity_id, self.provider_id, att_url)
                documents.append(
                    CorporateDocumentRecord(
                        document_id=doc_id,
                        entity_id=entity.entity_id,
                        company_id=entity.company_id,
                        provider=self.provider_id,
                        document_type=decision.primary_category,
                        file_format=fmt,  # type: ignore[arg-type]
                        title=raw_title,
                        source_url=att_url,
                        publication_date=event_d,
                        reporting_period=inferred_period,
                        reporting_scope=inferred_scope,
                        announcement_id=ann_id,
                        lifecycle_status="discovered",
                    )
                )

        return announcements, documents, reqs

    def fetch_integrated_filings_and_results(
        self,
        entity: CorporateEntitySpec,
        *,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> tuple[
        list[CorporateAnnouncementRecord],
        list[EarningsReleaseRecord],
        list[CorporateDocumentRecord],
        int,
    ]:
        if not entity.nse_symbol:
            return [], [], [], 0
        now = datetime.now(UTC)
        announcements: list[CorporateAnnouncementRecord] = []
        releases: list[EarningsReleaseRecord] = []
        documents: list[CorporateDocumentRecord] = []
        reqs = 0
        seen_rel: set[str] = set()
        self._last_results_errors: list[str] = []
        endpoint_errors: list[tuple[str, CorporateProviderError]] = []

        # 1) Integrated filings (Ind-AS & Banking quarterly unified XBRL/iXBRL endpoint)
        try:
            ifr_payload = self._get_json(
                "/api/integrated-filing-results",
                params={"index": "equities", "symbol": entity.nse_symbol},
            )
            reqs += 1
            ifr_rows = ifr_payload.get("data", []) if isinstance(ifr_payload, dict) else []
        except CorporateProviderError as exc:
            endpoint_errors.append(("integrated-filing-results", exc))
            ifr_rows = []

        for row in ifr_rows:
            if not isinstance(row, dict):
                continue
            qe_d = parse_date_flexible(row.get("qe_Date"))
            pub_utc, pub_ex = parse_exchange_datetime(row.get("broadcast_Date"), fallback_date=qe_d)
            pub_d = pub_utc.date()
            if from_date and pub_d < from_date:
                continue
            if to_date and pub_d > to_date:
                continue

            fy, fq, cal_period = _parse_relating_to(row.get("qe_Date"), qe_d)
            scope = str(row.get("consolidated") or "Standalone").strip().lower()
            if scope not in {"standalone", "consolidated"}:
                scope = "standalone"
            audit_status = _parse_audit_status(row.get("audited"))
            seq_id = str(row.get("seq_Id") or make_stable_id("ifr", entity.nse_symbol, cal_period, scope))
            title = f"{entity.display_name} Integrated Financial Results ({cal_period}, {scope.title()}, {audit_status.replace('_', ' ').title()})"

            xbrl_url = str(row.get("xbrl") or "").strip() or None
            ixbrl_url = str(row.get("ixbrl") or "").strip() or None
            pdf_url = str(row.get("pdf_attach") or "").strip() or None

            attachments: list[AttachmentRef] = []
            doc_ids: list[str] = []
            for label, raw_url, fmt in (
                ("XBRL", xbrl_url, "xbrl"),
                ("iXBRL", ixbrl_url, "html"),
                ("PDF", pdf_url, "pdf"),
            ):
                if not raw_url:
                    continue
                try:
                    safe_u = assert_allowed_url(raw_url, self.config.allowed_hosts)
                except CorporateProviderError:
                    continue
                attachments.append(
                    AttachmentRef(url=safe_u, file_format=fmt, title=f"{title} [{label}]", attachment_kind=label.lower())
                )
                doc_id = make_stable_id("doc", entity.entity_id, self.provider_id, safe_u)
                doc_ids.append(doc_id)
                documents.append(
                    CorporateDocumentRecord(
                        document_id=doc_id,
                        entity_id=entity.entity_id,
                        company_id=entity.company_id,
                        provider=self.provider_id,
                        document_type="financial_results",
                        file_format=fmt,  # type: ignore[arg-type]
                        title=f"{title} [{label}]",
                        source_url=safe_u,
                        publication_date=pub_d,
                        reporting_period=cal_period,
                        reporting_scope=scope,
                        lifecycle_status="discovered",
                    )
                )

            ann_id = make_stable_id("ann", self.provider_id, entity.entity_id, f"ifr_{seq_id}")
            decision = self.classifier.classify(title=title, original_category="Integrated Filing- Financials")
            announcements.append(
                CorporateAnnouncementRecord(
                    announcement_id=ann_id,
                    entity_id=entity.entity_id,
                    company_id=entity.company_id,
                    instrument_id=entity.instrument_id,
                    provider=self.provider_id,
                    exchange="NSE",
                    original_source_id=f"ifr_{seq_id}",
                    original_title=title,
                    normalized_title=normalize_announcement_title(title),
                    original_category="Integrated Filing- Financials",
                    normalized_category="financial_results",
                    multi_label_categories=decision.multi_label_categories or ["financial_results"],
                    classification_status="classified",
                    publication_timestamp_utc=pub_utc,
                    publication_timestamp_exchange=pub_ex,
                    event_date=pub_d,
                    first_discovered_at_utc=now,
                    acquired_at_utc=now,
                    last_updated_at_utc=now,
                    source_url=xbrl_url or pdf_url or ixbrl_url,
                    attachment_count=len(attachments),
                    attachments=attachments,
                    reporting_period=cal_period,
                    reporting_scope=scope,
                    materiality="financial_results",
                    revision_status="revised" if "rev" in str(row.get("type_Sub") or "").lower() else "original",
                    raw_payload=row,
                )
            )
            for doc in documents[-len(doc_ids) :]:
                doc.announcement_id = ann_id

            rel_id = make_stable_id("er", entity.entity_id, cal_period, scope)
            seen_rel.add(rel_id)
            releases.append(
                EarningsReleaseRecord(
                    release_id=rel_id,
                    entity_id=entity.entity_id,
                    company_id=entity.company_id,
                    financial_year=fy,
                    fiscal_quarter=fq,
                    calendar_period=cal_period,
                    period_end=qe_d,
                    announcement_date=pub_d,
                    publication_timestamp_utc=pub_utc,
                    reporting_scope=scope,
                    audit_status=audit_status,  # type: ignore[arg-type]
                    accounting_standard=entity.accounting_standard,
                    associated_announcement_ids=[ann_id],
                    associated_document_ids=doc_ids,
                    extraction_status="discovered",
                    ingestion_status="pending",
                    rag_indexing_status="pending",
                    source_provenance=[
                        {"provider": self.provider_id, "endpoint": "integrated-filing-results", "seq_id": seq_id, "xbrl": xbrl_url}
                    ],
                )
            )

        # 2) Historical financial results table (back 100+ quarters)
        try:
            fin_payload = self._get_json(
                "/api/corporates-financial-results",
                params={"index": "equities", "symbol": entity.nse_symbol, "period": "Quarterly"},
            )
            reqs += 1
            fin_rows = fin_payload if isinstance(fin_payload, list) else []
        except CorporateProviderError as exc:
            endpoint_errors.append(("corporates-financial-results", exc))
            fin_rows = []

        for row in fin_rows:
            if not isinstance(row, dict):
                continue
            from_d = parse_date_flexible(row.get("fromDate"))
            to_d = parse_date_flexible(row.get("toDate"))
            pub_utc, pub_ex = parse_exchange_datetime(row.get("broadCastDate") or row.get("filingDate"), fallback_date=to_d)
            pub_d = pub_utc.date()
            if from_date and pub_d < from_date:
                continue
            if to_date and pub_d > to_date:
                continue

            fy, fq, cal_period = _parse_relating_to(row.get("relatingTo"), to_d)
            scope = str(row.get("consolidated") or "Standalone").strip().lower()
            if scope not in {"standalone", "consolidated"}:
                scope = "standalone"
            audit_status = _parse_audit_status(row.get("audited"))
            rel_id = make_stable_id("er", entity.entity_id, cal_period, scope)
            xbrl_url = str(row.get("xbrl") or "").strip() or None
            if xbrl_url:
                try:
                    xbrl_url = assert_allowed_url(xbrl_url, self.config.allowed_hosts)
                except CorporateProviderError:
                    xbrl_url = None

            doc_ids = []
            if xbrl_url:
                doc_id = make_stable_id("doc", entity.entity_id, self.provider_id, xbrl_url)
                doc_ids.append(doc_id)
                documents.append(
                    CorporateDocumentRecord(
                        document_id=doc_id,
                        entity_id=entity.entity_id,
                        company_id=entity.company_id,
                        provider=self.provider_id,
                        document_type="financial_results",
                        file_format="xbrl",
                        title=f"{entity.display_name} Financial Results XBRL ({cal_period}, {scope.title()})",
                        source_url=xbrl_url,
                        publication_date=pub_d,
                        reporting_period=cal_period,
                        reporting_scope=scope,
                        lifecycle_status="discovered",
                    )
                )

            if rel_id not in seen_rel:
                seen_rel.add(rel_id)
                releases.append(
                    EarningsReleaseRecord(
                        release_id=rel_id,
                        entity_id=entity.entity_id,
                        company_id=entity.company_id,
                        financial_year=fy,
                        fiscal_quarter=fq,
                        calendar_period=cal_period,
                        period_start=from_d,
                        period_end=to_d,
                        announcement_date=pub_d,
                        publication_timestamp_utc=pub_utc,
                        reporting_scope=scope,
                        audit_status=audit_status,  # type: ignore[arg-type]
                        accounting_standard=str(row.get("indAs") or entity.accounting_standard),
                        associated_document_ids=doc_ids,
                        extraction_status="discovered",
                        ingestion_status="pending",
                        rag_indexing_status="pending",
                        source_provenance=[
                            {
                                "provider": self.provider_id,
                                "endpoint": "corporates-financial-results",
                                "seq_number": row.get("seqNumber"),
                                "xbrl": xbrl_url,
                            }
                        ],
                    )
                )

        if endpoint_errors:
            self._last_results_errors = [f"{ep}: {err}" for ep, err in endpoint_errors]
            if len(endpoint_errors) >= 2:
                blocked = next((err for _, err in endpoint_errors if isinstance(err, ProviderBlockedError)), None)
                if blocked is not None:
                    raise blocked
                raise CorporateProviderError(
                    f"Both NSE results feeds failed for {entity.nse_symbol}: " + " | ".join(self._last_results_errors)
                )

        return announcements, releases, documents, reqs

    def fetch_annual_reports(
        self,
        entity: CorporateEntitySpec,
        *,
        min_to_year: int | None = None,
    ) -> tuple[list[CorporateAnnouncementRecord], list[CorporateDocumentRecord], int]:
        if not entity.nse_symbol:
            return [], [], 0
        now = datetime.now(UTC)
        try:
            payload = self._get_json(
                "/api/annual-reports",
                params={"index": "equities", "symbol": entity.nse_symbol},
            )
        except CorporateProviderError:
            return [], [], 0

        rows = payload.get("data", []) if isinstance(payload, dict) else []
        anns: list[CorporateAnnouncementRecord] = []
        docs: list[CorporateDocumentRecord] = []

        for row in rows:
            if not isinstance(row, dict):
                continue
            from_yr = str(row.get("fromYr") or "").strip()
            to_yr = str(row.get("toYr") or "").strip()
            if min_to_year and to_yr.isdigit() and int(to_yr) < min_to_year:
                continue
            file_url = str(row.get("fileName") or "").strip() or None
            if file_url:
                try:
                    file_url = assert_allowed_url(file_url, self.config.allowed_hosts)
                except CorporateProviderError:
                    file_url = None
            fallback_d = date(int(to_yr), 6, 30) if to_yr.isdigit() and 2000 <= int(to_yr) <= date.today().year else None
            pub_utc, pub_ex = parse_exchange_datetime(
                row.get("broadcast_dttm") or row.get("disseminationDateTime"),
                fallback_date=fallback_d,
            )
            pub_d = pub_utc.date()
            fy_label = f"FY{to_yr[-2:]}" if len(to_yr) >= 2 else to_yr
            title = f"{entity.display_name} Annual Report {from_yr}-{to_yr} ({fy_label})"
            orig_id = f"ar_{entity.nse_symbol}_{from_yr}_{to_yr}_{row.get('submission_type', 'New')}"
            ann_id = make_stable_id("ann", self.provider_id, entity.entity_id, orig_id)
            attachments = (
                [AttachmentRef(url=file_url, file_format="pdf", title=title, attachment_kind="primary")]
                if file_url
                else []
            )
            anns.append(
                CorporateAnnouncementRecord(
                    announcement_id=ann_id,
                    entity_id=entity.entity_id,
                    company_id=entity.company_id,
                    instrument_id=entity.instrument_id,
                    provider=self.provider_id,
                    exchange="NSE",
                    original_source_id=orig_id,
                    original_title=title,
                    normalized_title=normalize_announcement_title(title),
                    original_category="Annual Report",
                    normalized_category="annual_report",
                    multi_label_categories=["annual_report"],
                    classification_status="classified",
                    publication_timestamp_utc=pub_utc,
                    publication_timestamp_exchange=pub_ex,
                    event_date=pub_d,
                    first_discovered_at_utc=now,
                    acquired_at_utc=now,
                    last_updated_at_utc=now,
                    source_url=file_url,
                    attachment_count=len(attachments),
                    attachments=attachments,
                    reporting_period=f"{to_yr}-Q1" if to_yr.isdigit() else None,
                    reporting_scope="consolidated",
                    materiality="significant_regulatory_disclosure",
                    raw_payload=row,
                )
            )
            if file_url:
                docs.append(
                    CorporateDocumentRecord(
                        document_id=make_stable_id("doc", entity.entity_id, self.provider_id, file_url),
                        entity_id=entity.entity_id,
                        company_id=entity.company_id,
                        provider=self.provider_id,
                        document_type="annual_report",
                        file_format="pdf",
                        title=title,
                        source_url=file_url,
                        publication_date=pub_d,
                        reporting_period=f"{to_yr}-Q1" if to_yr.isdigit() else None,
                        reporting_scope="consolidated",
                        announcement_id=ann_id,
                        lifecycle_status="discovered",
                    )
                )
        return anns, docs, 1

    def fetch_corporate_actions(
        self,
        entity: CorporateEntitySpec,
    ) -> tuple[list[CorporateActionRecord], list[EarningsCalendarEventRecord], int]:
        if not entity.nse_symbol:
            return [], [], 0
        payload = self._get_json(
            "/api/corporates-corporateActions",
            params={"index": "equities", "symbol": entity.nse_symbol},
        )

        rows = payload if isinstance(payload, list) else []
        actions: list[CorporateActionRecord] = []
        cal_items: list[EarningsCalendarEventRecord] = []

        for row in rows:
            if not isinstance(row, dict):
                continue
            subject = str(row.get("subject") or "").strip()
            ex_d = parse_date_flexible(row.get("exDate"))
            rec_d = parse_date_flexible(row.get("recDate"))
            bc_start = parse_date_flexible(row.get("bcStartDate"))
            bcast_d = parse_date_flexible(row.get("caBroadcastDate"))
            face_val_raw = str(row.get("faceVal") or "").strip()
            face_val = float(face_val_raw) if face_val_raw.replace(".", "", 1).isdigit() else None

            if "annual general meeting" in subject.lower() or "extra ordinary general meeting" in subject.lower():
                if ex_d or bc_start:
                    cal_d = ex_d or bc_start
                    assert cal_d is not None
                    ev_type = "egm" if "extra" in subject.lower() else "agm"
                    cal_items.append(
                        EarningsCalendarEventRecord(
                            calendar_event_id=make_stable_id("cal", entity.entity_id, ev_type, str(cal_d), subject[:40]),
                            entity_id=entity.entity_id,
                            company_id=entity.company_id,
                            event_type=ev_type,  # type: ignore[arg-type]
                            title=f"{entity.display_name}: {subject}",
                            scheduled_date=cal_d,
                            timezone_name="Asia/Kolkata",
                            confirmation_status="completed" if cal_d < date.today() else "confirmed",
                            announcement_source=self.provider_id,
                        )
                    )
                # If the subject ONLY mentions AGM (not combined with Dividend/etc.), keep calendar & skip action
                if "div" not in subject.lower() and "bonus" not in subject.lower() and "split" not in subject.lower():
                    continue

            action_type, extra = _parse_nse_action_subject(subject)
            key_date = str(ex_d or rec_d or bcast_d or "")
            action_id = make_stable_id("act", entity.entity_id, self.provider_id, action_type, key_date, subject[:60])
            actions.append(
                CorporateActionRecord(
                    action_id=action_id,
                    entity_id=entity.entity_id,
                    company_id=entity.company_id,
                    instrument_id=entity.instrument_id,
                    action_type=action_type,
                    original_description=subject,
                    announcement_date=bcast_d,
                    ex_date=ex_d,
                    record_date=rec_d,
                    effective_date=ex_d,
                    face_value=face_val,
                    primary_provider=self.provider_id,
                    confirmation_status="completed" if ex_d and ex_d <= date.today() else "confirmed",
                    source_references=[{"provider": self.provider_id, "isin": row.get("isin"), "series": row.get("series")}],
                    **extra,
                )
            )
        return actions, cal_items, 1

    def fetch_board_meetings_and_calendar(
        self,
        entity: CorporateEntitySpec,
    ) -> tuple[list[EarningsCalendarEventRecord], list[CorporateDocumentRecord], int]:
        if not entity.nse_symbol:
            return [], [], 0
        events: list[EarningsCalendarEventRecord] = []
        docs: list[CorporateDocumentRecord] = []
        seen_ids: set[str] = set()
        reqs = 0

        for endpoint in ("/api/corporate-board-meetings", "/api/event-calendar"):
            try:
                params = (
                    {"index": "equities", "symbol": entity.nse_symbol}
                    if "board-meetings" in endpoint
                    else {"symbol": entity.nse_symbol}
                )
                payload = self._get_json(endpoint, params=params)
                reqs += 1
            except CorporateProviderError:
                continue
            rows = payload if isinstance(payload, list) else []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                d = parse_date_flexible(row.get("bm_date") or row.get("date"))
                if d is None:
                    continue
                purpose = str(row.get("bm_purpose") or row.get("purpose") or "").strip()
                desc = str(row.get("bm_desc") or "").strip()
                low = f"{purpose} {desc}".lower()
                if "result" in low or "quarter" in low or "financial" in low:
                    ev_type = "board_meeting"
                elif "agm" in low or "annual general" in low:
                    ev_type = "agm"
                elif "egm" in low:
                    ev_type = "egm"
                else:
                    ev_type = "board_meeting" if "board" in endpoint else "other"

                att_url = str(row.get("attachment") or "").strip() or None
                if att_url:
                    try:
                        att_url = assert_allowed_url(att_url, self.config.allowed_hosts)
                    except CorporateProviderError:
                        att_url = None
                doc_ids = []
                if att_url:
                    doc_id = make_stable_id("doc", entity.entity_id, self.provider_id, att_url)
                    doc_ids.append(doc_id)
                    docs.append(
                        CorporateDocumentRecord(
                            document_id=doc_id,
                            entity_id=entity.entity_id,
                            company_id=entity.company_id,
                            provider=self.provider_id,
                            document_type="board_meeting",
                            file_format=_guess_format(att_url, default="xbrl"),  # type: ignore[arg-type]
                            title=f"{entity.display_name} {purpose or 'Board Meeting'} ({d})",
                            source_url=att_url,
                            publication_date=parse_date_flexible(row.get("bm_timestamp")) or d,
                            lifecycle_status="discovered",
                        )
                    )

                decision_bm = self.classifier.classify(title=f"{purpose} {desc}", original_category=purpose or "Board Meeting")
                inferred_period = decision_bm.reporting_period
                cal_id = make_stable_id("cal", entity.entity_id, ev_type, str(d), (purpose or desc)[:40])
                if cal_id in seen_ids:
                    continue
                seen_ids.add(cal_id)
                events.append(
                    EarningsCalendarEventRecord(
                        calendar_event_id=cal_id,
                        entity_id=entity.entity_id,
                        company_id=entity.company_id,
                        event_type=ev_type,  # type: ignore[arg-type]
                        title=f"{entity.display_name}: {purpose or desc[:80] or 'Corporate Event'}",
                        scheduled_date=d,
                        timezone_name="Asia/Kolkata",
                        reporting_period=inferred_period,
                        confirmation_status="completed" if d < date.today() else "confirmed",
                        announcement_source=self.provider_id,
                        source_url=att_url,
                        methodology_note=desc[:300] if desc else None,
                        associated_document_ids=doc_ids,
                    )
                )

        return events, docs, reqs

    def fetch_entity(
        self,
        entity: CorporateEntitySpec,
        *,
        from_date: date | None = None,
        to_date: date | None = None,
        include_annual_reports: bool = True,
        min_annual_report_year: int | None = None,
    ) -> ProviderFetchResult:
        end_d = to_date or date.today()
        start_d = from_date or (end_d - timedelta(days=90))
        result = ProviderFetchResult(provider_id=self.provider_id)

        try:
            anns, docs, reqs = self.fetch_announcements(entity, from_date=start_d, to_date=end_d)
            result.announcements.extend(anns)
            result.documents.extend(docs)
            result.requests_made += reqs
            result.mark_succeeded("announcements")
        except ProviderBlockedError as exc:
            result.warnings.append(str(exc))
            result.mark_failed("announcements", str(exc))
            return result
        except CorporateProviderError as exc:
            msg = f"announcements error for {entity.entity_id}: {exc}"
            result.warnings.append(msg)
            result.mark_failed("announcements", msg)

        self._last_results_errors = []
        try:
            ifr_anns, releases, ifr_docs, reqs2 = self.fetch_integrated_filings_and_results(
                entity, from_date=start_d, to_date=end_d
            )
            result.announcements.extend(ifr_anns)
            result.earnings_releases.extend(releases)
            result.documents.extend(ifr_docs)
            result.requests_made += reqs2
            if self._last_results_errors:
                msg = f"financial_results partial error for {entity.entity_id}: {'; '.join(self._last_results_errors)}"
                result.warnings.append(msg)
                result.mark_failed("financial_results", msg)
            elif entity.nse_symbol:
                result.mark_succeeded("financial_results")
        except ProviderBlockedError as exc:
            result.warnings.append(str(exc))
            result.mark_failed("financial_results", str(exc))
            if result.health is None:
                result.health = getattr(self, "_last_health", None)
        except CorporateProviderError as exc:
            msg = f"financial_results error for {entity.entity_id}: {exc}"
            result.warnings.append(msg)
            result.mark_failed("financial_results", msg)

        if include_annual_reports:
            ar_anns, ar_docs, reqs3 = self.fetch_annual_reports(
                entity, min_to_year=min_annual_report_year or (end_d.year - 5)
            )
            result.announcements.extend(ar_anns)
            result.documents.extend(ar_docs)
            result.requests_made += reqs3

        try:
            actions, ca_cal, reqs4 = self.fetch_corporate_actions(entity)
            result.actions.extend(actions)
            result.calendar.extend(ca_cal)
            result.requests_made += reqs4
            result.mark_succeeded("actions")
        except CorporateProviderError as exc:
            msg = f"actions error for {entity.entity_id}: {exc}"
            result.warnings.append(msg)
            result.mark_failed("actions", msg)

        try:
            bm_cal, bm_docs, reqs5 = self.fetch_board_meetings_and_calendar(entity)
            result.calendar.extend(bm_cal)
            result.documents.extend(bm_docs)
            result.requests_made += reqs5
            result.mark_succeeded("calendar")
        except CorporateProviderError as exc:
            msg = f"calendar error for {entity.entity_id}: {exc}"
            result.warnings.append(msg)
            result.mark_failed("calendar", msg)

        return result

    def download_document_bytes(self, url: str, *, is_xml: bool = False) -> tuple[bytes, str]:
        """Download attachment from NSE hosts, compute SHA-256, and check XML DTD safety."""
        raw, _ = self.download_bytes(
            url,
            headers={
                "User-Agent": DEFAULT_USER_AGENT,
                "Accept": "*/*",
                "Referer": f"{NSE_BASE_URL}/",
            },
            allowed_hosts=self.config.allowed_hosts,
        )
        if is_xml or url.lower().endswith(".xml"):
            validate_xml_no_dtd(raw)
        return raw, compute_sha256(raw)
