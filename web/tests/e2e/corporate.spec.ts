import { expect, test, type Page } from "@playwright/test";

function mockCorporateRoutes(page: Page) {
  return async () => {
    await page.route("**/api/v1/health*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ status: "ok", database_ready: true, data_origin: "owner_full_data", is_synthetic_demo: false, dataset_version: "test-v1" }),
      }),
    );
    await page.route("**/api/v1/meta/dataset*", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ dataset_version: "test-v1", counts: { observations_total: 914 } }) }),
    );
    await page.route("**/api/v1/industries*", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ items: [{ industry_id: "telecom", industry_name: "Telecom" }] }) }),
    );
    await page.route("**/api/v1/corporate/entities*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          total: 2,
          items: [
            { entity_id: "hdfc", company_id: "hdfc", legal_name: "HDFC Bank Limited", display_name: "HDFC Bank", entity_kind: "listed_company", nse_symbol: "HDFCBANK", bse_code: "500180", isin: "INE040A01034", industry: "banking", accounting_standard: "Indian GAAP", available_scopes: ["hdfc_standalone", "hdfc_consolidated"], listing_status: "listed_nse_bse", counts: { announcements: 403, events: 383, actions: 21, earnings_releases: 15 } },
            { entity_id: "jio", company_id: "jio", legal_name: "Jio Platforms Limited", display_name: "Jio Platforms", entity_kind: "listed_company", nse_symbol: "JPL", bse_code: "545004", isin: "INE0BJO01010", industry: "telecom", accounting_standard: "Ind AS", available_scopes: ["standalone", "consolidated"], listing_status: "listed_nse_bse", counts: { announcements: 27, events: 27, actions: 0, earnings_releases: 2 } },
          ],
        }),
      }),
    );
    await page.route("**/api/v1/corporate/providers/status*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          providers: [
            { provider_id: "nse_corporate", status: "healthy", http_status: 200, checked_at_utc: "2026-12-08T12:00:00Z", message: "NSE corporate JSON API healthy.", capabilities: {} },
            { provider_id: "bse_corporate", status: "blocked_403", http_status: 403, checked_at_utc: "2026-12-08T12:00:00Z", message: "Automated HTTP returned HTTP 403 Access Denied.", capabilities: {} },
          ],
          coverage: { storage_ready: true, counts: { entities: 8, events: 2760, announcements: 2835, earnings_releases: 88, corporate_actions: 106, documents_total: 3082, documents_indexed: 10 }, by_entity: [], by_provider: [], recent_runs: [] },
        }),
      }),
    );
    await page.route("**/api/v1/corporate/events?*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          total: 1,
          limit: 60,
          offset: 0,
          items: [
            {
              event_id: "ev_hdfc_1",
              entity_id: "hdfc",
              company_id: "hdfc",
              event_type: "financial_results",
              primary_category: "financial_results",
              categories: ["financial_results"],
              materiality: "financial_results",
              canonical_title: "HDFC Bank Q2 FY27 Integrated Financial Results",
              publication_timestamp_utc: "2026-10-17T10:30:00Z",
              publication_timestamp_exchange: "2026-10-17T16:00:00+05:30",
              event_date: "2026-10-17",
              reconciliation_confidence: 1.0,
              review_status: "auto_reconciled",
              source_count: 2,
              providers: ["nse_corporate", "official_ir"],
              dedup_match_reason: "cross_exchange_equivalent",
              attachment_count: 1,
            },
          ],
        }),
      }),
    );
    await page.route("**/api/v1/corporate/events/ev_hdfc_1", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          event: {
            event_id: "ev_hdfc_1",
            entity_id: "hdfc",
            company_id: "hdfc",
            event_type: "financial_results",
            primary_category: "financial_results",
            categories: ["financial_results"],
            materiality: "financial_results",
            canonical_title: "HDFC Bank Q2 FY27 Integrated Financial Results",
            publication_timestamp_utc: "2026-10-17T10:30:00Z",
            publication_timestamp_exchange: "2026-10-17T16:00:00+05:30",
            event_date: "2026-10-17",
            reconciliation_confidence: 1.0,
            review_status: "auto_reconciled",
            source_count: 2,
            providers: ["nse_corporate", "official_ir"],
            dedup_match_reason: "cross_exchange_equivalent",
            attachment_count: 1,
          },
          sources: [
            { announcement_id: "ann_1", provider: "nse_corporate", exchange: "NSE", original_title: "HDFC Bank Q2 FY27 Financial Results", original_category: "Integrated Filing", normalized_category: "financial_results", publication_timestamp_exchange: "2026-10-17T16:00:00+05:30", materiality: "financial_results" },
          ],
          documents: [],
          market_reaction: { event_id: "ev_hdfc_1", entity_id: "hdfc", benchmark_symbol: "^NSEBANK", primary_category: "financial_results", materiality: "financial_results", canonical_title: "HDFC Bank Q2 FY27 Integrated Financial Results", published_local_iso: "2026-10-17T16:00:00+05:30", session_timing: "after_close_next_session", effective_session_date: "2026-10-19", data_available: true, t0_return_pct: 1.45, t5_return_pct: 2.1, excess_t5_return_pct: 0.95, attribution_note: "Observed market movement (not causal attribution)." },
        }),
      }),
    );
    await page.route("**/api/v1/corporate/earnings-calendar*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          total: 1, upcoming_count: 1, confirmed_count: 0, tentative_count: 1, methodology_note: "Confirmed vs tentative",
          items: [{ calendar_event_id: "cal_1", entity_id: "hdfc", event_type: "earnings_release", title: "HDFC Bank Tentative Q3 Window", scheduled_date: "2027-01-16", effective_status: "tentative", confirmation_status: "tentative", announcement_source: "yahoo_actions", is_upcoming: true }],
        }),
      }),
    );
    await page.route("**/api/v1/corporate/earnings-releases*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ total: 1, items: [{ release_id: "er_1", calendar_period: "2026-Q3", financial_year: "FY27", reporting_scope: "standalone", audit_status: "unaudited" }] }),
      }),
    );
    await page.route("**/api/v1/corporate/earnings-digest/*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ entity_id: "hdfc", kpi_changes: [{ metric_id: "net_interest_income", latest_period: "2026-Q3", latest_value: 34619.18, unit: "INR_CRORE", reporting_scope: "hdfc_standalone", qoq_change_pct: 3.24 }] }),
      }),
    );
    await page.route("**/api/v1/corporate/actions/hdfc/analytics*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          entity_id: "hdfc", total_actions: 1, dividend_count: 1, trailing_12m_dps: 13.0, dividend_currency: "INR", dividend_frequency: "annual", trailing_dividend_yield_pct: 1.5, yield_note: "No double-adjustment.",
          dividend_timeline: [{ action_id: "act_1", ex_date: "2026-06-19", action_type: "dividend", dividend_amount: 13.0, currency: "INR", description: "Dividend - Rs 13 Per Share", provider: "nse_corporate", validation_status: "valid" }],
          splits_and_bonuses: [], other_actions: [],
        }),
      }),
    );
    await page.route("**/api/v1/corporate/actions?*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ total: 1, items: [{ action_id: "act_1", entity_id: "hdfc", company_id: "hdfc", action_type: "dividend", original_description: "Dividend - Rs 13 Per Share", ex_date: "2026-06-19", dividend_amount: 13.0, dividend_currency: "INR", primary_provider: "nse_corporate", confirmation_status: "completed", validation_status: "valid", validation_notes: [] }] }),
      }),
    );
    await page.route("**/api/v1/corporate/market-reactions/*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          entity_id: "hdfc", display_name: "HDFC Bank", market_symbol: "HDFCBANK.NS", benchmark_symbol: "^NSEBANK", total_events_matched: 1, evaluated_count: 1, events_with_market_data: 1, attribution_note: "Observed market movement (not causal attribution).",
          reactions: [{ event_id: "ev_hdfc_1", entity_id: "hdfc", benchmark_symbol: "^NSEBANK", primary_category: "financial_results", materiality: "financial_results", canonical_title: "HDFC Bank Q2 FY27 Integrated Financial Results", published_local_iso: "2026-10-17T16:00:00+05:30", session_timing: "after_close_next_session", effective_session_date: "2026-10-19", data_available: true, t0_return_pct: 1.45, t1_return_pct: 1.9, t5_return_pct: 2.1, excess_t5_return_pct: 0.95, relative_volume_t0: 1.65, attribution_note: "Not causal." }],
          chart_markers: [{ event_id: "ev_hdfc_1", time: "2026-10-19", category: "financial_results", materiality: "financial_results", title: "HDFC Bank Q2 FY27", t0_return_pct: 1.45 }],
        }),
      }),
    );
    await page.route("**/api/v1/corporate/documents/search*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          query: "Jio Platforms", citation_count: 1,
          citations: [{ citation_id: "CORP-1", chunk_id: "chk_1", source_id: "doc_1", source_index: "corporate_index", entity_id: "jio", company_name: "Jio Platforms", title: "Jio Q2 Release", document_type: "financial_results", reporting_period: "2026-Q3", reporting_scope: "standalone", section_heading: "Results", page_numbers: [1], has_page_numbers: true, score: 12.1, excerpt: "Consolidated digital services revenue growth." }],
        }),
      }),
    );
    await page.route("**/api/v1/corporate/documents?*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ total: 1, items: [{ document_id: "doc_1", entity_id: "hdfc", company_id: "hdfc", provider: "nse_corporate", document_type: "financial_results", file_format: "pdf", title: "HDFC Results PDF", lifecycle_status: "indexed", chunk_count: 10, has_page_numbers: true }] }),
      }),
    );
    await page.route("**/api/v1/corporate/reports/templates*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ total: 1, templates: [{ report_type: "corporate_earnings_digest", title: "Corporate Earnings Digest", description: "Digest", requires_entity: true }] }),
      }),
    );
    await page.route("**/api/v1/corporate/reports/generate*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ report_id: "crpt_1", report_type: "corporate_earnings_digest", markdown: "# Corporate Earnings Digest: HDFC Bank\n- net_interest_income: 34619.18" }),
      }),
    );
  };
}

