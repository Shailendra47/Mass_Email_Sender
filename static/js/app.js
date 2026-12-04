// Profilent Mass Mail Sender & Mailmerge Client App
let authToken = localStorage.getItem("profilent_mail_token") || "";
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
  if (authToken) {
    checkAuth();
  } else {
    showLoginModal();
  }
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
      localStorage.setItem("profilent_mail_token", authToken);
      hideLoginModal();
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
  try {
    const res = await fetch("/api/me", { headers: getAuthHeaders() });
    if (res.ok) {
      hideLoginModal();
      initApp();
    } else {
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
    await fetch("/api/logout", { method: "POST", headers: getAuthHeaders() });
  } catch (e) {}
  localStorage.removeItem("profilent_mail_token");
  authToken = "";
  showLoginModal();
}

// ==========================================
// APP INITIALIZATION
// ==========================================
async function initApp() {
  await Promise.all([
    loadSenders(),
    loadDraft(),
    loadContacts(),
    loadGroups(),
    loadTimezones(),
    loadDashboardData(),
    loadNgrokStatus(),
    loadScheduledJobs()
  ]);
  loadCampaignItems();
  if (!_iconsInitialized) {
    refreshIcons();
    _iconsInitialized = true;
  }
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
  const invalidEl = document.getElementById("master-sub-invalid");
  const bouncedEl = document.getElementById("master-sub-bounced");
  const validatedEl = document.getElementById("master-sub-validated");

  [overviewEl, mailmergeHost, contactsHost, invalidEl, bouncedEl, validatedEl].forEach(el => {
    if (el) el.classList.add("hidden");
  });

  document.querySelectorAll(".master-sub-btn").forEach(btn => {
    btn.classList.remove("bg-[#2a94f4]", "text-white", "font-semibold");
    btn.classList.add("bg-gray-100", "text-gray-700", "font-medium");
  });

  const activeBtn = document.getElementById(`master-sub-btn-${subName}`);
  if (activeBtn) {
    activeBtn.classList.remove("bg-gray-100", "text-gray-700", "font-medium");
    activeBtn.classList.add("bg-[#2a94f4]", "text-white", "font-semibold");
  }

  if (subName === "overview") {
    if (overviewEl) overviewEl.classList.remove("hidden");
    loadMasterDashboard();
  } else if (subName === "mailmerge") {
    const dashEl = document.getElementById("tab-content-dashboard");
    if (mailmergeHost && dashEl) {
      mailmergeHost.appendChild(dashEl);
      dashEl.classList.remove("hidden");
      mailmergeHost.classList.remove("hidden");
    }
    loadDashboardData();
  } else if (subName === "contacts") {
    const contactsEl = document.getElementById("tab-content-contacts");
    if (contactsHost && contactsEl) {
      contactsHost.appendChild(contactsEl);
      contactsEl.classList.remove("hidden");
      contactsHost.classList.remove("hidden");
    }
    if (_contactsDirty) renderContactsTable();
  } else if (subName === "invalid") {
    if (invalidEl) invalidEl.classList.remove("hidden");
    loadMasterDashboard();
  } else if (subName === "bounced") {
    if (bouncedEl) bouncedEl.classList.remove("hidden");
    loadMasterDashboard();
  } else if (subName === "validated") {
    if (validatedEl) validatedEl.classList.remove("hidden");
    loadMasterDashboard();
  }
  refreshIcons();
}

