"use strict";
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
let me = null, view = "group", entId = "", curJob = null, pollTimer = null, sel = null;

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

/* ---------- theme (per-viewer convenience only) ---------- */
function applyTheme(t) { if (t) document.documentElement.setAttribute("data-theme", t); else document.documentElement.removeAttribute("data-theme"); }
try { applyTheme(localStorage.getItem("tt-theme")); } catch { /* storage unavailable */ }
$("#themebtn").addEventListener("click", () => {
  const cur = document.documentElement.getAttribute("data-theme") || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  const next = cur === "dark" ? "light" : "dark"; applyTheme(next);
  try { localStorage.setItem("tt-theme", next); } catch { /* ignore */ }
});

/* ---------- auth + routing ---------- */
function showLogin() { $("#app").hidden = true; $("#login").hidden = false; }
$("#loginform").addEventListener("submit", async (e) => {
  e.preventDefault(); const err = $("#lerr"); err.hidden = true;
  try { await api("/api/login", { json: { username: $("#lu").value, password: $("#lp").value } }); await boot(); }
  catch (ex) { err.textContent = ex.message; err.hidden = false; }
});
$("#logout").addEventListener("click", async () => { await api("/api/logout", { method: "POST" }); location.reload(); });
$("#burger").addEventListener("click", () => $("#side").classList.toggle("open"));

