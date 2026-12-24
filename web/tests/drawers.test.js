import test from "node:test";
import assert from "node:assert/strict";
import { HistoryDrawer, historyRow } from "../src/history-drawer.js";
import { PlansDrawer, planRowsFromState } from "../src/plans-drawer.js";
import { MonitoringStore, PLAN_KEYS } from "../src/monitoring-store.js";

test("history pagination stays exhausted until filters change", async () => {
  const queries = [];
  const drawer = new HistoryDrawer(fakeElement("section"), {
    document: fakeDocument(),
    fetchPage: async (query) => {
      queries.push({ ...query });
      return { items: [closedTrade("trade-1")], nextCursor: null };
    }
  });
  await drawer.loadNext();
  assert.equal(await drawer.loadNext(), false);
  assert.equal(queries.length, 1);
  assert.equal(drawer.items.length, 1);
  drawer.setFilter("plan", "ICT");
  assert.equal(await drawer.loadNext(), true);
  assert.deepEqual(queries[1], { plan: "ICT" });
});

test("plans drawer opens and closes without resetting chart state", () => {
  let chartReset = 0;
  const root = fakeElement("section");
  const drawer = new PlansDrawer(root, {
    document: fakeDocument(),
    onChartReset: () => (chartReset += 1)
  });

  drawer.open();
  drawer.close();

  assert.equal(drawer.isOpen, false);
  assert.equal(chartReset, 0);
  assert.equal(root.dataset.open, "false");
});

test("plan rows expose six default visibility checkboxes from local store only", () => {
  const storage = memoryStorage();
  const store = new MonitoringStore({ storage });
  const root = fakeElement("section");
  const drawer = new PlansDrawer(root, {
    document: fakeDocument(),
    store,
    onVisibilityChange: (plan, visible) => store.setVisibility(plan, visible)
  });

  drawer.render({ recommendations: [], virtualTrades: [], summaries: [], health: new Map() });
  const checkboxes = root.queryAll((node) => node.tagName === "input");

  assert.deepEqual(checkboxes.map((checkbox) => checkbox.dataset.plan), PLAN_KEYS);
  assert(checkboxes.every((checkbox) => checkbox.checked === true));
  checkboxes[0].checked = false;
  checkboxes[0].dispatch("change");
  assert.equal(store.isVisible("ICT"), false);
  assert.equal(storage.fetchCalls, 0);
});

test("plan rows group backend fields and support selection and cross-timeframe navigation", async () => {
  const calls = [];
  const drawer = new PlansDrawer(fakeElement("section"), {
    document: fakeDocument(),
    currentTimeframe: () => "1m",
    onSelect: (id) => calls.push(["select", id]),
    onNavigateTimeframe: async (timeframe) => calls.push(["navigate", timeframe])
  });
  drawer.render({
    recommendations: [recommendation("signal-1", "ICT", "5m")],
    virtualTrades: [trade("trade-1", "SMC", "1m")],
    summaries: [{ plan: "ICT", timeframe: "5m", readiness: "READY" }],
    health: new Map([["XAUUSD", "LIVE"]])
  });

  const rows = planRowsFromState({
    recommendations: [recommendation("signal-1", "ICT", "5m")],
    virtualTrades: [trade("trade-1", "SMC", "1m")],
    summaries: [{ plan: "ICT", timeframe: "5m", readiness: "READY" }],
    health: new Map([["XAUUSD", "LIVE"]])
  });
  assert.deepEqual(rows.map((row) => row.plan), ["ICT", "SMC"]);
  assert.equal(rows[0].readiness, "READY");
  assert.equal(rows[1].trackingHealth, "LIVE");
  assert.equal(rows[0].entry, "4100-4110");
  assert.equal(rows[1].entry, "4120");
  assert.equal(rows[0].htf, "htf 5m counter");
  assert.equal(rows[1].htf, "htf 5m aligned");
  assert.equal(drawer.container.textContent.includes("htf 5m counter"), true);

  await drawer.selectRow(rows[0]);
  assert.deepEqual(calls, [["navigate", "5m"], ["select", "signal-1"]]);
});

test("plan drawer lazily expands evidence without changing row selection", () => {
  const root = fakeElement("section");
  const drawer = new PlansDrawer(root, { document: fakeDocument() });
  drawer.render({
    recommendations: [{ ...recommendation("signal-1", "ICT", "1m"), evidence: ["BOS", "FVG"] }],
    virtualTrades: [],
    summaries: [],
    health: new Map()
  });

  const button = root.query((node) => node.dataset.action === "toggle-evidence");
  button.dispatch("click");

  assert.equal(root.textContent.includes("BOS"), true);
  assert.equal(root.textContent.includes("FVG"), true);
});

