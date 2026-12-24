function el(document, tag, className, text) {
  const node = document.createElement(tag);
  if (className) {
    node.className = className;
  }
  if (text !== undefined) {
    node.textContent = text;
  }
  return node;
}

function button(document, text, onClick) {
  const node = el(document, "button", "account-button", text);
  node.type = "button";
  node.addEventListener("click", onClick);
  return node;
}

function input(document, type, placeholder, autocomplete) {
  const node = document.createElement("input");
  node.type = type;
  node.placeholder = placeholder;
  node.setAttribute("aria-label", placeholder);
  node.autocomplete = autocomplete;
  return node;
}

function formatTime(epochMs) {
  return new Date(epochMs).toLocaleString();
}

/** Account dialog: own password and sign-out for everyone, user management for admins. */
export class AccountPanel {
  constructor({ document, api, session, onSignedOut, confirm }) {
    this.document = document;
    this.api = api;
    this.session = session;
    this.onSignedOut = onSignedOut;
    this.confirm = confirm;
    this.dialog = el(document, "dialog", "account-dialog");
    this.dialog.setAttribute("aria-label", "Account");
    this.message = el(document, "output", "account-message");
    this.message.setAttribute("aria-live", "polite");
    this.users = el(document, "div", "account-users");
    document.body.append(this.dialog);
  }

  get isAdmin() {
    return this.session.role === "ADMIN";
  }

  async open() {
    this.render();
    this.dialog.showModal();
    if (this.isAdmin) {
      await this.run(() => this.loadUsers());
    }
  }

  /** Runs one action and shows its error instead of throwing. */
  async run(action, done) {
    this.message.textContent = "";
    try {
      await action();
      if (done) {
        this.message.textContent = done;
      }
    } catch (error) {
      this.message.textContent = error.message ?? "Request failed";
    }
  }

  render() {
    const { document } = this;
    const header = el(document, "header", "account-header");
    header.append(
      el(document, "strong", "", `${this.session.username} (${this.session.role})`),
      button(document, "Sign out", () =>
        this.run(async () => {
          await this.api.logout();
          this.onSignedOut();
        })
      ),
      button(document, "Close", () => this.dialog.close())
    );

    const current = input(document, "password", "Current password", "current-password");
    const next = input(document, "password", "New password (10+ characters)", "new-password");
    const passwordForm = el(document, "form", "account-row");
    const save = el(document, "button", "account-button", "Change password");
    save.type = "submit";
    passwordForm.append(current, next, save);
    passwordForm.addEventListener("submit", (event) => {
      event.preventDefault();
      this.run(async () => {
        await this.api.changePassword(current.value, next.value);
        passwordForm.reset();
      }, "Password changed. Other devices were signed out.");
    });

    this.dialog.replaceChildren(header, passwordForm, this.message);
    if (this.isAdmin) {
      this.dialog.append(el(document, "h2", "account-title", "Users"), this.createForm(), this.users);
    }
  }

  createForm() {
    const { document } = this;
    const username = input(document, "text", "Username", "off");
    const password = input(document, "password", "Password (10+ characters)", "new-password");
    const limit = input(document, "number", "Devices", "off");
    limit.min = "1";
    limit.max = "20";
    limit.value = "2";
    const role = document.createElement("select");
    role.setAttribute("aria-label", "Role");
    role.append(new Option("USER", "USER"), new Option("ADMIN", "ADMIN"));
    const add = el(document, "button", "account-button", "Add user");
    add.type = "submit";
    const form = el(document, "form", "account-row");
    form.append(username, password, limit, role, add);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      this.run(async () => {
        await this.api.createUser({
          username: username.value,
          password: password.value,
          role: role.value,
          deviceLimit: Number(limit.value)
        });
        form.reset();
        limit.value = "2";
        await this.loadUsers();
      }, "User added.");
    });
    return form;
  }

  async loadUsers() {
    const users = await this.api.listUsers();
    this.users.replaceChildren(...users.map((user) => this.userRow(user)));
  }

  /** Runs an admin action, then reloads the list so it shows what the server holds. */
  change(action, done) {
    return this.run(async () => {
      await action();
      await this.loadUsers();
    }, done);
  }

  userRow(user) {
    const { document } = this;
    const row = el(document, "section", "account-user");
    row.dataset.disabled = String(user.disabled);
    const summary = el(
      document,
      "span",
      "account-user__name",
      `${user.username} · ${user.role}${user.disabled ? " · disabled" : ""} · ${user.activeSessions}/${user.deviceLimit} devices`
    );
    const limit = input(document, "number", "Devices", "off");
    limit.min = "1";
    limit.max = "20";
    limit.value = String(user.deviceLimit);
    const password = input(document, "password", "New password", "new-password");
    const sessions = el(document, "ul", "account-sessions");
    const actions = el(document, "div", "account-row");
    actions.append(
      limit,
      button(document, "Set devices", () =>
        this.change(
          () => this.api.updateUser(user.userId, { deviceLimit: Number(limit.value) }),
          "Device limit saved."
        )
      ),
      password,
      button(document, "Reset password", () =>
        this.change(
          () => this.api.updateUser(user.userId, { password: password.value }),
          "Password reset. The user was signed out everywhere."
        )
      ),
      button(document, user.disabled ? "Enable" : "Disable", () =>
        this.change(() => this.api.updateUser(user.userId, { disabled: !user.disabled }))
      ),
      button(document, "Devices", () =>
        this.run(async () => {
          const list = await this.api.listSessions(user.userId);
          sessions.replaceChildren(...list.map((session) => this.sessionRow(session)));
          if (list.length === 0) {
            sessions.append(el(document, "li", "", "No signed-in devices"));
          }
        })
      ),
      button(document, "Delete", () => {
        if (this.confirm(`Delete user ${user.username}?`)) {
          this.change(() => this.api.deleteUser(user.userId), "User deleted.");
        }
      })
    );
    row.append(summary, actions, sessions);
    return row;
  }

  sessionRow(session) {
    const { document } = this;
    const item = el(
      document,
      "li",
      "",
      `${session.userAgent || "Unknown device"} · signed in ${formatTime(session.createdAt)} · last seen ${formatTime(session.lastSeenAt)} `
    );
    item.append(
      button(document, "Sign out", () =>
        this.change(async () => {
          await this.api.revokeSession(session.sessionId);
          item.remove();
        }, "Device signed out.")
      )
    );
    return item;
  }
}
