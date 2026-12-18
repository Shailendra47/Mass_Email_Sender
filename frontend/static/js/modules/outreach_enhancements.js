// ==========================================
// OUTREACH ENHANCEMENTS: Mongo Health, Campaign Sync, Templates, Follow-Ups, Tracking
// ==========================================
let savedEmailTemplates = [];
let activeFollowUpSteps = [];
let latestTrackingStats = { opens: 0, clicks: 0, unique_open_emails: 0, unique_click_emails: 0 };

async function checkMongoHealthBanner() {
  const banner = document.getElementById("mongo-offline-banner");
  const msgEl = document.getElementById("mongo-offline-banner-msg");
  if (!banner || typeof authToken === "undefined" || !authToken) return;
  try {
    const res = await fetch("/api/mongo/status", { headers: getAuthHeaders() });
    if (!res.ok) return;
    const st = await res.json();
    if (st && st.connected === false) {
      if (msgEl) {
        msgEl.textContent = st.error
          ? `MongoDB Atlas disconnected (${String(st.error).slice(0, 120)}). Running in local JSON fallback.`
          : "MongoDB Atlas is disconnected. Running in local JSON fallback.";
      }
      banner.classList.remove("hidden");
    } else {
      banner.classList.add("hidden");
    }
  } catch (e) {}
}

async function syncCampaignsFromServer() {
  if (typeof authToken === "undefined" || !authToken) return;
  try {
    const res = await fetch("/api/campaigns", { headers: getAuthHeaders() });
    if (!res.ok) return;
    const serverItems = await res.json();
    if (Array.isArray(serverItems)) {
      campaignItems = serverItems;
      try {
        localStorage.setItem(getCampaignStorageKey(), JSON.stringify(campaignItems));
      } catch (e) {}
      if (typeof renderCampaignItems === "function") renderCampaignItems();
    }
  } catch (e) {}
}

let _campaignSyncTimer = null;

function persistCampaignToServer(item, immediate = false) {
  if (!item || typeof authToken === "undefined" || !authToken) return;
  const _send = () => {
    fetch("/api/campaigns", {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({
        id: item.id,
        name: item.name || "Untitled Campaign",
        subject: item.subject || "",
        body: item.body || "",
        group_id: item.groupId || item.group_id || "",
        sender_ids: item.senderIds || item.sender_ids || [],
        isActive: item.isActive !== false,
        track_opens: !!item.track_opens,
        track_clicks: !!item.track_clicks,
        followup_steps: Array.isArray(item.followup_steps) ? item.followup_steps : [],
      }),
    }).catch(() => {});
  };
  if (immediate) {
    if (_campaignSyncTimer) clearTimeout(_campaignSyncTimer);
    _send();
    return;
  }
  if (_campaignSyncTimer) clearTimeout(_campaignSyncTimer);
  _campaignSyncTimer = setTimeout(_send, 800);
}

function deleteCampaignFromServer(campaignId) {
  if (!campaignId || typeof authToken === "undefined" || !authToken) return;
  fetch(`/api/campaigns/${encodeURIComponent(campaignId)}`, {
    method: "DELETE",
    headers: getAuthHeaders(),
  }).catch(() => {});
}

// ==========================================
// SAVED EMAIL TEMPLATES LIBRARY
// ==========================================
async function loadEmailTemplates() {
  if (typeof authToken === "undefined" || !authToken) return;
  try {
    const res = await fetch("/api/templates", { headers: getAuthHeaders() });
    if (!res.ok) return;
    savedEmailTemplates = await res.json();
    renderTemplateSelector();
  } catch (e) {}
}

function renderTemplateSelector() {
  const sel = document.getElementById("draft-template-select");
  if (!sel) return;
  const cur = sel.value;
  sel.innerHTML = `<option value="">-- Load Saved Template (${savedEmailTemplates.length}) --</option>` +
    savedEmailTemplates.map(t => `<option value="${escapeHtml(t.id)}">${escapeHtml(t.name)}</option>`).join("");
  if (cur && savedEmailTemplates.some(t => t.id === cur)) sel.value = cur;
}

function applySelectedTemplate() {
  const sel = document.getElementById("draft-template-select");
  if (!sel || !sel.value) return;
  const tpl = savedEmailTemplates.find(t => t.id === sel.value);
  if (!tpl) return;
  const subjEl = document.getElementById("compose-subject");
  if (subjEl) subjEl.value = tpl.subject || "";
  if (typeof setComposeBodyValue === "function") setComposeBodyValue(tpl.body || "");
  if (typeof syncActiveCampaignFromInputs === "function") syncActiveCampaignFromInputs();
}

