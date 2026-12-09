import { expect, test, type Page } from "@playwright/test";

function mockOperationsRoutes(page: Page) {
  return async () => {
    await page.route("**/api/v1/health*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ status: "ok", database_ready: true, data_origin: "local_research", is_synthetic_demo: false, dataset_version: "p4-v1" }),
      }),
    );
    await page.route("**/api/v1/system/capabilities*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          deployment_mode: "local",
          deployment_policy: "owner_full_data",
          environment: "development",
          local_market_enabled: true,
          local_corporate_enabled: true,
          local_regulatory_enabled: true,
          local_ops_enabled: true,
          byok_supported: true,
          llm_provider: "disabled",
          llm_enabled: false,
          rag_retrieval_mode: "bm25_only",
        }),
      }),
    );
    await page.route("**/api/v1/operations/overview*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          deployment_mode: "local",
          scheduler: { running: false, profile: "lightweight" },
          jobs_summary: { jobs_total: 2, running: 0, pending_or_queued: 0, failed: 0, requires_review: 0, completed: 2, recent_jobs: [] },
          providers: [
            {
              provider_id: "nse_corporate",
              display_name: "NSE Corporate Disclosures",
              description: "NSE announcements & XBRL",
              data_categories: ["announcements", "financial_results"],
              operations_supported: ["discover_announcements"],
              publication_cadence: "event_driven",
              auth_required: false,
              local_available: true,
              hosted_eligible: false,
              enabled: true,
              health_status: "configured",
            },
            {
              provider_id: "bse_corporate",
              display_name: "BSE Corporate Disclosures",
              description: "BSE HTTP 403 WAF blocked portal",
              data_categories: ["manual_import"],
              operations_supported: ["manual_import"],
              publication_cadence: "event_driven",
              auth_required: false,
              local_available: true,
              hosted_eligible: false,
              enabled: false,
              health_status: "disabled",
              status_note: "Automated scraping blocked HTTP 403; use authorized manual import.",
            },
          ],
          freshness: {
            evaluated_at_utc: "2026-12-09T12:00:00Z",
            is_public_mode: false,
            summary_counts: { current: 2 },
            datasets: [
              {
                dataset_id: "financial_fundamentals",
                display_name: "Company Financial Fundamentals",
                expected_observation_cadence: "quarterly",
                latest_observation: "2026-Q3",
                age_days: 5.0,
                record_count: 914,
                freshness_status: "current",
                delay_cause: "none",
              },
            ],
            provider_constraints: [],
          },
          versions: {
            aggregate_version: "agg-hash-12345678",
            components: {
              fundamentals_warehouse: { exists: true, path: "quantour.duckdb", version: "914-v1", observations: 914 },
              rag_core: { exists: true, path: "index", version: "rag-v1", chunk_count: 5925 },
            },
          },
          pending_review_total: 0,
          storage: {
            total_mb: 128.5,
            buckets: [{ bucket: "fundamentals_warehouse", exists: true, size_mb: 4.2 }],
          },
        }),
      }),
    );
    await page.route("**/api/v1/local/operations/jobs*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          total: 1,
          jobs: [
            {
              job_id: "job_sync_1234",
              job_type: "corporate_announcement_discovery",
              provider_id: "nse_corporate",
              priority: 25,
              state: "completed",
              attempt_count: 1,
              max_attempts: 3,
              created_at_utc: "2026-12-09T10:00:00Z",
              updated_at_utc: "2026-12-09T10:00:05Z",
              outputs_persisted: true,
              validation_verified: true,
              record_counts: { synced: 12 },
            },
          ],
        }),
      }),
    );
    await page.route("**/api/v1/local/operations/review-queue*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          total_pending_review: 0,
          fundamentals_staged_pending: 0,
          fundamentals_items: [],
          corporate_review_count: 0,
          corporate_items: [],
          regulatory_quarantined_count: 0,
          regulatory_items: [],
        }),
      }),
    );
    await page.route("**/api/v1/search*", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          query: "Reliance",
          total_matches: 2,
          disambiguations: [
            {
              topic: "Reliance / Jio Entity Boundaries",
              message: "Reliance Industries Limited (RELIANCE.NS) vs Jio Platforms Limited (jio) vs Reliance Jio Infocomm (rjil).",
            },
          ],
          results: {
            companies_and_entities: [
              { id: "jio", name: "Reliance Jio / Jio Platforms", legal_name: "Jio Platforms Limited", industry_id: "telecom", symbol: "JPL", source_domain: "fundamentals" },
            ],
            instruments: [{ symbol: "RELIANCE.NS", display_name: "Reliance Industries", exchange: "NSE" }],
            metrics: [],
            regulatory_series: [],
            corporate_events: [],
            documents: [],
            workspaces: [],
          },
        }),
      }),
    );
  };
}

test.describe("Data Operations Console & Unified Global Search", () => {
  test("renders /operations tabs cleanly and global search displays entity disambiguation", async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("console", (msg) => {
      if (msg.type() === "error") errors.push(msg.text());
    });

    await mockOperationsRoutes(page)();
    await page.goto("/operations");

    await expect(page.getByRole("heading", { name: /Data Operations & Automation Control/i })).toBeVisible();
    await expect(page.getByText("Company Financial Fundamentals")).toBeVisible();

    await page.getByRole("tab", { name: /Providers/i }).click();
    await expect(page.getByText("nse_corporate")).toBeVisible();
    await expect(page.getByText("bse_corporate")).toBeVisible();

    await page.getByRole("tab", { name: /Jobs/i }).click();
    await expect(page.getByText("corporate_announcement_discovery")).toBeVisible();

    await page.getByRole("tab", { name: /Versions/i }).click();
    await expect(page.getByText("fundamentals_warehouse").first()).toBeVisible();

    await page.getByTestId("topbar-global-search-btn").click();
    await expect(page.getByRole("dialog", { name: /Global Intelligence Search/i })).toBeVisible();
    await page.getByLabel("Unified search query").fill("Reliance");
    await expect(page.getByText("Reliance / Jio Entity Boundaries")).toBeVisible();
    await expect(page.getByText("Reliance Jio / Jio Platforms")).toBeVisible();
    await page.getByRole("button", { name: "Close global search" }).click();

    expect(errors).toEqual([]);
  });

  test("renders live local API /operations and global search without mocks", async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("console", (msg) => {
      if (msg.type() === "error") errors.push(msg.text());
    });

    await page.goto("/operations");

    await expect(page.getByRole("heading", { name: /Data Operations & Automation Control/i })).toBeVisible();
    await expect(page.getByText("Company Financial Fundamentals")).toBeVisible();
    await expect(page.getByText("Mode: local")).toBeVisible();
    await expect(page.getByRole("button", { name: /Sync Fundamentals/i })).toBeVisible();

    await page.getByRole("tab", { name: /Providers/i }).click();
    await expect(page.getByText("nse_corporate").first()).toBeVisible();
    await expect(page.getByText("fbil_reference_rate").first()).toBeVisible();

    await page.getByRole("tab", { name: /Versions/i }).click();
    await expect(page.getByText("fundamentals_warehouse").first()).toBeVisible();

    await page.getByTestId("topbar-global-search-btn").click();
    await expect(page.getByRole("dialog", { name: /Global Intelligence Search/i })).toBeVisible();
    await page.getByLabel("Unified search query").fill("Reliance");
    await expect(page.getByText(/Reliance Industries/i).first()).toBeVisible();
    await page.getByRole("button", { name: "Close global search" }).click();

    expect(errors).toEqual([]);
  });
});
