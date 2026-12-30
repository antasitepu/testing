const PLAN_LABELS = Object.freeze({
  ICT: "ict",
  SMC: "smc",
  RSI: "rsi",
  QUASIMODO: "qm",
  TREND_BREAKOUT: "trend",
  MEAN_REVERSION: "mean",
  SESSION_BREAKOUT: "orb",
  VOLATILITY_SQUEEZE: "squeeze"
});

export class ScalpingDashboardPanel {
  constructor(container, options = {}) {
    this.container = container;
    this.document = options.document ?? container.ownerDocument ?? globalThis.document;
    this.container.className = joinClass(this.container.className, "scalping-dashboard");
  }

  render(input) {
    const dashboard = input?.dashboard || input;
    const liveEvents = input?.dashboard ? input.liveEvents || [] : [];
    if (!dashboard) {
      this.container.replaceChildren();
      return;
    }
    const root = element(this.document, "section", "scalping-dashboard__body");
    root.append(renderHeader(this.document, dashboard));
    const dashboardWithLiveEvents = withLiveJournalEvents(dashboard, liveEvents);
    root.append(renderSection(this.document, "Report", reportRowsFromDashboard(dashboardWithLiveEvents)));
    root.append(renderSection(this.document, "Signal Debug", debugRowsFromDashboard(dashboardWithLiveEvents), 12));
    root.append(renderSection(this.document, "Journal", journalRowsFromDashboard(dashboardWithLiveEvents)));
    root.append(renderSection(this.document, "Audit", auditRowsFromDashboard(dashboard)));
    this.container.replaceChildren(root);
  }
}

function withLiveJournalEvents(dashboard, events) {
  if (events.length === 0) {
    return dashboard;
  }
  const live = events.map((event) => ({
    cursor: event.cursor,
    type: event.type,
    ...(event.payload || {})
  }));
  const seenCursors = new Set(live.map((event) => event.cursor).filter(Number.isInteger));
  const persisted = (dashboard.journal?.events || []).filter(
    (event) => !Number.isInteger(event.cursor) || !seenCursors.has(event.cursor)
  );
  return {
    ...dashboard,
    journal: {
      ...(dashboard.journal || {}),
      events: [...live, ...persisted]
    }
  };
}

export function reportRowsFromDashboard(dashboard) {
  return (dashboard?.report?.rows || []).map((row) => ({
    label: `${row.timeframe} ${planLabel(row.plan)} ${lower(row.tuningStatus)}`,
    detail: row.candidateLabel || row.parameterVersion || ""
  }));
}

export function journalRowsFromDashboard(dashboard) {
  return (dashboard?.journal?.events || []).map((event) => ({
    label: [
      event.timeframe,
      planLabel(event.plan),
      journalActionLabel(event),
      lower(event.direction),
      journalPriceLabel(event)
    ].filter(Boolean).join(" "),
    detail: [event.reason, event.currentR ? `${formatR(event.currentR)}` : ""].filter(Boolean).join(" ")
  }));
}

export function auditRowsFromDashboard(dashboard) {
  return (dashboard?.audit?.rows || []).map((row) => ({
    label: [
      row.timeframe,
      planLabel(row.plan),
      lower(row.status),
      `${row.closedTrades || 0} trades`,
      formatR(row.expectancyR)
    ].filter(Boolean).join(" "),
    detail: row.reason || ""
  }));
}

export function debugRowsFromDashboard(dashboard) {
  return [
    ...debugProfileRows(dashboard),
    ...debugRejectedRows(dashboard),
    ...debugJournalRows(dashboard)
  ].slice(0, 12);
}

function debugProfileRows(dashboard) {
  return (dashboard?.report?.rows || []).map((row) => ({
    label: [
      row.timeframe,
      planLabel(row.plan),
      lower(row.readiness || "UNKNOWN"),
      lower(row.setupState || "UNKNOWN"),
      lower(row.direction || "NONE")
    ].filter(Boolean).join(" "),
    detail: [
      row.candidateLabel || row.parameterVersion || "",
      lower(row.tradeState || ""),
      lower(row.trackingHealth || "")
    ].filter(Boolean).join(" ")
  }));
}

