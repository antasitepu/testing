import {
  buildPlanOverlays,
  isActiveOverlayItem,
  overlaySummaryLabel,
  PLAN_LABELS,
  planShortLabel
} from "./plan-overlay-projection.js";

export { isActiveOverlayItem, overlaySummaryLabel, PLAN_LABELS, planShortLabel };

export class TimeframeOverlayCard {
  constructor(root, { onNavigate, document = root.ownerDocument } = {}) {
    this.root = root;
    this.document = document;
    this.onNavigate = onNavigate || (() => {});
    this.root.className = "timeframe-overlays";
    this.root.setAttribute("aria-label", "Active overlays by timeframe");
  }

  render({ timeframes = [], overlays = null, recommendations = [], virtualTrades = [], visibility = {}, currentTimeframe = "" }) {
    const rows = activeOverlayRows({ timeframes, overlays, recommendations, virtualTrades, visibility });
    this.root.replaceChildren();
    const header = this.document.createElement("div");
    header.className = "timeframe-overlays__header";
    header.append(cell(this.document, "TF"), cell(this.document, "Overlay"));
    this.root.append(header);
    for (const row of rows) {
      const button = this.document.createElement("button");
      button.type = "button";
      button.className = "timeframe-overlays__row";
      button.dataset.timeframe = row.timeframe;
      button.dataset.active = row.timeframe === currentTimeframe ? "true" : "false";
      button.append(cell(this.document, row.timeframe), cell(this.document, row.label));
      button.addEventListener("click", () => this.onNavigate(row.timeframe));
      this.root.append(button);
    }
  }
}

export function activeOverlayRows({ timeframes = [], overlays = null, recommendations = [], virtualTrades = [], visibility = {} }) {
  const grouped = new Map(timeframes.map((timeframe) => [timeframe, []]));
  const activeOverlays = Array.isArray(overlays)
    ? overlays
    : buildPlanOverlays({ recommendations, virtualTrades, visibility });
  for (const item of activeOverlays) {
    const timeframe = item.timeframe;
    if (!grouped.has(timeframe)) {
      grouped.set(timeframe, []);
    }
    const label = item.label || overlaySummaryLabel(item.plan, item.direction);
    const labels = grouped.get(timeframe);
    if (!labels.includes(label)) {
      labels.push(label);
    }
  }
  return [...grouped.entries()].map(([timeframe, labels]) => ({
    timeframe,
    label: labels.length > 0 ? labels.join(", ") : "-"
  }));
}

function cell(document, text) {
  const element = document.createElement("span");
  element.textContent = text;
  return element;
}
