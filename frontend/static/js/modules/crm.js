// CRM Pipeline & Lead 360° Module (loaded before app.js)

let selectedCrmEmails = new Set();
let activeCrmDetailEmail = "";
let crmValidatedSet = new Set();
let crmBouncedSet = new Set();

async function loadCrmLeads() {
  const tbody = document.getElementById("crm-leads-table-body");
  if (tbody) {
    tbody.innerHTML = `<tr><td colspan="8" class="px-4 py-8 text-center text-slate-400">Loading CRM pipeline...</td></tr>`;
  }
  try {
    const res = await fetch("/api/crm/leads", { headers: getAuthHeaders() });
    if (!res.ok) throw new Error("Failed to load CRM leads");
    const data = await res.json();
    const leads = data.leads || [];
    crmValidatedSet = new Set(leads.filter(l => l.is_validated).map(l => (l.email || "").trim().toLowerCase()));
    crmBouncedSet = new Set(leads.filter(l => l.is_bounced).map(l => (l.email || "").trim().toLowerCase()));

    currentCrmLeads = leads;
    const s = data.summary || {};
    const p = data.project_info || {};
    const setTxt = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v ?? 0; };
    setTxt("crm-stat-new", s.New);
    setTxt("crm-stat-contacted", s.Contacted);
    setTxt("crm-stat-replied", s.Replied);
    setTxt("crm-stat-qualified", s.Qualified);
    setTxt("crm-stat-won", s.Won);
    setTxt("crm-stat-lost", s.Lost);
    setTxt("crm-stat-validated", s.Validated ?? crmValidatedSet.size);
    setTxt("crm-stat-bounced", s.Bounced ?? crmBouncedSet.size);
    setTxt("crm-proj-campaigns", p.campaigns_count ?? 0);
    setTxt("crm-proj-groups", p.groups_count ?? 0);
    setTxt("crm-proj-senders", p.senders_count ?? 0);
    setTxt("crm-proj-sent", p.total_sent ?? 0);
    renderCrmCharts(s, leads.length);
    renderCrmLeadsTable();
    if (currentSidebarSectionKey === "crm") updateSidebarPageSummary("crm");
  } catch (err) {
    if (tbody) {
      tbody.innerHTML = `<tr><td colspan="8" class="px-4 py-8 text-center text-rose-500">${escapeHtml(err.message)}</td></tr>`;
    }
  }
}