async function saveCurrentAsTemplate() {
  const subj = (document.getElementById("compose-subject")?.value || "").trim();
  const body = typeof getComposeBodyValue === "function" ? getComposeBodyValue() : "";
  if (!subj && !body) {
    alert("Please enter a Subject or Draft Message before saving as a template.");
    return;
  }
  const name = window.prompt("Template Name:", subj ? subj.slice(0, 40) : "Outreach Template");
  if (!name || !name.trim()) return;
  try {
    const res = await fetch("/api/templates", {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({ name: name.trim(), subject: subj, body }),
    });
    const data = await res.json();
    if (res.ok && data.success && data.template) {
      await loadEmailTemplates();
      const sel = document.getElementById("draft-template-select");
      if (sel) sel.value = data.template.id;
      if (typeof notifyMasterDashboard === "function") notifyMasterDashboard(`Saved template "${data.template.name}"`);
    } else {
      alert(data.detail || "Failed to save template.");
    }
  } catch (err) {
    alert("Error saving template: " + err.message);
  }
}

async function deleteSelectedTemplate() {
  const sel = document.getElementById("draft-template-select");
  if (!sel || !sel.value) {
    alert("Select a template to delete first.");
    return;
  }
  const tpl = savedEmailTemplates.find(t => t.id === sel.value);
  if (!(await showCustomConfirm(`Delete template "${tpl ? tpl.name : sel.value}"?`, "DELETE TEMPLATE?", "DELETE"))) return;
  try {
    const res = await fetch(`/api/templates/${encodeURIComponent(sel.value)}`, {
      method: "DELETE",
      headers: getAuthHeaders(),
    });
    if (res.ok) {
      sel.value = "";
      await loadEmailTemplates();
    }
  } catch (err) {
    alert("Error deleting template: " + err.message);
  }
}

// ==========================================
// MULTI-STEP FOLLOW-UP SEQUENCES
// ==========================================
function addFollowUpStepRow() {
  activeFollowUpSteps.push({
    delay_days: (activeFollowUpSteps.length + 1) * 3,
    subject: "",
    body: "Hi {first_name},\n\nJust following up on my previous note regarding {company_name}.\n\nBest regards,",
  });
  renderFollowUpStepsUI();
}

function removeFollowUpStepRow(idx) {
  activeFollowUpSteps.splice(idx, 1);
  renderFollowUpStepsUI();
}

function updateFollowUpStepField(idx, field, val) {
  if (!activeFollowUpSteps[idx]) return;
  activeFollowUpSteps[idx][field] = field === "delay_days" ? Math.max(1, parseInt(val) || 1) : val;
}

function collectFollowUpSteps() {
  return activeFollowUpSteps
    .map(s => ({
      delay_days: Math.max(1, parseInt(s.delay_days) || 3),
      subject: String(s.subject || "").trim(),
      body: String(s.body || "").trim(),
    }))
    .filter(s => s.body.length > 0);
}

function renderFollowUpStepsUI() {
  const wrap = document.getElementById("draft-followup-steps-list");
  const badge = document.getElementById("draft-followup-count");
  if (badge) badge.textContent = `${activeFollowUpSteps.length} step${activeFollowUpSteps.length === 1 ? "" : "s"}`;
  if (!wrap) return;
  if (activeFollowUpSteps.length === 0) {
    wrap.innerHTML = `<div class="text-[11px] text-slate-400 italic py-1">No automated follow-ups added. Follow-ups stop automatically if the recipient replies.</div>`;
    return;
  }
  wrap.innerHTML = activeFollowUpSteps.map((st, idx) => `
    <div class="bg-white border border-slate-200/90 rounded-xl p-3 space-y-2 text-xs">
      <div class="flex items-center justify-between gap-2">
        <div class="flex items-center space-x-2">
          <span class="px-2 py-0.5 rounded-full bg-indigo-50 text-indigo-700 font-semibold text-[10px]">Follow-Up #${idx + 1}</span>
          <label class="text-[11px] text-slate-500">Send after</label>
          <input type="number" min="1" max="60" value="${st.delay_days || 3}" onchange="updateFollowUpStepField(${idx}, 'delay_days', this.value)" class="w-16 border border-slate-200 rounded-lg px-2 py-1 text-xs text-center font-semibold">
          <span class="text-[11px] text-slate-500">days (if no reply)</span>
        </div>
        <button type="button" onclick="removeFollowUpStepRow(${idx})" class="text-rose-500 hover:text-rose-700 text-[11px] font-semibold cursor-pointer">Remove</button>
      </div>
      <input type="text" value="${escapeHtml(st.subject || "")}" oninput="updateFollowUpStepField(${idx}, 'subject', this.value)" placeholder="Subject (leave blank for Re: original subject)" class="w-full border border-slate-200 rounded-lg px-2.5 py-1.5 text-xs focus:outline-none focus:border-[#2a94f4]">
      <textarea rows="2" oninput="updateFollowUpStepField(${idx}, 'body', this.value)" placeholder="Follow-up message (supports {first_name}, {company_name}, {unsubscribe_link})" class="w-full border border-slate-200 rounded-lg px-2.5 py-1.5 text-xs focus:outline-none focus:border-[#2a94f4]">${escapeHtml(st.body || "")}</textarea>
    </div>
  `).join("");
}

