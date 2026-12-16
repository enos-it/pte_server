"use strict";

const loginPanel = document.getElementById("login-panel");
const loginForm = document.getElementById("login-form");
const management = document.getElementById("management");
const userForm = document.getElementById("user-form");
const list = document.getElementById("user-list");
const statusMessage = document.getElementById("status");
const logoutButton = document.getElementById("logout");
let editingId = null;
const errorMessages = {
  "Login is not configured": "Na strežniku nastavite PTE_SESSION_SECRET (vsaj 32 znakov) in ga ponovno zaženite.",
  "Administrator login required": "Potrebna je prijava administratorja.",
  "Invalid login data": "Neveljavni podatki za prijavo.",
  "Invalid credentials": "Napačen uporabniški ID ali PIN.",
  "Account temporarily locked": "Račun je začasno zaklenjen.",
  "Invalid user data": "Neveljavni podatki uporabnika.",
  "User ID already exists": "Uporabnik s tem ID-jem že obstaja.",
  "User not found": "Uporabnik ne obstaja.",
  "Cannot deactivate or demote your own account": "Lastnega računa ne morete deaktivirati ali mu spremeniti vloge.",
};

function message(text) {
  statusMessage.textContent = text;
  statusMessage.hidden = !text;
}

async function api(url, options = {}) {
  const response = await fetch(url, options);
  if (!response.ok) {
    let detail = `Napaka strežnika (${response.status}).`;
    try {
      const body = await response.json();
      if (body.error) detail = errorMessages[body.error] || detail;
    } catch (error) {
      if (!(error instanceof SyntaxError)) throw error;
    }
    const error = new Error(detail);
    error.status = response.status;
    throw error;
  }
  return response.status === 204 ? null : response.json();
}

function send(method, data) {
  return {method, headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)};
}

function resetForm() {
  editingId = null;
  userForm.reset();
  userForm.elements.id.disabled = false;
  userForm.elements.active.disabled = true;
  userForm.elements.pin.required = true;
  document.getElementById("form-title").textContent = "Dodaj uporabnika";
}

function editUser(user) {
  editingId = user.id;
  userForm.elements.id.value = user.id;
  userForm.elements.id.disabled = true;
  userForm.elements.displayName.value = user.displayName;
  userForm.elements.role.value = user.role;
  userForm.elements.active.checked = user.active;
  userForm.elements.active.disabled = false;
  userForm.elements.pin.value = "";
  userForm.elements.pin.required = false;
  document.getElementById("form-title").textContent = "Uredi uporabnika (PIN pustite prazen, če ostane nespremenjen)";
  userForm.elements.displayName.focus();
}

async function loadUsers() {
  const users = await api("/api/admin/users");
  list.replaceChildren();
  for (const user of users) {
    const row = document.createElement("tr");
    for (const value of [user.id, user.displayName, user.role, user.active ? "Aktiven" : "Neaktiven", user.hasPin ? "Nastavljen" : "Ni nastavljen"]) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.append(cell);
    }
    const cell = document.createElement("td");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "refresh-button";
    button.textContent = "Uredi";
    button.addEventListener("click", () => editUser(user));
    cell.append(button);
    row.append(cell);
    list.append(row);
  }
  loginPanel.hidden = true;
  management.hidden = false;
  logoutButton.hidden = false;
}

function showLogin() {
  management.hidden = true;
  logoutButton.hidden = true;
  loginPanel.hidden = false;
  list.replaceChildren();
  resetForm();
}

function handleError(error) {
  if (error.status === 401) showLogin();
  message(error.message);
}

loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  message("");
  try {
    const user = await api("/api/auth/login", send("POST", {
      id: loginForm.elements.id.value,
      pin: loginForm.elements.pin.value,
    }));
    loginForm.elements.pin.value = "";
    if (user.role !== "ADMIN") {
      await api("/api/auth/logout", send("POST", {}));
      throw new Error("Za upravljanje je potrebna vloga administratorja.");
    }
    await loadUsers();
  } catch (error) {
    loginForm.elements.pin.value = "";
    handleError(error);
  }
});

userForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  message("");
  const data = {
    displayName: userForm.elements.displayName.value,
    role: userForm.elements.role.value,
  };
  if (userForm.elements.pin.value) data.pin = userForm.elements.pin.value;
  if (editingId === null) data.id = userForm.elements.id.value;
  else data.active = userForm.elements.active.checked;
  try {
    await api(editingId === null ? "/api/admin/users" : `/api/admin/users/${encodeURIComponent(editingId)}`,
      send(editingId === null ? "POST" : "PUT", data));
    resetForm();
    await loadUsers();
    message("Uporabnik je shranjen.");
  } catch (error) {
    handleError(error);
  }
});

document.getElementById("cancel").addEventListener("click", resetForm);
logoutButton.addEventListener("click", async () => {
  try {
    await api("/api/auth/logout", send("POST", {}));
    showLogin();
    message("Odjavljeni ste.");
  } catch (error) {
    handleError(error);
  }
});

resetForm();
loadUsers().catch((error) => {
  showLogin();
  if (error.status !== 401) message(error.message);
});
