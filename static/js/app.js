// Profilent Mass Mail Sender & Mailmerge Client App
let authToken = sessionStorage.getItem("profilent_mail_token") || "";
let currentLoggedInUser = null;

function updateNavbarUserPill() {
  const pill = document.getElementById("navbar-user-pill");
  const nameEl = document.getElementById("navbar-user-name");
  if (pill && nameEl) {
    if (currentLoggedInUser && authToken) {
      nameEl.textContent = currentLoggedInUser.full_name || currentLoggedInUser.username || "User";
      pill.classList.remove("hidden");
    } else {
      pill.classList.add("hidden");
    }
  }

  const card = document.getElementById("sidebar-user-card");
  if (!card) return;
  const u = currentLoggedInUser || {};
  const displayName = u.full_name || u.username || "User";
  const initials = displayName.split(/\s+/).filter(Boolean).slice(0, 2).map(p => p[0].toUpperCase()).join("") || "U";
  const setTxt = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
  setTxt("sidebar-user-initials", initials);
  setTxt("sidebar-user-fullname", displayName);
  setTxt("sidebar-user-role", u.role || "User");
  setTxt("sidebar-user-username", `@${u.username || "user"}`);
  setTxt("sidebar-user-email", u.email || "No email set");
}
let currentSenders = [];
let allContacts = [];
let currentValidatedResults = null;
const validatedInvalidEmails = new Set();
let activePollingInterval = null;
let activeSessionId = null;
let _contactsDirty = true;
let _iconsInitialized = false;

function refreshIcons(root) {
  if (typeof lucide === "undefined") return;
  if (root) {
    lucide.createIcons({ nodes: [root] });
  } else {
    lucide.createIcons();
  }
}

// ==========================================
// CUSTOM ENVELOPE ALERT & CONFIRM DIALOGS
// ==========================================
let _customAlertResolver = null;

function _openCustomDialog({ title, titleColor, slipText, message, okText, showCancel }) {
  const modal = document.getElementById("modal-custom-alert");
  const titleEl = document.getElementById("custom-alert-title");
  const msgEl = document.getElementById("custom-alert-message");
  const slipEl = document.getElementById("custom-alert-slip-text");
  const okBtn = document.getElementById("custom-alert-ok-btn");
  const cancelBtn = document.getElementById("custom-alert-cancel-btn");

  if (!modal) return Promise.resolve(true);

  titleEl.textContent = title;
  titleEl.className = `text-xs font-extrabold tracking-wide uppercase ${titleColor}`;
  slipEl.textContent = slipText;
  msgEl.textContent = String(message || "");
  okBtn.textContent = okText;

  if (showCancel) {
    cancelBtn.classList.remove("hidden");
  } else {
    cancelBtn.classList.add("hidden");
  }

  modal.classList.remove("hidden");
  return new Promise(resolve => {
    _customAlertResolver = resolve;
  });
}

function resolveCustomAlert(result) {
  const modal = document.getElementById("modal-custom-alert");
  if (modal) modal.classList.add("hidden");
  if (_customAlertResolver) {
    const res = _customAlertResolver;
    _customAlertResolver = null;
    res(result);
  }
}

function showCustomAlert(message) {
  const txt = String(message || "");
  const lower = txt.toLowerCase();
  const isSuccess = txt.includes("✅") || lower.includes("success") || lower.includes("saved") || lower.includes("scheduled");
  const isError = txt.includes("❌") || lower.includes("error") || lower.includes("fail") || lower.includes("invalid") || lower.includes("please");

  const cleanMsg = txt.replace(/[✅❌⚠️]/g, "").trim();
  const title = isSuccess ? "AWESOME!" : (isError ? "HEY! CHECK THIS" : "NOTICE!");
  const titleColor = isSuccess ? "text-emerald-600" : (isError ? "text-[#d9534f]" : "text-[#2a94f4]");
  const slipText = isSuccess ? "DONE!" : (isError ? "####" : "INFO");
  const okText = isError ? "TRY AGAIN" : "OK";

  return _openCustomDialog({
    title,
    titleColor,
    slipText,
    message: cleanMsg,
    okText,
    showCancel: false
  });
}

function showCustomConfirm(message, title = "HEY! ARE YOU SURE?", okText = "YES, PROCEED") {
  return _openCustomDialog({
    title,
    titleColor: "text-[#d9534f]",
    slipText: "????",
    message,
    okText,
    showCancel: true
  });
}

window.alert = (msg) => {
  showCustomAlert(msg);
};

// ==========================================
// INITIALIZATION
// ==========================================
document.addEventListener("DOMContentLoaded", () => {
  checkAuth();
});

function getAuthHeaders() {
  return {
    "Content-Type": "application/json",
    "Authorization": `Bearer ${authToken}`
  };
}

// ==========================================
// AUTHENTICATION
// ==========================================
function showLoginModal() {
  const u = document.getElementById("login-username");
  const p = document.getElementById("login-password");
  if (u) u.value = "";
  if (p) p.value = "";
  document.getElementById("login-modal").classList.remove("hidden");
  document.getElementById("login-error").classList.add("hidden");
}

function hideLoginModal() {
  document.getElementById("login-modal").classList.add("hidden");
}

function toggleAuthMode(mode) {
  const signInEl = document.getElementById("auth-signin-fields");
  const regEl = document.getElementById("auth-register-fields");
  const errBox = document.getElementById("login-error");
  if (errBox) errBox.classList.add("hidden");
  const isReg = mode === "register";
  if (signInEl) signInEl.classList.toggle("hidden", isReg);
  if (regEl) regEl.classList.toggle("hidden", !isReg);
}

async function handleRegister() {
  const full_name = (document.getElementById("reg-fullname")?.value || "").trim();
  const username = (document.getElementById("reg-username")?.value || "").trim();
  const email = (document.getElementById("reg-email")?.value || "").trim();
  const password = (document.getElementById("reg-password")?.value || "").trim();
  const errorBox = document.getElementById("login-error");
  const errorMsg = document.getElementById("login-error-msg");

  if (!username && !email) {
    if (errorMsg) errorMsg.textContent = "Please enter a username or email.";
    if (errorBox) errorBox.classList.remove("hidden");
    return;
  }
  if (password.length < 4) {
    if (errorMsg) errorMsg.textContent = "Password must be at least 4 characters.";
    if (errorBox) errorBox.classList.remove("hidden");
    return;
  }

  try {
    const res = await fetch("/api/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ full_name, username: username || email.split("@")[0], email, password })
    });
    const data = await res.json();
    if (res.ok && data.success) {
      authToken = data.token;
      currentLoggedInUser = data.user || { username };
      sessionStorage.setItem("profilent_mail_token", authToken);
      updateNavbarUserPill();
      hideLoginModal();
      switchTab("compose");
      initApp();
    } else {
      if (errorMsg) errorMsg.textContent = data.detail || "Registration failed.";
      if (errorBox) errorBox.classList.remove("hidden");
    }
  } catch (err) {
    if (errorMsg) errorMsg.textContent = "Could not connect to server: " + err.message;
    if (errorBox) errorBox.classList.remove("hidden");
  }
}

async function handleLogin() {
  const username = document.getElementById("login-username").value.trim();
  const password = document.getElementById("login-password").value.trim();
  const errorBox = document.getElementById("login-error");
  const errorMsg = document.getElementById("login-error-msg");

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
      hideLoginModal();
      switchTab("compose");
      initApp();
    } else {
      errorMsg.textContent = data.detail || "Invalid username or password.";
      errorBox.classList.remove("hidden");
    }
  } catch (err) {
    errorMsg.textContent = "Could not connect to server: " + err.message;
    errorBox.classList.remove("hidden");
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
      switchTab("compose");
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

// ==========================================
// APP INITIALIZATION
// ==========================================
async function initApp() {
  await Promise.all([
    loadSenders(),
    loadContacts(),
    loadGroups(),
    loadTimezones(),
    loadDashboardData(),
    loadNgrokStatus(),
    loadScheduledJobs(),
    loadBouncedSet()
  ]);
  loadCampaignItems();
  if (!_iconsInitialized) {
    refreshIcons();
    _iconsInitialized = true;
  }
  updateNavSlidingPill();
}

// ==========================================
// NAVIGATION TABS & SIDEBAR
// ==========================================
function toggleSidebar() {
  const sidebar = document.getElementById("app-sidebar");
  if (sidebar) {
    sidebar.classList.toggle("hidden");
  }
}

function _restoreEmbeddedTabsToMain() {
  const mainEl = document.querySelector("main");
  if (!mainEl) return;
  const dashEl = document.getElementById("tab-content-dashboard");
  const contactsEl = document.getElementById("tab-content-contacts");
  if (dashEl && dashEl.parentElement !== mainEl) {
    dashEl.classList.add("hidden");
    mainEl.appendChild(dashEl);
  }
  if (contactsEl && contactsEl.parentElement !== mainEl) {
    contactsEl.classList.add("hidden");
    mainEl.appendChild(contactsEl);
  }
}

function switchMasterSubTab(subName) {
  _restoreEmbeddedTabsToMain();

  const overviewEl = document.getElementById("master-sub-overview");
  const mailmergeHost = document.getElementById("master-sub-mailmerge");
  const contactsHost = document.getElementById("master-sub-contacts");
  const sendersEl = document.getElementById("master-sub-senders");
  const bouncedEl = document.getElementById("master-sub-bounced");
  const validatedEl = document.getElementById("master-sub-validated");
  const usersEl = document.getElementById("master-sub-users");

  [overviewEl, mailmergeHost, contactsHost, sendersEl, bouncedEl, validatedEl, usersEl].forEach(el => {
    if (el) el.classList.add("hidden");
  });

  document.querySelectorAll(".master-sub-btn").forEach(btn => {
    btn.classList.remove("is-active", "text-white", "font-semibold");
    btn.classList.add("bg-gray-100", "text-gray-700", "font-medium");
  });

  const activeBtn = document.getElementById(`master-sub-btn-${subName}`);
  if (activeBtn) {
    activeBtn.classList.remove("bg-gray-100", "text-gray-700", "font-medium");
    activeBtn.classList.add("is-active", "text-white", "font-semibold");
  }
  requestAnimationFrame(updateMasterSlidingPill);

  const _animateShow = (el) => {
    if (!el) return;
    el.classList.remove("hidden", "tab-motion-in");
    void el.offsetWidth;
    el.classList.add("tab-motion-in");
  };

  if (subName === "overview") {
    _animateShow(overviewEl);
    loadMasterDashboard();
  } else if (subName === "mailmerge") {
    const dashEl = document.getElementById("tab-content-dashboard");
    if (mailmergeHost && dashEl) {
      mailmergeHost.appendChild(dashEl);
      dashEl.classList.remove("hidden");
      _animateShow(mailmergeHost);
    }
    loadDashboardData();
  } else if (subName === "contacts") {
    const contactsEl = document.getElementById("tab-content-contacts");
    if (contactsHost && contactsEl) {
      contactsHost.appendChild(contactsEl);
      contactsEl.classList.remove("hidden");
      _animateShow(contactsHost);
    }
    if (_contactsDirty) renderContactsTable();
  } else if (subName === "senders") {
    _animateShow(sendersEl);
    loadSenders();
  } else if (subName === "users") {
    _animateShow(usersEl);
    loadUsers();
  } else if (subName === "bounced") {
    _animateShow(bouncedEl);
    loadMasterDashboard();
  } else if (subName === "validated") {
    _animateShow(validatedEl);
    loadMasterDashboard();
  }
  refreshIcons();
}

function updateMasterSlidingPill() {
  const pill = document.getElementById("master-sliding-pill");
  const nav = document.getElementById("master-sub-tabs-nav");
  if (!pill || !nav) return;
  const activeBtn = nav.querySelector(".master-sub-btn.is-active");
  if (!activeBtn || nav.offsetParent === null) {
    pill.style.opacity = "0";
    return;
  }
  pill.style.width = `${activeBtn.offsetWidth}px`;
  pill.style.height = `${activeBtn.offsetHeight}px`;
  pill.style.transform = `translate(${activeBtn.offsetLeft}px, ${activeBtn.offsetTop}px)`;
  pill.style.opacity = "1";
}

function updateNavSlidingPill() {
  const pill = document.getElementById("nav-sliding-pill");
  const nav = document.getElementById("main-navbar-tabs");
  if (!pill || !nav) return;
  const activeBtn = nav.querySelector(".nav-pill-btn.active");
  if (!activeBtn) {
    pill.style.opacity = "0";
    return;
  }
  pill.style.width = `${activeBtn.offsetWidth}px`;
  pill.style.transform = `translateX(${activeBtn.offsetLeft}px)`;
  pill.style.opacity = "1";
}

window.addEventListener("resize", () => {
  updateNavSlidingPill();
  updateMasterSlidingPill();
});

let masterUnlocked = false;

let _masterNotifyTimer = null;
function notifyMasterDashboard(message, options = {}) {
  const toast = document.getElementById("master-notify-toast");
  const textEl = document.getElementById("master-notify-text");
  const dot = document.getElementById("master-notify-dot");
  const masterBtn = document.getElementById("tab-btn-master");
  const shouldBlink = options.blink !== false && !/^deleted\b/i.test((message || "").trim());
  if (textEl) textEl.textContent = message || "Changes saved";
  if (toast) {
    toast.classList.remove("hidden", "opacity-0");
    toast.classList.add("animate-fadeIn");
  }
  if (dot) dot.classList.remove("hidden");
  if (masterBtn) {
    masterBtn.classList.toggle("master-btn-blink", shouldBlink);
  }
  refreshIcons();

  if (_masterNotifyTimer) clearTimeout(_masterNotifyTimer);
  _masterNotifyTimer = setTimeout(() => {
    if (toast) toast.classList.add("hidden");
    if (dot) dot.classList.add("hidden");
    if (masterBtn) masterBtn.classList.remove("master-btn-blink");
  }, 3000);
}

function openMasterLoginModal() {
  const u = document.getElementById("master-login-username");
  const p = document.getElementById("master-login-password");
  const err = document.getElementById("master-login-error");
  if (u) u.value = "";
  if (p) p.value = "";
  if (err) err.classList.add("hidden");
  const modal = document.getElementById("modal-master-login");
  if (modal) modal.classList.remove("hidden");
  refreshIcons();
  if (u) setTimeout(() => u.focus(), 50);
}

function closeMasterLoginModal() {
  const modal = document.getElementById("modal-master-login");
  if (modal) modal.classList.add("hidden");
}

async function handleMasterLogin() {
  const username = (document.getElementById("master-login-username")?.value || "").trim();
  const password = (document.getElementById("master-login-password")?.value || "").trim();
  const errBox = document.getElementById("master-login-error");
  const errMsg = document.getElementById("master-login-error-msg");

  try {
    const res = await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password })
    });
    const data = await res.json();
    if (res.ok && data.success) {
      authToken = data.token;
      sessionStorage.setItem("profilent_mail_token", authToken);
      masterUnlocked = true;
      closeMasterLoginModal();
      switchTab("master");
    } else {
      if (errMsg) errMsg.textContent = data.detail || "Invalid username or password.";
      if (errBox) errBox.classList.remove("hidden");
    }
  } catch (err) {
    if (errMsg) errMsg.textContent = "Could not connect to server: " + err.message;
    if (errBox) errBox.classList.remove("hidden");
  }
}

function switchTab(tabName) {
  if (tabName === "master" && !masterUnlocked) {
    openMasterLoginModal();
    return;
  }
  if (tabName !== "master") {
    masterUnlocked = false;
  }
  const masterBtn = document.getElementById("tab-btn-master");
  const backCampBtn = document.getElementById("tab-btn-back-campaign");
  if (masterBtn && backCampBtn) {
    if (tabName === "master") {
      masterBtn.classList.add("hidden");
      backCampBtn.classList.remove("hidden");
      backCampBtn.classList.add("active");
    } else {
      backCampBtn.classList.add("hidden");
      backCampBtn.classList.remove("active");
      masterBtn.classList.remove("hidden");
    }
  }
  const adminNav = document.getElementById("admin-navbar-menu");
  const adminDrop = document.getElementById("admin-dropdown-menu");
  if (adminNav) {
    if (tabName === "master") adminNav.classList.remove("hidden");
    else adminNav.classList.add("hidden");
  }
  if (adminDrop) adminDrop.classList.add("hidden");
  _restoreEmbeddedTabsToMain();
  document.querySelectorAll(".tab-view").forEach(el => el.classList.add("hidden"));
  document.querySelectorAll(".tab-btn").forEach(el => el.classList.remove("active"));

  const activeContent = document.getElementById(`tab-content-${tabName}`);
  const activeBtn = document.getElementById(`tab-btn-${tabName}`);

  if (activeContent) {
    activeContent.classList.remove("hidden", "tab-motion-in");
    void activeContent.offsetWidth;
    activeContent.classList.add("tab-motion-in");
  }
  if (activeBtn) {
    activeBtn.classList.add("active");
  }
  requestAnimationFrame(updateNavSlidingPill);

  // Close mobile sidebar drawer on selection
  const sidebar = document.getElementById("app-sidebar");
  if (sidebar && window.innerWidth < 1024 && !sidebar.classList.contains("hidden")) {
    sidebar.classList.add("hidden");
  }

  if (tabName === "dashboard") loadDashboardData();
  if (tabName === "master") switchMasterSubTab("overview");
  if (tabName === "contacts" && _contactsDirty) {
    renderContactsTable();
  }
}

// ==========================================
// SENDER (FROM) MANAGEMENT
// ==========================================
function getCampaignName() {
  const el = document.getElementById("sidebar-campaign-name");
  return el ? el.value.trim() : "";
}

function getLockedSenderMap(excludeCampaignId) {
  const locked = new Map();
  if (Array.isArray(campaignItems)) {
    campaignItems.forEach(c => {
      if (c.isActive && c.id !== excludeCampaignId && Array.isArray(c.senderIds)) {
        c.senderIds.forEach(sid => {
          if (!locked.has(sid)) {
            locked.set(sid, c.name || "Active Campaign");
          }
        });
      }
    });
  }
  if (Array.isArray(currentScheduledJobs)) {
    currentScheduledJobs.forEach(j => {
      if ((j.status === "scheduled" || j.status === "in_progress") && Array.isArray(j.sender_ids)) {
        const label = `Scheduled: ${j.session_name || j.group_name || j.id}`;
        j.sender_ids.forEach(sid => {
          if (!locked.has(sid)) {
            locked.set(sid, label);
          }
        });
      }
    });
  }
  return locked;
}

function getSelectedSenderIds() {
  const checked = Array.from(document.querySelectorAll(".compose-sender-check:checked:not(:disabled)")).map(cb => cb.value);
  if (checked.length > 0) return checked;
  const lockedMap = getLockedSenderMap(activeCampaignItemId);
  const firstUnlocked = currentSenders.find(s => !lockedMap.has(s.id));
  return firstUnlocked ? [firstUnlocked.id] : [];
}

function getSenderBatchLimits() {
  const limits = {};
  getSelectedSenderIds().forEach(id => {
    const inp = document.getElementById(`compose-sender-limit-${id}`);
    if (inp && inp.value) {
      const val = parseInt(inp.value, 10);
      if (val > 0) limits[id] = val;
    }
  });
  return limits;
}

function toggleAllComposeSenders() {
  const boxes = Array.from(document.querySelectorAll(".compose-sender-check:not(:disabled)"));
  if (boxes.length === 0) return;
  const allChecked = boxes.every(cb => cb.checked);
  boxes.forEach(cb => { cb.checked = !allChecked; });
  onComposeSenderCheckChanged();
}

function toggleSenderDropdown(e) {
  if (e) e.stopPropagation();
  const menu = document.getElementById("sender-dropdown-menu");
  if (menu) menu.classList.toggle("hidden");
}

document.addEventListener("click", (e) => {
  const wrapper = document.getElementById("sender-dropdown-wrapper");
  const menu = document.getElementById("sender-dropdown-menu");
  if (menu && !menu.classList.contains("hidden") && wrapper && !wrapper.contains(e.target)) {
    menu.classList.add("hidden");
  }
});

function updateComposeSendersSelectedCount() {
  const badge = document.getElementById("compose-senders-selected-count");
  const labelEl = document.getElementById("sender-dropdown-label");
  const checkedBoxes = Array.from(document.querySelectorAll(".compose-sender-check:checked:not(:disabled)"));
  const count = checkedBoxes.length;
  if (badge) badge.textContent = `${count} selected`;
  if (labelEl) {
    if (count === 0) {
      labelEl.textContent = "Select available senders...";
    } else if (count === 1) {
      const sObj = currentSenders.find(s => s.id === checkedBoxes[0].value);
      labelEl.textContent = sObj ? (sObj.display_name || sObj.email) : "1 sender selected";
    } else {
      const names = checkedBoxes.map(cb => {
        const sObj = currentSenders.find(s => s.id === cb.value);
        return sObj ? (sObj.display_name || sObj.email) : cb.value;
      });
      labelEl.textContent = names.join(", ");
    }
  }
}

function onComposeSenderCheckChanged() {
  updateComposeSendersSelectedCount();
  checkSenderPasswordPrompt();
}

