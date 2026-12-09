# Corporate Action Methodology (Part 2)

This guide specifies how Quantour Part 2 (`quantour.corporate.actions` and `quantour.corporate.event_market`) normalizes, validates, reconciles, analyzes, and visualizes corporate actions alongside Part 1 Market Intelligence prices without double-adjusting series or making causal claims.

---

## 1. Covered Corporate Action Types

Defined in [`quantour/corporate/models.py`](../quantour/corporate/models.py) and [`quantour/corporate/classification_rules.yaml`](../quantour/corporate/classification_rules.yaml):

| Action Type (`action_type`) | Normalized Fields Extracted | Primary & Cross-Check Sources |
|---|---|---|
| `dividend`, `interim_dividend`, `final_dividend`, `special_dividend` | `dividend_amount` (INR/share), `dividend_currency`, `dividend_type`, `ex_date`, `record_date`, `payment_date` | NSE Corporate Actions API (`NSE_CORP_ACTIONS_URL`), Yahoo Finance `actions` (split/dividend cross-check), authorized BSE CSV/JSON import |
| `stock_split`, `reverse_split` | `split_numerator`, `split_denominator`, `old_face_value`, `new_face_value`, `ex_date`, `record_date` | NSE Corporate Actions API, Yahoo Finance splits |
| `bonus_issue` | `bonus_ratio` (e.g., `1:1`), `ex_date`, `record_date` | NSE Corporate Actions API |
| `rights_issue` | `rights_ratio`, `rights_subscription_price`, `ex_date`, `record_date` | NSE Corporate Actions API |
| `buyback` | `buyback_price`, `ex_date`, `record_date` | NSE Corporate Actions API & exchange announcements |
| `demerger` | `effective_date`, `ex_date`, `record_date`, `original_description` | NSE Corporate Actions API & scheme disclosures |

---

## 2. Validation & Quarantine Rules (`validate_corporate_action`)

Implemented in [`quantour/corporate/actions.py`](../quantour/corporate/actions.py):

1. **Dividends (`DIVIDEND_ACTION_TYPES`)**:
   - `dividend_amount <= 0` -> **`quarantined`** (excluded from DPS totals and yield analytics; preserves full record for audit inspection).
   - Non-null `dividend_amount` without `dividend_currency` -> **`warning`**.
2. **Splits (`stock_split`, `reverse_split`)**:
   - `split_numerator <= 0` or `split_denominator <= 0` -> **`quarantined`**.
   - Missing numerator or denominator -> **`warning`** (`"Incomplete split ratio metadata; manual verification recommended."`).
3. **Buybacks & Rights**:
   - `buyback_price <= 0` -> **`quarantined`**.
   - `rights_subscription_price < 0` -> **`quarantined`**.
4. **Chronological Date Ordering**:
   - `record_date < ex_date` or `payment_date < ex_date` -> **`warning`**.

Non-quarantined (`valid` and `warning`) actions whose `revision_status != "cancelled"` participate in downstream trailing DPS and action timelines. Quarantined or cancelled rows remain queryable in `corporate_actions` with explicit `validation_status` / `validation_notes`.

---

## 3. Multi-Source Reconciliation (`reconcile_corporate_actions`)

Actions are bucketed by `(entity_id, action_bucket, ex_date or effective_date or record_date)` where `action_bucket` maps dividend subtypes to `"dividend"`, splits to `"split"`, and bonus issues to `"bonus"`.

- **Authoritative Precedence**: `nse_corporate` (priority `3`) > `bse_corporate` = `official_ir` (priority `2`) > `yahoo_actions` (priority `1`), tie-broken by `validation_status == "valid"` and `revision_status == "revised"`.
- **Enrichment Without Overwriting Primary Provenance**: Missing split ratios or dividend amounts on the primary record are filled from secondary providers only when `None`, while all matching providers and IDs are appended to `source_references`.
- **Discrepancy Flagging**: If primary and secondary providers agree on date/bucket but differ in `dividend_amount` by more than `0.05` INR/share, `reconcile_corporate_actions` appends an explicit cross-provider discrepancy note to `validation_notes` without silently discarding either source.

---

## 4. Dividend Yield & No Double-Adjustment Contract (`compute_corporate_action_analytics`)

1. **Trailing 12-Month DPS (`trailing_12m_dps`)**:
   - Sums positive, non-quarantined, non-cancelled dividends whose `(ex_date or effective_date or record_date)` falls within `[as_of_date - 366 days, as_of_date]`.
   - Returns `None` if an entity has zero recorded dividend history (e.g., Jio Platforms `JPL.NS` or Vodafone Idea `IDEA.NS`).
