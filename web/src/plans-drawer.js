import { PLAN_COLORS } from "./plan-overlay-projection.js";
import { PLAN_KEYS } from "./monitoring-store.js";
import { formatPrice, formatPriceRange } from "./display-format.js";

export class PlansDrawer {
  constructor(container, options = {}) {
    this.container = container;
    this.document = options.document ?? container.ownerDocument ?? globalThis.document;
    this.store = options.store;
    this.currentTimeframe = options.currentTimeframe ?? (() => null);
    this.onVisibilityChange = options.onVisibilityChange ?? (() => {});
    this.onNavigateTimeframe = options.onNavigateTimeframe ?? (() => {});
    this.onSelect = options.onSelect ?? (() => {});
    this.expandedEvidence = new Set();
    this.isOpen = false;
    this.container.className = joinClass(this.container.className, "side-drawer side-drawer--plans");
    this.container.dataset.open = "false";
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

  render(state) {
    this.lastState = state;
    const root = element(this.document, "div", "side-drawer__body");
    root.append(this.renderVisibility());
    for (const row of planRowsFromState(state)) {
      root.append(this.renderRow(row));
    }
    this.container.replaceChildren(root);
  }

  renderVisibility() {
    const group = element(this.document, "div", "plans-visibility");
    for (const plan of PLAN_KEYS) {
      const label = element(this.document, "label", "plans-visibility__item");
      const checkbox = element(this.document, "input");
      checkbox.type = "checkbox";
      checkbox.checked = this.store?.isVisible ? this.store.isVisible(plan) : true;
      checkbox.dataset.plan = plan;
      checkbox.addEventListener("change", () => {
        this.onVisibilityChange(plan, checkbox.checked);
      });
      const name = element(this.document, "span", "plans-visibility__name", plan);
      name.style?.setProperty?.("--plan-color", PLAN_COLORS[plan]);
      label.append(checkbox, name);
      group.append(label);
    }
    return group;
  }

  renderRow(row) {
    const wrapper = element(this.document, "article", "plan-row");
    wrapper.dataset.rowId = row.id;
    wrapper.dataset.plan = row.plan;
    wrapper.style?.setProperty?.("--plan-color", PLAN_COLORS[row.plan]);

    const button = element(this.document, "button", "plan-row__main", [
      row.plan,
      row.timeframe,
      row.direction,
      row.readiness,
      row.setupState,
      row.tradeState,
      row.trackingHealth,
      row.entry,
      row.tp,
      row.activeSl,
      row.currentR,
      row.htf,
      row.signalTime
    ].filter(Boolean).join(" "));
    button.dataset.action = "select-row";
    button.addEventListener("click", () => this.selectRow(row));
    wrapper.append(button);

    if (row.evidence.length > 0) {
      const evidenceButton = element(this.document, "button", "plan-row__evidence-toggle", "Evidence");
      evidenceButton.dataset.action = "toggle-evidence";
      evidenceButton.addEventListener("click", () => {
        if (this.expandedEvidence.has(row.id)) {
          this.expandedEvidence.delete(row.id);
        } else {
          this.expandedEvidence.add(row.id);
        }
        this.render(this.lastState);
      });
      wrapper.append(evidenceButton);
      if (this.expandedEvidence.has(row.id)) {
        wrapper.append(element(this.document, "div", "plan-row__evidence", row.evidence.join(" ")));
      }
    }
    return wrapper;
  }

  async selectRow(row) {
    if (row.timeframe && row.timeframe !== this.currentTimeframe()) {
      await this.onNavigateTimeframe(row.timeframe);
    }
    this.onSelect(row.id);
  }
}

export function planRowsFromState(state) {
  const summaries = state.summaries || [];
  const health = state.health instanceof Map ? state.health : new Map(Object.entries(state.health || {}));
  return [
    ...(state.recommendations || []).map((signal) => {
      const summary = summaries.find((item) => item.plan === signal.plan && item.timeframe === signal.timeframe) || {};
      return {
        id: signal.signalId,
        type: "recommendation",
        plan: signal.plan,
        timeframe: signal.timeframe,
        readiness: signal.readiness || summary.readiness || "UNKNOWN",
        setupState: signal.setupState || summary.setupState || "ACTIVE",
        tradeState: signal.tradeState || "",
        trackingHealth: signal.trackingHealth || health.get(signal.symbol) || "",
        direction: signal.direction || "",
        entry: formatEntry(signal),
        tp: formatPrice(signal.primaryTarget),
        activeSl: formatPrice(signal.activeStop || signal.stopLoss),
        entryR: signal.entryR || "",
        currentR: signal.currentR || "",
        htf: formatHtfContext(signal.htfContext),
        signalTime: formatTime(signal.signalTime),
        evidence: signal.evidence || []
      };
    }),
    ...(state.virtualTrades || []).map((trade) => ({
      id: trade.virtualTradeId,
      type: "virtual-trade",
      plan: trade.plan,
      timeframe: trade.timeframe,
      readiness: trade.readiness || "",
      setupState: trade.setupState || "",
      tradeState: trade.tradeState || "",
      trackingHealth: trade.trackingHealth || health.get(trade.symbol) || "",
      direction: trade.direction || "",
      entry: formatPrice(trade.actualEntryPrice),
      tp: formatPrice(trade.primaryTarget),
      activeSl: formatPrice(trade.activeStop),
      entryR: trade.entryR || "",
      currentR: trade.currentR || trade.grossR || "",
      htf: formatHtfContext(trade.htfContext),
      signalTime: formatTime(trade.signalTime || trade.actualEntryTime),
      evidence: trade.evidence || []
    }))
  ];
}

function formatEntry(signal) {
  if (signal.entryLow && signal.entryHigh && signal.entryLow !== signal.entryHigh) {
    return formatPriceRange(signal.entryLow, signal.entryHigh);
  }
  return formatPrice(signal.projectedEntry || signal.entryLow);
}

function formatTime(value) {
  return value === undefined || value === null || value === "" ? "" : String(value);
}

function formatHtfContext(context) {
  if (!context || typeof context !== "object") {
    return "";
  }
  const timeframe = context.higherTimeframe || context.higher_timeframe || "";
  const alignment = String(context.alignment || "").toLowerCase();
  if (!timeframe || !alignment) {
    return "";
  }
  return `htf ${timeframe} ${alignment.replaceAll("_", " ")}`;
}

function element(documentRef, tagName, className = "", text = "") {
  const node = documentRef.createElement(tagName);
  node.className = className;
  if (Array.isArray(text)) {
    node.textContent = text.join(" ");
  } else {
    node.textContent = text;
  }
  return node;
}

function joinClass(current, next) {
  return [current, next].filter(Boolean).join(" ");
}
