// MLS review screen. Plain JavaScript, no build step.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
let state = { caseId: null, data: null, section: 0, filter: "all", viewer: null, poll: null, beat: null };

function user() { return $("user").value.trim() || "agent"; }
try { const u = localStorage.getItem("mls-user"); if (u) $("user").value = u; } catch (e) {}
$("user").addEventListener("change", () => { try { localStorage.setItem("mls-user", user()); } catch (e) {} });

async function api(path, opts = {}) {
  opts.headers = Object.assign({ "X-User": user() }, opts.headers || {});
  const r = await fetch(path, opts);
  const body = r.headers.get("content-type")?.includes("json") ? await r.json() : null;
  if (!r.ok) { const err = new Error((body && (body.detail || body.error)) || r.statusText); err.status = r.status; err.body = body; throw err; }
  return body;
}
function toast(msg) { const t = $("toast"); t.textContent = msg; t.classList.remove("hidden"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.add("hidden"), 3500); }

// ---------- Home ----------
async function showHome() {
  stopTimers();
  $("home").classList.remove("hidden"); $("case").classList.add("hidden");
  location.hash = "";
  const cases = await api("/api/cases");
  $("case-list").innerHTML = cases.map((c) => `<tr>
    <td>${c.id}</td><td>${esc(c.name)}</td><td>${esc(c.client)}</td><td>${c.pages || ""}</td>
    <td>${esc(c.status)}${c.message ? " · " + esc(c.message) : ""}</td>
    <td>${c.rows_reviewed} / ${c.rows_included}</td>
    <td><button type="button" data-open="${c.id}">Open</button></td></tr>`).join("") || `<tr><td colspan="7" class="note">No cases yet. Load the demo case or upload a PDF.</td></tr>`;
  document.querySelectorAll("[data-open]").forEach((b) => b.onclick = () => openCase(+b.dataset.open));
}
$("nav-home").onclick = (e) => { e.preventDefault(); showHome(); };
$("demo").onclick = async () => {
  $("demo").disabled = true;
  try { const r = await api("/api/cases/demo", { method: "POST" }); openCase(r.id); }
  catch (e) { toast(e.message); } finally { $("demo").disabled = false; }
};
$("new-case").onsubmit = async (e) => {
  e.preventDefault();
  $("upload-msg").textContent = "Uploading…";
  try {
    const r = await api("/api/cases", { method: "POST", body: new FormData(e.target) });
    $("upload-msg").textContent = ""; e.target.reset(); openCase(r.id);
  } catch (err) { $("upload-msg").textContent = err.message; }
};

// ---------- Case ----------
function stopTimers() { clearInterval(state.poll); clearInterval(state.beat); state.poll = state.beat = null; }

async function openCase(id) {
  stopTimers();
  state.caseId = id; location.hash = "case-" + id;
  $("home").classList.add("hidden"); $("case").classList.remove("hidden");
  await load();
  state.beat = setInterval(() => api(`/api/cases/${id}/heartbeat`, { method: "POST" }).catch(() => {}), 60000);
}

async function load() {
  const d = await api(`/api/cases/${state.caseId}`);
  state.data = d;
  const c = d.case;
  $("case-title").textContent = c.name;
  const mins = Object.entries(d.time || {}).map(([u, m]) => `${u}: ${m} min`).join(", ");
  $("case-meta").textContent = `${c.client || ""} · Claimant: ${c.claimant || "—"} · Date of injury: ${c.date_of_injury || "—"} · ${d.progress.pages} pages · ${d.reports.length} reports${mins ? " · Active time " + mins : ""}`;
  const busy = c.status === "processing" || c.status === "uploaded";
  $("processing").classList.toggle("hidden", !busy && c.status !== "failed");
  $("processing").textContent = c.status === "failed" ? "Processing failed: " + c.message : `Processing… ${c.message || ""}`;
  if (busy && !state.poll) state.poll = setInterval(async () => { const s = (await api(`/api/cases/${state.caseId}`)).case.status; if (s !== "processing" && s !== "uploaded") { clearInterval(state.poll); state.poll = null; load(); } }, 2000);
  const p = d.progress;
  $("progress-bar").style.width = p.rows_included ? (100 * p.rows_reviewed / p.rows_included) + "%" : "0";
  $("progress-text").textContent = `${p.rows_reviewed} of ${p.rows_included} included rows reviewed` + (p.rows_incomplete ? ` · ${p.rows_incomplete} need manual entry or a decision` : "");
  $("generate").disabled = busy || !p.rows_included || p.rows_reviewed < p.rows_included;
  $("generate").title = $("generate").disabled ? "Every included row must be reviewed first" : "";
  $("download").classList.toggle("hidden", !c.output_path);
  $("download").href = `/api/cases/${state.caseId}/download`;
  renderTabs(); renderGrid();
}

