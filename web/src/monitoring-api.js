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
