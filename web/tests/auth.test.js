import test from "node:test";
import assert from "node:assert/strict";
import { fetchSession, login, updateUser } from "../src/auth-api.js";
import { ensureSignedIn, watchSession } from "../src/auth-gate.js";

function stubFetch(t, status, body) {
  const calls = [];
  const original = globalThis.fetch;
  globalThis.fetch = async (url, options) => {
    calls.push({ url, options });
    return { ok: status >= 200 && status < 300, status, json: async () => body };
  };
  t.after(() => {
    globalThis.fetch = original;
  });
  return calls;
}

test("a missing session is null, other failures are errors", async (t) => {
  stubFetch(t, 401, { code: "UNAUTHENTICATED", message: "login required" });
  assert.equal(await fetchSession(), null);

  stubFetch(t, 503, { code: "AUTH_UNAVAILABLE", message: "login service is unavailable" });
  await assert.rejects(fetchSession(), { status: 503, code: "AUTH_UNAVAILABLE" });
});

test("login posts credentials as JSON and surfaces the server message", async (t) => {
  const calls = stubFetch(t, 429, { code: "TOO_MANY_ATTEMPTS", message: "try again later" });
  await assert.rejects(login("trader", "secret"), { message: "try again later" });
  assert.equal(calls[0].url, "/api/v1/auth/login");
  assert.equal(calls[0].options.method, "POST");
  assert.deepEqual(JSON.parse(calls[0].options.body), { username: "trader", password: "secret" });
});

test("login includes the Turnstile token", async (t) => {
  const calls = stubFetch(t, 200, {});
  await login("trader", "secret", "challenge");
  assert.equal(JSON.parse(calls[0].options.body).turnstileToken, "challenge");
});

test("user ids are escaped in admin URLs", async (t) => {
  const calls = stubFetch(t, 204, null);
  await updateUser("a/b", { deviceLimit: 3 });
  assert.equal(calls[0].url, "/api/v1/admin/accounts/a%2Fb");
  assert.equal(calls[0].options.method, "PATCH");
});

test("an existing session skips the login form", async () => {
  const session = { authRequired: true, username: "trader", role: "USER" };
  const document = {
    createElement() {
      throw new Error("no form expected");
    }
  };
  assert.equal(await ensureSignedIn({ document, api: { fetchSession: async () => session } }), session);
});

test("a lost session is reported once and network errors are ignored", async () => {
  const answers = [() => ({ username: "trader" }), () => Promise.reject(new Error("offline")), () => null];
  let tick;
  let cleared = 0;
  let lost = 0;
  watchSession({
    api: { fetchSession: async () => answers.shift()() },
    onLost: () => {
      lost += 1;
    },
    setInterval: (callback) => {
      tick = callback;
      return 7;
    },
    clearInterval: (timer) => {
      assert.equal(timer, 7);
      cleared += 1;
    }
  });
  await tick();
  await tick();
  assert.equal(lost, 0);
  await tick();
  assert.equal(lost, 1);
  assert.equal(cleared, 1);
});

test("login waits for a fresh challenge after expiry or a failed attempt", async () => {
  const elements = new Map();
  const createElement = (tag) => {
    const element = {
      append() {}, setAttribute() {}, focus() {}, remove() {},
      addEventListener(name, fn) { this[name] = fn; }
    };
    elements.set(tag, element);
    return element;
  };
  let challenge;
  let resets = 0;
  let removed = false;
  const document = {
    createElement, head: { append() {} }, body: { append() {} },
    defaultView: { turnstile: {
      render(_, options) { challenge = options; return "widget"; },
      reset() { resets++; },
      remove() { removed = true; }
    } }
  };
  const tokens = [];
  const session = { username: "trader" };
  const done = ensureSignedIn({ document, api: {
    fetchSession: async () => null,
    loginOptions: async () => ({ siteKey: "public" }),
    async login(_, __, token) {
      tokens.push(token);
      if (tokens.length === 1) throw new Error("invalid credentials");
      return session;
    }
  } });
  await new Promise(setImmediate);
  elements.get("script").onload();
  const submit = () => elements.get("form").submit({ preventDefault() {} });
  assert.equal(challenge.action, "login");
  await submit();
  challenge.callback("expired");
  challenge["expired-callback"]();
  await submit();
  assert.deepEqual(tokens, []);
  challenge.callback("first");
  await submit();
  assert.equal(resets, 1);
  assert.equal(elements.get("button").disabled, true);
  await submit();
  challenge.callback("second");
  await submit();
  assert.deepEqual(tokens, ["first", "second"]);
  assert.equal(await done, session);
  assert.equal(removed, true);
});