// ==========================================
// TRACKING STATS
// ==========================================
async function loadTrackingStatsForSummary() {
  if (typeof authToken === "undefined" || !authToken) return;
  try {
    const res = await fetch("/api/tracking/stats", { headers: getAuthHeaders() });
    if (!res.ok) return;
    latestTrackingStats = await res.json();
    if (typeof currentSidebarSectionKey !== "undefined" && currentSidebarSectionKey === "compose" && typeof updateSidebarPageSummary === "function") {
      updateSidebarPageSummary("compose");
    }
    const abPill = document.getElementById("ab-stats-pill");
    if (abPill && latestTrackingStats && (latestTrackingStats.variant_a || latestTrackingStats.variant_b)) {
      const a = latestTrackingStats.variant_a || { opens: 0, clicks: 0 };
      const b = latestTrackingStats.variant_b || { opens: 0, clicks: 0 };
      abPill.textContent = `A: ${a.opens} opens / ${a.clicks} clicks · B: ${b.opens} opens / ${b.clicks} clicks`;
    }
  } catch (e) {}
}

function toggleAbTestSection() {
  const cb = document.getElementById("compose-ab-enabled");
  const box = document.getElementById("compose-ab-variant-b-box");
  if (box) box.classList.toggle("hidden", !(cb && cb.checked));
}

function exportCrmExcel() {
  const leads = typeof getFilteredCrmLeads === "function" ? getFilteredCrmLeads() : (typeof currentCrmLeads !== "undefined" ? currentCrmLeads : []);
  if (!leads || leads.length === 0) {
    alert("No CRM records to export.");
    return;
  }
  const rows = leads.map(l => ({
    Email: l.email || "",
    Name: l.name || "",
    Company: l.company || "",
    Title: l.job_title || "",
    Stage: l.stage || "New",
    Warmth: l.warmth || "Warm",
    DealValue: l.deal_value || "",
    NextFollowUp: l.next_follow_up || "",
    Tags: l.tags || "",
    Notes: l.notes || "",
  }));
  if (typeof XLSX !== "undefined") {
    const ws = XLSX.utils.json_to_sheet(rows);
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, ws, "CRM Leads");
    XLSX.writeFile(wb, `crm_leads_${new Date().toISOString().slice(0, 10)}.xlsx`);
  } else if (typeof exportCrmCsv === "function") {
    exportCrmCsv();
  }
}