function rowsBySection() {
  const reps = Object.fromEntries(state.data.reports.map((r) => [r.id, r]));
  const out = Object.fromEntries(state.data.sections.map((s) => [s, []]));
  for (const row of state.data.rows) { const rep = reps[row.report_id]; (out[rep.output_section] ||= []).push(row); }
  return { reps, out };
}

function renderTabs() {
  const { out } = rowsBySection();
  $("tabs").innerHTML = state.data.sections.map((s, i) => {
    const rows = out[s] || []; const done = rows.filter((r) => !r.include_flag || r.review_complete).length;
    return `<button type="button" data-tab="${i}" aria-current="${i === state.section}">${esc(s)}<span class="count">${done}/${rows.length}</span></button>`;
  }).join("");
  document.querySelectorAll("[data-tab]").forEach((b) => b.onclick = () => { state.section = +b.dataset.tab; renderTabs(); renderGrid(); });
}
$("back").onclick = () => { if (state.section > 0) { state.section--; renderTabs(); renderGrid(); } };
$("next").onclick = () => { if (state.section < state.data.sections.length - 1) { state.section++; renderTabs(); renderGrid(); } };
$("filter").onchange = (e) => { state.filter = e.target.value; renderGrid(); };

function passes(row) {
  switch (state.filter) {
    case "todo": return row.include_flag && !row.review_complete;
    case "incomplete": return !row.extraction_complete;
    case "manual": return row.rule === "manual";
    case "summary": return row.rule === "summary" || row.rule === "concise_summary";
    case "flags": return row.flags.length > 0;
    default: return true;
  }
}

function highlight(text, words) {
  let h = esc(text);
  for (const w of words || []) {
    const re = new RegExp("\\b(" + w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + ")\\b", "gi");
    h = h.replace(re, '<mark title="OCR was unsure of this word: check the page">$1</mark>');
  }
  return h;
}

const RULE = { copy: ["CP", "cp"], copy_last_2_lines: ["CP (last 2 lines)", "cp"], summary: ["Summary", "sum"], concise_summary: ["Concise summary", "sum"], manual: ["Manual entry", "man"], to_confirm: ["To confirm", "man"] };

