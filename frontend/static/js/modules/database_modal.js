// ==========================================
// DATABASE DASHBOARD & MONGODB COLLECTIONS MODULE
// ==========================================
let dbDashValidated = [];
let dbDashRemoved = [];
let dbDashCollection = "validated";
let dbDashCurrentCollectionDocs = [];
let dbDashCurrentCollectionName = "";

function openDatabaseDashboardModal() {
  const modal = document.getElementById("modal-database-dashboard");
  if (!modal) return;
  modal.classList.remove("hidden");
  switchDbDashTab("crud");
  loadDatabaseDashboardData();
  refreshIcons(modal);
}

function closeDatabaseDashboardModal() {
  const modal = document.getElementById("modal-database-dashboard");
  if (modal) modal.classList.add("hidden");
  closeDbDashAddEmailForm();
}

async function loadDatabaseDashboardData() {
  const tbody = document.getElementById("db-dash-tbody");
  if (tbody) {
    tbody.innerHTML = `<tr><td colspan="4" class="px-4 py-6 text-center text-slate-400">Loading database records...</td></tr>`;
  }
  try {
    const res = await fetch("/api/master/suppression", { headers: getAuthHeaders() });
    if (!res.ok) throw new Error("Failed to load database records");
    const data = await res.json();
    dbDashValidated = Array.isArray(data.validated_emails) ? data.validated_emails : [];
    const invalidList = Array.isArray(data.invalid_emails) ? data.invalid_emails : [];
    const bouncedList = Array.isArray(data.bounced_emails) ? data.bounced_emails : [];
    dbDashRemoved = [
      ...invalidList.map(x => ({ ...x, _cat: "invalid" })),
      ...bouncedList.map(x => ({ ...x, _cat: "bounced", reason: x.reason || "SMTP bounced", source: x.source || "Mailmerge" })),
    ];

    const valEl = document.getElementById("db-dash-validated-count");
    const remEl = document.getElementById("db-dash-removed-count");
    if (valEl) valEl.textContent = dbDashValidated.length.toLocaleString();
    if (remEl) remEl.textContent = dbDashRemoved.length.toLocaleString();

    renderDbDashTable();
    renderDbDashHistory();
    loadDbDashCollections();
  } catch (err) {
    if (tbody) {
      tbody.innerHTML = `<tr><td colspan="4" class="px-4 py-6 text-center text-rose-500">${escapeHtml(err.message)}</td></tr>`;
    }
  }
}

function switchDbDashTab(tabName) {
  const crudPanel = document.getElementById("db-dash-crud-panel");
  const histPanel = document.getElementById("db-dash-history-panel");
  const colPanel = document.getElementById("db-dash-collections-panel");
  const crudBtn = document.getElementById("db-dash-tab-crud");
  const histBtn = document.getElementById("db-dash-tab-history");
  const colBtn = document.getElementById("db-dash-tab-collections");

  if (crudPanel) crudPanel.classList.toggle("hidden", tabName !== "crud");
  if (histPanel) histPanel.classList.toggle("hidden", tabName !== "history");
  if (colPanel) colPanel.classList.toggle("hidden", tabName !== "collections");

  if (crudBtn) crudBtn.className = `px-3 py-1.5 rounded-lg cursor-pointer ${tabName === "crud" ? "font-semibold bg-slate-100 text-slate-900" : "font-medium text-slate-500 hover:text-slate-800"}`;
  if (histBtn) histBtn.className = `px-3 py-1.5 rounded-lg cursor-pointer ${tabName === "history" ? "font-semibold bg-slate-100 text-slate-900" : "font-medium text-slate-500 hover:text-slate-800"}`;
  if (colBtn) colBtn.className = `px-3 py-1.5 rounded-lg cursor-pointer ${tabName === "collections" ? "font-semibold bg-slate-100 text-slate-900" : "font-medium text-slate-500 hover:text-slate-800"}`;
  if (tabName === "collections") {
    closeMongoCollectionData();
    loadDbDashCollections();
  }
}

function closeMongoCollectionData() {
  const listWrap = document.getElementById("db-dash-collections-list-wrap");
  const detailWrap = document.getElementById("db-dash-collection-detail-wrap");
  if (listWrap) listWrap.classList.remove("hidden");
  if (detailWrap) detailWrap.classList.add("hidden");
}

