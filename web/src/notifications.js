export class NotificationCenter {
  constructor() {
    this.latestCursor = 0;
    this.offlineCursor = null;
    this.offlineSummarySent = false;
  }

  accept(event) {
    if (event.cursor <= this.latestCursor) {
      return [];
    }
    this.latestCursor = event.cursor;
    const message = notificationMessage(event);
    return message ? [message] : [];
  }

  markOffline(cursor = this.latestCursor) {
    this.offlineCursor = cursor;
    this.offlineSummarySent = false;
  }

  markReconnected(cursor) {
    if (this.offlineCursor === null || this.offlineSummarySent || cursor <= this.offlineCursor) {
      return [];
    }
    this.latestCursor = Math.max(this.latestCursor, cursor);
    this.offlineSummarySent = true;
    return [`${cursor - this.offlineCursor} monitoring updates while offline`];
  }
}

export function notificationMessage(event) {
  if (event.type === "recommendation-opened") {
    return "";
  }
  if (event.type === "virtual-trade-opened") {
    return "Virtual trade triggered";
  }
  if (event.type === "virtual-trade-partial-target-filled") {
    return "TP1 filled";
  }
  if (event.type === "virtual-trade-stop-moved") {
    return "Move SL";
  }
  if (event.type === "virtual-trade-target-moved") {
    return "Move TP";
  }
  if (event.type === "virtual-trade-closed") {
    if (event.payload?.managementAction === "SUGGEST_CLOSE") {
      return `Suggest close: ${event.payload?.exitReason || "close advised"}`;
    }
    if (event.payload?.managementAction === "EMERGENCY_EXIT") {
      return `Emergency exit: ${event.payload?.exitReason || "exit now"}`;
    }
    return `Virtual trade closed: ${event.payload?.exitReason || "closed"}`;
  }
  if (event.type === "recommendation-invalidated") {
    return "";
  }
  if (event.type === "recommendation-expired") {
    return "Recommendation expired";
  }
  return "";
}