2. **Dividend Frequency Inference (`dividend_frequency`)**:
   - Computed from median calendar-day gap between distinct dividend ex-dates:
     - `70..115` days -> `"quarterly"`
     - `150..220` days -> `"semi_annual"`
     - `300..420` days -> `"annual"`
     - Single date -> `"irregular_or_single"`, outside windows -> `"irregular"`, empty -> `"none"`.
3. **Trailing Yield & Adjustment Policy**:
   - Uses Part 1 `MarketService` (`offline=True` cache first, optional quote fallback) to obtain the unadjusted close/reference price (`latest_price`, `price_as_of`).
   - Formula: `trailing_dividend_yield_pct = round((trailing_12m_dps / latest_price) * 100.0, 3)`.
   - **No Double-Adjustment**: Historical dividend per-share amounts from exchange circulars (`corporate_actions`) are stored as nominal declared per-share figures on the declaration/ex-date. Historical price series in Part 1 retain both raw `close` and provider `adj_close`; Quantour does **not** retroactively multiply nominal historical dividends onto `adj_close` curves.
   - Note for pre-merger/split historical checks: ISIN split transitions (HDFC Bank `2019-09-19`, ICICI Bank `2014-12-04`, Axis Bank `2014-07-28`) are tracked separately in `entity_identity_revisions`.

---

## 5. Disclosure Event-Window Market Analytics (`quantour.corporate.event_market`)

Event-window analytics connect corporate disclosures (`corporate_events`) to Part 1 daily OHLCV candles (`MarketService.get_candles(..., interval="1d", offline=True)`) using strictly reproducible trading calendar rules:

1. **Effective Session Assignment (`assign_effective_trading_session`)**:
   - Uses Part 1 NSE calendar (`quantour.market.calendar.get_trading_calendar("nse")`, `09:15–15:30 IST`, including exchange holidays such as Republic Day Jan 26).
   - Publication `< 09:15 IST` on a trading day -> **`pre_open`**, `effective_session_date = same session`.
   - `09:15 <= Publication <= close_t` -> **`intraday`**, `effective_session_date = same session`.
   - `Publication > close_t` -> **`after_close_next_session`**, advances forward to the next NSE trading session (skipping weekends & holidays).
   - Non-trading day -> **`non_trading_day_next_session`**, advances forward to the next NSE trading session.
2. **Pre/Post Return Windows (`compute_event_window_from_series`)**:
   - Locates `T0` strictly by **exact date match** on `effective_session_date`. If the exact event-day candle is absent from local cache, returns `data_available=False`, `t0_date_actual=None`, and `t0_return_pct=None` rather than substituting a later trading session as `T0`.
   - Steps trading sessions cleanly via `is_trading_day()` for `prev_close` (`T-1` trading session) and multi-horizon targets (`T0`, `T+1`, `T+3`, `T+5`, `T+10`), computing `round(((close[T+k] / prev_close) - 1) * 100, 3)`.
   - **Provisional Candle Isolation**: Unfinalized intraday/session candles (`is_provisional=True`) never overwrite finalized bars and are withheld from official `T0` closes and return windows by default (`price_status="provisional_withheld"`, `t0_close=None`, `t0_return_pct=None`, `t0_is_provisional=True`) unless explicitly requested with `allow_provisional=True`.
   - **Loopback Market-Cache Isolation**: Local Market Watch price lookups are disabled (`data_available=False`, `prev_close=None`, `t0_close=None`, `reference_price=None`) whenever `deployment_mode == "public"`, `local_market_enabled=False`, or the HTTP request arrives from a non-loopback client, forwarded proxy (`Forwarded` / `X-Forwarded-*`), or non-loopback `Host`/`Origin`. Loopback market-enriched responses carry `Cache-Control: private, no-store`.
3. **Relative Volume & Benchmark Excess Returns**:
   - `relative_volume_t0 = volume[T0] / mean(volume[T0-20 .. T0-1])` (requires at least 3 positive-volume prior sessions).
   - Sector benchmark mapping (`_benchmark_symbol_for`): `banking` -> `^NSEBANK`, `telecom` -> `^NSEI`.
   - Benchmark returns (`benchmark_t0_return_pct`, `benchmark_t5_return_pct`) are aligned by **exact calendar date** (not index offset) so stock-specific halts never misalign benchmark dates; excess return = `entity_return - benchmark_return`.
4. **Non-Causal Guardrail**:
   - Every response and UI view carries `attribution_note`: *"Observed market movement around disclosure timing (event-window correlation metrics; not causal attribution)."*
