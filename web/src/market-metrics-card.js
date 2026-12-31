export class MarketMetricsCards {
  constructor(root, { document = root.ownerDocument } = {}) {
    this.root = root;
    this.document = document;
    this.lastRenderSignature = null;
    this.horizonBars = 8;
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
    const horizons = Array.isArray(v2?.horizons) ? v2.horizons : [];
    const selectedHorizon =
      horizons.find((item) => Number(item.horizonBars) === Number(this.horizonBars)) ??
      horizons[0] ??
      null;
    if (selectedHorizon) {
      this.horizonBars = Number(selectedHorizon.horizonBars);
    }
    const v2View = selectedHorizon
      ? {
          ...v2,
          direction: selectedHorizon.direction ?? v2.direction,
          score: selectedHorizon.score ?? v2.score,
          confidence: selectedHorizon.confidence ?? v2.confidence
        }
      : v2;
    this.root.replaceChildren(
      metricCard(this.document, "Bias V1", biasHeadline(v1), biasRows(v1)),
      metricCard(this.document, "Bias V2", biasHeadline(v2View), biasRows(v2View), {
        horizonControl: horizons.length
          ? {
              horizons,
              selectedHorizon: this.horizonBars,
              onSelect: (horizonBars) => {
                this.horizonBars = horizonBars;
                this.lastRenderSignature = null;
                this.render({ bias });
              }
            }
          : null
      })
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

function metricCard(document, leftHeader, rightHeader, rows, { horizonControl = null } = {}) {
  const card = document.createElement("section");
  card.className = "market-metric-card";
  const header = metricRow(document, leftHeader, rightHeader);
  header.className = "market-metric-card__header";
  card.append(header);
  let insertedHorizon = false;
  for (const [index, row] of rows.entries()) {
    card.append(metricRow(document, row.label, row.value));
    if (horizonControl && !insertedHorizon && index === 0) {
      card.append(horizonRow(document, horizonControl));
      insertedHorizon = true;
    }
  }
  if (horizonControl && !insertedHorizon) {
    card.append(horizonRow(document, horizonControl));
  }
  return card;
}

function horizonRow(document, { horizons, selectedHorizon, onSelect }) {
  const row = metricRow(document, "Horizon", "");
  const select = document.createElement("select");
  select.className = "bias-horizon-select";
  select.setAttribute("aria-label", "Bias horizon");
  for (const item of horizons) {
    const option = document.createElement("option");
    option.value = String(item.horizonBars);
    option.textContent = `${item.horizonBars}H`;
    if (Number(item.horizonBars) === Number(selectedHorizon)) {
      option.selected = true;
    }
    select.append(option);
  }
  select.value = String(selectedHorizon);
  select.addEventListener("change", () => onSelect(Number(select.value)));
  const valueCell = row.children[1];
  valueCell.textContent = "";
  valueCell.append(select);
  return row;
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