test("history drawer filters, paginates, and renders terminal trade metrics", async () => {
  const queries = [];
  const root = fakeElement("section");
  const drawer = new HistoryDrawer(root, {
    document: fakeDocument(),
    fetchPage: async (query) => {
      queries.push({ ...query });
      return {
        items: [closedTrade("trade-1")],
        nextCursor: query.cursor ? null : 20
      };
    }
  });

  drawer.setFilter("plan", "ICT");
  drawer.setFilter("interval", "1m");
  await drawer.loadNext();
  await drawer.loadNext();

  assert.deepEqual(queries, [
    { plan: "ICT", interval: "1m" },
    { plan: "ICT", interval: "1m", cursor: 20 }
  ]);
  assert.equal(root.textContent.includes("OHLC_RECONCILED"), true);
  assert.equal(root.textContent.includes("AMBIGUOUS"), true);
  assert.equal(root.textContent.includes("PnL"), false);
  assert.equal(historyRow(closedTrade("trade-1")).r, "1.50R");
});

test("monitoring drawer renders live TP1 and runner events without waiting for dashboard reload", () => {
  const root = fakeElement("section");
  const drawer = new HistoryDrawer(root, {
    document: fakeDocument(),
    fetchPage: async () => ({ items: [], nextCursor: null })
  });
  drawer.open();
  drawer.setLiveEvents([
    {
      type: "virtual-trade-partial-target-filled",
      payload: { timeframe: "1m", plan: "ICT", tp1Price: "4121" }
    },
    {
      type: "virtual-trade-stop-moved",
      payload: { timeframe: "1m", plan: "ICT", activeStop: "4105" }
    }
  ]);

  assert.equal(root.textContent.includes("1m ict tp1 filled 4121"), true);
  assert.equal(root.textContent.includes("1m ict stop moved 4105"), true);
});

function recommendation(signalId, plan, timeframe) {
  return {
    signalId,
    symbol: "XAUUSD",
    plan,
    timeframe,
    readiness: "READY",
    setupState: "ACTIVE",
    direction: "BUY",
    entryLow: "4100.000000000000000000",
    entryHigh: "4110.000000000000000000",
    primaryTarget: "4140.000000000000000000",
    stopLoss: "4080.000000000000000000",
    signalTime: 1000,
    htfContext: {
      higherTimeframe: "5m",
      direction: "SELL",
      alignment: "COUNTER",
      source: "STRUCTURE"
    },
    evidence: ["backend evidence"]
  };
}

function trade(virtualTradeId, plan, timeframe) {
  return {
    virtualTradeId,
    symbol: "XAUUSD",
    plan,
    timeframe,
    tradeState: "OPEN",
    trackingHealth: "LIVE",
    direction: "SELL",
    actualEntryPrice: "4120.000000000000000000",
    primaryTarget: "4090.000000000000000000",
    activeStop: "4130.000000000000000000",
    entryR: "0.00",
    currentR: "0.40",
    signalTime: 2000,
    htfContext: {
      higherTimeframe: "5m",
      direction: "SELL",
      alignment: "ALIGNED",
      source: "STRUCTURE"
    }
  };
}

function closedTrade(id) {
  return {
    virtualTradeId: id,
    plan: "ICT",
    timeframe: "1m",
    direction: "BUY",
    actualEntryPrice: "4100",
    exitPrice: "4150",
    exitReason: "TARGET",
    grossR: "1.50",
    mfeR: "1.80",
    maeR: "0.20",
    durationMs: 120000,
    executionModel: "OHLC_CONSERVATIVE",
    reconciliationSource: "OHLC_RECONCILED",
    ambiguity: "AMBIGUOUS"
  };
}

function memoryStorage() {
  const values = new Map();
  return {
    fetchCalls: 0,
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value)
  };
}

function fakeDocument() {
  return {
    createElement: (tagName) => fakeElement(tagName)
  };
}

function fakeElement(tagName) {
  const element = {
    tagName,
    children: [],
    dataset: {},
    style: { setProperty() {} },
    className: "",
    checked: false,
    textContent: "",
    listeners: new Map(),
    append(...children) {
      this.children.push(...children);
      this.textContent += children.map((child) => child.textContent || "").join("");
    },
    replaceChildren(...children) {
      this.children = children;
      this.textContent = children.map((child) => child.textContent || "").join("");
    },
    addEventListener(name, handler) {
      this.listeners.set(name, handler);
    },
    dispatch(name) {
      return this.listeners.get(name)?.({ currentTarget: this });
    },
    setAttribute(name, value) {
      this[name] = value;
    },
    query(predicate) {
      return this.queryAll(predicate)[0];
    },
    queryAll(predicate) {
      const matches = [];
      const visit = (node) => {
        if (predicate(node)) {
          matches.push(node);
        }
        for (const child of node.children || []) {
          visit(child);
        }
      };
      visit(this);
      return matches;
    }
  };
  return element;
}
