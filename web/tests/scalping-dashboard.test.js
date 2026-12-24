import test from "node:test";
import assert from "node:assert/strict";
import {
  ScalpingDashboardPanel,
  auditRowsFromDashboard,
  debugRowsFromDashboard,
  journalRowsFromDashboard,
  reportRowsFromDashboard
} from "../src/scalping-dashboard.js";

test("scalping dashboard maps report, journal, and audit rows", () => {
  const dashboard = fixtureDashboard();

  assert.deepEqual(reportRowsFromDashboard(dashboard).map((row) => row.label), [
    "1m rsi locked",
    "5m mean locked"
  ]);
  assert.deepEqual(journalRowsFromDashboard(dashboard).map((row) => row.label), [
    "1m rsi entered buy 4105"
  ]);
  assert.deepEqual(auditRowsFromDashboard(dashboard).map((row) => row.label), [
    "1m rsi watch 1 trades 1.20R"
  ]);
  assert.deepEqual(debugRowsFromDashboard(dashboard).map((row) => row.label), [
    "1m rsi ready entry available buy",
    "5m mean not ready no setup none",
    "1m smc rejected",
    "1m rsi entered buy"
  ]);
  assert.equal(
    debugRowsFromDashboard(dashboard)[2].detail,
    "missing displacement after sweep gate displacement"
  );
  assert.equal(debugRowsFromDashboard(dashboard)[3].detail, "entry confirmed");
});

test("monitoring journal labels TP1 fill and subsequent runner management events", () => {
  const rows = journalRowsFromDashboard({
    journal: {
      events: [
        { eventType: "VIRTUAL_TRADE_PARTIAL_TARGET_FILLED", timeframe: "1m", plan: "ICT", tp1Price: "4121" },
        { eventType: "VIRTUAL_TRADE_STOP_MOVED", timeframe: "1m", plan: "ICT", activeStop: "4105" },
        { eventType: "VIRTUAL_TRADE_TARGET_MOVED", timeframe: "1m", plan: "ICT", tp2Zone: { low: "4150", high: "4152" } },
        { eventType: "VIRTUAL_TRADE_CLOSED", timeframe: "1m", plan: "ICT", exitReason: "TARGET", exitPrice: "4150" }
      ]
    }
  });

  assert.deepEqual(rows.map((row) => row.label), [
    "1m ict tp1 filled 4121",
    "1m ict stop moved 4105",
    "1m ict target moved 4150-4152",
    "1m ict target exit 4150"
  ]);
});

test("scalping dashboard renders compact monitoring sections", () => {
  const root = fakeElement("section");
  const panel = new ScalpingDashboardPanel(root, { document: fakeDocument() });

  panel.render(fixtureDashboard());

  assert.equal(root.textContent.includes("Scalping"), true);
  assert.equal(root.textContent.includes("18/18 locked"), true);
  assert.equal(root.textContent.includes("1m rsi locked"), true);
  assert.equal(root.textContent.includes("Signal Debug"), true);
  assert.equal(root.textContent.includes("1m rsi ready entry available buy"), true);
  assert.equal(root.textContent.includes("5m mean not ready no setup none"), true);
  assert.equal(root.textContent.includes("1m smc rejected"), true);
  assert.equal(root.textContent.includes("missing displacement after sweep"), true);
  assert.equal(root.textContent.includes("entry confirmed"), true);
  assert.equal(root.textContent.includes("1m rsi entered buy 4105"), true);
  assert.equal(root.textContent.includes("1m rsi watch 1 trades 1.20R"), true);
});

test("scalping dashboard renders snapshot capture control and persisted snapshots", () => {
  const calls = [];
  const root = fakeElement("section");
  const panel = new ScalpingDashboardPanel(root, {
    document: fakeDocument(),
    onCaptureSnapshot: () => calls.push("capture"),
    onLoadMoreSnapshots: () => calls.push("more")
  });

  panel.render({
    dashboard: fixtureDashboard(),
    comparison: {
      rows: [
        {
          timeframe: "1m",
          plan: "RSI",
          status: "OK",
          previousStatus: "WATCH",
          statusChanged: true,
          closedTradesDelta: 4,
          expectancyRDelta: 0.41,
          netRDelta: 4.5
        }
      ]
    },
    hasMoreSnapshots: true,
    snapshots: Array.from({ length: 9 }, (_, index) => ({
      snapshotId: `snapshot-${index + 1}`,
      createdAtMs: 1_782_360_000_000 + index * 60_000,
      report: { lockedProfiles: index === 8 ? 9 : 18, totalProfiles: 18 },
      audit: { rows: [{ status: "LOW_PERFORMER" }, { status: "WATCH" }] }
    }))
  });
  const button = root.query((node) => node.dataset.action === "capture-scalping-snapshot");
  button.dispatch("click");
  const more = root.query((node) => node.dataset.action === "load-more-scalping-snapshots");
  more.dispatch("click");

  assert.deepEqual(calls, ["capture", "more"]);
  assert.equal(root.textContent.includes("Snapshots"), true);
  assert.equal(root.textContent.includes("Delta"), true);
  assert.equal(root.textContent.includes("1m rsi ok from watch +4 trades +0.41R"), true);
  assert.equal(root.textContent.includes("18/18 locked"), true);
  assert.equal(root.textContent.includes("9/18 locked"), true);
  assert.equal(root.textContent.includes("1 low"), true);
});

