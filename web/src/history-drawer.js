import { formatPrice } from "./display-format.js";
import { ScalpingDashboardPanel } from "./scalping-dashboard.js";

export class HistoryDrawer {
  constructor(container, options = {}) {
    this.container = container;
    this.document = options.document ?? container.ownerDocument ?? globalThis.document;
    this.fetchPage = options.fetchPage;
    this.onReplay = options.onReplay ?? (() => {});
    this.onCaptureSnapshot = options.onCaptureSnapshot ?? (() => {});
    this.onError = options.onError ?? (() => {});
    this.onLoadMoreSnapshots = options.onLoadMoreSnapshots ?? (() => {});
    this.filters = {};
    this.items = [];
    this.dashboard = null;
    this.liveEvents = [];
    this.auditComparison = null;
    this.auditSnapshots = [];
    this.hasMoreAuditSnapshots = false;
    this.nextCursor = null;
    this.loading = false;
    this.exhausted = false;
    this.isOpen = false;
    this.container.className = joinClass(this.container.className, "side-drawer side-drawer--history");
    this.container.dataset.open = "false";
  }

  setDashboard(dashboard) {
    this.dashboard = dashboard;
    if (this.isOpen) {
      this.render();
    }
  }

  setLiveEvents(events) {
    this.liveEvents = [...events];
    if (this.isOpen) {
      this.render();
    }
  }

  setAuditSnapshots(snapshots) {
    this.auditSnapshots = [...snapshots];
    if (this.isOpen) {
      this.render();
    }
  }

  setAuditComparison(comparison) {
    this.auditComparison = comparison;
    if (this.isOpen) {
      this.render();
    }
  }

  setAuditSnapshotPaging(hasMore) {
    this.hasMoreAuditSnapshots = Boolean(hasMore);
    if (this.isOpen) {
      this.render();
    }
  }

  open() {
    this.isOpen = true;
    this.container.dataset.open = "true";
  }

  close() {
    this.isOpen = false;
    this.container.dataset.open = "false";
  }

  toggle() {
    if (this.isOpen) {
      this.close();
    } else {
      this.open();
    }
  }

  setFilter(key, value) {
    if (value === undefined || value === null || value === "") {
      delete this.filters[key];
    } else {
      this.filters[key] = value;
    }
    this.items = [];
    this.nextCursor = null;
    this.exhausted = false;
  }

  async loadNext() {
    if (this.loading || this.exhausted) {
      return false;
    }
    this.loading = true;
    try {
      const query = { ...this.filters };
      if (this.nextCursor !== null) {
        query.cursor = this.nextCursor;
      }
      const page = await this.fetchPage(query);
      this.items = [...this.items, ...page.items];
      this.nextCursor = page.nextCursor;
      this.exhausted = page.nextCursor === null;
      this.render();
      return true;
    } finally {
      this.loading = false;
    }
  }

  render() {
    const root = element(this.document, "div", "side-drawer__body");
    if (this.dashboard || this.liveEvents.length > 0) {
      const dashboardRoot = element(this.document, "section", "history-drawer__dashboard");
      new ScalpingDashboardPanel(dashboardRoot, {
        document: this.document,
        onCaptureSnapshot: this.onCaptureSnapshot,
        onError: this.onError,
        onLoadMoreSnapshots: this.onLoadMoreSnapshots
      }).render({
        dashboard: this.dashboard || emptyDashboard(),
        liveEvents: this.liveEvents,
        comparison: this.auditComparison,
        hasMoreSnapshots: this.hasMoreAuditSnapshots,
        snapshots: this.auditSnapshots
      });
      root.append(dashboardRoot);
    }
    for (const item of this.items) {
      const row = historyRow(item);
      const wrapper = element(this.document, "article", "history-row");
      const replayButton = element(this.document, "button", "history-row__replay", [
        row.plan,
        row.timeframe,
        row.direction,
        row.entry,
        row.exit,
        row.reason,
        row.r,
        row.mfe,
        row.mae,
        row.duration,
        row.executionModel,
        row.reconciliation,
        row.ambiguity,
        row.nominalPnl
      ].filter(Boolean).join(" "));
      replayButton.dataset.action = "replay-trade";
      replayButton.addEventListener("click", () => this.onReplay(item));
      wrapper.append(replayButton);
      root.append(wrapper);
    }
    this.container.replaceChildren(root);
  }
}

function emptyDashboard() {
  return {
    report: { rows: [] },
    journal: { events: [] },
    debug: { rejectedCandidates: [] },
    audit: { rows: [] }
  };
}

export function historyRow(trade) {
  return {
    id: trade.virtualTradeId,
    plan: trade.plan || "",
    timeframe: trade.timeframe || "",
    direction: trade.direction || "",
    entry: prefix("ENTRY", formatPrice(trade.actualEntryPrice)),
    exit: prefix("EXIT", formatPrice(trade.exitPrice)),
    reason: trade.exitReason || "",
    r: formatR(trade.grossR),
    mfe: prefix("MFE", formatR(trade.mfeR)),
    mae: prefix("MAE", formatR(trade.maeR)),
    duration: formatDuration(trade.durationMs),
    executionModel: trade.executionModel || "",
    reconciliation: trade.reconciliationSource || "",
    ambiguity: trade.ambiguity || "",
    nominalPnl: trade.nominalPnl === undefined || trade.nominalPnl === null ? "" : `PnL ${trade.nominalPnl}`
  };
}

function prefix(name, value) {
  return value === undefined || value === null || value === "" ? "" : `${name} ${value}`;
}

function formatR(value) {
  return value === undefined || value === null || value === "" ? "" : `${Number(value).toFixed(2)}R`;
}

function formatDuration(value) {
  const durationMs = Number(value);
  if (!Number.isFinite(durationMs)) {
    return "";
  }
  const seconds = Math.round(durationMs / 1000);
  if (seconds < 60) {
    return `${seconds}s`;
  }
  const minutes = Math.floor(seconds / 60);
  const remainder = seconds % 60;
  return remainder === 0 ? `${minutes}m` : `${minutes}m ${remainder}s`;
}

function element(documentRef, tagName, className = "", text = "") {
  const node = documentRef.createElement(tagName);
  node.className = className;
  node.textContent = Array.isArray(text) ? text.join(" ") : text;
  return node;
}

function joinClass(current, next) {
  return [current, next].filter(Boolean).join(" ");
}
