"use strict";
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
let me = null, view = "group", entId = "", job = null, pollTimer = null, hasSchedule = false;

function toast(msg, ms = 3500) {
  const t = $("#toast"); t.textContent = msg; t.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => (t.hidden = true), ms);
}

async function api(path, opts = {}) {
  const o = { credentials: "same-origin", ...opts };
  if (o.json !== undefined) { o.method = o.method || "POST"; o.headers = { "Content-Type": "application/json" }; o.body = JSON.stringify(o.json); delete o.json; }
  const r = await fetch(path, o);
  if (r.status === 401 && path !== "/api/login") { showLogin(); throw new Error("กรุณาเข้าสู่ระบบ"); }
  let data = null; try { data = await r.json(); } catch (e) { /* no body */ }
  if (!r.ok) throw new Error((data && data.detail) || `เกิดข้อผิดพลาด (${r.status})`);
  return data;
}

/* ---------- auth ---------- */
function showLogin() { $("#app").hidden = true; $("#login").hidden = false; }
async function boot() {
  try { me = await api("/api/me"); } catch { return showLogin(); }
  $("#login").hidden = true; $("#app").hidden = false;
  $("#who").textContent = `${me.username} · ${{ admin: "ผู้ดูแล", teacher: "ครู", student: "นักเรียน" }[me.role] || me.role}`;
  $$(".admin-only").forEach((e) => { e.hidden = me.role !== "admin"; });
  show(me.role === "student" ? "stu" : location.hash.slice(1) || "import");
  loadActive(); loadRules(); refreshStatus();
}
$("#loginform").addEventListener("submit", async (e) => {
  e.preventDefault(); const err = $("#lerr"); err.hidden = true;
  try { await api("/api/login", { json: { username: $("#lu").value, password: $("#lp").value } }); await boot(); }
  catch (ex) { err.textContent = ex.message; err.hidden = false; }
});
$("#logout").addEventListener("click", async () => { await api("/api/logout", { method: "POST" }); location.reload(); });

/* ---------- tabs ---------- */
const TABS = ["import", "rules", "gen", "view", "stu"];
function show(id) {
  if (!TABS.includes(id)) id = "import";
  $$("#nav button").forEach((b) => b.setAttribute("aria-selected", b.dataset.t === id ? "true" : "false"));
  TABS.forEach((t) => { $("#" + t).hidden = t !== id; });
  history.replaceState(null, "", "#" + id);
  if (id === "view") loadView();
}
$$("#nav button").forEach((b) => b.addEventListener("click", () => show(b.dataset.t)));

async function refreshStatus() {
  try { const s = await api("/api/status"); hasSchedule = s.has_schedule; } catch { /* ignore */ }
}

