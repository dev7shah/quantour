"""Cross-source corporate disclosure deduplication, revision detection, and reconciliation."""

from __future__ import annotations

from datetime import timedelta
import hashlib
import re

from quantour.corporate.models import (
    CorporateAnnouncementRecord,
    CorporateEventRecord,
    CorporateEventSourceLink,
    MatchKind,
)

_STOP_WORDS = frozenset(
    {
        "the", "and", "for", "of", "to", "in", "on", "with", "under", "regulation",
        "reg", "sebi", "lodr", "exchange", "intimation", "limited", "ltd", "has",
        "informed", "submitted", "copy", "please", "find", "enclosed", "herewith",
    }
)
_GROUPABLE_EARNINGS_CATS = frozenset(
    {
        "board_meeting",
        "board_outcome",
        "financial_results",
        "earnings_release",
        "investor_presentation",
        "earnings_call",
    }
)


def _title_tokens(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9]+", str(text or "").lower())
    return {t for t in tokens if len(t) >= 3 and t not in _STOP_WORDS}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _stable_id(prefix: str, key: str) -> str:
    return f"{prefix}_{hashlib.sha256(key.encode('utf-8')).hexdigest()[:16]}"


def _infer_announcement_scope(ann: CorporateAnnouncementRecord) -> str | None:
    """Resolve explicit standalone vs consolidated scope without conflating dual filings."""
    explicit = str(ann.reporting_scope or "").strip().lower()
    if explicit in {"standalone", "consolidated"}:
        return explicit
    if explicit == "both":
        return "both"
    att_text = " ".join(
        f"{att.title or ''} {att.url or ''} {att.local_path or ''}"
        for att in ann.attachments
    )
    corpus = f"{ann.original_title} {ann.normalized_title} {ann.original_description or ''} {att_text}".lower()
    has_stand = bool(re.search(r"\b(?:standalone|non-consolidated|solo)\b", corpus))
    has_cons = bool(re.search(r"\bconsolidated\b", corpus))
    if has_stand and not has_cons:
        return "standalone"
    if has_cons and not has_stand:
        return "consolidated"
    if has_stand and has_cons:
        return "both"
    return None


def _scopes_compatible(scope_a: str | None, scope_b: str | None) -> bool:
    """Reject merges between standalone and consolidated scopes, including mixed scope vs unscoped attachments."""
    if not scope_a or not scope_b:
        return True
    if {scope_a, scope_b} == {"standalone", "consolidated"}:
        return False
    return True


def _attachment_filenames(ann: CorporateAnnouncementRecord) -> set[str]:
    names: set[str] = set()
    for att in ann.attachments:
        ref = att.url or att.local_path or ""
        if ref:
            base = ref.rsplit("/", 1)[-1].split("?", 1)[0].strip().lower()
            if base:
                names.add(base)
    return names


