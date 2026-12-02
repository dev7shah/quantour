# Quantour Phase 3 — Financial Formulas, Analytical Methodology & Limitations

This reference defines every mathematical formula, statistical guard, SQL aggregation rule, worked real-data example, and domain assumption enforced across `quantour.core.sql_queries`, `quantour.analytics`, `quantour.industries.telecom.analytics`, and `quantour.intelligence`.

---

## 1. Core Principles & Comparability Rules

Before running any arithmetic, Quantour enforces four structural invariants (`quantour/analytics/guards.py`):

1. **Read-Only Analytical Isolation:** All Phase 3 analytics open DuckDB via `QuantourDatabase(db_path, read_only=True)` and validate arbitrary SQL via `validate_readonly_sql()` (combining lexical comment/escape-literal/backtick scanning with `duckdb.extract_statements()`).
2. **Scope Isolation (`scope_group`):** Cross-company benchmarking, rankings, and peer averages raise `ComparabilityError` if rows mix distinct `scope_group`s (e.g., `india_operator_reported` vs. `airtel_consolidated_group`, `jpl_digital_consolidated`, `pre_indas116_cash`, or `trai_regulatory_wireless`).
3. **Unit & Currency Alignment:** Mixed `canonical_unit` or `default_currency` values raise `ComparabilityError` before any calculation.
4. **Additivity Matrix (`aggregation_method`):**

| `aggregation_method` | Example Telecom Metrics | Allowed `time_sum` (Across Quarters)? | Allowed `peer_sum` (Across Peers)? | Allowed Peer Means? |
| :--- | :--- | :--- | :--- | :--- |
| `flow_sum` | `revenue`, `ebitda`, `capex` | **Yes** (cumulative quarterly revenue/capex) | **Yes** (if non-overlapping scopes) | Unweighted & weighted |
| `point_in_time` (count) | `subscribers` | **Blocked** (summing EoP customers over 4 quarters double-counts) | **Yes** (same-period EoP customer pool) | Unweighted & weighted |
| `point_in_time` (rate) | `arpu` (`INR_PER_USER_MONTH`) | **Blocked** | **Blocked** (per-user rates cannot sum) | Unweighted & subscriber-weighted |
| `ratio` | `ebitda_margin` (`PERCENT`) | **Blocked** | **Blocked** | Unweighted & revenue-weighted |
| `share_percent` | `market_share` (`PERCENT`) | **Blocked** | **Guarded** (covered sum `<= 100%`; emits `PARTIAL_MARKET_COVERAGE` if `< 100%`) | Unweighted |

---

## 2. Generic Financial Formulas & Edge-Case Handling (`quantour/analytics/engine.py`)

### 2.1 QoQ, YoY, Absolute & Percentage-Point (`pp` / `bps`) Changes
For period sequence index $s_t$ (`period_seq`) and value $V_t$:

$$\Delta_{\text{abs}, k} = V_t - V_{t-k}, \qquad g_k(\%) = \frac{V_t - V_{t-k}}{V_{t-k}} \times 100 \quad (k=1 \text{ for QoQ},\ k=4 \text{ for YoY})$$

For percentage-valued metrics (`canonical_unit = 'PERCENT'`, e.g., `ebitda_margin`, `market_share`):

$$\Delta_{\text{pp}, k} = V_t - V_{t-k} \text{ percentage points}, \qquad \Delta_{\text{bps}, k} = \Delta_{\text{pp}, k} \times 100$$

**Worked Example (Vodafone Idea `ebitda_margin`, `2026-Q2 -> 2026-Q3`):**
- $V_{t-1} = 43.1\%$, $V_t = 41.9\%$
- $\Delta_{\text{pp}} = 41.9 - 43.1 = \mathbf{-1.20\text{ pp}}$ ($\mathbf{-120\text{ bps}}$)
- Relative change $g_1(\%) = \frac{41.9 - 43.1}{43.1} \times 100 = \mathbf{-2.78\%}$

