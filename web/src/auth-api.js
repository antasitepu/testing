async function request(method, url, body) {
  const response = await fetch(url, {
    method,
    headers: {
      Accept: "application/json",
      ...(body === undefined ? {} : { "Content-Type": "application/json" })
    },
    body: body === undefined ? undefined : JSON.stringify(body)
  });
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) {
    throw {
      status: response.status,
      code: payload?.code ?? "HTTP_ERROR",
      message: payload?.message ?? `Request failed with ${response.status}`
    };
  }
  return payload;
}

/** Resolves to the session state, or `null` when a login is needed. */
export async function fetchSession() {
  try {
    return await request("GET", "/api/v1/auth/session");
  } catch (error) {
    if (error.status === 401) {
      return null;
    }
    throw error;
  }
}

export const loginOptions = () => request("GET", "/api/v1/auth/login-options");

export const login = (username, password, turnstileToken) =>
  request("POST", "/api/v1/auth/login", { username, password, turnstileToken });

export const logout = () => request("POST", "/api/v1/auth/logout");

export const changePassword = (currentPassword, newPassword) =>
  request("POST", "/api/v1/auth/password", { currentPassword, newPassword });

export const listUsers = () => request("GET", "/api/v1/admin/accounts");

export const createUser = (user) => request("POST", "/api/v1/admin/accounts", user);

export const updateUser = (userId, patch) =>
  request("PATCH", `/api/v1/admin/accounts/${encodeURIComponent(userId)}`, patch);

export const deleteUser = (userId) =>
  request("DELETE", `/api/v1/admin/accounts/${encodeURIComponent(userId)}`);

export const listSessions = (userId) =>
  request("GET", `/api/v1/admin/accounts/${encodeURIComponent(userId)}/sessions`);

export const revokeSession = (sessionId) =>
  request("DELETE", `/api/v1/admin/sessions/${encodeURIComponent(sessionId)}`);