/* ---------- import ---------- */
function renderPending(p) {
  $("#pending").hidden = false;
  $("#psrc").textContent = p.source || "";
  $("#pcount").innerHTML = `<span class="pill ${p.errors ? "bad" : "ok"}">${p.errors} error</span> <span class="pill warn">${p.warnings} คำเตือน</span>`;
  const box = $("#issues");
  if (!p.issues.length) box.innerHTML = '<p style="margin:0"><span class="pill ok">ผ่านทั้งหมด</span> ไม่พบปัญหา</p>';
  else box.innerHTML = p.issues.slice(0, 60).map((i) =>
    `<div class="msg ${i.level === "warn" ? "w" : ""}"><b>${esc(i.file)}${i.row ? " แถว " + i.row : ""}:</b> ${esc(i.message)}${i.hint ? `<small>แนะนำ: ${esc(i.hint)}</small>` : ""}</div>`).join("")
    + (p.issues.length > 60 ? `<p class="note">และอีก ${p.issues.length - 60} รายการ</p>` : "");
  renderMapping(p.unmapped || []);
  const s = p.summary;
  $("#psum").innerHTML = s ? [["ครู", s.teachers], ["ห้อง", s.rooms], ["กลุ่มเรียน", s.groups], ["วิชา", s.courses], ["คาบรวม/สัปดาห์", s.periods_total], ["นักเรียน", s.students]]
    .map(([k, v]) => `<div class="stat"><b>${v}</b><span>${k}</span></div>`).join("") : "";
  const pv = p.preview || {};
  $("#ppreview").innerHTML = Object.keys(pv).filter((k) => pv[k].length).map((k) => {
    const cols = Object.keys(pv[k][0]).filter((c) => c !== "unavailable" || true);
    return `<p class="note" style="margin:8px 0 2px">${k} (5 แถวแรก)</p><table><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr>` +
      pv[k].map((r) => `<tr>${cols.map((c) => `<td>${esc(Array.isArray(r[c]) ? r[c].length + " ช่อง" : r[c])}</td>`).join("")}</tr>`).join("") + "</table>";
  }).join("");
  const btn = $("#commit"); btn.disabled = !p.can_commit;
  $("#commitnote").textContent = p.can_commit ? "" : "แก้ error ให้หมดก่อนจึงจะบันทึกได้";
}
const FIELD_TH = { id: "รหัส", name: "ชื่อ", subject: "ชื่อวิชา", group_id: "รหัส/ชื่อกลุ่ม", teacher_id: "รหัส/ชื่อครู", periods: "จำนวนคาบ/สัปดาห์", capacity: "ความจุ", size: "จำนวนนักเรียน", type: "ประเภทห้อง", room_type: "ประเภทห้องที่ใช้", block: "คาบติดกัน", max_per_day: "สอนสูงสุด/วัน", unavailable: "เวลาไม่ว่าง" };
function renderMapping(list) {
  const box = $("#mapping");
  if (!list.length) { box.hidden = true; box.innerHTML = ""; return; }
  box.hidden = false;
  box.innerHTML = "<h3>จับคู่คอลัมน์ (ระบบอ่านหัวคอลัมน์ไม่ออก เลือกเองได้)</h3>" + list.map((u) =>
    `<p class="note" style="margin:6px 0 4px"><b>${esc(u.table)}</b> · ${esc(u.file)}</p>` + u.missing.map((f) =>
      `<div class="field"><label for="map_${u.table}_${f}">${esc(FIELD_TH[f] || f)} <span class="mono">(${f})</span></label>
       <select id="map_${u.table}_${f}" data-table="${u.table}" data-field="${f}"><option value="">— เลือกคอลัมน์ —</option>${u.headers.map((h) => `<option>${esc(h)}</option>`).join("")}</select></div>`).join("")).join("")
    + '<button class="btn primary" id="applymap">จับคู่แล้วตรวจใหม่</button>';
  $("#applymap").addEventListener("click", async () => {
    const mapping = {};
    $$("#mapping select").forEach((sel_) => { if (sel_.value) (mapping[sel_.dataset.table] ||= {})[sel_.dataset.field] = sel_.value; });
    try { renderPending(await api("/api/import/mapping", { json: { mapping } })); } catch (e) { toast(e.message); }
  });
}
async function doImport(files) {
  const fd = new FormData(); [...files].forEach((f) => fd.append("files", f));
  try { renderPending(await api("/api/import", { method: "POST", body: fd })); } catch (e) { toast(e.message); }
}
$("#files").addEventListener("change", (e) => e.target.files.length && doImport(e.target.files));
const drop = $("#drop");
["dragover", "dragenter"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => e.dataTransfer.files.length && doImport(e.dataTransfer.files));
$$("[data-sample]").forEach((b) => b.addEventListener("click", async () => {
  try { renderPending(await api(`/api/sample/${b.dataset.sample}${b.dataset.err ? "?errors=true" : ""}`)); } catch (e) { toast(e.message); }
}));
$("#commit").addEventListener("click", async () => {
  try { await api("/api/import/commit", { method: "POST" }); toast("บันทึกข้อมูลแล้ว ไปแท็บ ③ เพื่อจัดตาราง"); $("#pending").hidden = true; hasSchedule = false; loadActive(); }
  catch (e) { toast(e.message); }
});
async function loadActive() {
  try {
    const p = await api("/api/problem");
    $("#active").hidden = !p.loaded; if (!p.loaded) return;
    const s = p.summary;
    $("#asum").innerHTML = [["ครู", s.teachers], ["ห้อง", s.rooms], ["กลุ่มเรียน", s.groups], ["วิชา", s.courses], ["คาบรวม/สัปดาห์", s.periods_total], ["นักเรียน", s.students]]
      .map(([k, v]) => `<div class="stat"><b>${v}</b><span>${k}</span></div>`).join("");
  } catch { /* ignore */ }
}