async function openMongoCollectionData(collectionName) {
  const listWrap = document.getElementById("db-dash-collections-list-wrap");
  const detailWrap = document.getElementById("db-dash-collection-detail-wrap");
  const nameEl = document.getElementById("db-dash-col-detail-name");
  const countEl = document.getElementById("db-dash-col-detail-count");
  const bodyEl = document.getElementById("db-dash-col-detail-body");
  const searchEl = document.getElementById("db-dash-col-detail-search");
  if (!listWrap || !detailWrap || !bodyEl) return;

  dbDashCurrentCollectionName = collectionName;
  dbDashCurrentCollectionDocs = [];
  if (searchEl) searchEl.value = "";
  if (nameEl) nameEl.textContent = collectionName;
  if (countEl) countEl.textContent = "Loading...";
  bodyEl.innerHTML = `<div class="text-center py-6 text-slate-400">Loading documents from ${escapeHtml(collectionName)}...</div>`;
  listWrap.classList.add("hidden");
  detailWrap.classList.remove("hidden");

  try {
    const res = await fetch(`/api/mongo/collections/${encodeURIComponent(collectionName)}`, { headers: getAuthHeaders() });
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.detail ? `Failed to load documents (${res.status}: ${errData.detail})` : `Failed to load documents (HTTP ${res.status})`);
    }
    const data = await res.json();
    dbDashCurrentCollectionDocs = Array.isArray(data.documents) ? data.documents : [];
    const total = Number(data.total ?? dbDashCurrentCollectionDocs.length);
    if (countEl) {
      countEl.textContent = total > dbDashCurrentCollectionDocs.length
        ? `Showing latest ${dbDashCurrentCollectionDocs.length} of ${total.toLocaleString()} documents`
        : `${total.toLocaleString()} document${total === 1 ? "" : "s"}`;
    }
    renderMongoCollectionDocs();
  } catch (err) {
    if (countEl) countEl.textContent = "Error";
    bodyEl.innerHTML = `<div class="text-center py-6 text-rose-500">${escapeHtml(err.message)}</div>`;
  }
}

function renderMongoCollectionDocs() {
  const bodyEl = document.getElementById("db-dash-col-detail-body");
  if (!bodyEl) return;
  const q = (document.getElementById("db-dash-col-detail-search")?.value || "").trim().toLowerCase();
  const filtered = q
    ? dbDashCurrentCollectionDocs.filter(doc => JSON.stringify(doc).toLowerCase().includes(q))
    : dbDashCurrentCollectionDocs;

  if (filtered.length === 0) {
    bodyEl.innerHTML = `<div class="text-center py-6 text-slate-400">${q ? "No matching documents found." : "No documents found in this collection."}</div>`;
    return;
  }

  bodyEl.innerHTML = filtered.map((doc, idx) => `
    <div class="bg-white border border-slate-200/90 rounded-lg p-3 shadow-2xs">
      <div class="flex items-center justify-between mb-1.5 pb-1 border-b border-slate-100">
        <span class="text-[10px] font-bold uppercase tracking-wider text-slate-400">Document #${idx + 1}</span>
        ${doc._id ? `<span class="font-mono text-[10px] text-slate-400">_id: ${escapeHtml(String(doc._id))}</span>` : ""}
      </div>
      <pre class="text-[11px] font-mono text-slate-700 whitespace-pre-wrap break-all leading-relaxed">${escapeHtml(JSON.stringify(doc, null, 2))}</pre>
    </div>
  `).join("");
}

function _formatBytes(bytes) {
  const b = Number(bytes) || 0;
  if (b === 0) return "0 B";
  if (b < 1024) return `${b.toFixed(2)} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(2)} kB`;
  return `${(b / (1024 * 1024)).toFixed(2)} MB`;
}

