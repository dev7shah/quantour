"""Configuration-driven verified market instrument registry."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import re

from pydantic import BaseModel, ConfigDict, Field
import yaml

from quantour.market.models import (
    MARKET_INTERVALS,
    InstrumentGroup,
    InstrumentType,
    MarketInterval,
)

DEFAULT_INSTRUMENTS_CONFIG = Path(__file__).resolve().with_name("instruments.yaml")


class InstrumentSpec(BaseModel):
    """Canonical configuration for one provider-verified market instrument."""

    model_config = ConfigDict(extra="forbid")

    instrument_id: str
    symbol: str
    display_name: str
    instrument_type: InstrumentType
    group: InstrumentGroup
    exchange: str
    provider_exchange_code: str = ""
    currency: str
    exchange_timezone: str
    trading_calendar: str
    industry: str | None = None
    related_company_id: str | None = None
    provider_support_status: str = "verified_active"
    supported_intervals: list[MarketInterval] = Field(default_factory=lambda: list(MARKET_INTERVALS))
    supports_streaming: bool = False
    default_watchlist: bool = False
    data_source: str = "yahoo_finance"
    aliases: list[str] = Field(default_factory=list)
    notes: str | None = None


class InstrumentRegistryFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = 1
    source_policy: dict[str, str] = Field(default_factory=dict)
    instruments: list[InstrumentSpec]


class InstrumentRegistry:
    """In-memory indexed registry of verified market instruments and aliases."""

    def __init__(self, specs: list[InstrumentSpec], source_policy: dict[str, str] | None = None) -> None:
        self._specs = list(specs)
        self._source_policy = dict(source_policy or {})
        self._by_symbol: dict[str, InstrumentSpec] = {}
        self._by_id: dict[str, InstrumentSpec] = {}
        self._by_alias: dict[str, InstrumentSpec] = {}
        for spec in self._specs:
            sym_key = spec.symbol.upper()
            id_key = spec.instrument_id.lower()
            if sym_key in self._by_symbol:
                raise ValueError(f"Duplicate market instrument symbol: {spec.symbol}")
            if id_key in self._by_id:
                raise ValueError(f"Duplicate market instrument_id: {spec.instrument_id}")
            self._by_symbol[sym_key] = spec
            self._by_id[id_key] = spec
            for token in [spec.symbol, spec.instrument_id, spec.display_name, *spec.aliases]:
                norm = _norm_key(token)
                if norm and norm not in self._by_alias:
                    self._by_alias[norm] = spec

    @property
    def source_policy(self) -> dict[str, str]:
        return dict(self._source_policy)

    def all(
        self,
        *,
        group: str | None = None,
        instrument_type: str | None = None,
        exchange: str | None = None,
        industry: str | None = None,
        search: str | None = None,
        default_watchlist_only: bool = False,
    ) -> list[InstrumentSpec]:
        """Filter registered instruments preserving canonical order."""
        q = (search or "").strip().lower()
        results: list[InstrumentSpec] = []
        for spec in self._specs:
            if group and spec.group != group:
                continue
            if instrument_type and spec.instrument_type != instrument_type:
                continue
            if exchange and spec.exchange.lower() != exchange.lower():
                continue
            if industry and (spec.industry or "").lower() != industry.lower():
                continue
            if default_watchlist_only and not spec.default_watchlist:
                continue
            if q:
                haystack = " ".join(
                    [spec.symbol, spec.instrument_id, spec.display_name, spec.exchange, spec.group, *spec.aliases]
                ).lower()
                if q not in haystack:
                    continue
            results.append(spec)
        return results

    def symbols(self, *, default_watchlist_only: bool = False) -> list[str]:
        return [s.symbol for s in self.all(default_watchlist_only=default_watchlist_only)]

    def default_watchlist(self) -> list[InstrumentSpec]:
        return self.all(default_watchlist_only=True)

    def streaming_symbols(self, symbols: list[str] | None = None) -> list[str]:
        items = self._specs if symbols is None else [self.require(s) for s in symbols]
        return [s.symbol for s in items if s.supports_streaming]

    def get(self, identifier: str) -> InstrumentSpec | None:
        if not identifier:
            return None
        key = identifier.strip()
        return (
            self._by_symbol.get(key.upper())
            or self._by_id.get(key.lower())
            or self._by_alias.get(_norm_key(key))
        )

    def require(self, identifier: str) -> InstrumentSpec:
        spec = self.get(identifier)
        if spec is None:
            raise ValueError(f"Unsupported market instrument: {identifier}")
        return spec

    def resolve_text(self, text: str) -> list[InstrumentSpec]:
        """Resolve one or more instruments referenced in natural-language text (longest non-overlapping alias first)."""
        lowered = _norm_key(text)
        if not lowered:
            return []
        candidates: list[tuple[str, InstrumentSpec]] = []
        for alias, spec in self._by_alias.items():
            if len(alias) >= 2:
                candidates.append((alias, spec))
        candidates.sort(key=lambda item: len(item[0]), reverse=True)
        matched_with_pos: list[tuple[int, InstrumentSpec]] = []
        seen_ids: set[str] = set()
        # Blank out consumed character spans after each longest match so substrings
        # like "nifty" inside "nifty bank" do not spuriously resolve a second instrument.
        working = f" {lowered} "
        for alias, spec in candidates:
            pat = re.compile(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])")
            m = pat.search(working)
            if not m:
                continue
            working = working[: m.start()] + (" " * (m.end() - m.start())) + working[m.end() :]
            if spec.instrument_id not in seen_ids:
                matched_with_pos.append((m.start(), spec))
                seen_ids.add(spec.instrument_id)
        matched_with_pos.sort(key=lambda pair: pair[0])
        return [spec for _, spec in matched_with_pos]


def _norm_key(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9^.=]+", " ", value.lower())).strip()


def load_instrument_registry(path: Path | None = None) -> InstrumentRegistry:
    target = path or DEFAULT_INSTRUMENTS_CONFIG
    raw = yaml.safe_load(target.read_text(encoding="utf-8"))
    parsed = InstrumentRegistryFile.model_validate(raw)
    return InstrumentRegistry(parsed.instruments, source_policy=parsed.source_policy)


@lru_cache(maxsize=1)
def get_instrument_registry() -> InstrumentRegistry:
    return load_instrument_registry()
