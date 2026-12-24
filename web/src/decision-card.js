import { formatPrice, formatPriceRange } from "./display-format.js";
import { buildPlanOverlays } from "./plan-overlay-projection.js";

export class DecisionCard {
  constructor(root, { document = root.ownerDocument } = {}) {
    this.root = root;
    this.document = document;
    this.root.className = "decision-card";
    this.root.setAttribute("aria-label", "Trading decision");
  }

  render({ timeframe = "", overlays = null, recommendations = [], virtualTrades = [], visibility = {} }) {
    const rows = decisionRowsFromState({ timeframe, overlays, recommendations, virtualTrades, visibility });
    this.root.replaceChildren();
    const header = this.document.createElement("div");
    header.className = "decision-card__header";
    header.append(cell(this.document, "Decision"));
    this.root.append(header);
    for (const row of rows) {
      const item = this.document.createElement("div");
      item.className = "decision-card__row";
      item.dataset.action = row.action;
      item.append(cell(this.document, row.label), decisionDetail(this.document, row));
      this.root.append(item);
    }
  }
}

export function decisionRowsFromState({ timeframe = "", overlays = null, recommendations = [], virtualTrades = [], visibility = {} }) {
  const activeOverlays = Array.isArray(overlays)
    ? overlays
    : buildPlanOverlays({ recommendations, virtualTrades, visibility });
  const rows = activeOverlays
    .filter((overlay) => overlay.timeframe === timeframe)
    .map(overlayRow);
  return rows.length > 0 ? rows : [waitRow()];
}

function overlayRow(overlay) {
  const levelParts = runnerDetailParts(overlay) || compact([
      prefix("entry", formatOverlayLevel(overlay, "entry")),
      prefix("tp", formatOverlayLevel(overlay, "target")),
      prefix("sl", formatOverlayLevel(overlay, "stop"))
    ]);
  const action = overlay.action || (overlay.type === "recommendation" ? "ENTRY" : "MANAGE");
  return {
    id: overlay.entityId || overlay.id,
    action,
    label: overlay.label,
    levelParts,
    levels: levelParts.join(" "),
    urgency: action === "EMERGENCY_EXIT" || action === "SUGGEST_CLOSE"
      ? "EXIT"
      : action === "ENTRY"
        ? "ACTION"
        : "MANAGE"
  };
}

function runnerDetailParts(overlay) {
  const trade = overlay.type === "virtual-trade" ? overlay.raw : null;
  if (!trade || trade.positionStage === undefined) {
    return null;
  }
  return compact([
    prefix("runner", fractionPercent(trade.remainingFraction)),
    prefix("realized", rText(trade.realizedR)),
    prefix("health", lowerText(trade.tradeHealth)),
    prefix("active sl", formatPrice(trade.activeStop)),
    prefix("tp2", formatOverlayLevel(overlay, "tp2"))
  ]);
}

function fractionPercent(value) {
  const fraction = Number(value);
  return Number.isFinite(fraction) ? `${Number((fraction * 100).toFixed(4))}%` : "";
}

function rText(value) {
  return value === undefined || value === null || value === "" ? "" : `${value}R`;
}

function lowerText(value) {
  return value === undefined || value === null ? "" : String(value).toLowerCase().replaceAll("_", " ");
}

function waitRow() {
  return {
    id: "wait",
    action: "WAIT",
    label: "wait",
    levels: "no active setup",
    urgency: "PASSIVE"
  };
}

function formatOverlayLevel(overlay, kind) {
  const level = overlay.levels?.find((item) => item.kind === kind);
  if (!level) {
    return "";
  }
  if (level.low !== undefined || level.high !== undefined) {
    return formatPriceRange(level.low, level.high ?? level.low);
  }
  return formatPrice(level.prices?.[0]);
}

function prefix(name, value) {
  return value ? `${name} ${value}` : "";
}

function compact(values) {
  return values.filter(Boolean);
}

function decisionDetail(document, row) {
  const element = document.createElement("span");
  const parts = decisionDetailParts(row);
  if (parts.length <= 1) {
    element.textContent = parts[0] || "";
    return element;
  }
  element.className = "decision-card__levels";
  for (const part of parts) {
    const level = document.createElement("span");
    level.className = "decision-card__level";
    level.textContent = part;
    element.append(level);
  }
  return element;
}

function decisionDetailParts(row) {
  const levels = row.levelParts?.length ? row.levelParts : compact([row.levels]);
  if (row.action === "ENTRY" || row.action === "MANAGE" || row.action === "WAIT") {
    return levels;
  }
  return compact([row.action.toLowerCase().replaceAll("_", " "), ...levels]);
}

function cell(document, text) {
  const element = document.createElement("span");
  element.textContent = text;
  return element;
}