/* ---------- rules ---------- */
async function loadRules() {
  try {
    const r = await api("/api/rules");
    $("#hardlist").innerHTML = r.hard.map((h) => `<li><span class="pill bad">${h.id}</span><span class="grow">${esc(h.text)}</span><span class="pill ok">บังคับ</span></li>`).join("");
    $("#softlist").innerHTML = r.soft.map((s) => `<li><span class="pill warn">${s.id}</span><span class="grow">${esc(s.text)}
      <input type="range" min="0" max="20" value="${s.weight}" data-k="${s.key}" aria-label="น้ำหนัก ${esc(s.text)}" ${me.role !== "admin" ? "disabled" : ""}></span><span class="mono" id="w_${s.key}">${s.weight}</span></li>`).join("");
    $$("#softlist input").forEach((i) => i.addEventListener("input", () => { $("#w_" + i.dataset.k).textContent = i.value; }));
  } catch { /* ignore */ }
}
$("#saverules").addEventListener("click", async () => {
  const body = {}; $$("#softlist input").forEach((i) => (body[i.dataset.k] = +i.value));
  try { await api("/api/rules", { method: "PUT", json: body }); toast("บันทึกน้ำหนักแล้ว (มีผลกับการจัดตารางรอบถัดไป)"); } catch (e) { toast(e.message); }
});

/* ---------- generate ---------- */
const STEP_LABEL = { plan: "วางแผน", act: "ลงมือ", check: "ตรวจ" };
function renderTrace(t) {
  $("#trace").innerHTML = t.length ? t.map((x) => `<li><span class="k">${STEP_LABEL[x.step] || x.step}</span> ${esc(x.text)} <span class="muted mono">${x.t}s</span></li>`).join("") : '<li class="muted">รอเริ่ม…</li>';
  const el = $("#trace"); el.scrollTop = el.scrollHeight;
}
$("#go").addEventListener("click", async () => {
  try {
    const r = await api("/api/generate", { json: { method: $("#alg").value, seed: +$("#seed").value, time_limit: +$("#tl").value, deterministic: $("#det").checked } });
    job = r.job_id; $("#go").disabled = true; $("#cancel").disabled = false; renderTrace([]); poll();
  } catch (e) { toast(e.message); }
});
$("#cancel").addEventListener("click", async () => { if (job) { try { await api(`/api/jobs/${job}/cancel`, { method: "POST" }); toast("กำลังยกเลิก…"); } catch (e) { toast(e.message); } } });
async function poll() {
  clearTimeout(pollTimer);
  try {
    const j = await api(`/api/jobs/${job}`);
    renderTrace(j.trace);
    const total = j.method === "compare" ? j.limit * 2 : j.limit * 1.1;
    $("#jbar").style.width = (j.status === "running" ? Math.min(95, 100 * j.elapsed / total) : 100) + "%";
    $("#jstat").textContent = j.status === "running" ? `กำลังคำนวณ ${j.elapsed}s` : j.status;
    if (j.status === "running") { pollTimer = setTimeout(poll, 800); return; }
    $("#go").disabled = false; $("#cancel").disabled = true;
    if (j.status === "error") toast("เกิดข้อผิดพลาด: " + j.error, 8000);
    else if (j.status === "cancelled" && !j.run_id) toast("ยกเลิกแล้ว");
    else { hasSchedule = true; toast("จัดตารางเสร็จแล้ว"); await loadCompare(); }
  } catch (e) { $("#go").disabled = false; $("#cancel").disabled = true; toast(e.message); }
}
const MNAME = { greedy: "Greedy (baseline)", ga: "Genetic Algorithm", cpsat: "CP-SAT" };
async function loadCompare() {
  try {
    const r = await api("/api/report");
    renderTrace(r.trace);
    $("#compare").innerHTML = `<table><tr><th>วิธี</th><th>วางได้ (คาบ)</th><th>Conflict</th><th>โทษ soft</th><th>เวลา</th><th>สถานะ</th></tr>` +
      r.comparison.map((c) => `<tr><td>${MNAME[c.method] || c.method}</td><td class="mono">${c.placed}/${c.demand}</td>
      <td><span class="pill ${c.conflicts ? "bad" : "ok"}">${c.conflicts}</span></td><td class="mono">${c.soft}</td><td class="mono">${c.seconds}s</td><td class="mono">${esc(c.status)}</td></tr>`).join("") +
      `</table><p class="note">โทษ soft = Σ(น้ำหนัก × คาบว่างกลุ่ม/ครู + วิชาซ้ำวันเดียวกัน) ยิ่งต่ำยิ่งดี · วางไม่ครบหรือมี conflict ถือว่าด้อยกว่าเสมอ</p>`;
  } catch { /* no run yet */ }
}