function renderComposeSendersList() {
  const container = document.getElementById("compose-senders-list");
  if (!container) return;

  const activeCamp = activeCampaignItemId
    ? (campaignItems.find(c => c.id === activeCampaignItemId) || (pendingCampaignItem && pendingCampaignItem.id === activeCampaignItemId ? pendingCampaignItem : null))
    : null;
  const lockedMap = getLockedSenderMap(activeCampaignItemId);
  const prevChecked = new Set(Array.from(document.querySelectorAll(".compose-sender-check:checked")).map(cb => cb.value));
  const prevLimits = {};
  currentSenders.forEach(s => {
    const el = document.getElementById(`compose-sender-limit-${s.id}`);
    if (el && el.value) prevLimits[s.id] = el.value;
  });

  container.innerHTML = "";
  const availableSenders = currentSenders.filter(s => !lockedMap.has(s.id));

  if (availableSenders.length === 0) {
    container.innerHTML = `<div class="px-3 py-2 text-[11px] text-slate-400 text-center">No available senders — all senders are currently in use by active campaigns.</div>`;
    updateComposeSendersSelectedCount();
    return;
  }

  let firstUnlockedAssigned = false;

  availableSenders.forEach(s => {
    let isChecked = false;
    if (activeCamp && Array.isArray(activeCamp.senderIds)) {
      isChecked = activeCamp.senderIds.includes(s.id);
    } else if (prevChecked.size > 0) {
      isChecked = prevChecked.has(s.id);
    } else if (!firstUnlockedAssigned) {
      isChecked = true;
      firstUnlockedAssigned = true;
    }

    const savedLimit = prevLimits[s.id] || "";
    const row = document.createElement("label");
    row.className = "flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg hover:bg-blue-50/70 text-xs cursor-pointer transition";
    row.innerHTML = `
      <div class="flex items-center space-x-2 min-w-0">
        <input type="checkbox" class="compose-sender-check rounded text-[#2a94f4]" value="${s.id}" ${isChecked ? "checked" : ""} onchange="onComposeSenderCheckChanged()">
        <span class="font-medium text-slate-800 truncate">${escapeHtml(s.display_name || s.email)}</span>
        <span class="text-[10px] text-slate-400 flex-shrink-0">(${s.sent_today || 0}/${s.max_emails})</span>
      </div>
      <input type="number" id="compose-sender-limit-${s.id}" value="${savedLimit}" min="1" max="10000" placeholder="Max" title="Set number of mails this sender sends in this campaign" onclick="event.stopPropagation()" class="w-14 bg-white border border-slate-200 rounded-md px-1.5 py-0.5 text-[10px] text-center font-semibold focus:outline-none focus:border-[#2a94f4]">
    `;
    container.appendChild(row);
  });
  updateComposeSendersSelectedCount();
}

async function loadSenders() {
  try {
    const res = await fetch("/api/senders", { headers: getAuthHeaders() });
    if (!res.ok) return;
    currentSenders = await res.json();

    renderComposeSendersList();

    const badge = document.getElementById("badge-sender-count");
    if (badge) badge.textContent = currentSenders.length;

    renderSendersCards();
    renderCampaignItems();
    checkSenderPasswordPrompt();
  } catch (err) {
    console.error("Failed to load senders:", err);
  }
}

function checkSenderPasswordPrompt() {
  const pwdRow = document.getElementById("sender-pwd-prompt-row");
  if (!pwdRow) return;
  const selectedIds = getSelectedSenderIds();
  const needsPwd = selectedIds.some(id => {
    const s = currentSenders.find(x => x.id === id);
    return s && !s.has_password;
  });
  if (needsPwd) {
    pwdRow.classList.remove("hidden");
  } else {
    pwdRow.classList.add("hidden");
  }
}

function renderSendersCards() {
  const container = document.getElementById("senders-cards-container");
  if (!container) return;
  container.innerHTML = "";

  currentSenders.forEach(s => {
    const sent = s.sent_today || 0;
    const max = s.max_emails || 200;
    const pct = Math.min(100, Math.round((sent / max) * 100));
    const isLimitReached = sent >= max;

    const card = document.createElement("div");
    card.className = "bg-white p-3.5 rounded-xl border border-slate-200/90 shadow-[0_1px_2px_rgba(15,23,42,0.03)] space-y-2.5";
    card.innerHTML = `
      <div class="flex items-start justify-between">
        <div class="flex items-center space-x-2.5">
          <div class="w-9 h-9 rounded-full bg-blue-100 text-[#2a94f4] flex items-center justify-center font-bold">
            ${s.display_name ? s.display_name[0].toUpperCase() : 'S'}
          </div>
          <div>
            <h4 class="font-bold text-sm text-gray-800">${s.display_name}</h4>
            <p class="text-xs text-gray-500 font-mono">${s.email}</p>
          </div>
        </div>
        <span class="text-[10px] uppercase font-bold px-2 py-0.5 rounded-full ${isLimitReached ? 'bg-red-100 text-red-800' : 'bg-emerald-100 text-emerald-800'}">
          ${isLimitReached ? 'Limit Reached' : 'Active'}
        </span>
      </div>

      <!-- Quota progress -->
      <div class="space-y-1">
        <div class="flex justify-between text-xs text-gray-600">
          <span>Daily Quota</span>
          <span class="font-semibold">${sent} / ${max} sent</span>
        </div>
        <div class="w-full bg-gray-200 rounded-full h-2">
          <div class="bg-[#2a94f4] h-2 rounded-full" style="width: ${pct}%"></div>
        </div>
      </div>

      <!-- Config details -->
      <div class="text-[11px] text-gray-500 space-y-0.5 border-t pt-2">
        <div>SMTP: <span class="font-mono text-gray-700">${s.smtp_server}:${s.smtp_port}</span></div>
        <div>IMAP: <span class="font-mono text-gray-700">${s.imap_server}:${s.imap_port} (${s.sent_folder})</span></div>
        <div>Password: <span class="text-gray-700">${s.has_password ? '•••••••• (Configured)' : '<b class="text-amber-600">Needs Password</b>'}</span></div>
      </div>

      <!-- Manual Daily Limit Setter -->
      <div class="bg-blue-50/70 p-2 rounded border border-blue-100 flex items-center justify-between text-xs">
        <span class="font-semibold text-blue-900">Manual Daily Limit:</span>
        <div class="flex items-center space-x-1.5">
          <input type="number" id="limit-input-${s.id}" value="${max}" min="1" max="10000" class="w-16 bg-white border border-blue-300 rounded px-1.5 py-0.5 text-xs text-center font-bold">
          <button onclick="saveSenderLimitManually('${s.id}')" class="px-2 py-0.5 bg-[#2a94f4] hover:bg-[#1b82e2] text-white rounded text-[11px] font-semibold shadow-2xs">Set</button>
        </div>
      </div>

      <!-- Actions -->
      <div class="pt-2 flex items-center justify-between border-t text-xs">
        <button onclick="testSenderById('${s.id}')" class="text-[#2a94f4] hover:underline flex items-center space-x-1">
          <i data-lucide="plug" class="w-3.5 h-3.5"></i>
          <span>Test SMTP</span>
        </button>
        <div class="flex items-center space-x-3">
          <button onclick="openEditSenderModal('${s.id}')" class="text-gray-600 hover:text-gray-900 font-medium">Edit</button>
          <button onclick="removeSenderById('${s.id}')" class="text-red-600 hover:text-red-800 font-medium">Remove</button>
        </div>
      </div>
    `;
    container.appendChild(card);
  });
  refreshIcons(container);
}

async function saveSenderLimitManually(senderId) {
  const input = document.getElementById(`limit-input-${senderId}`);
  const max_emails = parseInt(input.value);
  if (!max_emails || max_emails <= 0) {
    alert("Please enter a valid positive daily email limit.");
    return;
  }
  try {
    const res = await fetch(`/api/senders/${senderId}/limit`, {
      method: "PUT",
      headers: getAuthHeaders(),
      body: JSON.stringify({ max_emails })
    });
    if (res.ok) {
      await loadSenders();
    } else {
      alert("Failed to update daily limit.");
    }
  } catch (err) {
    alert("Error updating daily limit: " + err.message);
  }
}

function openAddSenderModal() {
  document.getElementById("modal-sender-title").textContent = "Add Sender Email Account";
  document.getElementById("sender-modal-id").value = "";
  document.getElementById("sender-modal-email").value = "";
  document.getElementById("sender-modal-display").value = "";
  document.getElementById("sender-modal-smtp-server").value = "smtp.hostinger.com";
  document.getElementById("sender-modal-smtp-port").value = "465";
  document.getElementById("sender-modal-imap-server").value = "imap.hostinger.com";
  document.getElementById("sender-modal-imap-port").value = "993";
  document.getElementById("sender-modal-sent-folder").value = "INBOX.Sent";
  document.getElementById("sender-modal-max").value = "200";
  document.getElementById("sender-modal-password").value = "";
  const sigInp = document.getElementById("sender-modal-signature");
  if (sigInp) sigInp.value = "";
  document.getElementById("sender-test-feedback").classList.add("hidden");
  document.getElementById("modal-sender").classList.remove("hidden");
}

function openEditSenderModal(senderId) {
  const s = currentSenders.find(x => x.id === senderId);
  if (!s) return;
  document.getElementById("modal-sender-title").textContent = "Update Sender Email Account";
  document.getElementById("sender-modal-id").value = s.id;
  document.getElementById("sender-modal-email").value = s.email;
  document.getElementById("sender-modal-display").value = s.display_name || "";
  document.getElementById("sender-modal-smtp-server").value = s.smtp_server || "smtp.hostinger.com";
  document.getElementById("sender-modal-smtp-port").value = s.smtp_port || 465;
  document.getElementById("sender-modal-imap-server").value = s.imap_server || "imap.hostinger.com";
  document.getElementById("sender-modal-imap-port").value = s.imap_port || 993;
  document.getElementById("sender-modal-sent-folder").value = s.sent_folder || "INBOX.Sent";
  document.getElementById("sender-modal-max").value = s.max_emails || 200;
  document.getElementById("sender-modal-password").value = "";
  const sigInp = document.getElementById("sender-modal-signature");
  if (sigInp) sigInp.value = s.signature || "";
  document.getElementById("sender-test-feedback").classList.add("hidden");
  document.getElementById("modal-sender").classList.remove("hidden");
}

function closeSenderModal() {
  document.getElementById("modal-sender").classList.add("hidden");
}

async function saveSenderFromModal() {
  const id = document.getElementById("sender-modal-id").value;
  const email = document.getElementById("sender-modal-email").value.trim();
  const display_name = document.getElementById("sender-modal-display").value.trim();
  const smtp_server = document.getElementById("sender-modal-smtp-server").value.trim();
  const smtp_port = parseInt(document.getElementById("sender-modal-smtp-port").value) || 465;
  const imap_server = document.getElementById("sender-modal-imap-server").value.trim();
  const imap_port = parseInt(document.getElementById("sender-modal-imap-port").value) || 993;
  const sent_folder = document.getElementById("sender-modal-sent-folder").value.trim();
  const max_emails = parseInt(document.getElementById("sender-modal-max").value) || 200;
  const password = document.getElementById("sender-modal-password").value.trim();
  const signature = (document.getElementById("sender-modal-signature")?.value || "").trim();

  if (!email || !email.includes("@")) {
    alert("Please enter a valid email address.");
    return;
  }

  const payload = {
    email, display_name, smtp_server, smtp_port, imap_server, imap_port, sent_folder, max_emails, signature
  };
  if (password) payload.password = password;

  try {
    let res;
    if (id) {
      res = await fetch(`/api/senders/${id}`, {
        method: "PUT",
        headers: getAuthHeaders(),
        body: JSON.stringify(payload)
      });
    } else {
      payload.password = password;
      res = await fetch("/api/senders", {
        method: "POST",
        headers: getAuthHeaders(),
        body: JSON.stringify(payload)
      });
    }

    if (res.ok) {
      closeSenderModal();
      await loadSenders();
    } else {
      const err = await res.json();
      alert("Error saving sender: " + (err.detail || "Unknown error"));
    }
  } catch (err) {
    alert("Request failed: " + err.message);
  }
}

async function removeSenderById(senderId) {
  if (!(await showCustomConfirm("Are you sure you want to remove this sender account?", "HEY! ARE YOU SURE?", "REMOVE"))) return;
  try {
    const res = await fetch(`/api/senders/${senderId}`, {
      method: "DELETE",
      headers: getAuthHeaders()
    });
    if (res.ok) {
      await loadSenders();
    } else {
      alert("Failed to delete sender.");
    }
  } catch (err) {
    alert("Error: " + err.message);
  }
}

function openBulkSendersModal() {
  const tbody = document.getElementById("bulk-senders-tbody");
  if (tbody) {
    tbody.innerHTML = "";
    addBulkSenderRow();
    addBulkSenderRow();
  }
  document.getElementById("modal-bulk-senders").classList.remove("hidden");
}

function closeBulkSendersModal() {
  document.getElementById("modal-bulk-senders").classList.add("hidden");
}

function addBulkSenderRow() {
  const tbody = document.getElementById("bulk-senders-tbody");
  if (!tbody) return;
  const tr = document.createElement("tr");
  tr.innerHTML = `
    <td class="px-2 py-1.5"><input type="email" class="bulk-s-email w-full border rounded px-2 py-1 text-xs" placeholder="sender@domain.com"></td>
    <td class="px-2 py-1.5"><input type="text" class="bulk-s-name w-full border rounded px-2 py-1 text-xs" placeholder="Name"></td>
    <td class="px-2 py-1.5"><input type="password" class="bulk-s-pwd w-full border rounded px-2 py-1 text-xs" placeholder="App password"></td>
    <td class="px-2 py-1.5"><input type="number" class="bulk-s-limit w-full border rounded px-2 py-1 text-xs text-center font-bold" value="50" min="1" max="10000"></td>
    <td class="px-2 py-1.5 text-center"><button type="button" onclick="this.closest('tr').remove()" class="text-red-500 hover:text-red-700 font-bold">&times;</button></td>
  `;
  tbody.appendChild(tr);
}

async function saveBulkSenders() {
  const smtp_server = document.getElementById("bulk-smtp-server").value.trim() || "smtp.hostinger.com";
  const smtp_port = parseInt(document.getElementById("bulk-smtp-port").value, 10) || 465;
  const imap_server = document.getElementById("bulk-imap-server").value.trim() || "imap.hostinger.com";
  const imap_port = parseInt(document.getElementById("bulk-imap-port").value, 10) || 993;

  const rows = Array.from(document.querySelectorAll("#bulk-senders-tbody tr"));
  const senders = [];
  rows.forEach(tr => {
    const email = tr.querySelector(".bulk-s-email").value.trim();
    if (!email) return;
    senders.push({
      email,
      display_name: tr.querySelector(".bulk-s-name").value.trim() || email.split("@")[0],
      password: tr.querySelector(".bulk-s-pwd").value.trim(),
      max_emails: parseInt(tr.querySelector(".bulk-s-limit").value, 10) || 50,
      smtp_server,
      smtp_port,
      imap_server,
      imap_port,
      sent_folder: "INBOX.Sent",
      is_active: true
    });
  });

  if (senders.length === 0) {
    alert("Please enter at least one sender email.");
    return;
  }

  try {
    const res = await fetch("/api/senders/bulk", {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({ senders })
    });
    const data = await res.json();
    if (res.ok && data.success) {
      closeBulkSendersModal();
      await loadSenders();
      alert(`✅ Added ${data.added_count} sender(s) successfully!`);
    } else {
      alert(data.detail || "Failed to add senders.");
    }
  } catch (err) {
    alert("Error saving senders: " + err.message);
  }
}

async function testModalSenderConnection() {
  const email = document.getElementById("sender-modal-email").value.trim();
  const password = document.getElementById("sender-modal-password").value.trim();
  const feedback = document.getElementById("sender-test-feedback");

  if (!password) {
    feedback.className = "text-xs p-2 rounded bg-amber-50 text-amber-800 border border-amber-200";
    feedback.textContent = "Please enter the password in the password field to test.";
    feedback.classList.remove("hidden");
    return;
  }

  feedback.className = "text-xs p-2 rounded bg-blue-50 text-blue-800 border border-blue-200";
  feedback.textContent = "Connecting to SMTP server and validating credentials...";
  feedback.classList.remove("hidden");

  // If sender already exists
  const id = document.getElementById("sender-modal-id").value;
  try {
    if (id) {
      const res = await fetch(`/api/senders/${id}/test`, {
        method: "POST",
        headers: getAuthHeaders(),
        body: JSON.stringify({ password })
      });
      const data = await res.json();
      if (data.success) {
        feedback.className = "text-xs p-2 rounded bg-emerald-50 text-emerald-800 border border-emerald-200";
        feedback.textContent = "✅ " + data.message;
      } else {
        feedback.className = "text-xs p-2 rounded bg-red-50 text-red-800 border border-red-200";
        feedback.textContent = "❌ " + data.message;
      }
    } else {
      feedback.className = "text-xs p-2 rounded bg-amber-50 text-amber-800";
      feedback.textContent = "Please save the sender first, then test connection.";
    }
  } catch (err) {
    feedback.className = "text-xs p-2 rounded bg-red-50 text-red-800";
    feedback.textContent = "Error testing connection: " + err.message;
  }
}

async function testSenderById(senderId) {
  const pwd = prompt("Enter password for testing connection (leave blank if already saved):");
  try {
    const res = await fetch(`/api/senders/${senderId}/test`, {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({ password: pwd || "" })
    });
    const data = await res.json();
    alert(data.message);
  } catch (err) {
    alert("Connection test error: " + err.message);
  }
}

// ==========================================
// DRAFT & FORMATTING
// ==========================================
async function loadDraft() {
  try {
    const res = await fetch("/api/draft", { headers: getAuthHeaders() });
    if (!res.ok) return;
    const draft = await res.json();
    document.getElementById("compose-subject").value = draft.subject || "";
    setComposeBodyValue(draft.body || "");
    document.getElementById("compose-signature").value = draft.signature || "";
  } catch (err) {
    console.error("Failed to load draft:", err);
  }
}

function getComposeBodyValue() {
  const el = document.getElementById("compose-body");
  if (!el) return "";
  return el.tagName === "TEXTAREA" ? el.value : el.innerHTML;
}

function setComposeBodyValue(val) {
  const el = document.getElementById("compose-body");
  if (!el) return;
  const text = val || "";
  if (el.tagName === "TEXTAREA") {
    el.value = text;
  } else {
    const hasHtml = /<(p|div|br|b|strong|i|em|u|s|strike|ul|ol|li|a|span|font)\b/i.test(text);
    el.innerHTML = hasHtml ? text : escapeHtml(text).replace(/\r?\n/g, "<br>");
  }
}

async function discardCurrentDraft() {
  if (!(await showCustomConfirm("Clear subject and message body for this draft?", "DISCARD DRAFT?", "DISCARD"))) return;
  const subj = document.getElementById("compose-subject");
  if (subj) subj.value = "";
  setComposeBodyValue("");
  currentValidatedResults = null;
  const valPanel = document.getElementById("compose-validation-results");
  if (valPanel) valPanel.classList.add("hidden");
  const valBtn = document.getElementById("btn-validate-send");
  if (valBtn) valBtn.classList.remove("hidden");
  syncActiveCampaignFromInputs();
  setComposeStepUI(1);
}

async function saveCurrentDraft() {
  const subject = document.getElementById("compose-subject").value;
  const body = getComposeBodyValue();
  const signature = document.getElementById("compose-signature").value;

  try {
    const res = await fetch("/api/draft", {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({ subject, body, signature })
    });
    if (res.ok) {
      if (pendingCampaignItem && pendingCampaignItem.id === activeCampaignItemId) {
        campaignItems.unshift(pendingCampaignItem);
        pendingCampaignItem = null;
      }
      syncActiveCampaignFromInputs();
      alert("Draft saved successfully.");
      notifyMasterDashboard(`Saved "${getCampaignName() || "Campaign"}"`);
    }
  } catch (err) {
    alert("Failed to save draft: " + err.message);
  }
}

function formatDoc(cmd, val = null) {
  const editor = document.getElementById("compose-body");
  if (!editor) return;
  editor.focus();
  document.execCommand(cmd, false, val);
  syncActiveCampaignFromInputs();
}

function insertLinkPrompt() {
  const url = prompt("Enter link URL (e.g. https://profilent.digital):", "https://");
  if (!url) return;
  const editor = document.getElementById("compose-body");
  if (!editor) return;
  editor.focus();
  const sel = window.getSelection();
  if (sel && sel.rangeCount > 0 && !sel.isCollapsed) {
    document.execCommand("createLink", false, url);
  } else {
    document.execCommand("insertHTML", false, `<a href="${escapeHtml(url)}" target="_blank" style="color:#2a94f4;text-decoration:underline;">${escapeHtml(url)}</a>`);
  }
  syncActiveCampaignFromInputs();
}

function insertTag(field, tag) {
  if (field === "subject") {
    const el = document.getElementById("compose-subject");
    const start = el.selectionStart;
    const end = el.selectionEnd;
    el.setRangeText(tag, start, end, 'end');
    el.focus();
    syncActiveCampaignFromInputs();
  } else {
    const el = document.getElementById("compose-body");
    if (!el) return;
    el.focus();
    document.execCommand("insertText", false, tag);
    syncActiveCampaignFromInputs();
  }
}

// ==========================================
// RECEIVER (TO) MODES: Group vs Multiple vs Single
// ==========================================
let currentReceiverMode = "group";
let allGroups = [];
let allTimezones = [];
let uploadedCsvData = null;

function setReceiverMode(mode) {
  currentReceiverMode = "group";
  const groupBox = document.getElementById("receiver-group-box");
  const groupActions = document.getElementById("group-quick-actions");
  if (groupBox) groupBox.classList.remove("hidden");
  if (groupActions) groupActions.classList.remove("hidden");
}

const _multiToTextareaEl = document.getElementById("multiple-to-textarea");
if (_multiToTextareaEl) _multiToTextareaEl.addEventListener("input", updateMultipleCount);

function updateMultipleCount() {
  const ta = document.getElementById("multiple-to-textarea");
  const badge = document.getElementById("multiple-count-badge");
  if (!ta || !badge) return;
  const emails = parseEmailList(ta.value);
  badge.textContent = `${emails.length} recipients`;
  if (emails.length > 50) {
    badge.className = "font-semibold text-rose-600 bg-rose-50 px-2 py-0.5 rounded border border-rose-200";
  } else {
    badge.className = "font-semibold text-[#2a94f4] bg-blue-50 px-2 py-0.5 rounded border border-blue-100";
  }
}

function parseEmailList(rawText) {
  if (!rawText) return [];
  const tokens = rawText.split(/[\r\n,;]+/).map(s => s.trim().toLowerCase()).filter(s => s && s.includes("@"));
  return Array.from(new Set(tokens));
}

