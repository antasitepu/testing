import { test, expect } from "@playwright/test";
import { FIXTURE_ORIGIN } from "./fixture-origin.js";

async function fixtureRequests(request) {
  return request
    .get(`${FIXTURE_ORIGIN}/__requests`)
    .then((response) => response.json());
}

async function resetFixture(request) {
  await request.get(`${FIXTURE_ORIGIN}/__reset`);
}

async function canvasPixelStats(page) {
  await page.evaluate(
    () =>
      new Promise((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(resolve))
      )
  );
  return page.locator("#chart canvas").evaluateAll((canvases) => {
    return canvases.map((canvas) => {
      const context = canvas.getContext("2d");
      if (!context || canvas.width === 0 || canvas.height === 0) {
        return {
          width: canvas.width,
          height: canvas.height,
          colored: 0,
          colors: []
        };
      }
      const pixels = context.getImageData(
        0,
        0,
        canvas.width,
        canvas.height
      ).data;
      const colors = new Set();
      let colored = 0;
      const xStep = Math.max(1, Math.floor(canvas.width / 300));
      const yStep = Math.max(1, Math.floor(canvas.height / 200));
      for (let y = 0; y < canvas.height; y += yStep) {
        for (let x = 0; x < canvas.width; x += xStep) {
          const index = (y * canvas.width + x) * 4;
          const red = pixels[index];
          const green = pixels[index + 1];
          const blue = pixels[index + 2];
          const alpha = pixels[index + 3];
          colors.add(`${red},${green},${blue},${alpha}`);
          if (
            alpha > 0 &&
            (Math.abs(red - 11) > 8 ||
              Math.abs(green - 13) > 8 ||
              Math.abs(blue - 16) > 8)
          ) {
            colored += 1;
          }
        }
      }
      return {
        width: canvas.width,
        height: canvas.height,
        colored,
        colors: [...colors].slice(0, 12)
      };
    });
  });
}

async function coloredCanvasPixels(page) {
  const stats = await canvasPixelStats(page);
  return stats.reduce((total, item) => total + item.colored, 0);
}

test.beforeEach(async ({ request }) => {
  await resetFixture(request);
});

test("desktop chart supports live update, timeframe switch, and paging", async ({
  page,
  request
}) => {
  const pageErrors = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  await page.goto("/");
  await expect(page.locator("#live-status")).toHaveText("READY");

  const timeframe = page.locator("#timeframe");
  const status = page.locator("#live-status");
  await expect(timeframe.locator("option")).toHaveCount(7);
  await expect(page.locator('.timeframe-overlays__row[data-timeframe="1m"]')).toBeVisible();
  const bollingerButton = page.getByRole("button", { name: "BB" });
  await expect(bollingerButton).toHaveText("BB");
  await expect(bollingerButton).toHaveAttribute("aria-pressed", "true");
  await bollingerButton.click();
  await expect(bollingerButton).toHaveAttribute("aria-pressed", "false");
  await bollingerButton.click();
  await expect(bollingerButton).toHaveAttribute("aria-pressed", "true");
  expect(await coloredCanvasPixels(page)).toBeGreaterThan(50);

  await expect
    .poll(async () => {
      const requests = await fixtureRequests(request);
      return requests.some(
        (item) =>
          item.path === "/api/v1/candles" &&
          item.interval === "1m" &&
          item.search.includes("limit=1000") &&
          !item.search.includes("before=")
      );
    })
    .toBe(true);

  const chart = page.locator("#chart");
  const countBefore = Number(await chart.getAttribute("data-candle-count"));
  const emitted = await request
    .get(`${FIXTURE_ORIGIN}/__emit-forming?interval=1m`)
    .then((response) => response.json());
  expect(emitted.delivered).toBe(1);
  await expect(chart).toHaveAttribute("data-last-candle-close", "4132.74");
  expect(Number(await chart.getAttribute("data-candle-count"))).toBe(
    countBefore
  );

  await page.locator('.timeframe-overlays__row[data-timeframe="5m"]').click();
  await expect(status).toHaveText("READY");
  await expect
    .poll(async () => {
      const requests = await fixtureRequests(request);
      return {
        closedOneMinute: requests.some(
          (item) => item.method === "CLOSE" && item.interval === "1m"
        ),
        loadedFiveMinute: requests.some(
          (item) =>
            item.path === "/api/v1/candles" && item.interval === "5m"
        )
      };
    })
    .toEqual({ closedOneMinute: true, loadedFiveMinute: true });

  await resetFixture(request);
  const canvas = page.locator("#chart canvas").first();
  const box = await canvas.boundingBox();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.wheel(0, -900);
  for (let attempt = 0; attempt < 24; attempt += 1) {
    await page.mouse.move(box.x + box.width * 0.35, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * 0.92, box.y + box.height / 2, {
      steps: 12
    });
    await page.mouse.up();
  }

  await expect
    .poll(async () => {
      const requests = await fixtureRequests(request);
      return requests.some(
        (item) =>
          item.path === "/api/v1/candles" &&
          item.interval === "5m" &&
          item.search.includes("before=")
      );
    })
    .toBe(true);
  await expect
    .poll(async () => {
      const visibleTo = Number(await chart.getAttribute("data-visible-to"));
      const count = Number(await chart.getAttribute("data-candle-count"));
      return visibleTo < count - 10;
    })
    .toBe(true);

  expect(pageErrors).toEqual([]);
  await page.screenshot({
    path: "../test-results/phase1-desktop.png",
    fullPage: true
  });
});