test("scalping dashboard reports rejected actions without changing controls", async () => {
  const failures = [];
  const root = fakeElement("section");
  const panel = new ScalpingDashboardPanel(root, {
    document: fakeDocument(),
    onCaptureSnapshot: () => Promise.reject(new Error("capture failed")),
    onLoadMoreSnapshots: () => Promise.reject(new Error("load more failed")),
    onError: (scope, error) => failures.push([scope, error.message])
  });

  panel.render({
    dashboard: fixtureDashboard(),
    hasMoreSnapshots: true,
    snapshots: []
  });
  root
    .query((node) => node.dataset.action === "capture-scalping-snapshot")
    .dispatch("click");
  root
    .query((node) => node.dataset.action === "load-more-scalping-snapshots")
    .dispatch("click");
  await new Promise((resolve) => setTimeout(resolve, 0));

  assert.deepEqual(failures, [
    ["scalping-audit-snapshot", "capture failed"],
    ["scalping-audit-snapshots", "load more failed"]
  ]);
});

function fixtureDashboard() {
  return {
    mode: "SCALPING",
    timeframes: ["1m", "5m", "15m"],
    report: {
      totalProfiles: 18,
      lockedProfiles: 18,
      baselineProfiles: 0,
      activeOverlayCount: 2,
      openTradeCount: 1,
      rows: [
        {
          timeframe: "1m",
          plan: "RSI",
          tuningStatus: "LOCKED",
          candidateLabel: "rsi-os35-ob65-divfalse-rr1.5-atr0.2",
          readiness: "READY",
          setupState: "ENTRY_AVAILABLE",
          tradeState: "NOT_ENTERED",
          direction: "BUY"
        },
        {
          timeframe: "5m",
          plan: "MEAN_REVERSION",
          tuningStatus: "LOCKED",
          candidateLabel: "mean-z1.5-adx20-bw0.05-rr0.8-atr0.05",
          readiness: "NOT_READY",
          setupState: "NO_SETUP",
          tradeState: "IDLE",
          direction: "NONE"
        }
      ]
    },
    journal: {
      latestCursor: 10,
      events: [
        {
          eventType: "virtual-trade-opened",
          action: "ENTERED",
          timeframe: "1m",
          plan: "RSI",
          direction: "BUY",
          price: "4105",
          reason: "entry confirmed"
        }
      ]
    },
    debug: {
      rejectedCandidates: [
        {
          candidateId: "018f1d4f-8400-7ad1-99f4-bfd7d8b6e015",
          timeframe: "1m",
          plan: "SMC",
          reason: "missing displacement after sweep",
          evaluatedAt: 1_782_291_300_000,
          payload: { gate: "displacement" }
        }
      ]
    },
    audit: {
      rows: [
        {
          timeframe: "1m",
          plan: "RSI",
          status: "WATCH",
          closedTrades: 1,
          expectancyR: 1.2
        }
      ]
    }
  };
}

function fakeDocument() {
  return {
    createElement: (tagName) => fakeElement(tagName)
  };
}

function fakeElement(tagName) {
  return {
    tagName,
    children: [],
    className: "",
    dataset: {},
    textContent: "",
    append(...children) {
      this.children.push(...children);
      this.textContent += children.map((child) => child.textContent || "").join("");
    },
    replaceChildren(...children) {
      this.children = children;
      this.textContent = children.map((child) => child.textContent || "").join("");
    },
    setAttribute(name, value) {
      this[name] = value;
    },
    addEventListener(name, handler) {
      this.listeners ??= new Map();
      this.listeners.set(name, handler);
    },
    dispatch(name) {
      return this.listeners?.get(name)?.({ currentTarget: this });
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
}