**Explicit Edge Guards:**
- **Calendar Non-Adjacency (`NON_ADJACENT_PERIOD` / `MISSING_PERIOD`):** Computed only when $s_t - s_{t-1} = 1$ (QoQ) or $s_t - s_{t-4} = 4$ (YoY). If an intermediate quarter is NULL (e.g., Vi Capex in `2026-Q2` is unreported), `2026-Q3` QoQ is kept `NULL` rather than dividing `2026-Q3` by `2026-Q1`.
- **Zero Denominator (`ZERO_DENOMINATOR`):** Relative `%` returns `NULL`; $\Delta_{\text{abs}}$ and $\Delta_{\text{pp}}$ remain numeric.
- **Negative Base (`NEGATIVE_BASE`):** Relative `%` returns `NULL` to avoid misleading sign flips when profit/cash flow swings from negative to positive; $\Delta_{\text{abs}}$ remains numeric.

### 2.2 Compound Annual Growth Rate (CAGR) & Sufficiency Gate
$$\text{years\_elapsed} = \frac{s_{\text{end}} - s_{\text{start}}}{4.0}, \qquad \text{CAGR}(\%) = \left[\left(\frac{V_{\text{end}}}{V_{\text{start}}}\right)^{1 / \text{years\_elapsed}} - 1\right] \times 100$$

- **Coverage gate.** The defaults require both `min_periods = 8` observations and `min_years = 2.0` elapsed years. Eight consecutive quarterly observations span 1.75 years. The ninth reaches two years. The verified six-quarter series (`2025-Q2` through `2026-Q3`) spans 1.25 years, so `compute_cagr(...)` returns `status = "insufficient_data"`, `INSUFFICIENT_CAGR_HISTORY`, and `cagr_pct = None`.
- **Worked Override Example (`min_periods=5, min_years=1.0`, Airtel `india_mobile` revenue):**
  $$\left(\frac{30,943.1}{27,396.6}\right)^{4/5} - 1 = (1.12945)^{0.8} - 1 = \mathbf{+10.23\%}$$
  (Accompanied by explicit short-horizon limitation warning.)

### 2.3 Contiguous Moving Average & Indexed Trends
- **Trailing $W$-Quarter Moving Average:** Requires all $W$ contiguous calendar quarters `[s - W + 1, ..., s]`. Any skipped/missing quarter inside the window causes `moving_average = None` (`MISSING_PERIOD`) instead of quietly averaging fewer quarters.
- **Base-100 Indexed Trend:** $\text{Index}(t) = \frac{V_t}{V_{\text{base}}} \times 100$. Blocked (`ZERO_DENOMINATOR` / `NEGATIVE_BASE`) if $V_{\text{base}} \le 0$.

### 2.4 Peer Rankings & Weighted Aggregates
- **Rankings (`RANK` vs. `DENSE_RANK`):** Ties receive identical rank numbers; competition rank skips subsequent positions (`1, 2, 2, 4`) while dense rank increments consecutively (`1, 2, 2, 3`).
- **Weighted Average:**
  $$\bar{x}_w = \frac{\sum_{i=1}^{n} w_i x_i}{\sum_{i=1}^{n} w_i} \quad (w_i \ge 0,\ \sum w_i > 0)$$
- **Worked Example (Revenue-Weighted EBITDA Margin in `2026-Q3`, `india_operator_reported`):**
  $$\frac{61.0 \times 30,943.1 + 58.1 \times 35,307.0 + 41.9 \times 11,884.0}{30,943.1 + 35,307.0 + 11,884.0} = \frac{4,436,805.2}{78,134.1} = \mathbf{56.78\%} \text{ (vs. unweighted mean } \mathbf{53.67\%}\text{)}$$

---

## 3. Telecom-Specific Financial Models (`quantour/industries/telecom/analytics.py`)

### 3.1 Ind AS 116 vs. Pre-Ind AS 116 Cash EBITDA Wedge
Under Ind AS 116, tower and spectrum lease rentals are reclassified from operating expenses into Depreciation & Amortization (ROU assets) and Finance Costs, inflating EBITDA and EBITDA margin relative to cash operating profitability:

$$\text{Accounting Margin Wedge (pp)} = \text{Margin}_{\text{Post-Ind AS 116}} - \text{Margin}_{\text{Pre-Ind AS 116 Cash}}$$

$$\text{Implied Quarterly Lease Adjustment (INR Cr)} = \text{EBITDA}_{\text{Post-Ind AS 116}} - \text{Cash EBITDA}_{\text{Pre-Ind AS 116}}$$

**Worked Example (Vodafone Idea `2026-Q3` / `Q2 FY27`):**
- Reported EBITDA = `4,981.0 Cr` (`41.9%` margin); Cash EBITDA = `2,498.0 Cr` (`21.0%` margin)
- Accounting Wedge = $41.9 - 21.0 = \mathbf{20.9\text{ pp}}$; Implied Lease Reclassification = $4,981.0 - 2,498.0 = \mathbf{2,483.0\text{ Cr}}$

### 3.2 CAPEX Intensity
$$\text{CAPEX Intensity (\%)} = \frac{\text{CAPEX}_{\text{INR Cr}}}{\text{Operating Revenue}_{\text{INR Cr}}} \times 100$$

Aligned strictly on identical `(company_id, period_id, reporting_scope, scope_group)`. Unreported CAPEX quarters (Jio `digital_services_jpl` across all 6 quarters; Vi `2026-Q2`) emit `status="insufficient_data"` (`MISSING_PERIOD`), never zero.

**Worked Example (Vi `2026-Q3` vs. `2025-Q3`):** $\frac{3,946.0}{11,884.0} \times 100 = \mathbf{33.20\%}$ (vs. $\frac{1,750.0}{11,194.7} \times 100 = \mathbf{15.63\%}$ a year earlier).

### 3.3 TRAI Market Share & Bounded HHI Market Concentration
Using TRAI regulatory wireless shares $s_i \in [0, 100]$ on the **full licensed India market denominator** (including BSNL, MTNL, and smaller operators):

$$\text{Covered Share (\%)} = \sum_{i \in \text{valid}} s_i, \qquad \text{Uncovered Residual (\%)} = 100 - \sum_{i \in \text{valid}} s_i$$

$$\text{HHI}_{\text{lower}} = \sum_{i \in \text{valid}} s_i^2, \qquad \text{HHI}_{\text{upper}} = \text{HHI}_{\text{lower}} + \left(100 - \sum_{i \in \text{valid}} s_i\right)^2$$