function switchTab(tabName) {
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

function getSelectedSenderIds() {
  const checked = Array.from(document.querySelectorAll(".compose-sender-check:checked")).map(cb => cb.value);
  if (checked.length > 0) return checked;
  return currentSenders.length > 0 ? [currentSenders[0].id] : [];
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
  const boxes = Array.from(document.querySelectorAll(".compose-sender-check"));
  if (boxes.length === 0) return;
  const allChecked = boxes.every(cb => cb.checked);
  boxes.forEach(cb => { cb.checked = !allChecked; });
  checkSenderPasswordPrompt();
}

async function loadSenders() {
  try {
    const res = await fetch("/api/senders", { headers: getAuthHeaders() });
    if (!res.ok) return;
    currentSenders = await res.json();

    // Populate From multi-sender checkboxes with per-sender mail amount input
    const container = document.getElementById("compose-senders-list");
    const prevChecked = new Set(Array.from(document.querySelectorAll(".compose-sender-check:checked")).map(cb => cb.value));
    const prevLimits = {};
    currentSenders.forEach(s => {
      const el = document.getElementById(`compose-sender-limit-${s.id}`);
      if (el && el.value) prevLimits[s.id] = el.value;
    });
    if (container) container.innerHTML = "";

    currentSenders.forEach((s, idx) => {
      const isChecked = prevChecked.size > 0 ? prevChecked.has(s.id) : idx === 0;
      const savedLimit = prevLimits[s.id] || "";
      if (container) {
        const label = document.createElement("label");
        label.className = "inline-flex items-center space-x-1.5 px-3 py-1 rounded-full border border-gray-300 bg-gray-50 hover:bg-blue-50 text-xs cursor-pointer transition";
        label.innerHTML = `
          <input type="checkbox" class="compose-sender-check rounded text-[#2a94f4]" value="${s.id}" ${isChecked ? "checked" : ""} onchange="checkSenderPasswordPrompt()">
          <span class="font-medium text-gray-800">${s.display_name || s.email}</span>
          <span class="text-[10px] text-gray-500">(${s.sent_today || 0}/${s.max_emails})</span>
          <input type="number" id="compose-sender-limit-${s.id}" value="${savedLimit}" min="1" max="10000" placeholder="Max" title="Set number of mails this sender sends in this campaign" onclick="event.stopPropagation()" class="w-12 bg-white border border-gray-300 rounded-full px-1.5 py-0.2 text-[10px] text-center font-semibold focus:ring-1 focus:ring-[#2a94f4]">
        `;
        container.appendChild(label);
      }
    });

    document.getElementById("badge-sender-count").textContent = currentSenders.length;

    renderSendersCards();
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

  if (!email || !email.includes("@")) {
    alert("Please enter a valid email address.");
    return;
  }

  const payload = {
    email, display_name, smtp_server, smtp_port, imap_server, imap_port, sent_folder, max_emails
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
    document.getElementById("compose-body").value = draft.body || "";
    document.getElementById("compose-signature").value = draft.signature || "";
  } catch (err) {
    console.error("Failed to load draft:", err);
  }
}

async function saveCurrentDraft() {
  const subject = document.getElementById("compose-subject").value;
  const body = document.getElementById("compose-body").value;
  const signature = document.getElementById("compose-signature").value;

  try {
    const res = await fetch("/api/draft", {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({ subject, body, signature })
    });
    if (res.ok) {
      alert("Draft saved successfully.");
    }
  } catch (err) {
    alert("Failed to save draft: " + err.message);
  }
}

function formatDoc(cmd, val = null) {
  const textarea = document.getElementById("compose-body");
  const start = textarea.selectionStart;
  const end = textarea.selectionEnd;
  const selectedText = textarea.value.substring(start, end);

  let replacement = "";
  if (cmd === "bold") replacement = `**${selectedText || 'bold text'}**`;
  else if (cmd === "italic") replacement = `*${selectedText || 'italic text'}*`;
  else if (cmd === "underline") replacement = `<u>${selectedText || 'underlined text'}</u>`;
  else if (cmd === "insertUnorderedList") replacement = `\n- ${selectedText || 'List item'}`;
  else if (cmd === "insertOrderedList") replacement = `\n1. ${selectedText || 'List item'}`;
  else if (cmd === "removeFormat") replacement = selectedText.replace(/[*_<u><\/u>]/g, '');

  if (replacement) {
    textarea.setRangeText(replacement, start, end, 'select');
    textarea.focus();
  }
}

function insertLinkPrompt() {
  const url = prompt("Enter link URL (e.g. https://profilent.digital):", "https://");
  if (!url) return;
  const textarea = document.getElementById("compose-body");
  const start = textarea.selectionStart;
  const end = textarea.selectionEnd;
  const selectedText = textarea.value.substring(start, end) || url;
  textarea.setRangeText(`[${selectedText}](${url})`, start, end, 'select');
  textarea.focus();
}

function insertTag(field, tag) {
  if (field === "subject") {
    const el = document.getElementById("compose-subject");
    const start = el.selectionStart;
    const end = el.selectionEnd;
    el.setRangeText(tag, start, end, 'end');
    el.focus();
  } else {
    const el = document.getElementById("compose-body");
    const start = el.selectionStart;
    const end = el.selectionEnd;
    el.setRangeText(tag, start, end, 'end');
    el.focus();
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
  currentReceiverMode = mode;
  const btnGroup = document.getElementById("btn-mode-group");
  const btnMultiple = document.getElementById("btn-mode-multiple");
  const btnSingle = document.getElementById("btn-mode-single");

  const groupBox = document.getElementById("receiver-group-box");
  const multipleBox = document.getElementById("receiver-multiple-box");
  const singleBox = document.getElementById("receiver-single-box");

  const groupActions = document.getElementById("group-quick-actions");
  const multipleActions = document.getElementById("multiple-quick-actions");

  const baseBtn = "px-3.5 py-1 rounded-full inline-flex items-center space-x-1.5 whitespace-nowrap transition";
  const idleBtn = `${baseBtn} text-gray-600 hover:text-gray-900`;
  const activeBtn = `${baseBtn} bg-white text-[#2a94f4] font-semibold`;

  if (btnGroup) btnGroup.className = idleBtn;
  if (btnMultiple) btnMultiple.className = idleBtn;
  if (btnSingle) btnSingle.className = idleBtn;

  [groupBox, multipleBox, singleBox, groupActions, multipleActions].forEach(el => {
    if (el) el.classList.add("hidden");
  });

  if (mode === "group") {
    if (btnGroup) btnGroup.className = activeBtn;
    if (groupBox) groupBox.classList.remove("hidden");
    if (groupActions) groupActions.classList.remove("hidden");
  } else if (mode === "multiple") {
    if (btnMultiple) btnMultiple.className = activeBtn;
    if (multipleBox) multipleBox.classList.remove("hidden");
    if (multipleActions) multipleActions.classList.remove("hidden");
    updateMultipleCount();
  } else {
    if (btnSingle) btnSingle.className = activeBtn;
    if (singleBox) singleBox.classList.remove("hidden");
  }
}

document.getElementById("multiple-to-textarea").addEventListener("input", updateMultipleCount);

function updateMultipleCount() {
  const text = document.getElementById("multiple-to-textarea").value;
  const emails = parseEmailList(text);
  const badge = document.getElementById("multiple-count-badge");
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
  const body = document.getElementById("compose-body").value;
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

// PATH 1: Direct Sent (Right directly to sent & saved in Dashboard)
async function triggerDirectSend() {
  let recipients = getSelectedRecipients();
  if (!recipients) return;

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

  const skippedNote = excludedCount > 0 ? ` (${excludedCount} invalid email(s) excluded)` : "";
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
  const recipients = getSelectedRecipients();
  if (!recipients) return;

  const panel = document.getElementById("compose-validation-results");
  const tbody = document.getElementById("tbody-inline-validation");
  const validPill = document.getElementById("val-pill-valid");
  const invalidPill = document.getElementById("val-pill-invalid");
  const sendBtn = document.getElementById("btn-text-send-validated");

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

    validPill.textContent = `${data.valid_count} Valid`;
    invalidPill.textContent = `${data.invalid_count} Invalid`;
    sendBtn.textContent = `Sent the Validated Mail (${data.valid_count})`;

    tbody.innerHTML = "";
    data.all_results.forEach(item => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td class="px-3 py-2 font-mono ${item.is_valid ? 'text-gray-900' : 'text-red-700 font-semibold'}">${item.email}</td>
        <td class="px-3 py-2">
          <span class="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-semibold ${item.is_valid ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-800'}">
            ${item.is_valid ? 'VALID' : 'INVALID'}
          </span>
        </td>
        <td class="px-3 py-2 text-gray-500">${item.reason} ${item.mx_records.length ? '(' + item.mx_records.join(', ') + ')' : ''}</td>
      `;
      tbody.appendChild(tr);
    });

    // Commit validated emails to DB + separate Validated Group, remove invalid from source group & save to Master Dashboard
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

  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="3" class="px-3 py-4 text-center text-red-500">Validation failed: ${err.message}</td></tr>`;
  }
}

function closeValidationPanel() {
  document.getElementById("compose-validation-results").classList.add("hidden");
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
  const body = document.getElementById("compose-body").value;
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
      }

      if (st.status === "completed" || st.status === "partial" || st.status === "failed") {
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
    const [statsRes, sessionsRes, suppRes] = await Promise.all([
      fetch("/api/dashboard/stats", { headers: getAuthHeaders() }),
      fetch("/api/dashboard/sessions", { headers: getAuthHeaders() }),
      fetch("/api/master/suppression", { headers: getAuthHeaders() })
    ]);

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

function renderMasterSuppressionTable(supp) {
  const invBody = document.getElementById("master-invalid-table-body");
  const bncBody = document.getElementById("master-bounced-table-body");
  const valBody = document.getElementById("master-validated-table-body");
  const invBadge = document.getElementById("badge-invalid-count");
  const bncBadge = document.getElementById("badge-bounced-count");
  const navMasterBadge = document.getElementById("badge-master-count");

  const invalids = supp.invalid_emails || [];
  const bounced = supp.bounced_emails || [];
  const validated = supp.validated_emails || [];

  if (navMasterBadge) navMasterBadge.textContent = invalids.length + bounced.length;
  if (invBadge) invBadge.textContent = `${invalids.length} Invalid`;
  if (bncBadge) bncBadge.textContent = `${bounced.length} Bounced`;

  if (invBody) {
    invBody.innerHTML = invalids.length === 0
      ? `<tr><td colspan="4" class="px-4 py-4 text-center text-gray-400">No invalid emails recorded yet.</td></tr>`
      : invalids.map(x => `
        <tr class="hover:bg-gray-50">
          <td class="px-4 py-2 font-mono font-medium text-gray-900">${x.email}</td>
          <td class="px-4 py-2 text-gray-600">${x.source || 'Email Validator'}</td>
          <td class="px-4 py-2 text-gray-500 max-w-xs truncate" title="${x.reason || ''}">${x.reason || 'Invalid email'}</td>
          <td class="px-4 py-2 text-right font-mono text-gray-400">${x.recorded_at || ''}</td>
        </tr>
      `).join("");
  }

  if (bncBody) {
    bncBody.innerHTML = bounced.length === 0
      ? `<tr><td colspan="3" class="px-4 py-4 text-center text-gray-400">No bounced emails recorded yet.</td></tr>`
      : bounced.map(x => `
        <tr class="hover:bg-gray-50">
          <td class="px-4 py-2 font-mono font-medium text-rose-700">${x.email}</td>
          <td class="px-4 py-2 text-gray-500 max-w-md truncate" title="${x.reason || ''}">${x.reason || 'Bounced / rejected'}</td>
          <td class="px-4 py-2 text-right font-mono text-gray-400">${x.bounced_at || ''}</td>
        </tr>
      `).join("");
  }

  if (valBody) {
    if (validated.length === 0) {
      valBody.innerHTML = `<tr><td colspan="4" class="px-4 py-4 text-center text-gray-400">No validated emails recorded yet.</td></tr>`;
    } else {
      valBody.innerHTML = validated.map(v => `
        <tr class="hover:bg-gray-50">
          <td class="px-4 py-2 font-mono font-medium text-gray-900">${v.email}</td>
          <td class="px-4 py-2 text-gray-600">${v.source || 'Email Validator'}</td>
          <td class="px-4 py-2 text-gray-500 font-mono text-[11px]">${(v.mx_records || []).join(', ') || 'Verified'}</td>
          <td class="px-4 py-2 text-right font-mono text-gray-400">${v.validated_at || ''}</td>
        </tr>
      `).join("");
    }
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
    label.textContent = "Direct Sent";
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
async function loadScheduledJobs() {
  try {
    const res = await fetch("/api/scheduled-jobs", { headers: getAuthHeaders() });
    if (!res.ok) return;
    const jobs = await res.json();
    renderScheduledJobs(jobs);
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

function toggleFollowUpSchedule(val) {
  const row = document.getElementById("follow-up-schedule-row");
  const label = document.getElementById("btn-follow-up-label");
  const timeInput = document.getElementById("follow-up-schedule-time");

  if (val === "schedule") {
    row.classList.remove("hidden");
    label.textContent = "Schedule Follow-Up";
    if (!timeInput.value) {
      const d = new Date();
      d.setDate(d.getDate() + 3); // 3 days follow-up default
      timeInput.value = d.toISOString().slice(0, 16);
    }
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
  const scheduled_time = schedule ? document.getElementById("follow-up-schedule-time").value : null;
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

function loadCampaignItems() {
  try {
    const raw = localStorage.getItem(CAMPAIGN_ITEMS_STORAGE_KEY);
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
    localStorage.setItem(CAMPAIGN_ITEMS_STORAGE_KEY, JSON.stringify(campaignItems));
  } catch (e) {}
}

function createNewCampaignItem() {
  const num = campaignItems.length + 1;
  const newItem = {
    id: "camp-" + Date.now(),
    name: `Campaign ${num}`,
    subject: document.getElementById("compose-subject")?.value || "Hi {first_name}, can we connect?",
    body: document.getElementById("compose-body")?.value || "",
    signature: document.getElementById("compose-signature")?.value || "",
    created_at: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
  };
  campaignItems.unshift(newItem);
  saveCampaignItemsToStorage();
  renderCampaignItems();
  openCampaignComposeModal(newItem.id);
}

function openCampaignComposeModal(id) {
  const item = campaignItems.find(c => c.id === id);
  if (item) {
    activeCampaignItemId = item.id;
    const nameEl = document.getElementById("sidebar-campaign-name");
    const subjEl = document.getElementById("compose-subject");
    const bodyEl = document.getElementById("compose-body");
    const sigEl = document.getElementById("compose-signature");
    const titleEl = document.getElementById("modal-campaign-compose-title");

    if (nameEl) nameEl.value = item.name || "";
    if (subjEl) subjEl.value = item.subject || "";
    if (bodyEl) bodyEl.value = item.body || "";
    if (sigEl && item.signature !== undefined && item.signature !== "") sigEl.value = item.signature;
    if (titleEl) titleEl.textContent = item.name || "Campaign Composer";
  }

  const modal = document.getElementById("modal-campaign-compose");
  if (modal) {
    modal.classList.remove("hidden");
  }
  renderCampaignItems();
  refreshIcons();
}

function closeCampaignComposeModal() {
  syncActiveCampaignFromInputs();
  const modal = document.getElementById("modal-campaign-compose");
  if (modal) {
    modal.classList.add("hidden");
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
}

function syncActiveCampaignFromInputs() {
  if (!activeCampaignItemId) return;
  const item = campaignItems.find(c => c.id === activeCampaignItemId);
  if (!item) return;

  const nameVal = document.getElementById("sidebar-campaign-name")?.value.trim();
  const subjVal = document.getElementById("compose-subject")?.value;
  const bodyVal = document.getElementById("compose-body")?.value;
  const sigVal = document.getElementById("compose-signature")?.value;

  if (nameVal) item.name = nameVal;
  if (subjVal !== undefined) item.subject = subjVal;
  if (bodyVal !== undefined) item.body = bodyVal;
  if (sigVal !== undefined) item.signature = sigVal;

  const titleEl = document.getElementById("modal-campaign-compose-title");
  if (titleEl && item.name) titleEl.textContent = item.name;

  saveCampaignItemsToStorage();
  renderCampaignItems();
}

let _campaignSyncBound = false;
function bindCampaignAutoSync() {
  if (_campaignSyncBound) return;
  _campaignSyncBound = true;
  ["sidebar-campaign-name", "compose-subject", "compose-body", "compose-signature"].forEach(id => {
    const el = document.getElementById(id);
    if (el) {
      el.addEventListener("input", syncActiveCampaignFromInputs);
    }
  });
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
          <td colspan="4" class="px-4 py-8 text-center text-slate-400 text-xs">
            ${query ? 'No campaigns match your search.' : 'No campaigns created yet. Click <b>Create Campaign</b> to start.'}
          </td>
        </tr>
      `;
    } else {
      mainList.innerHTML = filtered.map(c => {
        const isActive = c.id === activeCampaignItemId;
        return `
          <tr onclick="openCampaignComposeModal('${c.id}')" class="hover:bg-slate-50/90 cursor-pointer transition ${isActive ? 'bg-blue-50/40' : ''}">
            <td class="px-4 py-2.5">
              <div class="flex items-center space-x-2">
                <div class="w-6 h-6 rounded-md bg-blue-50 text-[#2a94f4] flex items-center justify-center flex-shrink-0">
                  <i data-lucide="mail" class="w-3.5 h-3.5"></i>
                </div>
                <span class="font-semibold text-slate-800">${escapeHtml(c.name || 'Untitled Campaign')}</span>
              </div>
            </td>
            <td class="px-4 py-2.5 text-slate-600 max-w-xs truncate">${escapeHtml(c.subject || 'No subject')}</td>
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
