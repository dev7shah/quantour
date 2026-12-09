import { expect, test, type Page } from "@playwright/test";

function mockRegulatoryRoutes(page: Page) {
  return async () => {
    await page.route("**/api/v1/health*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          status: "ok",
          database_ready: true,
          data_origin: "owner_full_data",
          is_synthetic_demo: false,
          dataset_version: "test-v1",
        }),
      }),
    );
    await page.route("**/api/v1/meta/dataset*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ dataset_version: "test-v1", counts: { observations_total: 914 } }),
      }),
    );
    await page.route("**/api/v1/industries*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [{ industry_id: "telecom", industry_name: "Telecom" }] }),
      }),
    );
    await page.route("**/api/v1/regulatory/overview*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          coverage: {
            storage_ready: true,
            db_path: "data/provider_cache/regulatory_intelligence.duckdb",
            counts: {
              series_registered: 113,
              observations_total: 24500,
              observations_valid: 24480,
              observations_quarantined: 20,
              policy_events: 48,
              documents: 45,
              revisions: 2,
            },
            by_category: [],
          },
          freshness: [
            {
              category: "fx",
              provider_id: "rbi_fx",
              display_name: "Official FX Reference Rates (FBIL / RBI)",
              latest_observation_date: "2026-12-08",
              expected_publication_frequency: "daily",
              observed_lag_days: 1,
              observation_count: 1127,
              valid_count: 1127,
              quarantined_count: 0,
              freshness_state: "recently_updated",
              note: "Latest observation 2026-12-08.",
            },
            {
              category: "telecom_regulatory",
              provider_id: "trai_monthly",
              display_name: "TRAI Monthly Telecom Subscribers & QPIR",
              latest_observation_date: "2026-10-31",
              expected_publication_frequency: "monthly",
              observed_lag_days: 39,
              observation_count: 950,
              valid_count: 948,
              quarantined_count: 0,
              freshness_state: "recently_updated",
              note: "Monthly release not stale at 7 days.",
            },
          ],
          provider_health: [
            {
              provider_id: "fbil_reference_rate",
              display_name: "FBIL Reference Rates",
              official_source: "https://www.fbil.org.in/",
              status: "blocked",
              acquisition_methods: ["manual_import"],
              supported_categories: ["fx"],
              limitations: "Direct fbil.org.in portal uses Google reCAPTCHA; Quantour uses RBI ReferenceRateArchive + HBS 223 + manual import.",
            },
          ],
          headlines: {},
        }),
      }),
    );
    await page.route("**/api/v1/macro/fx*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          series_id: "fx_usd_inr_ref",
          display_name: "USD/INR Official Reference Rate",
          canonical_unit: "INR_PER_1_USD",
          source_attribution: "FBIL Reference Rate via RBI",
          direction_note: "Higher INR per FX quote represents INR depreciation against USD.",
          latest: {
            date: "2026-12-08",
            rate: 94.125,
            daily_change_pct: 0.12,
            weekly_change_pct: 0.35,
            monthly_change_pct: 0.9,
            ytd_change_pct: 4.1,
            rolling_20d_avg: 93.8,
            annualized_volatility_pct: 3.4,
            observation_count: 1127,
          },
          series: [
            { date: "2026-12-04", value: 93.95 },
            { date: "2026-12-07", value: 94.01 },
            { date: "2026-12-08", value: 94.125 },
          ],
          normalized_comparison: {},
          mpc_event_windows: [],
          benchmark_correlation: { available: false, note: "Disabled in public mode" },
        }),
      }),
    );
    await page.route("**/api/v1/macro/policy*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          latest_rates: { policy_repo_rate: { value: 5.25, effective_date: "2026-12-04", days_since_effective: 5 } },
          corridor: { repo_rate: 5.25, sdf_floor_rate: 5.0, msf_ceiling_rate: 5.5, corridor_width_bps: 50.0 },
          rate_history: {
            policy_repo_rate: [{ date: "2026-12-04", value: 5.25 }],
            sdf_rate: [{ date: "2026-12-04", value: 5.0 }],
            msf_rate: [{ date: "2026-12-04", value: 5.5 }],
          },
          events: [
            {
              event_id: "mpc_1",
              event_type: "mpc_resolution",
              policy_instrument: "MPC",
              announcement_date: "2026-12-04",
              effective_date: "2026-12-04",
              change_bps: -25,
              title: "Resolution of the MPC December 4, 2026",
              source_url: "https://www.rbi.org.in/",
            },
          ],
          covered_bank_nims: [
            { company_id: "hdfc", period_id: "2026-Q3", period_end_date: "2026-09-30", canonical_value: 3.42, yoy_pct: -1.1 },
          ],
          comparability_note: "Policy rate vs bank NIM is descriptive context, not sole causality.",
        }),
      }),
    );
    await page.route("**/api/v1/macro/liquidity*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          headline_liquidity: {
            as_of_date: "2026-12-08",
            latest_net_liquidity_cr: -16062.0,
            regime_label: "System Surplus (RBI Net Absorption)",
            sign_convention: "RBI MMO Sec F: (+) injection/deficit, (-) absorption/surplus.",
          },
          durable_liquidity: {
            as_of_date: "2026-11-15",
            net_durable_liquidity_cr: 630863.0,
            regime_label: "Durable Surplus",
          },
          money_market_spreads: {
            policy_repo_rate_pct: 5.25,
            wacr_pct: 5.97,
            treps_pct: 5.85,
            market_repo_pct: 5.95,
            wacr_minus_repo_bps: 72.0,
            treps_minus_repo_bps: 60.0,
          },
          series: { net_liquidity_outstanding: [{ date: "2026-12-08", value: -16062.0 }] },
          note: "LAF operations not summed blindly.",
        }),
      }),
    );
    await page.route("**/api/v1/macro/yields*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          yield_curve_sgl: [
            { series_id: "tbill_91d_yield", label: "91D T-Bill (SGL)", maturity_years: 0.25, yield_pct: 5.17, as_of_date: "2026-06-30", reporting_scope: "sgl_secondary_market" },
            { series_id: "gsec_10y_sgl_yield", label: "10Y G-Sec (SGL)", maturity_years: 10.0, yield_pct: 6.72, as_of_date: "2026-06-30", reporting_scope: "sgl_secondary_market" },
          ],
          latest_benchmarks: {
            gsec_10y_par_yield_fbil: { value: 6.48, date: "2026-11-27" },
            tbill_91d_auction_cutoff: { value: 5.39, date: "2026-11-27" },
            spread_10y_minus_91d_bps: 155.0,
            spread_10y_par_minus_repo_bps: 123.0,
          },
          histories: {},
          par_10y_history: [],
          methodology_note: "No fabricated curve interpolation.",
        }),
      }),
    );
    await page.route("**/api/v1/macro/context*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          monetary_and_reserves: {
            latest: { fx_reserves_total_usd: { value: 699390, date: "2026-11-27", unit: "USD_MILLION", yoy_growth_pct: 6.2 } },
            fx_reserves_composition_pct: {},
            histories: {},
            note: "Isolated monetary vs external reserve units.",
          },
          macro_indicators: {
            cpi_combined_index: { value: 107.0, date: "2026-06-30", unit: "INDEX", methodology_version: "Base : 2024 = 100", source_institution: "NSO (MoSPI)", yoy_pct: 4.5 },
          },
        }),
      }),
    );
    await page.route("**/api/v1/banking/system*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          latest: {
            scb_aggregate_deposits: { value: 28046926, date: "2026-11-15", yoy_growth_pct: 16.4, unit: "INR_CRORE" },
            scb_bank_credit: { value: 23111541, date: "2026-11-15", yoy_growth_pct: 18.2, unit: "INR_CRORE" },
            scb_cd_ratio: { value: 82.4, date: "2026-11-15", yoy_growth_pct: 2.0, unit: "PERCENT" },
          },
          covered_banks_vs_system: [
            { company_id: "hdfc", period_id: "2026-Q3", period_end_date: "2026-09-30", standalone_deposits_cr: 2799990, approx_share_of_scb_deposits_pct: 10.1, standalone_advances_cr: 2740000, approx_ratio_to_scb_credit_pct: 11.9, standalone_cd_ratio_pct: 97.9 },
          ],
          covered_3bank_summary: {
            combined_standalone_deposits_cr: 5500000,
            combined_standalone_advances_cr: 5200000,
            accounting_compatibility_note: "HDFC+ICICI+Axis is NOT the whole banking system.",
          },
          histories: {
            scb_aggregate_deposits: [{ date: "2026-11-15", value: 28046926 }],
            scb_bank_credit: [{ date: "2026-11-15", value: 23111541 }],
          },
        }),
      }),
    );
    await page.route("**/api/v1/banking/sectoral-credit*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          as_of_date: "2026-10-31",
          non_food_credit_cr: 23059232,
          categories: [
            { series_id: "sectoral_industry", display_name: "Industry", hierarchy_parent_id: "sectoral_non_food_credit", hierarchy_level: 1, is_rollup_parent: true, observation_date: "2026-10-31", value_cr: 4985495, share_of_non_food_credit_pct: 21.62, yoy_growth_pct: 18.1 },
            { series_id: "sectoral_industry_telecom", display_name: "Telecommunications Credit", hierarchy_parent_id: "sectoral_industry_infrastructure", hierarchy_level: 3, is_rollup_parent: false, observation_date: "2026-10-31", value_cr: 110034, share_of_non_food_credit_pct: 0.48, yoy_growth_pct: -2.1 },
          ],
          histories: {},
          hierarchy_warning: "Do not sum parent and child sectors together.",
        }),
      }),
    );
    await page.route("**/api/v1/telecom/regulatory*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          national: {
            trai_wireless_subs: { value: 1325.52, date: "2026-10-31", period_id: "2026-10", unit: "MILLION_SUBSCRIBERS", methodology_version: "dec2025_airtel_m2m_v3", mom_pct: 0.48, yoy_pct: 9.1 },
            trai_mobile_only_subs: { value: 1305.99, date: "2026-10-31", period_id: "2026-10", unit: "MILLION_SUBSCRIBERS", methodology_version: "dec2025_airtel_m2m_v3", mom_pct: 0.46, yoy_pct: 8.2 },
            trai_active_vlr_pct: { value: 93.29, date: "2026-10-31", period_id: "2026-10", unit: "PERCENT", methodology_version: "v1" },
          },
          operators: [
            { operator_id: "jio", period_id: "2026-10", wireless_mobile_subs_mn: 511.14, mom_net_add_mn: 2.71, yoy_growth_pct: 5.5, market_share_pct: 39.32, mom_share_change_pp: 0.04, active_vlr_pct: 98.67, revision_status: "original" },
            { operator_id: "airtel", period_id: "2025-12", wireless_mobile_subs_mn: 465.2, mom_net_add_mn: 72.1, yoy_growth_pct: 19.2, market_share_pct: 36.8, mom_share_change_pp: 4.1, active_vlr_pct: 98.9, revision_status: "methodology_break", quarantine_reason: "M2M consolidation" },
          ],
          market_concentration: { hhi_index: 3325.4, covered_share_sum_pct: 99.9, note: "Full-market Annexure-II denominator" },
          histories: {},
          operator_share_history: {
            jio: [{ date: "2026-10-31", period_id: "2026-10", value: 39.32, revision_status: "original" }],
            airtel: [{ date: "2025-12-31", period_id: "2025-12", value: 36.8, revision_status: "methodology_break" }],
          },
          methodology_breaks: [
            { effective_period: "2025-12", title: "Airtel +71.72M M2M SIM Consolidation", detail: "Non-organic consumer subscriber jump." },
          ],
          scope_guardrail: "Company-reported ARPU vs TRAI QPIR ARPU keep separate scopes.",
        }),
      }),
    );
    await page.route("**/api/v1/regulatory/reports*", (route) => {
      if (route.request().url().endsWith("/reports")) {
        return route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            reports: [{ report_type: "trai_monthly_telecom_regulatory_report", title: "TRAI Monthly & Quarterly Telecom Regulatory Report", description: "TRAI brief" }],
          }),
        });
      }
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          report_type: "trai_monthly_telecom_regulatory_report",
          title: "TRAI Monthly & Quarterly Telecom Regulatory Report",
          generated_at_utc: "2026-12-09T09:00:00Z",
          markdown: "# TRAI Monthly & Quarterly Telecom Regulatory Report\n\nVerified TRAI numbers.",
          limitations: [],
        }),
      });
    });
    await page.route("**/api/v1/regulatory/documents/search*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          query: "MPC",
          mode: "bm25_only",
          index_ready: true,
          total_indexed_chunks: 120,
          hits: [{ chunk_id: "c1", document_id: "d1", title: "MPC Resolution Dec 2026", institution: "Reserve Bank of India", document_type: "mpc_resolution", period_id: "2026-12", page_number: 1, score: 4.5, excerpt: "Repo rate reduced by 25 bps." }],
        }),
      }),
    );
  };
}

test("Macro and Regulatory workspaces render official RBI, FBIL, and TRAI metrics cleanly", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.text());
  });
  await mockRegulatoryRoutes(page)();

  await page.goto("/macro");
  await expect(page.getByRole("heading", { name: /Official FX, Monetary Policy/i })).toBeVisible();
  await expect(page.getByText("94.1250")).toBeVisible();
  await expect(page.getByText("5.25%")).toBeVisible();
  await page.getByRole("tab", { name: /Policy Corridor/i }).click();
  await expect(page.getByText("Resolution of the MPC December 4, 2026")).toBeVisible();

  await page.goto("/regulatory");
  await expect(page.getByRole("heading", { name: /Regulatory Sector & Document Intelligence/i })).toBeVisible();
  await expect(page.getByText("Telecommunications Credit")).toBeVisible();
  await page.getByRole("tab", { name: /TRAI Telecom/i }).click();
  await expect(page.getByText(/Airtel \+71\.72M M2M SIM Consolidation/i)).toBeVisible();
  await page.getByRole("tab", { name: /Freshness/i }).click();
  await expect(page.getByText(/reCAPTCHA/i)).toBeVisible();
  expect(errors).toEqual([]);
});
