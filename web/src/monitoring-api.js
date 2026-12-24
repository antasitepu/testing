const STREAM_EVENTS = [
  "recommendation-opened",
  "recommendation-expired",
  "recommendation-invalidated",
  "virtual-trade-opened",
  "virtual-trade-partial-target-filled",
  "virtual-trade-stop-moved",
  "virtual-trade-target-moved",
  "virtual-trade-closed",
  "virtual-trade-reversed",
  "health",
  "market-status",
  "resync-required"
];

export async function fetchMonitoringSnapshot(signal) {
  const response = await fetch("/api/v1/monitoring/snapshot", { signal });
  const body = await parseResponse(response);
  if (!isSnapshot(body)) {
    throw new Error("Invalid monitoring snapshot");
  }
  return body;
}

export async function fetchScalpingDashboard({ symbol, signal } = {}) {
  const params = new URLSearchParams();
  if (symbol) {
    params.set("symbol", symbol);
  }
  const suffix = params.toString() ? `?${params}` : "";
  const body = await parseResponse(
    await fetch(`/api/v1/runtime/scalping-dashboard${suffix}`, { signal })
  );
  if (!isScalpingDashboard(body)) {
    throw new Error("Invalid scalping dashboard");
  }
  return body;
}

export async function createScalpingAuditSnapshot({ symbol, signal } = {}) {
  const params = new URLSearchParams();
  if (symbol) {
    params.set("symbol", symbol);
  }
  const suffix = params.toString() ? `?${params}` : "";
  const body = await parseResponse(
    await fetch(`/api/v1/runtime/scalping-audit-snapshots${suffix}`, {
      method: "POST",
      signal
    })
  );
  if (!isScalpingAuditSnapshot(body)) {
    throw new Error("Invalid scalping audit snapshot");
  }
  return body;
}

export async function fetchScalpingAuditSnapshots({ symbol, cursor, limit, signal } = {}) {
  const params = new URLSearchParams();
  if (symbol) {
    params.set("symbol", symbol);
  }
  if (cursor !== undefined && cursor !== null) {
    params.set("cursor", String(cursor));
  }
  if (limit !== undefined && limit !== null) {
    params.set("limit", String(limit));
  }
  const suffix = params.toString() ? `?${params}` : "";
  const body = await parseResponse(
    await fetch(`/api/v1/runtime/scalping-audit-snapshots${suffix}`, { signal })
  );
  if (!body || !Array.isArray(body.items) || !("nextCursor" in body)) {
    throw new Error("Invalid scalping audit snapshots");
  }
  if (!body.items.every(isScalpingAuditSnapshot)) {
    throw new Error("Invalid scalping audit snapshots");
  }
  return body;
}

export async function fetchScalpingAuditComparison({ symbol, signal } = {}) {
  const params = new URLSearchParams();
  if (symbol) {
    params.set("symbol", symbol);
  }
  const suffix = params.toString() ? `?${params}` : "";
  const body = await parseResponse(
    await fetch(`/api/v1/runtime/scalping-audit-comparison${suffix}`, { signal })
  );
  if (!isScalpingAuditComparison(body)) {
    throw new Error("Invalid scalping audit comparison");
  }
  return body;
}

export function openMonitoringStream(afterCursor, handlers = {}) {
  const source = new EventSource(`/api/v1/monitoring-stream?after=${encodeURIComponent(afterCursor)}`);
  for (const eventName of STREAM_EVENTS) {
    source.addEventListener(eventName, (event) => {
      const parsed = {
        cursor: Number(event.lastEventId || 0),
        type: eventName,
        payload: event.data ? JSON.parse(event.data) : {}
      };
      if (eventName === "resync-required") {
        handlers.onResyncRequired?.(parsed);
      } else {
        handlers.onEvent?.(parsed);
      }
    });
  }
  source.onerror = (event) => handlers.onError?.(event);
  return {
    close: () => source.close()
  };
}

export async function fetchVirtualTrades(query = {}, signal) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && value !== "") {
      params.set(key, String(value));
    }
  }
  const suffix = params.toString() ? `?${params}` : "";
  const body = await parseResponse(await fetch(`/api/v1/virtual-trades${suffix}`, { signal }));
  if (!body || !Array.isArray(body.items) || !("nextCursor" in body)) {
    throw new Error("Invalid virtual trade history");
  }
  return body;
}

export async function fetchVirtualTrade(id, signal) {
  const body = await parseResponse(
    await fetch(`/api/v1/virtual-trades/${encodeURIComponent(id)}`, { signal })
  );
  if (!body || typeof body !== "object" || !body.trade || !Array.isArray(body.events)) {
    throw new Error("Invalid virtual trade detail");
  }
  return body;
}

async function parseResponse(response) {
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(body.message || `HTTP ${response.status}`);
    error.code = body.code || "request_failed";
    error.message = body.message || error.message;
    throw error;
  }
  return body;
}

function isSnapshot(value) {
  return (
    value &&
    Array.isArray(value.recommendations) &&
    Array.isArray(value.virtualTrades) &&
    Array.isArray(value.summaries) &&
    value.health &&
    typeof value.health === "object" &&
    Number.isInteger(value.latestCursor)
  );
}

function isScalpingDashboard(value) {
  return (
    value &&
    value.mode === "SCALPING" &&
    Array.isArray(value.timeframes) &&
    value.report &&
    Array.isArray(value.report.rows) &&
    value.journal &&
    Array.isArray(value.journal.events) &&
    value.debug &&
    Array.isArray(value.debug.rejectedCandidates) &&
    value.audit &&
    Array.isArray(value.audit.rows)
  );
}

function isScalpingAuditSnapshot(value) {
  return (
    value &&
    typeof value.snapshotId === "string" &&
    value.mode === "SCALPING" &&
    Array.isArray(value.timeframes) &&
    value.report &&
    value.journal &&
    value.audit &&
    Number.isInteger(value.createdAtMs)
  );
}

function isScalpingAuditComparison(value) {
  return (
    value &&
    typeof value.symbol === "string" &&
    Array.isArray(value.rows) &&
    value.rows.every((row) => (
      row &&
      typeof row.timeframe === "string" &&
      typeof row.plan === "string" &&
      typeof row.status === "string" &&
      typeof row.statusChanged === "boolean" &&
      Number.isFinite(row.closedTradesDelta) &&
      Number.isFinite(row.netRDelta) &&
      Number.isFinite(row.expectancyRDelta)
    ))
  );
}