async function handleMultipleFileUpload(input) {
  const file = input && input.files ? input.files[0] : null;
  if (!file) return;
  const ext = (file.name.split(".").pop() || "").toLowerCase();
  const emailRegex = /[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}/g;
  let extracted = [];

  try {
    if (ext === "xlsx" || ext === "xls") {
      if (typeof XLSX === "undefined") {
        showCustomAlert("Excel parser is still loading. Please try again in a moment.", "LOADING");
        return;
      }
      const buf = await file.arrayBuffer();
      const wb = XLSX.read(buf, { type: "array" });
      wb.SheetNames.forEach(name => {
        const sheet = wb.Sheets[name];
        const rows = XLSX.utils.sheet_to_json(sheet, { header: 1, defval: "" });
        rows.forEach(row => {
          row.forEach(cell => {
            const matches = String(cell || "").match(emailRegex);
            if (matches) extracted.push(...matches.map(e => e.trim().toLowerCase()));
          });
        });
      });
    } else {
      const text = await file.text();
      const matches = text.match(emailRegex);
      if (matches) extracted = matches.map(e => e.trim().toLowerCase());
    }

    const textarea = document.getElementById("multiple-to-textarea");
    const existing = textarea ? parseEmailList(textarea.value) : [];
    const merged = Array.from(new Set([...existing, ...extracted]));
    if (textarea) {
      textarea.value = merged.join("\n");
      updateMultipleCountBadge();
    }
    if (extracted.length === 0) {
      showCustomAlert(`No valid email addresses found in "${file.name}".`, "NO EMAILS FOUND");
    }
  } catch (err) {
    showCustomAlert("Could not read file: " + err.message, "UPLOAD ERROR");
  } finally {
    input.value = "";
  }
}

function getSelectedRecipients() {
  if (currentReceiverMode === "group") {
    const select = document.getElementById("compose-group-select");
    const groupId = select ? select.value : null;
    const group = allGroups.find(g => g.id === groupId);
    if (!group || !group.contacts || group.contacts.length === 0) {
      alert("The selected group has no contacts. Please select a valid group or import contacts from CSV.");
      return null;
    }
    return group.contacts.map(c => ({
      email: c.email,
      first_name: c.first_name || "",
      last_name: c.last_name || "",
      company_name: c.company_name || "",
      job_title: c.job_title || "",
      website: c.website || ""
    }));
  } else if (currentReceiverMode === "single") {
    const email = document.getElementById("single-to-email").value.trim().toLowerCase();
    const first_name = document.getElementById("single-to-name").value.trim();
    const company_name = document.getElementById("single-to-company").value.trim();
    if (!email || !email.includes("@")) {
      alert("Please enter a valid recipient email in the 'Receiver (To)' field.");
      return null;
    }
    return [{ email, first_name, company_name }];
  } else {
    const text = document.getElementById("multiple-to-textarea").value;
    const emails = parseEmailList(text);
    if (emails.length === 0) {
      alert("Please enter or paste at least one recipient email address.");
      return null;
    }
    const contactsMap = {};
    allContacts.forEach(c => {
      contactsMap[c.email.toLowerCase()] = c;
    });

    return emails.map(e => {
      const match = contactsMap[e] || {};
      return {
        email: e,
        first_name: match.first_name || "",
        last_name: match.last_name || "",
        company_name: match.company_name || "",
        job_title: match.job_title || "",
        website: match.website || ""
      };
    });
  }
}

function quickSelectContacts(count) {
  if (allContacts.length === 0) {
    alert("No contacts found in contacts.csv");
    return;
  }
  const slice = allContacts.slice(0, count);
  const emails = slice.map(c => c.email).join("\n");
  document.getElementById("multiple-to-textarea").value = emails;
  setReceiverMode("multiple");
  updateMultipleCount();
}

// ==========================================
// PREVIEW EMAIL MODAL
// ==========================================
async function openPreviewModal() {
  const recipients = getSelectedRecipients();
  const sampleContact = (recipients && recipients.length > 0) ? recipients[0] : (allContacts[0] || {
    email: "john@partnersclean.com",
    first_name: "John",
    last_name: "Doe",
    company_name: "Partners Commercial Cleaning",
    job_title: "Director of Finance",
    website: "partnersclean.com"
  });

  const subject = document.getElementById("compose-subject").value;
  const body = getComposeBodyValue();
  const signature = document.getElementById("compose-signature").value;

  try {
    const res = await fetch("/api/draft/preview", {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({
        subject,
        body,
        signature,
        contact: sampleContact
      })
    });
    const data = await res.json();
    document.getElementById("preview-contact-tag").textContent = `${sampleContact.email} (${sampleContact.first_name || 'No Name'} • ${sampleContact.company_name || 'No Company'})`;
    document.getElementById("preview-rendered-subject").textContent = data.subject;
    document.getElementById("preview-rendered-body").innerHTML = data.preview_html;
    document.getElementById("modal-preview").classList.remove("hidden");
  } catch (err) {
    alert("Preview failed: " + err.message);
  }
}

function closePreviewModal() {
  document.getElementById("modal-preview").classList.add("hidden");
}

// ==========================================
// SENDING EXECUTION PATHS (Direct vs Validated)
// ==========================================

let bouncedEmailSet = new Set();

async function loadBouncedSet() {
  try {
    const res = await fetch("/api/bounced-set", { headers: getAuthHeaders() });
    if (res.ok) {
      const data = await res.json();
      bouncedEmailSet = new Set((data.emails || []).map(e => String(e).trim().toLowerCase()));
    }
  } catch (e) {}
}

// PATH 1: Direct Sent (Right directly to sent & saved in Dashboard)
async function triggerDirectSend() {
  let recipients = getSelectedRecipients();
  if (!recipients) return;

  if (bouncedEmailSet.size === 0) await loadBouncedSet();

  // Automatically reject previously bounced emails for faster execution & zero redundancy
  let bouncedRejectedCount = 0;
  if (bouncedEmailSet.size > 0) {
    const nonBounced = recipients.filter(r => !bouncedEmailSet.has((r.email || "").trim().toLowerCase()));
    bouncedRejectedCount = recipients.length - nonBounced.length;
    recipients = nonBounced;
  }

  if (recipients.length === 0) {
    showCustomAlert("All selected recipient emails were previously bounced and are automatically rejected.", "BOUNCED EMAILS REJECTED");
    return;
  }

  // Exclude any emails already flagged as invalid by the validator
  let excludedCount = 0;
  if (validatedInvalidEmails.size > 0) {
    const clean = recipients.filter(r => !validatedInvalidEmails.has((r.email || "").trim().toLowerCase()));
    excludedCount = recipients.length - clean.length;
    recipients = clean;
  }

  if (recipients.length === 0) {
    alert("All selected emails were filtered out as invalid by the Email Validator. No emails will be sent.");
    return;
  }

  const senderIds = getSelectedSenderIds();
  if (senderIds.length === 0) {
    alert("Please select at least one sender account.");
    return;
  }
  const dryRun = document.getElementById("check-dry-run").checked;
  const passwordInput = document.getElementById("compose-sender-password");
  const senderPasswords = {};
  if (passwordInput && passwordInput.value) {
    const pwdVal = passwordInput.value.trim();
    senderIds.forEach(id => { senderPasswords[id] = pwdVal; });
  }

  const notes = [];
  if (bouncedRejectedCount > 0) notes.push(`${bouncedRejectedCount} bounced rejected`);
  if (excludedCount > 0) notes.push(`${excludedCount} invalid excluded`);
  const skippedNote = notes.length > 0 ? ` (${notes.join(", ")})` : "";
  const promptMsg = dryRun
    ? `Run DRY RUN simulation for ${recipients.length} recipient(s) using ${senderIds.length} sender(s)?${skippedNote}`
    : `Send DIRECT emails to ${recipients.length} recipient(s) using ${senderIds.length} sender(s)?${skippedNote}`;

  if (!(await showCustomConfirm(promptMsg, "READY TO SEND?", "SEND NOW"))) return;

  await initiateSendingJob({
    type: "direct",
    recipients,
    senderIds,
    senderPasswords,
    dryRun
  });
}

