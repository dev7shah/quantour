import assert from "node:assert/strict";
import test from "node:test";
import {
  formatArpu,
  formatBpsChange,
  formatChecksum,
  formatDate,
  formatHhi,
  formatInrCrore,
  formatMetricValue,
  formatNumber,
  formatPctChange,
  formatPercent,
  formatPeriodShort,
  formatPpChange,
  formatSubscribers,
} from "../src/lib/format";

test("null, undefined, NaN, and Infinity never render as zero", () => {
  const missingInputs: Array<number | null | undefined> = [
    null,
    undefined,
    Number.NaN,
    Number.POSITIVE_INFINITY,
    Number.NEGATIVE_INFINITY,
  ];

  for (const val of missingInputs) {
    assert.equal(formatNumber(val), "—");
    assert.equal(formatInrCrore(val), "—");
    assert.equal(formatArpu(val), "—");
    assert.equal(formatSubscribers(val), "—");
    assert.equal(formatPercent(val), "—");
    assert.equal(formatPctChange(val), "—");
    assert.equal(formatPpChange(val), "—");
    assert.equal(formatBpsChange(val), "—");
    assert.equal(formatHhi(val), "—");
    assert.equal(formatMetricValue(val, "INR_CRORE"), "—");
    assert.equal(formatMetricValue(val, "PERCENT"), "—");
    assert.equal(formatNumber(val, 2, { fallback: "N/A" }), "N/A");
    assert.equal(formatMetricValue(val, "INR_CRORE", { fallback: "NULL" }), "NULL");
  }
});

test("explicit zero values format distinctly from missing/null", () => {
  assert.equal(formatNumber(0), "0.00");
  assert.equal(formatInrCrore(0), "₹0 Cr");
  assert.equal(formatArpu(0), "₹0");
  assert.equal(formatSubscribers(0), "0.0 M");
  assert.equal(formatPercent(0), "0.00%");
  assert.equal(formatPctChange(0), "0.00%");
  assert.equal(formatPpChange(0), "0.00 pp");
  assert.equal(formatBpsChange(0), "0 bps");
  assert.equal(formatHhi(0), "0.0");
  assert.equal(formatMetricValue(0, "INR_CRORE"), "₹0 Cr");
});

test("relative %, absolute pp, and bps changes remain strictly separated", () => {
  assert.equal(formatPercent(56.784495, 2), "56.78%");
  assert.equal(formatPctChange(10.054, 2), "+10.05%");
  assert.equal(formatPctChange(-3.4, 2), "-3.40%");

  assert.equal(formatPpChange(20.9, 2), "+20.90 pp");
  assert.equal(formatPpChange(-1.2, 2), "-1.20 pp");

  assert.equal(formatBpsChange(125, 0), "+125 bps");
  assert.equal(formatBpsChange(-120, 0), "-120 bps");

  assert.equal(formatMetricValue(56.784, "PERCENT"), "56.78%");
  assert.equal(formatMetricValue(20.9, "PERCENTAGE_POINTS"), "+20.90 pp");
  assert.equal(formatMetricValue(-1.25, "pp"), "-1.25 pp");
  assert.equal(formatMetricValue(140, "BASIS_POINTS"), "+140 bps");
  assert.equal(formatMetricValue(-75, "bps"), "-75 bps");
});

test("currency, subscribers, HHI, and index formatting match domain units", () => {
  assert.equal(formatInrCrore(78134.1, 0), "₹78,134 Cr");
  assert.equal(formatInrCrore(78134.1, 1), "₹78,134.1 Cr");
  assert.equal(formatArpu(271, 0), "₹271");
  assert.equal(formatArpu(246.1738, 1), "₹246.2");
  assert.equal(formatSubscribers(495.24, 1), "495.2 M");
  assert.equal(formatHhi(3242.17, 1), "3,242.2");

  assert.equal(formatMetricValue(78134.1, "inr_crore"), "₹78,134 Cr");
  assert.equal(formatMetricValue(218.8, "INR_PER_USER_MONTH"), "₹218.8");
  assert.equal(formatMetricValue(495.2, "MILLION_SUBSCRIBERS"), "495.2 M");
  assert.equal(formatMetricValue(3293.58, "HHI_POINTS"), "3,293.6");
  assert.equal(formatMetricValue(114.24, "INDEX_100"), "114.2");
  assert.equal(formatMetricValue(12.345, undefined), "12.35");
});

test("formatPeriodShort maps Indian fiscal quarters and handles edge cases", () => {
  assert.equal(formatPeriodShort("2025-Q2"), "Q1 FY26");
  assert.equal(formatPeriodShort("2025-Q3"), "Q2 FY26");
  assert.equal(formatPeriodShort("2025-Q4"), "Q3 FY26");
  assert.equal(formatPeriodShort("2026-Q1"), "Q4 FY26");
  assert.equal(formatPeriodShort("2026-Q2"), "Q1 FY27");
  assert.equal(formatPeriodShort("2026-Q3"), "Q2 FY27");
  assert.equal(formatPeriodShort("2026-Q4"), "Q3 FY27");

  // Explicit fiscalPeriodCode overrides derived value and normalizes underscores
  assert.equal(formatPeriodShort("2026-Q3", "Q2_FY27"), "Q2 FY27");
  assert.equal(formatPeriodShort(null, "  Q4_FY26 "), "Q4 FY26");
  assert.equal(formatPeriodShort("2026-Q3", "   "), "Q2 FY27");

  // Century boundary and malformed/missing period IDs
  assert.equal(formatPeriodShort("2000-Q1"), "Q4 FY00");
  assert.equal(formatPeriodShort("2099-Q4"), "Q3 FY00");
  assert.equal(formatPeriodShort(null), "—");
  assert.equal(formatPeriodShort(undefined), "—");
  assert.equal(formatPeriodShort("   "), "—");
  assert.equal(formatPeriodShort("", null, { fallback: "N/A" }), "N/A");
  assert.equal(formatPeriodShort("2026-Q5"), "2026-Q5");
  assert.equal(formatPeriodShort("  FY27  "), "FY27");
});

test("formatDate and formatChecksum preserve null-safety and formatting", () => {
  assert.equal(formatDate(null), "—");
  assert.equal(formatDate(undefined), "—");
  assert.equal(formatDate("   "), "—");
  assert.equal(formatDate("2026-10-30"), "30 Oct 2026");
  assert.equal(formatDate("not-a-date"), "not-a-date");

  assert.equal(formatChecksum(null), "—");
  assert.equal(formatChecksum(""), "—");
  assert.equal(formatChecksum("abc123"), "abc123");
  const fullSha =
    "c737e858268356f5d948474c75abc1197af976629e5ee8394b175075e494dbc4";
  assert.equal(formatChecksum(fullSha, 8, 4), "c737e858…dbc4");
});
