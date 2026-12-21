// Email Accounts / Senders Management Module (loaded before app.js)

async function loadSenders() {
  try {
    const res = await fetch("/api/senders", { headers: getAuthHeaders() });
    if (!res.ok) return;
    currentSenders = await res.json();

    renderComposeSendersList();

    const badge = document.getElementById("badge-sender-count");
    if (badge) badge.textContent = currentSenders.length;
    const sBadge = document.getElementById("sidebar-badge-sender-count");
    if (sBadge) sBadge.textContent = currentSenders.length;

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
    const max = s.max_emails ?? 200;
    const isUnlimited = Number(max) === 0;
    const pct = isUnlimited ? 0 : Math.min(100, Math.round((sent / max) * 100));
    const isLimitReached = !isUnlimited && sent >= max;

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
          <span class="font-semibold">${sent} / ${isUnlimited ? '∞ (Unlimited)' : max} sent</span>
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
        <span class="font-semibold text-blue-900">Manual Daily Limit (0 = ∞):</span>
        <div class="flex items-center space-x-1.5">
          <input type="number" id="limit-input-${s.id}" value="${max}" min="0" max="1000000" class="w-16 bg-white border border-blue-300 rounded px-1.5 py-0.5 text-xs text-center font-bold">
          <button onclick="saveSenderLimitManually('${s.id}')" class="px-2 py-0.5 bg-[#2a94f4] hover:bg-[#1b82e2] text-white rounded text-[11px] font-semibold shadow-2xs">Set</button>
        </div>
      </div>

      <!-- DNS Health Badges -->
      <div id="sender-dns-badge-${s.id}" class="hidden flex flex-wrap items-center gap-1.5 text-[10px]"></div>

      <!-- Actions -->
      <div class="pt-2 flex flex-wrap items-center justify-between gap-2 border-t text-xs">
        <div class="flex items-center space-x-3">
          <button onclick="testSenderById('${s.id}')" class="text-[#2a94f4] hover:underline flex items-center space-x-1 cursor-pointer">
            <i data-lucide="plug" class="w-3.5 h-3.5"></i>
            <span>Test SMTP</span>
          </button>
          <button type="button" onclick="checkSenderDnsHealth('${s.id}', this)" class="text-emerald-700 hover:underline flex items-center space-x-1 cursor-pointer">
            <i data-lucide="shield-check" class="w-3.5 h-3.5"></i>
            <span>Check DNS Health</span>
          </button>
        </div>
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
  const max_emails = parseInt(input.value, 10);
  if (isNaN(max_emails) || max_emails < 0) {
    alert("Please enter 0 (Unlimited) or a valid positive daily email limit.");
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

function applySenderProviderPreset(provider) {
  const smtpServer = document.getElementById("sender-modal-smtp-server");
  const smtpPort = document.getElementById("sender-modal-smtp-port");
  const imapServer = document.getElementById("sender-modal-imap-server");
  const imapPort = document.getElementById("sender-modal-imap-port");
  const sentFolder = document.getElementById("sender-modal-sent-folder");
  const gmailHint = document.getElementById("sender-gmail-hint");

  if (provider === "gmail") {
    if (smtpServer) smtpServer.value = "smtp.gmail.com";
    if (smtpPort) smtpPort.value = "465";
    if (imapServer) imapServer.value = "imap.gmail.com";
    if (imapPort) imapPort.value = "993";
    if (sentFolder) sentFolder.value = "[Gmail]/Sent Mail";
    if (gmailHint) gmailHint.classList.remove("hidden");
  } else if (provider === "outlook") {
    if (smtpServer) smtpServer.value = "smtp.office365.com";
    if (smtpPort) smtpPort.value = "587";
    if (imapServer) imapServer.value = "outlook.office365.com";
    if (imapPort) imapPort.value = "993";
    if (sentFolder) sentFolder.value = "Sent Items";
    if (gmailHint) gmailHint.classList.add("hidden");
  } else {
    if (smtpServer) smtpServer.value = "smtp.hostinger.com";
    if (smtpPort) smtpPort.value = "465";
    if (imapServer) imapServer.value = "imap.hostinger.com";
    if (imapPort) imapPort.value = "993";
    if (sentFolder) sentFolder.value = "INBOX.Sent";
    if (gmailHint) gmailHint.classList.add("hidden");
  }
}

function autoDetectSenderProvider(emailVal) {
  const id = (document.getElementById("sender-modal-id")?.value || "").trim();
  if (id) return; // Don't overwrite existing sender settings when editing
  const lower = (emailVal || "").trim().toLowerCase();
  if (lower.endsWith("@gmail.com") || lower.endsWith("@googlemail.com")) {
    applySenderProviderPreset("gmail");
  } else if (lower.endsWith("@outlook.com") || lower.endsWith("@hotmail.com") || lower.endsWith("@live.com")) {
    applySenderProviderPreset("outlook");
  }
}

function openAddSenderModal() {
  document.getElementById("modal-sender-title").textContent = "Add Email Account";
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
  const minD = document.getElementById("sender-modal-min-delay");
  const maxD = document.getElementById("sender-modal-max-delay");
  const wEn = document.getElementById("sender-modal-warmup");
  const wInc = document.getElementById("sender-modal-warmup-inc");
  if (minD) minD.value = "2";
  if (maxD) maxD.value = "5";
  if (wEn) wEn.checked = false;
  if (wInc) wInc.value = "10";
  const gmailHint = document.getElementById("sender-gmail-hint");
  if (gmailHint) gmailHint.classList.add("hidden");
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
  document.getElementById("sender-modal-max").value = s.max_emails ?? 200;
  document.getElementById("sender-modal-password").value = "";
  const sigInp = document.getElementById("sender-modal-signature");
  if (sigInp) sigInp.value = s.signature || "";
  const minD = document.getElementById("sender-modal-min-delay");
  const maxD = document.getElementById("sender-modal-max-delay");
  const wEn = document.getElementById("sender-modal-warmup");
  const wInc = document.getElementById("sender-modal-warmup-inc");
  if (minD) minD.value = s.min_delay_sec ?? 2;
  if (maxD) maxD.value = s.max_delay_sec ?? 5;
  if (wEn) wEn.checked = !!s.warmup_enabled;
  if (wInc) wInc.value = s.warmup_daily_increment ?? 10;
  const gmailHint = document.getElementById("sender-gmail-hint");
  if (gmailHint) {
    const isGmail = (s.email || "").toLowerCase().includes("gmail.com") || (s.smtp_server || "").toLowerCase().includes("gmail.com");
    gmailHint.classList.toggle("hidden", !isGmail);
  }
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
  const rawMaxModal = parseInt(document.getElementById("sender-modal-max").value, 10);
  const max_emails = isNaN(rawMaxModal) ? 200 : Math.max(0, rawMaxModal);
  const password = document.getElementById("sender-modal-password").value.trim();
  const signature = (document.getElementById("sender-modal-signature")?.value || "").trim();
  const min_delay_sec = parseFloat(document.getElementById("sender-modal-min-delay")?.value) || 2;
  const max_delay_sec = parseFloat(document.getElementById("sender-modal-max-delay")?.value) || 5;
  const warmup_enabled = !!document.getElementById("sender-modal-warmup")?.checked;
  const warmup_daily_increment = parseInt(document.getElementById("sender-modal-warmup-inc")?.value) || 10;

  if (!email || !email.includes("@")) {
    alert("Please enter a valid email address.");
    return;
  }

  const payload = {
    email, display_name, smtp_server, smtp_port, imap_server, imap_port, sent_folder, max_emails, signature,
    min_delay_sec, max_delay_sec, warmup_enabled, warmup_daily_increment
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
