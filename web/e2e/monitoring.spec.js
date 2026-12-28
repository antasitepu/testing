import { test, expect } from "@playwright/test";
import { FIXTURE_ORIGIN } from "./fixture-origin.js";

async function resetFixture(request) {
  await request.get(`${FIXTURE_ORIGIN}/__reset`);
}

async function fixtureRequests(request) {
  return request
    .get(`${FIXTURE_ORIGIN}/__requests`)
    .then((response) => response.json());
}

async function expectNoOverlaps(locator) {
  const boxes = (await locator.evaluateAll((elements) => elements.map((element) => {
    const box = element.getBoundingClientRect();
    return { left: box.left, right: box.right, top: box.top, bottom: box.bottom };
  }))).filter((box) => box.right > box.left && box.bottom > box.top);
  for (let left = 0; left < boxes.length; left += 1) {
    for (let right = left + 1; right < boxes.length; right += 1) {
      const overlaps = boxes[left].left < boxes[right].right &&
        boxes[left].right > boxes[right].left &&
        boxes[left].top < boxes[right].bottom &&
        boxes[left].bottom > boxes[right].top;
      expect(overlaps).toBe(false);
    }
  }
}

test.beforeEach(async ({ request }) => {
  await resetFixture(request);
});

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 }
]) {
  test(`monitoring surface renders without overlap at ${viewport.width}x${viewport.height}`, async ({
    page
  }) => {
    await page.setViewportSize(viewport);
    await page.goto("/");
    await expect(page.locator("#live-status")).toHaveText("READY");

    const chartBox = await page.locator("#chart").boundingBox();
    expect(Math.round(chartBox.width)).toBe(viewport.width);
    expect(Math.round(chartBox.height)).toBe(viewport.height);
    await expect(page.locator("#drawer-controls")).toBeVisible();
    await expect(page.locator('a[href*="tradingview"]').first()).toBeVisible();

    await expectNoOverlaps(page.locator("#drawer-controls, .chart-left-stack"));
  });
}

test("left chart cards can be hidden and restored", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("#live-status")).toHaveText("READY");
  const toggle = page.locator("#chart-cards-toggle");
  const cards = page.locator(".chart-left-stack");
  await expect(cards).toBeVisible();
  await expect(toggle).toHaveAttribute("aria-pressed", "true");

  await toggle.click();
  await expect(cards).toBeHidden();
  await expect(toggle).toHaveAttribute("aria-pressed", "false");

  await page.reload();
  await expect(page.locator("#live-status")).toHaveText("READY");
  await expect(cards).toBeHidden();
  await toggle.click();
  await expect(cards).toBeVisible();
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
});

test("plans drawer shows six plans, persists visibility, and keeps chart state", async ({
  page,
  request
}) => {
  await page.goto("/");
  await expect(page.locator("#live-status")).toHaveText("READY");
  const chart = page.locator("#chart");
  await expect
    .poll(async () => Number(await chart.getAttribute("data-candle-count") ?? 0))
    .toBeGreaterThan(0);
  const lastCandleTimeBefore = await chart.getAttribute("data-last-candle-time");

  await page.getByTitle("Plans").click();
  await expect(page.locator("#plans-drawer")).toHaveAttribute("data-open", "true");
  await expect(page.locator("#plans-drawer input")).toHaveCount(6);
  await expect(page.locator("#plans-drawer")).toContainText("TREND_BREAKOUT");
  await expect(page.locator("#plans-drawer")).toContainText("STALE");

  const firstCheckbox = page.locator("#plans-drawer input").first();
  await firstCheckbox.uncheck();
  await page.reload();
  await expect(page.locator("#live-status")).toHaveText("READY");
  await page.getByTitle("Plans").click();
  await expect(page.locator("#plans-drawer input").first()).not.toBeChecked();
  await expect(page.locator("#plans-drawer")).toContainText("STALE");
  await expect
    .poll(async () => chart.getAttribute("data-last-candle-time"))
    .toBe(lastCandleTimeBefore);
  expect(Number(await chart.getAttribute("data-candle-count"))).toBeGreaterThan(0);

  await expect
    .poll(async () => {
      const requests = await fixtureRequests(request);
      const monitoringRequests = requests.filter((item) => item.path === "/api/v1/monitoring-stream");
      return monitoringRequests.filter((item) => item.method === "GET").length -
        monitoringRequests.filter((item) => item.method === "CLOSE").length;
    })
    .toBe(1);

  const emitted = await request
    .get(`${FIXTURE_ORIGIN}/__emit-monitoring?cursor=2`)
    .then((response) => response.json());
  expect(emitted.delivered).toBe(1);
  await expect(page.locator("#notification-region")).toHaveText("Virtual trade triggered");
  await expect(page.getByTitle("Plans")).toHaveAttribute("data-unread", "2");

  const requests = await fixtureRequests(request);
  const monitoringRequests = requests.filter((item) => item.path === "/api/v1/monitoring-stream");
  const activeMonitoringStreams =
    monitoringRequests.filter((item) => item.method === "GET").length -
    monitoringRequests.filter((item) => item.method === "CLOSE").length;
  expect(activeMonitoringStreams).toBe(1);
});

