// Authentication & Session UI Module (loaded before app.js)

async function handleLogin() {
  const username = (document.getElementById("login-username")?.value || "").trim();
  const password = (document.getElementById("login-password")?.value || "").trim();
  const errorBox = document.getElementById("login-error");
  const errorMsg = document.getElementById("login-error-msg");
  const btn = document.getElementById("login-btn");
  const origBtnHtml = btn ? btn.innerHTML : "";

  if (!username || !password) {
    if (errorMsg) errorMsg.textContent = "Please enter both email/username and password.";
    if (errorBox) errorBox.classList.remove("hidden");
    return;
  }

  if (errorBox) errorBox.classList.add("hidden");
  if (btn) {
    btn.disabled = true;
    btn.classList.add("opacity-80", "cursor-wait");
    btn.innerHTML = `<span>Signing in...</span>`;
  }

  try {
    const res = await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password })
    });
    const data = await res.json();
    if (res.ok && data.success) {
      authToken = data.token;
      currentLoggedInUser = data.user || { username };
      sessionStorage.setItem("profilent_mail_token", authToken);
      updateNavbarUserPill();
      switchTab(isCurrentUserAdmin() ? "master" : "compose");
      hideLoginModal();
      initApp();
    } else {
      if (errorMsg) errorMsg.textContent = data.detail || "Invalid username or password.";
      if (errorBox) errorBox.classList.remove("hidden");
    }
  } catch (err) {
    if (errorMsg) errorMsg.textContent = "Could not connect to server: " + err.message;
    if (errorBox) errorBox.classList.remove("hidden");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.classList.remove("opacity-80", "cursor-wait");
      btn.innerHTML = origBtnHtml;
      refreshIcons(btn);
    }
  }
}

async function checkAuth() {
  if (!authToken) {
    showLoginModal();
    return;
  }
  try {
    const res = await fetch("/api/me", { headers: getAuthHeaders() });
    if (res.ok) {
      const meData = await res.json();
      currentLoggedInUser = meData.user || { username: "Admin" };
      updateNavbarUserPill();
      hideLoginModal();
      switchTab(isCurrentUserAdmin() ? "master" : "compose");
      initApp();
    } else {
      authToken = "";
      currentLoggedInUser = null;
      masterUnlocked = false;
      updateNavbarUserPill();
      sessionStorage.removeItem("profilent_mail_token");
      showLoginModal();
    }
  } catch (err) {
    showLoginModal();
  }
}

function toggleAdminMenu(e) {
  if (e) e.stopPropagation();
  const menu = document.getElementById("admin-dropdown-menu");
  if (menu) menu.classList.toggle("hidden");
}

document.addEventListener("click", (e) => {
  const menu = document.getElementById("admin-dropdown-menu");
  const btn = document.getElementById("admin-menu-btn");
  if (menu && !menu.classList.contains("hidden") && btn && !btn.contains(e.target) && !menu.contains(e.target)) {
    menu.classList.add("hidden");
  }
});

async function handleLogout() {
  try {
    if (authToken) {
      await fetch("/api/logout", { method: "POST", headers: getAuthHeaders() });
    }
  } catch (e) {}
  sessionStorage.removeItem("profilent_mail_token");
  sessionStorage.removeItem("profilent_master_unlocked");
  authToken = "";
  currentLoggedInUser = null;
  masterUnlocked = false;
  updateNavbarUserPill();
  switchTab("compose");
  showLoginModal();
}