function renderCrmCharts(summary, totalCount) {
  const funnelEl = document.getElementById("crm-funnel-chart");
  const healthEl = document.getElementById("crm-health-chart");
  const totalLbl = document.getElementById("crm-chart-total-label");
  const s = summary || {};
  const total = Math.max(0, Number(totalCount) || 0);
  if (totalLbl) totalLbl.textContent = `${total} total recipients`;

  if (funnelEl) {
    const stages = [
      { key: "New", color: "#64748b", bg: "bg-slate-500" },
      { key: "Contacted", color: "#2a94f4", bg: "bg-[#2a94f4]" },
      { key: "Replied", color: "#9333ea", bg: "bg-purple-600" },
      { key: "Qualified", color: "#d97706", bg: "bg-amber-500" },
      { key: "Won", color: "#059669", bg: "bg-emerald-600" },
      { key: "Lost", color: "#e11d48", bg: "bg-rose-600" },
    ];
    const maxVal = Math.max(1, ...stages.map(st => Number(s[st.key] || 0)));
    funnelEl.innerHTML = stages.map(st => {
      const val = Number(s[st.key] || 0);
      const pct = total > 0 ? Math.round((val / total) * 100) : 0;
      const barW = val > 0 ? Math.max(4, Math.round((val / maxVal) * 100)) : 0;
      return `
        <button type="button" onclick="filterCrmByStage('${st.key}')" class="w-full flex items-center gap-2 text-[11px] hover:bg-slate-50 rounded px-1 py-0.5 transition cursor-pointer">
          <span class="w-16 text-left font-medium text-slate-600 truncate">${st.key}</span>
          <div class="flex-1 h-2 bg-slate-100 rounded-full overflow-hidden">
            <div class="h-full ${st.bg} rounded-full transition-all duration-500" style="width:${barW}%"></div>
          </div>
          <span class="w-14 text-right font-mono text-[10px] font-semibold text-slate-700">${val} <span class="text-slate-400">(${pct}%)</span></span>
        </button>
      `;
    }).join("");
  }

  if (healthEl) {
    const valCount = Number(s.Validated ?? crmValidatedSet.size ?? 0);
    const bncCount = Number(s.Bounced ?? crmBouncedSet.size ?? 0);
    const otherCount = Math.max(0, total - valCount - bncCount);
    const denom = Math.max(1, valCount + bncCount + otherCount);

    const r = 28;
    const c = 2 * Math.PI * r;
    const valLen = (valCount / denom) * c;
    const bncLen = (bncCount / denom) * c;
    const otherLen = Math.max(0, c - valLen - bncLen);

    const valPct = Math.round((valCount / denom) * 100);
    const bncPct = Math.round((bncCount / denom) * 100);

    healthEl.innerHTML = `
      <div class="relative w-20 h-20 flex-shrink-0 flex items-center justify-center">
        <svg viewBox="0 0 72 72" class="w-20 h-20 -rotate-90">
          <circle cx="36" cy="36" r="${r}" fill="none" stroke="#e2e8f0" stroke-width="8"></circle>
          ${otherCount > 0 ? `<circle cx="36" cy="36" r="${r}" fill="none" stroke="#cbd5e1" stroke-width="8" stroke-dasharray="${otherLen} ${c}" stroke-dashoffset="${-(valLen + bncLen)}"></circle>` : ""}
          ${bncCount > 0 ? `<circle cx="36" cy="36" r="${r}" fill="none" stroke="#e11d48" stroke-width="8" stroke-dasharray="${bncLen} ${c}" stroke-dashoffset="${-valLen}"></circle>` : ""}
          ${valCount > 0 ? `<circle cx="36" cy="36" r="${r}" fill="none" stroke="#10b981" stroke-width="8" stroke-dasharray="${valLen} ${c}" stroke-dashoffset="0"></circle>` : ""}
        </svg>
        <div class="absolute inset-0 flex flex-col items-center justify-center leading-tight">
          <span class="text-xs font-bold text-slate-800">${total}</span>
          <span class="text-[9px] text-slate-400">Total</span>
        </div>
      </div>
      <div class="flex-1 space-y-1.5 text-[11px]">
        <button type="button" onclick="filterCrmByStage('Validated')" class="w-full flex items-center justify-between hover:bg-emerald-50/60 px-1.5 py-0.5 rounded transition cursor-pointer">
          <span class="flex items-center space-x-1.5 text-slate-700"><span class="w-2 h-2 rounded-full bg-emerald-500"></span><span>Validated</span></span>
          <span class="font-mono font-semibold text-emerald-700">${valCount} (${valPct}%)</span>
        </button>
        <button type="button" onclick="filterCrmByStage('Bounced')" class="w-full flex items-center justify-between hover:bg-rose-50/60 px-1.5 py-0.5 rounded transition cursor-pointer">
          <span class="flex items-center space-x-1.5 text-slate-700"><span class="w-2 h-2 rounded-full bg-rose-600"></span><span>Bounced</span></span>
          <span class="font-mono font-semibold text-rose-600">${bncCount} (${bncPct}%)</span>
        </button>
        <div class="w-full flex items-center justify-between px-1.5 py-0.5 text-slate-500">
          <span class="flex items-center space-x-1.5"><span class="w-2 h-2 rounded-full bg-slate-300"></span><span>Unchecked</span></span>
          <span class="font-mono font-semibold">${otherCount}</span>
        </div>
      </div>
    `;
  }
}

function filterCrmByStage(stage) {
  const sel = document.getElementById("crm-stage-filter");
  if (sel) sel.value = sel.value === stage ? "" : stage;
  renderCrmLeadsTable();
}