const PAGES = { overview: "ภาพรวม", schedule: "จัดตารางเรียน", manual: "คู่มือการใช้งาน" };
function route() {
  const h = location.hash.slice(1);
  const id = h.startsWith("manual") ? "manual" : (PAGES[h] ? h : "overview");   // "#manual-3" = a section of the manual
  Object.keys(PAGES).forEach((p) => { $("#" + p).hidden = p !== id; });
  $$("#nav a").forEach((a) => (a.dataset.t === id ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  $("#pagetitle").textContent = PAGES[id]; $("#side").classList.remove("open");
  if (id === "overview") loadOverview(); else if (id === "schedule") loadSchedule();
  else if (h.startsWith("manual-")) { const el = document.getElementById(h); if (el) el.scrollIntoView({ behavior: "smooth", block: "start" }); }
  else window.scrollTo(0, 0);
}
window.addEventListener("hashchange", route);

async function boot() {
  try { me = await api("/api/me"); } catch { return showLogin(); }
  $("#login").hidden = true; $("#app").hidden = false;
  $("#whoname").textContent = me.username; $("#avatar").textContent = me.username.slice(0, 1).toUpperCase();
  $("#whorole").textContent = { admin: "ผู้ดูแลระบบ", teacher: "ครู", student: "นักเรียน" }[me.role] || me.role;
  $$(".admin-only").forEach((e) => { e.hidden = me.role !== "admin"; });
  loadRules(); loadLlm();
  route();
}

/* ---------- overview ---------- */
const FIX_LABEL = {
  default_value: "ใช้ค่าเริ่มต้นแทนค่าที่อ่านไม่ได้", missing_column: "ไม่พบคอลัมน์: ใช้ค่าเริ่มต้น", guess_column: "เดาคอลัมน์จากเนื้อหา",
  gen_id: "สร้างรหัสให้แถวที่ไม่มีรหัส", dup_id: "รหัสซ้ำ", bad_slot: "เวลาไม่ว่างที่อ่านไม่ได้ (ข้าม)", no_teacher: "วิชาไม่มีครู (สร้างครูสมมติ)",
  no_group: "วิชาไม่มีกลุ่ม (สร้างกลุ่มสมมติ)", ref_created: "สร้างครู/กลุ่มที่ถูกอ้างถึงแต่ไม่มีในไฟล์", name_to_id: "แปลงชื่อเป็นรหัส",
  derived_table: "สร้างตารางครู/กลุ่มจากรายวิชา", rooms_generated: "สร้างห้องให้พอกับจำนวนคาบ", room_type_remap: "ย้ายไปใช้ห้องประเภทที่มีอยู่",
  capacity_relaxed: "กลุ่มใหญ่กว่าห้อง: ใช้ห้องใหญ่สุด", block_clamped: "ลดคาบติดกันให้พอดีช่วงเวลา", avail_cleared: "ยกเลิกการไม่ว่างทุกคาบ",
  cap_raised: "ปรับเพดานคาบสอนต่อวันของครู", overload: "ครูมีคาบเกินเวลาที่มี (จัดเท่าที่ลงได้)", unknown_sheet: "ชีตที่ไม่รู้จัก", guess_sheet: "เดาชีตเป็นรายวิชา",
  unreadable_file: "อ่านไฟล์ไม่ได้ (ข้าม)", warn: "คำเตือน", fix: "ปรับอัตโนมัติ",
  grid: "อ่านตารางคาบ", rooms_no_capacity: "ห้องไม่มีความจุ/ประเภท (ใช้ได้ทุกวิชา)", register_loaded: "อ่านการลงทะเบียน",
  block_assumed: "ข้อมูลไม่ระบุคาบติดกัน (ใช้บล็อกไม่เกิน 4 คาบ)", teacher_assigned: "เลือกครูให้อัตโนมัติ", teacher_choice: "เลือกครูจากรายชื่อที่สอนได้",
  subject_no_teacher: "วิชาไม่มีครูสอนในข้อมูล (จัดไม่ได้)", subject_no_periods: "วิชาไม่มีจำนวนคาบ (ข้าม)", group_created: "สร้างกลุ่มที่ลงทะเบียนแต่ไม่มีในไฟล์",
  unavail_loaded: "อ่านเวลาไม่ว่าง", plan_loaded: "อ่านแผนการเรียน", weights_loaded: "ใช้น้ำหนักเงื่อนไขจากไฟล์", enroll_ok: "ตรวจการลงทะเบียน", enroll_differs: "นักเรียนเรียนต่างจากแผนกลุ่ม",
};
async function loadOverview() {
  let o; try { o = await api("/api/overview"); } catch { return; }
  if (!o.loaded) {
    ["courses", "teachers", "groups"].forEach((k) => ($("#s_" + k).textContent = "–"));
    $("#progtext").textContent = "ยังไม่มีข้อมูล วางไฟล์ด้านล่างเพื่อเริ่ม"; setProg(0); $("#fixcard").hidden = true; $("#runline").innerHTML = ""; return;
  }
  $("#s_courses").textContent = o.summary.courses; $("#s_teachers").textContent = o.summary.teachers; $("#s_groups").textContent = o.summary.groups;
  const cfg = o.config;
  $("#progtext").textContent = o.has_schedule
    ? `จัดแล้ว ${o.pct}% (${o.placed}/${o.demand} คาบ) · ตาราง ${cfg.days} วัน/สัปดาห์ ${cfg.start}–${cfg.end} น.`
    : `โหลดข้อมูลแล้ว ${o.demand} คาบ · ยังไม่ได้จัดตาราง`;
  setProg(o.pct);
  $("#runline").innerHTML = o.run
    ? `<span class="pill ${o.run.ok ? "ok" : "bad"}">${o.run.ok ? "ผ่านการตรวจสอบ" : "ยังมีข้อขัดแย้ง"}</span><span class="pill ${o.run.conflicts ? "bad" : "ok"}">conflict ${o.run.conflicts}</span>${o.run.unplaced ? `<span class="pill warn">วางไม่ได้ ${o.run.unplaced} บล็อก</span>` : ""}<span class="muted">ใช้เวลา ${o.run.seconds}s</span><a class="btn sm" href="#schedule">ดูตาราง →</a>` : "";
  renderFixes(o.fixes);
}
function setProg(p) { $("#progbar").style.width = p + "%"; $("#progpct").textContent = p ? p + "%" : ""; }
function renderFixes(f) {
  const card = $("#fixcard");
  if (!f || !f.total) { card.hidden = true; return; }
  card.hidden = false; $("#fixcount").textContent = f.total + " รายการ";
  $("#fixlist").innerHTML = f.groups.map((g) => `<div class="fixrow"><span class="n">${g.count}</span><div>${esc(FIX_LABEL[g.kind] || g.kind)}<small>${g.examples.map(esc).join(" · ")}</small></div></div>`).join("");
}

/* upload: one step, then watch the job */
async function sendFiles(files) {
  const fd = new FormData(); [...files].forEach((f) => fd.append("files", f));
  startWatch(api("/api/auto/import", { method: "POST", body: fd }));
}
function startWatch(promise) {
  $("#job").hidden = false; setBar("#jbar", 3); $("#trace").innerHTML = '<li class="muted">กำลังอ่านไฟล์และปรับข้อมูล…</li>';
  promise.then((r) => { renderFixes(r.fixes); $("#s_courses").textContent = r.summary.courses; $("#s_teachers").textContent = r.summary.teachers; $("#s_groups").textContent = r.summary.groups; watchJob(r.job_id, { bar: "#jbar", trace: "#trace", done: () => { toast("จัดตารางเสร็จแล้ว"); location.hash = "#schedule"; } }); })
    .catch((e) => { $("#job").hidden = true; toast(e.message, 7000); });
}
$("#files").addEventListener("change", (e) => { if (e.target.files.length) sendFiles(e.target.files); e.target.value = ""; });
const drop = $("#drop");
["dragover", "dragenter"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => { if (e.dataTransfer.files.length) sendFiles(e.dataTransfer.files); });
$$("[data-sample]").forEach((b) => b.addEventListener("click", () => startWatch(api("/api/auto/sample/" + b.dataset.sample))));

/* ---------- job polling (shared by overview + advanced) ---------- */
const STEP = { plan: "วางแผน", act: "ลงมือ", check: "ตรวจ" };
function setBar(sel_, pct) { $(sel_).style.width = pct + "%"; }
function renderTrace(sel_, t) {
  const el = $(sel_);
  el.innerHTML = t.length ? t.map((x) => `<li><span class="k">${STEP[x.step] || x.step}</span> ${esc(x.text)} <span class="muted mono">${x.t}s</span></li>`).join("") : '<li class="muted">รอเริ่ม…</li>';
  el.scrollTop = el.scrollHeight;
}
function watchJob(id, ui) {
  curJob = id; $("#cancel").disabled = false; $("#go").disabled = true;
  (async function tick() {
    try {
      const j = await api("/api/jobs/" + id);
      renderTrace(ui.trace, j.trace);
      setBar(ui.bar, j.status === "running" ? Math.min(95, 100 * j.elapsed / (j.method === "compare" ? j.limit * 2 : j.limit * 1.1)) : 100);
      if (j.status === "running") { pollTimer = setTimeout(tick, 800); return; }
      $("#go").disabled = false; $("#cancel").disabled = true;
      if (j.status === "error") toast("เกิดข้อผิดพลาด: " + j.error, 8000);
      else if (j.status === "cancelled" && !j.run_id) toast("ยกเลิกแล้ว");
      else if (ui.done) ui.done();
    } catch (e) { $("#go").disabled = false; $("#cancel").disabled = true; }
  })();
}

/* ---------- schedule page ---------- */
function cellLines(c, vw) {
  const a = vw === "group" ? c.teacher : c.group, b = vw === "room" ? c.teacher : c.room;
  return `<span class="sm">${esc(c.code)}</span><span class="nm">${esc(c.subject)}</span><span class="sm">${esc(a)}</span><span class="sm">${esc(b)}</span>`;
}
function renderGrid(g, target, vw, editable = false) {
  const brk = new Set(g.breaks || []);
  const una = new Set((g.unavailable || []).map((x) => x.join(",")));
  let h =`<table class="tt"><colgroup><col style="width:78px"><col style="width:56px">${g.periods.map((_, i) => `<col${brk.has(i) ? ' style="width:46px"' : ""}>`).join("")}</colgroup>`;
  h += `<tr><th class="day">วัน/คาบ<br>เรียน</th><th class="pre">ก่อน<br>คาบ<br>แรก</th>${g.periods.map((_, i) => { const [a, b] = g.times[i].split("-"); return `<th>- ${i + 1} -<br>${a}-<br>${b}</th>`; }).join("")}</tr>`;
  g.days.forEach((dn, d) => {
    h += `<tr><th class="day">วัน${esc(dn)}</th><td></td>`;
    let p = 0;
    while (p < g.periods.length) {
      const c = g.cells[d][p];
      if (brk.has(p)) { h += `<td class="brk">พัก</td>`; p++; continue; }
      if (c) {
        h += `<td class="cls" colspan="${c.length}" data-course="${esc(c.course_id)}" data-index="${c.index}" data-d="${d}" data-p="${p}"${editable ? ' draggable="true"' : ""}>${cellLines(c, vw)}</td>`;
        p += c.length;
      } else { const u = una.has(d + "," + p); h += `<td class="${u ? "na" : ""}" data-d="${d}" data-p="${p}">${u ? "ไม่ว่าง" : ""}</td>`; p++; }
    }
    h += "</tr>";
  });
  target.innerHTML = h + "</table>";
  if (editable && !target._wired) { wireEditing(target); target._wired = true; }
}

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
    clearSel(root); await loadSchedule();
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
  try { await api("/api/edit/undo", { method: "POST" }); editMsg("ย้อนกลับแล้ว", "good"); await loadSchedule(); } catch (e) { editMsg(e.message, "bad"); }
});