function debugJournalRows(dashboard) {
  return (dashboard?.journal?.events || [])
    .filter((event) => event.reason || event.action || event.label)
    .map((event) => ({
      label: [
        event.timeframe,
        planLabel(event.plan),
        journalActionLabel(event),
        lower(event.direction)
      ].filter(Boolean).join(" "),
      detail: [event.reason || "", event.currentR ? `${formatR(event.currentR)}` : ""]
        .filter(Boolean)
        .join(" ")
    }));
}

function debugRejectedRows(dashboard) {
  return (dashboard?.debug?.rejectedCandidates || []).map((candidate) => ({
    label: [
      candidate.timeframe,
      planLabel(candidate.plan),
      "rejected"
    ].filter(Boolean).join(" "),
    detail: [
      candidate.reason || "",
      candidate.payload?.gate ? `gate ${candidate.payload.gate}` : ""
    ].filter(Boolean).join(" ")
  }));
}

function renderHeader(documentRef, dashboard) {
  const header = element(documentRef, "header", "scalping-dashboard__header");
  const title = element(documentRef, "strong", "scalping-dashboard__title", "Scalping");
  const report = dashboard.report || {};
  const summary = element(documentRef, "span", "scalping-dashboard__summary", [
    `${report.lockedProfiles || 0}/${report.totalProfiles || 0} locked`,
    `${report.activeOverlayCount || 0} active`,
    `${report.openTradeCount || 0} open`
  ].join(" "));
  header.append(title, summary);
  return header;
}

function renderSection(documentRef, title, rows, limit = 8) {
  const section = element(documentRef, "section", "scalping-dashboard__section");
  section.append(element(documentRef, "h3", "scalping-dashboard__section-title", title));
  if (rows.length === 0) {
    section.append(element(documentRef, "p", "scalping-dashboard__empty", "none"));
    return section;
  }
  for (const row of rows.slice(0, limit)) {
    const item = element(documentRef, "div", "scalping-dashboard__row");
    item.append(
      element(documentRef, "span", "scalping-dashboard__row-label", row.label),
      element(documentRef, "span", "scalping-dashboard__row-detail", row.detail || "")
    );
    section.append(item);
  }
  return section;
}

function journalActionLabel(event) {
  const action = lower(event.action);
  const eventType = lower(event.eventType || event.type).replaceAll("-", " ");
  if (eventType === "virtual trade partial target filled") {
    return "tp1 filled";
  }
  if (eventType === "virtual trade stop moved") {
    return "stop moved";
  }
  if (eventType === "virtual trade target moved") {
    return "target moved";
  }
  if (eventType === "virtual trade closed") {
    return lower(event.exitReason) === "target" ? "target exit" : "exit";
  }
  if (action === "entered") {
    return "entered";
  }
  if (action === "move_stop") {
    return "move sl";
  }
  if (action === "move_target") {
    return "move tp";
  }
  return lower(event.label || event.action);
}

function journalPriceLabel(event) {
  if (event.eventType === "VIRTUAL_TRADE_PARTIAL_TARGET_FILLED" || event.type === "virtual-trade-partial-target-filled") {
    return event.tp1Price || event.price || "";
  }
  if (event.eventType === "VIRTUAL_TRADE_STOP_MOVED" || event.type === "virtual-trade-stop-moved") {
    return event.activeStop || event.price || "";
  }
  if (event.eventType === "VIRTUAL_TRADE_TARGET_MOVED" || event.type === "virtual-trade-target-moved") {
    const low = event.tp2Zone?.low;
    const high = event.tp2Zone?.high;
    return low && high ? (low === high ? String(low) : `${low}-${high}`) : event.price || "";
  }
  if (event.eventType === "VIRTUAL_TRADE_CLOSED" || event.type === "virtual-trade-closed") {
    return event.exitPrice || event.price || "";
  }
  return event.price || "";
}

function planLabel(plan) {
  return PLAN_LABELS[plan] || lower(plan);
}

function lower(value) {
  return value === undefined || value === null ? "" : String(value).toLowerCase().replaceAll("_", " ");
}

function formatR(value) {
  const numeric = Number(value);
  return Number.isFinite(numeric) ? `${numeric.toFixed(2)}R` : "";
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