Quantour classifies the lower bound using the historical U.S. DOJ/FTC benchmark from 2010, which labels HHI above 2,500 as highly concentrated. The 2023 U.S. guidelines use a cutoff of 1,800. [2010 Horizontal Merger Guidelines, §5.3](https://www.justice.gov/atr/file/810276/dl#page=22) · [2023 Merger Guidelines, §2.1](https://www.justice.gov/atr/merger-guidelines/applying-merger-guidelines/guideline-1)

**Strict Coverage Gates (`compute_hhi_concentration`):**
- Requires `quarantined_operator_count == 0` AND `covered_share_sum >= 80.0%` AND `covered_share_sum <= 100.0%`.
- Automatically **blocks** `2025-Q4` (Airtel Dec-2025 M2M consolidation break quarantined -> `55.56%` valid) and `2026-Q3` (all 3 quarantined pending Q2 FY27 QPIR -> `0.0%` valid).
- Never re-normalizes Jio + Airtel + Vi (`92.2%–92.8%`) to `100%`.

**Worked Example (`2026-Q2` / `Q1 FY27`):**
- Jio `39.81%`, Airtel `37.73%`, Vi `15.29%` $\implies \text{Covered} = 92.83\%$, $\text{Residual} = 7.17\%$
- $\text{HHI}_{\text{lower}} = 39.81^2 + 37.73^2 + 15.29^2 = 1,584.84 + 1,423.55 + 233.78 = \mathbf{3,242.17}$ (*Highly Concentrated > 2,500*)
- $\text{HHI}_{\text{upper}} = 3,242.17 + 7.17^2 = \mathbf{3,293.58}$

### 3.4 Discrete Revenue Growth Decomposition
Quarterly mobile subscriber revenue (`INR Crore`) from EoP subscribers $S$ (Millions) and monthly ARPU $A$ (INR/user/month) converts via $1\text{ Million} \times 1\text{ INR} \times 3\text{ months} = 3\text{ Million INR} = 0.3\text{ Crore INR}$:

$$R_{\text{model}}(t) = S_t \cdot A_t \cdot 0.3$$

Change $\Delta R_{\text{model}} = R_{\text{model}, 1} - R_{\text{model}, 0}$ decomposes **without residual within the model**:

$$\Delta R_{\text{model}} = \underbrace{(S_1 - S_0) \cdot A_0 \cdot 0.3}_{\text{Subscriber Effect}} + \underbrace{S_0 \cdot (A_1 - A_0) \cdot 0.3}_{\text{ARPU Effect}} + \underbrace{(S_1 - S_0)(A_1 - A_0) \cdot 0.3}_{\text{Interaction Effect}}$$

Model-estimated subscriber revenue is explicitly compared against actual reported GAAP operating revenue:

$$\text{Residual vs. Reported} = (R_{\text{reported}, 1} - R_{\text{reported}, 0}) - \Delta R_{\text{model}}$$

**Worked Examples (`2025-Q2 -> 2026-Q3`):**

| Entity (`reporting_scope`) | $\Delta R_{\text{reported}}$ (Cr) | $\Delta R_{\text{model}}$ (Cr) | Subscriber Effect | ARPU Effect | Interaction Effect | Residual (Cr) | Gate / Caveat |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| Airtel (`india_mobile`) | `+3,546.50` | `+3,458.61` | `+1,082.10` | `+2,285.61` | `+90.90` | `+87.89` | Pass (`model/rep ≈ 99%`) |
| Vi (`consolidated_india`) | `+861.50` | `+1,049.49` | **`-175.23`** | `+1,245.51` | `-20.79` | `-187.99` | Pass (ARPU offset sub loss) |
| Jio (`digital_services_jpl`) | `+5,443.00` | `+4,402.15` | `+2,774.95` | `+1,494.30` | `+132.90` | `+1,040.85` | Pass (~11% non-connectivity revenue) |
| Jio (`rjil_standalone`) | `NULL` | `NULL` | `NULL` | `NULL` | `NULL` | `NULL` | **Blocked** (`INSUFFICIENT_COVERAGE` — missing ARPU/subs) |
| Airtel (`consolidated_group`) | `NULL` | `NULL` | `NULL` | `NULL` | `NULL` | `NULL` | **Blocked** (`INCOMPATIBLE_SCOPE` — N/A global ARPU) |

---

## 4. Assumptions & Unresolved Limitations

1. **EoP vs. Average Subscriber Approximation:** Quarterly filings disclose end-of-period subscribers alongside blended quarterly ARPU; using EoP subscribers introduces slight timing residuals against average active bases.
2. **Short 6-Quarter Window:** Only 5 QoQ steps and 2 YoY comparisons exist (`2026-Q2`, `2026-Q3`); multi-year CAGR requires >= 8 quarters by default.
3. **Quarantined Regulatory Periods:** TRAI `2025-Q4` (Airtel M2M consolidation `+71.72M`) and `2026-Q3` (`PR No. 140/2026` provisional shares pending official Q2 FY27 QPIR) remain quarantined and excluded from clean HHI trends.
4. **Disclosure Asymmetry Across Operators:** Jio does not publish standalone quarterly JPL CAPEX or `rjil_standalone` ARPU/subscribers, and Vi omits CAPEX in its primary Q1 FY27 BSE filing (`2026-Q2`).
5. **Descriptive Non-Causality:** Deterministic rules surface empirical patterns with exact math and PDF provenance; they never imply causal mechanisms (such as tariff elasticity without controlling for competitive pricing or churn).