test("areas menu toggles chart layers, closes properly, and persists", async ({
  page,
  request
}) => {
  await page.goto("/");
  await expect(page.locator("#live-status")).toHaveText("READY");
  const areasButton = page.locator("#chart-areas-toggle");
  const menu = page.locator("#chart-areas-menu");
  const fvg = page.locator("#chart-fvg-toggle");
  const fvgZones = page.locator(
    '.chart-price-zone[data-zone-source="chart-fvg"]'
  );
  const supplyDemand = page.locator("#chart-supply-demand-toggle");
  const supplyDemandZones = page.locator(
    '.chart-price-zone[data-zone-source="chart-supply-demand"]'
  );
  const sessionRange = page.locator("#chart-session-range-toggle");
  const sessionRangeZones = page.locator(
    '.chart-price-zone[data-zone-source="chart-session-range"]'
  );

  await expect(menu).toBeHidden();
  await areasButton.click();
  await expect(menu).toBeVisible();
  await expect(areasButton).toHaveAttribute("aria-expanded", "true");
  await page.keyboard.press("Escape");
  await expect(menu).toBeHidden();
  await expect(areasButton).toHaveAttribute("aria-expanded", "false");

  await areasButton.click();
  await fvg.click();
  await expect(fvg).toHaveAttribute("aria-pressed", "true");
  await expect
    .poll(() =>
      page.evaluate(() => localStorage.getItem("gold-monitoring.chartAreas.fvg"))
    )
    .toBe("true");
  await expect(fvgZones).toHaveCount(1);
  await supplyDemand.click();
  await expect(supplyDemand).toHaveAttribute("aria-pressed", "true");
  await expect
    .poll(() =>
      page.evaluate(() =>
        localStorage.getItem("gold-monitoring.chartAreas.supplyDemand")
      )
    )
    .toBe("true");
  await expect(supplyDemandZones).toHaveCount(2);
  await sessionRange.click();
  await expect(sessionRange).toHaveAttribute("aria-pressed", "true");
  await expect(sessionRangeZones).toHaveCount(3);
  await expect(
    sessionRangeZones.evaluateAll((zones) =>
      zones.map((zone) => zone.dataset.zoneKind)
    )
  ).resolves.toEqual(["Asia range", "London range", "US range"]);
  await expect
    .poll(async () => {
      const requests = await fixtureRequests(request);
      return requests.some(
        (item) =>
          item.path === "/api/v1/chart-areas" && item.interval === "1m"
      );
    })
    .toBe(true);

  await page.mouse.click(200, 600);
  await expect(menu).toBeHidden();
  await expect(fvg).toHaveAttribute("aria-pressed", "true");

  await page.reload();
  await expect(page.locator("#live-status")).toHaveText("READY");
  await areasButton.click();
  await expect(fvg).toHaveAttribute("aria-pressed", "true");
  await expect(fvgZones).toHaveCount(1);
  await expect(supplyDemand).toHaveAttribute("aria-pressed", "true");
  await expect(supplyDemandZones).toHaveCount(2);
  await expect(sessionRange).toHaveAttribute("aria-pressed", "true");
  await expect(sessionRangeZones).toHaveCount(3);
  await fvg.click();
  await expect(fvg).toHaveAttribute("aria-pressed", "false");
  await expect(fvgZones).toHaveCount(0);
  await supplyDemand.click();
  await expect(supplyDemand).toHaveAttribute("aria-pressed", "false");
  await expect(supplyDemandZones).toHaveCount(0);
  await sessionRange.click();
  await expect(sessionRange).toHaveAttribute("aria-pressed", "false");
  await expect(sessionRangeZones).toHaveCount(0);
  await expect
    .poll(() =>
      page.evaluate(() => localStorage.getItem("gold-monitoring.chartAreas.fvg"))
    )
    .toBe("false");
  await expect
    .poll(() =>
      page.evaluate(() =>
        localStorage.getItem("gold-monitoring.chartAreas.supplyDemand")
      )
    )
    .toBe("false");
});

