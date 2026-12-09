"""Official corporate Investor Relations (IR) portal crawler, manifest sync, and manual registration."""

from __future__ import annotations

from datetime import UTC, date, datetime
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import unquote, urljoin, urlparse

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
    DEFAULT_USER_AGENT,
    BaseCorporateProvider,
    CorporateProviderError,
    ProviderFetchResult,
    assert_allowed_url,
    compute_sha256,
    make_stable_id,
    parse_date_flexible,
    parse_exchange_datetime,
)
from quantour.corporate.providers.nse import _guess_format
from quantour.corporate.registry import CorporateRegistry, get_corporate_registry

_DISCLOSURE_EXT_RE = re.compile(r"\.(?:pdf|xml|xbrl|xlsx|xls|csv|zip)(?:$|\?)", re.IGNORECASE)
_KEYWORD_HINT_RE = re.compile(
    r"(?:result|earning|quarter|q[1-4]|fy\d{2,4}|annual|report|presentation|investor|"
    r"press|release|transcript|call|basel|pillar|financial|shareholding|agm|disclosure|filing)",
    re.IGNORECASE,
)


class _AnchorExtractor(HTMLParser):
    """Stdlib HTML anchor extractor (no external BeautifulSoup/lxml requirement in clean CI)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._in_a = False
        self._href = ""
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            attr_map = dict(attrs)
            href = (attr_map.get("href") or "").strip()
            if href and not href.startswith(("javascript:", "mailto:", "tel:", "#")):
                self._in_a = True
                self._href = href
                self._chunks = [attr_map.get("title") or attr_map.get("aria-label") or ""]

    def handle_data(self, data: str) -> None:
        if self._in_a:
            self._chunks.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._in_a:
            text = re.sub(r"\s+", " ", " ".join(self._chunks)).strip()
            if self._href:
                self.links.append((self._href, text))
            self._in_a = False
            self._href = ""
            self._chunks = []


def extract_disclosure_links_from_html(
    html_text: str,
    *,
    base_url: str,
    allowed_hosts: list[str],
    max_links: int = 80,
) -> list[tuple[str, str]]:
    """Parse anchor links from IR HTML and keep allowlisted disclosure attachments/pages."""
    parser = _AnchorExtractor()
    parser.feed(html_text)
    parser.close()

    results: list[tuple[str, str]] = []
    seen_urls: set[str] = set()
    for raw_href, text in parser.links:
        abs_url = urljoin(base_url, raw_href)
        parsed = urlparse(abs_url)
        clean_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        if parsed.query:
            clean_url = f"{clean_url}?{parsed.query}"
        if clean_url in seen_urls:
            continue
        try:
            assert_allowed_url(clean_url, allowed_hosts)
        except CorporateProviderError:
            continue

        is_doc_ext = bool(_DISCLOSURE_EXT_RE.search(clean_url))
        has_hint = bool(_KEYWORD_HINT_RE.search(f"{clean_url} {text}"))
        if not is_doc_ext and not has_hint:
            continue
        if not is_doc_ext:
            # Skip navigation links unless they point to an explicit disclosure document
            continue
        seen_urls.add(clean_url)
        label = text or Path(parsed.path).name or clean_url
        results.append((clean_url, label[:240]))
        if len(results) >= max_links:
            break
    return results


class OfficialIrProvider(BaseCorporateProvider):
    """Official issuer Investor Relations portal adapter, manifest reconciler, and manual registrant."""

    def __init__(
        self,
        config: ProviderConfigSpec,
        *,
        registry: CorporateRegistry | None = None,
        classifier: DeterministicAnnouncementClassifier | None = None,
        manifest_path: Path | None = None,
        session=None,
        cache_root: Path | None = None,
    ) -> None:
        super().__init__(config, session=session, cache_root=cache_root)
        self.registry = registry or get_corporate_registry()
        self.classifier = classifier or DeterministicAnnouncementClassifier(self.registry)
        self.manifest_path = manifest_path or (
            Path(__file__).resolve().parents[3] / "data" / "raw" / "source_manifest.json"
        )

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": DEFAULT_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

    def health_check(self) -> ProviderHealthStatus:
        now = datetime.now(UTC)
        test_url = "https://www.airtel.in/about-bharti/equity/results"
        try:
            resp = self._request(test_url, headers=self._headers(), allow_403=True)
            if resp.status_code == 403:
                return ProviderHealthStatus(
                    provider_id=self.provider_id,
                    status="blocked_403",
                    http_status=403,
                    checked_at_utc=now,
                    message="Sample issuer IR portal returned HTTP 403.",
                    capabilities=self.config.supported_capabilities,
                )
            return ProviderHealthStatus(
                provider_id=self.provider_id,
                status="healthy",
                http_status=resp.status_code,
                checked_at_utc=now,
                message="Official issuer IR portals reachable.",
                capabilities=self.config.supported_capabilities,
            )
        except Exception as exc:
            return ProviderHealthStatus(
                provider_id=self.provider_id,
                status="degraded",
                http_status=None,
                checked_at_utc=now,
                message=f"IR portal probe error: {type(exc).__name__}",
                capabilities=self.config.supported_capabilities,
            )

    def sync_manifest_sources(self, entity: CorporateEntitySpec) -> ProviderFetchResult:
        """Index official IR documents already registered in data/raw/source_manifest.json."""
        res = ProviderFetchResult(provider_id=self.provider_id)
        if not self.manifest_path.exists():
            return res
        try:
            loaded = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            res.warnings.append(f"Could not read manifest {self.manifest_path.name}: {exc}")
            return res

        entries = loaded if isinstance(loaded, list) else loaded.get("sources", loaded.get("documents", []))
        if not isinstance(entries, list):
            return res

        now = datetime.now(UTC)
        for item in entries:
            if not isinstance(item, dict):
                continue
            cid = str(item.get("company_id") or item.get("company") or "").strip().lower()
            resolved = self.registry.get(cid) if cid else None
            if resolved is None or resolved.entity_id != entity.entity_id:
                # Note: manifest 'jio' maps to fundamental_company_id 'jio' (alias on rjil/jio)
                if cid != (entity.fundamental_company_id or entity.company_id).lower():
                    continue

            url = str(item.get("source_url") or item.get("url") or "").strip() or None
            if url:
                try:
                    url = assert_allowed_url(url, self.config.allowed_hosts)
                except CorporateProviderError:
                    # Keep reference metadata even if archival CDN domain isn't in IR crawl list
                    pass
            local_rel = str(item.get("local_path") or item.get("file_path") or item.get("path") or "").strip() or None
            title = str(item.get("title") or item.get("description") or item.get("document_type") or "Official IR Document").strip()
            period = str(item.get("reporting_period") or item.get("period") or "").strip() or None
            doc_type = str(item.get("document_type") or item.get("source_type") or "financial_results").strip()
            pub_raw = item.get("publication_date") or item.get("published_at") or item.get("acquired_at")
            pub_d = parse_date_flexible(pub_raw)
            pub_utc, pub_ex = parse_exchange_datetime(pub_raw, fallback_date=pub_d or date(2026, 3, 31))
            fmt = _guess_format(local_rel or url, default="pdf")
            if fmt not in {"pdf", "xbrl", "xml", "html", "xlsx", "csv", "txt"}:
                fmt = "pdf"

            doc_key = local_rel or url or title
            doc_id = make_stable_id("doc", entity.entity_id, "manifest", doc_key)
            ann_id = make_stable_id("ann", self.provider_id, entity.entity_id, doc_key)
            decision = self.classifier.classify(title=title, original_category=doc_type, doc_type=doc_type)

            res.announcements.append(
                CorporateAnnouncementRecord(
                    announcement_id=ann_id,
                    entity_id=entity.entity_id,
                    company_id=entity.company_id,
                    instrument_id=entity.instrument_id,
                    provider=self.provider_id,
                    exchange="IR",
                    original_source_id=f"manifest:{doc_key[:120]}",
                    original_title=title,
                    normalized_title=normalize_announcement_title(title),
                    original_category=doc_type,
                    normalized_category=decision.primary_category,
                    multi_label_categories=decision.multi_label_categories,
                    classification_status=decision.classification_status,
                    publication_timestamp_utc=pub_utc,
                    publication_timestamp_exchange=pub_ex,
                    event_date=pub_d or pub_utc.date(),
                    first_discovered_at_utc=now,
                    acquired_at_utc=now,
                    last_updated_at_utc=now,
                    source_url=url,
                    attachment_count=1 if (url or local_rel) else 0,
                    attachments=(
                        [
                            AttachmentRef(
                                url=url,
                                local_path=local_rel,
                                file_format=fmt,
                                sha256=item.get("sha256"),
                                title=title,
                            )
                        ]
                        if (url or local_rel)
                        else []
                    ),
                    reporting_period=period,
                    materiality=decision.materiality,
                    acquisition_status="manifest_linked",
                    raw_payload=item,
                )
            )
            res.documents.append(
                CorporateDocumentRecord(
                    document_id=doc_id,
                    entity_id=entity.entity_id,
                    company_id=entity.company_id,
                    provider=self.provider_id,
                    document_type=decision.primary_category,
                    file_format=fmt,  # type: ignore[arg-type]
                    title=title,
                    source_url=url,
                    local_path=local_rel,
                    sha256=item.get("sha256"),
                    publication_date=pub_d,
                    reporting_period=period,
                    announcement_id=ann_id,
                    lifecycle_status="registered" if local_rel else "discovered",
                )
            )
        return res

    def crawl_ir_pages(
        self,
        entity: CorporateEntitySpec,
        *,
        max_links_per_page: int = 40,
    ) -> ProviderFetchResult:
        """Scan configured official IR pages for disclosure document links."""
        res = ProviderFetchResult(provider_id=self.provider_id)
        urls: list[str] = []
        if entity.ir_website:
            urls.append(entity.ir_website)
        for feed in entity.ir_feeds:
            if feed not in urls:
                urls.append(feed)

        if not urls:
            return res

        now = datetime.now(UTC)
        seen_urls: set[str] = set()

        for page_url in urls:
            try:
                resp = self._request(page_url, headers=self._headers(), allow_403=True)
                res.requests_made += 1
                if resp.status_code == 403:
                    msg = f"official_ir {entity.entity_id}: HTTP 403 on {page_url}"
                    res.warnings.append(msg)
                    res.mark_failed("announcements", msg)
                    continue
                links = extract_disclosure_links_from_html(
                    resp.text,
                    base_url=resp.url or page_url,
                    allowed_hosts=self.config.allowed_hosts,
                    max_links=max_links_per_page,
                )
            except CorporateProviderError as exc:
                msg = f"official_ir {entity.entity_id}: {exc}"
                res.warnings.append(msg)
                res.mark_failed("announcements", msg)
                continue

            for doc_url, link_label in links:
                if doc_url in seen_urls:
                    continue
                seen_urls.add(doc_url)
                fmt = _guess_format(doc_url, default="pdf")
                if fmt not in {"pdf", "xbrl", "xml", "html", "xlsx", "csv", "txt"}:
                    fmt = "pdf"
                decoded_label = unquote(link_label)
                decoded_url = unquote(doc_url)
                decision = self.classifier.classify(title=f"{decoded_label} {decoded_url}", original_category="Official IR")
                period = decision.reporting_period
                scope = decision.reporting_scope
                parsed_d = parse_date_flexible(decoded_label) or parse_date_flexible(decoded_url)
                if parsed_d and parsed_d > date.today():
                    parsed_d = None
                if parsed_d is None and period and len(period) >= 6 and period[:4].isdigit():
                    yr_v = int(period[:4])
                    q_v = int(period[-1]) if period[-1].isdigit() else 4
                    month_end_map = {1: (3, 31), 2: (6, 30), 3: (9, 30), 4: (12, 31)}
                    mm, dd = month_end_map.get(q_v, (3, 31))
                    parsed_d = date(yr_v, mm, dd)
                elif parsed_d is None:
                    yr_m = re.search(r"\b(20\d{2})\b", f"{decoded_label} {decoded_url}")
                    if yr_m and int(yr_m.group(1)) <= date.today().year:
                        parsed_d = date(int(yr_m.group(1)), 6, 30)
                if parsed_d and parsed_d > date.today():
                    parsed_d = None
                pub_d = parsed_d or date(2026, 3, 31)
                pub_utc, pub_ex = parse_exchange_datetime(pub_d)
                ann_id = make_stable_id("ann", self.provider_id, entity.entity_id, doc_url)
                doc_id = make_stable_id("doc", entity.entity_id, self.provider_id, doc_url)

                res.announcements.append(
                    CorporateAnnouncementRecord(
                        announcement_id=ann_id,
                        entity_id=entity.entity_id,
                        company_id=entity.company_id,
                        instrument_id=entity.instrument_id,
                        provider=self.provider_id,
                        exchange="IR",
                        original_source_id=doc_url[:180],
                        original_title=decoded_label,
                        normalized_title=normalize_announcement_title(decoded_label),
                        original_category="Official IR Portal",
                        normalized_category=decision.primary_category,
                        multi_label_categories=decision.multi_label_categories,
                        classification_status=decision.classification_status,
                        publication_timestamp_utc=pub_utc,
                        publication_timestamp_exchange=pub_ex,
                        event_date=pub_d,
                        first_discovered_at_utc=now,
                        acquired_at_utc=now,
                        last_updated_at_utc=now,
                        source_url=doc_url,
                        attachment_count=1,
                        attachments=[AttachmentRef(url=doc_url, file_format=fmt, title=link_label)],
                        reporting_period=period,
                        reporting_scope=scope,
                        materiality=decision.materiality,
                        raw_payload={"ir_page": page_url, "label": link_label},
                    )
                )
                res.documents.append(
                    CorporateDocumentRecord(
                        document_id=doc_id,
                        entity_id=entity.entity_id,
                        company_id=entity.company_id,
                        provider=self.provider_id,
                        document_type=decision.primary_category,
                        file_format=fmt,  # type: ignore[arg-type]
                        title=link_label,
                        source_url=doc_url,
                        publication_date=pub_d,
                        reporting_period=period,
                        reporting_scope=scope,
                        announcement_id=ann_id,
                        lifecycle_status="discovered",
                    )
                )

        return res

    def fetch_entity(
        self,
        entity: CorporateEntitySpec,
        *,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> ProviderFetchResult:
        res = self.crawl_ir_pages(entity)
        manifest_res = self.sync_manifest_sources(entity)
        seen_ann = {a.announcement_id for a in res.announcements}
        for ann in manifest_res.announcements:
            if ann.announcement_id not in seen_ann:
                res.announcements.append(ann)
                seen_ann.add(ann.announcement_id)
        seen_doc = {d.document_id for d in res.documents}
        for doc in manifest_res.documents:
            if doc.document_id not in seen_doc:
                res.documents.append(doc)
                seen_doc.add(doc.document_id)
        res.warnings.extend(manifest_res.warnings)
        if not res.failed_datasets and urls:
            res.mark_succeeded("announcements")
        return res

    def register_manual_document(
        self,
        *,
        entity: CorporateEntitySpec,
        file_path: Path,
        title: str | None = None,
        document_type: str = "financial_results",
        reporting_period: str | None = None,
        reporting_scope: str | None = None,
        publication_date: date | None = None,
        source_url: str | None = None,
    ) -> tuple[CorporateAnnouncementRecord, CorporateDocumentRecord]:
        """Register an explicitly provided local IR disclosure file into Part 2 models."""
        if not file_path.exists() or not file_path.is_file():
            raise CorporateProviderError(f"Manual IR file not found: {file_path}")
        raw = file_path.read_bytes()
        sha = compute_sha256(raw)
        fmt = _guess_format(file_path.name, default="pdf")
        if fmt not in {"pdf", "xbrl", "xml", "html", "xlsx", "csv", "txt"}:
            fmt = "pdf"
        now = datetime.now(UTC)
        clean_title = (title or file_path.stem.replace("_", " ").replace("-", " ")).strip()
        pub_d = publication_date or now.date()
        pub_utc, pub_ex = parse_exchange_datetime(pub_d)
        decision = self.classifier.classify(title=clean_title, original_category=document_type, doc_type=document_type)
        period = reporting_period or decision.reporting_period
        scope = reporting_scope or decision.reporting_scope

        ann_id = make_stable_id("ann", self.provider_id, entity.entity_id, sha[:24])
        doc_id = make_stable_id("doc", entity.entity_id, self.provider_id, sha)
        ann = CorporateAnnouncementRecord(
            announcement_id=ann_id,
            entity_id=entity.entity_id,
            company_id=entity.company_id,
            instrument_id=entity.instrument_id,
            provider=self.provider_id,
            exchange="IR",
            original_source_id=f"manual:{sha[:24]}",
            original_title=clean_title,
            normalized_title=normalize_announcement_title(clean_title),
            original_category=document_type,
            normalized_category=decision.primary_category,
            multi_label_categories=decision.multi_label_categories,
            classification_status=decision.classification_status,
            publication_timestamp_utc=pub_utc,
            publication_timestamp_exchange=pub_ex,
            event_date=pub_d,
            first_discovered_at_utc=now,
            acquired_at_utc=now,
            last_updated_at_utc=now,
            source_url=source_url,
            attachment_count=1,
            attachments=[
                AttachmentRef(
                    url=source_url,
                    local_path=str(file_path.resolve()),
                    file_format=fmt,
                    file_size_bytes=len(raw),
                    sha256=sha,
                    title=clean_title,
                )
            ],
            document_hashes=[sha],
            reporting_period=period,
            reporting_scope=scope,
            materiality=decision.materiality,
            acquisition_status="manual_registered",
        )
        doc = CorporateDocumentRecord(
            document_id=doc_id,
            entity_id=entity.entity_id,
            company_id=entity.company_id,
            provider=self.provider_id,
            document_type=decision.primary_category,
            file_format=fmt,  # type: ignore[arg-type]
            title=clean_title,
            source_url=source_url,
            local_path=str(file_path.resolve()),
            sha256=sha,
            file_size_bytes=len(raw),
            publication_date=pub_d,
            reporting_period=period,
            reporting_scope=scope,
            announcement_id=ann_id,
            lifecycle_status="checksum_verified",
        )
        return ann, doc