// PATH 2: Email Validator -> Valid / Invalid -> Sent Validated
async function triggerValidateThenSend() {
  let recipients = getSelectedRecipients();
  if (!recipients) return;

  if (bouncedEmailSet.size === 0) await loadBouncedSet();
  if (bouncedEmailSet.size > 0) {
    const nonBounced = recipients.filter(r => !bouncedEmailSet.has((r.email || "").trim().toLowerCase()));
    const bouncedRejectedCount = recipients.length - nonBounced.length;
    recipients = nonBounced;
    if (recipients.length === 0) {
      showCustomAlert("All selected recipient emails were previously bounced and are automatically rejected.", "BOUNCED EMAILS REJECTED");
      return;
    }
    if (bouncedRejectedCount > 0) {
      notifyMasterDashboard(`Rejected ${bouncedRejectedCount} bounced email(s)`);
    }
  }

  const panel = document.getElementById("compose-validation-results");
  const tbody = document.getElementById("tbody-inline-validation");
  const validPill = document.getElementById("val-pill-valid");
  const invalidPill = document.getElementById("val-pill-invalid");
  const sendBtn = document.getElementById("btn-text-send-validated");
  const valBtn = document.getElementById("btn-validate-send");
  const origValBtnHtml = valBtn ? valBtn.innerHTML : "";

  if (valBtn) {
    valBtn.disabled = true;
    valBtn.classList.add("opacity-70", "cursor-wait");
    valBtn.innerHTML = `<i data-lucide="loader-2" class="w-3.5 h-3.5 animate-spin"></i><span>Validating...</span>`;
    refreshIcons();
  }

  panel.classList.remove("hidden");
  tbody.innerHTML = `<tr><td colspan="3" class="px-3 py-4 text-center text-gray-500">Checking DNS MX records & RFC syntax...</td></tr>`;

  try {
    const emails = recipients.map(r => r.email);
    const res = await fetch("/api/validate", {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({ emails, check_mx: true })
    });
    const data = await res.json();
    currentValidatedResults = data;
    (data.valid_emails || []).forEach(v => validatedInvalidEmails.delete((v.email || "").trim().toLowerCase()));
    (data.invalid_emails || []).forEach(v => validatedInvalidEmails.add((v.email || "").trim().toLowerCase()));

    if (validPill) validPill.textContent = `${data.valid_count} Valid`;
    if (invalidPill) invalidPill.textContent = `${data.invalid_count} Invalid`;
    const proceedBtn = document.getElementById("btn-proceed-to-draft");
    if (sendBtn) sendBtn.textContent = `Open Draft (${data.valid_count})`;
    if (proceedBtn) proceedBtn.classList.toggle("hidden", !(data.valid_count > 0));

    tbody.innerHTML = "";
    const validOnlyResults = (data.all_results || []).filter(item => item.is_valid);
    if (validOnlyResults.length === 0) {
      tbody.innerHTML = `<tr><td colspan="3" class="px-3 py-4 text-center text-slate-500">All invalid emails were removed. No valid emails remain.</td></tr>`;
    } else {
      validOnlyResults.forEach(item => {
        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td class="px-3 py-2 font-mono text-gray-900">${item.email}</td>
          <td class="px-3 py-2">
            <span class="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-semibold bg-emerald-100 text-emerald-800">
              VALID
            </span>
          </td>
          <td class="px-3 py-2 text-gray-500">${item.reason} ${item.mx_records.length ? '(' + item.mx_records.join(', ') + ')' : ''}</td>
        `;
        tbody.appendChild(tr);
      });
    }

    if (panel) {
      setTimeout(() => panel.scrollIntoView({ behavior: "smooth", block: "nearest" }), 60);
    }
    if (valBtn && data.valid_count > 0) {
      valBtn.classList.add("hidden");
    }

    // Commit validated emails to DB + separate Validated Group in background without blocking Draft UI
    (async () => {
      try {
        let activeGroupId = null;
        let activeGroupName = null;
        if (currentReceiverMode === "group") {
          activeGroupId = document.getElementById("compose-group-select").value || null;
          const g = allGroups.find(x => x.id === activeGroupId);
          if (g) activeGroupName = g.name;
        }

        await fetch("/api/validate/commit", {
          method: "POST",
          headers: getAuthHeaders(),
          body: JSON.stringify({
            group_id: activeGroupId,
            group_name: activeGroupName,
            campaign_name: getCampaignName() || activeGroupName || "Validated Campaign",
            contacts: recipients,
            valid_emails: data.valid_emails || [],
            invalid_emails: data.invalid_emails || []
          })
        });

        await loadGroups();
        if (activeGroupId) {
          const sel = document.getElementById("compose-group-select");
          if (sel && allGroups.some(x => x.id === activeGroupId)) {
            sel.value = activeGroupId;
            onGroupSelected(activeGroupId);
          }
        }
        if (currentReceiverMode === "multiple" && (data.invalid_emails || []).length > 0) {
          const validEmails = (data.valid_emails || []).map(v => v.email);
          document.getElementById("multiple-to-textarea").value = validEmails.join("\n");
          updateMultipleCount();
        }
        loadDashboardData();
      } catch (bgErr) {
        console.warn("Background validation commit warning:", bgErr);
      }
    })();

  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="3" class="px-3 py-4 text-center text-red-500">Validation failed: ${err.message}</td></tr>`;
  } finally {
    if (valBtn) {
      valBtn.disabled = false;
      valBtn.classList.remove("opacity-70", "cursor-wait");
      valBtn.innerHTML = origValBtnHtml;
      refreshIcons();
    }
  }
}

function closeValidationPanel() {
  document.getElementById("compose-validation-results").classList.add("hidden");
  const valBtn = document.getElementById("btn-validate-send");
  if (valBtn) valBtn.classList.remove("hidden");
}

async function proceedSendValidatedOnly() {
  if (!currentValidatedResults || currentValidatedResults.valid_count === 0) {
    alert("No valid email addresses found to send to.");
    return;
  }

  const validEmails = new Set(currentValidatedResults.valid_emails.map(v => (v.email || "").trim().toLowerCase()));
  const allRecipients = getSelectedRecipients() || [];
  const filteredRecipients = allRecipients.filter(r => {
    const email = (r.email || "").trim().toLowerCase();
    return validEmails.has(email) && !validatedInvalidEmails.has(email);
  });

  if (filteredRecipients.length === 0) {
    alert("No valid email addresses remain to send to.");
    return;
  }

  const senderIds = getSelectedSenderIds();
  if (senderIds.length === 0) {
    alert("Please select at least one sender account.");
    return;
  }
  const dryRun = document.getElementById("check-dry-run").checked;
  const passwordInput = document.getElementById("compose-sender-password");
  const senderPasswords = {};
  if (passwordInput && passwordInput.value) {
    const pwdVal = passwordInput.value.trim();
    senderIds.forEach(id => { senderPasswords[id] = pwdVal; });
  }

  if (!(await showCustomConfirm(`Send to the ${filteredRecipients.length} VALIDATED recipient(s) using ${senderIds.length} sender(s)?`, "READY TO SEND?", "SEND VALIDATED"))) return;

  await initiateSendingJob({
    type: "validated",
    recipients: filteredRecipients,
    senderIds,
    senderPasswords,
    dryRun
  });
}

function downloadValidationCSV() {
  if (!currentValidatedResults) return;
  const emails = currentValidatedResults.all_results.map(r => r.email);
  fetch("/api/validate/export", {
    method: "POST",
    headers: getAuthHeaders(),
    body: JSON.stringify({ emails, check_mx: true })
  })
  .then(res => res.blob())
  .then(blob => {
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "validated_emails_report.csv";
    document.body.appendChild(a);
    a.click();
    a.remove();
  });
}

async function initiateSendingJob({ type, recipients, senderIds, senderPasswords, dryRun }) {
  const subject = document.getElementById("compose-subject").value;
  const body = getComposeBodyValue();
  const signature = document.getElementById("compose-signature").value;
  const pauseSeconds = getPauseSeconds();
  const sendTiming = document.getElementById("compose-send-timing").value;
  const campaignName = getCampaignName();

  let groupId = null;
  let groupName = null;
  if (currentReceiverMode === "group") {
    groupId = document.getElementById("compose-group-select").value;
    const g = allGroups.find(x => x.id === groupId);
    if (g) groupName = g.name;
  }

  const lockedMap = getLockedSenderMap(activeCampaignItemId);
  const conflictingSid = (senderIds || []).find(sid => lockedMap.has(sid));
  if (conflictingSid) {
    const sObj = currentSenders.find(x => x.id === conflictingSid);
    const sLabel = sObj ? (sObj.display_name || sObj.email) : conflictingSid;
    showCustomAlert(`Sender "${sLabel}" is already in use by "${lockedMap.get(conflictingSid)}". Please select another sender or deactivate that campaign first.`, "SENDER ALREADY IN USE");
    return;
  }

  // If Scheduled Mode selected by user
  if (sendTiming === "schedule") {
    const scheduledTime = document.getElementById("compose-schedule-time").value;
    const timezone = document.getElementById("compose-schedule-timezone").value;
    if (!scheduledTime) {
      alert("Please select the date and time for the scheduled dispatch.");
      return;
    }
    try {
      const res = await fetch("/api/schedule", {
        method: "POST",
        headers: getAuthHeaders(),
        body: JSON.stringify({
          type,
          session_name: campaignName || undefined,
          sender_ids: senderIds,
          sender_passwords: senderPasswords,
          sender_batch_limits: getSenderBatchLimits(),
          recipients,
          group_id: groupId,
          group_name: groupName,
          subject,
          body,
          signature,
          dry_run: dryRun,
          pause_seconds: pauseSeconds,
          scheduled_time: scheduledTime,
          timezone: timezone || "UTC"
        })
      });
      const data = await res.json();
      if (res.ok && data.success) {
        if (pendingCampaignItem && pendingCampaignItem.id === activeCampaignItemId) {
          campaignItems.unshift(pendingCampaignItem);
          pendingCampaignItem = null;
        }
        if (activeCampaignItemId) {
          const campItem = campaignItems.find(c => c.id === activeCampaignItemId);
          if (campItem) {
            campItem.isActive = true;
            campItem.senderIds = [...senderIds];
            campItem.scheduledJobId = data.job?.id || null;
            saveCampaignItemsToStorage();
            renderCampaignItems();
          }
        }
        const modal = document.getElementById("modal-campaign-compose");
        if (modal) modal.classList.add("hidden");
        notifyMasterDashboard(`Scheduled "${campaignName || 'Campaign'}"`);
        alert(`✅ Email Dispatch Scheduled Successfully!\nScheduled for: ${scheduledTime} (${timezone})\nTarget: ${groupName || recipients.length + ' recipients'}`);
        await loadScheduledJobs();
        switchTab("dashboard");
      } else {
        alert("Scheduling error: " + (data.detail || "Failed to schedule job"));
      }
    } catch (err) {
      alert("Error scheduling email: " + err.message);
    }
    return;
  }

  // Immediate Send Mode
  const modal = document.getElementById("modal-sending-progress");
  const progressTitle = document.getElementById("send-progress-title");
  const progressSub = document.getElementById("send-progress-subtitle");
  const progressBar = document.getElementById("send-progress-bar");
  const counter = document.getElementById("send-progress-counter");
  const logsTerminal = document.getElementById("send-progress-logs");
  const closeBtn = document.getElementById("send-progress-close-btn");

  modal.classList.remove("hidden");
  closeBtn.classList.add("hidden");
  progressBar.style.width = "0%";
  counter.textContent = `0 / ${recipients.length}`;
  logsTerminal.innerHTML = `<div class="text-blue-300">Initializing ${type.toUpperCase()} sending job (Gap: ${pauseSeconds}s)...</div>`;

  try {
    const res = await fetch("/api/send", {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({
        type,
        session_name: campaignName || undefined,
        sender_ids: senderIds,
        sender_passwords: senderPasswords,
        sender_batch_limits: getSenderBatchLimits(),
        recipients,
        group_id: groupId,
        group_name: groupName,
        subject,
        body,
        signature,
        dry_run: dryRun,
        pause_seconds: pauseSeconds
      })
    });

    const data = await res.json();
    if (!res.ok) {
      logsTerminal.innerHTML += `<div class="text-red-400">Error: ${data.detail || 'Failed to start sending job'}</div>`;
      closeBtn.classList.remove("hidden");
      return;
    }

    activeSessionId = data.session_id;
    logsTerminal.innerHTML += `<div class="text-emerald-400">Job started! Session ID: ${activeSessionId}</div>`;

    // Start Polling for Status
    pollSendingStatus(activeSessionId, recipients.length);

  } catch (err) {
    logsTerminal.innerHTML += `<div class="text-red-400">Request error: ${err.message}</div>`;
    closeBtn.classList.remove("hidden");
  }
}

function pollSendingStatus(sessionId, total) {
  if (activePollingInterval) clearInterval(activePollingInterval);

  activePollingInterval = setInterval(async () => {
    try {
      const res = await fetch(`/api/send/status/${sessionId}`, { headers: getAuthHeaders() });
      if (!res.ok) return;
      const st = await res.json();

      const progressBar = document.getElementById("send-progress-bar");
      const counter = document.getElementById("send-progress-counter");
      const logsTerminal = document.getElementById("send-progress-logs");
      const closeBtn = document.getElementById("send-progress-close-btn");
      const progressSub = document.getElementById("send-progress-subtitle");

      const processed = st.processed || (st.sent + st.failed);
      const totalCount = st.total || total;
      const pct = Math.min(100, Math.round((processed / totalCount) * 100));

      progressBar.style.width = `${pct}%`;
      counter.textContent = `${processed} / ${totalCount} (Sent: ${st.sent}, Failed: ${st.failed})`;
      
      if (st.is_waiting) {
        progressSub.textContent = `⏳ Gap Delay: Waiting ${Math.ceil(st.wait_seconds_remaining)}s before next email...`;
      } else {
        progressSub.textContent = `Status: ${st.status.toUpperCase()} ${st.current_recipient ? '• ' + st.current_recipient : ''}`;
      }

      // Update terminal logs
      if (st.logs && st.logs.length > 0) {
        logsTerminal.innerHTML = st.logs.map(l => `
          <div class="${l.status === 'sent' ? 'text-emerald-300' : 'text-rose-300'}">
            [${l.status.toUpperCase()}] ${l.recipient} - ${l.details || ''}
          </div>
        `).join("");
        logsTerminal.scrollTop = logsTerminal.scrollHeight;
      } else if (st.error) {
        logsTerminal.innerHTML = `<div class="text-rose-300">[ERROR] ${st.error}</div>`;
      }

      if (st.status === "completed" || st.status === "partial" || st.status === "failed" || st.status === "error") {
        clearInterval(activePollingInterval);
        closeBtn.classList.remove("hidden");
        loadDashboardData();
        loadSenders();
      }
    } catch (err) {
      console.error("Polling error:", err);
    }
  }, 1000);
}

function closeProgressModal() {
  document.getElementById("modal-sending-progress").classList.add("hidden");
  if (activePollingInterval) clearInterval(activePollingInterval);
  switchTab("dashboard");
}

// ==========================================
// DASHBOARD MAILMERGE (Sessions Table)
// ==========================================
async function loadDashboardData() {
  try {
    const scope = (masterUnlocked && authToken) ? "all" : "user";
    const reqs = [
      fetch(`/api/dashboard/stats?scope=${scope}`, { headers: getAuthHeaders() }),
      fetch(`/api/dashboard/sessions?scope=${scope}`, { headers: getAuthHeaders() })
    ];
    if (authToken && masterUnlocked) {
      reqs.push(fetch("/api/master/suppression", { headers: getAuthHeaders() }));
    }
    const [statsRes, sessionsRes, suppRes] = await Promise.all(reqs);

    if (statsRes.ok) {
      const stats = await statsRes.json();
      const setIf = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
      setIf("dash-total-sessions", stats.total_sessions);
      setIf("dash-total-sent", stats.total_emails_sent);
      setIf("dash-success-rate", `${stats.success_rate}%`);
      setIf("dash-daily-quota", `${stats.today_sent} / ${stats.today_quota}`);
      setIf("badge-session-count", stats.total_sessions);
      setIf("camp-metric-sent", stats.total_emails_sent ?? 0);
      setIf("camp-metric-rate", `${stats.success_rate ?? 100}%`);
      setIf("camp-metric-quota", `${stats.today_sent ?? 0} / ${stats.today_quota ?? 0}`);
    }

    if (sessionsRes.ok) {
      const sessions = await sessionsRes.json();
      renderSessionsTable(sessions);
      renderCampaignResultsTable(sessions);
    }

    if (suppRes.ok) {
      const supp = await suppRes.json();
      renderMasterSuppressionTable(supp);
    }
  } catch (err) {
    console.error("Error loading dashboard data:", err);
  }
}

async function refreshMasterAll(btn) {
  const icon = btn ? btn.querySelector("svg, i") : null;
  const label = btn ? btn.querySelector("span") : null;
  if (btn) btn.disabled = true;
  if (icon) icon.classList.add("animate-spin");
  if (label) label.textContent = "Refreshing...";
  try {
    await Promise.all([
      loadMasterDashboard(),
      loadSenders(),
      loadContacts(),
      loadGroups(),
      loadDashboardData(),
      loadScheduledJobs()
    ]);
    if (label) label.textContent = "Refreshed";
    setTimeout(() => {
      if (label) label.textContent = "Refresh All";
    }, 1200);
  } catch (err) {
    console.error("Refresh All failed:", err);
    if (label) label.textContent = "Refresh All";
  } finally {
    if (icon) icon.classList.remove("animate-spin");
    if (btn) btn.disabled = false;
  }
}

async function refreshCampaignResults(btn) {
  const icon = btn ? btn.querySelector("svg, i") : null;
  const label = btn ? btn.querySelector("span") : null;
  if (btn) btn.disabled = true;
  if (icon) icon.classList.add("animate-spin");
  if (label) label.textContent = "Refreshing...";
  try {
    await Promise.all([loadDashboardData(), loadSenders()]);
  } catch (err) {
    console.error("Refresh failed:", err);
  } finally {
    if (icon) icon.classList.remove("animate-spin");
    if (label) label.textContent = "Refresh";
    if (btn) btn.disabled = false;
  }
}

let currentUsers = [];

async function loadUsers() {
  try {
    const res = await fetch("/api/users", { headers: getAuthHeaders() });
    if (!res.ok) return;
    currentUsers = await res.json();
    const badge = document.getElementById("badge-users-count");
    if (badge) badge.textContent = currentUsers.length;
    renderUsersTable();
  } catch (err) {
    console.error("Failed to load users:", err);
  }
}

function renderUsersTable() {
  const tbody = document.getElementById("master-users-table-body");
  if (!tbody) return;
  if (!currentUsers || currentUsers.length === 0) {
    tbody.innerHTML = `<tr><td colspan="6" class="px-4 py-6 text-center text-gray-400">No users found.</td></tr>`;
    return;
  }
  tbody.innerHTML = currentUsers.map(u => {
    const isAdminUser = u.id === "u-admin";
    return `
      <tr class="hover:bg-slate-50/70">
        <td class="px-4 py-2.5">
          <button type="button" onclick="openUserDetailsModal('${u.id}')" class="text-left group cursor-pointer">
            <div class="font-semibold text-gray-900 group-hover:text-[#2a94f4] transition">${escapeHtml(u.full_name || u.username)}</div>
            <div class="text-[11px] text-gray-500 font-mono">@${escapeHtml(u.username)}${u.email ? ' &bull; ' + escapeHtml(u.email) : ''}</div>
          </button>
        </td>
        <td class="px-4 py-2.5">
          <span class="inline-flex px-2 py-0.5 rounded-full text-[10px] font-semibold ${u.role === 'Admin' ? 'bg-indigo-100 text-indigo-800' : 'bg-slate-100 text-slate-700'}">
            ${escapeHtml(u.role || 'User')}
          </span>
        </td>
        <td class="px-4 py-2.5 text-center">
          <span class="inline-flex px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-blue-50 text-[#2a94f4]">${u.campaigns_working ?? 0}</span>
        </td>
        <td class="px-4 py-2.5 text-center">
          <span class="inline-flex px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-emerald-50 text-emerald-700">${u.campaigns_made ?? 0}</span>
        </td>
        <td class="px-4 py-2.5 text-center">
          <span class="inline-flex px-2 py-0.5 rounded-full text-[10px] font-semibold ${u.is_active ? 'bg-emerald-100 text-emerald-800' : 'bg-gray-100 text-gray-500'}">
            ${u.is_active ? 'ACTIVE' : 'INACTIVE'}
          </span>
        </td>
        <td class="px-4 py-2.5 text-right space-x-1.5 whitespace-nowrap">
          <button type="button" onclick="openUserDetailsModal('${u.id}')" class="px-2.5 py-1 bg-indigo-50 hover:bg-indigo-100 text-indigo-700 rounded-lg text-[11px] font-medium transition cursor-pointer">Details</button>
          <button type="button" onclick="openUserModal('${u.id}')" class="px-2.5 py-1 bg-slate-100 hover:bg-blue-50 text-slate-700 hover:text-[#2a94f4] rounded-lg text-[11px] font-medium transition cursor-pointer">Edit</button>
          ${isAdminUser ? '' : `<button type="button" onclick="deleteUserById('${u.id}')" class="px-2.5 py-1 bg-rose-50 hover:bg-rose-100 text-rose-600 rounded-lg text-[11px] font-medium transition cursor-pointer">Delete</button>`}
        </td>
      </tr>
    `;
  }).join("");
}

async function openUserDetailsModal(userId) {
  const modal = document.getElementById("modal-user-details");
  const tbody = document.getElementById("user-details-campaigns-body");
  if (!modal || !tbody) return;

  tbody.innerHTML = `<tr><td colspan="5" class="px-4 py-6 text-center text-slate-400">Loading user campaign data...</td></tr>`;
  modal.classList.remove("hidden");
  refreshIcons();

  try {
    const res = await fetch(`/api/users/${userId}/details`, { headers: getAuthHeaders() });
    if (!res.ok) throw new Error("Failed to fetch user details");
    const data = await res.json();
    const u = data.user || {};
    const sessions = data.sessions || [];
    const jobs = data.scheduled_jobs || [];

    const setEl = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
    setEl("user-details-title", u.full_name || u.username || "User Details");
    setEl("user-details-subtitle", `@${u.username || ""}${u.email ? " • " + u.email : ""}`);
    setEl("user-details-role-status", `${u.role || "User"} • ${u.is_active ? "Active" : "Inactive"}`);
    setEl("user-details-working", u.campaigns_working ?? 0);
    setEl("user-details-made", u.campaigns_made ?? 0);
    setEl("user-details-created", (u.created_at || "-").slice(0, 10));

    const editBtn = document.getElementById("btn-user-details-edit");
    const delBtn = document.getElementById("btn-user-details-delete");
    if (editBtn) editBtn.onclick = () => { closeUserDetailsModal(); openUserModal(u.id); };
    if (delBtn) {
      delBtn.classList.toggle("hidden", u.id === "u-admin");
      delBtn.onclick = async () => { closeUserDetailsModal(); await deleteUserById(u.id); };
    }

    const totalRecords = sessions.length + jobs.length;
    setEl("user-details-campaigns-count", `${totalRecords} campaign(s)`);

    if (totalRecords === 0) {
      tbody.innerHTML = `<tr><td colspan="5" class="px-4 py-6 text-center text-slate-400">No campaigns found for this user yet.</td></tr>`;
      return;
    }

    const jobRows = jobs.map(j => `
      <tr class="hover:bg-purple-50/40">
        <td class="px-3 py-2 font-semibold text-slate-800">${escapeHtml(j.session_name)} <span class="text-[10px] text-purple-600 font-normal">(Scheduled)</span></td>
        <td class="px-3 py-2 text-slate-600">${escapeHtml(j.group_name || "-")}</td>
        <td class="px-3 py-2 text-center font-mono">0 / ${j.recipients_count || 0}</td>
        <td class="px-3 py-2 text-center"><span class="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-purple-100 text-purple-800">${escapeHtml((j.status || "scheduled").toUpperCase())}</span></td>
        <td class="px-3 py-2 text-slate-500 font-mono text-[11px]">${escapeHtml(j.scheduled_time_str || "-")}</td>
      </tr>
    `).join("");

    const sessRows = sessions.map(s => `
      <tr class="hover:bg-slate-50/70">
        <td class="px-3 py-2 font-semibold text-slate-800">${escapeHtml(s.name || s.id)}</td>
        <td class="px-3 py-2 text-slate-600">${escapeHtml(s.sender_email || "-")}${s.group_name ? ' &bull; ' + escapeHtml(s.group_name) : ''}</td>
        <td class="px-3 py-2 text-center font-mono"><span class="text-emerald-700 font-semibold">${s.sent_count || 0}</span> / ${s.total_recipients || 0}</td>
        <td class="px-3 py-2 text-center"><span class="px-2 py-0.5 rounded-full text-[10px] font-semibold ${s.status === 'completed' ? 'bg-emerald-100 text-emerald-800' : (s.status === 'in_progress' ? 'bg-blue-100 text-blue-800' : 'bg-rose-100 text-rose-800')}">${escapeHtml((s.status || "completed").toUpperCase())}</span></td>
        <td class="px-3 py-2 text-slate-500 font-mono text-[11px]">${escapeHtml((s.created_at || "-").slice(0, 16).replace("T", " "))}</td>
      </tr>
    `).join("");

    tbody.innerHTML = jobRows + sessRows;
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="5" class="px-4 py-6 text-center text-rose-500">${escapeHtml(err.message)}</td></tr>`;
  }
}

function closeUserDetailsModal() {
  const modal = document.getElementById("modal-user-details");
  if (modal) modal.classList.add("hidden");
}

function openUserModal(userId) {
  const modal = document.getElementById("modal-user-form");
  const titleEl = document.getElementById("modal-user-form-title");
  const idEl = document.getElementById("user-form-id");
  const fullEl = document.getElementById("user-form-fullname");
  const userEl = document.getElementById("user-form-username");
  const emailEl = document.getElementById("user-form-email");
  const roleEl = document.getElementById("user-form-role");
  const pwdEl = document.getElementById("user-form-password");
  const pwdHint = document.getElementById("user-form-pwd-hint");
  const activeEl = document.getElementById("user-form-active");

  if (!modal) return;
  const existing = userId ? currentUsers.find(u => u.id === userId) : null;
  if (existing) {
    if (titleEl) titleEl.textContent = `Edit User: ${existing.username}`;
    if (idEl) idEl.value = existing.id;
    if (fullEl) fullEl.value = existing.full_name || "";
    if (userEl) userEl.value = existing.username || "";
    if (emailEl) emailEl.value = existing.email || "";
    if (roleEl) roleEl.value = existing.role || "User";
    if (pwdEl) pwdEl.value = "";
    if (pwdHint) pwdHint.textContent = "(leave blank to keep current)";
    if (activeEl) activeEl.checked = existing.is_active !== false;
  } else {
    if (titleEl) titleEl.textContent = "Add User";
    if (idEl) idEl.value = "";
    if (fullEl) fullEl.value = "";
    if (userEl) userEl.value = "";
    if (emailEl) emailEl.value = "";
    if (roleEl) roleEl.value = "User";
    if (pwdEl) pwdEl.value = "";
    if (pwdHint) pwdHint.textContent = "*";
    if (activeEl) activeEl.checked = true;
  }
  modal.classList.remove("hidden");
  refreshIcons();
}

function closeUserModal() {
  const modal = document.getElementById("modal-user-form");
  if (modal) modal.classList.add("hidden");
}

async function saveUserForm() {
  const id = document.getElementById("user-form-id")?.value.trim();
  const full_name = document.getElementById("user-form-fullname")?.value.trim() || "";
  const username = document.getElementById("user-form-username")?.value.trim() || "";
  const email = document.getElementById("user-form-email")?.value.trim() || "";
  const role = document.getElementById("user-form-role")?.value || "User";
  const password = document.getElementById("user-form-password")?.value || "";
  const is_active = !!document.getElementById("user-form-active")?.checked;

  if (!username) {
    alert("Username is required.");
    return;
  }
  if (!id && !password) {
    alert("Password is required for a new user.");
    return;
  }

  const payload = { username, full_name, email, role, is_active };
  if (password) payload.password = password;

  const btn = document.getElementById("btn-save-user");
  if (btn) btn.disabled = true;
  try {
    const res = await fetch(id ? `/api/users/${id}` : "/api/users", {
      method: id ? "PUT" : "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify(payload)
    });
    const data = await res.json();
    if (res.ok && data.success) {
      closeUserModal();
      await loadUsers();
      notifyMasterDashboard(id ? `Updated user "${username}"` : `Added user "${username}"`);
    } else {
      alert(data.detail || "Failed to save user.");
    }
  } catch (err) {
    alert("Error saving user: " + err.message);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function deleteUserById(userId) {
  const u = currentUsers.find(x => x.id === userId);
  const label = u ? u.username : userId;
  if (!(await showCustomConfirm(`Delete user "${label}"?`, "DELETE USER?", "DELETE"))) return;
  try {
    const res = await fetch(`/api/users/${userId}`, {
      method: "DELETE",
      headers: getAuthHeaders()
    });
    const data = await res.json();
    if (res.ok && data.success) {
      await loadUsers();
      notifyMasterDashboard(`Deleted user "${label}"`, { blink: false });
    } else {
      alert(data.detail || "Failed to delete user.");
    }
  } catch (err) {
    alert("Error deleting user: " + err.message);
  }
}

async function loadMasterDashboard() {
  try {
    const res = await fetch("/api/master/overview", { headers: getAuthHeaders() });
    if (res.ok) {
      const data = await res.json();
      renderMasterOverview(data);
    }
  } catch (err) {
    console.error("Error loading Master Dashboard:", err);
  }
}

function renderMasterOverview(data) {
  const s = data.summary || {};
  const setTxt = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };

  setTxt("master-overview-sessions", s.total_sessions ?? 0);
  setTxt("master-overview-sent", s.total_sent ?? 0);
  setTxt("master-overview-rate", `${s.success_rate ?? 100}%`);
  setTxt("master-overview-quota", `${s.today_sent ?? 0} / ${s.today_quota ?? 200}`);

  setTxt("master-sessions-count", s.total_sessions ?? 0);
  setTxt("master-sent-count", s.total_sent ?? 0);
  setTxt("master-delivery-rate", `${s.success_rate ?? 100}% delivery`);
  setTxt("master-senders-count", s.total_senders ?? 0);
  setTxt("master-daily-quota", `${s.today_sent ?? 0} / ${s.today_quota ?? 200} today`);
  setTxt("master-groups-count", s.total_groups ?? 0);
  setTxt("master-contacts-total", `${s.total_contacts ?? 0} contacts`);
  setTxt("master-validated-count", s.validated_count ?? 0);
  setTxt("master-invalid-count", s.invalid_count ?? 0);
  setTxt("master-bounced-count", s.bounced_count ?? 0);
  setTxt("master-scheduled-badge", `${s.scheduled_jobs_count ?? 0} Scheduled`);
  setTxt("ov-validated-count", s.validated_count ?? 0);
  setTxt("ov-invalid-count", s.invalid_count ?? 0);
  setTxt("ov-bounced-count", s.bounced_count ?? 0);
  setTxt("ov-scheduled-count", s.scheduled_jobs_count ?? 0);

  // Mongo & Ngrok pills
  const mongoPill = document.getElementById("master-mongo-pill");
  if (mongoPill && data.mongo_status) {
    if (data.mongo_status.connected) {
      mongoPill.className = "px-3 py-1 rounded-full bg-emerald-100 text-emerald-800 font-semibold";
      mongoPill.textContent = `MongoDB: Connected (${data.mongo_status.database})`;
    } else {
      mongoPill.className = "px-3 py-1 rounded-full bg-amber-100 text-amber-800 font-semibold";
      mongoPill.textContent = "MongoDB: Local Fallback";
    }
  }
  const ngrokPill = document.getElementById("master-ngrok-pill");
  if (ngrokPill && data.ngrok_status) {
    if (data.ngrok_status.is_active && data.ngrok_status.public_url) {
      ngrokPill.className = "px-3 py-1 rounded-full bg-blue-100 text-[#2a94f4] font-semibold";
      ngrokPill.textContent = `Ngrok: Online`;
    } else {
      ngrokPill.className = "px-3 py-1 rounded-full bg-gray-100 text-gray-600 font-semibold";
      ngrokPill.textContent = "Ngrok: Offline";
    }
  }

  // Senders table
  const sendersBody = document.getElementById("master-senders-table-body");
  if (sendersBody) {
    const senders = data.senders || [];
    sendersBody.innerHTML = senders.length ? senders.map(snd => {
      const sent = snd.sent_today || 0;
      const max = snd.max_emails || 200;
      const full = sent >= max;
      return `
        <tr class="hover:bg-gray-50">
          <td class="px-3 py-2 font-mono text-gray-800">${snd.email}</td>
          <td class="px-3 py-2 text-gray-500">${snd.smtp_server}:${snd.smtp_port}</td>
          <td class="px-3 py-2 text-center font-semibold">${sent} / ${max}</td>
          <td class="px-3 py-2 text-center">
            <span class="px-2 py-0.5 rounded-full text-[10px] font-bold ${full ? 'bg-rose-100 text-rose-800' : 'bg-emerald-100 text-emerald-800'}">${full ? 'LIMIT' : 'ACTIVE'}</span>
          </td>
        </tr>
      `;
    }).join("") : `<tr><td colspan="4" class="px-3 py-4 text-center text-gray-400">No senders configured.</td></tr>`;
  }

  // Groups table
  const groupsBody = document.getElementById("master-groups-table-body");
  if (groupsBody) {
    const groups = data.groups || [];
    groupsBody.innerHTML = groups.length ? groups.map(g => `
      <tr class="hover:bg-gray-50">
        <td class="px-3 py-2 font-medium text-gray-800">
          ${g.name}
          ${g.is_validated_group ? '<span class="ml-1 bg-emerald-100 text-emerald-700 text-[9px] font-bold px-1.5 py-0.2 rounded-full">Valid</span>' : ''}
        </td>
        <td class="px-3 py-2 text-center font-semibold text-[#2a94f4]">${g.contact_count}</td>
        <td class="px-3 py-2 text-gray-500">${g.last_sent_at || 'Never'}</td>
        <td class="px-3 py-2 text-right"><button onclick="selectGroupForCompose('${g.id}')" class="text-[#2a94f4] hover:underline font-medium">Use</button></td>
      </tr>
    `).join("") : `<tr><td colspan="4" class="px-3 py-4 text-center text-gray-400">No groups created.</td></tr>`;
  }

  // Campaigns / Sessions & Scheduled Jobs table
  const sesBody = document.getElementById("master-sessions-table-body");
  if (sesBody) {
    const sessions = data.sessions || [];
    sesBody.innerHTML = sessions.length ? sessions.map(ses => `
      <tr class="hover:bg-gray-50">
        <td class="px-3 py-2 font-mono text-gray-800">${ses.id}</td>
        <td class="px-3 py-2 font-medium text-gray-800">${ses.name || 'Mailmerge'} ${ses.group_name ? `<span class="text-[10px] text-[#2a94f4] bg-blue-50 px-1.5 rounded-full">${ses.group_name}</span>` : ''}</td>
        <td class="px-3 py-2 font-mono text-gray-500">${ses.sender_email || '-'}</td>
        <td class="px-3 py-2 text-center font-semibold"><span class="text-emerald-600">${ses.sent_count}</span> / ${ses.total_recipients}</td>
        <td class="px-3 py-2 text-center"><span class="px-2 py-0.5 rounded-full text-[10px] font-bold ${ses.status === 'completed' ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-800'}">${(ses.status || '').toUpperCase()}</span></td>
        <td class="px-3 py-2 text-right font-mono text-gray-400">${ses.created_at || ''}</td>
      </tr>
    `).join("") : `<tr><td colspan="6" class="px-3 py-4 text-center text-gray-400">No campaigns recorded yet.</td></tr>`;
  }

  renderMasterSuppressionTable(data);
}

let _masterSuppressionCache = { invalid: [], bounced: [], validated: [] };
let _activeMasterLogContext = null;

function _groupMasterEmails(list, defaultSource, timeKey) {
  const map = new Map();
  (list || []).forEach(item => {
    const grp = (item.source || defaultSource || "General").trim();
    if (!map.has(grp)) {
      map.set(grp, { groupName: grp, items: [], lastAt: item[timeKey] || "" });
    }
    const entry = map.get(grp);
    entry.items.push(item);
    if ((item[timeKey] || "") > entry.lastAt) {
      entry.lastAt = item[timeKey] || "";
    }
  });
  return Array.from(map.values());
}

function _renderGroupedMasterRows(tbody, groups, category, badgeClass) {
  if (!tbody) return;
  if (groups.length === 0) {
    tbody.innerHTML = `<tr><td colspan="4" class="px-4 py-5 text-center text-gray-400">No ${category} emails recorded yet.</td></tr>`;
    return;
  }
  tbody.innerHTML = groups.map(g => {
    const encGroup = encodeURIComponent(g.groupName);
    return `
      <tr class="hover:bg-gray-50 transition">
        <td class="px-4 py-2.5 font-semibold text-gray-900">
          <div class="flex items-center space-x-2">
            <i data-lucide="folder" class="w-3.5 h-3.5 text-[#2a94f4] flex-shrink-0"></i>
            <span>${escapeHtml(g.groupName)}</span>
          </div>
        </td>
        <td class="px-4 py-2.5 text-center">
          <span class="inline-flex px-2.5 py-0.5 rounded-full text-[11px] font-bold ${badgeClass}">${g.items.length} emails</span>
        </td>
        <td class="px-4 py-2.5 font-mono text-gray-400 text-[11px]">${escapeHtml(g.lastAt || "-")}</td>
        <td class="px-4 py-2.5 text-right whitespace-nowrap">
          <div class="inline-flex items-center space-x-1.5">
            <button onclick="openMasterGroupLog('${category}', '${encGroup}')" class="px-2.5 py-1 bg-blue-50 hover:bg-blue-100 text-[#2a94f4] rounded-md text-xs font-semibold inline-flex items-center space-x-1 border border-blue-200 transition" title="View Group Email Log">
              <i data-lucide="file-text" class="w-3.5 h-3.5"></i>
              <span>Log</span>
            </button>
            <button onclick="downloadMasterGroupCSV('${category}', '${encGroup}')" class="px-2 py-1 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-md text-xs font-medium inline-flex items-center space-x-1 transition" title="Download Group CSV">
              <i data-lucide="download" class="w-3.5 h-3.5"></i>
            </button>
            <button onclick="deleteMasterGroup('${category}', '${encGroup}')" class="px-2 py-1 text-rose-500 hover:text-rose-700 hover:bg-rose-50 rounded-md text-xs font-medium inline-flex items-center transition" title="Delete Group">
              <i data-lucide="trash-2" class="w-3.5 h-3.5"></i>
            </button>
          </div>
        </td>
      </tr>
    `;
  }).join("");
  refreshIcons(tbody);
}

function renderMasterSuppressionTable(supp) {
  const bncBody = document.getElementById("master-bounced-table-body");
  const valBody = document.getElementById("master-validated-table-body");
  const bncBadge = document.getElementById("badge-bounced-count");
  const navMasterBadge = document.getElementById("badge-master-count");

  const bounced = supp.bounced_emails || [];
  const validated = supp.validated_emails || [];
  _masterSuppressionCache = { invalid: [], bounced: bounced, validated: validated };

  const totalDb = bounced.length + validated.length;
  const updateProgressCard = (prefix, count, label) => {
    const pct = totalDb > 0 ? Math.round((count / totalDb) * 100) : 0;
    const pctEl = document.getElementById(`${prefix}-pct`);
    const subEl = document.getElementById(`${prefix}-sub`);
    const barEl = document.getElementById(`${prefix}-bar`);
    if (pctEl) pctEl.textContent = `${pct}%`;
    if (subEl) subEl.textContent = `${count} of ${totalDb} tracked in database (${label})`;
    if (barEl) barEl.style.width = `${pct}%`;
  };
  updateProgressCard("master-bounced", bounced.length, "Suppressed permanently");
  updateProgressCard("master-validated", validated.length, "Verified in DB");

  if (navMasterBadge) navMasterBadge.textContent = bounced.length;
  if (bncBadge) bncBadge.textContent = `${bounced.length} Bounced`;

  _renderGroupedMasterRows(bncBody, _groupMasterEmails(bounced, "SMTP Bounce Suppression", "bounced_at"), "bounced", "bg-rose-100 text-rose-800");
  _renderGroupedMasterRows(valBody, _groupMasterEmails(validated, "Email Validator", "validated_at"), "validated", "bg-emerald-100 text-emerald-800");

  if (_activeMasterLogContext) {
    const modal = document.getElementById("modal-master-group-log");
    if (modal && !modal.classList.contains("hidden")) {
      openMasterGroupLog(_activeMasterLogContext.category, encodeURIComponent(_activeMasterLogContext.groupName));
    }
  }
}

function openMasterGroupLog(category, encodedGroupName) {
  const groupName = decodeURIComponent(encodedGroupName);
  _activeMasterLogContext = { category, groupName };

  const defaultSource = category === "bounced" ? "SMTP Bounce Suppression" : "Email Validator";
  const all = _masterSuppressionCache[category] || [];
  const items = all.filter(x => ((x.source || defaultSource).trim()) === groupName);

  const titleEl = document.getElementById("master-group-log-title");
  const subEl = document.getElementById("master-group-log-subtitle");
  const col2El = document.getElementById("master-group-log-col2");
  const tbody = document.getElementById("master-group-log-tbody");

  const catLabel = category === "invalid" ? "Invalid Emails" : category === "bounced" ? "Bounced Emails" : "Validated Emails";
  if (titleEl) titleEl.textContent = `${groupName} — ${catLabel}`;
  if (subEl) subEl.textContent = `${items.length} email(s) in this group`;
  if (col2El) col2El.textContent = category === "validated" ? "MX Mail Servers" : "Reason";

  if (tbody) {
    if (items.length === 0) {
      tbody.innerHTML = `<tr><td colspan="4" class="px-4 py-6 text-center text-gray-400">No emails remaining in this group.</td></tr>`;
    } else {
      tbody.innerHTML = items.map(x => {
        const detail = category === "validated"
          ? ((x.mx_records || []).join(", ") || "Verified")
          : (x.reason || (category === "bounced" ? "Bounced / rejected" : "Invalid email"));
        const ts = x.recorded_at || x.bounced_at || x.validated_at || "";
        return `
          <tr class="hover:bg-gray-50">
            <td class="px-4 py-2 font-mono font-medium text-gray-900">${escapeHtml(x.email)}</td>
            <td class="px-4 py-2 text-gray-600 max-w-xs truncate" title="${escapeHtml(detail)}">${escapeHtml(detail)}</td>
            <td class="px-4 py-2 text-right font-mono text-gray-400">${escapeHtml(ts)}</td>
            <td class="px-4 py-2 text-right">
              <button onclick="deleteSingleMasterEmail('${category}', '${encodeURIComponent(x.email)}')" class="text-rose-500 hover:text-rose-700 text-xs font-medium">Delete</button>
            </td>
          </tr>
        `;
      }).join("");
    }
  }

  const modal = document.getElementById("modal-master-group-log");
  if (modal) modal.classList.remove("hidden");
  refreshIcons();
}

function closeMasterGroupLogModal() {
  _activeMasterLogContext = null;
  const modal = document.getElementById("modal-master-group-log");
  if (modal) modal.classList.add("hidden");
}

function downloadActiveMasterGroupCSV() {
  if (!_activeMasterLogContext) return;
  downloadMasterGroupCSV(_activeMasterLogContext.category, encodeURIComponent(_activeMasterLogContext.groupName));
}

function downloadMasterGroupCSV(category, encodedGroupName) {
  const groupName = decodeURIComponent(encodedGroupName);
  const defaultSource = category === "bounced" ? "SMTP Bounce Suppression" : "Email Validator";
  const list = (_masterSuppressionCache[category] || []).filter(x => ((x.source || defaultSource).trim()) === groupName);
  _exportMasterCSV(category, list, `${category}_${groupName.replace(/[^a-z0-9_-]+/gi, "_")}.csv`);
}

function downloadMasterEmailsCSV(category) {
  const list = _masterSuppressionCache[category] || [];
  _exportMasterCSV(category, list, `${category}_emails.csv`);
}

function _exportMasterCSV(category, list, filename) {
  if (!list || list.length === 0) {
    showCustomAlert(`No ${category} emails to download.`, "EMPTY LIST");
    return;
  }
  const csvEsc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  let headers = [];
  let rows = [];
  if (category === "invalid") {
    headers = ["Email Address", "Source / Group", "Reason", "Recorded At"];
    rows = list.map(x => [x.email, x.source || "Email Validator", x.reason || "Invalid email", x.recorded_at || ""]);
  } else if (category === "bounced") {
    headers = ["Email Address", "Source / Group", "Bounce Reason", "Bounced At"];
    rows = list.map(x => [x.email, x.source || "SMTP Bounce Suppression", x.reason || "Bounced / rejected", x.bounced_at || ""]);
  } else {
    headers = ["Email Address", "Source / Group", "MX Mail Servers", "Validated At"];
    rows = list.map(v => [v.email, v.source || "Email Validator", (v.mx_records || []).join("; ") || "Verified", v.validated_at || ""]);
  }
  const csvContent = [headers.map(csvEsc).join(","), ...rows.map(r => r.map(csvEsc).join(","))].join("\r\n");
  const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

async function deleteMasterGroup(category, encodedGroupName) {
  const groupName = decodeURIComponent(encodedGroupName);
  const defaultSource = category === "bounced" ? "SMTP Bounce Suppression" : "Email Validator";
  const items = (_masterSuppressionCache[category] || []).filter(x => ((x.source || defaultSource).trim()) === groupName);
  if (items.length === 0) return;
  if (!(await showCustomConfirm(`Delete all ${items.length} email(s) in group "${groupName}"?`, "DELETE GROUP?", "DELETE"))) return;
  try {
    await Promise.all(items.map(x =>
      fetch(`/api/master/emails/${category}/${encodeURIComponent(x.email)}`, {
        method: "DELETE",
        headers: getAuthHeaders()
      })
    ));
    await Promise.all([loadMasterDashboard(), loadDashboardData()]);
  } catch (err) {
    showCustomAlert("Failed to delete group: " + err.message, "ERROR");
  }
}

async function deleteSingleMasterEmail(category, encodedEmail) {
  const email = decodeURIComponent(encodedEmail);
  if (!(await showCustomConfirm(`Delete "${email}" from ${category} emails?`, "DELETE EMAIL?", "DELETE"))) return;
  try {
    const res = await fetch(`/api/master/emails/${category}/${encodeURIComponent(email)}`, {
      method: "DELETE",
      headers: getAuthHeaders()
    });
    if (res.ok) {
      await Promise.all([loadMasterDashboard(), loadDashboardData()]);
    } else {
      const d = await res.json().catch(() => ({}));
      showCustomAlert(d.detail || "Failed to delete email.", "ERROR");
    }
  } catch (err) {
    showCustomAlert("Delete failed: " + err.message, "ERROR");
  }
}

async function deleteAllMasterEmails(category) {
  const list = _masterSuppressionCache[category] || [];
  if (list.length === 0) {
    showCustomAlert(`No ${category} emails to delete.`, "EMPTY LIST");
    return;
  }
  if (!(await showCustomConfirm(`Delete all ${list.length} ${category} email(s)? This cannot be undone.`, "DELETE ALL?", "DELETE ALL"))) return;
  try {
    const res = await fetch(`/api/master/emails/${category}`, {
      method: "DELETE",
      headers: getAuthHeaders()
    });
    if (res.ok) {
      await Promise.all([loadMasterDashboard(), loadDashboardData()]);
    } else {
      const d = await res.json().catch(() => ({}));
      showCustomAlert(d.detail || "Failed to clear emails.", "ERROR");
    }
  } catch (err) {
    showCustomAlert("Delete failed: " + err.message, "ERROR");
  }
}

function renderSessionsTable(sessions) {
  const tbody = document.getElementById("sessions-table-body");
  if (!tbody) return;

  if (sessions.length === 0) {
    tbody.innerHTML = `
      <tr>
        <td colspan="7" class="px-4 py-8 text-center text-gray-500">
          <div class="flex flex-col items-center justify-center space-y-2">
            <i data-lucide="inbox" class="w-8 h-8 text-gray-300"></i>
            <span>No mailmerge sessions recorded yet. Start a session from Mass Email Sender!</span>
          </div>
        </td>
      </tr>
    `;
    lucide.createIcons();
    return;
  }

  tbody.innerHTML = "";
  sessions.forEach(s => {
    const tr = document.createElement("tr");
    tr.className = "hover:bg-gray-50 transition";
    
    let badgeClass = "bg-gray-100 text-gray-800";
    if (s.status === "completed") badgeClass = "bg-emerald-100 text-emerald-800";
    else if (s.status === "partial") badgeClass = "bg-amber-100 text-amber-800";
    else if (s.status === "failed") badgeClass = "bg-rose-100 text-rose-800";
    else if (s.status === "in_progress") badgeClass = "bg-blue-100 text-blue-800 animate-pulse";

    tr.innerHTML = `
      <td class="px-4 py-3 font-mono font-medium text-gray-900">
        <div>${s.id}</div>
        <div class="text-[11px] text-gray-400 font-sans">${s.created_at}</div>
      </td>
      <td class="px-4 py-3">
        <div class="font-semibold text-gray-800 flex items-center space-x-1.5">
          <span>${s.name || 'Mailmerge Session'}</span>
          ${s.is_follow_up ? '<span class="text-[9px] bg-purple-100 text-purple-800 px-1 py-0.2 rounded font-bold">Follow-Up</span>' : ''}
        </div>
        <div class="text-[11px] text-gray-500 flex items-center space-x-2">
          <span>${s.type === 'validated' ? '🛡️ Validated' : '⚡ Direct'}</span>
          ${s.group_name ? `<span class="bg-blue-50 text-[#2a94f4] px-1.5 py-0.2 rounded text-[10px] font-medium font-mono">${s.group_name}</span>` : ''}
        </div>
      </td>
      <td class="px-4 py-3 font-mono text-gray-600">${s.sender_email}</td>
      <td class="px-4 py-3 text-center font-semibold text-gray-800">${s.total_recipients}</td>
      <td class="px-4 py-3 text-center font-medium">
        <span class="text-emerald-600 font-bold">${s.sent_count}</span> / <span class="text-rose-600">${s.failed_count}</span>
      </td>
      <td class="px-4 py-3 text-center">
        <span class="inline-flex px-2 py-0.5 rounded text-[11px] font-bold ${badgeClass}">
          ${s.status.toUpperCase()}
        </span>
      </td>
      <td class="px-4 py-3 text-right space-x-1.5">
        <button onclick="openFollowUpModal('${s.id}')" class="px-2 py-1 bg-purple-50 hover:bg-purple-100 text-purple-700 font-semibold rounded text-xs inline-flex items-center space-x-1 border border-purple-200" title="Send Follow-up to Group">
          <i data-lucide="mail-reply" class="w-3 h-3"></i>
          <span>Follow-up</span>
        </button>
        <button onclick="viewSessionDetails('${s.id}')" class="px-2 py-1 bg-gray-100 hover:bg-gray-200 text-gray-700 rounded text-xs">
          Log
        </button>
        <button onclick="downloadSessionLogCSV('${s.id}')" class="px-2 py-1 bg-gray-100 hover:bg-gray-200 text-gray-700 rounded text-xs" title="Download CSV">
          CSV
        </button>
        <button onclick="deleteSessionById('${s.id}')" class="text-red-500 hover:text-red-700 text-xs" title="Delete">
          Delete
        </button>
      </td>
    `;
    tbody.appendChild(tr);
  });
  refreshIcons(tbody);
}

async function viewSessionDetails(sessionId) {
  try {
    const res = await fetch(`/api/dashboard/sessions/${sessionId}`, { headers: getAuthHeaders() });
    if (!res.ok) return;
    const s = await res.json();

    document.getElementById("modal-session-title").textContent = `Session: ${s.name || s.id}`;
    document.getElementById("modal-session-id").textContent = s.id;
    document.getElementById("modal-session-type").textContent = s.type;
    document.getElementById("modal-session-sender").textContent = s.sender_email;
    document.getElementById("modal-session-counts").textContent = `${s.sent_count} Sent / ${s.total_recipients} Total`;

    const tbody = document.getElementById("modal-session-logs-tbody");
    tbody.innerHTML = "";

    const details = s.details || [];
    if (details.length === 0) {
      tbody.innerHTML = `<tr><td colspan="5" class="px-3 py-4 text-center text-gray-400">No individual recipient records in this session.</td></tr>`;
    } else {
      details.forEach(item => {
        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td class="px-3 py-2 font-mono font-medium">${item.recipient}</td>
          <td class="px-3 py-2 text-gray-600">${item.name || ''} ${item.company ? '(' + item.company + ')' : ''}</td>
          <td class="px-3 py-2 text-center">
            <span class="inline-flex px-1.5 py-0.5 rounded text-[10px] font-bold ${item.status === 'sent' ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-800'}">
              ${(item.status || '').toUpperCase()}
            </span>
          </td>
          <td class="px-3 py-2 text-gray-500 max-w-xs truncate" title="${item.details || ''}">${item.details || ''}</td>
          <td class="px-3 py-2 text-right font-mono text-gray-400">${item.timestamp || ''}</td>
        `;
        tbody.appendChild(tr);
      });
    }

    activeSessionId = s.id;
    document.getElementById("modal-session-detail").classList.remove("hidden");
  } catch (err) {
    alert("Failed to load session details: " + err.message);
  }
}