test.describe("Corporate Intelligence Workspace (/corporate)", () => {
  test("a healthy warehouse with missing Corporate routes offers recovery without false totals", async ({ page }) => {
    await mockCorporateRoutes(page)();
    const requests: string[] = [];
    await page.route("**/api/v1/corporate/**", async (route) => {
      requests.push(new URL(route.request().url()).pathname);
      await route.fulfill({ status: 404, json: { detail: "Not Found" } });
    });
    await page.goto("/corporate");
    await expect(page.getByRole("alert").filter({ hasText: "Corporate disclosures are unavailable" })).toBeVisible();
    await expect(page.getByRole("link", { name: "View sources" })).toHaveAttribute("href", "/evidence");
    await expect(page.getByText("Canonical Events", { exact: true })).toHaveCount(0);
    await expect(page.getByText(/Canonical Events Feed/)).toHaveCount(0);
    expect(requests).toEqual(["/api/v1/corporate/entities"]);

    await page.unroute("**/api/v1/corporate/**");
    await page.getByRole("button", { name: "Retry" }).click();
    await expect(page.getByText("HDFC Bank Q2 FY27 Integrated Financial Results")).toBeVisible();
    await expect(page.getByText("Corporate disclosures are unavailable")).toHaveCount(0);
  });

  test("the public page distinguishes a missing archive from an empty feed", async ({ page }) => {
    await mockCorporateRoutes(page)();
    await page.route("**/api/v1/system/capabilities*", (route) =>
      route.fulfill({ json: { deployment_mode: "public", local_corporate_enabled: false } }),
    );
    await page.route("**/api/v1/corporate/providers/status*", (route) =>
      route.fulfill({ json: { providers: [], coverage: { storage_ready: false, counts: {} } } }),
    );
    await page.goto("/corporate");
    await expect(page.getByText(/has no corporate disclosure archive/)).toBeVisible();
    await expect(page.getByText(/Canonical Events Feed/)).toHaveCount(0);
    await expect(page.getByText("Raw Disclosures")).toHaveCount(0);
  });

  test("an unavailable provider summary leaves the disclosure feed usable", async ({ page }) => {
    await mockCorporateRoutes(page)();
    await page.route("**/api/v1/corporate/providers/status*", (route) =>
      route.fulfill({ status: 404, json: { detail: "Not Found" } }),
    );
    await page.goto("/corporate");
    await expect(page.getByText("Coverage totals are unavailable.")).toBeVisible();
    await expect(page.getByText("HDFC Bank Q2 FY27 Integrated Financial Results")).toBeVisible();
  });

  test("renders feed, detail drawer, earnings calendar, actions chart, event study, RAG search, BSE 403 status & reports cleanly", async ({
    page,
  }) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("console", (msg) => {
      if (msg.type() === "error") errors.push(msg.text());
    });

    await mockCorporateRoutes(page)();
    await page.goto("/corporate");

    await expect(page.getByRole("heading", { name: /Corporate Disclosures, Earnings, Actions & Event Study/i })).toBeVisible();
    await expect(page.getByText("2760")).toBeVisible();
    await expect(page.getByText("HDFC Bank Q2 FY27 Integrated Financial Results")).toBeVisible();

    // Open Event Detail Drawer
    await page.getByText("HDFC Bank Q2 FY27 Integrated Financial Results").click();
    await expect(page.getByRole("dialog", { name: "Corporate Event Detail" })).toBeVisible();
    await expect(page.getByText("Linked Raw Source Disclosures (1)")).toBeVisible();
    await page.getByRole("button", { name: "Close event drawer" }).click();

    // Earnings & Calendar tab
    await page.getByRole("tab", { name: "Earnings & Calendar" }).click();
    await expect(page.getByText("HDFC Bank Tentative Q3 Window")).toBeVisible();
    await expect(page.getByText("34619.18 INR_CRORE")).toBeVisible();

    // Actions & Yield tab + ECharts canvas
    await page.getByRole("tab", { name: "Actions & Yield" }).click();
    await expect(page.getByText("Dividend - Rs 13 Per Share")).toBeVisible();
    await expect(page.locator("canvas").first()).toBeVisible();

    // Event Study tab + ECharts canvas
    await page.getByRole("tab", { name: "Event Study" }).click();
    await expect(page.getByText("2026-10-19")).toBeVisible();
    await expect(page.locator("canvas").first()).toBeVisible();

    // Documents & RAG tab
    await page.getByRole("tab", { name: "Documents & RAG" }).click();
    await page.getByRole("button", { name: "Search Filings" }).click();
    await expect(page.getByText("Consolidated digital services revenue growth.")).toBeVisible();

    // Providers & BSE Import tab
    await page.getByRole("tab", { name: "Providers & BSE Import" }).click();
    await expect(page.getByText("blocked_403")).toBeVisible();

    // Corporate Reports tab
    await page.getByRole("tab", { name: "Corporate Reports" }).click();
    await page.getByRole("button", { name: "Generate Briefing" }).click();
    await expect(page.getByText("# Corporate Earnings Digest: HDFC Bank")).toBeVisible();

    expect(errors).toEqual([]);
  });
});