/* ---------- AI assistant ---------- */
(async () => { try { const s = await api("/api/assistant/status"); $("#llmmode").textContent = s.llm ? "LLM + rule-based" : "rule-based (ไม่มี API key)"; } catch { /* not logged in yet */ } })();
$("#ai_go").addEventListener("click", async () => {
  const out = $("#ai_out"); out.innerHTML = '<span class="muted">กำลังแปล…</span>';
  try {
    const r = await api("/api/assistant/propose", { json: { text: $("#ai_text").value } });
    window._aiActions = r.actions;
    out.innerHTML = `<p class="note" style="margin:0 0 6px">โหมด: ${esc(r.mode)} · ระบบตรวจกับข้อมูลจริงแล้ว ยังไม่ได้ใช้จนกว่าจะกดยืนยัน</p>` +
      r.actions.map((a, i) => `<label style="display:flex;gap:8px;align-items:center;color:var(--fg);font-size:13px"><input type="checkbox" data-i="${i}" checked> ${esc(a.text)}</label>`).join("") +
      r.rejected.map((x) => `<div class="msg w">${esc(x.error)}</div>`).join("") +
      (r.actions.length ? '<button class="btn primary" id="ai_apply" style="margin-top:8px">ใช้เงื่อนไขที่เลือก</button>' : "");
    const b = $("#ai_apply");
    if (b) b.addEventListener("click", async () => {
      const chosen = $$("#ai_out input[type=checkbox]").filter((c) => c.checked).map((c) => window._aiActions[+c.dataset.i]);
      try { const a = await api("/api/assistant/apply", { json: { actions: chosen } }); out.innerHTML = `<div class="msg" style="border-color:var(--ok);background:var(--ok-soft)">${esc(a.applied.join(" · ") || "ไม่มีรายการที่ใช้ได้")}<small>${esc(a.note)}</small></div>`; loadRules(); loadActive(); }
      catch (e) { toast(e.message); }
    });
  } catch (e) { out.innerHTML = `<div class="msg">${esc(e.message)}</div>`; }
});
$("#ai_explain").addEventListener("click", async () => {
  const o = $("#ai_explain_out"); o.textContent = "กำลังเขียนคำอธิบาย…";
  try { const r = await api("/api/assistant/explain"); o.textContent = r.text + `\n(โหมด: ${r.mode})`; } catch (e) { o.textContent = e.message; }
});

/* ---------- view ---------- */
function colorOf(s) { let h = 0; for (const ch of String(s)) h = (h * 31 + ch.charCodeAt(0)) >>> 0; return "c" + (h % 6); }
function renderGrid(g, target, vw, editable = false) {
  const brk = new Set(g.break_after || []);
  const una = new Set((g.unavailable || []).map((x) => x.join(",")));
  let h = `<table class="tt"><tr><th>วัน</th>${g.periods.map((p, i) => `<th class="${brk.has(i) ? "brk" : ""}">${esc(p)}</th>`).join("")}</tr>`;
  g.days.forEach((dn, d) => {
    h += `<tr><th>${esc(dn)}</th>`;
    let p = 0;
    while (p < g.periods.length) {
      const c = g.cells[d][p];
      const cls = brk.has(p) ? " brk" : "";
      if (c) {
        const second = vw === "group" ? `${c.teacher} · ${c.room}` : vw === "teacher" ? `${c.group} · ${c.room}` : `${c.group} · ${c.teacher}`;
        h += `<td class="${colorOf(c.course_id.replace(/\d+$/, "") + c.subject)}${cls}" colspan="${c.length}" data-course="${esc(c.course_id)}" data-index="${c.index}" data-d="${d}" data-p="${p}"${editable ? ' draggable="true"' : ""}><b>${esc(c.subject)}</b><span>${esc(second)}</span></td>`;
        p += c.length;
      } else { h += `<td class="${una.has(d + "," + p) ? "na" : ""}${cls}" data-d="${d}" data-p="${p}">${una.has(d + "," + p) ? "ไม่ว่าง" : ""}</td>`; p++; }
    }
    h += "</tr>";
  });
  target.innerHTML = h + "</table>";
  if (editable && !target._wired) { wireEditing(target); target._wired = true; }
}

