export class NonFatalErrorReporter {
  #log;
  #loggedFailures = new Map();
  #scopes = new Map();

  constructor({ log = console.warn } = {}) {
    this.#log = log;
  }

  report(scope, error, now = Date.now()) {
    const normalized = normalizeError(error);
    const current = this.#scopes.get(scope);
    const next = {
      status: "STALE",
      message: normalized.message,
      failedAt: now,
      recoveredAt: current?.recoveredAt ?? null,
      count: (current?.count ?? 0) + 1
    };
    this.#scopes.set(scope, next);

    const identity = `${normalized.name}\u0000${normalized.message}`;
    if (this.#loggedFailures.get(scope) !== identity) {
      this.#loggedFailures.set(scope, identity);
      this.#log({
        scope,
        name: normalized.name,
        message: normalized.message,
        failedAt: now,
        count: next.count
      });
    }
  }

  recover(scope, now = Date.now()) {
    const current = this.#scopes.get(scope);
    this.#loggedFailures.delete(scope);
    this.#scopes.set(scope, {
      status: "HEALTHY",
      message: null,
      failedAt: current?.failedAt ?? null,
      recoveredAt: now,
      count: current?.count ?? 0
    });
  }

  snapshot() {
    return Object.fromEntries(
      [...this.#scopes.entries()].map(([scope, state]) => [scope, { ...state }])
    );
  }

  async guard(scope, operation) {
    try {
      const result = await operation();
      this.recover(scope);
      return result;
    } catch (error) {
      if (error?.name === "AbortError") {
        return undefined;
      }
      this.report(scope, error);
      return undefined;
    }
  }
}

function normalizeError(error) {
  if (error instanceof Error) {
    return {
      name: error.name || "Error",
      message: error.message || error.name || "Unknown error"
    };
  }
  return {
    name: "Error",
    message: String(error)
  };
}
