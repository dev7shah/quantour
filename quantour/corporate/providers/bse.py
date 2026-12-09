"""BSE corporate disclosure provider: honest HTTP 403 detection + authorized CSV/JSON manual import."""

from __future__ import annotations

import csv
from datetime import UTC, date, datetime
import io
import json
from pathlib import Path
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
    CorporateDocumentRecord,
    CorporateEntitySpec,
    ProviderConfigSpec,
    ProviderHealthStatus,
)
from quantour.corporate.providers.base import (
    DEFAULT_USER_AGENT,
    BaseCorporateProvider,
    CorporateProviderError,
    ProviderFetchResult,
    assert_allowed_url,
    make_stable_id,
    parse_date_flexible,
    parse_exchange_datetime,
)
from quantour.corporate.providers.nse import _guess_format, _parse_nse_action_subject
from quantour.corporate.registry import CorporateRegistry, get_corporate_registry

BSE_HEALTH_ENDPOINT = (
    "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
    "?pageno=1&strCat=-1&strPrevDate=20261201&strScrip=500180&strSearch=P&strToDate=20261209&strType=C"
)
BSE_ATTACH_LIVE_PREFIX = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/"


def _bse_attachment_url(raw: Any, allowed_hosts: list[str]) -> str | None:
    val = str(raw or "").strip()
    if not val or val in {"-", "N/A", "null", "None"}:
        return None
    candidate = val if val.startswith(("http://", "https://")) else f"{BSE_ATTACH_LIVE_PREFIX}{val.lstrip('/')}"
    try:
        return assert_allowed_url(candidate, allowed_hosts)
    except CorporateProviderError:
        return None


