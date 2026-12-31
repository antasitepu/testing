export class MarketMetricsCards {
  constructor(root, { document = root.ownerDocument } = {}) {
    this.root = root;
    this.document = document;
    this.lastRenderSignature = null;
    this.root.className = "market-metrics";
    this.root.setAttribute("aria-label", "Market bias");
  }

  render({ bias = null } = {}) {
    const signature = JSON.stringify(bias);
    if (signature === this.lastRenderSignature) {
      return;
    }
    this.lastRenderSignature = signature;
    const models = bias?.models && typeof bias.models === "object" ? bias.models : null;
    const v1 = models?.v1 ?? null;
    const v2 = models?.v2 ?? bias;
    this.root.replaceChildren(
      metricCard(this.document, "Bias V1", biasHeadline(v1), biasRows(v1)),
      metricCard(this.document, "Bias V2", biasHeadline(v2), biasRows(v2))
    );
  }
}

export function biasHeadline(bias) {
  if (!bias || !bias.direction) {
    return "-";
  }
  const score = numberValue(bias.score);
  if (score === null) {
    return String(bias.direction);
  }
  const rounded = Math.round(score);
  return `${bias.direction} ${rounded > 0 ? "+" : ""}${rounded}`;
}

export function biasRows(bias) {
  const confidence = numberValue(bias?.confidence);
  const rows = [
    {
      label: "Conf",
      value: confidence === null ? "-" : `${Math.round(confidence)}%`
    }
  ];
  for (const item of Array.isArray(bias?.timeframes) ? bias.timeframes : []) {
    const score = numberValue(item.score);
    const rounded = score === null ? null : Math.round(score);
    const signed = rounded === null ? "" : `${rounded > 0 ? "+" : ""}${rounded}`;
    rows.push({
      label: String(item.timeframe ?? "").toUpperCase(),
      value: [item.direction, signed].filter(Boolean).join(" ") || "-"
    });
  }
  const top = Array.isArray(bias?.reasons) && bias.reasons.length > 0
    ? String(bias.reasons[0])
    : "-";
  rows.push({ label: "Top", value: top });
  return rows;
}

function metricCard(document, leftHeader, rightHeader, rows) {
  const card = document.createElement("section");
  card.className = "market-metric-card";
  const header = metricRow(document, leftHeader, rightHeader);
  header.className = "market-metric-card__header";
  card.append(header);
  for (const row of rows) {
    card.append(metricRow(document, row.label, row.value));
  }
  return card;
}

function metricRow(document, left, right) {
  const row = document.createElement("div");
  row.className = "market-metric-card__row";
  row.append(cell(document, left), cell(document, right));
  return row;
}

function cell(document, text) {
  const element = document.createElement("span");
  element.textContent = text;
  return element;
}

function numberValue(value) {
  if (value === undefined || value === null || value === "") {
    return null;
  }
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}
