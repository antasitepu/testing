const SESSION_CHECK_MS = 30_000;

function field(document, labelText, type, autocomplete) {
  const label = document.createElement("label");
  label.className = "auth-field";
  const caption = document.createElement("span");
  caption.textContent = labelText;
  const input = document.createElement("input");
  input.type = type;
  input.required = true;
  input.autocomplete = autocomplete;
  label.append(caption, input);
  return { label, input };
}

/**
 * Resolves with the session once the viewer is signed in. Without a session it
 * shows a login form over the page and waits for a successful login.
 */
export async function ensureSignedIn({ document, api }) {
  const session = await api.fetchSession();
  if (session) {
    return session;
  }
  const { siteKey } = await api.loginOptions();
  return new Promise((resolve) => {
    const gate = document.createElement("div");
    gate.className = "auth-gate";
    const form = document.createElement("form");
    form.className = "auth-card";
    const title = document.createElement("h1");
    title.textContent = "Gold Monitoring";
    const username = field(document, "Username", "text", "username");
    const password = field(document, "Password", "password", "current-password");
    const message = document.createElement("output");
    message.className = "auth-message";
    message.setAttribute("aria-live", "polite");
    const submit = document.createElement("button");
    submit.type = "submit";
    submit.textContent = "Sign in";
    const challenge = document.createElement("div");
    let widget;
    let token;
    let pending = false;
    function updateToken(value) {
      token = value;
      submit.disabled = pending || Boolean(siteKey && !token);
    }
    updateToken();
    form.append(title, username.label, password.label);
    if (siteKey) form.append(challenge);
    form.append(message, submit);
    gate.append(form);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (pending || (siteKey && !token)) return;
      pending = true;
      submit.disabled = true;
      message.textContent = "";
      try {
        const signedIn = await api.login(username.input.value, password.input.value, token);
        if (widget !== undefined) document.defaultView.turnstile.remove(widget);
        gate.remove();
        resolve(signedIn);
      } catch (error) {
        message.textContent = error.message ?? "Sign in failed";
        password.input.value = "";
        pending = false;
        updateToken();
        if (widget !== undefined) document.defaultView.turnstile.reset(widget);
      }
    });
    document.body.append(gate);
    username.input.focus();
    if (siteKey) {
      const script = document.createElement("script");
      script.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
      script.async = true;
      const unavailable = () => {
        updateToken();
        message.textContent = "Verification unavailable. Reload the page to retry.";
      };
      script.onerror = unavailable;
      script.onload = () => {
        try {
          widget = document.defaultView.turnstile.render(challenge, {
            sitekey: siteKey,
            action: "login",
            size: "flexible",
            callback: (value) => {
              updateToken(value);
              message.textContent = "";
            },
            "expired-callback": () => updateToken(),
            "error-callback": unavailable
          });
        } catch {
          unavailable();
        }
      };
      document.head.append(script);
    }
  });
}

/**
 * Calls `onLost` once when the session ends elsewhere: expiry, an admin, or a
 * newer login that took this device's place.
 */
export function watchSession({ api, onLost, setInterval, clearInterval }) {
  const timer = setInterval(async () => {
    let session;
    try {
      session = await api.fetchSession();
    } catch {
      return;
    }
    if (session === null) {
      clearInterval(timer);
      onLost();
    }
  }, SESSION_CHECK_MS);
  return () => clearInterval(timer);
}