def reconcile_announcements_to_events(
    announcements: list[CorporateAnnouncementRecord],
) -> tuple[
    list[CorporateAnnouncementRecord],
    list[CorporateEventRecord],
    list[CorporateEventSourceLink],
]:
    """Reconcile announcements across NSE/BSE/IR/EDGAR into canonical events without merging distinct events.

    Distinguishes:
    1. Identical source records (`identical_source`)
    2. Duplicate documents by checksum/URL (`duplicate_document`)
    3. Cross-exchange / cross-provider equivalents (`cross_exchange_equivalent`)
    4. Revised/updated disclosures (`revised_announcement`)
    5. Related follow-up disclosures grouped by `(entity_id, reporting_period)` (`follow_up`)
    """
    ordered = sorted(
        announcements,
        key=lambda a: (a.entity_id, a.publication_timestamp_utc, a.provider, a.announcement_id),
    )
    events_by_id: dict[str, CorporateEventRecord] = {}
    links: list[CorporateEventSourceLink] = []
    updated_anns: list[CorporateAnnouncementRecord] = []

    # Fast lookup indexes by entity
    by_provider_src: dict[tuple[str, str, str], str] = {}
    by_hash: dict[tuple[str, str], str] = {}
    by_url: dict[tuple[str, str], str] = {}
    entity_events: dict[str, list[CorporateEventRecord]] = {}
    event_scopes: dict[str, str | None] = {}
    event_attachments: dict[str, set[str]] = {}

    for ann in ordered:
        ann_scope = _infer_announcement_scope(ann)
        ann_files = _attachment_filenames(ann)
        matched_event_id: str | None = None
        match_kind: MatchKind = "identical_source"
        confidence = 1.0
        reason = "primary_discovery"

        src_key = (ann.entity_id, ann.provider, ann.original_source_id)
        if src_key in by_provider_src:
            cand_id = by_provider_src[src_key]
            if _scopes_compatible(event_scopes.get(cand_id), ann_scope):
                matched_event_id = cand_id
                match_kind = "revised_announcement" if ann.revision_status == "revised" else "identical_source"
                reason = f"same_provider_source:{ann.provider}:{ann.original_source_id}"

        if matched_event_id is None and ann.document_hashes:
            for digest in ann.document_hashes:
                cand_id = by_hash.get((ann.entity_id, digest))
                if cand_id and _scopes_compatible(event_scopes.get(cand_id), ann_scope):
                    matched_event_id = cand_id
                    match_kind = "duplicate_document"
                    reason = f"exact_sha256:{digest[:12]}"
                    break

        if matched_event_id is None:
            for att in ann.attachments:
                cand_id = by_url.get((ann.entity_id, att.url)) if att.url else None
                if cand_id and _scopes_compatible(event_scopes.get(cand_id), ann_scope):
                    matched_event_id = cand_id
                    match_kind = "duplicate_document"
                    reason = "identical_attachment_url"
                    break

        if matched_event_id is None:
            ann_toks = _title_tokens(ann.normalized_title)
            ann_dt = ann.publication_timestamp_utc
            for existing_ev in entity_events.get(ann.entity_id, []):
                if existing_ev.primary_category == "other" and ann.normalized_category == "other":
                    continue
                ev_scope = event_scopes.get(existing_ev.event_id)
                if not _scopes_compatible(ev_scope, ann_scope):
                    continue
                # Never merge an explicitly scoped filing with an unscoped one when attachments are disjoint
                ev_files = event_attachments.get(existing_ev.event_id, set())
                if (ev_scope != ann_scope) and ev_files and ann_files and not (ev_files & ann_files):
                    continue
                same_day_window = abs((existing_ev.publication_timestamp_utc - ann_dt).total_seconds()) <= 48 * 3600
                if not same_day_window:
                    continue
                same_period = (
                    (not existing_ev.reporting_period and not ann.reporting_period)
                    or existing_ev.reporting_period == ann.reporting_period
                )
                if not same_period:
                    continue
                sim = _jaccard(ann_toks, _title_tokens(existing_ev.canonical_title))
                cat_match = existing_ev.primary_category == ann.normalized_category
                # Cross-exchange matching requires matching scope, category, and genuine title similarity
                cross_provider = ann.provider not in existing_ev.providers
                if ann.revision_status == "revised" and (cat_match or set(existing_ev.categories) & set(ann.multi_label_categories)) and sim >= 0.45:
                    matched_event_id = existing_ev.event_id
                    match_kind = "revised_announcement"
                    confidence = round(max(0.75, sim), 3)
                    reason = f"revision_match(sim={sim:.2f})"
                    break
                if cross_provider and cat_match and sim >= 0.60:
                    matched_event_id = existing_ev.event_id
                    match_kind = "cross_exchange_equivalent"
                    confidence = round(max(0.80, sim), 3)
                    reason = f"cross_provider_match({','.join(existing_ev.providers)}+{ann.provider},sim={sim:.2f})"
                    break

        # Coherent earnings/corporate event grouping across related disclosures
        group_id: str | None = None
        if ann.reporting_period and ann.normalized_category in _GROUPABLE_EARNINGS_CATS:
            group_id = f"grp_{ann.entity_id}_{ann.reporting_period}"

        if matched_event_id is None:
            ev_id = _stable_id(
                "evt",
                f"{ann.entity_id}|{ann.provider}|{ann.original_source_id}|{ann.publication_timestamp_utc.isoformat()}",
            )
            ev = CorporateEventRecord(
                event_id=ev_id,
                entity_id=ann.entity_id,
                company_id=ann.company_id,
                instrument_id=ann.instrument_id,
                event_type=ann.normalized_category,
                primary_category=ann.normalized_category,
                categories=list(dict.fromkeys([ann.normalized_category, *ann.multi_label_categories])),
                materiality=ann.materiality,
                canonical_title=ann.original_title,
                publication_timestamp_utc=ann.publication_timestamp_utc,
                publication_timestamp_exchange=ann.publication_timestamp_exchange,
                event_date=ann.event_date,
                reporting_period=ann.reporting_period,
                reporting_scope=ann.reporting_scope,
                reconciliation_confidence=1.0,
                review_status="auto_reconciled",
                source_count=1,
                providers=[ann.provider],
                dedup_match_reason=reason,
                event_group_id=group_id,
                primary_source_url=ann.source_url or (ann.attachments[0].url if ann.attachments else None),
                attachment_count=ann.attachment_count,
            )
            events_by_id[ev_id] = ev
            entity_events.setdefault(ann.entity_id, []).append(ev)
            matched_event_id = ev_id
            links.append(
                CorporateEventSourceLink(
                    event_id=ev_id,
                    announcement_id=ann.announcement_id,
                    provider=ann.provider,
                    match_kind="identical_source",
                    confidence=1.0,
                    notes="primary_event_anchor",
                )
            )
        else:
            ev = events_by_id[matched_event_id]
            merged_cats = list(dict.fromkeys([*ev.categories, ann.normalized_category, *ann.multi_label_categories]))
            merged_provs = list(dict.fromkeys([*ev.providers, ann.provider]))
            # Prefer IR/official direct title or earlier/revised update cleanly
            canonical_title = ann.original_title if match_kind == "revised_announcement" else ev.canonical_title
            updated_ev = ev.model_copy(
                update={
                    "categories": merged_cats,
                    "providers": merged_provs,
                    "source_count": ev.source_count + 1,
                    "canonical_title": canonical_title,
                    "attachment_count": max(ev.attachment_count, ann.attachment_count),
                    "reconciliation_confidence": min(ev.reconciliation_confidence, confidence),
                    "review_status": "needs_review" if confidence < 0.75 else ev.review_status,
                    "dedup_match_reason": reason,
                    "event_group_id": ev.event_group_id or group_id,
                    "reporting_period": ev.reporting_period or ann.reporting_period,
                    "reporting_scope": ev.reporting_scope or ann.reporting_scope,
                }
            )
            events_by_id[matched_event_id] = updated_ev
            for idx, item in enumerate(entity_events[ann.entity_id]):
                if item.event_id == matched_event_id:
                    entity_events[ann.entity_id][idx] = updated_ev
                    break
            links.append(
                CorporateEventSourceLink(
                    event_id=matched_event_id,
                    announcement_id=ann.announcement_id,
                    provider=ann.provider,
                    match_kind=match_kind,
                    confidence=confidence,
                    notes=reason,
                )
            )

        by_provider_src[src_key] = matched_event_id
        event_scopes[matched_event_id] = event_scopes.get(matched_event_id) or ann_scope
        if ann_files:
            event_attachments.setdefault(matched_event_id, set()).update(ann_files)
        for d in ann.document_hashes:
            by_hash[(ann.entity_id, d)] = matched_event_id
        for att in ann.attachments:
            if att.url:
                by_url[(ann.entity_id, att.url)] = matched_event_id

        updated_anns.append(ann.model_copy(update={"canonical_event_id": matched_event_id}))

    return updated_anns, list(events_by_id.values()), links
