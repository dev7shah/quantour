"""Corporate entity, relationship, provider, and classification registry."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import re
from typing import Any

import yaml

from quantour.corporate.models import (
    CorporateEntitySpec,
    EntityIdentityRevision,
    EntityRelationshipSpec,
    ProviderConfigSpec,
)
from quantour.market.registry import InstrumentSpec, get_instrument_registry

_MODULE_DIR = Path(__file__).resolve().parent
DEFAULT_ENTITIES_PATH = _MODULE_DIR / "entities.yaml"
DEFAULT_PROVIDERS_PATH = _MODULE_DIR / "providers.yaml"
DEFAULT_RULES_PATH = _MODULE_DIR / "classification_rules.yaml"


def _norm_key(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


class CorporateRegistry:
    """In-memory graph and identifier resolver for covered companies, subsidiaries, and providers."""

    def __init__(
        self,
        entities: list[CorporateEntitySpec],
        relationships: list[EntityRelationshipSpec],
        identity_history: list[EntityIdentityRevision],
        providers: dict[str, ProviderConfigSpec],
        classification_rules: dict[str, Any],
    ) -> None:
        self._entities: dict[str, CorporateEntitySpec] = {e.entity_id: e for e in entities}
        self._relationships = list(relationships)
        self._identity_history = list(identity_history)
        self._providers = dict(providers)
        self._classification_rules = dict(classification_rules)

        self._by_symbol: dict[str, CorporateEntitySpec] = {}
        self._by_bse: dict[str, CorporateEntitySpec] = {}
        self._by_isin: dict[str, CorporateEntitySpec] = {}
        self._by_cik: dict[str, CorporateEntitySpec] = {}
        self._by_alias: dict[str, CorporateEntitySpec] = {}

        for ent in entities:
            self._by_alias[ent.entity_id.lower()] = ent
            self._by_alias[ent.company_id.lower()] = ent
            self._by_alias[_norm_key(ent.display_name)] = ent
            self._by_alias[_norm_key(ent.legal_name)] = ent
            if ent.nse_symbol:
                self._by_symbol[ent.nse_symbol.upper()] = ent
                self._by_alias[ent.nse_symbol.lower()] = ent
            if ent.market_symbol:
                self._by_symbol[ent.market_symbol.upper()] = ent
                self._by_alias[ent.market_symbol.lower()] = ent
            if ent.bse_code:
                self._by_bse[str(ent.bse_code).strip()] = ent
            if ent.isin:
                self._by_isin[ent.isin.upper()] = ent
            for hist_isin in ent.historical_isins:
                self._by_isin[hist_isin.upper()] = ent
            if ent.sec_cik:
                self._by_cik[ent.sec_cik.zfill(10)] = ent
            for alias in ent.aliases:
                self._by_alias[_norm_key(alias)] = ent

    def entities(self, *, industry: str | None = None, listed_only: bool = False) -> list[CorporateEntitySpec]:
        items = list(self._entities.values())
        if industry:
            ind = industry.strip().lower()
            items = [e for e in items if e.industry.lower() == ind]
        if listed_only:
            items = [e for e in items if e.nse_symbol or e.bse_code]
        return items

    def get(self, key: str) -> CorporateEntitySpec | None:
        raw = str(key or "").strip()
        if not raw:
            return None
        low = raw.lower()
        up = raw.upper()
        if low in self._entities:
            return self._entities[low]
        if up in self._by_symbol:
            return self._by_symbol[up]
        if up in self._by_isin:
            return self._by_isin[up]
        if raw in self._by_bse:
            return self._by_bse[raw]
        if raw.isdigit() and raw.zfill(10) in self._by_cik:
            return self._by_cik[raw.zfill(10)]
        norm = _norm_key(raw)
        if norm in self._by_alias:
            return self._by_alias[norm]
        return None

    def require(self, key: str) -> CorporateEntitySpec:
        ent = self.get(key)
        if ent is None:
            supported = ", ".join(sorted(self._entities))
            raise ValueError(f"Unknown corporate entity '{key}'. Supported entities: {supported}")
        return ent

    def relationships_for(self, entity_id: str) -> list[EntityRelationshipSpec]:
        eid = self.require(entity_id).entity_id
        return [r for r in self._relationships if r.source_entity_id == eid or r.target_entity_id == eid]

    def identity_revisions_for(self, entity_id: str) -> list[EntityIdentityRevision]:
        eid = self.require(entity_id).entity_id
        return [r for r in self._identity_history if r.entity_id == eid]

    def related_entities(self, entity_id: str) -> list[CorporateEntitySpec]:
        eid = self.require(entity_id).entity_id
        ids: set[str] = set()
        for rel in self.relationships_for(eid):
            ids.add(rel.source_entity_id)
            ids.add(rel.target_entity_id)
        ids.discard(eid)
        return [self._entities[i] for i in sorted(ids) if i in self._entities]

    def resolve_entities_in_text(self, text: str) -> list[CorporateEntitySpec]:
        """Longest-span non-overlapping corporate entity resolution from free text."""
        raw = str(text or "")
        if not raw:
            return []
        candidates: list[tuple[str, CorporateEntitySpec]] = []
        for ent in self._entities.values():
            terms = [ent.entity_id, ent.display_name, ent.legal_name, *ent.aliases]
            if ent.nse_symbol:
                terms.append(ent.nse_symbol)
            if ent.market_symbol:
                terms.append(ent.market_symbol)
            for t in terms:
                clean = str(t or "").strip()
                if len(clean) >= 2:
                    candidates.append((clean, ent))

        # Longest terms first
        candidates.sort(key=lambda pair: (-len(pair[0]), pair[1].entity_id))
        occupied: list[tuple[int, int]] = []
        found: dict[str, tuple[int, CorporateEntitySpec]] = {}
        for term, ent in candidates:
            pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", re.IGNORECASE)
            for m in pat.finditer(raw):
                s, e = m.span()
                if any(not (e <= os or s >= oe) for os, oe in occupied):
                    continue
                occupied.append((s, e))
                if ent.entity_id not in found:
                    found[ent.entity_id] = (s, ent)
        return [ent for _, ent in sorted(found.values(), key=lambda x: x[0])]

    def instrument_for(self, entity_id: str) -> InstrumentSpec | None:
        ent = self.require(entity_id)
        if not ent.instrument_id and not ent.market_symbol:
            return None
        mkt_reg = get_instrument_registry()
        return mkt_reg.get(ent.market_symbol or ent.instrument_id or "")

    @property
    def providers(self) -> dict[str, ProviderConfigSpec]:
        return dict(self._providers)

    def provider(self, provider_id: str) -> ProviderConfigSpec:
        if provider_id not in self._providers:
            raise ValueError(f"Unknown corporate provider '{provider_id}'.")
        return self._providers[provider_id]

    @property
    def classification_rules(self) -> dict[str, Any]:
        return self._classification_rules

    @property
    def all_relationships(self) -> list[EntityRelationshipSpec]:
        return list(self._relationships)

    @property
    def all_identity_revisions(self) -> list[EntityIdentityRevision]:
        return list(self._identity_history)


@lru_cache(maxsize=1)
def get_corporate_registry() -> CorporateRegistry:
    """Load the validated versioned corporate entity, provider, and classification registries."""
    ent_payload = yaml.safe_load(DEFAULT_ENTITIES_PATH.read_text(encoding="utf-8")) or {}
    prov_payload = yaml.safe_load(DEFAULT_PROVIDERS_PATH.read_text(encoding="utf-8")) or {}
    rules_payload = yaml.safe_load(DEFAULT_RULES_PATH.read_text(encoding="utf-8")) or {}

    entities = [CorporateEntitySpec.model_validate(item) for item in ent_payload.get("entities", [])]
    rels = [EntityRelationshipSpec.model_validate(item) for item in ent_payload.get("relationships", [])]
    revs = [EntityIdentityRevision.model_validate(item) for item in ent_payload.get("identity_history", [])]
    providers = {
        pid: ProviderConfigSpec.model_validate(cfg)
        for pid, cfg in (prov_payload.get("providers", {}) or {}).items()
    }
    return CorporateRegistry(
        entities=entities,
        relationships=rels,
        identity_history=revs,
        providers=providers,
        classification_rules=rules_payload,
    )
