import { expect, test } from "@playwright/test";

test("TRAI rural and mobile-only scopes show their own values and filing evidence", async ({ page }) => {
  await page.goto("/");
  const scopeLinks = page.getByRole("navigation", { name: "TRAI coverage views" });
  await scopeLinks.getByRole("link", { name: "Rural wireless" }).click();

  await expect(page.getByRole("heading", { name: "TRAI Rural Wireless", level: 1 })).toBeVisible();
  await page.getByRole("combobox", { name: "TRAI metric" }).click();
  await page.getByRole("option", { name: "Rural share of operator subscribers" }).click();

  const jio = page.getByRole("row", { name: /Reliance Jio/ });
  await expect(jio).toContainText("43.61%");
  await jio.getByRole("button", { name: "Sources for Reliance Jio" }).click();
  const drawer = page.getByRole("dialog");
  await drawer.getByRole("button", { name: /43\.61% .*trai_qpir_2026_q3.*p\.40/ }).click();
  await expect(drawer.getByRole("link", { name: "Official PDF" })).toHaveAttribute("href", /trai\.gov\.in\/.*QPIR_01122026\.pdf/i);
  await drawer.getByRole("button", { name: "Close", exact: true }).click();

  await scopeLinks.getByRole("link", { name: "Mobile only" }).click();
  await expect(page.getByRole("heading", { name: "TRAI National Mobile Only", level: 1 })).toBeVisible();
  await page.getByRole("combobox", { name: "TRAI metric" }).click();
  await page.getByRole("option", { name: "Market share", exact: true }).click();
  await expect(page.getByRole("row", { name: /Reliance Jio/ })).toContainText("39.32%");
});

test("banking shows HDFC's reported quarterly ROA and ICICI's consolidated deposits", async ({ page }) => {
  await page.goto("/?industry=banking");
  await page.getByRole("combobox", { name: "Trend metric" }).click();
  await page.getByRole("option", { name: "HDFC quarterly ROA" }).click();
  await expect(page.locator('[aria-label="HDFC quarterly ROA by quarter"] canvas')).toBeVisible();
  await expect(page.getByText("HDFC’s standalone quarterly return on average assets, as filed with NSE.")).toBeVisible();

  await page.goto("/companies?industry=banking&company=hdfc&reporting_scope=hdfc_standalone&metric=quarterly_roa");
  await expect(page.getByRole("heading", { name: /Return on Assets \(Quarterly, As Reported\) Trajectory/i })).toBeVisible();
  await expect(page.getByText("0.45%", { exact: true }).first()).toBeVisible();

  await page.goto("/companies?industry=banking&company=icici&reporting_scope=icici_consolidated&period=2026-Q2");
  await expect(page.getByText(/18,70,363|1,870,363|1,870,362/).first()).toBeVisible();
});