/* ---------- manual editing (click or drag) ---------- */
let sel = null;
function editMsg(text, kind) { const m = $("#editmsg"); m.textContent = text; m.className = "mono " + (kind || ""); }
function clearSel(root) { sel = null; $$(".pick,.ok-slot", root).forEach((c) => c.classList.remove("pick", "ok-slot")); }
async function selectUnit(td, root) {
  clearSel(root);
  sel = { course_id: td.dataset.course, index: +td.dataset.index };
  td.classList.add("pick");
  try {
    const r = await api(`/api/edit/options?course_id=${encodeURIComponent(sel.course_id)}&index=${sel.index}`);
    r.slots.forEach(([d, s]) => { const c = root.querySelector(`td[data-d="${d}"][data-p="${s}"]:not([data-course])`); if (c) c.classList.add("ok-slot"); });
    editMsg(r.slots.length ? `ย้ายไปได้ ${r.slots.length} ช่อง (สีเขียว)` : "บล็อกนี้ไม่มีช่องที่ย้ายไปได้เลย");
  } catch (e) { editMsg(e.message, "bad"); }
}
async function dropOn(td, root) {
  if (!sel) return;
  try {
    const r = await api("/api/edit/move", { json: { ...sel, day: +td.dataset.d, start: +td.dataset.p } });
    if (!r.ok) { editMsg(r.errors.join(" / "), "bad"); return; }
    editMsg(r.conflicts ? `ย้ายแล้ว แต่ยังมี conflict ${r.conflicts}` : "ย้ายแล้ว ไม่มี conflict", r.conflicts ? "bad" : "good");
    clearSel(root); await loadView();
  } catch (e) { editMsg(e.message, "bad"); }
}
function wireEditing(root) {
  root.addEventListener("click", (e) => {
    const td = e.target.closest("td"); if (!td) return;
    if (td.dataset.course) selectUnit(td, root);
    else if (sel && td.dataset.d !== undefined) dropOn(td, root);
  });
  root.addEventListener("dragstart", (e) => { const td = e.target.closest("td[data-course]"); if (!td) return; td.classList.add("dragging"); e.dataTransfer.setData("text/plain", "m"); selectUnit(td, root); });
  root.addEventListener("dragend", (e) => e.target.classList && e.target.classList.remove("dragging"));
  root.addEventListener("dragover", (e) => { if (e.target.closest("td.ok-slot")) e.preventDefault(); });
  root.addEventListener("drop", (e) => { const td = e.target.closest("td.ok-slot"); if (td) { e.preventDefault(); dropOn(td, root); } });
}
$("#undo").addEventListener("click", async () => {
  try { await api("/api/edit/undo", { method: "POST" }); editMsg("ย้อนกลับแล้ว", "good"); await loadView(); } catch (e) { editMsg(e.message, "bad"); }
});
async function loadEntities() {
  const list = await api(`/api/entities?view=${view}`);
  const sel = $("#ent"); sel.innerHTML = list.map((e) => `<option value="${esc(e.id)}">${esc(e.name)}</option>`).join("");
  entId = list.length ? (list.find((e) => e.id === entId) ? entId : list[0].id) : ""; sel.value = entId;
}
async function loadGrid() {
  const g = await api(`/api/timetable?view=${view}&id=${encodeURIComponent(entId)}`);
  renderGrid(g, $("#grid"), view, me.role === "admin");
  $("#xpdf").href = `/api/export/pdf?view=${view}&id=${encodeURIComponent(entId)}`;
  $("#xpdfall").href = `/api/export/pdf?view=${view}`;
}
async function loadView() {
  let rep;
  try { rep = await api("/api/report"); } catch { $("#noschedule").hidden = false; $("#viewbody").hidden = true; return; }
  $("#noschedule").hidden = true; $("#viewbody").hidden = false;
  const m = rep.metrics, v = rep.verification;
  $("#vstats").innerHTML = [
    [v.conflicts, "conflict", v.conflicts ? "bad" : "ok"], [`${m.placed_periods}/${m.demand_periods}`, "คาบที่วางได้", m.placed_periods < m.demand_periods ? "bad" : "ok"],
    [m.room_utilization_pct + "%", "อัตราใช้ห้อง"], [m.idle_periods, "คาบว่างของกลุ่มรวม"], [m.avg_teacher_per_day, "คาบ/วัน ครูเฉลี่ย"], [rep.run.seconds + "s", "เวลาคำนวณ"],
  ].map(([b, k, c]) => `<div class="stat"><b ${c ? `class="pill ${c}" style="font-size:20px;padding:0 8px"` : ""}>${esc(b)}</b><span>${k}</span></div>`).join("");
  $("#checks").innerHTML = v.checks.map((c) => `<div class="check"><span class="pill ${c.ok ? "ok" : "bad"}">${c.ok ? "ผ่าน" : c.count}</span><span>${esc(c.label)}</span></div>` +
    (c.ok ? "" : `<details open><summary>รายละเอียด</summary>${c.details.slice(0, 8).map((d) => `<div>${esc(d)}</div>`).join("")}</details>`)).join("");
  $("#unplaced").innerHTML = rep.unplaced.length ? `<h3 style="margin-top:12px">วางไม่ได้ ${rep.unplaced.length} บล็อก (พร้อมสาเหตุ)</h3>` +
    rep.unplaced.slice(0, 20).map((u) => `<div class="msg w"><b>${esc(u.subject)}</b> · ${esc(u.group)} · ${esc(u.teacher)} · ${u.length} คาบ<small>${esc(u.reasons.join(" / "))}</small></div>`).join("") : "";
  $("#roomutil").innerHTML = m.rooms.slice(0, 12).map((r) => `<div class="hbar"><span>${esc(r.name)}</span><div class="bar"><i style="width:${r.pct}%"></i></div><span class="mono">${r.pct}%</span></div>`).join("")
    + (m.rooms.length > 12 ? `<p class="note">แสดง 12 ห้องที่ใช้มากที่สุดจาก ${m.rooms.length}</p>` : "");
  $("#teachload").innerHTML = `<table><tr><th>ครู</th><th>คาบ/สัปดาห์</th><th>วันที่สอน</th><th>คาบ/วัน</th></tr>` +
    m.teachers.map((t) => `<tr><td>${esc(t.name)}</td><td class="mono">${t.periods}</td><td class="mono">${t.days}</td><td class="mono">${t.avg_per_day}</td></tr>`).join("") + "</table>";
  await loadEntities(); await loadGrid(); doSearch();
}
$$("#vm .btn").forEach((b) => b.addEventListener("click", async () => {
  view = b.dataset.v; $$("#vm .btn").forEach((x) => x.setAttribute("aria-pressed", x === b ? "true" : "false")); entId = ""; await loadEntities(); await loadGrid();
}));
$("#ent").addEventListener("change", (e) => { entId = e.target.value; loadGrid(); });
let st; $("#q").addEventListener("input", () => { clearTimeout(st); st = setTimeout(doSearch, 250); });
async function doSearch() {
  try {
    const rows = await api("/api/search?q=" + encodeURIComponent($("#q").value));
    $("#qres").innerHTML = rows.length ? `<table><tr><th>วัน</th><th>คาบ</th><th>วิชา</th><th>กลุ่ม</th><th>ครู</th><th>ห้อง</th></tr>` +
      rows.map((r) => `<tr><td>${esc(r["วัน"])}</td><td class="mono">${r["คาบเริ่ม"]}-${r["คาบสุดท้าย"]}</td><td>${esc(r["วิชา"])}</td><td>${esc(r["กลุ่มเรียน"])}</td><td>${esc(r["ครู"])}</td><td>${esc(r["ห้อง"])}</td></tr>`).join("") + "</table>"
      : '<p class="note">ไม่พบรายการ</p>';
  } catch { /* ignore */ }
}

/* ---------- student ---------- */
async function studentLookup() {
  const id = $("#sid").value.trim(); if (!id) return;
  try {
    const r = await api("/api/student/" + encodeURIComponent(id));
    $("#sres").innerHTML = `<h2>${esc(r.student.name)} <span class="muted">· กลุ่ม ${esc(r.group)}</span></h2><div class="panel" style="padding:0"><div class="tablewrap" id="sgrid"></div></div>`;
    renderGrid(r.grid, $("#sgrid"), "group");
  } catch (e) { $("#sres").innerHTML = `<div class="msg">${esc(e.message)}</div>`; }
}
$("#sgo").addEventListener("click", studentLookup);
$("#sid").addEventListener("keydown", (e) => e.key === "Enter" && studentLookup());

boot();