class BseCorporateProvider(BaseCorporateProvider):
    """BSE disclosure provider that accurately reports WAF HTTP 403 blocks and supports authorized imports."""

    def __init__(
        self,
        config: ProviderConfigSpec,
        *,
        registry: CorporateRegistry | None = None,
        classifier: DeterministicAnnouncementClassifier | None = None,
        session=None,
        cache_root: Path | None = None,
    ) -> None:
        super().__init__(config, session=session, cache_root=cache_root)
        self.registry = registry or get_corporate_registry()
        self.classifier = classifier or DeterministicAnnouncementClassifier(self.registry)

    def health_check(self) -> ProviderHealthStatus:
        now = datetime.now(UTC)
        try:
            resp = self._request(
                BSE_HEALTH_ENDPOINT,
                headers={
                    "User-Agent": DEFAULT_USER_AGENT,
                    "Accept": "application/json, text/plain, */*",
                    "Referer": "https://www.bseindia.com/",
                    "Origin": "https://www.bseindia.com",
                },
                allow_403=True,
            )
            if resp.status_code == 403:
                return ProviderHealthStatus(
                    provider_id=self.provider_id,
                    status="blocked_403",
                    http_status=403,
                    checked_at_utc=now,
                    message=(
                        "Automated HTTP access to api.bseindia.com returned HTTP 403 Access Denied. "
                        "Use official BSE CSV/JSON export import (manual_import_only)."
                    ),
                    capabilities=self.config.supported_capabilities,
                )
            return ProviderHealthStatus(
                provider_id=self.provider_id,
                status="healthy",
                http_status=resp.status_code,
                checked_at_utc=now,
                message="BSE disclosure endpoint reachable.",
                capabilities=self.config.supported_capabilities,
            )
        except Exception as exc:
            return ProviderHealthStatus(
                provider_id=self.provider_id,
                status="degraded",
                http_status=None,
                checked_at_utc=now,
                message=f"BSE check failed: {type(exc).__name__}",
                capabilities=self.config.supported_capabilities,
            )

    def fetch_entity(
        self,
        entity: CorporateEntitySpec,
        *,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> ProviderFetchResult:
        """Honest probe without bypassing WAF/403 controls."""
        status = self.health_check()
        msg = (
            f"bse_corporate ({entity.entity_id}): {status.status} "
            f"(HTTP {status.http_status or 'N/A'}) — {status.message}"
        )
        return ProviderFetchResult(
            provider_id=self.provider_id,
            warnings=[msg] if status.status != "healthy" else [],
            requests_made=1,
            health=status,
        )

    def import_announcements_rows(
        self,
        rows: list[dict[str, Any]],
        *,
        default_entity_id: str | None = None,
    ) -> ProviderFetchResult:
        """Import authorized BSE CSV/JSON announcement rows into normalized corporate records."""
        now = datetime.now(UTC)
        res = ProviderFetchResult(provider_id=self.provider_id)

        for idx, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            # Normalize case-insensitive keys
            norm = {str(k).strip().lower(): v for k, v in row.items()}
            scrip = str(norm.get("scrip_cd") or norm.get("scrip code") or norm.get("bse_code") or "").strip()
            comp_name = str(norm.get("slongname") or norm.get("company name") or norm.get("company") or "").strip()
            entity = (
                self.registry.get(scrip)
                or self.registry.get(comp_name)
                or (self.registry.get(default_entity_id) if default_entity_id else None)
            )
            if entity is None:
                res.warnings.append(f"BSE row {idx}: could not resolve entity for scrip={scrip!r} company={comp_name!r}")
                continue

            title = str(
                norm.get("newssub")
                or norm.get("headline")
                or norm.get("subject")
                or norm.get("title")
                or ""
            ).strip()
            if not title:
                res.warnings.append(f"BSE row {idx}: missing headline/subject")
                continue

            orig_cat = str(
                norm.get("categoryname") or norm.get("category") or norm.get("subcatname") or "BSE Filing"
            ).strip()
            desc = str(norm.get("more") or norm.get("description") or "").strip()
            dt_raw = (
                norm.get("news_dt")
                or norm.get("dt_tm")
                or norm.get("dissem_dt")
                or norm.get("date")
                or norm.get("publication_date")
            )
            pub_utc, pub_ex = parse_exchange_datetime(dt_raw)
            ev_date = parse_date_flexible(dt_raw) or pub_utc.date()

            orig_source_id = str(norm.get("newsid") or norm.get("id") or make_stable_id("bse", entity.entity_id, title, pub_ex))
            att_url = _bse_attachment_url(
                norm.get("attachmentname") or norm.get("attachment") or norm.get("url") or norm.get("pdf"),
                self.config.allowed_hosts,
            )
            fmt = _guess_format(att_url, default="pdf") if att_url else "pdf"
            attachments = (
                [AttachmentRef(url=att_url, file_format=fmt, title=title, attachment_kind="primary")]
                if att_url
                else []
            )
            decision = self.classifier.classify(title=title, original_category=orig_cat, description=desc)
            period = decision.reporting_period
            scope = decision.reporting_scope
            ann_id = make_stable_id("ann", self.provider_id, entity.entity_id, orig_source_id)

            res.announcements.append(
                CorporateAnnouncementRecord(
                    announcement_id=ann_id,
                    entity_id=entity.entity_id,
                    company_id=entity.company_id,
                    instrument_id=entity.instrument_id,
                    provider=self.provider_id,
                    exchange="BSE",
                    original_source_id=orig_source_id,
                    original_title=title,
                    normalized_title=normalize_announcement_title(title),
                    original_category=orig_cat,
                    normalized_category=decision.primary_category,
                    multi_label_categories=decision.multi_label_categories,
                    classification_status=decision.classification_status,
                    classification_rule_version=decision.rule_version,
                    publication_timestamp_utc=pub_utc,
                    publication_timestamp_exchange=pub_ex,
                    event_date=ev_date,
                    first_discovered_at_utc=now,
                    acquired_at_utc=now,
                    last_updated_at_utc=now,
                    original_description=desc or None,
                    source_url=att_url,
                    attachment_count=len(attachments),
                    attachments=attachments,
                    reporting_period=period,
                    reporting_scope=scope,
                    materiality=decision.materiality,
                    acquisition_status="imported",
                    raw_payload=dict(row),
                )
            )
            if att_url:
                res.documents.append(
                    CorporateDocumentRecord(
                        document_id=make_stable_id("doc", entity.entity_id, self.provider_id, att_url),
                        entity_id=entity.entity_id,
                        company_id=entity.company_id,
                        provider=self.provider_id,
                        document_type=decision.primary_category,
                        file_format=fmt,  # type: ignore[arg-type]
                        title=title,
                        source_url=att_url,
                        publication_date=ev_date,
                        reporting_period=period,
                        reporting_scope=scope,
                        announcement_id=ann_id,
                        lifecycle_status="discovered",
                    )
                )

        return res

    def import_actions_rows(
        self,
        rows: list[dict[str, Any]],
        *,
        default_entity_id: str | None = None,
    ) -> ProviderFetchResult:
        """Import authorized BSE corporate action rows (CSV/JSON) with validation metadata."""
        res = ProviderFetchResult(provider_id=self.provider_id)
        for idx, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            norm = {str(k).strip().lower(): v for k, v in row.items()}
            scrip = str(norm.get("scrip_cd") or norm.get("security code") or norm.get("bse_code") or "").strip()
            comp = str(norm.get("company name") or norm.get("comp") or "").strip()
            entity = (
                self.registry.get(scrip)
                or self.registry.get(comp)
                or (self.registry.get(default_entity_id) if default_entity_id else None)
            )
            if entity is None:
                res.warnings.append(f"BSE action row {idx}: could not resolve entity for scrip={scrip!r}")
                continue
            purpose = str(norm.get("purpose") or norm.get("subject") or "").strip()
            if not purpose:
                continue
            ex_d = parse_date_flexible(norm.get("ex date") or norm.get("ex_date") or norm.get("exdate"))
            rec_d = parse_date_flexible(norm.get("record date") or norm.get("record_date") or norm.get("recdate"))
            action_type: ActionType
            action_type, extra = _parse_nse_action_subject(purpose)
            res.actions.append(
                CorporateActionRecord(
                    action_id=make_stable_id("act", entity.entity_id, self.provider_id, action_type, str(ex_d or rec_d or ""), purpose[:50]),
                    entity_id=entity.entity_id,
                    company_id=entity.company_id,
                    instrument_id=entity.instrument_id,
                    action_type=action_type,
                    original_description=purpose,
                    ex_date=ex_d,
                    record_date=rec_d,
                    effective_date=ex_d,
                    primary_provider=self.provider_id,
                    confirmation_status="completed" if ex_d and ex_d <= date.today() else "confirmed",
                    source_references=[{"provider": self.provider_id, "scrip": scrip, "import": "bse_manual"}],
                    **extra,
                )
            )
        return res

    def import_from_file(
        self,
        path: Path,
        *,
        kind: str = "announcements",
        default_entity_id: str | None = None,
    ) -> ProviderFetchResult:
        """Parse local CSV or JSON BSE export into normalized announcements or corporate actions."""
        if not path.exists():
            raise CorporateProviderError(f"BSE import file not found: {path}")
        raw_text = path.read_text(encoding="utf-8-sig")
        if path.suffix.lower() == ".json":
            loaded = json.loads(raw_text)
            rows = loaded if isinstance(loaded, list) else loaded.get("Table", loaded.get("data", []))
        else:
            rows = list(csv.DictReader(io.StringIO(raw_text)))
        if kind == "actions":
            return self.import_actions_rows(rows, default_entity_id=default_entity_id)
        return self.import_announcements_rows(rows, default_entity_id=default_entity_id)