function renderGrid() {
  const { reps, out } = rowsBySection();
  const section = state.data.sections[state.section];
  const rows = (out[section] || []).filter(passes);
  const types = state.types || [];
  let lastRep = null;
  $("grid-body").innerHTML = rows.map((row) => {
    const rep = reps[row.report_id]; const first = rep.id !== lastRep; lastRep = rep.id;
    const [ruleLabel, ruleCls] = RULE[row.rule] || [row.rule, "cp"];
    const repCells = first ? `
      <td>${rep.start_page}${rep.end_page !== rep.start_page ? "–" + rep.end_page : ""}</td>
      <td>${rep.report_no}${rep.duplicate_of ? '<br><span class="flag">duplicate</span>' : ""}</td>
      <td><select data-rtype="${rep.id}" aria-label="Report type">${types.map((t) => `<option ${t === rep.report_type ? "selected" : ""}>${esc(t)}</option>`).join("")}${types.includes(rep.report_type) ? "" : `<option selected>${esc(rep.report_type)}</option>`}</select>
        <br><span class="note">${esc(rep.service_date || "date missing")} · split confidence ${Math.round(rep.boundary_confidence * 100)}%</span></td>
      <td>${esc(rep.doctor || "—")}</td>` : `<td></td><td></td><td></td><td></td>`;
    const summary = row.output_summary ? esc(row.output_summary) : "";
    const total = row.output_total ? highlight(row.output_total, row.low_conf_words) : `<span class="note">${esc(row.incomplete_reason || "")}</span>`;
    const pageLink = `<button class="link" type="button" data-view="${rep.file_id}:${(row.source_pages.split(/[,-]/)[0]) || rep.start_page}:${rep.start_page}:${rep.end_page}">p.${esc(row.source_pages)}</button>`;
    const edited = row.edited_output ?? "";
    const cls = [first ? "rep-start" : "", !row.extraction_complete ? "incomplete" : "", !row.include_flag ? "excluded" : "", row.review_complete ? "reviewed" : ""].join(" ");
    return `<tr class="${cls}" data-row="${row.id}">${repCells}
      <td>${esc(row.rulebook_section)}${row.flags.map((f) => `<br><span class="flag">${esc(f)}</span>`).join("")}</td>
      <td class="${row.extraction_complete ? "yes" : "no"}">${row.extraction_complete ? "Yes" : "No"}</td>
      <td><span class="chip ${ruleCls}">${ruleLabel}</span>${row.model_version && row.model_version !== "none" ? `<br><span class="note">${esc(row.model_version)}</span>` : ""}</td>
      <td class="text">${total}</td>
      <td class="text">${summary}</td>
      <td>${pageLink}</td>
      <td class="g-agent-cell"><textarea data-edit="${row.id}" placeholder="${row.rule === "manual" ? "Type the text from the page" : "Optional: edit the text"}">${esc(edited)}</textarea></td>
      <td class="g-agent-cell stick-inc"><input type="checkbox" data-include="${row.id}" ${row.include_flag ? "checked" : ""} aria-label="Include in output">${row.exclude_reason ? `<br><span class="note">${esc(row.exclude_reason)}</span>` : ""}</td>
      <td class="g-agent-cell stick-rev"><input type="checkbox" data-review="${row.id}" ${row.review_complete ? "checked" : ""} aria-label="Manual review complete">${row.reviewed_by ? `<br><span class="note">${esc(row.reviewed_by)}</span>` : ""}</td>
    </tr>`;
  }).join("") || `<tr><td colspan="13" class="note" style="padding:20px">No rows in this section${state.filter !== "all" ? " for this filter" : ""}.</td></tr>`;

  document.querySelectorAll("[data-view]").forEach((b) => b.onclick = () => { const [f, p, s, e] = b.dataset.view.split(":").map(Number); showPage(f, p, s, e); });
  document.querySelectorAll("[data-edit]").forEach((t) => t.onchange = () => saveRow(+t.dataset.edit, t.value === "" ? { clear_edit: true } : { edited_output: t.value }));
  document.querySelectorAll("[data-include]").forEach((c) => c.onchange = () => {
    if (!c.checked) {
      const reason = prompt("Why is this row left out of the summary?");
      if (!reason) { c.checked = true; return; }
      saveRow(+c.dataset.include, { include_flag: false, exclude_reason: reason });
    } else saveRow(+c.dataset.include, { include_flag: true });
  });
  document.querySelectorAll("[data-review]").forEach((c) => c.onchange = () => saveRow(+c.dataset.review, { review_complete: c.checked }));
  document.querySelectorAll("[data-rtype]").forEach((s) => s.onchange = async () => {
    try { await api(`/api/reports/${s.dataset.rtype}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ report_type: s.value }) }); toast("Report re-typed and re-extracted"); load(); }
    catch (e) { toast(e.message); load(); }
  });
}

async function saveRow(id, patch) {
  const row = state.data.rows.find((r) => r.id === id);
  try {
    const r = await api(`/api/rows/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(Object.assign({ version: row.version }, patch)) });
    Object.assign(row, r.row);
    await load();
  } catch (e) {
    toast(e.status === 409 ? "Someone else changed this row. Showing their version." : e.message);
    load();
  }
}

function showPage(fileId, page, start, end) {
  state.viewer = { fileId, page, start, end };
  const meta = state.data.pages.find((p) => p.file_id === fileId && p.page_index === page) || {};
  $("page-img").src = `/api/pages/${fileId}/${page}.png`;
  $("pg-label").textContent = ` page ${page} (${meta.page_label || page}) `;
  $("viewer-title").textContent = `Source · pages ${start}–${end}`;
  $("viewer-note").textContent = meta.ocr ? `Scanned page · OCR confidence ${meta.ocr_confidence}%${meta.handwritten ? " · handwritten or low quality: manual entry" : ""}` : "Text page";
}
$("pg-prev").onclick = () => { const v = state.viewer; if (v && v.page > v.start) showPage(v.fileId, v.page - 1, v.start, v.end); };
$("pg-next").onclick = () => { const v = state.viewer; if (v && v.page < v.end) showPage(v.fileId, v.page + 1, v.start, v.end); };

$("generate").onclick = async () => {
  $("generate").disabled = true; toast("Building the summary…");
  try { const r = await api(`/api/cases/${state.caseId}/generate`, { method: "POST" }); toast(`Summary ready: ${r.links_checked} source links checked`); load(); }
  catch (e) { toast(e.message); $("generate").disabled = false; }
};

(async () => {
  try { state.types = await api("/api/report-types"); } catch (e) { state.types = []; }
  const m = location.hash.match(/case-(\d+)/);
  if (m) openCase(+m[1]); else showHome();
})();