test("history drawer replays a persisted trade", async ({
  page
}) => {
  await page.goto("/");
  await expect(page.locator("#live-status")).toHaveText("READY");

  await page.getByTitle("Monitoring").click();
  await expect(page.locator("#history-drawer")).toContainText("OHLC_RECONCILED");
  await expect(page.locator("#history-drawer")).toContainText("AMBIGUOUS");
  await page.locator(".history-row__replay").first().click();
  await expect(page.locator("#live-status")).toHaveText("HISTORY REPLAY");
});

test("runner overlays reconcile after TP1 on desktop and mobile without overlap", async ({
  page,
  request
}) => {
  await page.goto("/");
  await expect(page.locator("#live-status")).toHaveText("READY");

  const tp1 = page.locator('[data-zone-id="trade:trade-open-1:tp1"]');
  const tp2 = page.locator('[data-zone-id="trade:trade-open-1:tp2"]');
  const thesis = page.locator('[data-zone-id="trade:trade-open-1:thesis"]');
  const stop = page.locator('[data-zone-id="trade:trade-open-1:stop"]');
  await expect(tp1).toHaveCount(1);
  await expect(tp2).toHaveCount(1);
  await expect(thesis).toHaveAttribute("data-zone-line-style", "dashed");
  await expect(stop).toHaveAttribute("data-zone-line-style", "solid");
  await expect(page.locator(".decision-card")).toContainText("runner 100%");
  await expect(page.locator(".decision-card")).toContainText("tp2 4138-4140");
  await expectNoOverlaps(page.locator(".chart-label-rail__item"));
  await page.screenshot({
    path: "../test-results/task-8-desktop-before-tp1.png",
    fullPage: true
  });

  const emitted = await request
    .get(`${FIXTURE_ORIGIN}/__emit-monitoring?cursor=5`)
    .then((response) => response.json());
  expect(emitted.delivered).toBe(1);
  await expect(tp1).toHaveCount(0);
  await expect(tp2).toHaveCount(1);
  await expect(page.locator(".decision-card")).toContainText("runner 50%");
  await expect(page.locator(".decision-card")).toContainText("realized 0.4R");
  await expect(page.locator("#notification-region")).toHaveText("TP1 filled");
  await expectNoOverlaps(page.locator("#notification-region, .chart-label-rail__item"));
  await page.getByTitle("Monitoring").click();
  await expect(page.locator("#history-drawer")).toContainText("1m ict tp1 filled");
  await expect(page.locator("#history-drawer")).toContainText("4121.00");
  await expect(page.locator(".chart-label-rail")).toBeHidden();
  await page.screenshot({
    path: "../test-results/task-8-desktop-after-tp1.png",
    fullPage: true
  });

  await page.locator('.timeframe-overlays__row[data-timeframe="5m"]').click();
  await expect(page.locator('[data-zone-id^="trade:trade-open-1:"]')).toHaveCount(0);

  await page.setViewportSize({ width: 390, height: 844 });
  await page.reload();
  await expect(page.locator("#live-status")).toHaveText("READY");
  await expect(page.locator('[data-zone-id="trade:trade-open-1:tp1"]')).toHaveCount(1);
  await expect
    .poll(async () => {
      const requests = await fixtureRequests(request);
      const monitoringRequests = requests.filter((item) => item.path === "/api/v1/monitoring-stream");
      return monitoringRequests.filter((item) => item.method === "GET").length -
        monitoringRequests.filter((item) => item.method === "CLOSE").length;
    })
    .toBe(1);
  const emittedMobile = await request
    .get(`${FIXTURE_ORIGIN}/__emit-monitoring?cursor=5`)
    .then((response) => response.json());
  expect(emittedMobile.delivered).toBe(1);
  await expect(page.locator('[data-zone-id="trade:trade-open-1:tp1"]')).toHaveCount(0);
  await expectNoOverlaps(page.locator(".chart-label-rail__item"));
  await expectNoOverlaps(page.locator("#notification-region, .chart-label-rail__item"));
  const dimensions = await page.evaluate(() => ({
    innerWidth: window.innerWidth,
    scrollWidth: document.documentElement.scrollWidth
  }));
  expect(dimensions.scrollWidth).toBe(dimensions.innerWidth);
  await page.screenshot({
    path: "../test-results/task-8-mobile-after-tp1.png",
    fullPage: true
  });
});