function exportCampaignAnalytics(fmt = "csv") {
  const sessions = typeof lastCampaignResultsSessions !== "undefined" && Array.isArray(lastCampaignResultsSessions) ? lastCampaignResultsSessions : [];
  const tStats = latestTrackingStats || { opens: 0, clicks: 0 };
  const rows = sessions.map(s => ({
    Campaign: s.name || "Mailmerge Session",
    Group: s.group_name || "-",
    Status: s.status || "-",
    Sent: Number(s.sent_count || 0),
    Failed: Number(s.failed_count || 0),
    TotalRecipients: Number(s.total_recipients || 0),
    CreatedAt: s.created_at || "",
  }));
  if (rows.length === 0) {
    rows.push({
      Campaign: "Summary",
      Group: "-",
      Status: "active",
      Sent: 0,
      Failed: 0,
      TotalRecipients: 0,
      CreatedAt: new Date().toISOString().slice(0, 10),
    });
  }
  rows[0].TotalTrackedOpens = tStats.opens || 0;
  rows[0].TotalTrackedClicks = tStats.clicks || 0;

  const baseName = `campaign_analytics_${new Date().toISOString().slice(0, 10)}`;
  if (fmt === "xlsx" && typeof XLSX !== "undefined") {
    const ws = XLSX.utils.json_to_sheet(rows);
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, ws, "Campaign Analytics");
    XLSX.writeFile(wb, `${baseName}.xlsx`);
    return;
  }
  const headers = Object.keys(rows[0]);
  const csvLines = [
    headers.join(","),
    ...rows.map(r => headers.map(h => `"${String(r[h] ?? "").replace(/"/g, '""')}"`).join(",")),
  ];
  const blob = new Blob([csvLines.join("\n")], { type: "text/csv;charset=utf-8;" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `${baseName}.csv`;
  a.click();
}

// ==========================================
// AI EMAIL & SUBJECT WRITER (GEMINI)
// ==========================================
function toggleAiDraftBar(target = "a") {
  const isB = target === "b";
  const bar = document.getElementById(isB ? "draft-ai-bar-b" : "draft-ai-bar");
  if (!bar) return;
  bar.classList.toggle("hidden");
  if (!bar.classList.contains("hidden")) {
    const inp = document.getElementById(isB ? "draft-ai-prompt-b" : "draft-ai-prompt");
    if (inp) inp.focus();
  }
}

async function runAiDraftEmail(mode = "generate", btn = null, target = "a") {
  const isB = target === "b";
  const prompt = (document.getElementById(isB ? "draft-ai-prompt-b" : "draft-ai-prompt")?.value || "").trim();
  const tone = document.getElementById(isB ? "draft-ai-tone-b" : "draft-ai-tone")?.value || "professional";
  const subjId = isB ? "compose-subject-b" : "compose-subject";
  const bodyId = isB ? "compose-body-b" : "compose-body";
  const subject = document.getElementById(subjId)?.value || "";
  const body = typeof getComposeBodyValue === "function" ? getComposeBodyValue(bodyId) : "";
  if (mode === "rewrite" && !subject.trim() && !body.trim()) {
    alert("Please enter a subject or draft body first to rewrite.");
    return;
  }
  const origTxt = btn ? btn.textContent : "";
  if (btn) { btn.disabled = true; btn.textContent = "Working..."; }
  try {
    const res = await fetch("/api/ai/draft-email", {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({ prompt, tone, mode, subject, body }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "AI draft request failed.");
    if (data.subject) {
      const sEl = document.getElementById(subjId);
      if (sEl) sEl.value = data.subject;
    }
    if (data.body && typeof setComposeBodyValue === "function") {
      setComposeBodyValue(data.body, bodyId);
    }
    if (typeof syncActiveCampaignFromInputs === "function") syncActiveCampaignFromInputs();
  } catch (err) {
    alert(err.message);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = origTxt; }
  }
}

// ==========================================
// IN-APP SPF / DKIM / DMARC DNS CHECKER
// ==========================================
async function checkSenderDnsHealth(senderId, btn) {
  const badgeWrap = document.getElementById(`sender-dns-badge-${senderId}`);
  const orig = btn ? btn.innerHTML : "";
  if (btn) { btn.disabled = true; btn.innerHTML = `<span>Checking DNS...</span>`; }
  try {
    const res = await fetch(`/api/senders/${encodeURIComponent(senderId)}/dns-health`, { headers: getAuthHeaders() });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "DNS check failed.");
    if (badgeWrap) {
      const pill = (label, ok, title = "") =>
        `<span title="${escapeHtml(title)}" class="px-2 py-0.5 rounded-full font-semibold border ${ok ? "bg-emerald-50 text-emerald-700 border-emerald-200" : "bg-rose-50 text-rose-700 border-rose-200"}">${escapeHtml(label)}: ${ok ? "OK" : "Missing"}</span>`;
      badgeWrap.innerHTML = [
        `<span class="font-mono text-slate-500">${escapeHtml(data.domain)}</span>`,
        pill("SPF", !!(data.spf && data.spf.valid), data.spf?.record || ""),
        pill("DKIM", !!(data.dkim && data.dkim.valid), data.dkim?.selector ? `Selector: ${data.dkim.selector}` : "No common selector found"),
        pill("DMARC", !!(data.dmarc && data.dmarc.valid), data.dmarc?.record || ""),
      ].join("");
      badgeWrap.classList.remove("hidden");
    }
  } catch (err) {
    if (badgeWrap) {
      badgeWrap.innerHTML = `<span class="text-rose-600">${escapeHtml(err.message)}</span>`;
      badgeWrap.classList.remove("hidden");
    }
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = orig;
      refreshIcons(btn);
    }
  }
}