async function loadDbDashCollections() {
  const tbody = document.getElementById("db-dash-collections-tbody");
  if (!tbody) return;
  try {
    const res = await fetch("/api/mongo/collections", { headers: getAuthHeaders() });
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.detail ? `Failed to load collections (${res.status}: ${errData.detail})` : `Failed to load collections (HTTP ${res.status})`);
    }
    const data = await res.json();
    const list = Array.isArray(data.collections) ? data.collections : [];
    if (list.length === 0) {
      tbody.innerHTML = `<tr><td colspan="8" class="px-4 py-6 text-center text-slate-400">No collections found.</td></tr>`;
      return;
    }
    tbody.innerHTML = list.map(c => `
      <tr onclick="openMongoCollectionData('${escapeHtml(c.name || "")}')" class="hover:bg-blue-50/40 transition cursor-pointer">
        <td class="px-4 py-2.5 font-mono font-semibold text-[#1b82e2]">${escapeHtml(c.name || "")}</td>
        <td class="px-4 py-2.5 text-slate-700">${escapeHtml(_formatBytes(c.storage_size))}</td>
        <td class="px-4 py-2.5 text-slate-700">${escapeHtml(_formatBytes(c.data_size))}</td>
        <td class="px-4 py-2.5 text-center font-semibold text-slate-900">${Number(c.documents || 0).toLocaleString()}</td>
        <td class="px-4 py-2.5 text-slate-700">${escapeHtml(_formatBytes(c.avg_obj_size))}</td>
        <td class="px-4 py-2.5 text-center text-slate-700">${c.indexes ?? 0}</td>
        <td class="px-4 py-2.5 text-slate-700">${escapeHtml(_formatBytes(c.total_index_size))}</td>
        <td class="px-4 py-2.5 text-right">
          <button type="button" onclick="event.stopPropagation(); openMongoCollectionData('${escapeHtml(c.name || "")}')" class="px-2.5 py-1 bg-blue-50 hover:bg-blue-100 text-[#1b82e2] font-semibold rounded-md text-[11px] transition cursor-pointer">View</button>
        </td>
      </tr>
    `).join("");
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="8" class="px-4 py-6 text-center text-rose-500">${escapeHtml(err.message)}</td></tr>`;
  }
}

function setDbDashCollection(col) {
  dbDashCollection = col === "removed" ? "removed" : "validated";
  const valBtn = document.getElementById("db-dash-col-validated");
  const remBtn = document.getElementById("db-dash-col-removed");
  if (valBtn) valBtn.className = `px-2.5 py-1 rounded-md flex items-center space-x-1.5 cursor-pointer ${dbDashCollection === "validated" ? "font-semibold bg-white text-slate-900 shadow-2xs" : "font-medium text-slate-500 hover:text-slate-800"}`;
  if (remBtn) remBtn.className = `px-2.5 py-1 rounded-md flex items-center space-x-1.5 cursor-pointer ${dbDashCollection === "removed" ? "font-semibold bg-white text-slate-900 shadow-2xs" : "font-medium text-slate-500 hover:text-slate-800"}`;
  renderDbDashTable();
}

function renderDbDashTable() {
  const tbody = document.getElementById("db-dash-tbody");
  if (!tbody) return;
  const q = (document.getElementById("db-dash-search")?.value || "").trim().toLowerCase();
  const list = dbDashCollection === "removed" ? dbDashRemoved : dbDashValidated;
  const filtered = q ? list.filter(x =>
    (x.email || "").toLowerCase().includes(q) ||
    (x.reason || "").toLowerCase().includes(q) ||
    (x.source || "").toLowerCase().includes(q)
  ) : list;

  if (filtered.length === 0) {
    tbody.innerHTML = `<tr><td colspan="4" class="px-4 py-6 text-center text-slate-400">No ${dbDashCollection === "removed" ? "removed" : "validated"} email records found.</td></tr>`;
    return;
  }

  tbody.innerHTML = filtered.slice(0, 200).map(item => {
    const email = item.email || "";
    const reason = item.reason || (dbDashCollection === "validated" ? "Valid - verified" : "Invalid email");
    const source = item.source || "Email Validator";
    const cat = item._cat || "validated";
    const encodedEmail = encodeURIComponent(email);
    return `
      <tr class="hover:bg-slate-50/80 transition">
        <td class="px-4 py-2 font-mono text-slate-800">${escapeHtml(email)}</td>
        <td class="px-4 py-2 text-slate-600">${escapeHtml(reason)}</td>
        <td class="px-4 py-2 text-slate-500">${escapeHtml(source)}</td>
        <td class="px-4 py-2 text-right space-x-1.5 whitespace-nowrap">
          <button type="button" onclick="editDbDashEmail(decodeURIComponent('${encodedEmail}'), ${JSON.stringify(reason)}, ${JSON.stringify(source)})" class="px-2.5 py-1 rounded-md border border-slate-200 bg-white hover:bg-slate-100 text-slate-700 font-medium cursor-pointer">Edit</button>
          <button type="button" onclick="deleteDbDashEmail('${cat}', decodeURIComponent('${encodedEmail}'))" class="px-2.5 py-1 rounded-md border border-rose-200 bg-rose-50 hover:bg-rose-100 text-rose-700 font-medium cursor-pointer">Delete</button>
        </td>
      </tr>
    `;
  }).join("");
}

function renderDbDashHistory() {
  const tbody = document.getElementById("db-dash-history-tbody");
  if (!tbody) return;
  const combined = [
    ...dbDashValidated.map(x => ({ email: x.email, status: "Validated", cls: "bg-emerald-50 text-emerald-700 border-emerald-200", source: x.source || "Email Validator", at: x.validated_at || "" })),
    ...dbDashRemoved.map(x => ({ email: x.email, status: x._cat === "bounced" ? "Bounced" : "Removed", cls: "bg-rose-50 text-rose-700 border-rose-200", source: x.source || "Email Validator", at: x.recorded_at || x.bounced_at || "" })),
  ].sort((a, b) => (b.at || "").localeCompare(a.at || ""));

  if (combined.length === 0) {
    tbody.innerHTML = `<tr><td colspan="4" class="px-4 py-6 text-center text-slate-400">No validation history yet.</td></tr>`;
    return;
  }

  tbody.innerHTML = combined.slice(0, 200).map(r => `
    <tr class="hover:bg-slate-50/80">
      <td class="px-4 py-2 font-mono text-slate-800">${escapeHtml(r.email || "")}</td>
      <td class="px-4 py-2"><span class="px-2 py-0.5 rounded-full text-[10px] font-semibold border ${r.cls}">${escapeHtml(r.status)}</span></td>
      <td class="px-4 py-2 text-slate-500">${escapeHtml(r.source)}</td>
      <td class="px-4 py-2 text-slate-400 font-mono text-[11px]">${escapeHtml(r.at || "-")}</td>
    </tr>
  `).join("");
}

function openDbDashAddEmailForm() {
  const form = document.getElementById("db-dash-edit-form");
  if (!form) return;
  document.getElementById("db-dash-form-title").textContent = `Add ${dbDashCollection === "removed" ? "Removed" : "Validated"} Email`;
  document.getElementById("db-dash-edit-original").value = "";
  document.getElementById("db-dash-form-email").value = "";
  document.getElementById("db-dash-form-reason").value = dbDashCollection === "removed" ? "Invalid email" : "Valid - role-based inbox";
  document.getElementById("db-dash-form-source").value = "Pasted text";
  form.classList.remove("hidden");
  document.getElementById("db-dash-form-email").focus();
}

function editDbDashEmail(email, reason, source) {
  const form = document.getElementById("db-dash-edit-form");
  if (!form) return;
  document.getElementById("db-dash-form-title").textContent = `Edit Record: ${email}`;
  document.getElementById("db-dash-edit-original").value = email;
  document.getElementById("db-dash-form-email").value = email;
  document.getElementById("db-dash-form-reason").value = reason;
  document.getElementById("db-dash-form-source").value = source;
  form.classList.remove("hidden");
  document.getElementById("db-dash-form-email").focus();
}

function closeDbDashAddEmailForm() {
  const form = document.getElementById("db-dash-edit-form");
  if (form) form.classList.add("hidden");
}

async function saveDbDashEmailForm() {
  const email = (document.getElementById("db-dash-form-email")?.value || "").trim();
  const reason = (document.getElementById("db-dash-form-reason")?.value || "").trim();
  const source = (document.getElementById("db-dash-form-source")?.value || "").trim();
  const original_email = (document.getElementById("db-dash-edit-original")?.value || "").trim() || null;
  if (!email || !email.includes("@")) {
    alert("Please enter a valid email address.");
    return;
  }
  const cat = dbDashCollection === "removed" ? "invalid" : "validated";
  try {
    const res = await fetch(`/api/master/emails/${cat}`, {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({ email, reason, source, original_email })
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Failed to save record");
    closeDbDashAddEmailForm();
    await loadDatabaseDashboardData();
  } catch (err) {
    alert(err.message);
  }
}

async function deleteDbDashEmail(category, email) {
  if (!(await showCustomConfirm(`Delete "${email}" from ${category} collection?`, "DELETE RECORD?", "DELETE"))) return;
  try {
    const res = await fetch(`/api/master/emails/${encodeURIComponent(category)}/${encodeURIComponent(email)}`, {
      method: "DELETE",
      headers: getAuthHeaders()
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      throw new Error(data.detail || "Failed to delete record");
    }
    await loadDatabaseDashboardData();
  } catch (err) {
    alert(err.message);
  }
}

function downloadDbDashExport(fmt) {
  const type = document.getElementById("db-dash-download-type")?.value || "validated";
  const rows = (type === "removed" ? dbDashRemoved : dbDashValidated).map(item => ({
    Email: item.email || "",
    Reason: item.reason || (type === "validated" ? "Valid" : "Invalid"),
    Source: item.source || "Email Validator",
    Timestamp: item.validated_at || item.recorded_at || item.bounced_at || ""
  }));
  if (rows.length === 0) {
    alert("No records available to download.");
    return;
  }
  const baseName = `${type}_emails_${new Date().toISOString().slice(0, 10)}`;
  if (fmt === "txt") {
    const txt = rows.map(r => r.Email).join("\n");
    const blob = new Blob([txt], { type: "text/plain;charset=utf-8;" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${baseName}.txt`;
    a.click();
    return;
  }
  if (fmt === "xlsx" && typeof XLSX !== "undefined") {
    const ws = XLSX.utils.json_to_sheet(rows);
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, ws, type === "removed" ? "Removed" : "Validated");
    XLSX.writeFile(wb, `${baseName}.xlsx`);
    return;
  }
  const csvLines = ["Email,Reason,Source,Timestamp", ...rows.map(r =>
    [r.Email, r.Reason, r.Source, r.Timestamp].map(v => `"${String(v).replace(/"/g, '""')}"`).join(",")
  )];
  const blob = new Blob([csvLines.join("\n")], { type: "text/csv;charset=utf-8;" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `${baseName}.csv`;
  a.click();
}