async function loadEntities() {
  const list = await api(`/api/entities?view=${view}`);
  $("#ent").innerHTML = list.map((e) => `<option value="${esc(e.id)}">${esc(e.name)}</option>`).join("");
  entId = list.length ? (list.find((e) => e.id === entId) ? entId : list[0].id) : ""; $("#ent").value = entId;
}
async function loadGrid() {
  const g = await api(`/api/timetable?view=${view}&id=${encodeURIComponent(entId)}`);
  const name = ($("#ent").selectedOptions[0] || {}).textContent || "";
  $("#gridhead").textContent = `ตารางสอน ${{ group: "กลุ่มเรียน", teacher: "ครู", room: "ห้อง" }[view]}: ${name}`;
  renderGrid(g, $("#grid"), view, me.role === "admin");
  $("#xpdf").href = `/api/export/pdf?view=${view}&id=${encodeURIComponent(entId)}`;
  $("#xpdfall").href = `/api/export/pdf?view=${view}`;
}
async function loadSchedule() {
  let rep;
  try { rep = await api("/api/report"); } catch { $("#noschedule").hidden = false; $("#schedbody").hidden = true; return; }
  try { $("#xofficial").hidden = !(await api("/api/status")).official; } catch { /* ignore */ }
  $("#noschedule").hidden = true; $("#schedbody").hidden = false;
  const m = rep.metrics, v = rep.verification;
  $("#vstats").innerHTML = [
    [v.conflicts, "conflict", v.conflicts ? "bad" : "ok"], [`${m.placed_periods}/${m.demand_periods}`, "คาบที่วางได้", m.placed_periods < m.demand_periods ? "bad" : "ok"],
    [m.room_utilization_pct + "%", "อัตราใช้ห้อง"], [m.idle_periods, "คาบว่างของกลุ่มรวม"],
    [`${m.late_group_days}/${m.group_days}`, m.late_forced_min ? `วันเรียนที่เลิกดึก (เลี่ยงไม่ได้ ≥ ${m.late_forced_min})` : "วันเรียนที่เลิกดึก (หลัง 16:00)"], [m.avg_teacher_per_day, "คาบ/วัน ครูเฉลี่ย"], [rep.run.seconds + "s", "เวลาคำนวณ"],
  ].map(([b, k, c]) => `<div class="stat"><b ${c ? `class="pill ${c}" style="font-size:20px;padding:0 8px"` : ""}>${esc(b)}</b><small>${k}</small></div>`).join("");
  $("#checks").innerHTML = v.checks.map((c) => `<div class="check"><span class="pill ${c.ok ? "ok" : "bad"}">${c.ok ? "ผ่าน" : c.count}</span><span>${esc(c.label)}</span></div>` +
    (c.ok ? "" : `<details open><summary>รายละเอียด</summary>${c.details.slice(0, 8).map((d) => `<div>${esc(d)}</div>`).join("")}</details>`)).join("");
  $("#unplaced").innerHTML = rep.unplaced.length ? `<h3 class="sub" style="margin-top:12px">วางไม่ได้ ${rep.unplaced.length} บล็อก (พร้อมสาเหตุ)</h3>` +
    rep.unplaced.slice(0, 20).map((u) => `<div class="msg w"><b>${esc(u.subject)}</b> · ${esc(u.group)} · ${esc(u.teacher)} · ${u.length} คาบ<small>${esc(u.reasons.join(" / "))}</small></div>`).join("") : "";
  $("#roomutil").innerHTML = m.rooms.slice(0, 12).map((r) => `<div class="hbar"><span>${esc(r.name)}</span><div class="bar"><i style="width:${r.pct}%"></i></div><span class="mono">${r.pct}%</span></div>`).join("")
    + (m.rooms.length > 12 ? `<p class="note">แสดง 12 ห้องที่ใช้มากที่สุดจาก ${m.rooms.length}</p>` : "");
  $("#teachload").innerHTML = `<table><tr><th>ครู</th><th>คาบ/สัปดาห์</th><th>วันที่สอน</th><th>คาบ/วัน</th></tr>` +
    m.teachers.slice(0, 200).map((t) => `<tr><td>${esc(t.name)}</td><td class="mono">${t.periods}</td><td class="mono">${t.days}</td><td class="mono">${t.avg_per_day}</td></tr>`).join("") + "</table>";
  renderCompare(rep.comparison);
  await loadEntities(); await loadGrid(); doSearch();
}
$$("#vm button").forEach((b) => b.addEventListener("click", async () => {
  view = b.dataset.v; $$("#vm button").forEach((x) => x.setAttribute("aria-pressed", x === b ? "true" : "false")); entId = ""; await loadEntities(); await loadGrid();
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
$("#ai_explain").addEventListener("click", async () => {
  const o = $("#ai_explain_out"); o.textContent = "กำลังเขียนคำอธิบาย…";
  try { const r = await api("/api/assistant/explain"); o.textContent = r.text + `\n(โหมด: ${r.mode})`; } catch (e) { o.textContent = e.message; }
});
async function studentLookup() {
  const id = $("#sid").value.trim(); if (!id) return;
  try {
    const r = await api("/api/student/" + encodeURIComponent(id));
    $("#sres").innerHTML = `<h3 class="sub">${esc(r.student.name)} · กลุ่ม ${esc(r.group)}</h3><div class="tablewrap" id="sgrid"></div>`;
    renderGrid(r.grid, $("#sgrid"), "group");
  } catch (e) { $("#sres").innerHTML = `<div class="msg">${esc(e.message)}</div>`; }
}
$("#sgo").addEventListener("click", studentLookup);
$("#sid").addEventListener("keydown", (e) => e.key === "Enter" && studentLookup());

/* ---------- advanced: rerun, rules, assistant, compare ---------- */
$("#go").addEventListener("click", async () => {
  try {
    const r = await api("/api/generate", { json: { method: $("#alg").value, seed: +$("#seed").value, time_limit: $("#tl").value ? +$("#tl").value : null, quality: $("#quality").value, deterministic: $("#det").checked } });
    renderTrace("#trace2", []); watchJob(r.job_id, { bar: "#jbar2", trace: "#trace2", done: () => { toast("จัดตารางเสร็จแล้ว"); loadSchedule(); } });
  } catch (e) { toast(e.message); }
});
$("#cancel").addEventListener("click", async () => { if (curJob) { try { await api(`/api/jobs/${curJob}/cancel`, { method: "POST" }); toast("กำลังยกเลิก…"); } catch (e) { toast(e.message); } } });
function renderCompare(list) {
  const NAME = { greedy: "Greedy (baseline)", ga: "Genetic Algorithm", cpsat: "CP-SAT" };
  $("#compare").innerHTML = list && list.length > 1 ? `<table><tr><th>วิธี</th><th>วางได้</th><th>Conflict</th><th>โทษ soft</th><th>เวลา</th></tr>` +
    list.map((c) => `<tr><td>${NAME[c.method] || c.method}</td><td class="mono">${c.placed}/${c.demand}</td><td><span class="pill ${c.conflicts ? "bad" : "ok"}">${c.conflicts}</span></td><td class="mono">${c.soft}</td><td class="mono">${c.seconds}s</td></tr>`).join("") + "</table>"
    : '<p class="note" style="margin:0">รันแบบ “เทียบทุกวิธี” เพื่อดูตารางนี้</p>';
}
async function loadRules() {
  try {
    const r = await api("/api/rules");
    $("#hardlist").innerHTML = r.hard.map((h) => `<li><span class="pill bad">${h.id}</span><span class="grow">${esc(h.text)}</span></li>`).join("");
    $("#softlist").innerHTML = r.soft.map((s) => `<li><span class="pill warn">${s.id}</span><span class="grow">${esc(s.text)}
      <input type="range" min="0" max="20" value="${s.weight}" data-k="${s.key}" aria-label="น้ำหนัก ${esc(s.text)}" ${me.role !== "admin" ? "disabled" : ""}></span><span class="mono" id="w_${s.key}">${s.weight}</span></li>`).join("");
    $$("#softlist input").forEach((i) => i.addEventListener("input", () => { $("#w_" + i.dataset.k).textContent = i.value; }));
  } catch { /* ignore */ }
}
$("#saverules").addEventListener("click", async () => {
  const body = {}; $$("#softlist input").forEach((i) => (body[i.dataset.k] = +i.value));
  try { await api("/api/rules", { method: "PUT", json: body }); toast("บันทึกน้ำหนักแล้ว มีผลกับการจัดตารางรอบถัดไป"); } catch (e) { toast(e.message); }
});
async function loadLlm() { try { const s = await api("/api/assistant/status"); $("#llmmode").textContent = s.llm ? "LLM + rule-based" : "rule-based (ไม่มี API key)"; } catch { /* ignore */ } }
$("#ai_go").addEventListener("click", async () => {
  const out = $("#ai_out"); out.innerHTML = '<span class="muted">กำลังแปล…</span>';
  try {
    const r = await api("/api/assistant/propose", { json: { text: $("#ai_text").value } });
    window._aiActions = r.actions;
    out.innerHTML = `<p class="note" style="margin:0 0 6px">โหมด: ${esc(r.mode)} · ตรวจกับข้อมูลจริงแล้ว ยังไม่ได้ใช้จนกว่าจะกดยืนยัน</p>` +
      r.actions.map((a, i) => `<label style="display:flex;gap:8px;align-items:center;color:var(--fg);font-size:13px"><input type="checkbox" data-i="${i}" checked> ${esc(a.text)}</label>`).join("") +
      r.rejected.map((x) => `<div class="msg w">${esc(x.error)}</div>`).join("") +
      (r.actions.length ? '<button class="btn primary sm" id="ai_apply" style="margin-top:8px">ใช้เงื่อนไขที่เลือก</button>' : "");
    const b = $("#ai_apply");
    if (b) b.addEventListener("click", async () => {
      const chosen = $$("#ai_out input[type=checkbox]").filter((c) => c.checked).map((c) => window._aiActions[+c.dataset.i]);
      try { const a = await api("/api/assistant/apply", { json: { actions: chosen } }); out.innerHTML = `<div class="msg g">${esc(a.applied.join(" · ") || "ไม่มีรายการที่ใช้ได้")}<small>${esc(a.note)}</small></div>`; loadRules(); }
      catch (e) { toast(e.message); }
    });
  } catch (e) { out.innerHTML = `<div class="msg">${esc(e.message)}</div>`; }
});

boot();