function _getFilteredCrmLeads() {
  const q = (document.getElementById("crm-search-input")?.value || "").trim().toLowerCase();
  const stageFilter = document.getElementById("crm-stage-filter")?.value || "";
  const warmthFilter = document.getElementById("crm-warmth-filter")?.value || "";
  return currentCrmLeads.filter(l => {
    const em = (l.email || "").trim().toLowerCase();
    if (stageFilter === "Validated") {
      if (!crmValidatedSet.has(em)) return false;
    } else if (stageFilter === "Bounced") {
      if (!crmBouncedSet.has(em)) return false;
    } else if (stageFilter && (l.stage || "New") !== stageFilter) {
      return false;
    }
    if (warmthFilter && (l.warmth || "Warm") !== warmthFilter) return false;
    if (q) {
      const hay = `${l.email || ""} ${l.name || ""} ${l.company || ""} ${l.tags || ""} ${l.group_name || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function renderCrmLeadsTable() {
  const tbody = document.getElementById("crm-leads-table-body");
  const countEl = document.getElementById("crm-leads-count");
  if (!tbody) return;

  const filtered = _getFilteredCrmLeads();
  if (countEl) countEl.textContent = `${filtered.length} recipient(s)`;
  if (!filtered.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="px-4 py-8 text-center text-slate-400">No recipients match the current filter.</td></tr>`;
    updateCrmBulkBar();
    return;
  }

  const stages = ["New", "Contacted", "Replied", "Qualified", "Won", "Lost"];
  tbody.innerHTML = filtered.slice(0, 200).map(l => {
    const stageOpts = stages.map(st => `<option value="${st}" ${(l.stage || "New") === st ? "selected" : ""}>${st}</option>`).join("");
    const warmth = l.warmth || "Warm";
    const warmthCls = warmth === "Hot" ? "bg-rose-50 text-rose-600 border-rose-200" : (warmth === "Cold" ? "bg-sky-50 text-sky-600 border-sky-200" : "bg-amber-50 text-amber-700 border-amber-200");
    const tagsHtml = (l.tags || "").split(",").map(t => t.trim()).filter(Boolean).slice(0, 2)
      .map(t => `<span class="px-1.5 py-0.5 rounded bg-slate-100 text-slate-600 text-[10px]">${escapeHtml(t)}</span>`).join(" ");
    const emLower = (l.email || "").trim().toLowerCase();
    const emailStatusBadge = crmBouncedSet.has(emLower)
      ? `<span class="px-1.5 py-0.5 rounded-full border bg-rose-50 text-rose-600 border-rose-200 text-[10px] font-semibold">Bounced</span>`
      : (crmValidatedSet.has(emLower)
          ? `<span class="px-1.5 py-0.5 rounded-full border bg-emerald-50 text-emerald-700 border-emerald-200 text-[10px] font-semibold">Validated</span>`
          : "");
    const checked = selectedCrmEmails.has(l.email) ? "checked" : "";

    return `
      <tr class="hover:bg-slate-50/80 transition">
        <td class="px-3 py-2.5 text-center">
          <input type="checkbox" ${checked} onchange="toggleCrmRowSelect('${escapeHtml(l.email)}', this.checked)" class="rounded text-[#2a94f4]">
        </td>
        <td class="px-3 py-2.5">
          <button type="button" onclick="openCrmLeadDetailModal('${escapeHtml(l.email)}')" class="text-left group cursor-pointer">
            <div class="font-semibold text-slate-800 group-hover:text-[#2a94f4]">${escapeHtml(l.name || l.email)}</div>
            <div class="text-[11px] font-mono text-slate-500">${escapeHtml(l.email)}</div>
          </button>
        </td>
        <td class="px-3 py-2.5 text-slate-600">
          <div>${escapeHtml(l.company || "-")}</div>
          <div class="text-[10px] text-slate-400">${escapeHtml(l.job_title || "")}</div>
        </td>
        <td class="px-3 py-2.5">
          <div class="flex flex-wrap items-center gap-1">
            <span class="px-1.5 py-0.5 rounded-full border text-[10px] font-semibold ${warmthCls}">${escapeHtml(warmth)}</span>
            ${emailStatusBadge}
            ${l.group_name ? `<span class="px-1.5 py-0.5 rounded bg-blue-50 text-[#1b82e2] text-[10px] font-medium">${escapeHtml(l.group_name)}</span>` : ""}
            ${tagsHtml}
          </div>
        </td>
        <td class="px-3 py-2.5 text-center font-mono font-semibold text-slate-700">${l.sent_count || 0}</td>
        <td class="px-3 py-2.5">
          <select onchange="updateCrmLeadField('${escapeHtml(l.email)}', 'stage', this.value)" class="border border-slate-200 rounded-lg px-2 py-1 text-[11px] bg-white font-semibold text-slate-700 focus:outline-none focus:border-[#2a94f4]">
            ${stageOpts}
          </select>
        </td>
        <td class="px-3 py-2.5">
          <input type="text" value="${escapeHtml(l.notes || "")}" onchange="updateCrmLeadField('${escapeHtml(l.email)}', 'notes', this.value)" placeholder="Add note..." class="w-full min-w-[120px] border border-slate-200 rounded-lg px-2 py-1 text-[11px] bg-slate-50/70 focus:bg-white focus:outline-none focus:border-[#2a94f4]">
        </td>
        <td class="px-3 py-2.5 text-right whitespace-nowrap space-x-1">
          <button type="button" onclick="openCrmLeadDetailModal('${escapeHtml(l.email)}')" class="px-2 py-1 bg-indigo-50 hover:bg-indigo-100 text-indigo-700 rounded-lg text-[11px] font-medium cursor-pointer">360°</button>
          <button type="button" onclick="openRepliesModal('${escapeHtml(l.email)}')" class="px-2 py-1 bg-emerald-50 hover:bg-emerald-100 text-emerald-700 border border-emerald-200 rounded-lg text-[11px] font-medium cursor-pointer">Reply</button>
        </td>
      </tr>
    `;
  }).join("");
  updateCrmBulkBar();
}

function toggleCrmSelectAll(checked) {
  const visible = _getFilteredCrmLeads().slice(0, 200);
  if (checked) visible.forEach(l => selectedCrmEmails.add(l.email));
  else selectedCrmEmails.clear();
  renderCrmLeadsTable();
}

function toggleCrmRowSelect(email, checked) {
  if (checked) selectedCrmEmails.add(email);
  else selectedCrmEmails.delete(email);
  updateCrmBulkBar();
}

function updateCrmBulkBar() {
  const bar = document.getElementById("crm-bulk-bar");
  const cnt = document.getElementById("crm-selected-count");
  if (!bar) return;
  bar.classList.toggle("hidden", selectedCrmEmails.size === 0);
  if (cnt) cnt.textContent = `${selectedCrmEmails.size} recipient(s) selected`;
}

async function applyCrmBulkStage() {
  const stage = document.getElementById("crm-bulk-stage")?.value || "New";
  await _runCrmBulkAction("stage", stage);
}

async function applyCrmBulkTagPrompt() {
  const tag = prompt("Enter tag(s) to apply to selected recipients (e.g. Enterprise, Q4):");
  if (tag === null) return;
  await _runCrmBulkAction("tag", tag.trim());
}

async function deleteSelectedCrmLeads() {
  if (!(await showCustomConfirm(`Remove CRM metadata for ${selectedCrmEmails.size} selected recipient(s)?`, "DELETE CRM LEADS?", "DELETE"))) return;
  await _runCrmBulkAction("delete", "");
  selectedCrmEmails.clear();
}

async function _runCrmBulkAction(action, value) {
  const emails = Array.from(selectedCrmEmails);
  if (!emails.length) return;
  try {
    const res = await fetch("/api/crm/leads/bulk", {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({ emails, action, value })
    });
    if (res.ok) await loadCrmLeads();
  } catch (err) {
    alert("Bulk CRM action error: " + err.message);
  }
}

async function addSelectedCrmLeadsToGroup() {
  const emails = Array.from(selectedCrmEmails);
  if (!emails.length) return;
  const groupName = prompt("Enter Contact Group name for selected recipients:", `CRM Export ${new Date().toISOString().slice(0, 10)}`);
  if (!groupName || !groupName.trim()) return;
  const contacts = emails.map(em => {
    const l = currentCrmLeads.find(x => x.email === em) || { email: em };
    const parts = (l.name || "").split(" ");
    return {
      email: em,
      first_name: parts[0] || "",
      last_name: parts.slice(1).join(" "),
      company_name: l.company || "",
      job_title: l.job_title || ""
    };
  });
  const res = await fetch("/api/groups", {
    method: "POST",
    headers: getAuthHeaders(),
    body: JSON.stringify({ name: groupName.trim(), contacts })
  });
  if (res.ok) {
    alert(`Added ${contacts.length} recipient(s) to group "${groupName.trim()}"!`);
    loadGroups();
  }
}

function exportCrmCsv() {
  const rows = _getFilteredCrmLeads();
  const header = ["Email", "Name", "Company", "Job Title", "Stage", "Warmth", "Tags", "Deal Value", "Sent Count", "Notes"];
  const csv = [header.join(",")].concat(rows.map(l =>
    [l.email, l.name, l.company, l.job_title, l.stage, l.warmth, l.tags, l.deal_value, l.sent_count || 0, l.notes]
      .map(v => `"${String(v ?? "").replace(/"/g, '""')}"`).join(",")
  )).join("\n");
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `crm_pipeline_${new Date().toISOString().slice(0, 10)}.csv`;
  a.click();
}

function openCrmAddLeadModal() {
  const m = document.getElementById("modal-crm-add-lead");
  if (m) m.classList.remove("hidden");
  ["crm-add-email", "crm-add-name", "crm-add-company", "crm-add-title", "crm-add-value", "crm-add-tags", "crm-add-notes"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.value = "";
  });
  refreshIcons(m);
}

function closeCrmAddLeadModal() {
  const m = document.getElementById("modal-crm-add-lead");
  if (m) m.classList.add("hidden");
}

async function saveCrmAddLead() {
  const email = (document.getElementById("crm-add-email")?.value || "").trim();
  if (!email || !email.includes("@")) {
    alert("Valid email address is required.");
    return;
  }
  const payload = {
    email,
    name: document.getElementById("crm-add-name")?.value || "",
    company: document.getElementById("crm-add-company")?.value || "",
    job_title: document.getElementById("crm-add-title")?.value || "",
    stage: document.getElementById("crm-add-stage")?.value || "New",
    warmth: document.getElementById("crm-add-warmth")?.value || "Warm",
    deal_value: document.getElementById("crm-add-value")?.value || "",
    tags: document.getElementById("crm-add-tags")?.value || "",
    notes: document.getElementById("crm-add-notes")?.value || "",
  };
  const res = await fetch("/api/crm/leads", {
    method: "POST",
    headers: getAuthHeaders(),
    body: JSON.stringify(payload)
  });
  if (res.ok) {
    closeCrmAddLeadModal();
    await loadCrmLeads();
  } else {
    const d = await res.json();
    alert(d.detail || "Failed to add recipient.");
  }
}

async function openCrmLeadDetailModal(email) {
  activeCrmDetailEmail = email;
  const l = currentCrmLeads.find(x => x.email === email) || { email };
  const m = document.getElementById("modal-crm-lead-detail");
  if (!m) return;
  document.getElementById("crm-detail-title").textContent = l.name || l.email;
  document.getElementById("crm-detail-email").textContent = l.email;
  document.getElementById("crm-det-name").value = l.name || "";
  document.getElementById("crm-det-company").value = l.company || "";
  document.getElementById("crm-det-title").value = l.job_title || "";
  document.getElementById("crm-det-phone").value = l.phone || "";
  document.getElementById("crm-det-stage").value = l.stage || "New";
  document.getElementById("crm-det-warmth").value = l.warmth || "Warm";
  document.getElementById("crm-det-value").value = l.deal_value || "";
  document.getElementById("crm-det-followup").value = l.next_follow_up || "";
  document.getElementById("crm-det-tags").value = l.tags || "";
  document.getElementById("crm-det-linkedin").value = l.linkedin || "";
  document.getElementById("crm-det-notes").value = l.notes || "";
  const repBtn = document.getElementById("crm-detail-reply-btn");
  if (repBtn) repBtn.onclick = () => { closeCrmLeadDetailModal(); openRepliesModal(email); };

  m.classList.remove("hidden");
  refreshIcons(m);

  const tlEl = document.getElementById("crm-det-timeline");
  if (tlEl) tlEl.innerHTML = `<div class="text-slate-400">Loading timeline...</div>`;
  try {
    const res = await fetch(`/api/crm/leads/${encodeURIComponent(email)}/timeline`, { headers: getAuthHeaders() });
    const data = await res.json();
    const events = data.events || [];
    if (tlEl) {
      tlEl.innerHTML = events.length
        ? events.map(ev => `
          <div class="bg-white border border-slate-200 rounded-lg p-2 space-y-0.5">
            <div class="flex items-center justify-between">
              <span class="font-semibold text-slate-800">${escapeHtml(ev.title)}</span>
              <span class="px-1.5 py-0.5 rounded bg-emerald-50 text-emerald-700 text-[10px] font-bold">${escapeHtml(ev.status)}</span>
            </div>
            <div class="text-slate-500">${escapeHtml(ev.detail)}</div>
            <div class="text-[10px] text-slate-400 font-mono">${escapeHtml(ev.timestamp)}</div>
          </div>
        `).join("")
        : `<div class="text-slate-400 py-4 text-center">No campaign emails logged for this recipient yet.</div>`;
    }
  } catch (err) {
    if (tlEl) tlEl.innerHTML = `<div class="text-rose-500">Failed to load timeline.</div>`;
  }
}

function closeCrmLeadDetailModal() {
  const m = document.getElementById("modal-crm-lead-detail");
  if (m) m.classList.add("hidden");
}

async function saveCrmLeadDetail() {
  if (!activeCrmDetailEmail) return;
  const payload = {
    name: document.getElementById("crm-det-name").value,
    company: document.getElementById("crm-det-company").value,
    job_title: document.getElementById("crm-det-title").value,
    phone: document.getElementById("crm-det-phone").value,
    stage: document.getElementById("crm-det-stage").value,
    warmth: document.getElementById("crm-det-warmth").value,
    deal_value: document.getElementById("crm-det-value").value,
    next_follow_up: document.getElementById("crm-det-followup").value,
    tags: document.getElementById("crm-det-tags").value,
    linkedin: document.getElementById("crm-det-linkedin").value,
    notes: document.getElementById("crm-det-notes").value,
  };
  const res = await fetch(`/api/crm/leads/${encodeURIComponent(activeCrmDetailEmail)}`, {
    method: "PUT",
    headers: getAuthHeaders(),
    body: JSON.stringify(payload)
  });
  if (res.ok) {
    closeCrmLeadDetailModal();
    await loadCrmLeads();
  }
}

async function updateCrmLeadField(email, field, value) {
  try {
    const res = await fetch(`/api/crm/leads/${encodeURIComponent(email)}`, {
      method: "PUT",
      headers: getAuthHeaders(),
      body: JSON.stringify({ [field]: value })
    });
    if (res.ok) {
      const target = currentCrmLeads.find(l => l.email === email);
      if (target) target[field] = value;
      if (field === "stage") loadCrmLeads();
    }
  } catch (err) {
    console.error("CRM update failed:", err);
  }
}