test("mobile chart fills viewport without control overflow", async ({
  page
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(page.locator("#live-status")).toHaveText("READY");

  const chartBox = await page.locator("#chart").boundingBox();
  expect(Math.round(chartBox.width)).toBe(390);
  expect(Math.round(chartBox.height)).toBe(844);

  const controlsBox = await page.locator("#drawer-controls").boundingBox();
  expect(controlsBox.x).toBeGreaterThanOrEqual(0);
  expect(controlsBox.y).toBeGreaterThanOrEqual(0);
  expect(controlsBox.x + controlsBox.width).toBeLessThanOrEqual(390);
  await expect(page.locator('.timeframe-overlays__row[data-timeframe="1m"]')).toBeVisible();
  await expect(page.locator("#live-status")).toBeVisible();

  const dimensions = await page.evaluate(() => ({
    innerWidth: window.innerWidth,
    scrollWidth: document.documentElement.scrollWidth
  }));
  expect(dimensions.scrollWidth).toBe(dimensions.innerWidth);
  await expect(page.locator('a[href*="tradingview"]').first()).toBeVisible();
  expect(await coloredCanvasPixels(page)).toBeGreaterThan(20);

  await page.screenshot({
    path: "../test-results/phase1-mobile.png",
    fullPage: true
  });
});

test("left chart cards stack vertically and stay reachable on phones and desktop", async ({
  page
}) => {
  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1024, height: 768 },
    { width: 390, height: 844 },
    { width: 412, height: 869 },
    { width: 320, height: 568 }
  ]) {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto("/");
    await expect(page.locator("#live-status")).toHaveText("READY");
    const card = page.locator(".market-metric-card").nth(1);
    await expect(card.locator(".market-metric-card__header")).toHaveText(/Range\s*6h/i);
    const rows = card.locator(".market-metric-card__row");
    await expect(rows.nth(0)).toHaveText(/Est\s*43\.24/);
    await expect(rows.nth(1)).toHaveText(/ATR\s*52\.09/);
    await expect(rows.nth(2)).toHaveText(/Event\s*NFP \d\d:\d\d/);
    for (const index of [0, 1, 2]) {
      const label = await rows.nth(index).locator("span").first().boundingBox();
      const value = await rows.nth(index).locator("span").last().boundingBox();
      expect(label.x + label.width).toBeLessThanOrEqual(value.x);
    }
    const rangeBox = await card.boundingBox();
    const rsiBox = await page.locator(".market-metric-card").nth(0).boundingBox();
    expect(rsiBox.y + rsiBox.height).toBeLessThanOrEqual(rangeBox.y);
    expect(Math.abs(rangeBox.x - rsiBox.x)).toBeLessThan(1);
    await expect(page.locator(".market-metric-card")).toHaveCount(3);
    const biasCard = page.locator(".market-metric-card").nth(2);
    await expect(biasCard.locator(".market-metric-card__header")).toContainText("Bias");
    await expect(biasCard).toContainText("UP +42");
    await expect(biasCard).toContainText("68%");
    const leftCards = page.locator(
      ".timeframe-overlays, .decision-card, .market-metric-card"
    );
    const leftCardBoxes = await leftCards.evaluateAll((elements) =>
      elements.map((element) => element.getBoundingClientRect())
    );
    expect(leftCardBoxes.length).toBeGreaterThanOrEqual(5);
    for (const box of leftCardBoxes) {
      expect(Math.abs(box.width - leftCardBoxes[0].width)).toBeLessThan(1);
    }
    if (viewport.width <= 480) {
      const toolbar = page.locator("#drawer-controls");
      const toolbarBox = await toolbar.boundingBox();
      const stackBox = await page.locator(".chart-left-stack").boundingBox();
      expect(toolbarBox.y + toolbarBox.height).toBeLessThanOrEqual(stackBox.y);
      const layout = await toolbar.evaluate(element => {
        const countdown = element.querySelector("#candle-countdown");
        const status = element.querySelector("#live-status");
        const previous = [countdown.value, status.value];
        countdown.value = "23:59:59";
        status.value = "MARKET CLOSED";
        const controls = [...element.querySelectorAll("output,button")];
        const rowTop = countdown.getBoundingClientRect().top;
        const aligned = controls.every(control => control.getBoundingClientRect().top === rowTop);
        const readable = controls.every(control => control.scrollWidth <= control.clientWidth);
        element.scrollLeft = element.scrollWidth;
        const last = controls.at(-1).getBoundingClientRect();
        const bounds = element.getBoundingClientRect();
        const result = {
          aligned, readable,
          scrolled: element.scrollLeft,
          lastVisible: last.left >= bounds.left && last.right <= bounds.right,
          pageWidth: document.documentElement.scrollWidth
        };
        element.scrollLeft = 0;
        [countdown.value, status.value] = previous;
        return result;
      });
      expect(layout.aligned && layout.readable && layout.lastVisible).toBe(true);
      expect(layout.pageWidth).toBe(viewport.width);
      if (viewport.width === 320) expect(layout.scrolled).toBeGreaterThan(0);
      const cards = page.locator(".timeframe-overlays, .decision-card, .market-metric-card");
      for (const element of await cards.all()) {
        const box = await element.boundingBox();
        expect(box.width).toBeLessThanOrEqual(88);
        expect(box.x).toBe(rsiBox.x);
        expect(await element.evaluate(card => card.scrollWidth <= card.clientWidth)).toBe(true);
      }
    }
    // The left stack ends above the TradingView logo; scrolled to its end, both
    // cards are fully inside it, so nothing is out of reach on a short screen.
    const stack = page.locator(".chart-left-stack");
    const stackBox = await stack.boundingBox();
    const logoBox = await page.locator('a[href*="tradingview"]').first().boundingBox();
    expect(stackBox.y + stackBox.height).toBeLessThanOrEqual(logoBox.y);
    await stack.evaluate((element) => {
      element.scrollTop = element.scrollHeight;
    });
    for (const locator of [page.locator(".market-metric-card").nth(0), card]) {
      const box = await locator.boundingBox();
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(viewport.width);
      expect(box.y).toBeGreaterThanOrEqual(stackBox.y - 1);
      expect(box.y + box.height).toBeLessThanOrEqual(stackBox.y + stackBox.height + 1);
    }
    // No metric card covers a price label on the right.
    const boxes = (selector) =>
      page.locator(selector).evaluateAll((elements) =>
        elements
          .map((element) => element.getBoundingClientRect())
          .filter((box) => box.width > 0 && box.height > 0)
          .map(({ left, right, top, bottom }) => ({ left, right, top, bottom }))
      );
    const labels = await boxes(".chart-label-rail__item");
    for (const metric of await boxes(".market-metric-card")) {
      for (const label of labels) {
        const overlaps =
          metric.left < label.right &&
          metric.right > label.left &&
          metric.top < label.bottom &&
          metric.bottom > label.top;
        expect(overlaps).toBe(false);
      }
    }
    await page.screenshot({
      path: `../test-results/range-card-${viewport.width}.png`
    });
  }
});