function closeSessionDetailModal() {
  document.getElementById("modal-session-detail").classList.add("hidden");
}

function downloadCurrentSessionCSV() {
  if (activeSessionId) {
    downloadSessionLogCSV(activeSessionId);
  }
}

function downloadSessionLogCSV(sessionId) {
  window.open(`/api/dashboard/sessions/${sessionId}/export`, "_blank");
}

async function deleteSessionById(sessionId) {
  if (!(await showCustomConfirm("Are you sure you want to delete this session?", "HEY! ARE YOU SURE?", "DELETE"))) return;
  try {
    const res = await fetch(`/api/dashboard/sessions/${sessionId}`, {
      method: "DELETE",
      headers: getAuthHeaders()
    });
    if (res.ok) {
      loadDashboardData();
    }
  } catch (err) {
    alert("Error: " + err.message);
  }
}

// ==========================================
// STANDALONE VALIDATOR TAB
// ==========================================
let standaloneValData = null;

async function runStandaloneValidation() {
  const text = document.getElementById("standalone-val-textarea").value;
  const emails = parseEmailList(text);
  if (emails.length === 0) {
    alert("Please enter at least one valid email to check.");
    return;
  }
  const checkMX = document.getElementById("check-val-mx").checked;
  const btn = document.getElementById("btn-run-standalone-val");
  btn.disabled = true;
  btn.innerHTML = `<span class="animate-spin mr-1">⌛</span> Checking...`;

  try {
    const res = await fetch("/api/validate", {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({ emails, check_mx: checkMX })
    });
    const data = await res.json();
    standaloneValData = data;
    (data.valid_emails || []).forEach(v => validatedInvalidEmails.delete((v.email || "").trim().toLowerCase()));
    (data.invalid_emails || []).forEach(v => validatedInvalidEmails.add((v.email || "").trim().toLowerCase()));

    await fetch("/api/validate/commit", {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({
        campaign_name: getCampaignName() || "Validator List",
        contacts: (data.valid_emails || []).map(v => ({ email: v.email })),
        valid_emails: data.valid_emails || [],
        invalid_emails: data.invalid_emails || []
      })
    });
    await loadGroups();
    loadDashboardData();

    document.getElementById("standalone-val-results").classList.remove("hidden");
    document.getElementById("standalone-valid-pill").textContent = `${data.valid_count} Valid`;
    document.getElementById("standalone-invalid-pill").textContent = `${data.invalid_count} Invalid`;

    const tbody = document.getElementById("tbody-standalone-val");
    tbody.innerHTML = "";
    data.all_results.forEach(item => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td class="px-3 py-2 font-mono font-medium ${item.is_valid ? 'text-gray-900' : 'text-rose-700'}">${item.email}</td>
        <td class="px-3 py-2">
          <span class="inline-flex px-2 py-0.5 rounded text-[11px] font-bold ${item.is_valid ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-800'}">
            ${item.is_valid ? 'VALID' : 'INVALID'}
          </span>
        </td>
        <td class="px-3 py-2 text-gray-600">${item.reason} ${item.mx_records.length ? '(' + item.mx_records.join(', ') + ')' : ''}</td>
      `;
      tbody.appendChild(tr);
    });

  } catch (err) {
    alert("Validation failed: " + err.message);
  } finally {
    btn.disabled = false;
    btn.innerHTML = `<i data-lucide="check-check" class="w-4 h-4 mr-1"></i><span>Validate Emails</span>`;
    lucide.createIcons();
  }
}

function downloadStandaloneValCSV() {
  if (!standaloneValData) return;
  const emails = standaloneValData.all_results.map(r => r.email);
  fetch("/api/validate/export", {
    method: "POST",
    headers: getAuthHeaders(),
    body: JSON.stringify({ emails, check_mx: true })
  })
  .then(res => res.blob())
  .then(blob => {
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "email_validation_results.csv";
    document.body.appendChild(a);
    a.click();
    a.remove();
  });
}

// ==========================================
// CONTACTS CSV TAB
// ==========================================
async function loadContacts() {
  try {
    const res = await fetch("/api/contacts", { headers: getAuthHeaders() });
    if (!res.ok) return;
    const data = await res.json();
    allContacts = data.contacts || [];
    const badgeContacts = document.getElementById("badge-contacts-count");
    if (badgeContacts) badgeContacts.textContent = allContacts.length;
    renderContactsTable();
  } catch (err) {
    console.error("Failed to load contacts:", err);
  }
}

function renderContactsTable() {
  const tbody = document.getElementById("contacts-table-body");
  if (!tbody) return;
  _contactsDirty = false;

  const rowsHtml = allContacts.map((c, idx) => `
    <tr class="hover:bg-gray-50">
      <td class="px-4 py-2.5">
        <input type="checkbox" class="contact-row-check rounded text-[#2a94f4]" value="${c.email}" data-idx="${idx}" onchange="updateContactsSelectionCount()">
      </td>
      <td class="px-4 py-2.5 font-mono text-gray-900">${c.email}</td>
      <td class="px-4 py-2.5 text-gray-700">${c.first_name || '-'}</td>
      <td class="px-4 py-2.5 text-gray-700">${c.last_name || '-'}</td>
      <td class="px-4 py-2.5 text-gray-700 font-medium">${c.company_name || '-'}</td>
      <td class="px-4 py-2.5 text-gray-500">${c.job_title || '-'}</td>
      <td class="px-4 py-2.5 text-gray-500">${c.website || '-'}</td>
    </tr>
  `).join("");
  tbody.innerHTML = rowsHtml;
}

function toggleSelectAllContacts(master) {
  document.querySelectorAll(".contact-row-check").forEach(cb => {
    cb.checked = master.checked;
  });
  updateContactsSelectionCount();
}

function updateContactsSelectionCount() {
  const checked = document.querySelectorAll(".contact-row-check:checked");
  document.getElementById("btn-insert-contacts-text").textContent = `Insert Selected (${checked.length})`;
}

function loadContactsIntoCompose() {
  const checked = document.querySelectorAll(".contact-row-check:checked");
  if (checked.length === 0) {
    alert("Please select at least one contact checkbox.");
    return;
  }
  const emails = Array.from(checked).map(c => c.value);
  document.getElementById("multiple-to-textarea").value = emails.join("\n");
  setReceiverMode("multiple");
  updateMultipleCount();
  switchTab("compose");
}

// ==========================================
// NGROK TUNNEL MANAGEMENT
// ==========================================
let currentNgrokStatus = null;

async function loadNgrokStatus() {
  try {
    const res = await fetch("/api/ngrok/status", { headers: getAuthHeaders() });
    if (!res.ok) return;
    const st = await res.json();
    currentNgrokStatus = st;
    updateNgrokUI(st);
  } catch (err) {
    console.warn("Could not load ngrok status:", err);
  }
}

function updateNgrokUI(st) {
  const dot = document.getElementById("bar-ngrok-dot");
  const text = document.getElementById("bar-ngrok-text");
  const badge = document.getElementById("ngrok-status-badge");
  const urlBox = document.getElementById("ngrok-url-box");
  const urlInput = document.getElementById("ngrok-public-url-input");
  const openLink = document.getElementById("ngrok-open-link");
  const btnStart = document.getElementById("btn-ngrok-start");
  const btnStop = document.getElementById("btn-ngrok-stop");
  const errorAlert = document.getElementById("ngrok-error-alert");
  const errorText = document.getElementById("ngrok-error-text");

  const barBtn = document.getElementById("bar-ngrok-btn");
  if (st.is_active && st.public_url) {
    // Header Bar (if present)
    if (dot && text && barBtn) {
      dot.className = "w-2 h-2 rounded-full bg-emerald-400 animate-pulse";
      text.textContent = `Ngrok: Online`;
      barBtn.title = `Public: ${st.public_url} (Click to manage)`;
    }

    // Modal
    badge.className = "px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-emerald-100 text-emerald-800 flex items-center";
    badge.innerHTML = `<span class="w-1.5 h-1.5 rounded-full bg-emerald-500 mr-1.5 animate-ping"></span><span>Active Online</span>`;
    urlBox.classList.remove("hidden");
    urlInput.value = st.public_url;
    openLink.href = st.public_url;

    btnStart.classList.add("hidden");
    btnStop.classList.remove("hidden");
  } else {
    // Header Bar (if present)
    if (dot && text && barBtn) {
      dot.className = "w-2 h-2 rounded-full bg-gray-400";
      text.textContent = "Ngrok: Offline";
      barBtn.title = "Ngrok tunnel offline. Click to start or configure.";
    }

    // Modal
    badge.className = "px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-gray-200 text-gray-700 flex items-center";
    badge.innerHTML = `<span class="w-1.5 h-1.5 rounded-full bg-gray-500 mr-1.5"></span><span>Inactive</span>`;
    urlBox.classList.add("hidden");

    btnStart.classList.remove("hidden");
    btnStop.classList.add("hidden");
  }

  // Populate config inputs
  if (st.custom_domain) {
    document.getElementById("ngrok-domain-input").value = st.custom_domain;
  }
  document.getElementById("ngrok-autostart-check").checked = !!st.auto_start;

  // Error alert
  if (st.error) {
    errorAlert.classList.remove("hidden");
    errorText.textContent = st.error;
  } else {
    errorAlert.classList.add("hidden");
  }
}

function openNgrokModal() {
  loadNgrokStatus();
  document.getElementById("modal-ngrok").classList.remove("hidden");
  lucide.createIcons();
}

function closeNgrokModal() {
  document.getElementById("modal-ngrok").classList.add("hidden");
}

async function startNgrokTunnelUI() {
  const btn = document.getElementById("btn-ngrok-start");
  const token = document.getElementById("ngrok-authtoken-input").value.trim();
  const domain = document.getElementById("ngrok-domain-input").value.trim();

  btn.disabled = true;
  btn.innerHTML = `<span class="animate-spin mr-1">⌛</span> Connecting...`;

  try {
    const res = await fetch("/api/ngrok/start", {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({
        port: 8080,
        authtoken: token || undefined,
        domain: domain || undefined
      })
    });
    const data = await res.json();
    if (res.ok && data.success) {
      await loadNgrokStatus();
    } else {
      document.getElementById("ngrok-error-alert").classList.remove("hidden");
      document.getElementById("ngrok-error-text").textContent = data.detail || data.error || "Failed to start tunnel.";
    }
  } catch (err) {
    document.getElementById("ngrok-error-alert").classList.remove("hidden");
    document.getElementById("ngrok-error-text").textContent = "Network error: " + err.message;
  } finally {
    btn.disabled = false;
    btn.innerHTML = `<i data-lucide="play" class="w-3.5 h-3.5 mr-1"></i><span>Start Tunnel</span>`;
    lucide.createIcons();
  }
}

async function stopNgrokTunnelUI() {
  const btn = document.getElementById("btn-ngrok-stop");
  btn.disabled = true;
  btn.innerHTML = `<span class="animate-spin mr-1">⌛</span> Stopping...`;

  try {
    const res = await fetch("/api/ngrok/stop", {
      method: "POST",
      headers: getAuthHeaders()
    });
    if (res.ok) {
      await loadNgrokStatus();
    }
  } catch (err) {
    alert("Error stopping tunnel: " + err.message);
  } finally {
    btn.disabled = false;
    btn.innerHTML = `<i data-lucide="square" class="w-3.5 h-3.5 mr-1"></i><span>Stop Tunnel</span>`;
    lucide.createIcons();
  }
}

async function saveNgrokConfigUI() {
  const authtoken = document.getElementById("ngrok-authtoken-input").value.trim();
  const custom_domain = document.getElementById("ngrok-domain-input").value.trim();
  const auto_start = document.getElementById("ngrok-autostart-check").checked;

  try {
    const res = await fetch("/api/ngrok/config", {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({
        authtoken: authtoken || undefined,
        custom_domain,
        auto_start
      })
    });
    if (res.ok) {
      alert("Ngrok settings saved successfully!");
      await loadNgrokStatus();
    } else {
      alert("Failed to save settings.");
    }
  } catch (err) {
    alert("Error: " + err.message);
  }
}

function copyNgrokUrl() {
  const input = document.getElementById("ngrok-public-url-input");
  input.select();
  navigator.clipboard.writeText(input.value).then(() => {
    const btnText = document.getElementById("btn-copy-ngrok-text");
    btnText.textContent = "Copied!";
    setTimeout(() => {
      btnText.textContent = "Copy";
    }, 2000);
  });
}

// ==========================================
// GAP BETWEEN EMAILS & SCHEDULING TIMING
// ==========================================
function getPauseSeconds() {
  const val = parseFloat(document.getElementById("compose-gap-val").value) || 2.0;
  const unit = document.getElementById("compose-gap-unit").value;
  return unit === "minutes" ? val * 60.0 : val;
}

function setGapPreset(val, unit) {
  document.getElementById("compose-gap-val").value = val;
  document.getElementById("compose-gap-unit").value = unit;
}

function toggleScheduleOptions() {
  const timing = document.getElementById("compose-send-timing").value;
  const banner = document.getElementById("schedule-options-banner");
  const label = document.getElementById("btn-direct-send-label");
  const timeInput = document.getElementById("compose-schedule-time");

  if (timing === "schedule") {
    banner.classList.remove("hidden");
    label.textContent = "Schedule Email Batch";
    // Pre-fill datetime to current time + 1 hour if empty
    if (!timeInput.value) {
      const now = new Date();
      now.setHours(now.getHours() + 1);
      timeInput.value = now.toISOString().slice(0, 16);
    }
  } else {
    banner.classList.add("hidden");
    label.textContent = "Sent";
  }
}

async function loadTimezones() {
  try {
    const res = await fetch("/api/timezones", { headers: getAuthHeaders() });
    if (!res.ok) return;
    allTimezones = await res.json();

    const composeTz = document.getElementById("compose-schedule-timezone");
    const followUpTz = document.getElementById("follow-up-schedule-timezone");

    const userTz = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

    [composeTz, followUpTz].forEach(sel => {
      if (!sel) return;
      sel.innerHTML = "";
      allTimezones.forEach(item => {
        const opt = document.createElement("option");
        opt.value = item.tz;
        opt.textContent = item.label;
        if (item.tz === userTz) opt.selected = true;
        sel.appendChild(opt);
      });
      if (!sel.value && sel.options.length > 0) sel.options[0].selected = true;
    });
  } catch (err) {
    console.error("Failed to load timezones:", err);
  }
}

// ==========================================
// CONTACT GROUPS MANAGEMENT
// ==========================================
async function loadGroups() {
  try {
    const res = await fetch("/api/groups", { headers: getAuthHeaders() });
    if (!res.ok) return;
    allGroups = await res.json();

    // Populate compose dropdown
    const select = document.getElementById("compose-group-select");
    if (select) {
      const prevVal = select.value;
      select.innerHTML = "";
      allGroups.forEach(g => {
        const opt = document.createElement("option");
        opt.value = g.id;
        opt.textContent = `${g.name} (${g.contact_count} contacts)`;
        select.appendChild(opt);
      });
      if (prevVal && allGroups.some(g => g.id === prevVal)) {
        select.value = prevVal;
      }
      if (select.value) {
        onGroupSelected(select.value);
      }
    }

    renderGroupCards();
    renderSidebarGroups();
  } catch (err) {
    console.error("Failed to load groups:", err);
  }
}

function renderSidebarGroups() {
  const container = document.getElementById("sidebar-groups-list");
  if (!container) return;
  if (allGroups.length === 0) {
    container.innerHTML = `<div class="text-[11px] text-gray-400 px-2 py-1">No groups saved yet</div>`;
    return;
  }
  container.innerHTML = allGroups.map(g => `
    <button onclick="selectGroupForCompose('${g.id}')" class="w-full text-left px-2.5 py-1.5 rounded-xl bg-white hover:bg-blue-50 border border-gray-200 hover:border-[#2a94f4] flex items-center justify-between text-[11px] transition">
      <span class="truncate font-medium text-gray-700 pr-1">${g.name}</span>
      <span class="flex items-center space-x-1 flex-shrink-0">
        ${g.is_validated_group ? '<span class="bg-emerald-100 text-emerald-700 text-[9px] font-bold px-1.5 py-0.2 rounded-full">Valid</span>' : ''}
        <span class="bg-blue-50 text-[#2a94f4] text-[10px] font-bold px-1.5 py-0.2 rounded-full">${g.contact_count || 0}</span>
      </span>
    </button>
  `).join("");
}

function onGroupSelected(groupId) {
  const group = allGroups.find(g => g.id === groupId);
  if (!group) return;

  const countBadge = document.getElementById("group-meta-count");
  const lastSentBadge = document.getElementById("group-meta-last-sent");

  if (countBadge) countBadge.textContent = `${group.contact_count} contacts`;
  if (lastSentBadge) {
    lastSentBadge.textContent = group.last_sent_at ? `Last sent: ${group.last_sent_at}` : 'Last sent: Never';
  }

  // Update contacts table with this group's contacts
  renderGroupContactsTable(group.contacts || []);
}

function renderGroupCards() {
  const container = document.getElementById("contact-groups-container");
  if (!container) return;

  if (allGroups.length === 0) {
    container.innerHTML = `
      <div class="col-span-full py-6 text-center text-gray-400 bg-gray-50 rounded border border-dashed">
        <p>No contact groups created yet.</p>
        <button onclick="openCsvMappingModal()" class="mt-2 px-4 py-1.5 bg-[#2a94f4] hover:bg-[#1b82e2] text-white rounded-full text-xs font-semibold">Upload CSV & Create First Group</button>
      </div>
    `;
    return;
  }

  container.innerHTML = "";
  allGroups.forEach(g => {
    const card = document.createElement("div");
    card.className = "bg-white p-4 rounded-2xl border border-gray-200 space-y-2 hover:border-[#2a94f4] transition";
    card.innerHTML = `
      <div class="flex items-start justify-between">
        <div>
          <h4 class="font-bold text-xs text-gray-800">${g.name}</h4>
          <span class="text-[11px] text-[#2a94f4] font-semibold">${g.contact_count} Contacts</span>
        </div>
        <span class="text-[10px] px-2 py-0.5 rounded-full ${g.last_sent_at ? 'bg-purple-100 text-purple-800 font-bold' : 'bg-gray-100 text-gray-600'}">
          ${g.last_sent_at ? 'Sent' : 'New'}
        </span>
      </div>
      <div class="text-[10px] text-gray-500 border-t pt-1.5 space-y-0.5">
        <div>Created: <span class="text-gray-700">${g.created_at ? g.created_at.slice(0, 10) : '-'}</span></div>
        <div>Last Sent: <span class="font-medium text-gray-800">${g.last_sent_at || 'Never'}</span></div>
      </div>
      <div class="pt-2 flex items-center justify-between border-t text-xs">
        <button onclick="selectGroupForCompose('${g.id}')" class="text-[#2a94f4] font-semibold hover:underline flex items-center space-x-1">
          <i data-lucide="send" class="w-3 h-3"></i>
          <span>Send to Group</span>
        </button>
        <button onclick="deleteGroupById('${g.id}')" class="text-red-500 hover:text-red-700 text-[11px]">Delete</button>
      </div>
    `;
    container.appendChild(card);
  });
  refreshIcons(container);
}

function renderGroupContactsTable(contactsList) {
  const tbody = document.getElementById("contacts-table-body");
  if (!tbody) return;
  tbody.innerHTML = "";

  contactsList.forEach((c, idx) => {
    const tr = document.createElement("tr");
    tr.className = "hover:bg-gray-50";
    tr.innerHTML = `
      <td class="px-4 py-2.5">
        <input type="checkbox" class="contact-row-check rounded text-[#2a94f4]" value="${c.email}" data-idx="${idx}" onchange="updateContactsSelectionCount()">
      </td>
      <td class="px-4 py-2.5 font-mono text-gray-900">${c.email}</td>
      <td class="px-4 py-2.5 text-gray-700">${c.first_name || '-'}</td>
      <td class="px-4 py-2.5 text-gray-700">${c.last_name || '-'}</td>
      <td class="px-4 py-2.5 text-gray-700 font-medium">${c.company_name || '-'}</td>
      <td class="px-4 py-2.5 text-gray-500">${c.job_title || '-'}</td>
      <td class="px-4 py-2.5 text-gray-500">${c.website || '-'}</td>
    `;
    tbody.appendChild(tr);
  });
}

function selectGroupForCompose(groupId) {
  switchTab("compose");
  setReceiverMode("group");
  const select = document.getElementById("compose-group-select");
  if (select) {
    select.value = groupId;
    onGroupSelected(groupId);
  }
}

async function deleteGroupById(groupId) {
  if (!(await showCustomConfirm("Are you sure you want to delete this contact group?", "HEY! ARE YOU SURE?", "DELETE"))) return;
  try {
    const res = await fetch(`/api/groups/${groupId}`, {
      method: "DELETE",
      headers: getAuthHeaders()
    });
    if (res.ok) {
      await loadGroups();
    }
  } catch (err) {
    alert("Error deleting group: " + err.message);
  }
}

// ==========================================
// CSV UPLOAD & FIELD MAPPING
// ==========================================
function toggleQuickNewGroupBox(forceState) {
  const box = document.getElementById("quick-new-group-box");
  if (!box) return;
  const shouldShow = typeof forceState === "boolean" ? forceState : box.classList.contains("hidden");
  box.classList.toggle("hidden", !shouldShow);
  if (shouldShow) {
    const nameEl = document.getElementById("quick-new-group-name");
    if (nameEl) setTimeout(() => nameEl.focus(), 40);
  }
}

async function createQuickGroupFromCompose() {
  const nameEl = document.getElementById("quick-new-group-name");
  const emailsEl = document.getElementById("quick-new-group-emails");
  const btn = document.getElementById("btn-create-quick-group");
  const name = (nameEl?.value || "").trim();
  if (!name) {
    alert("Please enter a group name.");
    return;
  }

  const rawEmails = (emailsEl?.value || "").trim();
  const contacts = rawEmails
    ? rawEmails.split(/[\s,;]+/).map(e => e.trim()).filter(e => e.includes("@")).map(email => ({ email, first_name: "", company_name: "" }))
    : [];

  if (btn) btn.disabled = true;
  try {
    const res = await fetch("/api/groups", {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({ name, contacts })
    });
    const data = await res.json();
    if (res.ok && data.success && data.group) {
      if (nameEl) nameEl.value = "";
      if (emailsEl) emailsEl.value = "";
      toggleQuickNewGroupBox(false);
      await loadGroups();
      const sel = document.getElementById("compose-group-select");
      if (sel) {
        sel.value = data.group.id;
        onGroupSelected(data.group.id);
      }
      notifyMasterDashboard(`Created group "${data.group.name}"`);
    } else {
      alert(data.detail || "Failed to create group.");
    }
  } catch (err) {
    alert("Error creating group: " + err.message);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function openCsvMappingModal() {
  document.getElementById("mapping-group-name").value = `Group ${allGroups.length + 1}`;
  document.getElementById("mapping-csv-file").value = "";
  document.getElementById("mapping-fields-section").classList.add("hidden");
  document.getElementById("mapping-file-status").textContent = "Select any contacts CSV file.";
  document.getElementById("btn-save-mapped-group").disabled = true;
  uploadedCsvData = null;
  document.getElementById("modal-csv-mapping").classList.remove("hidden");
  lucide.createIcons();
}

function closeCsvMappingModal() {
  document.getElementById("modal-csv-mapping").classList.add("hidden");
}

async function handleCsvFileSelected(fileInput) {
  const file = fileInput.files[0];
  if (!file) return;

  const status = document.getElementById("mapping-file-status");
  status.textContent = `Reading ${file.name}...`;

  const formData = new FormData();
  formData.append("file", file);

  try {
    const res = await fetch("/api/contacts/csv-preview", {
      method: "POST",
      headers: { "Authorization": `Bearer ${authToken}` },
      body: formData
    });
    const data = await res.json();
    if (!res.ok || !data.columns || data.columns.length === 0) {
      status.textContent = "Error: Invalid CSV or no header columns found.";
      return;
    }

    uploadedCsvData = data;
    status.textContent = `Loaded ${data.total_rows} rows from ${file.name}.`;
    document.getElementById("mapping-rows-count").textContent = `${data.total_rows} contacts detected`;
    renderMappingDropdowns(data.columns, data.preview_rows);
    document.getElementById("mapping-fields-section").classList.remove("hidden");
    document.getElementById("btn-save-mapped-group").disabled = false;
    updateMappingSamplePreview();
  } catch (err) {
    status.textContent = "Upload error: " + err.message;
  }
}

const TOOL_TARGET_FIELDS = [
  { field: "email", label: "email (Required)", required: true, autoPatterns: ["email", "mail", "e-mail"] },
  { field: "first_name", label: "First_Name", required: false, autoPatterns: ["first", "fname", "first_name", "given", "name"] },
  { field: "last_name", label: "Last_Name", required: false, autoPatterns: ["last", "lname", "last_name", "surname"] },
  { field: "company_name", label: "Company_Name", required: false, autoPatterns: ["company", "organization", "org", "business", "company_name"] },
  { field: "job_title", label: "Job_Title", required: false, autoPatterns: ["title", "job", "role", "position"] },
  { field: "website", label: "Website", required: false, autoPatterns: ["website", "site", "web", "domain", "url"] }
];

function renderMappingDropdowns(columns, previewRows) {
  const tbody = document.getElementById("mapping-table-tbody");
  tbody.innerHTML = "";

  TOOL_TARGET_FIELDS.forEach(tf => {
    const tr = document.createElement("tr");

    // Try auto-selecting based on name
    let matchedCol = "";
    for (const pattern of tf.autoPatterns) {
      const match = columns.find(c => c.toLowerCase().includes(pattern));
      if (match) {
        matchedCol = match;
        break;
      }
    }

    const optionsHtml = [
      `<option value="ignore">-- Do Not Import --</option>`,
      ...columns.map(c => `<option value="${c}" ${c === matchedCol ? 'selected' : ''}>${c}</option>`)
    ].join("");

    const sampleVal = (matchedCol && previewRows[0]) ? (previewRows[0][matchedCol] || '') : '-';

    tr.innerHTML = `
      <td class="px-3 py-2 font-semibold ${tf.required ? 'text-blue-900 font-bold' : 'text-gray-700'}">
        ${tf.label} ${tf.required ? '<span class="text-red-500">*</span>' : ''}
      </td>
      <td class="px-3 py-2">
        <select id="map-select-${tf.field}" onchange="updateMappingSamplePreview()" class="w-full bg-white border border-gray-300 rounded px-2 py-1 text-xs focus:ring-1 focus:ring-[#2a94f4]">
          ${optionsHtml}
        </select>
      </td>
      <td class="px-3 py-2 text-gray-500 font-mono text-[11px]" id="map-sample-${tf.field}">
        ${sampleVal || '-'}
      </td>
    `;
    tbody.appendChild(tr);
  });
}

function updateMappingSamplePreview() {
  if (!uploadedCsvData || !uploadedCsvData.preview_rows) return;
  const sampleDiv = document.getElementById("mapping-sample-preview");
  const firstRow = uploadedCsvData.preview_rows[0] || {};

  const mapping = {};
  TOOL_TARGET_FIELDS.forEach(tf => {
    const sel = document.getElementById(`map-select-${tf.field}`);
    const chosenCol = sel ? sel.value : "ignore";
    mapping[tf.field] = chosenCol;

    const sampleTd = document.getElementById(`map-sample-${tf.field}`);
    if (sampleTd) {
      sampleTd.textContent = (chosenCol !== "ignore" && firstRow[chosenCol]) ? firstRow[chosenCol] : '-';
    }
  });

  const previewItems = uploadedCsvData.preview_rows.slice(0, 3).map((r, i) => {
    const email = mapping.email !== "ignore" ? (r[mapping.email] || "") : "";
    const name = mapping.first_name !== "ignore" ? (r[mapping.first_name] || "") : "";
    const comp = mapping.company_name !== "ignore" ? (r[mapping.company_name] || "") : "";
    return `[#${i+1}] Email: ${email || '<empty>'} | Name: ${name || '-'} | Company: ${comp || '-'}`;
  });

  sampleDiv.innerHTML = previewItems.join("<br/>");
}

async function saveMappedGroup() {
  if (!uploadedCsvData || !uploadedCsvData.all_rows) {
    alert("Please upload a CSV file first.");
    return;
  }
  const groupName = document.getElementById("mapping-group-name").value.trim();
  if (!groupName) {
    alert("Please provide a name for this Contact Group (e.g. Group 1).");
    return;
  }

  // Build field mapping dict: { CSV_Column: tool_field }
  const field_mapping = {};
  let hasEmail = false;

  TOOL_TARGET_FIELDS.forEach(tf => {
    const sel = document.getElementById(`map-select-${tf.field}`);
    if (sel && sel.value !== "ignore") {
      field_mapping[sel.value] = tf.field;
      if (tf.field === "email") hasEmail = true;
    }
  });

  if (!hasEmail) {
    alert("Please map at least one CSV column to the required 'email' field.");
    return;
  }

  const btn = document.getElementById("btn-save-mapped-group");
  btn.disabled = true;
  btn.innerHTML = `<span class="animate-spin mr-1">⌛</span> Importing Contacts...`;

  try {
    const res = await fetch("/api/contacts/import-mapped", {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({
        group_name: groupName,
        field_mapping: field_mapping,
        rows: uploadedCsvData.all_rows
      })
    });
    const data = await res.json();
    if (res.ok && data.success) {
      alert(`🎉 Group Created Successfully!\n"${data.group.name}" saved with ${data.group.contact_count} contacts.`);
      closeCsvMappingModal();
      await loadGroups();
      selectGroupForCompose(data.group.id);
    } else {
      alert("Import error: " + (data.detail || "Failed to import contacts."));
    }
  } catch (err) {
    alert("Request error: " + err.message);
  } finally {
    btn.disabled = false;
    btn.innerHTML = `<i data-lucide="check" class="w-4 h-4 mr-1"></i><span>Save as Contact Group</span>`;
    lucide.createIcons();
  }
}

// ==========================================
// SCHEDULED DISPATCH QUEUE
// ==========================================
let currentScheduledJobs = [];

async function loadScheduledJobs() {
  try {
    const res = await fetch("/api/scheduled-jobs", { headers: getAuthHeaders() });
    if (!res.ok) return;
    const jobs = await res.json();
    currentScheduledJobs = Array.isArray(jobs) ? jobs : [];
    if (Array.isArray(campaignItems)) {
      let changed = false;
      campaignItems.forEach(c => {
        if (c.scheduledJobId) {
          const job = currentScheduledJobs.find(j => j.id === c.scheduledJobId);
          if (!job || (job.status !== "scheduled" && job.status !== "in_progress")) {
            c.isActive = false;
            c.scheduledJobId = null;
            changed = true;
          } else if (!c.isActive) {
            c.isActive = true;
            changed = true;
          }
        }
      });
      if (changed) {
        saveCampaignItemsToStorage();
        renderCampaignItems();
      }
    }
    renderScheduledJobs(currentScheduledJobs);
    renderComposeSendersList();
  } catch (err) {
    console.error("Failed to load scheduled jobs:", err);
  }
}

function renderScheduledJobs(jobs) {
  const tbody = document.getElementById("scheduled-table-body");
  if (!tbody) return;

  const activeJobs = jobs.filter(j => j.status === "scheduled" || j.status === "in_progress");

  if (activeJobs.length === 0) {
    tbody.innerHTML = `<tr><td colspan="6" class="px-4 py-4 text-center text-gray-400">No scheduled sending jobs currently queued.</td></tr>`;
    return;
  }

  tbody.innerHTML = "";
  activeJobs.forEach(j => {
    const tr = document.createElement("tr");
    tr.className = "hover:bg-purple-50/50";
    tr.innerHTML = `
      <td class="px-4 py-2.5 font-mono font-medium text-gray-800">${j.id}</td>
      <td class="px-4 py-2.5 font-semibold text-gray-900">
        <div>${j.session_name || 'Scheduled Send'}</div>
        <div class="text-[10px] text-gray-500 font-normal">${j.group_name || 'Group'} &bull; ${j.is_follow_up ? '<span class="text-purple-600 font-bold">Follow-Up</span>' : 'Initial'}</div>
      </td>
      <td class="px-4 py-2.5">
        <span class="font-bold text-purple-900">${j.scheduled_time_str}</span>
        <span class="text-[10px] bg-purple-100 text-purple-800 px-1.5 py-0.5 rounded font-mono ml-1">${j.timezone}</span>
      </td>
      <td class="px-4 py-2.5 text-center font-bold text-gray-800">${j.recipients ? j.recipients.length : 0}</td>
      <td class="px-4 py-2.5 text-center">
        <span class="inline-flex px-2 py-0.5 rounded text-[10px] font-bold ${j.status === 'in_progress' ? 'bg-amber-100 text-amber-800 animate-pulse' : 'bg-purple-100 text-purple-800'}">
          ${j.status.toUpperCase()}
        </span>
      </td>
      <td class="px-4 py-2.5 text-right">
        <button onclick="cancelScheduledJobById('${j.id}')" class="px-2 py-1 bg-rose-50 text-rose-600 hover:bg-rose-100 border border-rose-200 rounded text-xs font-medium">
          Cancel
        </button>
      </td>
    `;
    tbody.appendChild(tr);
  });
}

async function cancelScheduledJobById(jobId) {
  if (!(await showCustomConfirm("Are you sure you want to cancel this scheduled dispatch?", "HEY! ARE YOU SURE?", "CANCEL JOB"))) return;
  try {
    const res = await fetch(`/api/scheduled-jobs/${jobId}`, {
      method: "DELETE",
      headers: getAuthHeaders()
    });
    if (res.ok) {
      await loadScheduledJobs();
    }
  } catch (err) {
    alert("Failed to cancel job: " + err.message);
  }
}

// ==========================================
// FOLLOW-UP EMAIL DISPATCHER
// ==========================================
let currentFollowUpSession = null;

async function openFollowUpModal(sessionId) {
  try {
    const res = await fetch(`/api/dashboard/sessions/${sessionId}`, { headers: getAuthHeaders() });
    if (!res.ok) return;
    const s = await res.json();
    currentFollowUpSession = s;

    document.getElementById("follow-up-parent-id").value = s.id;
    document.getElementById("follow-up-subtitle").textContent = `Follow up with contacts from "${s.name || s.id}" (${s.created_at ? s.created_at.slice(0, 10) : ''})`;
    document.getElementById("follow-up-delivered-count").textContent = s.sent_count || 0;
    document.getElementById("follow-up-total-count").textContent = s.total_recipients || 0;

    // Pre-fill follow-up subject
    const origSub = s.subject || "our previous email";
    document.getElementById("follow-up-subject").value = origSub.toLowerCase().startsWith("re:") ? origSub : `Re: ${origSub}`;

    // Pre-fill body
    document.getElementById("follow-up-body").value = `Hi {first_name},\n\nI wanted to quickly follow up on my previous note regarding {company_name}.\n\nWould you have 5 to 10 minutes available this week for a brief conversation?\n\nBest Regards,\nHarshit\nProfilent`;

    document.getElementById("follow-up-timing").value = "now";
    document.getElementById("follow-up-schedule-row").classList.add("hidden");
    document.getElementById("btn-follow-up-label").textContent = "Dispatch Follow-Up Now";

    document.getElementById("modal-follow-up").classList.remove("hidden");
    lucide.createIcons();
  } catch (err) {
    alert("Error loading session for follow-up: " + err.message);
  }
}

function closeFollowUpModal() {
  document.getElementById("modal-follow-up").classList.add("hidden");
}

function setFollowUpDays(days) {
  const daysEl = document.getElementById("follow-up-days");
  if (daysEl) daysEl.value = days;
  updateFollowUpSchedulePreview();
}

function getComputedFollowUpDateTime() {
  const days = Math.max(0, parseInt(document.getElementById("follow-up-days")?.value || "0", 10) || 0);
  const timeVal = document.getElementById("follow-up-time")?.value || "10:00";
  const target = new Date();
  target.setDate(target.getDate() + days);
  const yyyy = target.getFullYear();
  const mm = String(target.getMonth() + 1).padStart(2, "0");
  const dd = String(target.getDate()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd}T${timeVal}`;
}

function updateFollowUpSchedulePreview() {
  const preview = document.getElementById("follow-up-schedule-preview");
  if (!preview) return;
  const days = Math.max(0, parseInt(document.getElementById("follow-up-days")?.value || "0", 10) || 0);
  const timeVal = document.getElementById("follow-up-time")?.value || "10:00";
  const tz = document.getElementById("follow-up-schedule-timezone")?.value || "UTC";
  const dt = getComputedFollowUpDateTime().replace("T", " at ");
  preview.textContent = `Will send in ${days} day(s) — ${dt} (${tz})`;
}

function toggleFollowUpSchedule(val) {
  const row = document.getElementById("follow-up-schedule-row");
  const label = document.getElementById("btn-follow-up-label");

  if (val === "schedule") {
    row.classList.remove("hidden");
    label.textContent = "Schedule Follow-Up";
    updateFollowUpSchedulePreview();
  } else {
    row.classList.add("hidden");
    label.textContent = "Dispatch Follow-Up Now";
  }
}

async function dispatchFollowUpAction() {
  if (!currentFollowUpSession) return;

  const parentId = document.getElementById("follow-up-parent-id").value;
  const subject = document.getElementById("follow-up-subject").value.trim();
  const body = document.getElementById("follow-up-body").value.trim();
  const audienceRadios = document.getElementsByName("follow-up-audience");
  let send_to = "sent_only";
  for (const r of audienceRadios) {
    if (r.checked) send_to = r.value;
  }

  const gapVal = parseFloat(document.getElementById("follow-up-gap-val").value) || 2.0;
  const gapUnit = document.getElementById("follow-up-gap-unit").value;
  const pause_seconds = gapUnit === "minutes" ? gapVal * 60.0 : gapVal;

  const timing = document.getElementById("follow-up-timing").value;
  const schedule = timing === "schedule";
  const timeInputVal = document.getElementById("follow-up-time")?.value;
  if (schedule && !timeInputVal) {
    alert("Please select the send time for the follow-up.");
    return;
  }
  const scheduled_time = schedule ? getComputedFollowUpDateTime() : null;
  const timezone = schedule ? document.getElementById("follow-up-schedule-timezone").value : "UTC";

  if (!subject) {
    alert("Please enter a follow-up subject.");
    return;
  }

  const btn = document.getElementById("btn-dispatch-follow-up");
  btn.disabled = true;

  try {
    const res = await fetch("/api/follow-up", {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({
        parent_session_id: parentId,
        subject,
        body,
        pause_seconds,
        send_to,
        schedule,
        scheduled_time,
        timezone
      })
    });
    const data = await res.json();
    if (res.ok && data.success) {
      closeFollowUpModal();
      if (data.scheduled) {
        alert(`✅ Follow-up scheduled successfully!\nDispatch queued for ${scheduled_time} (${timezone}).`);
        await loadScheduledJobs();
      } else {
        alert(`🚀 Follow-up dispatched to ${data.recipients_count} recipients!`);
        await loadDashboardData();
      }
      switchTab("dashboard");
    } else {
      alert("Follow-up error: " + (data.detail || "Failed to dispatch follow-up."));
    }
  } catch (err) {
    alert("Request error: " + err.message);
  } finally {
    btn.disabled = false;
  }
}

// ==========================================
// CAMPAIGN SIDEBAR & COMPOSE MODAL
// ==========================================
const CAMPAIGN_ITEMS_STORAGE_KEY = "profilent_campaign_items";
let campaignItems = [];
let activeCampaignItemId = null;

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function getCampaignStorageKey() {
  const uname = (currentLoggedInUser && currentLoggedInUser.username) ? currentLoggedInUser.username.trim().toLowerCase() : "admin";
  return `${CAMPAIGN_ITEMS_STORAGE_KEY}_${uname}`;
}

function loadCampaignItems() {
  try {
    const key = getCampaignStorageKey();
    let raw = localStorage.getItem(key);
    if (!raw && key === `${CAMPAIGN_ITEMS_STORAGE_KEY}_admin`) {
      raw = localStorage.getItem(CAMPAIGN_ITEMS_STORAGE_KEY);
    }
    campaignItems = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(campaignItems)) campaignItems = [];
  } catch (e) {
    campaignItems = [];
  }
  bindCampaignAutoSync();
  renderCampaignItems();
}

function saveCampaignItemsToStorage() {
  try {
    localStorage.setItem(getCampaignStorageKey(), JSON.stringify(campaignItems));
  } catch (e) {}
}

function createNewCampaignItem() {
  const modal = document.getElementById("modal-campaign-name-prompt");
  const inp = document.getElementById("prompt-campaign-name-input");
  if (!modal || !inp) return;
  inp.value = `Campaign ${campaignItems.length + 1}`;
  modal.classList.remove("hidden");
  refreshIcons();
  setTimeout(() => {
    inp.focus();
    inp.select();
  }, 50);
}

function closeCampaignNamePrompt() {
  const modal = document.getElementById("modal-campaign-name-prompt");
  if (modal) modal.classList.add("hidden");
}

let pendingCampaignItem = null;

function confirmCreateCampaignName() {
  const inp = document.getElementById("prompt-campaign-name-input");
  const campName = (inp?.value || "").trim();
  if (!campName) {
    alert("Please enter a campaign name.");
    return;
  }
  closeCampaignNamePrompt();

  const lockedMap = getLockedSenderMap(null);
  const firstUnlocked = currentSenders.find(s => !lockedMap.has(s.id));
  pendingCampaignItem = {
    id: "camp-" + Date.now(),
    name: campName,
    subject: "",
    body: "",
    signature: "",
    senderIds: firstUnlocked ? [firstUnlocked.id] : [],
    isActive: false,
    created_at: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
  };
  activeCampaignItemId = pendingCampaignItem.id;
  openCampaignComposeModal(pendingCampaignItem.id);
}

function openCampaignComposeModal(id) {
  const item = campaignItems.find(c => c.id === id) || (pendingCampaignItem && pendingCampaignItem.id === id ? pendingCampaignItem : null);
  if (item) {
    activeCampaignItemId = item.id;
    const nameEl = document.getElementById("sidebar-campaign-name");
    const subjEl = document.getElementById("compose-subject");
    const bodyEl = document.getElementById("compose-body");
    const sigEl = document.getElementById("compose-signature");
    const titleEl = document.getElementById("modal-campaign-compose-title");

    if (nameEl) nameEl.value = item.name || "";
    if (subjEl) subjEl.value = item.subject || "";
    setComposeBodyValue(item.body || "");
    if (sigEl) sigEl.value = item.signature || "";
    if (titleEl) titleEl.textContent = item.name || "Campaign Composer";
  }

  renderComposeSendersList();
  checkSenderPasswordPrompt();
  currentValidatedResults = null;
  const valPanel = document.getElementById("compose-validation-results");
  if (valPanel) valPanel.classList.add("hidden");
  const valBtn = document.getElementById("btn-validate-send");
  if (valBtn) valBtn.classList.remove("hidden");
  setComposeStepUI(1);

  const modal = document.getElementById("modal-campaign-compose");
  if (modal) {
    modal.classList.remove("hidden");
  }
  renderCampaignItems();
  refreshIcons();
}

function setComposeStepUI(step) {
  const setupEl = document.getElementById("compose-step-setup");
  const draftEl = document.getElementById("compose-step-draft");
  const previewEl = document.getElementById("compose-step-preview");
  const footerStep1 = document.getElementById("compose-footer-step1");
  const footerStep2 = document.getElementById("compose-footer-step2");
  const footerStep3 = document.getElementById("compose-footer-step3");
  const headerDraftActions = document.getElementById("compose-header-draft-actions");
  const badgeEl = document.getElementById("compose-step-badge");
  const valPanel = document.getElementById("compose-validation-results");
  const schedBanner = document.getElementById("schedule-options-banner");

  const isSetup = step === 1;
  const isDraft = step === 2;
  const isPreview = step === 3;

  const modalCard = document.getElementById("modal-campaign-compose-card");
  if (modalCard) {
    modalCard.classList.toggle("max-w-3xl", isSetup);
    modalCard.classList.toggle("max-w-5xl", isDraft);
    modalCard.classList.toggle("max-w-4xl", isPreview);
  }
  if (setupEl) setupEl.classList.toggle("hidden", !isSetup);
  if (schedBanner) {
    const timingVal = document.getElementById("compose-send-timing")?.value || "schedule";
    if (isPreview && timingVal === "schedule") {
      if (typeof toggleScheduleOptions === "function") toggleScheduleOptions();
    } else {
      schedBanner.classList.add("hidden");
    }
  }
  if (valPanel) {
    if (!isSetup) {
      valPanel.classList.add("hidden");
    } else if (currentValidatedResults) {
      valPanel.classList.remove("hidden");
    } else {
      valPanel.classList.add("hidden");
    }
  }
  if (isDraft) {
    const sigEl = document.getElementById("compose-signature");
    const sigDisplay = document.getElementById("compose-signature-display");
    const selIds = getSelectedSenderIds();
    const selectedSenders = selIds.map(id => currentSenders.find(s => s.id === id)).filter(Boolean);
    const firstSig = selectedSenders.length ? (selectedSenders[0].signature || "").trim() : "";
    if (sigEl) sigEl.value = firstSig;
    if (sigDisplay) {
      if (selectedSenders.length === 0) {
        sigDisplay.innerHTML = `<div class="px-3 py-2.5 text-slate-400 italic">No sender selected.</div>`;
      } else if (selectedSenders.length === 1) {
        const s = selectedSenders[0];
        const sigText = (s.signature || "").trim();
        sigDisplay.innerHTML = sigText
          ? `<div class="px-3 py-2.5 whitespace-pre-wrap text-slate-700">${escapeHtml(sigText)}</div>`
          : `<div class="px-3 py-2.5 text-slate-400 italic">No signature configured for ${escapeHtml(s.display_name || s.email)} (set it in Admin &rarr; Senders).</div>`;
      } else {
        const colsClass = selectedSenders.length === 2 ? "sm:grid-cols-2" : "sm:grid-cols-2 lg:grid-cols-3";
        sigDisplay.innerHTML = `<div class="grid grid-cols-1 ${colsClass} divide-y sm:divide-y-0 sm:divide-x divide-slate-200/80">${selectedSenders.map(s => {
          const sigText = (s.signature || "").trim();
          const bodyHtml = sigText
            ? `<div class="whitespace-pre-wrap text-slate-700">${escapeHtml(sigText)}</div>`
            : `<div class="italic text-slate-400">No signature configured</div>`;
          return `<div class="px-3.5 py-2.5 space-y-1"><div class="text-[10px] font-semibold uppercase tracking-wider text-slate-400">${escapeHtml(s.email || s.display_name)}</div>${bodyHtml}</div>`;
        }).join("")}</div>`;
      }
    }
  }
  if (draftEl) {
    if (isDraft) {
      draftEl.classList.remove("hidden", "draft-reveal-in");
      void draftEl.offsetWidth;
      draftEl.classList.add("draft-reveal-in");
    } else {
      draftEl.classList.add("hidden");
      draftEl.classList.remove("draft-reveal-in");
    }
  }
  if (previewEl) {
    if (isPreview) {
      previewEl.classList.remove("hidden", "draft-reveal-in");
      void previewEl.offsetWidth;
      previewEl.classList.add("draft-reveal-in");
    } else {
      previewEl.classList.add("hidden");
      previewEl.classList.remove("draft-reveal-in");
    }
  }
  if (footerStep1) footerStep1.classList.toggle("hidden", !isSetup);
  if (footerStep2) footerStep2.classList.toggle("hidden", !isDraft);
  if (footerStep3) footerStep3.classList.toggle("hidden", !isPreview);
  if (headerDraftActions) headerDraftActions.classList.toggle("hidden", isSetup);
  if (badgeEl) {
    badgeEl.textContent = isPreview
      ? "Step 3 · Final Preview & Send"
      : (isDraft ? "Step 2 · Draft" : "Step 1 · Setup & Validate");
  }
  refreshIcons();
}

function goToComposeStep(step) {
  if (step === 2) {
    const senderIds = getSelectedSenderIds();
    if (!senderIds || senderIds.length === 0) {
      alert("Please select at least one sender account before composing.");
      return;
    }
    const recipients = getSelectedRecipients();
    if (!recipients) return;
  }
  if (step === 3) {
    const subject = (document.getElementById("compose-subject")?.value || "").trim();
    const bodyRaw = (getComposeBodyValue() || "").trim();
    const bodyText = bodyRaw.replace(/<[^>]+>/g, "").trim();
    if (!subject) {
      alert("Please enter an email subject before continuing.");
      return;
    }
    if (!bodyText) {
      alert("Please enter your email message before continuing.");
      return;
    }
    const sig = document.getElementById("compose-signature")?.value || "";
    const campName = getCampaignName() || "Untitled Campaign";
    const senderNames = getSelectedSenderIds().map(id => {
      const s = currentSenders.find(x => x.id === id);
      return s ? (s.display_name || s.email) : id;
    });
    const sel = document.getElementById("compose-group-select");
    const grp = allGroups.find(g => g.id === (sel ? sel.value : null));
    const validCount = currentValidatedResults ? currentValidatedResults.valid_count : (grp ? grp.contact_count : 0);

    const setEl = (id, txt) => { const el = document.getElementById(id); if (el) el.textContent = txt; };
    setEl("final-preview-campaign", campName);
    setEl("final-preview-senders", senderNames.join(", ") || "None");
    setEl("final-preview-recipients", `${grp ? grp.name : "Group"} (${validCount} valid)`);
    setEl("final-preview-subject", subject);

    const bodyEl = document.getElementById("final-preview-body");
    if (bodyEl) {
      bodyEl.innerHTML = bodyRaw;
    }

    const sendersGrid = document.getElementById("final-preview-senders-grid");
    if (sendersGrid) {
      const selSenders = getSelectedSenderIds().map(id => currentSenders.find(x => x.id === id)).filter(Boolean);
      const validSet = currentValidatedResults && Array.isArray(currentValidatedResults.valid_emails)
        ? new Set(currentValidatedResults.valid_emails.map(v => (v.email || "").trim().toLowerCase()))
        : null;
      let allRecs = getSelectedRecipients() || [];
      if (validSet) {
        allRecs = allRecs.filter(r => validSet.has((r.email || "").trim().toLowerCase()));
      }

      const timingVal = document.getElementById("compose-send-timing")?.value || "schedule";
      const isDry = !!document.getElementById("check-dry-run")?.checked;
      const timingLabel = timingVal === "schedule" ? "Scheduled" : "Send Now";
      const colsClass = selSenders.length >= 4
        ? "lg:grid-cols-4 md:grid-cols-3 sm:grid-cols-2"
        : (selSenders.length === 3 ? "md:grid-cols-3 sm:grid-cols-2" : (selSenders.length === 2 ? "sm:grid-cols-2" : "grid-cols-1"));
      sendersGrid.className = `grid grid-cols-1 ${colsClass} gap-2`;

      sendersGrid.innerHTML = selSenders.map((s, idx) => {
        const assigned = allRecs.filter((_, rIdx) => (rIdx % selSenders.length) === idx);
        const sigText = (s.signature || "").trim();
        const headerBg = idx % 2 === 0 ? "bg-blue-50/70 border-blue-200/70" : "bg-emerald-50/60 border-emerald-200/70";
        const recPreview = assigned.length
          ? assigned.slice(0, 2).map(r => escapeHtml(r.email)).join(", ") + (assigned.length > 2 ? ` +${assigned.length - 2}` : "")
          : "0 assigned";
        return `<div class="bg-white border border-slate-200/90 rounded-xl overflow-hidden shadow-2xs text-[11px] flex flex-col">
          <div class="px-2.5 py-1.5 border-b ${headerBg} flex items-center justify-between gap-1">
            <span class="font-bold text-slate-800 uppercase text-[10px] tracking-wide truncate">Sender ${idx + 1}</span>
            <span class="text-[10px] font-semibold px-1.5 py-0.2 rounded-full bg-white text-slate-600 border border-slate-200/80 flex-shrink-0">${s.sent_today || 0}/${s.max_emails || 200}</span>
          </div>
          <div class="p-2 space-y-1.5 flex-1">
            <div class="bg-slate-50/80 border border-slate-200/60 rounded-lg px-2 py-1">
              <div class="font-semibold text-slate-800 truncate">${escapeHtml(s.display_name || s.email)}</div>
              <div class="font-mono text-[10px] text-slate-500 truncate">${escapeHtml(s.email)}</div>
            </div>
            <div class="bg-slate-50/80 border border-slate-200/60 rounded-lg px-2 py-1">
              <div class="text-[9px] font-semibold uppercase tracking-wider text-slate-400">Signature</div>
              <div class="text-slate-700 whitespace-pre-wrap text-[10px] max-h-10 overflow-y-auto">${sigText ? escapeHtml(sigText) : '<span class="italic text-slate-400">None</span>'}</div>
            </div>
            <div class="bg-slate-50/80 border border-slate-200/60 rounded-lg px-2 py-1 flex items-center justify-between gap-1">
              <span class="font-mono text-[10px] text-slate-600 truncate" title="${escapeHtml(assigned.map(r => r.email).join(', '))}">${assigned.length} to: ${recPreview}</span>
              <span class="font-semibold text-purple-700 text-[10px] flex-shrink-0">${timingLabel}${isDry ? '·Dry' : ''}</span>
            </div>
          </div>
        </div>`;
      }).join("");
    }
  }
  setComposeStepUI(step);
}

function openGroupEmailsPreviewModal() {
  const modal = document.getElementById("modal-group-emails-preview");
  const titleEl = document.getElementById("group-emails-preview-title");
  const subEl = document.getElementById("group-emails-preview-subtitle");
  const tbody = document.getElementById("group-emails-preview-body");
  if (!modal || !tbody) return;

  const sel = document.getElementById("compose-group-select");
  const grp = allGroups.find(g => g.id === (sel ? sel.value : null));
  const selSenders = getSelectedSenderIds().map(id => currentSenders.find(x => x.id === id)).filter(Boolean);
  const validSet = currentValidatedResults && Array.isArray(currentValidatedResults.valid_emails)
    ? new Set(currentValidatedResults.valid_emails.map(v => (v.email || "").trim().toLowerCase()))
    : null;

  let recs = getSelectedRecipients() || [];
  if (validSet) {
    recs = recs.filter(r => validSet.has((r.email || "").trim().toLowerCase()));
  }

  if (titleEl) titleEl.textContent = `${grp ? grp.name : "Contact Group"} — Emails Preview`;
  if (subEl) subEl.textContent = `${recs.length} validated recipient(s)`;

  if (recs.length === 0) {
    tbody.innerHTML = `<tr><td colspan="5" class="px-4 py-6 text-center text-slate-400">No emails in this group.</td></tr>`;
  } else {
    tbody.innerHTML = recs.map((r, i) => {
      const assigned = selSenders.length ? selSenders[i % selSenders.length] : null;
      const senderLabel = assigned ? (assigned.display_name || assigned.email) : "-";
      return `<tr class="hover:bg-slate-50/70">
        <td class="px-4 py-2 text-slate-400 font-mono">${i + 1}</td>
        <td class="px-4 py-2 font-mono text-slate-900 font-medium">${escapeHtml(r.email || "")}</td>
        <td class="px-4 py-2 text-slate-600">${escapeHtml(r.first_name || "-")}</td>
        <td class="px-4 py-2 text-slate-600">${escapeHtml(r.company_name || "-")}</td>
        <td class="px-4 py-2 text-[#2a94f4] font-medium">${escapeHtml(senderLabel)}</td>
      </tr>`;
    }).join("");
  }

  modal.classList.remove("hidden");
  refreshIcons();
}

function closeGroupEmailsPreviewModal() {
  const modal = document.getElementById("modal-group-emails-preview");
  if (modal) modal.classList.add("hidden");
}

function toggleCampaignActive(id, event) {
  if (event) event.stopPropagation();
  const item = campaignItems.find(c => c.id === id);
  if (!item) return;

  if (!item.isActive) {
    const senderIds = Array.isArray(item.senderIds) ? item.senderIds : [];
    if (senderIds.length === 0) {
      showCustomAlert("Please open Compose and select at least one sender for this campaign before activating it.", "NO SENDER SELECTED");
      return;
    }
    const lockedMap = getLockedSenderMap(item.id);
    const conflict = senderIds.find(sid => lockedMap.has(sid));
    if (conflict) {
      const sObj = currentSenders.find(x => x.id === conflict);
      const sLabel = sObj ? (sObj.email || sObj.display_name) : conflict;
      const otherCamp = lockedMap.get(conflict);
      showCustomAlert(`Sender "${sLabel}" is already in use by active campaign "${otherCamp}". Deactivate "${otherCamp}" first or choose a different sender.`, "SENDER ALREADY IN USE");
      return;
    }
    item.isActive = true;
  } else {
    item.isActive = false;
  }

  saveCampaignItemsToStorage();
  renderCampaignItems();
  renderComposeSendersList();
  notifyMasterDashboard(`"${item.name}" is now ${item.isActive ? "Active" : "Inactive"}`);
}

function closeCampaignComposeModal() {
  const modal = document.getElementById("modal-campaign-compose");
  if (modal) {
    modal.classList.add("hidden");
  }
  if (pendingCampaignItem && pendingCampaignItem.id === activeCampaignItemId) {
    pendingCampaignItem = null;
    activeCampaignItemId = null;
  }
}

async function deleteCampaignItem(id, event) {
  if (event) event.stopPropagation();
  const item = campaignItems.find(c => c.id === id);
  const label = item ? `"${item.name || 'Untitled Campaign'}"` : "this campaign";
  if (!(await showCustomConfirm(`Do you want to delete ${label}?`, "DELETE CAMPAIGN?", "DELETE"))) return;
  campaignItems = campaignItems.filter(c => c.id !== id);
  if (activeCampaignItemId === id) {
    activeCampaignItemId = null;
  }
  saveCampaignItemsToStorage();
  renderCampaignItems();
  notifyMasterDashboard(`Deleted ${label}`, { blink: false });
}

function syncActiveCampaignFromInputs() {
  if (!activeCampaignItemId) return;
  const item = campaignItems.find(c => c.id === activeCampaignItemId);
  if (!item) return;

  const nameVal = document.getElementById("sidebar-campaign-name")?.value.trim();
  const subjVal = document.getElementById("compose-subject")?.value;
  const bodyVal = getComposeBodyValue();
  const sigVal = document.getElementById("compose-signature")?.value;

  if (nameVal) item.name = nameVal;
  if (subjVal !== undefined) item.subject = subjVal;
  if (bodyVal !== undefined) item.body = bodyVal;
  if (sigVal !== undefined) item.signature = sigVal;
  item.senderIds = Array.from(document.querySelectorAll(".compose-sender-check:checked:not(:disabled)")).map(cb => cb.value);

  const titleEl = document.getElementById("modal-campaign-compose-title");
  if (titleEl && item.name) titleEl.textContent = item.name;

  saveCampaignItemsToStorage();
  renderCampaignItems();
}

let _campaignSyncBound = false;
function bindCampaignAutoSync() {
  if (_campaignSyncBound) return;
  _campaignSyncBound = true;
  const nameEl = document.getElementById("sidebar-campaign-name");
  if (nameEl) {
    nameEl.addEventListener("input", () => {
      const titleEl = document.getElementById("modal-campaign-compose-title");
      const val = nameEl.value.trim();
      if (titleEl && val) titleEl.textContent = val;
    });
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      const modal = document.getElementById("modal-campaign-compose");
      if (modal && !modal.classList.contains("hidden")) {
        closeCampaignComposeModal();
      }
    }
  });
}

function renderCampaignItems() {
  const sidebarList = document.getElementById("sidebar-campaigns-list");
  const mainList = document.getElementById("main-campaigns-list");
  const badge = document.getElementById("badge-campaign-items-count");
  if (badge) badge.textContent = campaignItems.length;
  const totalMetric = document.getElementById("camp-metric-total");
  if (totalMetric) totalMetric.textContent = campaignItems.length;

  const query = (document.getElementById("campaign-table-search")?.value || "").trim().toLowerCase();
  const filtered = query
    ? campaignItems.filter(c =>
        (c.name || "").toLowerCase().includes(query) ||
        (c.subject || "").toLowerCase().includes(query)
      )
    : campaignItems;

  const tableCount = document.getElementById("campaign-table-count");
  if (tableCount) tableCount.textContent = `${filtered.length} total`;

  if (sidebarList) {
    if (campaignItems.length === 0) {
      sidebarList.innerHTML = `<div class="text-[11px] text-slate-400 text-center py-3">No campaigns yet. Click Create Campaign.</div>`;
    } else {
      sidebarList.innerHTML = campaignItems.map(c => {
        const isActive = c.id === activeCampaignItemId;
        return `
          <div onclick="openCampaignComposeModal('${c.id}')" class="group flex items-center justify-between px-2.5 py-2 rounded-lg cursor-pointer transition border ${isActive ? 'bg-blue-50/80 border-blue-200 text-[#1b82e2]' : 'bg-white border-transparent hover:bg-slate-50 hover:border-slate-200 text-slate-700'}">
            <div class="min-w-0 flex-1 pr-2">
              <div class="text-xs font-semibold truncate">${escapeHtml(c.name || 'Untitled Campaign')}</div>
              <div class="text-[10px] text-slate-400 truncate">${escapeHtml(c.subject || 'No subject')}</div>
            </div>
            <button onclick="deleteCampaignItem('${c.id}', event)" title="Remove" class="opacity-0 group-hover:opacity-100 p-1 text-slate-400 hover:text-red-500 rounded transition">
              <i data-lucide="x" class="w-3 h-3"></i>
            </button>
          </div>
        `;
      }).join("");
    }
  }

  if (mainList) {
    if (filtered.length === 0) {
      mainList.innerHTML = `
        <tr>
          <td colspan="6" class="px-4 py-8 text-center text-slate-400 text-xs">
            ${query ? 'No campaigns match your search.' : 'No campaigns created yet. Click <b>Create Campaign</b> to start.'}
          </td>
        </tr>
      `;
    } else {
      mainList.innerHTML = filtered.map(c => {
        const isSelected = c.id === activeCampaignItemId;
        const senderIds = Array.isArray(c.senderIds) ? c.senderIds : [];
        const senderBadges = senderIds.length > 0
          ? senderIds.map(sid => {
              const sObj = currentSenders.find(x => x.id === sid);
              const label = sObj ? (sObj.display_name || sObj.email) : sid;
              return `<span class="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-medium bg-slate-100 text-slate-700 border border-slate-200">${escapeHtml(label)}</span>`;
            }).join(" ")
          : `<span class="text-[11px] text-slate-400 italic">None</span>`;

        const statusBtn = c.isActive
          ? `<button onclick="toggleCampaignActive('${c.id}', event)" title="Click to Deactivate" class="inline-flex items-center space-x-1 px-2.5 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200 hover:bg-emerald-100 transition"><span class="w-1.5 h-1.5 rounded-full bg-emerald-500"></span><span>Active</span></button>`
          : `<button onclick="toggleCampaignActive('${c.id}', event)" title="Click to Activate" class="inline-flex items-center space-x-1 px-2.5 py-0.5 rounded-full text-[10px] font-semibold bg-slate-100 text-slate-600 border border-slate-200 hover:bg-slate-200 transition"><span class="w-1.5 h-1.5 rounded-full bg-slate-400"></span><span>Inactive</span></button>`;

        return `
          <tr onclick="openCampaignComposeModal('${c.id}')" class="hover:bg-slate-50/90 cursor-pointer transition ${isSelected ? 'bg-blue-50/40' : ''}">
            <td class="px-4 py-2.5">
              <div class="flex items-center space-x-2">
                <div class="w-6 h-6 rounded-md bg-blue-50 text-[#2a94f4] flex items-center justify-center flex-shrink-0">
                  <i data-lucide="mail" class="w-3.5 h-3.5"></i>
                </div>
                <span class="font-semibold text-slate-800">${escapeHtml(c.name || 'Untitled Campaign')}</span>
              </div>
            </td>
            <td class="px-4 py-2.5 text-slate-600 max-w-xs truncate">${escapeHtml(c.subject || 'No subject')}</td>
            <td class="px-4 py-2.5">
              <div class="flex flex-wrap gap-1">${senderBadges}</div>
            </td>
            <td class="px-4 py-2.5 text-center whitespace-nowrap">${statusBtn}</td>
            <td class="px-4 py-2.5 text-slate-400 whitespace-nowrap">${escapeHtml(c.created_at || '-')}</td>
            <td class="px-4 py-2.5 text-right whitespace-nowrap">
              <div class="inline-flex items-center space-x-2">
                <button onclick="event.stopPropagation(); openCampaignComposeModal('${c.id}')" class="px-2.5 py-1 bg-blue-50 hover:bg-blue-100 text-[#2a94f4] rounded-md text-[11px] font-medium transition">Compose</button>
                <button onclick="deleteCampaignItem('${c.id}', event)" class="px-2 py-1 text-slate-400 hover:text-red-600 hover:bg-red-50 rounded-md text-[11px] transition" title="Delete">
                  <i data-lucide="trash-2" class="w-3.5 h-3.5"></i>
                </button>
              </div>
            </td>
          </tr>
        `;
      }).join("");
    }
  }
  refreshIcons();
}

function renderCampaignResultsTable(sessions) {
  const tbody = document.getElementById("campaign-results-tbody");
  const countEl = document.getElementById("campaign-results-count");
  if (!tbody) return;
  const list = Array.isArray(sessions) ? sessions : [];
  if (countEl) countEl.textContent = `${list.length} sessions`;
  if (list.length === 0) {
    tbody.innerHTML = `<tr><td colspan="7" class="px-4 py-6 text-center text-slate-400 text-xs">No mailmerge dispatch results yet.</td></tr>`;
    return;
  }
  tbody.innerHTML = list.map(s => {
    const status = (s.status || "completed").toLowerCase();
    let badgeClass = "bg-slate-100 text-slate-700 border-slate-200";
    if (status === "completed") badgeClass = "bg-emerald-50 text-emerald-700 border-emerald-200";
    else if (status === "partial") badgeClass = "bg-amber-50 text-amber-700 border-amber-200";
    else if (status === "failed") badgeClass = "bg-rose-50 text-rose-700 border-rose-200";
    else if (status === "in_progress") badgeClass = "bg-blue-50 text-[#2a94f4] border-blue-200 animate-pulse";

    return `
      <tr class="hover:bg-slate-50/90 transition">
        <td class="px-4 py-2.5 font-mono text-[11px] text-slate-800 whitespace-nowrap">
          <div class="font-semibold">${escapeHtml(s.id)}</div>
          <div class="text-[10px] text-slate-400 font-sans">${escapeHtml(s.created_at || "-")}</div>
        </td>
        <td class="px-4 py-2.5">
          <div class="font-semibold text-slate-800 flex items-center space-x-1.5">
            <span>${escapeHtml(s.name || "Mailmerge Session")}</span>
            ${s.is_follow_up ? '<span class="text-[9px] bg-purple-100 text-purple-800 px-1.5 py-0.5 rounded font-bold">Follow-Up</span>' : ""}
          </div>
          <div class="text-[11px] text-slate-500 flex items-center space-x-2 mt-0.5">
            <span>${s.type === "validated" ? "🛡️ Validated" : "⚡ Direct"}</span>
            ${s.group_name ? `<span class="bg-blue-50 text-[#2a94f4] px-1.5 py-0.5 rounded text-[10px] font-medium font-mono">${escapeHtml(s.group_name)}</span>` : ""}
          </div>
        </td>
        <td class="px-4 py-2.5 font-mono text-slate-600 text-[11px]">${escapeHtml(s.sender_email || "-")}</td>
        <td class="px-4 py-2.5 text-center font-semibold text-slate-800">${s.total_recipients ?? 0}</td>
        <td class="px-4 py-2.5 text-center font-medium whitespace-nowrap">
          <span class="text-emerald-600 font-bold">${s.sent_count ?? 0}</span> / <span class="text-rose-600">${s.failed_count ?? 0}</span>
        </td>
        <td class="px-4 py-2.5 text-center">
          <span class="inline-flex px-2 py-0.5 rounded-full text-[10px] font-bold border ${badgeClass}">
            ${escapeHtml(status.toUpperCase())}
          </span>
        </td>
        <td class="px-4 py-2.5 text-right whitespace-nowrap space-x-1">
          <button onclick="openFollowUpModal('${s.id}')" class="px-2 py-1 bg-purple-50 hover:bg-purple-100 text-purple-700 font-semibold rounded text-[11px] inline-flex items-center space-x-1 border border-purple-200" title="Send Follow-up to Group">
            <i data-lucide="mail-reply" class="w-3 h-3"></i>
            <span>Follow-up</span>
          </button>
          <button onclick="viewSessionDetails('${s.id}')" class="px-2 py-1 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded text-[11px]">Log</button>
          <button onclick="downloadSessionLogCSV('${s.id}')" class="px-2 py-1 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded text-[11px]" title="Download CSV">CSV</button>
          <button onclick="deleteSessionById('${s.id}')" class="px-1.5 py-1 text-red-500 hover:text-red-700 text-[11px]" title="Delete">Delete</button>
        </td>
      </tr>
    `;
  }).join("");
  refreshIcons(tbody);
}
