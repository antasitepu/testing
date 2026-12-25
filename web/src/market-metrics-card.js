export class MarketMetricsCards {
  constructor(root, { document = root.ownerDocument } = {}) {
    this.root = root;
    this.document = document;
    this.lastRenderSignature = null;
    this.root.className = "market-metrics";
    this.root.setAttribute("aria-label", "Market metrics");
  }

  render({ timeframes = [], rsi = [], volume = null, rangeForecast = null }) {
    const signature = JSON.stringify({ timeframes, rsi, volume, rangeForecast });
    if (signature === this.lastRenderSignature) {
      return;
    }
    this.lastRenderSignature = signature;
    const row = this.document.createElement("div");
    row.className = "market-metrics__row";
    row.append(
      metricCard(this.document, "Range", rangeHorizon(rangeForecast), rangeRows(rangeForecast)),
      metricCard(this.document, "Volume", "%", volumeRows(volume || {}))
    );
    this.root.replaceChildren(
      metricCard(this.document, "TF", "RSI", rsiRows({ timeframes, rsi })),
      row
    );
  }
}

export function rsiRows({ timeframes = [], rsi = [] }) {
  const byTimeframe = new Map(rsi.map((row) => [row.timeframe, row.value]));
  return timeframes.map((timeframe) => ({
    label: timeframe,
    value: formatRsi(byTimeframe.get(timeframe))
  }));
}

export function volumeRows({ volume, takerBuyVolume } = {}) {
  const total = numberValue(volume);
  const buy = numberValue(takerBuyVolume);
  if (total === null || buy === null || total <= 0) {
    return [
      { label: "Buyer", value: "-" },
      { label: "Seller", value: "-" }
    ];
  }
  const buyPercent = clampPercent((buy / total) * 100);
  return [
    { label: "Buyer", value: `${buyPercent.toFixed(1)}%` },
    { label: "Seller", value: `${(100 - buyPercent).toFixed(1)}%` }
  ];
}

const TIMEFRAME_MINUTES = { "1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440 };

/** Header of the range card: the forecast horizon, e.g. "6h" for 24 bars of 15m. */
export function rangeHorizon(forecast) {
  const minutes = TIMEFRAME_MINUTES[forecast?.timeframe];
  const bars = numberValue(forecast?.horizonBars);
  if (!minutes || bars === null) {
    return "-";
  }
  const hours = (minutes * bars) / 60;
  return `${Number.isInteger(hours) ? hours : hours.toFixed(1)}h`;
}

/**
 * Typical high-low range of the coming bars ("Est"), beside what ATR14 expects
 * ("ATR"), and the scheduled US releases inside the horizon ("Event", in the
 * viewer's local time). Display only. Labels stay short for the 34px label column.
 */
export function rangeRows(forecast, formatTime = localClock) {
  return [
    { label: "Est", value: formatRange(forecast?.range) },
    { label: "ATR", value: formatRange(forecast?.atrRange) },
    { label: "Event", value: formatEvents(forecast?.events, formatTime) }
  ];
}

export function formatEvents(events, formatTime = localClock) {
  if (!Array.isArray(events) || events.length === 0) {
    return "-";
  }
  return events.map((event) => `${event.kind} ${formatTime(event.time)}`).join(", ");
}

function localClock(time) {
  return new Date(time).toLocaleTimeString("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false
  });
}

function formatRange(value) {
  const number = numberValue(value);
  return number === null ? "-" : number.toFixed(2);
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

function formatRsi(value) {
  const number = numberValue(value);
  return number === null ? "-" : number.toFixed(2);
}

function numberValue(value) {
  if (value === undefined || value === null || value === "") {
    return null;
  }
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function clampPercent(value) {
  return Math.min(100, Math.max(0, value));
}
