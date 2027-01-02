"use strict";
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
let me = null, who = null, view = "group", entId = "", curJob = null, pollTimer = null, sel = null;

/* A message that says something is in the way also carries the button that deals with it. */
const TOAST_FIX = [[/ปัญหาร้ายแรง/, "ไปแก้ไฟล์", "check"], [/ยังไม่มีตาราง/, "จัดตาราง", "generate"], [/ยังไม่มีข้อมูล/, "อัปโหลดไฟล์", "upload"]];
function toast(msg, ms = 3800) {
  const t = $("#toast"); t.textContent = msg; t.hidden = false;
  const fix = me && me.role === "admin" && TOAST_FIX.find(([re]) => re.test(msg));
  if (fix) { const b = document.createElement("button"); b.type = "button"; b.textContent = fix[1]; b.addEventListener("click", () => { t.hidden = true; openView(fix[2]); }); t.append(b); ms = Math.max(ms, 7000); }
  clearTimeout(toast._t); toast._t = setTimeout(() => (t.hidden = true), ms);
}
/* the details of something that was clicked: beside the page on a wide screen, over its lower half on a phone */
let sideFrom = null;
function sideOpen(title, html) {
  const s = $("#sidep"), fresh = s.hidden; if (fresh) sideFrom = document.activeElement;
  if (!$("#lc").hidden) lcClose();
  $("#sp_title").textContent = title; $("#sp_body").innerHTML = html; s.hidden = false; s.scrollTop = 0; document.body.classList.add("sidep");
  $("#sp_title").focus({ preventScroll: true });
}
function sideClose(back) {
  if ($("#sidep").hidden) return;
  $("#sidep").hidden = true; document.body.classList.remove("sidep"); $$(".sel").forEach((e) => e.classList.remove("sel"));
  if (back && sideFrom && sideFrom.isConnected) sideFrom.focus({ preventScroll: true });
}
$("#sp_close").addEventListener("click", () => sideClose(true));
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !document.querySelector("dialog[open]")) sideClose(true); });
/* The college this tab works on. It is kept per tab (sessionStorage) and sent with every request, because the session cookie is shared by
   all the tabs: without it a second tab that opened another college would redirect this tab's "apply" and "generate" to that college. */
function collegeId() { try { return sessionStorage.getItem("tt_college") || ""; } catch { return ""; } }
function setCollege(id) { try { if (id) { sessionStorage.setItem("tt_college", String(id)); localStorage.setItem("tt_last_college", String(id)); } else sessionStorage.removeItem("tt_college"); } catch { /* no storage: the cookie is used */ } fixExportLinks(); }
function fixExportLinks() {   // a link is not an api() call, so it carries the college in the address
  const id = collegeId();
  $$('a[href^="/api/export"]').forEach((a) => { const u = new URL(a.getAttribute("href"), location.origin); u.searchParams.delete("college"); if (id) u.searchParams.set("college", id); a.setAttribute("href", u.pathname + u.search); });
}
const UNBOUND_OK = /^\/api\/(privacy|me\/data|me\/delete-request|login|logout|loginhint|me|colleges|rules|template|guide|admin|signup)/;   // calls that are not about one college's data
function forgetCollege() { setCollege(""); try { document.cookie = "tt_college=; Path=/; Max-Age=0"; } catch { /* ignore */ } }
async function api(path, opts = {}) {
  const o = { credentials: "same-origin", ...opts };
  if (o.json !== undefined) { o.method = o.method || "POST"; o.headers = { "Content-Type": "application/json" }; o.body = JSON.stringify(o.json); delete o.json; }
  // `college` = work on this existing college (replace its data); `newName` = a new college with this name. Neither: the college this tab has open.
  const cid = o.college !== undefined ? String(o.college) : collegeId(), nn = o.newName;
  delete o.college; delete o.newName;
  if (!cid && !nn && !UNBOUND_OK.test(path)) throw new Error("ยังไม่ได้เลือกวิทยาลัย โปรดเลือกวิทยาลัยที่เมนู ข้อมูล ก่อน");
  if (nn) o.headers = { ...(o.headers || {}), "X-College-New": encodeURIComponent(nn) };
  else if (cid) o.headers = { ...(o.headers || {}), "X-College": cid };
  let r; try { r = await fetch(path, o); } catch (e) { throw Object.assign(new Error("เชื่อมต่อเซิร์ฟเวอร์ไม่ได้ ตรวจอินเทอร์เน็ตแล้วลองใหม่"), { lost: true }); }
  const made = r.headers.get("x-college");   // the server says which college answered: an upload that created one switches this tab to it (a plain read never binds a tab)
  if (made && /^\/api\/(auto\/|import|sample)/.test(path)) setCollege(made);
  if (r.status === 401 && path !== "/api/login") { showLogin(); throw new Error("กรุณาเข้าสู่ระบบ"); }
  if (r.status === 403 && r.headers.get("x-error-code") === "must_change_password") { openPwDlg(true); }
  let data = null; try { data = await r.json(); } catch (e) {   // no body, or the line was cut in the middle of one
    if (r.ok && /json/.test(r.headers.get("content-type") || "")) throw Object.assign(new Error("การเชื่อมต่อขาดกลางคัน"), { lost: true });
  }
  if (data && data.code === "college_forbidden") { forgetCollege(); toast(data.detail, 6000); location.hash = "#colleges"; setTimeout(() => location.reload(), 1500); }   // no right to that college: choose again
  if (data && data.code === "college_gone") { forgetCollege(); location.hash = "#colleges"; setTimeout(() => location.reload(), 1200); }   // deleted from another tab or machine
  if (!r.ok) throw Object.assign(new Error((data && data.detail) || `เกิดข้อผิดพลาด (${r.status})`), { lost: r.status === 502 || r.status === 504 });
  return data;
}
/* While a timetable is being made the work goes on in the server, so a lost connection only means "ask again", never "the job is gone". */
const LOST_WAIT = 3000, LOST_TEXT = "การเชื่อมต่อขาดหาย กำลังลองใหม่ (เซิร์ฟเวอร์ยังจัดตารางต่ออยู่)";

/* ---------- theme (a per-viewer convenience; works without storage) ---------- */
function applyTheme(t) { if (t) document.documentElement.setAttribute("data-theme", t); else document.documentElement.removeAttribute("data-theme"); }
try { applyTheme(localStorage.getItem("tt-theme")); } catch { /* storage unavailable */ }
function toggleTheme() {
  const cur = document.documentElement.getAttribute("data-theme") || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  const next = cur === "dark" ? "light" : "dark"; applyTheme(next);
  try { localStorage.setItem("tt-theme", next); } catch { /* ignore */ }
}
$("#themebtn").addEventListener("click", toggleTheme);
$("#themebtn2").addEventListener("click", toggleTheme);

/* ---------- login ---------- */
function paintArt() {
  const g = $("#artgrid"); if (!g) return;
  if (g.dataset.live) { startArt(); return; }
  const mobile = matchMedia("(max-width:1000px)").matches, cols = 12, rows = mobile ? 4 : 6;
  g.style.setProperty("--cols", cols); g.dataset.live = "1";
  g.innerHTML = Array.from({ length: cols * rows }, (_, i) => (i % cols === 5 ? '<i class="brk"></i>' : "<i></i>")).join("");
  startArt();
}
/* The login picture plays the solver at work: blocks drop into the grid one by one, a clash flashes red and is fixed
   at once, the counter climbs, then the finished timetable ripples away and starts over. Pure decoration. */
let artTimer = null;
function startArt() {
  clearInterval(artTimer);
  const cells = [...$("#artgrid").children].filter((c) => !c.classList.contains("brk")), n = cells.length, tick = $("#artcount");
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const clear = () => cells.forEach((c) => { c.className = ""; c.style.removeProperty("--c"); });
  let order = [], k = 0, hold = 0;
  const reshuffle = () => { order = cells.map((_, i) => i).sort(() => Math.random() - 0.5); k = 0; };
  reshuffle(); clear();
  if (reduce) { cells.forEach((c, i) => { c.className = "on"; c.style.setProperty("--c", `var(--a${i % 8})`); }); if (tick) tick.textContent = `วางครบ ${n}/${n} คาบ · ชนกัน 0`; return; }
  artTimer = setInterval(() => {
    if ($("#login").hidden) { clearInterval(artTimer); return; }
    if (k >= n) {
      if (++hold === 1) cells.forEach((c, i) => { c.style.animationDelay = `${(i % 12) * 55}ms`; c.classList.add("wave"); });
      if (hold > 22) { hold = 0; clear(); reshuffle(); }
      return;
    }
    const batch = 1 + (Math.random() < 0.35 ? 1 : 0);
    for (let b = 0; b < batch && k < n; b++, k++) {
      const c = cells[order[k]];
      if (Math.random() < 0.09) { c.classList.add("clash"); setTimeout(() => { c.classList.remove("clash"); c.style.setProperty("--c", `var(--a${Math.floor(Math.random() * 8)})`); c.classList.add("on"); }, 380); }
      else { c.style.setProperty("--c", `var(--a${Math.floor(Math.random() * 8)})`); c.classList.add("on"); }
    }
    if (tick) tick.textContent = `วางแล้ว ${Math.min(k, n)}/${n} คาบ · ชนกัน 0`;
  }, 85);
}
const ROLE_TH = { admin: "ผู้ดูแล", teacher: "ครู", student: "นักเรียน" };
async function showLogin() {
  $("#app").hidden = true; $("#login").hidden = false; paintArt();
  // test accounts are listed only while the published default passwords are still in use (a laptop demo)
  let acc = {}; try { acc = (await api("/api/loginhint")).accounts || {}; } catch { /* show nothing */ }
  const dl = $("#accounts"), rows = Object.entries(acc);
  dl.innerHTML = rows.map(([r, p]) => `<dt>${ROLE_TH[r] || esc(r)}</dt><dd>${esc(r)} / ${esc(p)}</dd>`).join("");
  dl.hidden = !rows.length;
  try { const si = await api("/api/signup/info"); sgInfo = si; $("#signuplink").hidden = !si.open; } catch { $("#signuplink").hidden = true; }
}
let sgInfo = { open: false };
/* the college a person belongs to: type to search the national list of vocational colleges; a name that is not in it can still be typed */
let THC = null;
const flatTh = (s) => String(s || "").toLowerCase().replace(/\s+/g, "");
async function loadThColleges() {
  if (THC) return THC;
  try { const d = await (await fetch("/static/colleges_th.json")).json(); THC = d.items.map(([name, province, kind, district]) => ({ name, province, kind, district, fname: flatTh(name), fall: flatTh(name + province + district) })); }
  catch { THC = []; }
  return THC;
}
function thMatches(q) {
  const k = flatTh(q); if (!k || !THC) return [];
  const hit = [];
  for (const c of THC) { if (!c.fall.includes(k)) continue; hit.push([c.fname.startsWith(k) ? 0 : c.fname.includes(k) ? 1 : 2, c]); }
  return hit.sort((a, b) => a[0] - b[0] || a[1].name.localeCompare(b[1].name, "th")).map((x) => x[1]);
}
let affItems = [], affActive = -1;
function affClose() { $("#sg_afflist").hidden = true; $("#sg_aff").setAttribute("aria-expanded", "false"); $("#sg_aff").removeAttribute("aria-activedescendant"); affActive = -1; }
function affPaint() {
  const box = $("#sg_afflist"), q = $("#sg_aff").value.trim(); if (!q) return affClose();
  const all = thMatches(q); affItems = all.slice(0, 40);
  box.innerHTML = affItems.length
    ? affItems.map((c, i) => `<li role="option" id="aff${i}" data-i="${i}"><span>${esc(c.name)}</span><small>${esc([c.province, c.kind === "เอกชน" ? "เอกชน" : ""].filter(Boolean).join(" · "))}</small></li>`).join("") + (all.length > 40 ? `<li class="more" aria-disabled="true">พบ ${all.length} แห่ง แสดง 40 แห่งแรก พิมพ์เพิ่มเพื่อกรอง</li>` : "")
    : '<li class="none" aria-disabled="true">ไม่พบในรายชื่อ ใช้ชื่อที่พิมพ์ไว้ได้เลย</li>';
  box.hidden = false; $("#sg_aff").setAttribute("aria-expanded", "true"); affActive = -1;
}
function affSelect(i) { const c = affItems[i]; if (!c) return; $("#sg_aff").value = c.name; affClose(); }
function affMove(d) {
  if ($("#sg_afflist").hidden) affPaint(); if (!affItems.length) return;
  affActive = (affActive + d + affItems.length) % affItems.length;
  $$("#sg_afflist li[role=option]").forEach((li, i) => li.setAttribute("aria-selected", i === affActive ? "true" : "false"));
  const li = $("#aff" + affActive); $("#sg_aff").setAttribute("aria-activedescendant", "aff" + affActive); if (li) li.scrollIntoView({ block: "nearest" });
}
$("#sg_aff").addEventListener("input", affPaint);
$("#sg_aff").addEventListener("focus", () => { if ($("#sg_aff").value.trim()) affPaint(); });
$("#sg_aff").addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown") { e.preventDefault(); affMove(1); }
  else if (e.key === "ArrowUp") { e.preventDefault(); affMove(-1); }
  else if (e.key === "Enter" && affActive >= 0 && !$("#sg_afflist").hidden) { e.preventDefault(); affSelect(affActive); }
  else if (e.key === "Escape" && !$("#sg_afflist").hidden) { e.preventDefault(); e.stopPropagation(); affClose(); }
});
$("#sg_afflist").addEventListener("mousedown", (e) => { const li = e.target.closest("li[data-i]"); if (li) { e.preventDefault(); affSelect(+li.dataset.i); } });
$("#sg_aff").addEventListener("blur", () => setTimeout(affClose, 120));
function sgRoleSync() { const st = $("#sg_role").value === "student"; $("#sg_reflabel").textContent = st ? "รหัสนักศึกษา" : "เลขประจำตัวครู (ถ้ามี)"; }
$("#sg_role").addEventListener("change", sgRoleSync);
$("#signupbtn").addEventListener("click", () => {
  ["#sg_disp", "#sg_ref", "#sg_name", "#sg_pw", "#sg_pw2"].forEach((x) => ($(x).value = ""));
  $("#sg_role").value = "student"; sgRoleSync();
  $("#sg_aff").value = ""; affClose(); loadThColleges();
  $("#sg_err").hidden = true; $("#sg_done").hidden = true; $("#sg_fields").hidden = false; $("#sg_save").hidden = false; $("#sg_cancel").textContent = "ปิด";
  $("#sgdlg").showModal(); $("#sg_disp").focus();
});
async function openPrivacy(e) {
  e.preventDefault();
  try { const r = await api("/api/privacy"); $("#priv_body").innerHTML = r.sections.map((x) => `<h4>${esc(x.title)}</h4><p>${esc(x.text)}</p>`).join(""); } catch (er) { $("#priv_body").textContent = er.message; }
  $("#privdlg").showModal();
}
$$("[data-privacy]").forEach((b) => b.addEventListener("click", openPrivacy));
$("#pw_delreq").addEventListener("click", async () => {
  if (!confirm("ส่งคำขอให้ผู้ดูแลลบบัญชีนี้ใช่ไหม?")) return;
  try { const r = await api("/api/me/delete-request", { method: "POST" }); toast(r.message, 6000); $("#pwdlg").close(); } catch (e) { toast(e.message, 6000); }
});
$("#sg_cancel").addEventListener("click", () => $("#sgdlg").close());
$("#sg_save").addEventListener("click", async () => {
  const fail = (t) => { $("#sg_err").textContent = t; $("#sg_err").hidden = false; };
  $("#sg_err").hidden = true;
  if ($("#sg_pw").value !== $("#sg_pw2").value) return fail("รหัสผ่านที่พิมพ์สองครั้งไม่ตรงกัน");
  $("#sg_save").disabled = true;
  try {
    const r = await api("/api/signup", { json: { role: $("#sg_role").value, display_name: $("#sg_disp").value, ref_id: $("#sg_ref").value, affiliation: $("#sg_aff").value, username: $("#sg_name").value, password: $("#sg_pw").value, consent: $("#sg_consent").checked } });
    $("#sg_fields").hidden = true; $("#sg_save").hidden = true; $("#sg_done").textContent = r.message + " (ชื่อผู้ใช้ของคุณคือ " + r.username + ")"; $("#sg_done").hidden = false; $("#sg_cancel").textContent = "ตกลง";
  } catch (e) { fail(e.message); } finally { $("#sg_save").disabled = false; }
});
$("#loginform").addEventListener("submit", async (e) => {
  e.preventDefault(); const err = $("#lerr"); err.hidden = true;
  try { await api("/api/login", { json: { username: $("#lu").value, password: $("#lp").value } }); await boot(); }
  catch (ex) { err.textContent = ex.message; err.hidden = false; }
});
$("#logout").addEventListener("click", async () => { await api("/api/logout", { method: "POST" }); forgetCollege(); location.reload(); });
const closeSide = () => { document.body.classList.remove("sideopen"); $("#burger").setAttribute("aria-expanded", "false"); };
$("#burger").addEventListener("click", () => { const o = document.body.classList.toggle("sideopen"); $("#burger").setAttribute("aria-expanded", String(o)); });
$("#sidebackdrop").addEventListener("click", closeSide);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeSide(); });

/* ---------- routing ---------- */
const PAGES = { home: "หน้าแรก", overview: "นำเข้าข้อมูล", insights: "แดชบอร์ด", manage: "จัดการข้อมูล", colleges: "วิทยาลัย", schedule: "จัดตารางเรียน", manual: "คู่มือการใช้งาน", admin: "ผู้ดูแลระบบ" };
function route() {
  if (!me) return;   // nobody is logged in yet: boot() routes when it knows who it is
  const h = location.hash.slice(1); if (VIEW_STEP[h]) hashView = h;
  const step = h !== "upload" && VIEW_STEP[h] || 0;   // "#report", "#conditions" ...: the sections of the timetable page have an address of their own
  if (step && step < 5 && !(me && me.role === "admin")) { location.hash = "#timetable"; return; }
  const id = h.startsWith("manual") ? "manual" : step ? "schedule" : (PAGES[h] ? h : "overview");   // "#manual-3" = a section of the manual
  if (step && collegeId()) {
    if (h === "conditions" || h === "generate") wantSview = h === "generate" ? "gen" : "cond";
    if (document.body.dataset.page === "schedule" && !schedBusy) {   // back / forward inside the page: nothing to read again
      if (h !== currentView() && !stepLocked(step)) { applyStep(step); if (h === "find" || h === "report") goTab(h); }
      paintMenu(); return;
    }
    pendingStep = step; pendingTab = h === "find" || h === "report" ? h : "";
  }
  sideClose();
  if ((id === "schedule" || id === "insights") && !collegeId()) { location.hash = "#colleges"; return; }   // nothing to show until a college is opened
  if ((id === "admin" || id === "overview" || id === "manage") && !(me && me.role === "admin")) { location.hash = "#home"; return; }   // the upload and admin pages belong to the administrator
  if (id !== "schedule") ttFull(false);
  Object.keys(PAGES).forEach((p) => { $("#" + p).hidden = p !== id; });
  $$("#nav a").forEach((a) => (a.dataset.t === id ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  document.body.dataset.page = id; $("#pagetitle").textContent = PAGES[id]; $("#nav").classList.remove("open"); $("#burger").setAttribute("aria-expanded", "false");
  document.title = PAGES[id] + " · ตารางสอนอัตโนมัติ";
  $("#stepper").style.display = ["manual", "admin", "manage", "insights", "home", "colleges"].includes(id) ? "none" : "";
  closeSide(); admStop(); if (id === "admin") admOpen();
  if (me && me.role === "admin") syncStepLocks();   // the six steps belong to the working pages, not the manual
  paintMenu();
  if (id === "manage") loadManage();
  if (id === "insights") loadInsights();
  if (id === "home") loadHome();
  else if (id !== "overview" && id !== "colleges" && id !== "schedule" && collegeId()) loadOverview();   // the college card in the menu is filled on every page (the schedule page refreshes it itself)
  if (id === "overview" || id === "colleges") loadOverview(); else if (id === "schedule") loadSchedule();
  else if (h.startsWith("manual-")) { const el = document.getElementById(h); if (el) el.scrollIntoView({ behavior: "smooth", block: "start" }); }
  else window.scrollTo(0, 0);
}
window.addEventListener("hashchange", route);

function adoptCookie() {   // a new tab of the same browser continues with the college that browser worked on last
  if (collegeId()) return;
  const m = document.cookie.match(/(?:^|; )tt_college=(\d+)/); if (m) setCollege(m[1]);
}
const ROLE_FULL = { admin: "ผู้ดูแลระบบ", teacher: "ครู", student: "นักเรียน" };
const shownName = () => (me.role === "admin" && !me.can_change_password && me.username === "admin" ? "RETC" : who ? who.name : me.username);   // the built-in administrator is shown as the system's name; a teacher / student who picked a name is shown as that person
function paintWho() {
  if (!me) return;
  const n = shownName();
  $("#whoname").textContent = n; $("#avatar").textContent = n.slice(0, 1).toUpperCase();
  $("#whorole").textContent = who ? (who.kind === "teacher" ? "ครู" : who.kind === "student" ? "นักเรียน · " + (who.note || "") : "นักเรียน") : ROLE_FULL[me.role] || me.role;
  $("#whobtn").disabled = !who;
  const tt = $('#menu a[data-v="timetable"] .ml'); if (tt) tt.textContent = me.role === "admin" ? "ตารางทั้งหมด" : who ? "ตารางของฉัน" : "ตารางสอน";
  nameMenu();
}
async function loadWho() {   // the name this login picked in the college that is open (teacher / student accounts only)
  who = null;
  if (me && me.role !== "admin" && collegeId()) { try { const r = await api("/api/identity"); who = r.chosen || null; } catch { /* nothing open */ } }
  paintWho();
}
async function boot() {
  try { me = await api("/api/me"); } catch { return showLogin(); }
  if (me.maintenance) {   // the administrator closed the system for a while: say it on the login page
    try { await api("/api/logout", { method: "POST" }); } catch { /* ignore */ }
    await showLogin(); const er = $("#lerr"); er.textContent = me.maintenance; er.hidden = false; return;
  }
  $("#login").hidden = true; $("#app").hidden = false;
  paintWho();
  $$(".admin-only").forEach((e) => { if (me.role !== "admin" || !/^sec-/.test(e.id)) e.hidden = me.role !== "admin"; });   // (which section of the timetable page shows is the page's own business: showing them all here put two pages under each other after a refresh)
  $("#chgpw").hidden = !me.can_change_password;
  paintPending(me.pending_signups || 0);
  if (me.must_change) openPwDlg(true);
  $("#gatebar").hidden = !(me.role === "admin" && window._gate && window._gate.stop);   // the red bar only exists while the data is stopped
  if (me.insecure && me.insecure.length && !sessionStorage.getItem("tt_warn_off")) {
    const w = $("#warnbar"); w.textContent = "";
    const msg = document.createElement("span"); msg.textContent = "ยังใช้รหัสผ่านเริ่มต้น ตั้งค่าใหม่ก่อนเปิดให้คนอื่นใช้ (ดู DEPLOY.md)";
    const x = document.createElement("button"); x.type = "button"; x.className = "warnx"; x.textContent = "ปิด"; x.setAttribute("aria-label", "ปิดข้อความเตือนนี้ในแท็บนี้");
    x.onclick = () => { w.hidden = true; try { sessionStorage.setItem("tt_warn_off", "1"); } catch (e) {} };
    w.append(msg, x); w.title = "ยังเป็นค่าเริ่มต้น: " + me.insecure.join(", "); w.hidden = false;
  }
  adoptCookie();
  await loadWho();
  loadRules(); if (collegeId()) { loadLlm(); loadConditions(); }
  route();
  await landing();
  paintSideEmpty();
  loadGuide();
}
/* the side card when no college is open: say "no college chosen" (not "no data") whenever the system already holds one, and offer the way back in */
const SIDE_NONE = "ยังไม่ได้นำเข้าข้อมูล เริ่มที่ ข้อมูล › อัปโหลดไฟล์", SIDE_FAIL = "โหลดข้อมูลวิทยาลัยไม่สำเร็จ ลองรีเฟรชหน้านี้";   // said only once it is known; until then the page says it is loading
async function paintSideEmpty() {
  const box = $(".sideempty"); if (!box || collegeId()) return;
  let l = []; try { l = (await api("/api/colleges")).colleges || []; } catch { box.textContent = SIDE_FAIL; return; }
  if (!l.length) { box.textContent = me.role === "admin" ? SIDE_NONE : "ยังไม่มีวิทยาลัยให้เปิดดู"; return; }   // really nothing imported
  let last = ""; try { last = localStorage.getItem("tt_last_college") || ""; } catch { /* no storage */ }
  const pick = l.find((c) => String(c.id) === last) || [...l].sort((a, b) => (b.updated || 0) - (a.updated || 0))[0];
  box.textContent = "ยังไม่ได้เลือกวิทยาลัย ข้อมูลที่นำเข้าไว้แล้วยังอยู่ครบ (ไม่ต้องนำเข้าซ้ำ) ";
  const b = document.createElement("button"); b.type = "button"; b.className = "btn"; b.textContent = `เปิดตารางเดิม (${pick.name})`;
  b.onclick = () => openCollege(pick.id);
  box.append(document.createElement("br"), b);
}

/* ---------- overview ---------- */
const FIX_LABEL = {
  default_value: "ใช้ค่าเริ่มต้นแทนค่าที่อ่านไม่ได้", missing_column: "ไม่พบคอลัมน์: ใช้ค่าเริ่มต้น", guess_column: "กำหนดคอลัมน์จากเนื้อหา",
  gen_id: "สร้างรหัสให้แถวที่ไม่มีรหัส", dup_id: "รหัสซ้ำ", bad_slot: "เวลาไม่ว่างที่อ่านไม่ได้ (ข้าม)", no_teacher: "วิชาไม่มีครู (สร้างครูสมมติ)",
  no_group: "วิชาไม่มีกลุ่ม (สร้างกลุ่มสมมติ)", ref_created: "สร้างครู/กลุ่มที่ถูกอ้างถึงแต่ไม่มีในไฟล์", name_to_id: "แปลงชื่อเป็นรหัส",
  derived_table: "สร้างตารางครู/กลุ่มจากรายวิชา", rooms_generated: "สร้างห้องให้พอกับจำนวนคาบ", room_type_remap: "ย้ายไปใช้ห้องประเภทที่มีอยู่",
  capacity_relaxed: "กลุ่มใหญ่กว่าห้อง: ใช้ห้องใหญ่สุด", block_clamped: "ลดคาบติดกันให้พอดีช่วงเวลา", avail_cleared: "ยกเลิกการไม่ว่างทุกคาบ",
  cap_raised: "ปรับเพดานคาบสอนต่อวันของครู", overload: "ครูมีคาบเกินเวลาที่มี (จัดเท่าที่ลงได้)", unknown_sheet: "ชีตที่ไม่รู้จัก", guess_sheet: "ระบุชีตเป็นรายวิชาจากเนื้อหา",
  unreadable_file: "อ่านไฟล์ไม่ได้ (ข้าม)", warn: "คำเตือน", fix: "ปรับข้อมูลโดยอัตโนมัติ",
  grid: "อ่านตารางคาบ", rooms_no_capacity: "ห้องไม่มีความจุ/ประเภท (ใช้ได้ทุกวิชา)", register_loaded: "อ่านการลงทะเบียน",
  block_assumed: "ข้อมูลไม่ระบุคาบติดกัน (ใช้บล็อกไม่เกิน 4 คาบ)", teacher_assigned: "เลือกครูให้อัตโนมัติ", teacher_choice: "เลือกครูจากรายชื่อที่สอนได้",
  subject_no_teacher: "วิชาไม่มีครูสอนในข้อมูล (จัดไม่ได้)", subject_no_periods: "วิชาไม่มีจำนวนคาบ (ข้าม)", group_unknown: "ข้ามแถวที่กลุ่มไม่มีในไฟล์กลุ่มเรียน (ระบบไม่สร้างกลุ่มขึ้นเอง)", advisors_read: "อ่านครูที่ปรึกษาของกลุ่ม", teacher_columns: "อ่านข้อมูลเพิ่มของครู (ตำแหน่ง/แผนก/ชั่วโมง/เวลาไม่สะดวก)", subject_columns: "อ่านชนิดห้องของวิชา",
  unavail_loaded: "อ่านเวลาไม่ว่าง", plan_loaded: "อ่านแผนการเรียน", weights_loaded: "ใช้ค่าเงื่อนไขจากไฟล์", enroll_ok: "ตรวจการลงทะเบียน", enroll_differs: "นักเรียนเรียนต่างจากแผนกลุ่ม",
};

const TH_DAY = { mon: "จ.", tue: "อ.", wed: "พ.", thu: "พฤ.", fri: "ศ.", sat: "ส.", sun: "อา.", "จันทร์": "จ.", "อังคาร": "อ.", "พุธ": "พ.", "พฤหัสบดี": "พฤ.", "ศุกร์": "ศ.", "เสาร์": "ส.", "อาทิตย์": "อา." };
const thaiDay = (d) => TH_DAY[String(d).trim().toLowerCase().slice(0, 3)] || TH_DAY[String(d).trim()] || String(d).slice(0, 3);
/* The timetable grid "running" while the system works: cells light up in the colours of the groups, the break column stays pale.
   Pure decoration, shown only while something is being computed (the CSS animates `.hg.busy`). */
function paintGrids() {
  const days = ["จ.", "อ.", "พ.", "พฤ.", "ศ."], P = 12;
  let html = "<span></span>" + Array.from({ length: P }, (_, p) => `<span class="hd">${p + 1}</span>`).join(""), i = 0;
  days.forEach((d) => { html += `<span class="dl">${d}</span>`; for (let p = 0; p < P; p++, i++) html += p === 4 ? `<span class="hc brk" style="--i:${i}"></span>` : `<span class="hc" style="--i:${i}"></span>`; });
  $$("[data-grid]").forEach((g) => { g.innerHTML = html; });
}
paintGrids();

/* ---------- home: the colleges in the system ---------- */
let COLL = [];
const thDate = (t) => new Date(t * 1000).toLocaleString("th-TH", { dateStyle: "medium", timeStyle: "short" });
async function loadColleges() {
  try { COLL = (await api("/api/colleges")).colleges; } catch { COLL = []; }
  LOGOS = {}; COLL.forEach((c) => { if (c.logo) LOGOS[c.name] = c.logo; });
  const bound = Number(collegeId()), cur = COLL.find((c) => c.id === bound);
  $("#cnames").innerHTML = COLL.map((c) => `<option value="${esc(c.name)}"></option>`).join("");
  const bar = $("#collegebar"); bar.hidden = !cur; if (cur) $("#cb_name").textContent = cur.name;
  const box = $("#cname"); if (cur && !box.value && !box.dataset.typed && !/^ไม่ระบุชื่อ/.test(cur.name)) box.value = cur.name;
  renderColleges(bound);
}
const AV = ["blue", "green", "cyan", "orange", "violet", "pink"];   // the circle colour of a college (kept for its name)
let LOGOS = {};   // college name -> the picture the system has for it (its uploaded logo, or one held for that name)
function collegeAvatar(name) {
  if (LOGOS[name]) return `<span class="cav cavimg" aria-hidden="true"><img src="${esc(LOGOS[name])}" alt="" loading="lazy"></span>`;
  const core = String(name || "").replace(/^(?:วิทยาลัย|โรงเรียน|สถาบัน|QA-F?\s*\d*)\s*/i, "").replace(/^[^A-Za-zก-๙0-9]+/, "") || String(name || "ว");
  const ch = (core.match(/[A-Za-z0-9ก-ฮ]/) || ["ว"])[0].toUpperCase();
  let h = 0; for (const c of String(name || "")) h = (h * 31 + c.codePointAt(0)) % 997;
  const k = AV[h % AV.length];
  return `<span class="cav" aria-hidden="true" style="--c:var(--a-${k});--cb:var(--a-${k}-soft)">${esc(ch)}</span>`;
}
function renderColleges(bound) {
  $("#colcount").textContent = COLL.length ? `${COLL.length} แห่ง` : ""; $("#colempty").hidden = COLL.length > 0;
  const admin = me && me.role === "admin";
  $("#collist").innerHTML = COLL.map((c) => {
    const s = c.summary || {}, on = c.id === bound;
    const status = c.running ? '<span class="pill warn">กำลังจัดตาราง</span>' : s.tier === "fatal" ? '<span class="pill bad">ข้อมูลมีปัญหา</span>'
      : s.has_schedule ? '<span class="pill ok">มีตารางแล้ว</span>' : '<span class="pill">ยังไม่จัดตาราง</span>';
    const menu = admin ? `<details class="kebab"><summary aria-label="เมนูของ ${esc(c.name)}">⋯</summary><div class="kmenu">
        <button type="button" data-add="${c.id}">เพิ่มข้อมูล</button><button type="button" data-rn="${c.id}">เปลี่ยนชื่อ</button>
        <a href="/api/colleges/${c.id}/files" download>ดาวน์โหลดไฟล์ต้นฉบับ</a><button type="button" class="dng" data-del="${c.id}">ลบ</button></div></details>` : "";
    return `<article class="ccard${on ? " active" : ""}" data-cid="${c.id}">
      <div class="chead">${collegeAvatar(c.name)}<h3>${esc(c.name)}</h3>${menu}</div>
      <div class="cmeta">${status}${on ? '<span class="pill">เปิดอยู่</span>' : ""}</div>
      <p class="cstat">${s.groups ?? 0} กลุ่ม · ${s.subjects ?? s.courses ?? 0} วิชา · ${s.teachers ?? 0} ครู · ${s.rooms ?? 0} ห้อง</p>
      <div class="cact">${on ? (s.has_schedule || admin ? `<a class="btn sm" href="#schedule">${s.has_schedule ? "เปิดตาราง" : "จัดตาราง"}</a>` : "") : `<button class="btn primary sm" type="button" data-open="${c.id}">เปิด</button>`}<small>${esc(thDate(c.updated))}</small></div></article>`;
  }).join("");
  $$("#collist .kmenu button, #collist .kmenu a").forEach((x) => x.addEventListener("click", () => { const d = x.closest("details"); if (d) d.open = false; }));
  $$("#collist [data-open]").forEach((b) => b.addEventListener("click", () => openCollege(Number(b.dataset.open))));
  $$("#collist [data-add]").forEach((b) => b.addEventListener("click", () => {   // the name is filled in; the asking happens when the files are chosen
    const c = COLL.find((x) => x.id === Number(b.dataset.add)); if (!c) return;
    location.hash = "#overview";   // the files are chosen on the upload page; the name is filled in there
    $("#cname").value = c.name; $("#cname").dataset.typed = "1"; setTimeout(() => $("#setup").scrollIntoView({ behavior: "smooth", block: "center" }), 150);
    toast(`เลือกไฟล์ที่ต้องการเพิ่มใน “${c.name}” ได้เลย แล้วเลือก “เพิ่มข้อมูล”`, 7000);
  }));
  $$("#collist [data-rn]").forEach((b) => b.addEventListener("click", () => {
    const c = COLL.find((x) => x.id === Number(b.dataset.rn)); if (!c) return;
    $("#rn_name").value = c.name; $("#rn_go").dataset.id = c.id; $("#rndlg").showModal(); $("#rn_name").select();
  }));
  $$("#collist [data-del]").forEach((b) => b.addEventListener("click", () => askDelete(COLL.find((x) => x.id === Number(b.dataset.del)))));
}
async function openCollege(id) {
  try { await api(`/api/colleges/${id}/open`, { method: "POST" }); } catch (e) { toast(e.message, 6000); return; }
  setCollege(id); history.replaceState(null, "", location.pathname + location.search); location.reload();   // every panel starts clean for the college that was opened
}
$("#rn_cancel").addEventListener("click", () => $("#rndlg").close());
$("#rn_go").addEventListener("click", async () => {
  try { await api(`/api/colleges/${$("#rn_go").dataset.id}`, { method: "PUT", json: { name: $("#rn_name").value } }); } catch (e) { toast(e.message, 6000); return; }
  $("#rndlg").close(); const box = $("#cname"); if (!box.dataset.typed) box.value = ""; toast("เปลี่ยนชื่อแล้ว", 3500); loadColleges();
});
function askDelete(c) {
  if (!c) return;
  $("#del_name").textContent = c.name; $("#del_dl").href = `/api/colleges/${c.id}/files`; $("#del_confirm").value = ""; $("#del_go").disabled = true;
  $("#del_go").dataset.id = c.id; $("#del_go").dataset.name = c.name; $("#deldlg").showModal(); $("#del_confirm").focus();
}
$("#del_confirm").addEventListener("input", (e) => { $("#del_go").disabled = e.target.value.replace(/\s+/g, "").toLowerCase() !== $("#del_go").dataset.name.replace(/\s+/g, "").toLowerCase(); });
$("#del_cancel").addEventListener("click", () => $("#deldlg").close());
$("#del_go").addEventListener("click", async () => {
  const id = Number($("#del_go").dataset.id);
  try { await api(`/api/colleges/${id}`, { method: "DELETE", json: { confirm_name: $("#del_confirm").value } }); }
  catch (e) { toast(e.message, 6000); return; }
  $("#deldlg").close();
  if (String(id) === collegeId()) { forgetCollege(); location.hash = "#colleges"; location.reload(); return; }
  toast("ลบวิทยาลัยแล้ว", 4000); loadColleges();
});
$("#cname").addEventListener("input", (e) => { e.target.dataset.typed = "1"; });

/* Which college does this upload belong to? The name is asked first. A name that exists (or nearly) is asked about before anything is touched. */
function ask(dlg) { return new Promise((res) => { dlg.returnValue = ""; dlg.addEventListener("close", () => res(dlg.returnValue), { once: true }); dlg.showModal(); }); }
$("#dup_cancel").addEventListener("click", () => $("#dupdlg").close(""));
$("#dup_replace").addEventListener("click", () => $("#dupdlg").close("replace"));
$("#dup_append").addEventListener("click", () => $("#dupdlg").close("append"));
async function resolveCollege(allowAppend = true) {
  const box = $("#cname"), name = box.value.replace(/\s+/g, " ").trim();
  if (!name) { toast("โปรดกรอกชื่อวิทยาลัยก่อนเลือกไฟล์", 5000); box.focus(); box.scrollIntoView({ block: "center", behavior: "smooth" }); return null; }
  let chk; try { chk = await api("/api/colleges/check?name=" + encodeURIComponent(name)); } catch (e) { toast(e.message, 6000); return null; }
  await loadColleges();
  let target = chk.exists && COLL.find((c) => c.id === chk.exists.id);
  if (chk.exists && !target) target = { id: chk.exists.id, name: chk.exists.name, summary: chk.exists.summary || {}, updated: chk.exists.updated };   // a college with no data yet
  if (!target && chk.similar.length) {
    const s = chk.similar[0];
    $("#sim_info").textContent = `ชื่อ “${name}” ใกล้เคียงกับ “${s.name}” ที่มีอยู่แล้ว เป็นวิทยาลัยเดียวกันหรือไม่`;
    $("#sim_actions").innerHTML = `<button class="btn" type="button" data-v="">ยกเลิก</button><button class="btn" type="button" data-v="new">ไม่ใช่ เป็นวิทยาลัยใหม่</button><button class="btn primary" type="button" data-v="same">ใช่ ใช้วิทยาลัยเดิม</button>`;
    $$("#sim_actions button").forEach((b) => b.addEventListener("click", () => $("#simdlg").close(b.dataset.v)));
    const pick = await ask($("#simdlg"));
    if (!pick) return null;
    if (pick === "same") { target = COLL.find((c) => c.id === s.id) || { id: s.id, name: s.name, summary: {}, updated: 0 }; box.value = target.name; }
  }
  if (!target) return { newName: name };
  if (!(target.summary || {}).groups) return { college: target.id };   // a college still waiting for the rest of its files (an incomplete set was sent first): nothing to lose, no question
  const s = target.summary || {};
  $("#dup_info").textContent = `“${target.name}” มีข้อมูลอยู่แล้ว: ${s.groups ?? 0} กลุ่มเรียน ${s.subjects ?? s.courses ?? 0} รายวิชา ${s.teachers ?? 0} ครู${s.has_schedule ? " และมีตารางแล้ว" : ""} (อัปเดตล่าสุด ${target.updated ? thDate(target.updated) : "-"})`;
  $("#dup_append").hidden = !allowAppend; $("#dup_note").hidden = !allowAppend; $("#dup_dl").href = `/api/colleges/${target.id}/files`;
  const pick = await ask($("#dupdlg"));
  if (pick === "replace") return { college: target.id };
  if (pick === "append") return { college: target.id, append: true };
  return null;
}

let lastOverview = { loaded: false };
async function loadOverview() {
  await loadColleges();
  let o = { loaded: false };
  if (collegeId()) { try { o = await api("/api/overview"); } catch { $(".sideempty").textContent = SIDE_FAIL; return; } if (!o.loaded) $(".sideempty").textContent = me && me.role !== "admin" ? "วิทยาลัยนี้ยังไม่มีข้อมูล" : SIDE_NONE; }
  lastOverview = o;
  const cur = $("#current");
  cur.hidden = !o.loaded; $("#fixcard").hidden = true;
  if (!o.loaded) {
    $("#runline").innerHTML = "";
    if (!$("#overview").hidden) setStepper(1);   // only when this page is the one on screen: a refresh in the background must not move the bar
    return;
  }
  applyGate(o.gate);
  const s = o.summary, r = o.run, c = COLL.find((x) => x.id === Number(collegeId()));
  $("#cur_name").textContent = c ? c.name : "";
  ["courses", "teachers", "groups", "rooms"].forEach((k) => ($("#s_" + k).textContent = k === "courses" ? (s.subjects ?? s.courses) : s[k]));
  if (!$("#overview").hidden) setStepper(1);   // the home page is where a run starts, whatever an earlier session left behind
  const state = (txt, tone) => `<span class="pill ${tone}">${txt}</span>`;
  if (o.has_schedule && r) {
    const clean = r.ok && !r.unplaced;
    $("#cur_state").innerHTML = clean ? state("ตารางพร้อมใช้ ไม่มีคาบชนกัน", "ok") + ` <span class="muted">วางครบ ${o.demand.toLocaleString()} คาบ</span>`
      : r.skipped ? state(`ข้ามบางรายการ ${r.skipped} รายการ`, "warn") + ` <span class="muted">วางได้ ${o.placed.toLocaleString()} จาก ${o.demand.toLocaleString()} คาบ</span>`
      : state(`วางได้ ${o.pct}%`, "warn") + ` <span class="muted">เหลือ ${r.unplaced} บล็อก ดูสาเหตุในหน้าตาราง</span>`;
    $("#runline").innerHTML = `<a class="btn primary" href="#schedule">เปิดตาราง</a>`;
  } else {
    $("#cur_state").innerHTML = state("ข้อมูลพร้อม ยังไม่ได้จัดตาราง", "") + ` <span class="muted">${o.demand.toLocaleString()} คาบ</span>`;
    $("#runline").innerHTML = me.role === "admin" ? '<a class="btn primary" href="#schedule">จัดตาราง</a>' : "";
  }
}
/* What the system did with the file, in everyday words and in three colours:
   read  (blue)   it read something: nothing for you to do
   guess (yellow) the file did not say, so it assumed something: tell it if that is wrong
   fixed (orange) it changed or skipped something so the timetable could be made: worth a look */
const FIX_PLAIN = {
  grid: ["read", "อ่านตารางเวลาแล้ว"], register_loaded: ["read", "อ่านรายวิชาที่แต่ละกลุ่มเรียนแล้ว"], plan_loaded: ["read", "อ่านแผนการเรียนแล้ว"],
  enroll_ok: ["read", "ตรวจรายชื่อนักเรียนกับแผนการเรียนแล้ว ตรงกัน"], weights_loaded: ["read", "ใช้ค่าที่ไฟล์กำหนดไว้"], unavail_loaded: ["read", "อ่านเวลาที่ครูหรือห้องไม่ว่างแล้ว"],
  rooms_capacity: ["read", "อ่านความจุห้องแล้ว จึงจัดกลุ่มลงเฉพาะห้องที่จุพอ"], advisors_read: ["read", "อ่านครูที่ปรึกษาของแต่ละกลุ่มแล้ว"],
  teacher_columns: ["read", "อ่านข้อมูลเพิ่มของครูแล้ว (ตำแหน่ง แผนก ชั่วโมงสอน เวลาที่ไม่สะดวก)"], subject_columns: ["read", "อ่านข้อมูลเพิ่มของวิชาแล้ว (ชนิดห้อง เรียนรวม เวลาที่ล็อก)"],
  fixed_time_read: ["read", "อ่านเวลาที่ล็อกไว้ของรายวิชาแล้ว (เช่น ลูกเสือ พุธ 15:00-17:00)"],
  joint_read: ["read", "อ่านวิชาเรียนรวมจากไฟล์แล้ว หลายกลุ่มเรียนพร้อมกัน เวลาเดียวกัน ห้องเดียวกัน (ครูแต่ละกลุ่มต่างคนกัน)"],
  every_day_read: ["read", "อ่านครูที่ต้องสอนทุกวันจากไฟล์แล้ว ระบบจัดให้ทุกคนมีคาบสอนครบทุกวัน"],
  joint_inferred: ["read", "วิชาที่ล็อกเวลาเดียวกันหลายกลุ่ม ระบบจัดเป็นวิชาเรียนรวม (เวลาเดียวกัน ห้องเดียวกัน ครูต่างคนกัน)"],
  advisors_read: ["read", "อ่านครูที่ปรึกษาของกลุ่มเรียนแล้ว"],
  teacher_assigned: ["read", "เลือกครูให้แต่ละวิชาจากรายชื่อครูที่สอนวิชานั้นได้แล้ว"],
  block_assumed: ["guess", "ไฟล์ไม่ได้บอกว่าวิชาไหนต้องเรียนติดกันกี่คาบ ระบบจึงให้เรียนติดกันครั้งละไม่เกิน 4 คาบ (เช่น 5 คาบ จะเป็น 4 + 1 และระบบพยายามให้ทั้งสองส่วนอยู่วันเดียวกัน ท้ายเช้า + คาบแรกหลังพักเที่ยง)"],
  rooms_no_capacity: ["guess", "ไฟล์ห้องไม่ระบุความจุและชนิดห้อง ระบบจึงถือว่าทุกห้องใช้ได้กับทุกวิชา (ตรวจสอบความจุของห้องไม่ได้)"],
  teacher_choice: ["guess", "บางวิชามีครูสอนได้หลายคน ระบบเลือกให้แล้ว"], rooms_generated: ["guess", "ไม่มีข้อมูลห้อง ระบบสร้างห้องสมมติให้พอกับจำนวนคาบ"],
  room_type_remap: ["guess", "วิชาที่ต้องการห้องชนิดที่ไม่มี ระบบให้ไปใช้ห้องชนิดที่มีอยู่แทน"], derived_table: ["guess", "ไฟล์ไม่มีรายชื่อครู/กลุ่ม ระบบสร้างรายชื่อจากรายวิชาให้"],
  guess_sheet: ["guess", "ระบบระบุว่าชีตนี้คือรายวิชาจากเนื้อหา"], unknown_sheet: ["guess", "มีชีตที่ระบบไม่รู้จัก"],
  capacity_relaxed: ["fixed", "กลุ่มเรียนที่คนมากกว่าห้องที่ใหญ่ที่สุด ระบบให้ใช้ห้องใหญ่ที่สุด"], block_clamped: ["fixed", "ช่วงเรียนที่ติดกันยาวเกินเวลาที่มี ระบบลดความยาวลงให้พอดี"],
  avail_cleared: ["fixed", "ครูหรือห้องที่ไม่ว่างทุกคาบ ระบบยกเลิกข้อห้ามนั้น มิฉะนั้นจะจัดตารางไม่ได้"], cap_raised: ["fixed", "ครูที่สอนวันละไม่พอกับจำนวนคาบ ระบบเพิ่มจำนวนคาบสูงสุดต่อวันให้"],
  overload: ["fixed", "ครูมีคาบมากกว่าเวลาที่มี ระบบจัดเท่าที่ลงได้"], dup_id: ["fixed", "มีรหัสซ้ำ ระบบใช้แถวแรกและไม่ใช้แถวที่ซ้ำ"],
  group_unknown: ["fixed", "มีแถวที่กลุ่มเรียนไม่อยู่ในไฟล์กลุ่ม ระบบข้ามแถวเหล่านั้น (ระบบไม่สร้างกลุ่มขึ้นเอง)"], subject_no_periods: ["fixed", "วิชาที่ไม่มีจำนวนคาบ ระบบข้ามไป"],
  subject_no_teacher: ["fixed", "วิชาที่ไม่มีครูที่สอนได้ จัดตารางไม่ได้ ต้องเพิ่มครูให้วิชานี้"], unreadable_file: ["fixed", "ไฟล์ที่อ่านไม่ได้ ระบบข้ามไป"],
  enroll_differs: ["fixed", "นักเรียนบางคนเรียนต่างจากแผนของกลุ่ม"],
};
const FIX_TONE = {
  read: { icon: "✓", title: "ระบบอ่านข้อมูลได้ดังนี้", sub: "ไม่ต้องดำเนินการ" },
  guess: { icon: "i", title: "ไฟล์ไม่ได้ระบุ ระบบจึงใช้ค่ามาตรฐาน", sub: "หากไม่ตรงกับที่ต้องการ ให้ระบุผ่านแชทที่เมนู จัดตาราง › เงื่อนไข หรือแก้ไขไฟล์" },
  fixed: { icon: "!", title: "ระบบปรับหรือข้ามข้อมูลบางรายการ", sub: "ควรตรวจสอบว่าถูกต้องหรือไม่" },
};
function fixesHtml(f) {
  const by = { read: [], guess: [], fixed: [] };
  f.groups.forEach((g) => { const [tone, title] = FIX_PLAIN[g.kind] || ["fixed", FIX_LABEL[g.kind] || g.kind]; by[tone].push({ g, title }); });
  const chip = (t) => `<span class="fxchip ${t}">${FIX_TONE[t].icon} ${by[t].length}</span>`;
  const card = (t) => by[t].length ? `<section class="fxcard ${t}"><h4><span class="fxic">${FIX_TONE[t].icon}</span>${FIX_TONE[t].title} <small>${FIX_TONE[t].sub}</small></h4>${by[t].map(({ g, title }) =>
    `<div class="fxitem"><b>${esc(title)}${g.count > 1 ? ` <em>(${g.count} รายการ)</em>` : ""}</b>${g.examples.length ? `<small>${g.count > 1 ? "เช่น" : "รายละเอียด:"} ${g.examples.map(esc).join(" · ")}</small>` : ""}</div>`).join("")}</section>` : "";
  return { chips: ["read", "guess", "fixed"].filter((t) => by[t].length).map(chip).join(""), body: card("fixed") + card("guess") + card("read") };
}
function renderFixes(f) {
  const card = $("#fixcard");
  if (!f || !f.total) { card.hidden = true; return; }
  card.hidden = false; $("#fixcount").textContent = f.total + " อย่าง";
  const x = fixesHtml(f); $("#fixlist").innerHTML = `<div class="fxchips">${x.chips}</div>${x.body}`;
}

/* upload: one step, then watch the job */
/* the method and quality are picked on this page, before the file goes in (remembered between visits) */
function chosen() {
  const v = (n) => (document.querySelector(`#setup input[name="${n}"]:checked`) || {}).value;
  return { method: v("method") || "cpsat", quality: "normal" };   // how long to work is decided by the system
}
function restoreChoice() {
  try {
    const c = JSON.parse(localStorage.getItem("tt_choice") || "{}");
    for (const n of ["method"]) { const el = document.querySelector(`#setup input[name="${n}"][value="${c[n]}"]`); if (el) el.checked = true; }
  } catch { /* storage may be blocked */ }
}
function syncAdvanced() { const c = chosen(); $("#alg").value = c.method; }  // "จัดตารางใหม่" starts from the same choice
$$("#setup input").forEach((i) => i.addEventListener("change", () => { syncAdvanced(); try { localStorage.setItem("tt_choice", JSON.stringify(chosen())); } catch { /* ignore */ } }));
restoreChoice(); syncAdvanced();
/* Files that are picked but not sent yet wait here (in this page), so a forgotten name or a half-finished set never means picking the files again. */
let staged = [];
const OFFICIAL7 = ["subject", "teacher", "room", "student_group", "teach", "register", "timeslot"];
function stageAdd(list) {
  for (const f of list) if (!staged.some((x) => x.name === f.name && x.size === f.size)) staged.push(f);
  renderStaged();
}
function renderStaged() {
  const box = $("#staged"); box.hidden = !staged.length; if (!staged.length) return;
  $("#staged_list").innerHTML = staged.map((f, i) => `<li><span>${esc(f.name)} <small class="muted">${f.size >= 1024 ? Math.round(f.size / 1024) + " KB" : f.size + " B"}</small></span><button type="button" class="btn sm out" data-rm="${i}" aria-label="เอาไฟล์ ${esc(f.name)} ออก">เอาออก</button></li>`).join("");
  $$("#staged_list [data-rm]").forEach((b) => b.addEventListener("click", () => { staged.splice(+b.dataset.rm, 1); renderStaged(); }));
  const hasName = !!$("#cname").value.trim();
  $("#staged_hint").textContent = hasName ? "พร้อมแล้ว กด “เริ่มอ่านไฟล์”" : "ตั้งชื่อวิทยาลัยด้านบนก่อน แล้วกด “เริ่มอ่านไฟล์” ไม่ต้องเลือกไฟล์ใหม่";
  const stems = staged.map((f) => f.name.toLowerCase().replace(/\.[^.]+$/, "").replace(/[\s_\-]*\(?\d+\)?$/, ""));   // "teacher (2).csv" is teacher; "teacher" is not "teach"
  const seen = OFFICIAL7.filter((n) => stems.includes(n));
  const miss = $("#staged_miss");
  if (seen.length >= 2 && seen.length < OFFICIAL7.length) { miss.hidden = false; miss.textContent = `ชุดข้อมูลมาตรฐานมี 7 ไฟล์ ตอนนี้เห็น ${seen.length} ไฟล์ ยังไม่เห็น: ${OFFICIAL7.filter((n) => !seen.includes(n)).map((n) => n + ".csv").join(", ")} · เพิ่มได้เลย หรือส่งไปก่อน ระบบจะรอไฟล์ที่เหลือโดยไม่ต้องเริ่มใหม่`; }
  else miss.hidden = true;
}
$("#cname").addEventListener("input", () => { if (staged.length) renderStaged(); });
$("#cname").addEventListener("keydown", (e) => { if (e.key === "Enter" && staged.length) { e.preventDefault(); $("#stage_go").click(); } });
$("#stage_go").addEventListener("click", () => sendFiles([]));
$("#stage_more").addEventListener("click", () => $("#files").click());
$("#stage_clear").addEventListener("click", () => { staged = []; renderStaged(); });
async function sendFiles(picked) {
  const files = [...staged, ...picked];   // a copy: the input's own list is emptied as soon as the event handler returns, before the questions below are answered
  if (!files.length) return;
  if (!$("#cname").value.replace(/\s+/g, " ").trim()) {   // no name yet: keep the files and let the name be typed
    stageAdd(picked); const box = $("#cname"); box.focus(); box.scrollIntoView({ block: "center", behavior: "smooth" });
    toast("เลือกไฟล์แล้ว ตั้งชื่อวิทยาลัยก่อน แล้วกด “เริ่มอ่านไฟล์” (ไม่ต้องเลือกไฟล์ใหม่)", 7000); return;
  }
  const target = await resolveCollege(); if (!target) { stageAdd(picked); return; }   // a cancelled question keeps the files too
  staged = []; renderStaged();
  const names = files.map((f) => f.name), c = chosen();
  const send = (conflict) => {
    const fd = new FormData(); files.forEach((f) => fd.append("files", f));
    fd.append("method", c.method); fd.append("quality", c.quality); fd.append("start", "false");
    if (target.append) fd.append("append", "true");
    if (conflict) fd.append("on_conflict", conflict);
    return api("/api/auto/import", { method: "POST", body: fd, college: target.college, newName: target.newName });
  };
  const run = !target.append ? send() : (async () => {
    let r = await send();
    if (r.needs_choice) {   // some rows have the same code as a row already there but say something else: ask once for the whole set
      hideLoading();
      const pick = await askConflict(r.appended);
      if (!pick) throw new Error("ยกเลิกการเพิ่มข้อมูล ข้อมูลเดิมไม่เปลี่ยนแปลง");
      showLoading(`${names.length} ไฟล์`); r = await send(pick);
    }
    if (r.unchanged) throw new Error("ข้อมูลที่ส่งมามีอยู่แล้วทั้งหมด จึงไม่มีอะไรเปลี่ยน ข้อมูล เงื่อนไข และตารางเดิมยังอยู่ครบ");
    return r;
  })();
  startLoad(run, `${names.length} ไฟล์: ${names.slice(0, 3).join(", ")}${names.length > 3 ? " …" : ""}`);
}
async function askConflict(info) {
  $("#cf_info").textContent = `พบ ${info.conflict_count} แถวที่รหัสตรงกับข้อมูลเดิม แต่ค่าไม่เหมือนกัน`;
  $("#cf_list").innerHTML = info.conflicts.slice(0, 6).map((x) => `<li>${esc(x.kind)} ${esc(x.key)}: ` + x.columns.map((col, i) => `${esc(col)} เดิม “${esc(x.old[i])}” ใหม่ “${esc(x.new[i])}”`).join(", ") + "</li>").join("")
    + (info.conflict_count > 6 ? `<li class="muted">และอีก ${info.conflict_count - 6} แถว</li>` : "");
  const dlg = $("#cfdlg");
  const pick = await new Promise((res) => {
    dlg.returnValue = ""; dlg.addEventListener("close", () => res(dlg.returnValue), { once: true }); dlg.showModal();
  });
  return pick;
}
$("#cf_cancel").addEventListener("click", () => $("#cfdlg").close(""));
$("#cf_old").addEventListener("click", () => $("#cfdlg").close("old"));
$("#cf_new").addEventListener("click", () => $("#cfdlg").close("new"));
function appendNote(a) {
  const added = a.report.filter((x) => x.added).map((x) => `${x.kind} +${x.added}`), same = a.report.reduce((n, x) => n + x.same, 0);
  return `เพิ่มข้อมูลแล้ว: ${added.join(" · ") || "ไม่มีแถวใหม่"}${same ? ` (ข้ามแถวที่ซ้ำ ${same} แถว)` : ""} เงื่อนไขและตารางเดิมถูกล้าง ต้องจัดตารางใหม่`;
}
function startWatch(promise) {
  $("#job").hidden = false; setBar("#jbar", 3); setSteps([], "starting"); $("#trace").innerHTML = '<li class="muted">กำลังอ่านไฟล์และปรับข้อมูล…</li>';
  promise.then((r) => {
    renderFixes(r.fixes);
    ["courses", "teachers", "groups", "rooms"].forEach((k) => ($("#s_" + k).textContent = (k === "courses" ? (r.summary.subjects ?? r.summary.courses) : r.summary[k]) ?? "–"));
    watchJob(r.job_id, { bar: "#jbar", trace: "#trace", now: "#nowline", live: "#live1", steps: true, done: async () => { toast("จัดตารางเสร็จแล้ว"); await loadOverview(); setTimeout(() => { location.hash = "#schedule"; }, 1900); } });
  }).catch((e) => { $("#job").hidden = true; toast(e.message, 8000); });
}
$("#files").addEventListener("change", (e) => { if (e.target.files.length) sendFiles(e.target.files); e.target.value = ""; });
$("#drop").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); $("#files").click(); } });
const drop = $("#drop");
["dragover", "dragenter"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => { if (e.dataTransfer.files.length) sendFiles(e.dataTransfer.files); });
$$("[data-sample]").forEach((b) => b.addEventListener("click", async () => { const target = await resolveCollege(false); if (!target) return; const c = chosen(); startLoad(api(`/api/auto/sample/${b.dataset.sample}?method=${c.method}&quality=${c.quality}&start=false${b.dataset.fmt ? "&fmt=" + b.dataset.fmt : ""}`, target), "ข้อมูลตัวอย่าง"); }));

/* a clear "please wait" while the file is read: a pop-up that says what is going on, with a bar that never stops moving */
let lmTimer = null;
function showLoading(note) {
  const dlg = $("#loadmodal"), items = $$("#lm_steps li");
  $("#lm_note").textContent = note || "";
  let i = 0;
  const paint = () => items.forEach((li, k) => { li.classList.toggle("done", k < i); li.classList.toggle("on", k === i); });
  paint(); clearInterval(lmTimer);
  lmTimer = setInterval(() => { if (i < items.length - 1) { i++; paint(); } else $("#lm_sub").textContent = "ใกล้เสร็จแล้ว ไฟล์ใหญ่ใช้เวลาครู่หนึ่ง ระบบยังทำงานอยู่ ไม่ได้ค้าง"; }, 1300);
  if (!dlg.open) dlg.showModal();
}
function hideLoading() { clearInterval(lmTimer); const dlg = $("#loadmodal"); if (dlg.open) dlg.close(); $("#lm_sub").textContent = "รอสักครู่ ระบบกำลังทำงานอยู่ ห้ามปิดหน้านี้"; }
$("#loadmodal").addEventListener("cancel", (e) => e.preventDefault());   // it closes by itself when the reading is finished

/* the file is read first; the timetable is generated only after the admin had the chance to add conditions */
function startLoad(promise, note) {
  showLoading(note || "");
  $("#job").hidden = false; setBar("#jbar", 8); setSteps([], "starting");
  $("#trace").innerHTML = '<li class="muted">กำลังอ่านไฟล์และปรับข้อมูล…</li>';
  promise.then(async (r) => {
    hideLoading();
    renderFixes(r.fixes);
    ["courses", "teachers", "groups", "rooms"].forEach((k) => ($("#s_" + k).textContent = (k === "courses" ? (r.summary.subjects ?? r.summary.courses) : r.summary[k]) ?? "–"));
    $("#job").hidden = true;
    await loadOverview(); await loadConditions(); loadLlm();   // the example sentences are built from this file's names
    setupStep = 2; applyGate(r.gate);
    toast(r.stopped ? "อ่านไฟล์แล้ว แต่พบปัญหาร้ายแรง ระบบหยุดไว้ก่อน ดูที่เมนู ข้อมูล › ตรวจสอบไฟล์ แล้วแก้ไฟล์" : r.appended ? appendNote(r.appended) : "อ่านไฟล์แล้ว โปรดตรวจสอบผลที่หน้านี้ แล้วคลิกถัดไป", r.appended ? 9000 : 6000);
    location.hash = "#schedule"; route();
  }).catch((e) => { hideLoading(); $("#job").hidden = true; toast(e.message, 8000); });
}

/* ---------- job polling (shared by overview and advanced) ---------- */
const STEP = { plan: "เตรียมการ", act: "กำลังจัด", check: "ตรวจ" };
const STEP_ORDER = ["read", "plan", "act", "check"];
function setBar(sel_, pct) { $(sel_).style.width = pct + "%"; }
/* The bar never stands still: its width creeps forward with the elapsed time (it can never reach the end by itself) and the
   stripes keep sliding for as long as the job runs, so a long solve never looks like a frozen page. */
function liveBar(sel_, j, on) {
  const el = $(sel_), wrap = el.parentElement;
  wrap.classList.toggle("live", on);
  if (!on) { el.style.width = "100%"; return; }
  const lim = Math.max(5, j.limit * (j.method === "compare" ? 2 : 1.1));
  el.style.width = (6 + 89 * (1 - Math.exp(-j.elapsed / (lim * 0.55)))).toFixed(1) + "%";
}
function nowText(j) {
  const last = j.trace && j.trace.length ? j.trace[j.trace.length - 1] : null;
  return (last ? last.text : "เริ่มทำงานแล้ว กำลังอ่านข้อมูล…") + `  ·  ผ่านไป ${Math.round(j.elapsed || 0)} วินาที`;
}
function renderTrace(sel_, t) {
  const el = $(sel_);
  el.innerHTML = t.length ? t.map((x) => `<li><span class="k k-${esc(x.step)}">${STEP[x.step] || x.step}</span>${esc(x.text)} <span class="t">${x.t}s</span></li>`).join("") : '<li class="muted">รอเริ่ม…</li>';
  el.scrollTop = el.scrollHeight;
}
function setSteps(trace, status) {
  let cur = 0;                                   // reading the file
  if (status !== "starting") cur = Math.max(1, ...trace.map((x) => STEP_ORDER.indexOf(x.step)).filter((i) => i >= 0), 1);
  $$("#steps li").forEach((li, i) => {
    li.classList.toggle("done", status === "done" || i < cur);
    li.classList.toggle("on", status !== "done" && i === cur);
  });
}
/* ---------- live popup: the timetable the solver REALLY holds right now (from /api/jobs/{id}/live) ----------
   It opens the moment the button is pressed. Every class in it is a block of the solver's current answer: nothing is invented.
   It walks through the groups one after another and the classes pop into their cells, so the whole college is seen filling up;
   when the solver finds a better answer, the classes that moved pop again. */
const LIVE_STAGE = { first: "ได้ตารางตั้งต้นแล้ว (จัดเร็ว ไล่วิชาที่จัดยากก่อน)", place: "กำลังวางให้ครบ ไม่ให้ครู ห้อง หรือกลุ่มชนกัน",
  polish: "กำลังขัดเกลา: ลดคาบว่างคั่น ไม่เลิกดึก กระจายคาบให้พอดี", final: "ได้ตารางสุดท้ายแล้ว กำลังจัดห้องและตรวจซ้ำ" };
function liveBoard(id) {
  const dlg = $("#livedlg");
  let seq = 0, stop = false, L = null, gi = 0, last = { g: -1, keys: new Set() }, finished = false, cycle = 0;
  const t0 = performance.now();
  $("#lv_title").textContent = "กำลังจัดตาราง"; $("#lv_stage").textContent = "เริ่มแล้ว กำลังอ่านข้อมูล…";
  $("#lv_placed").textContent = "0"; $("#lv_groups").textContent = "0"; $("#lv_sec").textContent = "0.0";
  $("#lv_bar").style.width = "3%"; $("#lv_table").innerHTML = '<p class="lvwait">กำลังเตรียมข้อมูล…</p>';
  $("#lv_gname").innerHTML = "&nbsp;"; $("#lv_gidx").textContent = ""; $("#lv_nat").innerHTML = ""; $("#lv_view").hidden = true; dlg.classList.remove("done");
  if (!dlg.open) dlg.showModal();
  const clock = setInterval(() => { if (!finished) $("#lv_sec").textContent = ((performance.now() - t0) / 1000).toFixed(1); }, 100);
  function table(g) {
    const brk = new Set(L.breaks), at = L.days.map(() => Array(L.periods).fill(null));
    L.blocks.forEach((b) => { if (b[0] === g) at[b[1]][b[2]] = b; });
    const before = last.g === g ? last.keys : null, keys = new Set();
    let h = "<table><thead><tr><th></th>" + L.times.map((t, p) => brk.has(p) ? '<th class="brk">พัก</th>' : `<th>${p + 1}<small>${esc(t)}</small></th>`).join("") + "</tr></thead><tbody>", n = 0;
    L.days.forEach((dn, d) => {
      h += `<tr><th>${esc(dn)}</th>`;
      for (let p = 0; p < L.periods;) {
        const b = at[d][p];
        if (!b) { h += `<td${brk.has(p) ? ' class="brk"' : ""}></td>`; p++; continue; }
        const [code, name] = L.subjects[b[4]], key = `${d},${p},${b[3]},${b[4]},${b[5]}`;
        keys.add(key);
        const pop = !before || !before.has(key);
        h += `<td colspan="${b[3]}" class="on ${hueOf(name)}${pop ? " pop" : ""}" style="--k:${pop ? n++ : 0}"><b>${esc(name)}</b><small>${esc(code)}${L.teachers[b[5]] ? " · " + esc(L.teachers[b[5]]) : ""}</small></td>`;
        p += b[3];
      }
      h += "</tr>";
    });
    $("#lv_table").innerHTML = h + "</tbody></table>";
    $("#lv_gname").textContent = L.groups[g]; $("#lv_gidx").textContent = `กลุ่มที่ ${g + 1} จาก ${L.groups.length}`;
    last = { g, keys };
  }
  /* how natural the board is, counted from the board itself: idle periods between two classes of a group's day, and periods at
     or after 16:00 with the least the data forces (a group with more periods than fit before 16:00 must stay later) */
  function nature() {
    const brk = new Set(L.breaks), days = new Map(), load = new Map();
    L.blocks.forEach((b) => {
      const k = b[0] + "," + b[1]; if (!days.has(k)) days.set(k, new Set());
      for (let p = b[2]; p < b[2] + b[3]; p++) days.get(k).add(p);
      load.set(b[0], (load.get(b[0]) || 0) + b[3]);
    });
    let gaps = 0, late = 0;
    days.forEach((ps) => {
      const a = [...ps], lo = Math.min(...a), hi = Math.max(...a);
      for (let p = lo; p <= hi; p++) if (!brk.has(p) && !ps.has(p)) gaps++;
      if (L.late != null) a.forEach((p) => { if (p >= L.late) late++; });
    });
    let must = 0;
    if (L.late != null) {
      const cap = L.days.length * [...Array(L.late).keys()].filter((p) => !brk.has(p)).length;
      load.forEach((n) => { must += Math.max(0, n - cap); });
    }
    $("#lv_nat").innerHTML = (gaps ? `<span class="warn">คาบว่างคั่น ${gaps} คาบ</span>` : '<span class="ok">✓ ไม่มีคาบว่างคั่น</span>')
      + (L.late != null ? `<span class="${late > must ? "warn" : "ok"}">เรียนหลัง 16:00 ${late} คาบ${must ? ` (ข้อมูลชุดนี้เลี่ยงไม่ได้อย่างน้อย ${must})` : ""}</span>` : "");
  }
  function stats() {
    $("#lv_stage").textContent = LIVE_STAGE[L.stage] || "";
    $("#lv_placed").textContent = `${L.placed}/${L.demand}`; $("#lv_groups").textContent = L.groups.length;
    $("#lv_bar").style.width = Math.max(3, Math.min(L.stage === "final" ? 100 : 92, 100 * L.placed / Math.max(1, L.demand) * (L.stage === "first" ? .6 : L.stage === "place" ? .75 : .9))) + "%";
  }
  function next() {   // the next group, every 1.6 s while the solver works: slow enough to read, the whole college is seen
    if (stop || !L || !L.groups.length || !shown) return;
    gi = (gi + 1) % L.groups.length; table(gi);
  }
  let shown = false;
  (async function tick() {
    if (stop) return;
    try {
      const R = await api(`/api/jobs/${id}/live?seq=${seq}`);
      if (R.changed) {
        L = R; seq = R.seq; stats();
        // a board is drawn from the first one that has every class placed (the solver's own, a fraction of a second later):
        // a half-placed first try would only show classes scattered over the week. From then on every new answer is drawn.
        if (shown || R.placed >= R.demand || R.stage === "final") {
          table(gi); nature();
          if (!shown) { shown = true; cycle = setInterval(next, 1600); }
        } else {
          $("#lv_stage").textContent = `กำลังวางคาบให้ครบ ${R.placed}/${R.demand} คาบ ไม่ให้ครู ห้อง หรือกลุ่มชนกัน`;
        }
      }
      if (R.status !== "running") return;
    } catch (e) { if (!e.lost) return; $("#lv_stage").textContent = LOST_TEXT; setTimeout(tick, LOST_WAIT); return; }
    setTimeout(tick, 250);
  })();
  const close = () => { stop = true; clearInterval(cycle); clearInterval(clock); if (dlg.open) dlg.close(); };
  $("#lv_hide").onclick = close;
  $("#lv_view").onclick = close;
  return {
    finish(j) {   // the job ended: done -> say so and close by itself; cancelled / error -> just close
      finished = true; clearInterval(cycle);
      if (j.status !== "done" && !j.run_id) { close(); return; }
      $("#lv_sec").textContent = (j.elapsed || (performance.now() - t0) / 1000).toFixed(1);
      const check = (j.trace || []).filter((x) => x.step === "check").map((x) => x.text)[0];   // what the separate checker really found
      $("#lv_title").textContent = "จัดตารางเสร็จแล้ว"; $("#lv_stage").textContent = check || (L ? `วางได้ ${L.placed}/${L.demand} คาบ` : "");
      $("#lv_bar").style.width = "100%"; $("#lv_view").hidden = false; dlg.classList.add("done");
      setTimeout(close, 1800);
    },
    close,
  };
}
function watchJob(id, ui) {
  curJob = id; $("#cancel").disabled = false; $("#go").disabled = true;
  const lv = ui.live ? liveBoard(id) : null;   // the popup opens at once
  (async function tick() {
    try {
      const j = await api("/api/jobs/" + id);
      renderTrace(ui.trace, j.trace);
      if (ui.steps) setSteps(j.trace, j.status === "running" ? "running" : (j.status === "done" || j.run_id ? "done" : "running"));
      liveBar(ui.bar, j, j.status === "running");
      if (ui.now) { $(ui.now).textContent = j.status === "running" ? nowText(j) : "เสร็จแล้ว"; $(ui.now).classList.toggle("running", j.status === "running"); }
      if (j.status === "running") { pollTimer = setTimeout(tick, 800); return; }
      if (lv) lv.finish(j);
      $("#go").disabled = false; $("#cancel").disabled = true;
      if (j.status === "error") toast("เกิดข้อผิดพลาด: " + j.error, 8000);
      else if (j.status === "cancelled" && !j.run_id) toast("ยกเลิกแล้ว");
      else if (ui.done) ui.done();
    } catch (e) {
      if (e.lost) { if (ui.now) $(ui.now).textContent = LOST_TEXT; pollTimer = setTimeout(tick, LOST_WAIT); return; }
      if (lv) lv.close(); $("#go").disabled = false; $("#cancel").disabled = true; toast("ติดตามงานไม่ได้: " + e.message, 8000);
    }
  })();
}

/* ---------- schedule page ---------- */
function hueOf(s) { let h = 0; for (const ch of String(s)) h = (h * 31 + ch.charCodeAt(0)) >>> 0; return "h" + (h % 8); }
function cellBlock(c, vw) {
  const a = vw === "group" ? c.teacher : c.group, b = vw === "room" ? c.teacher : c.room;
  return `<div class="blk"><span class="bcode">${esc(c.code)}</span><span class="bname">${esc(c.subject)}</span><span class="bmeta">${esc(a)}</span><span class="bmeta">${esc(b)}</span></div>`;
}
/* a click on a class opens its details (code, name, time, teacher, room, group) */
function showClassInfo(g, td) {
  const d = +td.dataset.d, p = +td.dataset.p, c = g.cells[d] && g.cells[d][p]; if (!c) return;
  const a = (g.times[p] || "").split("-")[0], b = (g.times[p + c.length - 1] || "").split("-")[1], when = `${g.days[d]} ${a}–${b} น.`;
  if (td.closest("dialog")) {   // a timetable inside a window keeps its details in a window on top of it
    $("#cd_code").textContent = c.code || c.course_id; $("#cd_name").textContent = c.subject || "";
    $("#cd_time").textContent = `${when} · ${c.length} คาบ`;
    $("#cd_teacher").textContent = c.teacher || "–"; $("#cd_room").textContent = c.room || "–"; $("#cd_group").textContent = c.group || "–";
    $("#cdlg").showModal(); return;
  }
  const row = (ic, label, v, kind) => `<li><svg aria-hidden="true"><use href="#i-${ic}"/></svg><div><small>${label}</small><b>${esc(v || "–")}</b></div>${v && kind && g.view !== kind ? `<button type="button" class="btn sm" data-sname="${esc(v)}" data-skind="${kind}">ดูตาราง</button>` : ""}</li>`;
  const note = c.makeup ? "คาบชดเชย" : c.substitute ? `สอนแทน ${c.sub_for}` : "";
  sideOpen(c.subject || c.code, `<p class="scode ${hueOf(c.subject)}">${esc(c.code || c.course_id)}${note ? " · " + esc(note) : ""}</p>
    <ul class="sinfo">${row("clock", "เวลา", `${when} (${c.length} คาบ)`)}${row("user", "ครู", c.teacher, "teacher")}${row("door", "ห้อง", c.room, "room")}${row("users", "กลุ่ม", c.group, "group")}</ul>
    ${me && me.role === "admin" ? `<button type="button" class="btn primary" data-sask="${esc(`ย้ายวิชา ${c.subject} ของ ${c.group} วัน${g.days[d].replace(/^วัน/, "")} `)}">ย้ายหรือแก้คาบนี้</button>` : ""}`);
  $$("#grid .sel").forEach((x) => x.classList.remove("sel")); td.classList.add("sel");
  if (td.tagName === "TD" && td.scrollIntoView) td.scrollIntoView({ block: "nearest", inline: "nearest" });
}
$("#sidep").addEventListener("click", async (e) => {
  const n = e.target.closest("[data-sname]"), q = e.target.closest("[data-sask]");
  if (q) { const t = q.dataset.sask; sideClose(); await lcOpen(); $("#lc_text").value = t; $("#lc_text").focus(); return; }
  if (!n) return;
  let l = []; try { l = await api("/api/entities?view=" + n.dataset.skind); } catch { return; }
  const hit = l.find((x) => x.name === n.dataset.sname) || l.find((x) => n.dataset.sname.startsWith(x.name + " + "));   // a class two groups share: the first of them
  if (hit) { sideClose(); openEntity(n.dataset.skind, hit.id); }
});
$("#cd_close").addEventListener("click", () => $("#cdlg").close());
$("#cdlg").addEventListener("click", (e) => { if (e.target === $("#cdlg")) $("#cdlg").close(); });
function wireClassInfo(target) {
  if (target._info) return; target._info = true;
  target.addEventListener("click", (e) => { if (weekEditing(target)) { weekClick(e); return; } const td = e.target.closest("td.cls,.dcard"); if (td && target._g) showClassInfo(target._g, td); });
  target.addEventListener("keydown", (e) => { if (e.key !== "Enter" && e.key !== " ") return; if (weekEditing(target)) { e.preventDefault(); weekClick(e); return; } const td = e.target.closest("td.cls"); if (td && target._g) { e.preventDefault(); showClassInfo(target._g, td); } });
}
/* ---------- a phone shows one day as a list; the whole week stays one tap away ---------- */
const PHONE = matchMedia("(max-width: 640px)");
let dayFull = false, dayAt = null;
const dayMode = () => PHONE.matches && !dayFull;
function renderDay(g, target, vw) {
  const brk = new Set(g.breaks || []), closed = new Set((g.closed || []).map((x) => x.join(","))), n = g.cells.map((r) => r.filter(Boolean).length);
  if (dayAt === null || dayAt >= g.days.length) dayAt = todayIdx() < g.days.length ? todayIdx() : 0;
  const d = dayAt, row = g.cells[d], from = (p) => g.times[p].split("-")[0], to = (p) => g.times[p].split("-")[1];
  let last = -1; row.forEach((c, p) => { if (c) last = p + c.length - 1; });
  let h = "", p = row.findIndex(Boolean);
  while (p >= 0 && p <= last) {
    const c = row[p];
    if (c) {
      h += `<button type="button" class="dcard ${hueOf(c.subject)}" data-d="${d}" data-p="${p}"><span class="dt"><b>${from(p)}</b>${to(p + c.length - 1)}</span><span class="dx"><b>${esc(c.subject || c.code)}</b><small>${esc(vw === "group" ? c.teacher : c.group)}</small><small>${esc(vw === "room" ? c.teacher : c.room)}</small>${c.makeup || c.substitute ? `<em>${c.makeup ? "คาบชดเชย" : "สอนแทน"}</em>` : ""}</span></button>`;
      p += c.length; continue;
    }
    const a = p, lunch = brk.has(p); while (p <= last && !row[p] && brk.has(p) === lunch) p++;
    h += `<p class="dgap">${from(a)}–${to(p - 1)} ${lunch ? "พัก" : closed.has(d + "," + a) ? "ปิดไม่ให้เรียน" : "ว่าง"}</p>`;
  }
  target.innerHTML = `<div class="dtabs" role="tablist" aria-label="เลือกวัน">${g.days.map((x, i) => `<button type="button" role="tab" data-day="${i}" aria-selected="${i === d}"${i === todayIdx() ? ' class="now"' : ""}><b>${esc(x.replace(/^วัน/, "").replace("พฤหัสบดี", "พฤหัสฯ"))}</b><small>${n[i] ? n[i] + " วิชา" : "ว่าง"}</small></button>`).join("")}</div>
    <div class="dlist">${h || '<p class="dfree">วันนี้ไม่มีคาบ</p>'}</div>`.replace("วันนี้ไม่มีคาบ", d === todayIdx() ? "วันนี้ไม่มีคาบ" : `วัน${esc(g.days[d].replace(/^วัน/, ""))}ไม่มีคาบ`);
  $$("[data-day]", target).forEach((b) => b.addEventListener("click", () => { dayAt = +b.dataset.day; sideClose(); renderDay(g, target, vw); $(`[data-day="${dayAt}"]`, target).focus({ preventScroll: true }); }));
}
$$("#daymode button").forEach((b) => b.addEventListener("click", () => { dayFull = b.dataset.m === "full"; $$("#daymode button").forEach((x) => x.setAttribute("aria-pressed", String(x === b))); loadGrid(); }));
PHONE.addEventListener("change", () => { if (document.body.dataset.page === "schedule" && window.hasSchedule) loadGrid(); });
function renderGrid(g, target, vw, editable = false) {
  target._g = g; wireClassInfo(target);
  if (dayMode() && !weekEditing(target) && !target.closest("dialog")) { renderDay(g, target, vw); return; }
  const brk = new Set(g.breaks || []);
  const una = new Set((g.unavailable || []).map((x) => x.join(","))), closed = new Set((g.closed || []).map((x) => x.join(",")));
  // Empty late periods only make every column narrower: show up to the last used period (at least 16:00),
  // unless the user asks for the whole day (or is placing classes by hand into the late periods).
  let lastEnd = 0;
  g.cells.forEach((row) => row.forEach((c, p) => { if (c) lastEnd = Math.max(lastEnd, p + c.length); }));
  const N = window.showAllPeriods ? g.periods.length : Math.min(g.periods.length, Math.max(lastEnd, 8));
  const used = N - brk.size;  // schedulable columns shown
  let h = `<table class="tt" style="min-width:${150 + used * 100 + brk.size * 44}px"><colgroup><col style="width:96px"><col style="width:46px">${g.periods.slice(0, N).map((_, i) => `<col${brk.has(i) ? ' style="width:44px"' : ""}>`).join("")}</colgroup>`;
  h += `<tr><th class="day">วัน</th><th class="pre">ก่อน<br>คาบแรก</th>${g.periods.slice(0, N).map((_, i) => {
    const [a, b] = g.times[i].split("-");
    return brk.has(i) ? `<th class="brkh"><span class="pn">พัก</span><span class="pt">${a}</span></th>` : `<th><span class="pn">${i + 1}</span><span class="pt">${a}–${b}</span>${g.file_no && g.file_no[i] && g.file_no[i] !== i + 1 ? `<small class="fileno">ในไฟล์ ${g.file_no[i]}</small>` : ""}</th>`;
  }).join("")}</tr>`;
  g.days.forEach((dn, d) => {
    h += `<tr><td class="dn">${esc(dn)}</td><td></td>`;
    let p = 0;
    while (p < N) {
      const c = g.cells[d][p];
      if (brk.has(p)) { h += `<td class="brk">พัก</td>`; p++; continue; }
      if (c) {
        h += `<td class="cls ${hueOf(c.subject)}${c.changed ? " wkchg" : ""}${c.makeup ? " wkmk" : ""}${c.substitute ? " wksub" : ""}" colspan="${c.length}" title="${esc([c.makeup ? "คาบชดเชย" : "", c.substitute ? `สอนแทน ${c.sub_for}` : "", c.code, c.subject, c.teacher, c.group, c.room].filter(Boolean).join(" · "))}" tabindex="0" role="button" data-course="${esc(c.course_id)}" data-index="${c.index}" data-d="${d}" data-p="${p}"${editable ? ' draggable="true"' : ""}>${cellBlock(c, vw)}</td>`;
        p += c.length;
      } else { const k = d + "," + p, u = closed.has(k) ? "ปิด" : una.has(k) ? "ไม่ว่าง" : ""; h += `<td class="${u ? "na" : ""}" data-d="${d}" data-p="${p}"${u === "ปิด" ? ' title="ปิดไม่ให้จัดเรียนตามข้อมูลหรือเงื่อนไข"' : ""}>${u}</td>`; p++; }
    }
    h += "</tr>";
  });
  target.innerHTML = h + "</table>";
  if (editable && !target._wired) { wireEditing(target); target._wired = true; }
}

function editMsg(text, kind) { const m = $("#editmsg"); m.textContent = text; m.className = kind || ""; }
function clearSel(root) { sel = null; $$(".pick,.ok-slot", root).forEach((c) => c.classList.remove("pick", "ok-slot")); }
async function selectUnit(td, root) {
  clearSel(root);
  sel = { course_id: td.dataset.course, index: +td.dataset.index };
  td.classList.add("pick");
  try {
    const r = await api(`/api/edit/options?course_id=${encodeURIComponent(sel.course_id)}&index=${sel.index}`);
    r.slots.forEach(([d, s]) => { const c = root.querySelector(`td[data-d="${d}"][data-p="${s}"]:not([data-course])`); if (c) c.classList.add("ok-slot"); });
    editMsg(r.slots.length ? `ย้ายไปได้ ${r.slots.length} ช่อง (สีเขียว)` : "บล็อกนี้ไม่มีช่องที่ย้ายไปได้");
  } catch (e) { editMsg(e.message, "bad"); }
}
async function dropOn(td, root) {
  if (!sel) return;
  try {
    const r = await api("/api/edit/move", { json: { ...sel, day: +td.dataset.d, start: +td.dataset.p } });
    if (!r.ok) { editMsg(r.errors.join(" / "), "bad"); return; }
    editMsg(r.conflicts ? `ย้ายแล้ว แต่ยังมีคาบชนกัน ${r.conflicts}` : "ย้ายแล้ว ไม่มีคาบชนกัน", r.conflicts ? "bad" : "good");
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
$("#printbtn").addEventListener("click", () => window.print());
/* PDF preview: the file is made, shown in a window, and only downloaded when the person presses the button */
let pvUrl = "";
function pvClose() { const d = $("#pvdlg"); if (d.open) d.close(); }
$("#pvdlg").addEventListener("close", () => { $("#pv_frame").removeAttribute("src"); $("#pv_frame").hidden = true; if (pvUrl) { URL.revokeObjectURL(pvUrl); pvUrl = ""; } });
$("#pv_close").addEventListener("click", pvClose);
async function previewPdf(href, name) {
  const d = $("#pvdlg"); if (!d.open) d.showModal();
  $("#pv_title").textContent = "ตัวอย่าง PDF ก่อนดาวน์โหลด · " + name;
  $("#pv_dl").hidden = $("#pv_tab").hidden = true; $("#pv_frame").hidden = true;
  $("#pv_note").hidden = false; $("#pv_note").textContent = "กำลังสร้างตัวอย่าง… (ถ้าเลือก “ทั้งหมด” อาจใช้เวลาสักครู่)";
  try {
    const r = await fetch(href, { credentials: "same-origin" });
    if (!r.ok) { let m = ""; try { m = (await r.json()).detail || ""; } catch { /* not json */ } throw new Error(m || "สร้างตัวอย่างไม่สำเร็จ"); }
    const blob = await r.blob();
    if (pvUrl) URL.revokeObjectURL(pvUrl);
    pvUrl = URL.createObjectURL(blob);
    $("#pv_dl").href = pvUrl; const q = new URL(href, location.origin).searchParams; $("#pv_dl").download = `timetable_${q.get("view") || "group"}${q.get("id") ? "" : "_all"}.pdf`;   // plain letters: some browsers drop Thai letters from a download name $("#pv_tab").href = pvUrl;
    $("#pv_dl").hidden = $("#pv_tab").hidden = false;
    $("#pv_frame").src = pvUrl; $("#pv_frame").hidden = false;
    $("#pv_note").textContent = `ขนาดไฟล์ ${blob.size >= 1048576 ? (blob.size / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(blob.size / 1024)) + " KB"} · ถ้าไม่เห็นตัวอย่าง (บางเบราว์เซอร์/มือถือไม่แสดง PDF ในหน้านี้) กด “เปิดในแท็บใหม่” หรือ “ดาวน์โหลด PDF”`;
  } catch (e) { $("#pv_note").textContent = e.message; toast(e.message, 6000); }
}
[["#xpdf", () => ($("#ent").selectedOptions[0] || {}).textContent || "ที่เปิดอยู่"], ["#xpdfall", () => "ทั้งหมด"]].forEach(([sel, nm]) => $(sel).addEventListener("click", (e) => {
  e.preventDefault(); const m = $("#exportmenu"); if (m) m.open = false; previewPdf($(sel).getAttribute("href"), nm());
}));
$$("#subnav button").forEach((b) => b.addEventListener("click", () => {
  $$("#subnav button").forEach((x) => x.setAttribute("aria-selected", x === b ? "true" : "false"));
  ["grid", "report", "find", "settings"].forEach((s) => { const el = $("#sec-" + s); if (el) el.hidden = s !== b.dataset.s; });
  if (window.hasSchedule === true) setStepper(b.dataset.s === "settings" ? 4 : 5);   // the conditions tab is step 4, the others are viewing
  paintMenu();
}));

/* ---------- the week of one teacher / one group in numbers (home page of a teacher / student, and above the timetable) ---------- */
const todayIdx = () => (new Date().getDay() + 6) % 7;   // the data's day 0 is Monday
function dashTile(ic, n, label, sub) { return `<div class="hstat"><svg aria-hidden="true"><use href="#i-${ic}"/></svg><b>${esc(String(n))}</b><span>${esc(label)}${sub ? `<small>${esc(sub)}</small>` : ""}</span></div>`; }
function renderDash(el, d) {
  const t = d.view === "teacher", lim = d.limits || {};
  const capNote = t && lim.max_per_week ? `ไม่เกิน ${lim.max_per_week} ต่อสัปดาห์` : t && lim.min_per_week ? `อย่างน้อย ${lim.min_per_week} ต่อสัปดาห์` : "";
  const tiles = [
    dashTile("grid", d.periods_week, t ? "คาบสอนต่อสัปดาห์" : "คาบเรียนต่อสัปดาห์", d.demand > d.periods_week ? `ตามหลักสูตร ${d.demand} (ยังวางไม่ครบ)` : capNote),
    dashTile("clock", d.days_used, t ? "วันที่สอน" : "วันที่เรียน", d.busiest ? `หนักสุดวัน${d.busiest}` : ""),
    dashTile(t ? "college" : "user", t ? d.groups : d.teachers, t ? "กลุ่มที่สอน" : "ครูผู้สอน"),
    dashTile("door", d.rooms_used, "ห้องที่ใช้"),
    dashTile("book", d.subjects.length, t ? "วิชาที่สอน" : "วิชาที่เรียน"),
    dashTile("clock", d.idle, "คาบว่างระหว่างวัน", d.first ? `เวลา ${d.first}–${d.last}` : ""),
  ].join("");
  const max = Math.max(1, ...d.per_day);
  const bars = d.days.map((n, i) => `<div class="dbar${i === todayIdx() ? " now" : ""}"><span class="dn">${d.per_day[i]}</span><i style="height:${Math.round(d.per_day[i] / max * 100)}%"></i><span class="dd">${esc(n.replace(/^วัน/, ""))}</span></div>`).join("");
  const today = d.today_name ? (d.today.length ? `<ul class="dtoday">${d.today.map((c) => `<li><b>${esc(c.time)}</b><span>${esc(c.code)} ${esc(c.subject)}</span><small>${esc(c.other)} · ${esc(c.room)}</small></li>`).join("")}</ul>` : `<p class="muted">วัน${esc(d.today_name.replace(/^วัน/, ""))}นี้ไม่มีคาบ</p>`) : '<p class="muted">วันนี้ไม่ใช่วันเรียน</p>';
  const adv = !t && d.advisors && d.advisors.length ? `<p class="muted">ครูที่ปรึกษา: ${esc(d.advisors.join(", "))}${d.size ? ` · นักเรียน ${d.size} คน` : ""}</p>` : "";
  el.innerHTML = `${adv}<div class="hstats">${tiles}</div>
    <div class="dtwo"><div><h4>คาบต่อวัน</h4><div class="dbars" role="img" aria-label="จำนวนคาบแต่ละวัน: ${esc(d.days.map((n, i) => n + " " + d.per_day[i]).join(", "))}">${bars}</div></div>
    <div><h4>วันนี้ (${esc(d.today_name || "–")})</h4>${today}</div></div>
    <details class="dsubj"><summary>${t ? "วิชาที่สอน" : "วิชาที่เรียน"} ${d.subjects.length} วิชา</summary><div class="tablewrap"><table><tr><th>รหัส</th><th>วิชา</th><th>${t ? "กลุ่ม" : "ครู"}</th><th>คาบ</th><th>ห้อง</th></tr>${d.subjects.map((x) => `<tr><td class="mono">${esc(x.code)}</td><td>${esc(x.subject)}</td><td>${esc(x.other)}</td><td class="mono">${x.placed}${x.placed < x.periods ? "/" + x.periods : ""}</td><td>${esc(x.rooms.join(", "))}</td></tr>`).join("")}</table></div></details>`;
}
async function loadDash(el, view, id) {   // false when there is nothing to show (no timetable yet, a room, ...)
  if (!id || (view !== "teacher" && view !== "group")) return false;
  try { renderDash(el, await api(`/api/dashboard?view=${view}&id=${encodeURIComponent(id)}&day=${todayIdx()}`)); return true; } catch { return false; }
}
function foldToggle(btn, body) {   // the overviews start folded; the button opens and closes them
  btn.addEventListener("click", () => { const open = body.hidden; body.hidden = !open; btn.textContent = open ? "ซ่อน" : "แสดง"; btn.setAttribute("aria-expanded", String(open)); });
}
foldToggle($("#hd_toggle"), $("#hd_body"));
/* what was on screen (group / teacher / room, and the words searched for), kept per college and per user in this tab: a refresh comes back to it */
const seenKey = () => "tt_seen_" + collegeId() + "_" + ((me && me.username) || "");
let seenFor = "";   // the college whose remembered view is already on screen (or was overruled by an explicit choice)
function readSeen() { try { return JSON.parse(sessionStorage.getItem(seenKey())) || {}; } catch { return {}; } }
function keepSeen() {
  if (seenFor !== collegeId()) return;   // not restored yet: nothing of this page's to keep
  const o = readSeen(); o.view = view; o.ids = { ...(o.ids || {}), [view]: entId }; o.q = $("#q").value;
  try { sessionStorage.setItem(seenKey(), JSON.stringify(o)); } catch { /* no storage */ }
}
function restoreSeen() {
  if (seenFor === collegeId()) return;
  seenFor = collegeId();
  const o = readSeen();
  if (o.q && !$("#q").value) $("#q").value = o.q;
  if (!["group", "teacher", "room"].includes(o.view) || !(o.ids || {})[o.view]) return;
  view = o.view; entId = o.ids[view];   // one that is gone from the data falls back to the first (loadEntities)
  $$("#vm button").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.v === view)));
}
let whoApplied = "";
function applyWhoView() {   // a teacher / student who picked a name opens that person's own timetable first
  if (!who) return;
  const key = collegeId() + ":" + who.id; if (whoApplied === key) return; whoApplied = key;
  view = who.kind === "teacher" ? "teacher" : "group"; entId = who.kind === "teacher" ? who.id : who.group_id || who.id;
  $$("#vm button").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.v === view)));
}
const isMine = () => !!who && ((who.kind === "teacher" && view === "teacher" && entId === who.id) || (who.kind !== "teacher" && view === "group" && entId === (who.group_id || who.id)));
async function loadEntities() {
  const list = await api(`/api/entities?view=${view}`);
  $("#ent").innerHTML = list.map((e) => `<option value="${esc(e.id)}">${esc(e.name)}</option>`).join("");
  entId = list.length ? (list.find((e) => e.id === entId) ? entId : list[0].id) : ""; $("#ent").value = entId; keepSeen();
}
/* ---------- one calendar week of its own (the main timetable is never changed) ---------- */
let wkDate = "", wkSel = null, wkMode = "", wkLast = null, wkMk = null;
const weekEditing = (target) => target.id === "grid" && !!wkDate && me && me.role === "admin";
function wkMsg(t, k) { const m = $("#wk_msg"); m.textContent = t || ""; m.className = k || ""; }
function wkReset() {
  wkSel = null; wkMode = ""; wkMk = null; $$("#grid .pick,#grid .ok-slot").forEach((c) => c.classList.remove("pick", "ok-slot"));
  ["#wk_move", "#wk_swap", "#wk_sub", "#wk_cancel"].forEach((b) => { $(b).disabled = true; });
  $("#wk_subs").innerHTML = "";
  $("#wk_sel").textContent = "กดที่คาบในตารางด้านบนเพื่อเลือก แล้วเลือกว่าจะย้าย สลับ ให้ครูสอนแทน หรือยกเลิกเฉพาะสัปดาห์นี้";
}
function weekPanel(g) {
  const on = !!wkDate; $("#wkpanel").hidden = !on; wkLast = g;
  wkShowMode(g);
  if (!wkBuilt || on) wkRefresh();
  if (!on) { wkReset(); return; }
  wkReset();
  $("#wk_h").textContent = `ตารางสัปดาห์ ${g.label}`;
  $("#wk_info").textContent = (g.stale ? `มีการแก้ ${g.stale} รายการที่ทำไว้กับตารางชุดก่อน ไม่ได้ใช้กับตารางชุดนี้ · ` : "")
    + "การแก้นี้มีผลเฉพาะสัปดาห์นี้ ตารางหลักไม่เปลี่ยน ส่งออก PDF / Excel / output.csv ยังเป็นตารางหลัก ถ้าจะเอาตารางสัปดาห์นี้ให้ใช้ปุ่ม พิมพ์หน้านี้ (ช่องที่ขอบสีส้มคือคาบที่ไม่ได้อยู่ที่เดิม)";
  const rem = g.removed && g.removed.length ? `<p class="muted">ช่องที่ว่างลงเพราะย้ายหรือยกเลิก: ${g.removed.map((x) => esc(`${g.days[x.day]} คาบ ${x.start + 1} ${x.subject}`)).join(" · ")}</p>` : "";
  $("#wk_list").innerHTML = rem + (g.changes.length ? g.changes.map((c) => `<div class="wkitem${c.applied ? "" : " bad"}"><b>${esc(c.text)}</b>${c.note ? `<span class="muted">· ${esc(c.note)}</span>` : ""}${c.applied ? "" : `<span>ใช้ไม่ได้แล้ว (ไม่ถูกนำไปใช้): ${esc(c.errors.join(" / "))}</span>`}<button class="btn sm out admin-only" type="button" data-wkdel="${esc(c.id)}">ลบการแก้นี้</button></div>`).join("") : '<p class="muted">สัปดาห์นี้ยังไม่มีการแก้</p>');
  $$("#wk_list [data-wkdel]").forEach((b) => b.addEventListener("click", async () => {
    try { await api("/api/week/change/" + encodeURIComponent(b.dataset.wkdel), { method: "DELETE" }); await loadGrid(); } catch (e) { toast(e.message, 6000); }
  }));
  wkOwed();
}
/* คาบค้างสอน: a cancelled class stays here until it is made up (in this week or any other); the make-up obeys every hard rule */
async function wkOwed() {
  const box = $("#wk_owed");
  let r;
  try { r = await api("/api/week/owed"); } catch { box.innerHTML = ""; return; }
  const admin = me && me.role === "admin";
  box.innerHTML = `<h4>คาบค้างสอน (ยกเลิกแล้ว ยังไม่ได้ชดเชย) ${r.owed.length ? `<span class="badge">${r.owed.length}</span>` : ""}</h4>`
    + (r.owed.length ? r.owed.map((o) => `<div class="wkitem"><b>${esc(o.subject)}</b><span>${esc(o.groups)} · ${esc(o.teacher)} · ${o.length} คาบ</span><span class="muted">ยกเลิกสัปดาห์ ${esc(o.label)}${o.note ? " · " + esc(o.note) : ""}</span>${admin ? `<button class="btn sm" type="button" data-wkmk="${esc(o.id)}">ลงชดเชยในสัปดาห์นี้</button>` : ""}</div>`).join("")
      : `<p class="muted">ไม่มีคาบค้างสอน${r.made_up ? ` · ชดเชยแล้ว ${r.made_up} รายการ` : ""}</p>`);
  $$("#wk_owed [data-wkmk]").forEach((b) => b.addEventListener("click", () => wkStartMakeup(r.owed.find((o) => o.id === b.dataset.wkmk))));
}
async function wkStartMakeup(o) {
  if (!o) return;
  if (view !== "group" || entId !== o.group_id) {   // the make-up is placed on the group's own week, so show that group
    view = "group"; $$("#vm button").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.v === "group")));
    entId = o.group_id; await loadEntities(); await loadGrid();
  }
  wkReset(); wkMode = "makeup"; wkMk = o;
  $("#wk_sel").textContent = `ชดเชย: ${o.subject} · ${o.groups} · ${o.length} คาบ (ยกเลิกสัปดาห์ ${o.label})`;
  try {
    const r = await api(`/api/week/makeup-options?week=${wkDate}&of=${encodeURIComponent(o.id)}`);
    // only slots that keep a real day are offered: never an idle gap between classes, never a lone class after 16:00 (the block is never split)
    const good = r.slots.filter((x) => !x[3]), odd = r.slots.length - good.length;
    let shown = 0;
    good.forEach(([d, s]) => { const c = $(`#grid td[data-d="${d}"][data-p="${s}"]:not([data-course])`); if (c) { c.classList.add("ok-slot"); shown++; } });
    const hid = good.length - shown;
    const why = odd ? ` · ไม่เสนออีก ${odd} ช่องที่ทำให้ตารางไม่เป็นธรรมชาติ (มีคาบว่างคั่น หรือเลิกหลัง 16:00)` : "";
    wkMsg(good.length ? `ลงชดเชยได้ ${good.length} ช่อง ทั้งบล็อก ${o.length} คาบติดกัน` + (shown ? ` (สีเขียว ${shown} ช่อง กดช่องที่ต้องการ)` : "") + (hid ? ` · อีก ${hid} ช่องอยู่ในคาบท้ายวันที่ซ่อนไว้ ติ๊ก “แสดงถึง 20:00” เพื่อเห็นทั้งหมด` : "") + why
      : "สัปดาห์นี้ไม่มีช่องที่ลงชดเชยได้โดยไม่ชนใครและตารางยังเป็นธรรมชาติ ลองเลือกสัปดาห์อื่น" + why, good.length ? "" : "bad");
    $("#wk_sel").scrollIntoView({ block: "nearest" });
  } catch (e) { wkMsg(e.message, "bad"); }
}
async function weekSend(body) {
  try {
    const r = await api("/api/week/change", { json: { week: wkDate, note: $("#wk_note").value, ...body } });
    if (!r.ok) { wkMsg(r.errors.join(" / "), "bad"); return; }
    $("#wk_note").value = ""; await loadGrid(); wkMsg("บันทึกแล้ว: " + r.text, "good");
  } catch (e) { wkMsg(e.message, "bad"); }
}
async function weekClick(e) {
  const td = e.target.closest("td"); if (!td) return;
  if (td.dataset.course) {
    if (wkMode === "swap" && wkSel) {
      if (td.dataset.course === wkSel.course_id && +td.dataset.index === wkSel.index) { wkMsg("เลือกคาบเดียวกันไม่ได้", "bad"); return; }
      await weekSend({ kind: "swap", course_id: wkSel.course_id, index: wkSel.index, course_id2: td.dataset.course, index2: +td.dataset.index }); return;
    }
    wkReset(); wkSel = { course_id: td.dataset.course, index: +td.dataset.index }; td.classList.add("pick");
    const c = wkLast.cells[+td.dataset.d][+td.dataset.p];
    $("#wk_sel").textContent = `เลือก: ${c.subject} · ${c.teacher} · ${c.room} (${wkLast.days[+td.dataset.d]} คาบ ${+td.dataset.p + 1})`;
    if (c.substitute || c.makeup) {   // a block that is already a change of this week: undo that change first (in the list below)
      wkMsg(c.substitute ? `คาบนี้ ${c.teacher} สอนแทน ${c.sub_for} อยู่แล้ว ถ้าจะแก้ ให้กด “ลบการแก้นี้” ที่รายการสอนแทนด้านล่างก่อน` : "คาบชดเชยแก้ไม่ได้ ให้ลบการชดเชยแล้วลงใหม่");
      return;
    }
    ["#wk_move", "#wk_swap", "#wk_sub", "#wk_cancel"].forEach((b) => { $(b).disabled = false; }); wkMsg("");
  } else if (wkMode === "move" && wkSel && td.classList.contains("ok-slot")) {
    await weekSend({ kind: "move", ...wkSel, day: +td.dataset.d, start: +td.dataset.p });
  } else if (wkMode === "makeup" && wkMk && td.classList.contains("ok-slot")) {
    await weekSend({ kind: "makeup", of: wkMk.id, day: +td.dataset.d, start: +td.dataset.p });
  }
}
$("#wk_move").addEventListener("click", async () => {
  if (!wkSel) return; wkMode = "move"; $$("#grid .ok-slot").forEach((c) => c.classList.remove("ok-slot"));
  try {
    const r = await api(`/api/week/options?week=${wkDate}&course_id=${encodeURIComponent(wkSel.course_id)}&index=${wkSel.index}`);
    // only places that keep every group's day natural: no idle gap (also on the day it leaves), no lone class after 16:00
    const good = r.slots.filter((x) => !x[3]), odd = r.slots.length - good.length;
    let shown = 0;
    good.forEach(([d, s]) => { const c = $(`#grid td[data-d="${d}"][data-p="${s}"]:not([data-course])`); if (c) { c.classList.add("ok-slot"); shown++; } });
    const hid = good.length - shown;
    const why = odd ? ` · ไม่เสนออีก ${odd} ช่องที่ทำให้ตารางไม่เป็นธรรมชาติ (มีคาบว่างคั่น หรือเลิกหลัง 16:00)` : "";
    wkMsg(good.length ? `ย้ายไปได้ ${good.length} ช่อง` + (shown ? ` (สีเขียว ${shown} ช่อง กดช่องที่ต้องการ)` : "") + (hid ? ` · อีก ${hid} ช่องอยู่ในคาบท้ายวันที่ซ่อนไว้ ติ๊ก “แสดงถึง 20:00” เพื่อเห็นทั้งหมด` : "") + why
      : (r.slots.length ? "คาบนี้ย้ายไปที่ไหนก็ทำให้ตารางไม่เป็นธรรมชาติ ลองสลับกับคาบอื่น หรือยกเลิกแล้วลงชดเชย" : "คาบนี้ไม่มีช่องที่ย้ายไปได้โดยไม่ชนใคร") + why, good.length ? "" : "bad");
  } catch (e) { wkMsg(e.message, "bad"); }
});
/* สอนแทน: the class stays where it is (same day, time, room, group); only the teacher changes, for this week.
   teach.csv first, then the absent teacher's department, then the lightest day; a teacher outside teach.csv only when the admin confirms */
$("#wk_sub").addEventListener("click", async () => {
  if (!wkSel) return; wkMode = "sub"; $$("#grid .ok-slot").forEach((c) => c.classList.remove("ok-slot"));
  const box = $("#wk_subs"); box.innerHTML = "";
  let r;
  try { r = await api(`/api/week/substitute-options?week=${wkDate}&course_id=${encodeURIComponent(wkSel.course_id)}&index=${wkSel.index}`); }
  catch (e) { wkMsg(e.message, "bad"); return; }
  const free = r.candidates.filter((x) => x.ok), busy = r.candidates.filter((x) => !x.ok);
  const when = `${wkLast.days[r.day]} คาบ ${r.start + 1}${r.length > 1 ? `–${r.start + r.length}` : ""}`;
  wkMsg(free.length ? `ครูที่ว่าง ${when} มี ${free.length} คน · เรียงจาก มีสิทธิ์สอนวิชานี้ใน teach.csv > แผนกเดียวกับ ${r.teacher} > วันนั้นสอนน้อย`
    : `ไม่มีครูคนไหนว่าง ${when} · ลองยกเลิกคาบนี้แล้วลงชดเชยแทน`, free.length ? "" : "bad");
  const tag = (x) => (x.rights ? '<span class="badge ok">มีสิทธิ์ใน teach.csv</span>' : '<span class="badge warn">นอก teach.csv</span>')
    + (x.same_dept ? '<span class="badge">แผนกเดียวกัน</span>' : "");
  const row = (x) => `<div class="wkitem${x.ok ? "" : " bad"}"><b>${esc(x.name)}</b>${tag(x)}<span class="muted">${esc(x.dept || "-")} · วันนั้นสอน ${x.day_load} คาบ · สัปดาห์นี้ ${x.week_load} คาบ</span>`
    + (x.ok ? `<button class="btn sm" type="button" data-wksub="${esc(x.teacher_id)}">ให้สอนแทน</button>` : `<span>${esc(x.why.join(" / "))}</span>`) + "</div>";
  box.innerHTML = `<h4>เลือกครูสอนแทน: ${esc(r.subject)} · ${esc(r.group)} · ${when} (แทน ${esc(r.teacher)})</h4>`
    + (free.slice(0, 8).map(row).join("") || "")
    + (free.length > 8 ? `<details><summary>ครูที่ว่างอีก ${free.length - 8} คน</summary>${free.slice(8).map(row).join("")}</details>` : "")
    + (busy.length ? `<details><summary>ครูที่ไม่ว่าง ${busy.length} คน (ดูเหตุผล)</summary>${busy.map(row).join("")}</details>` : "");
  $$("#wk_subs [data-wksub]").forEach((b) => b.addEventListener("click", async () => {
    const x = r.candidates.find((y) => y.teacher_id === b.dataset.wksub);
    if (!x.rights && !confirm(`${x.name} ไม่มีชื่อใน teach.csv สำหรับวิชา ${r.subject}\nยืนยันให้สอนแทนเฉพาะสัปดาห์นี้ใช่หรือไม่? (ตารางหลักและ teach.csv ไม่เปลี่ยน)`)) return;
    await weekSend({ kind: "substitute", ...wkSel, teacher_id: x.teacher_id, confirm_outside: !x.rights });
  }));
  box.scrollIntoView({ block: "nearest" });
});
$("#wk_swap").addEventListener("click", () => { if (wkSel) { wkMode = "swap"; wkMsg("กดคาบอีกคาบที่จะสลับด้วย (ต้องยาวเท่ากัน ห้ามชนใคร และตารางต้องยังเป็นธรรมชาติ ไม่มีคาบว่างคั่น)"); } });
$("#wk_cancel").addEventListener("click", async () => { if (wkSel && confirm("ยกเลิกคาบนี้เฉพาะสัปดาห์นี้ใช่หรือไม่? (ตารางหลักไม่เปลี่ยน)\nคาบนี้จะไปอยู่ในรายการ คาบค้างสอน และลงชดเชยในสัปดาห์ใดก็ได้ภายหลัง")) await weekSend({ kind: "cancel", ...wkSel }); });
/* the week is chosen from a list ("this week", "next week" ...), always a Monday: nobody has to read a date to know what they are looking at */
const WK_MON = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."];
let wkBuilt = false, wkChanged = {};
const wkIso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const wkAdd = (iso, n) => { const d = new Date(iso + "T12:00:00"); d.setDate(d.getDate() + n); return wkIso(d); };
function wkThisMonday() { const d = new Date(); d.setHours(12, 0, 0, 0); d.setDate(d.getDate() - ((d.getDay() + 6) % 7)); return wkIso(d); }
function wkText(mon) {
  const a = new Date(mon + "T12:00:00"), b = new Date(wkAdd(mon, 4) + "T12:00:00");
  const span = a.getMonth() === b.getMonth() ? `${a.getDate()}–${b.getDate()} ${WK_MON[b.getMonth()]}` : `${a.getDate()} ${WK_MON[a.getMonth()]} – ${b.getDate()} ${WK_MON[b.getMonth()]}`;
  const k = Math.round((new Date(mon + "T12:00:00") - new Date(wkThisMonday() + "T12:00:00")) / (7 * 864e5));
  const rel = k === 0 ? "สัปดาห์นี้" : k === 1 ? "สัปดาห์หน้า" : k === -1 ? "สัปดาห์ที่แล้ว" : k > 1 ? `อีก ${k} สัปดาห์` : `${-k} สัปดาห์ที่แล้ว`;
  return `${rel} · ${span} ${b.getFullYear() + 543}` + (wkChanged[mon] ? ` · ✎ แก้ไว้ ${wkChanged[mon]} รายการ` : "");
}
function wkBuild() {
  const sel = $("#wkdate"), now = wkThisMonday(), weeks = new Set();
  for (let i = -2; i <= 15; i++) weeks.add(wkAdd(now, 7 * i));
  Object.keys(wkChanged).forEach((w) => weeks.add(w)); if (wkDate) weeks.add(wkDate);
  sel.innerHTML = [...weeks].sort().map((w) => `<option value="${w}">${esc(wkText(w))}</option>`).join("");
  sel.value = wkDate; wkBuilt = true;
}
async function wkRefresh() {
  try { const r = await api("/api/weeks"); wkChanged = Object.fromEntries((r.weeks || []).map((x) => [x.week, x.changes])); } catch { /* the list still works without the marks */ }
  wkBuild();
}
function wkShowMode(g) {   // one unmistakable answer to "which timetable am I looking at?"
  const on = !!wkDate;
  $$("#wkmode button").forEach((b) => b.setAttribute("aria-pressed", String((b.dataset.m === "week") === on)));
  $("#wkpick").hidden = !on; $("#board").classList.toggle("weekmode", on);
  $("#wkbanner").innerHTML = on
    ? `<span>📅 กำลังดูตารางเฉพาะ ${esc(g && g.label ? "สัปดาห์ " + g.label : wkText(wkDate))}</span><small>ไม่ใช่ตารางหลัก · การแก้มีผลเฉพาะสัปดาห์นี้</small><span class="spacer"></span><button type="button" class="btn sm out" id="wkclear">กลับตารางหลัก</button>`
    : `<span>📌 ตารางหลัก</span><small>แพตเทิร์นที่ซ้ำทุกสัปดาห์ · ตัวที่ส่งออกเป็นไฟล์ · ถ้าจะแก้เฉพาะสัปดาห์ใดสัปดาห์หนึ่ง กด “รายสัปดาห์”</small>`;
  const c = $("#wkclear"); if (c) c.addEventListener("click", () => wkGo(""));
}
function wkGo(mon) { wkDate = mon || ""; wkReset(); wkBuild(); if (view) loadGrid().catch((e) => toast(e.message, 6000)); }
$("#wkdate").addEventListener("change", () => wkGo($("#wkdate").value));
$("#wkthis").addEventListener("click", () => wkGo(wkThisMonday()));
$("#wkprev").addEventListener("click", () => wkGo(wkAdd(wkDate || wkThisMonday(), -7)));
$("#wknext").addEventListener("click", () => wkGo(wkAdd(wkDate || wkThisMonday(), 7)));
$("#viewmenu").addEventListener("click", (e) => { if (e.target.closest(".menu-pop button")) $("#viewmenu").open = false; });
$$("#wkmode button").forEach((b) => b.addEventListener("click", () => wkGo(b.dataset.m === "week" ? (wkDate || wkThisMonday()) : "")));
const kindName = (v, name) => { const k = { group: "กลุ่มเรียน", teacher: "ครู", room: "ห้อง" }[v]; return name.startsWith(k) ? name : `${k} ${name}`; };   // "ห้อง ห้องประชุม" reads twice
let gridMark = null;   // what the chat was asked about: { view, ids, day, periods } -> those free periods are coloured in each of these timetables
function paintMark() {
  if (!gridMark || wkDate || gridMark.view !== view || !gridMark.ids.includes(entId)) return;
  if (dayMode() && dayAt !== gridMark.day) { dayAt = gridMark.day; renderDay($("#grid")._g, $("#grid"), view); }   // the day that was asked about
  let first = null;
  gridMark.periods.forEach((p) => {
    const td = $(`#grid td[data-d="${gridMark.day}"][data-p="${p}"]:not(.cls):not(.na)`);
    if (td) { td.classList.add("lcfree"); td.textContent = "ว่าง"; first = first || td; }
  });
  if (first) { const g = $("#grid"); g.scrollLeft = first.offsetLeft - 140; g.scrollTop = first.offsetTop - 90; }
  showBoard();
}
function showBoard() {   // the timetable right under its toolbar
  const g = $("#grid"), t = $("#sec-grid .toolbar"); if (!g || !g.offsetParent) return;
  const head = document.body.classList.contains("ttfull") ? 0 : $(".bar").offsetHeight;
  window.scrollTo({ top: Math.max(0, g.getBoundingClientRect().top + window.scrollY - head - (t ? t.offsetHeight : 0) - 6) });
}
async function openEntity(v, id, mark) {   // the timetable of one group / teacher / room, from anywhere
  gridMark = mark || null; view = v; entId = id; wkDate = "";
  seenFor = collegeId(); if (who) whoApplied = collegeId() + ":" + who.id;   // an explicit choice wins over what is remembered
  keepSeen();
  $$("#vm button").forEach((x) => x.setAttribute("aria-pressed", x.dataset.v === v ? "true" : "false"));
  const here = document.body.dataset.page === "schedule";
  await openView("timetable");
  if (here) { wkReset(); wkBuild(); await loadEntities(); await loadGrid(); }
  if (!gridMark) showBoard();
}
function ttFull(on) {
  if (document.body.classList.contains("ttfull") === on) return;
  document.body.classList.toggle("ttfull", on);
  $("#ttfull").textContent = on ? "ออกจากเต็มจอ" : "เต็มจอ"; $("#ttfull").setAttribute("aria-pressed", String(on));
  const d = document;
  if (on && d.documentElement.requestFullscreen) d.documentElement.requestFullscreen().catch(() => { /* the page alone fills the window */ });
  else if (!on && d.fullscreenElement) d.exitFullscreen().catch(() => { /* already left */ });
}
$("#ttfull").addEventListener("click", () => ttFull(!document.body.classList.contains("ttfull")));
document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement) ttFull(false); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !document.querySelector("dialog[open]") && $("#lc").hidden) ttFull(false); });
function nameMenu() {   // folded, the words are not on screen: the icon carries the name; open, the words themselves are the name
  const on = document.body.classList.contains("sidefold");
  $$("#menu a[data-v], #menu .mtop").forEach((a) => { const n = a.querySelector(".ml").textContent; if (on) { a.title = n; a.setAttribute("aria-label", n); } else { a.removeAttribute("title"); a.removeAttribute("aria-label"); } });
}
function sideFold(on, keep) {
  document.body.classList.toggle("sidefold", on);
  const b = $("#sidefold"), t = on ? "กางเมนู" : "พับเมนู"; b.setAttribute("aria-expanded", String(!on)); b.title = t; b.querySelector(".ml").textContent = t;
  nameMenu();
  if (keep) try { localStorage.setItem("tt_side_fold", on ? "1" : "0"); } catch { /* no storage */ }
}
$("#sidefold").addEventListener("click", () => sideFold(!document.body.classList.contains("sidefold"), true));
{ let f = false; try { f = localStorage.getItem("tt_side_fold") === "1"; } catch { /* no storage */ } sideFold(f); }
async function loadGrid() {
  sideClose();
  const g = wkDate ? await api(`/api/week/timetable?week=${wkDate}&view=${view}&id=${encodeURIComponent(entId)}`) : await api(`/api/timetable?view=${view}&id=${encodeURIComponent(entId)}`);
  const name = ($("#ent").selectedOptions[0] || {}).textContent || "";
  weekPanel(g);
  $("#gridhead").textContent = wkDate ? `ตาราง${kindName(view, name)} · สัปดาห์ ${g.label}` : isMine()
    ? (who.kind === "teacher" ? `ตารางของ${kindName("teacher", who.name)}` : who.kind === "student" ? `ตารางของ ${who.name} (กลุ่ม ${name})` : `ตารางของกลุ่ม ${name}`)
    : `ตารางสอน${kindName(view, name)}`;
  renderGrid(g, $("#grid"), view, false);  // the system schedules by itself: no hand editing
  paintMark();
  $("#xpdf").href = `/api/export/pdf?view=${view}&id=${encodeURIComponent(entId)}`;
  $("#xpdfall").href = `/api/export/pdf?view=${view}`;
  $("#xxlsx").href = `/api/export/xlsx?style=form&view=${view}&id=${encodeURIComponent(entId)}`;
  $("#xxlsxall").href = `/api/export/xlsx?style=form&view=${view}`;
  $$('#exportmenu a[href^="/api/export"]').forEach((a) => {   // in a week of its own every file is that week's; output.csv is only for the main timetable
    const u = new URL(a.getAttribute("href"), location.origin); u.searchParams.delete("week"); if (wkDate) u.searchParams.set("week", wkDate); a.setAttribute("href", u.pathname + u.search);
  });
  $("#xofficial").classList.toggle("wkhide", !!wkDate);
  fixExportLinks();
}
/* "complete" means every period was placed AND no input row was skipped on reading (the verifier's coverage check agrees) */
function completeness(rep) {
  const m = rep.metrics, cov = rep.verification.checks.find((c) => c.key === "coverage"), skipped = m.skipped_rows || 0;
  return { full: m.placed_periods >= m.demand_periods && (!cov || cov.ok) && !skipped, skipped };
}
let schedBusy = 0;
async function loadSchedule() {
  schedBusy++;
  try {
    await loadScheduleInner();
    await syncStepLocks();
    if (collegeId()) loadOverview();   // the college card in the menu follows the timetable that was just made or changed
    if (pendingStep) {
      const n = pendingStep, t = pendingTab; pendingStep = 0; pendingTab = "";
      if (!stepLocked(n)) { applyStep(n); if (t) goTab(t); }
    }
  } finally { schedBusy--; }
  paintMenu();
}
async function loadScheduleInner() {
  document.body.classList.remove("reviewing");
  let rep;
  try { rep = await api("/api/report"); } catch {
    let st = null; try { st = await api("/api/status"); } catch { /* ignore */ }
    if (st && st.has_problem && me.role === "admin") { setSetupMode(true); await loadConditions(); return; }
    $("#noschedule").hidden = false; $("#schedbody").hidden = true; return;
  }
  const wasSetup = document.body.classList.contains("presched"); if (wasSetup) setSetupMode(false);
  window.hasSchedule = true;   // a timetable exists (a fresh page load used to leave this unset, so the step functions did nothing)
  hidePrep();
  let off = false, sec = false;
  try { const st = await api("/api/status"); off = !!st.official; sec = !!st.sections; } catch { /* ignore */ }
  // each competition format has its own result file
  const file = sec ? { url: "/api/export/sections", name: "timetable_result.csv" } : { url: "/api/export/official", name: "output.csv" };
  $("#xofficial").hidden = !(off || sec); $("#xofficial").href = file.url; $("#xofficial").textContent = sec ? "timetable_result.csv (ไฟล์ผลลัพธ์แบบตอนเรียน)" : "output.csv (รูปแบบมาตรฐาน)";
  $("#outdl").href = file.url; $("#outdl").setAttribute("download", file.name); $("#outdl").dataset.file = file.name;
  paintReady(rep, off || sec);
  $("#noschedule").hidden = true; $("#schedbody").hidden = false;
  const m = rep.metrics, v = rep.verification;
  const { full, skipped } = completeness(rep);
  const hardChecks = v.checks.filter((c) => c.key !== "coverage" && !c.na && !c.partial), hardOk = hardChecks.filter((c) => c.ok).length, hardAll = hardChecks.length;
  const missingN = Math.max(0, m.demand_periods - m.placed_periods), shortfall = rep.shortfall || [];
  const cantCheck = v.checks.filter((c) => c.na || c.partial).map((c) => c.key === "room_fit" ? "ตรวจความจุห้องไม่ได้" : `ตรวจ${c.label}ไม่ได้`);
  const named = shortfall.slice(0, 2).map((s) => `${s.subject} (${s.group})${s.placed ? ` ขาด ${s.missing} คาบ` : " หายทั้งวิชา"}`).join(" · ") + (shortfall.length > 2 ? ` และอีก ${shortfall.length - 2} วิชา` : "");
  const headline = [v.conflicts ? `พบคาบชน ${v.conflicts} จุด` : "ไม่พบคาบชน", missingN ? `ขาด ${missingN} คาบ` : skipped ? `ข้ามตอนอ่านไฟล์ ${skipped} รายการ` : "วางครบทุกคาบ", ...cantCheck].join(" · ");
  const headLevel = v.conflicts || missingN ? "bad" : cantCheck.length || skipped ? "warn" : "";
  $("#sum").innerHTML = [
    [headLevel, headLevel ? "!" : "✓", headline, (named ? `วิชาที่ได้รับผลกระทบ: ${named} · ` : "") + `ผ่านเงื่อนไขบังคับที่ตรวจได้ ${hardOk}/${hardAll} ข้อ` + (hardOk === hardAll && v.ok ? "" : " · ยังมีข้อที่ไม่ผ่าน ดูเมนู วิเคราะห์ผล › ผลตรวจตามเกณฑ์")],
    full ? ["", "✓", `วางครบ ${m.demand_periods.toLocaleString()} คาบ`, "ทุกวิชามีคาบครบตามหลักสูตร"] : shortfall.length ? ["bad", "!", `วางได้ ${m.placed_periods.toLocaleString()} จาก ${m.demand_periods.toLocaleString()} คาบ`, shortfall.filter((s) => !s.placed).length ? `มี ${shortfall.filter((s) => !s.placed).length} วิชาที่ไม่มีในตารางเลย: ${shortfall.filter((s) => !s.placed).slice(0, 3).map((s) => `${s.subject} (${s.group})`).join(", ")}` : "ที่เหลือมีสาเหตุบอกไว้ในหมวดรายงาน"] : skipped ? ["warn", "!", `ยังไม่ครบ: ข้ามตอนอ่านไฟล์ ${skipped} รายการ`, "รายการที่ข้ามไม่อยู่ในตาราง ดูที่เมนู วิเคราะห์ผล › ผลตรวจตามเกณฑ์"] : ["warn", "!", `วางได้ ${m.placed_periods.toLocaleString()} จาก ${m.demand_periods.toLocaleString()} คาบ`, "ที่เหลือมีสาเหตุบอกไว้ในหมวดรายงาน"],
    ["", "⏱", m.latest_end ? `เลิกช้าสุด ${m.latest_end} น.` : "เลิกช้าสุด –", m.late_group_days ? `${m.late_group_days} วันเรียนของกลุ่มเลิกหลัง 16:00${m.late_forced_min ? " (เลี่ยงไม่ได้อย่างน้อย " + m.late_forced_min + ")" : ""}` : "ไม่มีวันเรียนที่เลิกหลัง 16:00"],
  ].map(([c, ic, t, s]) => `<div class="sumi ${c}"><i>${ic}</i><div><b>${esc(t)}</b><span>${esc(s)}</span></div></div>`).join("");
  if (missingN && me && me.role === "admin" && $("#lc").hidden) {   // (the open chat offers it itself, with a button) an incomplete timetable is never left silent: the method is offered once for each timetable
    let seen = ""; try { seen = sessionStorage.getItem("tt_sf_offered") || ""; sessionStorage.setItem("tt_sf_offered", String(rep.run.id)); } catch { /* ignore */ }
    if (seen !== String(rep.run.id)) setTimeout(() => openShortfall(), 500);
  }
  $("#vstats").innerHTML = [
    [v.conflicts, "คาบที่ชนกัน", v.conflicts ? "bad" : "ok"],
    [`${m.placed_periods}/${m.demand_periods}`, "คาบที่วางได้", m.placed_periods < m.demand_periods ? "bad" : "ok"],
    [m.room_utilization_pct + "%", "อัตราใช้ห้อง"], [m.idle_periods, "คาบว่างของกลุ่มรวม"],
    [`${m.late_group_days}/${m.group_days}`, m.late_forced_min ? `วันที่เลิกดึก (เลี่ยงไม่ได้อย่างน้อย ${m.late_forced_min})` : "วันที่เลิกหลัง 16:00"],
    [m.avg_teacher_per_day, "คาบ/วัน ครูเฉลี่ย"], [rep.run.seconds + " วิ", "เวลาคำนวณ"],
  ].map(([b, k, c]) => `<div class="kpi ${c || ""}"><b>${esc(b)}</b><span>${k}</span></div>`).join("");
  $("#checks").innerHTML = v.checks.map((c) => `<div class="check"><span class="pill ${c.na || c.partial ? "warn" : c.ok ? "ok" : "bad"}">${c.na ? "ตรวจไม่ได้" : c.partial ? (c.ok ? "ตรวจได้บางส่วน" : c.count) : c.ok ? "ผ่าน" : c.count}</span><span>${esc(c.label)}</span></div>` +
    (c.ok ? "" : `<details open><summary>รายละเอียด</summary>${c.details.slice(0, 8).map((d) => `<div>${esc(d)}</div>`).join("")}</details>`)).join("");
  $("#unplaced").innerHTML = rep.unplaced.length ? `<h4 style="margin:14px 0 8px">วางไม่ได้ ${rep.unplaced.length} บล็อก พร้อมสาเหตุ</h4>` +
    rep.unplaced.slice(0, 20).map((u) => `<div class="msg w"><b>${esc(u.subject)}</b> · ${esc(u.group)} · ${esc(u.teacher)} · ${u.length} คาบ<small>${esc(u.reasons.join(" / "))}</small></div>`).join("") : "";
  renderCompare(rep.comparison);
  renderTests(rep); renderRubric(rep.rubric);
  await loadWho(); applyWhoView(); restoreSeen();
  await loadEntities(); await loadGrid(); doSearch();
  if (wasSetup) goTab("grid");
  setStepper($("#exportmenu").open ? 6 : 5);   // looking at a finished timetable
}
$$("#vm button").forEach((b) => b.addEventListener("click", async () => {
  view = b.dataset.v; $$("#vm button").forEach((x) => x.setAttribute("aria-pressed", x === b ? "true" : "false")); entId = (readSeen().ids || {})[view] || ""; await loadEntities(); await loadGrid();
}));
$("#ent").addEventListener("change", (e) => { entId = e.target.value; keepSeen(); loadGrid(); });
$("#allperiods").addEventListener("change", (e) => { window.showAllPeriods = e.target.checked; loadGrid(); });
let st; $("#q").addEventListener("input", () => { clearTimeout(st); st = setTimeout(doSearch, 250); });
async function doSearch() {
  keepSeen();
  try {
    const rows = await api("/api/search?q=" + encodeURIComponent($("#q").value));
    $("#qres").innerHTML = rows.length ? `<table><tr><th>วัน</th><th>คาบ</th><th>รหัสวิชา</th><th>วิชา</th><th>กลุ่ม</th><th>ครู</th><th>ห้อง</th></tr>` +
      rows.map((r) => `<tr><td>${esc(r["วัน"])}</td><td class="mono">${r["คาบเริ่ม"]}–${r["คาบสุดท้าย"]}</td><td class="mono">${esc(r["รหัสวิชา"])}</td><td>${esc(r["วิชา"])}</td><td>${esc(r["กลุ่มเรียน"])}</td><td>${esc(r["ครู"])}</td><td>${esc(r["ห้อง"])}</td></tr>`).join("") + "</table>"
      : '<p class="muted">ไม่พบรายการ</p>';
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
    $("#sres").innerHTML = `<h4 style="margin-bottom:10px">${esc(r.student.name)} <span class="muted">กลุ่ม ${esc(r.group)}</span></h4>${(r.extra || []).length ? `<p class="muted" style="margin:0 0 10px">ลงเรียนเพิ่ม: ${r.extra.map(esc).join(", ")}</p>` : ""}<div class="board" style="margin:0"><div class="tablewrap" id="sgrid"></div></div>`;
    renderGrid(r.grid, $("#sgrid"), "group");
  } catch (e) { $("#sres").innerHTML = `<div class="msg">${esc(e.message)}</div>`; }
}
$("#sgo").addEventListener("click", studentLookup);
$("#sid").addEventListener("keydown", (e) => e.key === "Enter" && studentLookup());

/* ---------- the printed form's header (college, term, signatories): typed once, used by every PDF ---------- */
const MD_LABEL = { college: "ชื่อสถานศึกษา", term: "ภาคเรียน", year: "ปีการศึกษา", table_no: "ตารางที่", date_from: "วันที่เริ่ม (เช่น 19/10/2569)", date_to: "วันที่สิ้นสุด (เช่น 20/02/2570)",
  sign1_name: "ผู้ลงนาม 1 ชื่อ", sign1_title: "ผู้ลงนาม 1 ตำแหน่ง (ว่าง = หัวหน้าแผนกวิชา…)", sign2_name: "ผู้ลงนาม 2 ชื่อ", sign2_title: "ผู้ลงนาม 2 ตำแหน่ง (ว่าง = หัวหน้างานพัฒนาหลักสูตรฯ)",
  sign3_name: "ผู้ลงนาม 3 ชื่อ", sign3_title: "ผู้ลงนาม 3 ตำแหน่ง (ว่าง = รองผู้อำนวยการฝ่ายวิชาการ)", sign4_name: "ผู้ลงนาม 4 ชื่อ", sign4_title: "ผู้ลงนาม 4 ตำแหน่ง (ว่าง = ผู้อำนวยการวิทยาลัย)" };
async function openMeta() {
  let d; try { d = await api("/api/report/meta"); } catch (e) { toast(e.message); return; }
  $("#md_fields").replaceChildren(...d.fields.map((k) => { const l = document.createElement("label"); l.textContent = MD_LABEL[k] || k; const i = document.createElement("input"); i.id = "md_" + k; i.maxLength = 120; i.value = d.meta[k] || ""; l.append(i); return l; }));
  $("#md_logo_state").textContent = d.logo === "custom" ? "ใช้ตราที่อัปโหลดไว้" : d.logo === "matched" ? "ใช้ตราของวิทยาลัยที่ระบบมีอยู่แล้ว (จับคู่ตามชื่อ)" : d.logo === "default" ? "ใช้ตราเริ่มต้น (สำนักงานคณะกรรมการการอาชีวศึกษา)" : "ไม่มีตรา";
  $("#md_font").textContent = d.font === "Sarabun" ? "ฟอนต์ของ PDF: Sarabun (ฟอนต์สำรอง ไม่พบไฟล์ TH Sarabun)" : `ฟอนต์ของ PDF: ${d.font.replace(/\.ttf$/i, "")}`;
  $("#metadlg").showModal();
}
$("#metabtn").addEventListener("click", (e) => { e.preventDefault(); $("#exportmenu").open = false; openMeta(); });
$("#md_close").addEventListener("click", () => $("#metadlg").close());
$("#md_save").addEventListener("click", async () => {
  const body = {}; $$("#md_fields input").forEach((i) => { body[i.id.slice(3)] = i.value; });
  try { await api("/api/report/meta", { method: "PUT", json: body }); toast("บันทึกหัวกระดาษแล้ว PDF ที่ส่งออกต่อไปจะใช้ค่านี้"); $("#metadlg").close(); } catch (e) { toast(e.message, 6000); }
});
$("#md_logo").addEventListener("change", async (e) => {
  const f = e.target.files[0]; if (!f) return;
  const fd = new FormData(); fd.append("file", f);
  try { await api("/api/report/logo", { method: "POST", body: fd }); $("#md_logo_state").textContent = "ใช้ตราที่อัปโหลดไว้"; } catch (er) { toast(er.message, 6000); }
  e.target.value = "";
});
$("#md_logo_del").addEventListener("click", async () => { try { await api("/api/report/logo", { method: "DELETE" }); $("#md_logo_state").textContent = "กลับไปใช้ตราเริ่มต้น"; } catch (er) { toast(er.message); } });

/* ---------- the optional settings card (step 3): what can be set, its current state, one button each ---------- */
const UNSPEC_HINT = {
  unspecified_times: "เพิ่มคอลัมน์ เวลาไม่ว่าง หรือ เวลาไม่สะดวก ใน teacher.csv หรือพิมพ์ที่เมนู จัดตาราง › เงื่อนไข เช่น “ครูสมศรี ไม่ว่างบ่ายวันศุกร์”",
  unspecified_hours: "เพิ่มคอลัมน์ ชั่วโมงสอน (เช่น 18-24) ใน teacher.csv หรือพิมพ์ เช่น “ครูทุกคนต้องสอนอย่างน้อย 18 ชั่วโมง”",
  unspecified_teacher_day: "เพิ่มคอลัมน์ ชั่วโมงสูงสุดต่อวัน ใน teacher.csv หรือพิมพ์ เช่น “ครูวิชัย สอนไม่เกิน 4 คาบต่อวัน”",
  unspecified_role: "เพิ่มคอลัมน์ ตำแหน่ง และ แผนก ใน teacher.csv หรือพิมพ์ เช่น “ครูสมศรีเป็นหัวหน้าแผนก”",
  unspecified_rooms: "เพิ่มคอลัมน์ ความจุ และ ประเภท ใน room.csv",
  unspecified_room_kind: "เพิ่มคอลัมน์ ห้องเรียน ใน subject.csv หรือพิมพ์ เช่น “วิชาการเขียนโปรแกรม ต้องเรียนห้องคอมพิวเตอร์”",
  unspecified_advisor: "เพิ่มคอลัมน์ advisor ใน student_group.csv หรือพิมพ์ เช่น “ครูสมศรีเป็นครูที่ปรึกษากลุ่ม G1”",
};
async function renderOptCard(d) {
  const box = $("#opt_card"); if (!box) return;
  let meta = {}, logo = "none";
  try { const m = await api("/api/report/meta"); meta = m.meta || {}; logo = m.logo; } catch { /* the card still shows the rest */ }
  const filled = Object.keys(meta).length;
  const st = d.settings || {}, src = st.sources || {};
  const unspec = ((d.fixes && d.fixes.info) || []).filter((x) => String(x.kind).startsWith("unspecified"));
  const row = (title, sub, status, btn) => `<div class="optrow"><div><b>${title} <span class="opt">ไม่บังคับ</span></b>${sub ? `<small>${sub}</small>` : ""}${status}</div>${btn}</div>`;
  const brk = (st.break || []).length ? st.break.map((b) => "คาบ " + b).join(", ") : "ไม่มีคาบพัก";
  const gridLines = `<ul><li>คาบพัก: <b>${esc(brk)}</b> <em>(${esc(src.break || "")})</em></li><li>จำนวนคาบสูงสุดต่อวันของกลุ่มเรียน: <b>${st.cap ? st.cap + " คาบ" : "ไม่จำกัด"}</b> <em>(${esc(src.cap || "")})</em></li><li>จำนวนคาบติดกันสูงสุดของหนึ่งช่วงเรียน: <b>${st.block ?? "-"} คาบ</b> <em>(${esc(src.block || "")})</em></li><li>แบ่งวิชาเช้า/บ่ายในวันเดียวกัน: <b>${st.split ? "เปิด" : "ปิด"}</b> <em>(${esc(src.split || "นโยบายของระบบ")})</em></li><li>วิชายาวกว่าช่วงเช้า เรียนวันเดียวกันคร่อมพักเที่ยง: <b>${st.lunch ? "เปิด" : "ปิด"}</b> <em>(${esc(src.lunch || "นโยบายของระบบ")})</em></li></ul>`;
  box.innerHTML = `<h4 id="opt_title">ตั้งค่าเพิ่มเติม <span class="opt">ไม่บังคับ</span></h4>
    <p>ระบบใช้ค่ามาตรฐานอยู่แล้ว สามารถข้ามส่วนนี้และคลิกถัดไปได้ ตั้งค่าเฉพาะเมื่อต้องการ</p>`
    + row("หัวกระดาษของตารางพิมพ์ (PDF / Excel)", "ชื่อสถานศึกษา ภาคเรียน ปีการศึกษา วันที่ ผู้ลงนาม และตรา (ตราเริ่มต้นคือของสำนักงานคณะกรรมการการอาชีวศึกษา เปลี่ยนได้) ใช้กับตารางสอนที่ส่งออก",
        filled || logo === "custom" ? `<span class="st2 done">กรอกแล้ว ${filled} รายการ${logo === "custom" ? " และเปลี่ยนตราแล้ว" : ""}</span>` : '<span class="st2 todo">ยังไม่ได้กรอก (ช่องว่างจะพิมพ์ว่างให้เขียนด้วยมือ)</span>',
        `<button class="btn sm out" type="button" data-opt="meta">กรอกข้อมูล</button>`)
    + row("ค่าของตารางเวลา", "ค่าที่ระบบใช้อยู่ในขณะนี้และที่มาของค่า", gridLines,
        st.editable ? `<button class="btn sm out" type="button" data-opt="grid">เปลี่ยนค่า</button>` : `<small class="muted">แก้ไขในไฟล์ต้นฉบับ</small>`)
    + (unspec.length ? row("ข้อมูลที่ไฟล์ไม่ได้ระบุ", "ระบบถือว่าไม่มีข้อจำกัดในเรื่องเหล่านี้ ระบุเพิ่มได้ตามวิธีด้านล่าง",
        `<ul>${unspec.map((x) => `<li>${esc(x.message.split(" → ")[0])} <em>${esc(UNSPEC_HINT[x.kind] || "")}</em></li>`).join("")}</ul>`, "") : "")
    + row("เงื่อนไขเพิ่มเติมและความต้องการ", "เช่น ครูไม่ว่างบางช่วง ห้องปิดใช้ ล็อกเวลาเรียนของวิชา หรือความต้องการที่ไม่บังคับ (ไม่ให้เรียนเกิน 17:00)",
        window._conds ? `<span class="st2 done">ตั้งแล้ว ${window._conds} รายการ</span>` : '<span class="st2 todo">ยังไม่ได้ตั้ง</span>',
        `<button class="btn sm out" type="button" data-opt="cond">ไปที่เมนู จัดตาราง › เงื่อนไข</button>`);
  box.querySelector('[data-opt="meta"]').addEventListener("click", openMeta);
  const g = box.querySelector('[data-opt="grid"]'); if (g) g.addEventListener("click", () => openGridSettings(st));
  box.querySelector('[data-opt="cond"]').addEventListener("click", () => { if (stepInfo.stop) { toast("ระบบหยุดการทำงานเนื่องจากข้อมูลมีปัญหาร้ายแรง ให้แก้ไขไฟล์ก่อน", 6000); return; } showPrep(4); });
}
function openGridSettings(st) {
  const set = (mode, input, auto, value) => { $(mode).value = auto; $(input).value = value; const sync = () => { $(input).hidden = $(mode).value !== "custom"; }; $(mode).onchange = sync; sync(); };
  const bySrc = (k) => (st.sources[k] || "").startsWith("ไฟล์ตั้งค่า");
  set("#sd_break_mode", "#sd_break", bySrc("break") ? ((st.break || []).length ? "custom" : "none") : "default", (st.break || []).join(","));
  set("#sd_cap_mode", "#sd_cap", bySrc("cap") ? (st.cap ? "custom" : "none") : "default", st.cap || "");
  set("#sd_block_mode", "#sd_block", bySrc("block") ? "custom" : "default", st.block || "");
  $("#sd_split").value = st.split ? "on" : "default";
  $("#sd_lunch").value = st.lunch ? "default" : "off";
  const lock = st.break_from_column;
  $("#sd_break_mode").disabled = $("#sd_break").disabled = !!lock;
  $("#sd_note").textContent = (lock ? "คาบพักถูกกำหนดจากคอลัมน์ในไฟล์ timeslot.csv จึงเปลี่ยนที่นี่ไม่ได้ " : "") + `ตารางนี้มี ${st.periods} คาบต่อวัน ช่วงต่อเนื่องที่ยาวที่สุดคือ ${st.longest_run} คาบ`;
  $("#setdlg").showModal();
}
$("#sd_close").addEventListener("click", () => $("#setdlg").close());
$("#sd_save").addEventListener("click", async () => {
  const body = {};
  const pick = (mode, input, key, parse) => { const m = $(mode).value; if ($(mode).disabled) return; body[key] = m === "default" ? "default" : m === "none" ? "none" : parse($(input).value); };
  pick("#sd_break_mode", "#sd_break", "break", (v) => v.trim());
  pick("#sd_cap_mode", "#sd_cap", "cap", (v) => v.trim());
  pick("#sd_block_mode", "#sd_block", "block", (v) => v.trim());
  body.split = $("#sd_split").value === "on" ? "on" : "default";
  body.lunch = $("#sd_lunch").value === "off" ? "off" : "default";
  const hasWork = window.hasSchedule === true || condCount() > 0;
  if (!confirm("ต้องการบันทึกค่านี้และอ่านไฟล์ทั้งหมดใหม่ใช่หรือไม่?" + (hasWork ? "\n\nเงื่อนไขที่ตั้งไว้และตารางสอนเดิมจะถูกล้าง เนื่องจากเป็นของข้อมูลชุดเก่า" : ""))) return;
  $("#sd_save").disabled = true;
  try {
    await api("/api/settings", { method: "PUT", json: body });
    $("#setdlg").close(); toast("บันทึกค่าแล้ว ระบบอ่านไฟล์ทั้งหมดใหม่" + (hasWork ? " (เงื่อนไขและตารางสอนเดิมถูกล้าง)" : ""), 6000);
    await afterFileEdit(); showPrep(3); loadPrep();   // stay where the person was
  } catch (e) { toast(e.message, 8000); } finally { $("#sd_save").disabled = false; }
});

/* ---------- advanced: rerun, rules, assistant, compare ---------- */
$("#go").addEventListener("click", async () => {
  const body = { method: $("#alg").value, seed: +$("#seed").value, time_limit: $("#tl").value ? +$("#tl").value : null, quality: $("#quality").value, deterministic: $("#det").checked };
  try {
    let r;
    try { r = await api("/api/generate", { json: body }); }
    catch (e) {
      // first timetable with known problems in the files: never silent, one explicit "go on anyway"
      if (!/^พบปัญหา/.test(e.message) || !confirm(e.message + "\n\nต้องการจัดต่อโดยข้ามรายการที่ผิดใช่หรือไม่?")) throw e;
      r = await api("/api/generate", { json: { ...body, ack: true } });
    }
    $("#runbox2").hidden = false; $("#runbox2").scrollIntoView({ behavior: "smooth", block: "center" }); renderTrace("#trace2", []); watchJob(r.job_id, { bar: "#jbar2", trace: "#trace2", now: "#nowline2", live: "#live2", done: () => { toast("จัดตารางเสร็จแล้ว"); loadSchedule(); } });
  } catch (e) { toast(e.message, 8000); }
});
$("#cancel").addEventListener("click", async () => { if (curJob) { try { await api(`/api/jobs/${curJob}/cancel`, { method: "POST" }); toast("กำลังยกเลิก…"); } catch (e) { toast(e.message); } } });
function renderCompare(list) {
  const NAME = { greedy: "Greedy (baseline)", ga: "Genetic Algorithm", cpsat: "CP-SAT" };
  $("#cmppanel").hidden = !(list && list.length > 1);
  $("#compare").innerHTML = list && list.length > 1 ? `<table><tr><th>วิธี</th><th>วางได้</th><th>ชนกัน</th><th>คะแนนโทษ (ต่ำ = ดี)</th><th>เวลา</th></tr>` +
    list.map((c) => `<tr><td>${NAME[c.method] || c.method}${c.fallback ? "<small class=\"muted\"> หาไม่ทันเวลา ใช้ผลของ Greedy แทน</small>" : ""}${c.used ? ' <span class="pill ok">ตารางที่ใช้</span>' : ""}</td><td class="mono">${c.placed}/${c.demand}</td><td><span class="pill ${c.conflicts ? "bad" : "ok"}">${c.conflicts}</span></td><td class="mono">${c.soft}</td><td class="mono">${c.seconds}s</td></tr>`).join("") + "</table>"
    : '<p class="muted" style="margin:0">เลือกวิธี “เทียบทุกวิธี” แล้วจัดตารางใหม่ เพื่อดูตารางนี้</p>';
  $("#compare2").innerHTML = list && list.length > 1 ? $("#compare").innerHTML : "";
}
async function loadRules() {
  try {
    const r = await api("/api/rules");
    $("#hardlist").innerHTML = r.hard.map((h) => `<li><span class="pill bad">${h.id}</span><span class="grow">${esc(h.text)}</span></li>`).join("");
    $("#softlist").innerHTML = (r.soft || []).filter((s) => s.weight > 0).sort((a, b) => b.weight - a.weight).map((s) => `${esc(s.text)} <b>(${s.weight})</b>`).join(" · ") || "ไม่มี";
  } catch { /* ignore */ }
}
async function loadLlm() {
  try {
    const st = await api("/api/assistant/status");
    $("#llmmode").textContent = st.llm ? `LLM (${st.model})` : "ใช้ตัวอ่านภาษาไทยในตัว (LLM ปิดอยู่)";
    $("#ai_chips").innerHTML = (st.examples || []).map((t) => `<button class="chip" type="button">${esc(t)}</button>`).join("");
    $$("#ai_chips .chip").forEach((c) => c.addEventListener("click", () => { $("#ai_text").value = c.textContent; $("#ai_text").focus(); }));
  } catch { /* ignore */ }
}
/* ---------- the four checks the competition asks for ---------- */
const RUB = { ok: ["ok", "ไม่ละเมิด"], violate: ["bad", "ละเมิด"], na: ["warn", "ตรวจไม่ได้"] };
function renderRubric(rb) {
  const box = $("#rubric"), sum = $("#rub_sum");
  if (!rb || !rb.items || !rb.items.length) { $("#rubricpanel").hidden = true; return; }
  $("#rubricpanel").hidden = false;
  const s = rb.summary, judge = rb.items[0].src === "validator", sec = rb.items[0].src === "sections";
  const head = $("#rubricpanel h3"); if (head) head.textContent = judge ? "ตรวจตามตัวตรวจของกรรมการ (AI Timetable Validator)" : sec ? "ตรวจตามกติกาชุดตอนเรียน (H1–H12 และ S1–S3)" : "ตรวจตามเงื่อนไขมาตรฐาน 17 ข้อ";
  if (sec) sum.textContent = `ผ่าน ${s.ok} ข้อ · ไม่ผ่าน ${s.violated} ข้อ จากทั้งหมด ${s.total} ข้อ · ตรวจจากไฟล์ที่อัปโหลดกับไฟล์ผลลัพธ์โดยตรง (ข้อ S เป็นข้อควรทำ ไม่ใช่ข้อบังคับ)`;
  else if (judge) sum.textContent = `ผ่าน ${s.ok} ข้อ · ไม่ผ่าน ${s.violated} ข้อ · ตรวจไม่ได้เพราะข้อมูลไม่มี ${s.na} ข้อ จากทั้งหมด ${s.total} ข้อ · อ่านไฟล์และไฟล์ output.csv แบบเดียวกับตัวตรวจของกรรมการ ข้อกำหนดพิเศษที่จับฉลากได้ในแต่ละรอบ ให้ใส่เป็นเงื่อนไขก่อนจัด จึงจะถูกตรวจ`;
  else sum.textContent = `ไม่ละเมิด ${s.ok} ข้อ · ละเมิดที่เลี่ยงได้ ${s.violated} ข้อ · ละเมิดที่เลี่ยงไม่ได้ (พิสูจน์แล้ว) ${s.unavoidable} ข้อ · ตรวจไม่ได้เพราะข้อมูลไม่มี ${s.na} ข้อ จากทั้งหมด ${s.total} ข้อ`;
  box.innerHTML = rb.items.map((i) => {
    const [c, t] = i.status === "violate" && i.unavoidable ? ["warn", "ละเมิด (เลี่ยงไม่ได้)"] : judge || sec ? { ok: ["ok", "ผ่าน"], violate: ["bad", "ไม่ผ่าน"], na: ["warn", "ตรวจไม่ได้"] }[i.status] : RUB[i.status];
    return `<div class="rubrow"><span class="rn">${i.n}</span><div><b>${esc(i.text)}</b>${i.soft ? ' <small class="muted">(ถ้าเป็นไปได้)</small>' : ""}<small>${esc(i.detail)}</small>${i.reading ? `<small class="muted">${esc(i.reading)}</small>` : ""}</div><span class="pill ${c}">${t}</span></div>`;
  }).join("");
}
function renderTests(rep) {
  const v = rep.verification, m = rep.metrics, p = rep.perf || {};
  const hard = v.checks.filter((c) => c.key !== "coverage" && !c.na && !c.partial);   // checks that cannot be fully made are not counted as passed
  const unchecked = v.checks.filter((c) => c.na || c.partial).length;
  const clashes = v.checks.filter((c) => ["teacher", "group", "room"].includes(c.key)).reduce((n, c) => n + c.count, 0);
  const okHard = hard.filter((c) => c.ok).length;
  const { full, skipped } = completeness({ metrics: m, verification: v });
  const secs = (p.recent_seconds || []).length ? Math.max(...p.recent_seconds) : rep.run.seconds;
  const cards = [
    ["ชนกันหรือไม่", clashes ? "bad" : "ok", clashes ? `พบ ${clashes} จุด` : "ไม่พบ", "ครู ห้อง และกลุ่มเรียน ไม่มีใครอยู่ที่ซ้อนกัน"],
    ["ผ่านเงื่อนไขบังคับหรือไม่", okHard === hard.length ? (unchecked ? "warn" : "ok") : "bad", `${okHard}/${hard.length} ข้อที่ตรวจได้`, "ตรวจแยกจากตัวจัดตาราง ไม่ใช้โค้ดชุดเดียวกัน" + (unchecked ? ` · ตรวจไม่ครบ ${unchecked} ข้อ (ไฟล์ไม่มีข้อมูลความจุห้องบางห้องหรือทุกห้อง)` : "")],
    ["ชั่วโมงเรียนครบหรือไม่", full ? "ok" : "warn", `${m.placed_periods.toLocaleString()}/${m.demand_periods.toLocaleString()} คาบ`, full ? "ทุกวิชามีคาบครบตามหลักสูตร" : skipped ? `ไม่ครบ: ข้ามตอนอ่านไฟล์ ${skipped} รายการ (ดูผลตรวจสอบด้านล่าง)` : "ที่ขาดมีสาเหตุบอกในรายการวางไม่ได้"],
    ["ใช้เวลาและเสถียรหรือไม่", p.errors ? "warn" : "ok", `${rep.run.seconds} วินาที`, `จัดสำเร็จ ${p.runs ?? 1} ครั้งในรอบนี้ เกิดข้อผิดพลาด ${p.errors ?? 0} ครั้ง (นานสุด ${secs} วินาที)`],
  ];
  $("#tests4").innerHTML = cards.map(([t, c, big, sub]) => `<div class="test ${c}"><span>${esc(t)}</span><b>${esc(big)}</b><small>${esc(sub)}</small></div>`).join("");
}

/* ---------- bigger text for people who find the page small ---------- */
(function () {
  const btn = $("#bigtext"); if (!btn) return;
  const apply = (on) => { $("#app").style.zoom = on ? "1.18" : ""; btn.setAttribute("aria-pressed", on ? "true" : "false"); btn.textContent = on ? "ก−" : "ก+"; btn.title = on ? "ตัวอักษรปกติ" : "ตัวอักษรใหญ่ขึ้น"; };
  let on = false; try { on = localStorage.getItem("tt_big") === "1"; } catch { /* ignore */ }
  apply(on);
  btn.addEventListener("click", () => { on = !on; apply(on); try { localStorage.setItem("tt_big", on ? "1" : "0"); } catch { /* ignore */ } });
})();

/* ---------- picture guide: opens on entry (unless switched off), from the ? button, and sits in the manual ---------- */
let guideSlides = [], gi = 0;
function showSlide(i) {
  gi = Math.max(0, Math.min(guideSlides.length - 1, i));
  $("#gimg").src = guideSlides[gi]; $("#gimg").alt = `คู่มือแบบภาพ ภาพที่ ${gi + 1} จาก ${guideSlides.length}`;
  $("#gcount").textContent = `${gi + 1} / ${guideSlides.length}`;
  $("#gprev").disabled = gi === 0;
  const last = gi === guideSlides.length - 1;
  $("#gnext").textContent = last ? "เริ่มใช้งาน ✓" : "ถัดไป ▶";
}
function openGuide() {
  if (!guideSlides.length) return;
  const d = $("#guide"); if (!d.open) d.showModal();
  try { sessionStorage.setItem("tt_guide_seen", "1"); } catch { /* ignore */ }
  showSlide(0);
}
function closeGuide() {
  try { localStorage.setItem("tt_guide_off", $("#gskip").checked ? "1" : "0"); } catch { /* ignore */ }
  const d = $("#guide"); if (d.open) d.close();
}
async function loadGuide() {
  let list = []; try { list = await api("/api/guide"); } catch { return; }
  guideSlides = list.map((x) => x.src);
  if (!guideSlides.length) return;
  $("#guidebtn").hidden = false; $("#manual-pics").hidden = false;
  $("#gallery").innerHTML = guideSlides.map((s, i) => `<img src="${esc(s)}" alt="คู่มือแบบภาพ ภาพที่ ${i + 1}" loading="lazy">`).join("");
  let off = false; try { off = localStorage.getItem("tt_guide_off") === "1"; } catch { /* ignore */ }
  $("#gskip").checked = off;
  let seen = false; try { seen = sessionStorage.getItem("tt_guide_seen") === "1"; } catch { /* ignore */ }   // a refresh does not open it again
  if (!off && !seen && typeof HTMLDialogElement === "function") openGuide();
}
$("#guidebtn").addEventListener("click", openGuide);
$("#gopen").addEventListener("click", openGuide);
$("#gclose").addEventListener("click", closeGuide);
$("#gprev").addEventListener("click", () => showSlide(gi - 1));
$("#gnext").addEventListener("click", () => { if (gi >= guideSlides.length - 1) closeGuide(); else showSlide(gi + 1); });
$("#gskip").addEventListener("change", () => { try { localStorage.setItem("tt_guide_off", $("#gskip").checked ? "1" : "0"); } catch { /* ignore */ } });
$("#guide").addEventListener("click", (e) => { if (e.target === $("#guide")) closeGuide(); });   // click on the dim backdrop
$("#guide").addEventListener("keydown", (e) => { if (e.key === "ArrowRight") showSlide(gi + 1); else if (e.key === "ArrowLeft") showSlide(gi - 1); });

/* ---------- the six steps: 1 upload · 2 check · 3 merge · 4 conditions · 5 view · 6 export ---------- */
let setupStep = 2;
function setStepper(n) {
  $$("#stepper li").forEach((li) => { const k = +li.dataset.n; li.classList.toggle("done", k < n); li.classList.toggle("on", k === n); li.setAttribute("aria-current", k === n ? "step" : "false"); });
  paintMenu();
}
function hidePrep() { $("#sec-prep-check").hidden = true; $("#sec-prep-merge").hidden = true; document.body.classList.remove("reviewing"); }
let wantSview = "cond";   // which half of the settings section the menu asked for: "cond" (conditions) or "gen" (start the timetable)
function applySview() { const e = $("#sec-settings"); if (e) e.dataset.sview = window.hasSchedule === false && wantSview !== "gen" ? "all" : wantSview; }   // before the first timetable both halves are one short page
function showPrep(step) {
  setupStep = step; if (step === 4) applySview();
  const hasS = window.hasSchedule === true;   // a timetable exists: steps 2-3 are a read-back, step 4 is the conditions tab
  if (hasS && step >= 4) { applyStep(step); return; }
  document.body.classList.toggle("reviewing", hasS);
  $("#sec-prep-check").hidden = step !== 2; $("#sec-prep-merge").hidden = step !== 3;
  if (!hasS) $("#sec-settings").hidden = step !== 4;
  setStepper(step); window.scrollTo({ top: 0 });
}

/* ---------- the six steps are buttons: back is always allowed, forward only where a real result exists ---------- */
const stepInfo = { loaded: false, hasSchedule: false, stop: false };
const TIER = { fatal: ["t-fatal", "ร้ายแรง · หยุด"], serious: ["t-serious", "ต้องยืนยัน"], minor: ["t-minor", "ปล่อยผ่าน"] };
const wtChip = (x) => (x.weight !== undefined && x.weight !== null && TIER[x.tier] ? `<span class="wt ${TIER[x.tier][0]}" title="น้ำหนักความรุนแรง ${x.weight}/100: ต่ำกว่า 40 ปล่อยผ่าน, 40-79 ต้องยืนยัน, 80 ขึ้นไปหยุดทั้งระบบ">${TIER[x.tier][1]} · ${x.weight}</span>` : "");
/* A fatal problem in the files stops generating and every change of conditions (the server refuses too: 423). The way out stays open. */
function applyGate(g) {
  g = g || {}; stepInfo.stop = !!g.stop; window._gate = g;
  const bar = $("#gatebar");
  bar.hidden = !g.stop;
  bar.innerHTML = g.stop ? `<b>จัดตารางไม่ได้: ${esc(g.why || "ข้อมูลมีปัญหาร้ายแรง")}</b><small>แก้ไฟล์ที่มีปัญหาหรืออัปโหลดใหม่ ระบบจะปลดล็อกให้เอง</small><button type="button" class="btn sm primary">ไปแก้ไฟล์</button>` : "";
  if (g.stop) bar.querySelector("button").addEventListener("click", () => openView("check"));
  const lockGo = !!g.stop;
  const go = $("#go"); if (go) go.disabled = lockGo || !$("#cancel").disabled;   // a running job (cancel is enabled) keeps it off too
  $$("[data-apply]").forEach((b) => { b.disabled = lockGo; b.title = lockGo ? "ยังเพิ่มเงื่อนไขไม่ได้ ข้อมูลมีปัญหาร้ายแรง" : ""; });
  $$("#condlist [data-cid]").forEach((b) => { const off = lockGo && !g.can_remove_conditions; b.disabled = off; b.title = off ? "ลบเงื่อนไขไม่ได้ ข้อมูลมีปัญหาร้ายแรง แก้ไฟล์ก่อน" : ""; });
  paintStepLocks();
}
function gateSummary(g) {
  if (!g || (!g.fatal && !g.serious && !g.minor)) return "";
  const chip = (k, n) => (n ? `<span class="wt ${TIER[k][0]}">${TIER[k][1]} ${n}</span>` : "");
  return `<div class="gatesum"><b>ความรุนแรงที่พบ:</b> ${chip("fatal", g.fatal)}${chip("serious", g.serious)}${chip("minor", g.minor)}<small class="muted">ปล่อยผ่าน = ไม่ต้องดำเนินการ · ต้องยืนยัน = ผลอาจไม่ครบ ระบบจะขอการยืนยันก่อนจัดตาราง · ร้ายแรง = ระบบหยุดจนกว่าจะแก้ไขไฟล์</small></div>`;
}
let pendingStep = 0, pendingTab = "";
function stepLocked(n) { return (n >= 2 && n <= 4 && !stepInfo.loaded) || (n >= 5 && !stepInfo.hasSchedule) || (n >= 4 && stepInfo.stop); }
function paintStepLocks() {
  $$("#stepper li").forEach((li) => {
    const n = +li.dataset.n, lock = stepLocked(n), b = li.querySelector("button");
    li.classList.toggle("locked", lock); b.setAttribute("aria-disabled", String(lock));
    li.classList.toggle("stopped", lock && stepInfo.stop && n >= 4);
    b.title = lock ? (stepInfo.stop && n >= 4 ? "หยุดอยู่: ข้อมูลมีปัญหาร้ายแรง แก้ไฟล์ที่เมนู ข้อมูล › ตรวจสอบไฟล์ ก่อน" : n >= 5 ? "ยังไม่มีตาราง ต้องคลิก เริ่มจัดตาราง ก่อน" : "ยังไม่มีข้อมูล ต้องอัปโหลดไฟล์ก่อน") : "คลิกเพื่อไปขั้นนี้";
  });
  paintMenu();
}
async function syncStepLocks() {
  if (!collegeId()) { stepInfo.loaded = false; stepInfo.hasSchedule = false; stepInfo.stop = false; paintStepLocks(); return; }
  try { const o = await api("/api/overview"); stepInfo.loaded = !!o.loaded; stepInfo.hasSchedule = !!o.has_schedule; stepInfo.stop = !!(o.gate && o.gate.stop); applyGate(o.gate); } catch { return; }
  paintStepLocks();
}
function applyStep(n) {   // on the schedule page
  const hasS = window.hasSchedule === true;
  if (n === 2 || n === 3) { showPrep(n); loadPrep(); return; }
  if (n === 4) { applySview(); if (hasS) { hidePrep(); goTab("settings"); setStepper(4); } else showPrep(4); return; }
  if (!hasS) return;
  hidePrep(); $("#exportmenu").open = false; goTab("grid"); setStepper(5);
  if (n === 6) { $("#exportmenu").open = true; $("#exportmenu").scrollIntoView({ behavior: "smooth", block: "center" }); }
}
function goStep(n) {
  if (n === 1) { location.hash = "#overview"; return; }
  if (document.body.dataset.page !== "schedule") { pendingStep = n; location.hash = "#schedule"; return; }
  applyStep(n);
}
$$("#stepper li button").forEach((b) => b.addEventListener("click", async () => {
  const n = +b.closest("li").dataset.n;
  await syncStepLocks();
  if (stepLocked(n)) { toast(stepInfo.stop && n >= 4 ? "ระบบหยุดการทำงานเนื่องจากข้อมูลมีปัญหาร้ายแรง ให้แก้ไขไฟล์ที่เมนู ข้อมูล › ตรวจสอบไฟล์ ก่อน (คลิก “แก้ไข” ที่ไฟล์ หรืออัปโหลดใหม่)" : n >= 5 ? "ยังไปขั้นนี้ไม่ได้ เนื่องจากยังไม่มีตาราง ให้คลิก เริ่มจัดตาราง ที่เมนู จัดตาราง ก่อน" : "ยังไปขั้นนี้ไม่ได้ เพราะยังไม่มีข้อมูล อัปโหลดไฟล์ที่เมนู ข้อมูล › อัปโหลดไฟล์ ก่อน", 5000); return; }
  goStep(n);
}));
/* ---------- the left menu: it only asks the old step functions to move; where it is comes from what is on screen ---------- */
const VIEW_STEP = { upload: 1, check: 2, merge: 3, conditions: 4, generate: 4, timetable: 5, find: 5, report: 5, export: 6 };
function lockWhy(n) {
  if (stepInfo.stop && n >= 4) return "ระบบหยุดการทำงานเนื่องจากข้อมูลมีปัญหาร้ายแรง ให้แก้ไขไฟล์ที่เมนู ข้อมูล › ตรวจสอบไฟล์ ก่อน (คลิก “แก้ไข” ที่ไฟล์ หรืออัปโหลดใหม่)";
  if (n >= 5) return "ยังเปิดไม่ได้ เพราะยังไม่มีตาราง ไปที่เมนู จัดตาราง แล้วกด เริ่มจัดตาราง ก่อน";
  return "ยังเปิดไม่ได้ เพราะยังไม่มีข้อมูล เริ่มที่ ข้อมูล › อัปโหลดไฟล์";
}
function currentView() {
  const pg = document.body.dataset.page;
  if (pg === "manual" || pg === "admin" || pg === "colleges" || pg === "home" || pg === "manage" || pg === "insights") return pg;
  if (pg === "overview") return "upload";
  const vis = (id) => { const e = $(id); return e && !e.hidden; };
  if (vis("#sec-prep-check")) return "check";
  if (vis("#sec-prep-merge")) return "merge";
  if (vis("#sec-settings")) { const sv = $("#sec-settings").dataset.sview; return (sv === "all" ? wantSview : sv) === "gen" ? "generate" : "conditions"; }
  if (vis("#sec-report")) return "report";
  if (vis("#sec-find")) return "find";
  return "timetable";
}
let hashTimer = 0, hashView = "";
function syncHash() {   // the address names the section on screen, so that a refresh, a bookmark and the back button land on it
  clearTimeout(hashTimer);
  hashTimer = setTimeout(() => {
    if (document.body.dataset.page !== "schedule") { hashView = ""; return; }
    if (schedBusy || pendingStep) return;   // still loading: loadSchedule paints the menu again when it is done
    const v = currentView(), now = location.hash.slice(1);
    if (now !== v) { if (hashView && hashView !== v && now === hashView) history.pushState(null, "", "#" + v); else history.replaceState(null, "", "#" + v); }
    hashView = v;
  }, 120);
}
function paintMenu() {
  syncHash();
  const menu = $("#menu"); if (!menu) return;
  const cur = currentView();
  $$("#menu a[data-v]").forEach((a) => {
    const v = a.dataset.v, n = VIEW_STEP[v];
    if (v === cur) {
      a.setAttribute("aria-current", "page");
      if (document.body.dataset.page === "schedule") $("#pagetitle").textContent = a.querySelector(".ml").textContent;
    } else a.removeAttribute("aria-current");
    const lock = n !== undefined && stepLocked(n);
    a.classList.toggle("locked", lock); a.classList.toggle("stopped", lock && stepInfo.stop && n >= 4);
    a.setAttribute("aria-disabled", String(lock));
  });
  $$("#menu .mgroup").forEach((g) => {   // only the part being worked in shows its pages
    const on = !!g.querySelector('[aria-current="page"]'); g.classList.toggle("cur", on);
    if (paintMenu.at !== cur) menuFold(g, on);
  });
  paintMenu.at = cur;
  document.body.classList.toggle("insetup", !stepInfo.hasSchedule && ["upload", "check", "merge", "conditions", "generate"].includes(cur));   // the six steps guide the first timetable only
}
function menuFold(g, open) { g.classList.toggle("open", open); g.querySelector(".mtop").setAttribute("aria-expanded", String(open)); }
/* a heading of the menu opens the page people want most from that part */
const MENU_MAIN = { data: () => (stepInfo.loaded ? "manage" : "upload"), make: () => "generate", table: () => "timetable", insight: () => "insights" };
$$("#menu .mtop").forEach((b) => b.addEventListener("click", () => {
  const g = b.parentElement;
  if (g.classList.contains("cur")) { menuFold(g, !g.classList.contains("open")); return; }
  $$("#menu .mgroup").forEach((x) => menuFold(x, x === g)); openView(MENU_MAIN[g.dataset.g]());
}));
async function openView(v) {
  closeSide();
  if (v === "manual" || v === "admin" || v === "colleges" || v === "home" || v === "manage" || v === "insights") { const same = location.hash.slice(1) === v; location.hash = "#" + v; if (same) route(); return; }
  const n = VIEW_STEP[v]; if (n === undefined) return;
  await syncStepLocks();
  if (stepLocked(n)) { toast(lockWhy(n), 6500); return; }
  if (v === "conditions" || v === "generate") wantSview = v === "generate" ? "gen" : "cond";
  if (v === "upload") { const same = location.hash.slice(1) === "overview"; location.hash = "#overview"; if (same) route(); else if (document.body.dataset.page === "overview") paintMenu(); return; }
  if (v === "find" || v === "report") {
    if (document.body.dataset.page !== "schedule") { pendingStep = 5; pendingTab = v; location.hash = "#schedule"; return; }
    applyStep(5); goTab(v); return;
  }
  goStep(n);
  paintMenu();
}
$("#menu").addEventListener("click", (e) => { const a = e.target.closest("a[data-v]"); if (!a) return; e.preventDefault(); openView(a.dataset.v); });
async function landing() {   // the page to open when the address names none: the home page of the college that was opened last
  const hash = location.hash.slice(1);
  if (hash && !((hash === "colleges" || hash === "home") && !collegeId())) return;   // an address that names a page; only "#colleges" / "#home" with nothing open is still undecided
  const admin = me && me.role === "admin";
  if (!collegeId()) {   // nothing open in this browser yet: the college opened last, else the one changed last; none at all: the upload page for the administrator
    let l = []; try { l = (await api("/api/colleges")).colleges; } catch { return; }
    if (!l.length) { location.hash = admin ? "#overview" : "#home"; return; }
    let last = ""; try { last = localStorage.getItem("tt_last_college") || ""; } catch { /* no storage */ }
    const pick = l.find((c) => String(c.id) === last) || [...l].sort((a, b) => (b.updated || 0) - (a.updated || 0))[0];
    await openCollege(pick.id); return;   // the page is read again for that college
  }
  location.hash = "#home";
}
/* ---------- home: the college opened last, with its numbers; the other colleges below ---------- */
const hnum = (n) => (n === undefined || n === null || n === 0 ? "–" : Number(n).toLocaleString());
function collegeStatusPill(c) {
  const s = c.summary || {};
  return c.running ? '<span class="pill warn">กำลังจัดตาราง</span>' : s.tier === "fatal" ? '<span class="pill bad">ข้อมูลมีปัญหา</span>' : s.has_schedule ? '<span class="pill ok">มีตารางแล้ว</span>' : '<span class="pill">ยังไม่จัดตาราง</span>';
}
function paintNotes(list) {   // what is wrong, in one line, with the button that fixes it
  const b = $("#hnotes"); b.hidden = !list.length;
  b.replaceChildren(...list.map(([k, t, go, fn]) => { const d = document.createElement("div"); d.className = "hnote " + k; d.innerHTML = `<i aria-hidden="true">!</i><span>${esc(t)}</span><button type="button" class="btn sm primary">${go}</button>`; d.querySelector("button").addEventListener("click", fn); return d; }));
}
async function loadHome() {
  await loadOverview();   // fills COLL, the menu card and lastOverview
  const admin = me && me.role === "admin", bound = Number(collegeId()), cur = COLL.find((c) => c.id === bound), o = lastOverview;
  await loadWho(); await syncStepLocks();   // the menu entries are open or shut by what the college has
  await paintPick(admin);
  const empty = $("#home_empty"); empty.hidden = !!COLL.length;
  empty.innerHTML = COLL.length ? "" : admin ? 'ยังไม่มีวิทยาลัยในระบบ เริ่มที่ <a href="#overview">นำเข้าข้อมูล</a>' : "ยังไม่มีวิทยาลัยที่คุณเปิดดูได้ ติดต่อผู้ดูแลระบบเพื่อขอสิทธิ์";
  const s0 = o.loaded ? o.summary : (cur || {}).summary || {}, has = stepInfo.hasSchedule, run = o.run || {};
  $("#home_h").textContent = who ? "สวัสดี " + who.name : cur ? cur.name : "สวัสดี " + shownName();
  $("#home_sub").textContent = !cur ? (admin ? "เริ่มจากนำเข้าไฟล์ข้อมูลของวิทยาลัย" : "")
    : who ? cur.name + (who.note ? "  " + who.note : "") : !o.loaded ? "ยังไม่มีข้อมูล" : `${hnum(s0.groups)} กลุ่ม  ${hnum(s0.subjects ?? s0.courses)} วิชา  ครู ${hnum(s0.teachers)} คน  ${hnum(s0.rooms)} ห้อง` + (has ? "" : admin ? " พร้อมจัดตาราง" : " ผู้ดูแลยังไม่ได้จัดตาราง");
  paintNotes(admin && cur ? [
    stepInfo.stop && ["bad", "ไฟล์ข้อมูลมีปัญหาร้ายแรง จัดตารางไม่ได้จนกว่าจะแก้", "ไปแก้ไฟล์", () => openView("check")],
    !stepInfo.stop && has && o.placed < o.demand && ["bad", `ตารางยังขาด ${(o.demand - o.placed).toLocaleString()} คาบ`, "ดูวิธีแก้", () => openShortfall()],
    !stepInfo.stop && has && !run.ok && o.placed >= o.demand && ["bad", "ตารางยังมีข้อที่ไม่ผ่าน", "ดูผลตรวจ", () => openView("report")],
    !stepInfo.stop && run.skipped && ["warn", `อ่านไฟล์แล้วข้ามไป ${run.skipped} รายการ`, "ตรวจไฟล์", () => openView("check")],
  ].filter(Boolean) : []);
  /* three things to do, and which of them is next */
  const J = (v, ic, t, sub, next, off) => `<button type="button" class="job3${next ? " next" : ""}" data-hv="${v}"${off ? " disabled" : ""}><svg aria-hidden="true"><use href="#i-${ic}"/></svg><b>${t}</b><small>${sub}</small></button>`;
  const ready = admin ? true : !!cur && has && (!!who || $("#hpick").hidden), box = $("#h3"); box.hidden = !ready;
  box.innerHTML = !ready ? "" : admin
    ? (o.loaded ? J("manage", "db", "แก้ไขข้อมูล", "ครู ห้อง วิชา กลุ่มเรียน") : J("upload", "up", "นำเข้าข้อมูล", "อัปโหลดไฟล์ หรือใช้ข้อมูลตัวอย่าง", true))
      + J("generate", "play", has ? "จัดตารางใหม่" : "จัดตาราง", stepInfo.stop ? "ต้องแก้ไฟล์ก่อน" : o.loaded ? "ระบบจัดให้ทั้งวิทยาลัย" : "ทำได้หลังนำเข้าข้อมูล", o.loaded && !has && !stepInfo.stop, !o.loaded || stepInfo.stop)
      + J("timetable", "grid", "ดูตาราง", has ? "รายกลุ่ม ครู ห้อง และส่งออกไฟล์" : "ทำได้หลังจัดตาราง", has && !stepInfo.stop, !has || stepInfo.stop)
    : J("timetable", "grid", who ? (who.kind === "teacher" ? "ตารางสอนของฉัน" : "ตารางเรียนของฉัน") : "ดูตาราง", "ดูวันนี้และทั้งสัปดาห์", true) + J("find", "search", "ค้นหา", "วิชา ครู ห้อง หรือกลุ่ม") + J("insights", "chart", "แดชบอร์ด", "ภาพรวมของวิทยาลัย");
  const others = COLL.filter((c) => c.id !== bound);
  $("#hothers").hidden = !others.length; $("#ho_count").textContent = others.length ? `${others.length} แห่ง` : "";
  $("#ho_list").innerHTML = others.map((c) => {
    const s = c.summary || {};
    return `<article class="ccard" data-cid="${c.id}"><div class="chead">${collegeAvatar(c.name)}<h3>${esc(c.name)}</h3></div><div class="cmeta">${collegeStatusPill(c)}</div>
      <p class="cstat">${s.groups ?? 0} กลุ่ม · ${s.subjects ?? s.courses ?? 0} วิชา · ${s.teachers ?? 0} ครู · ${s.rooms ?? 0} ห้อง</p>
      <div class="cact"><button class="btn primary sm" type="button" data-hopen="${c.id}">เปิด</button><small>${esc(thDate(c.updated))}</small></div></article>`;
  }).join("");
  $$("#ho_list [data-hopen]").forEach((b) => b.addEventListener("click", () => openCollege(Number(b.dataset.hopen))));
  $$("#h3 [data-hv]").forEach((a) => a.addEventListener("click", () => openView(a.dataset.hv)));
}
/* ---------- teacher / student accounts: pick who you are, then everything is about that person ---------- */
let pickAll = [], pickSel = null;
const personText = (p) => (p.kind === "group" ? "กลุ่ม " : "") + p.name;
async function paintPick(admin) {
  const pk = $("#hpick");
  pk.hidden = true; $("#hdash").hidden = true;
  if (admin || !collegeId()) return;
  if (who) {
    $("#hdash").hidden = !(await loadDash($("#hd_body"), who.kind === "teacher" ? "teacher" : "group", who.kind === "teacher" ? who.id : who.group_id || who.id));
    return;
  }
  let r; try { r = await api("/api/people"); } catch { return; }
  if (!r.items.length) return;
  pickAll = r.items; pickSel = null; pk.hidden = false; $("#hp_confirm").hidden = true; $("#hp_q").value = "";
  const t = r.kind === "teacher";
  $("#hp_h").textContent = t ? "เลือกชื่อครูของคุณ" : r.kind === "student" ? "เลือกชื่อของคุณ" : "เลือกกลุ่มเรียนของคุณ";
  $("#hp_sub").textContent = "เลือกได้ครั้งเดียวต่อการเข้าสู่ระบบ ถ้าจะเปลี่ยนต้องออกจากระบบแล้วเข้าใหม่";
  $("#hp_count").textContent = `${r.items.length.toLocaleString()} รายชื่อ`;
  $("#hp_q").placeholder = t ? "พิมพ์ค้นหาชื่อครู" : "พิมพ์ค้นหาชื่อหรือรหัส";
  drawPick();
}
function drawPick() {
  const q = $("#hp_q").value.trim().toLowerCase(), LIM = 150;
  const hit = pickAll.filter((p) => !q || [p.name, p.id, p.note].some((x) => String(x || "").toLowerCase().includes(q)));
  $("#hp_list").innerHTML = hit.slice(0, LIM).map((p) => `<button class="hpp" type="button" role="listitem" data-id="${esc(p.id)}" aria-pressed="${pickSel && pickSel.id === p.id}"><b>${esc(p.name)}</b>${p.note ? `<small>${esc(p.note)}</small>` : ""}</button>`).join("")
    + (hit.length > LIM ? `<p class="muted">แสดง ${LIM} จาก ${hit.length.toLocaleString()} รายชื่อ พิมพ์ค้นหาให้แคบลง</p>` : hit.length ? "" : '<p class="muted">ไม่พบชื่อที่ค้นหา</p>');
}
$("#hp_q").addEventListener("input", drawPick);
$("#hp_list").addEventListener("click", (e) => {
  const b = e.target.closest(".hpp"); if (!b) return;
  pickSel = pickAll.find((p) => String(p.id) === b.dataset.id); if (!pickSel) return;
  $$("#hp_list .hpp").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
  $("#hp_ctext").textContent = `เข้าใช้งานเป็น ${personText(pickSel)} ใช่ไหม? (เปลี่ยนภายหลังต้องออกจากระบบแล้วเข้าใหม่)`; $("#hp_confirm").hidden = false;
});
$("#hp_no").addEventListener("click", () => { pickSel = null; $("#hp_confirm").hidden = true; drawPick(); });
$("#hp_ok").addEventListener("click", async () => {
  if (!pickSel) return;
  try { await api("/api/identity", { json: { id: pickSel.id } }); } catch (e) { toast(e.message, 6000); await loadHome(); return; }
  whoApplied = ""; try { sessionStorage.removeItem(seenKey()); } catch { /* no storage */ }
  await loadHome(); toast(`เข้าใช้งานเป็น ${personText(who || pickSel)} แล้ว`, 3500);
});
async function openProfile() {
  if (!who) return;
  let d; try { d = await api("/api/profile"); } catch (e) { toast(e.message, 5000); return; }
  $("#pd_title").textContent = d.kind === "teacher" ? "โปรไฟล์ครู" : "โปรไฟล์นักเรียน";
  $("#pd_av").textContent = d.name.slice(0, 1).toUpperCase(); $("#pd_name").textContent = d.name; $("#pd_college").textContent = d.college;
  $("#pd_rows").innerHTML = d.rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");
  const t = d.kind === "teacher";
  $("#pd_cwrap").hidden = !d.courses.length; $("#pd_csum").textContent = (t ? "วิชาที่สอน " : "วิชาที่เรียน ") + d.courses.length + " วิชา";
  $("#pd_ctab").innerHTML = `<tr><th>รหัส</th><th>วิชา</th><th>${t ? "กลุ่ม" : "ครู"}</th><th>คาบ</th></tr>` + d.courses.map((c) => `<tr><td class="mono">${esc(c.code)}</td><td>${esc(c.subject)}</td><td>${esc(t ? c.group : c.teacher)}</td><td class="mono">${c.periods}</td></tr>`).join("");
  $("#pd_week").hidden = !d.grid; $("#pd_week").innerHTML = d.grid ? '<h4 style="margin:14px 0 8px">ตารางของฉัน (รวมวิชาที่ลงเพิ่ม)</h4><div class="tablewrap" id="pd_grid"></div>' : "";
  if (d.grid) renderGrid(d.grid, $("#pd_grid"), "group");
  $("#pdlg").showModal();
}
$("#whobtn").addEventListener("click", openProfile);
$("#pd_close").addEventListener("click", () => $("#pdlg").close());
$("#pdlg").addEventListener("click", (e) => { if (e.target === $("#pdlg")) $("#pdlg").close(); });
async function afterFileEdit() {   // the files were read again: old conditions and timetable are gone
  setupStep = 2; await loadConditions(); await loadSchedule(); await syncStepLocks();
}
const FILE_ICON = { ok: "✓", warn: "!", error: "✕" };
const stOf = (f) => (f.status === "ok" && f.notes && f.notes.length ? "warn" : f.status);   // a file the system had to fix or skip something in is marked with "!", even though the system dealt with it
async function loadPrep() {
  let d; try { d = await api("/api/prep"); } catch { return; }
  const bad = d.files.filter((f) => f.status === "error").length, warn = d.files.filter((f) => f.status === "warn" || f.notes.length).length;
  const noted = d.files.filter((f) => f.status === "warn" || f.notes.length).map((f) => f.file.split(" › ")[0]);
  $("#chk_lead").textContent = d.clean ? "" : `ตรวจ ${d.files.length} ไฟล์: ` + (bad ? `อ่านไม่ได้ ${bad} ไฟล์ (ข้ามไป) · ` : "") + (warn ? `มีข้อสังเกตใน ${[...new Set(noted)].join(", ")} ดูใต้ชื่อไฟล์` : "อ่านได้ครบ");
  const FILE_BTN = (f, k) => `<button class="btn sm out" type="button" data-act="${k}" data-idx="${f.idx}" data-sheet="${esc(f.sheet || "")}">${{ pv: "👁 ดูตัวอย่าง", all: "📄 ดูทั้งหมด", edit: "✎ แก้ไข" }[k]}</button>`;
  const rowHtml = (f) => {
    const has = f.idx !== null && f.idx !== undefined;
    const pv = f.preview && f.preview.rows.length
      ? `<div class="pvbox" hidden><div class="tablewrap"><table><tr>${f.preview.headers.map((x) => `<th>${esc(x)}</th>`).join("")}</tr>${f.preview.rows.map((r) => `<tr>${r.map((x) => `<td>${esc(x)}</td>`).join("")}</tr>`).join("")}</table></div><small class="muted">แสดง ${f.preview.rows.length} แถวแรก คลิก “ดูทั้งหมด” เพื่อดูทุกแถว</small></div>` : "";
    const btns = has ? `<div class="fileacts">${pv ? FILE_BTN(f, "pv") : ""}${f.editable ? FILE_BTN(f, "all") : ""}${f.editable ? FILE_BTN(f, "edit") : ""}${f.edited ? '<span class="pill ok">แก้ไขแล้ว</span>' : ""}</div>` : "";
    return `<div class="filerow"><span class="st ${stOf(f)}" aria-label="${stOf(f)}">${FILE_ICON[stOf(f)]}</span><div><b>${esc(f.file)}</b><small>${esc(f.kind)}</small></div><div>${f.notes.map((n, i) => `<small class="note${/ซ้ำ/.test(n) ? " dupalert" : ""}">${/ซ้ำ/.test(n) ? '<b class="dahead">⚠ พบรหัสซ้ำ</b>' : ""}${esc(n)}${has && f.note_rows && f.note_rows[i] ? ` <button class="linkbtn" type="button" data-act="goto" data-idx="${f.idx}" data-sheet="${esc(f.sheet || "")}" data-row="${f.note_rows[i]}" data-ed="${f.editable ? 1 : 0}" data-dv="${/ซ้ำ/.test(n) ? 1 : 0}">${/ซ้ำ/.test(n) ? "เทียบแถวที่ซ้ำเป็นคู่ๆ" : `ไปที่แถว ${f.note_rows[i]}`} ›</button>` : ""}</small>`).join("") || '<small>ปกติ</small>'}</div><span class="n">${f.rows.toLocaleString()} แถว</span>${btns || pv ? `<div class="pvwrap">${btns}${pv}</div>` : ""}</div>`;
  };
  const odd = (f) => f.status !== "ok" || f.notes.length, flagged = d.files.filter(odd), fine = d.files.filter((f) => !odd(f));
  $("#chk_files").innerHTML = flagged.map(rowHtml).join("")   // only what needs a look is open; the rest is one folded line
    + (fine.length ? `<details class="filesok"${flagged.length ? "" : ""}><summary>ไฟล์ที่อ่านได้ปกติ ${fine.length} ไฟล์</summary>${fine.map(rowHtml).join("")}</details>` : "");
  $$("#chk_files [data-act]").forEach((b) => b.addEventListener("click", () => {
    if (b.dataset.act === "pv") { const box = b.closest(".pvwrap").querySelector(".pvbox"); box.hidden = !box.hidden; b.setAttribute("aria-expanded", String(!box.hidden)); return; }
    if (b.dataset.act === "goto") { openFile(+b.dataset.idx, b.dataset.sheet, b.dataset.ed === "1", +b.dataset.row, b.dataset.dv === "1"); return; }
    openFile(+b.dataset.idx, b.dataset.sheet, b.dataset.act === "edit");
  }));
  const LV = { error: ["error", "✕", "จัดไม่ได้"], warn: ["warn", "!", "ระบบจัดการให้"], info: ["ok", "i", "ข้อมูล"], ok: ["ok", "✓", ""] };
  applyGate(d.gate);
  $("#chk_gate").innerHTML = gateSummary(d.gate);
  const fnd = (stage) => (d.findings || []).filter((x) => x.stage === stage).map((x) => { const [c, ic] = LV[x.level] || LV.info; return `<div class="finding ${c}"><span class="st ${c}">${ic}</span><div><b>${esc(x.file)}</b>${wtChip(x)} ${esc(x.message)}${x.fix ? `<small>${esc(x.fix)}</small>` : ""}${x.code === "condition_infeasible" && me.role === "admin" ? `<div class="fixchoice"><button class="btn sm primary" type="button" data-relax>ให้ระบบปรับให้ทั้งหมด</button><button class="btn sm out" type="button" data-manual>ไปแก้เองที่เมนู จัดตาราง › เงื่อนไข</button><small class="muted">ระบบจะลดขั้นต่ำของครูลงเท่าที่ทำได้จริง เป็นเงื่อนไขที่ยกเลิกคืนได้</small></div>` : ""}</div></div>`; }).join("");
  const n2 = (d.findings || []).filter((x) => x.stage === 2).length;
  $("#chk_findings").innerHTML = n2 ? `<h4 style="margin:18px 0 6px">ความสัมพันธ์ระหว่างไฟล์ (${n2} ข้อสังเกต)</h4>${fnd(2)}`
    : d.clean ? "" : '<div class="okpanel"><div class="okhead"><span class="okic">✓</span><b>ความสัมพันธ์ระหว่างไฟล์ถูกต้อง</b></div><small>ทุกรหัสที่ไฟล์หนึ่งอ้างถึงในอีกไฟล์ มีอยู่จริง และไม่มีแถวซ้ำ</small></div>';
  $("#merge_findings").innerHTML = fnd(3);
  $$("#merge_findings [data-relax]").forEach((b) => b.addEventListener("click", async () => {
    b.disabled = true;
    try {
      const r = await api("/api/conditions/relax", { method: "POST" });
      toast(r.changed.length ? `ปรับให้แล้ว ${r.changed.length} ราย: ` + r.changed.slice(0, 3).map((x) => `${x.teacher} ${x.from}→${x.to} คาบ`).join(", ") + (r.changed.length > 3 ? " …" : "") : "ไม่มีอะไรต้องปรับ", 9000);
      await loadPrep(); if (typeof loadConditions === "function") loadConditions();
    } catch (e) { toast(e.message, 8000); b.disabled = false; }
  }));
  $$("#merge_findings [data-manual]").forEach((b) => b.addEventListener("click", () => goTab("settings")));
  const errs = ((d.gate && d.gate.items) || []).filter((x) => x.tier === "serious" || x.tier === "fatal");
  const bw = $("#blockwarn");
  bw.hidden = !errs.length || !!(d.gate && d.gate.stop);   // a stop has its own red bar at the top
  bw.innerHTML = errs.length ? `<b>พบ ${errs.length} ปัญหาที่ทำให้จัดตารางไม่ครบ</b><small>${esc(errs[0].file)} ${esc(errs[0].message)} </small><div class="row" style="margin-top:10px"><button type="button" class="btn sm primary" data-bw="check">ดูปัญหาทั้งหมด</button><button type="button" class="btn sm" data-bw="manage">แก้ไขข้อมูล</button></div>` : "";
  $$("[data-bw]", bw).forEach((b) => b.addEventListener("click", () => openView(b.dataset.bw)));
  $("#chk_clean").innerHTML = d.clean ? '<div class="okpanel"><div class="okhead"><span class="okic">✓</span><b>ไฟล์ครบและถูกต้อง ผ่านอัตโนมัติ</b></div><small>ไม่ต้องแก้ไขอะไร กดถัดไปได้เลย</small></div>' : "";
  const info = (d.fixes && d.fixes.info) || [];
  const used = info.filter((x) => !String(x.kind).startsWith("unspecified")), unspec = info.filter((x) => String(x.kind).startsWith("unspecified"));
  const li = (x) => `<li>${esc(x.message)}</li>`;
  $("#chk_info").innerHTML = info.length ? `<details class="infobox"><summary>สิ่งที่ระบบอ่านและค่ามาตรฐานที่ใช้ (${used.length}) · ที่ไฟล์ไม่ได้ระบุ (${unspec.length}) <small class="muted">ข้อมูลประกอบ ไม่ใช่ปัญหา</small></summary>`
    + (used.length ? `<h5>ที่ระบบอ่านและใช้ค่าอะไร</h5><ul>${used.map(li).join("")}</ul>` : "")
    + (unspec.length ? `<h5>ที่ไฟล์ไม่ได้ระบุ ระบบจึงถือว่าไม่มีข้อจำกัด และผลที่ตามมา</h5><ul>${unspec.map(li).join("")}</ul>` : "") + "</details>" : "";
  renderOptCard(d);
  const fx = d.fixes && d.fixes.total ? d.fixes : null;
  if (fx) { const x = fixesHtml(fx); $("#chk_fixes").innerHTML = `<h4 class="fxhead">ระบบทำอะไรกับไฟล์ของคุณบ้าง <span class="fxchips">${x.chips}</span></h4>${x.body}`; } else $("#chk_fixes").innerHTML = "";
  const c = d.merge.counts;
  $("#merge_lead").textContent = `รวมทุกไฟล์เป็นชุดข้อมูลเดียวแล้ว (${d.merge.format}) ตรวจตัวเลขด้านล่างว่าตรงกับที่คาดไว้`;
  $("#merge_counts").innerHTML = [["กลุ่มเรียน", c.groups], ["รายวิชา", c.subjects ?? c.courses], ["รายการลงทะเบียน", c.courses], ["ครู", c.teachers], ["ห้อง", c.rooms], ["คาบเรียนรวม/สัปดาห์", c.periods_total]]
    .map(([k, v]) => `<div class="test ok"><span>${k}</span><b>${Number(v).toLocaleString()}</b></div>`).join("");
  $("#merge_note").textContent = `ตารางเวลา ${c.days} วัน วันละ ${c.periods_per_day} คาบ · ข้อมูลที่ใช้: ${d.merge.tables.join(", ")}`;
  const cid = collegeId();
  $("#merge_dl").innerHTML = cid ? `<a class="btn sm" href="/api/colleges/${esc(cid)}/files" download>ดาวน์โหลดชุดข้อมูลที่รวมแล้ว (ZIP)</a><span class="muted" style="font-size:14px">output.csv คือผลลัพธ์ของตาราง จึงจะมีหลังจัดตารางเสร็จ และดาวน์โหลดหรือดูตัวอย่างได้ที่หน้าผลการจัดตาราง</span>` : "";
}
$$("#sec-prep-check [data-next], #sec-prep-merge [data-next]").forEach((b) => b.addEventListener("click", () => {
  const to = Math.min(4, setupStep + 1);
  if (stepInfo.stop && to >= 4) { toast("ระบบหยุดการทำงานเนื่องจากข้อมูลมีปัญหาร้ายแรง ให้แก้ไขไฟล์ก่อน (คลิก “แก้ไข” ที่ไฟล์ หรืออัปโหลดใหม่)", 6000); return; }
  showPrep(to);
}));
$$("#sec-prep-merge [data-back]").forEach((b) => b.addEventListener("click", () => showPrep(2)));
$("#prep_back4").addEventListener("click", () => showPrep(3));
$("#exportmenu").addEventListener("toggle", (e) => { if (window.hasSchedule !== false) setStepper(e.target.open ? 6 : 5); });

/* ---------- before the first timetable: only the "conditions" step is shown, with a clear start button ---------- */
function setSetupMode(on) {
  window.hasSchedule = !on;
  document.body.classList.toggle("presched", on);
  $("#noschedule").hidden = true; $("#schedbody").hidden = false;
  $("#go").textContent = on ? "เริ่มจัดตาราง" : "จัดตารางใหม่";
  $("#step1title").textContent = on ? "เงื่อนไขเพิ่มเติม (ไม่บังคับ)" : "บอกสิ่งที่อยากเปลี่ยน";
  $("#step3title").textContent = on ? "เริ่มจัดตาราง" : "จัดตารางใหม่";
  $("#step3lead").textContent = on ? "" : "ปกติระบบจัดใหม่ให้เองเมื่อยืนยันเงื่อนไข ใช้ปุ่มนี้เมื่ออยากลองจัดอีกรอบ";
  if (on) { $$("#sec-grid,#sec-report,#sec-find").forEach((e) => (e.hidden = true)); $("#notice").hidden = true; syncAdvanced(); loadPrep(); showPrep(setupStep); }
  else { $$("#sec-prep-check,#sec-prep-merge").forEach((e) => (e.hidden = true)); setStepper(5); }
}

/* ---------- conditions: accept -> re-schedule automatically -> show what changed ---------- */
let busyRegen = false;
function condCount() { return window._conds || 0; }
function renderConditions(list) {
  const n = list.length; window._conds = n; window._condList = list;
  const cc = $("#condcount"); cc.hidden = !n; cc.textContent = n; $("#condpanel").hidden = !n;
  const mc = $("#menucond"); if (mc) { mc.hidden = !n; mc.textContent = n; }
  $("#condlist").innerHTML = n ? list.map((c) => `<div class="condrow"><span>${esc(c.text)}</span><button class="btn sm" type="button" data-cid="${esc(c.id)}">ยกเลิกเงื่อนไขนี้</button></div>`).join("")
    : '<p class="muted" style="margin:0">ยังไม่มีเงื่อนไขที่ตั้งเพิ่ม ถ้าตั้งแล้วจะขึ้นที่นี่ และยกเลิกได้</p>';
  if (window._gate && window._gate.stop) $$("#condlist [data-cid]").forEach((b) => { const off = !window._gate.can_remove_conditions; b.disabled = off; b.title = off ? "ลบเงื่อนไขไม่ได้ ข้อมูลมีปัญหาร้ายแรง แก้ไฟล์ก่อน" : ""; });
  $$("#condlist [data-cid]").forEach((b) => b.addEventListener("click", async () => {
    if (busyRegen) { toast("กำลังจัดตารางอยู่ รอสักครู่"); return; }
    if (!confirm("ต้องการยกเลิกเงื่อนไขนี้ แล้วจัดตารางใหม่ใช่หรือไม่?")) return;
    try {
      const r = await api("/api/conditions/" + b.dataset.cid, { method: "DELETE" });
      renderConditions(r.conditions);
      if (window.hasSchedule === false) { toast("ยกเลิกเงื่อนไขแล้ว"); loadPrep(); return; }
      await regenerate(["ยกเลิกเงื่อนไข: " + r.removed]);
    } catch (e) { toast(e.message); }
  }));
  loadJointMode(); specLoad();
}
const JM_NOTE = {
  all: "ผ่านตัวตรวจของกรรมการ (วิชาที่คู่ลงทะเบียนตรงกันนับครั้งเดียว) แต่ตารางของสองห้องในคู่จะเหมือนกันในวิชาเหล่านั้น",
  common: "เรียนรวมเฉพาะวิชาสามัญ วิชาชีพของสองห้องแยกเวลากันได้ แต่ถ้าคู่ลงทะเบียนวิชาชีพตรงกัน ตัวตรวจของกรรมการจะฟ้อง ชั่วโมงเกิน และกลุ่มเรียนชนกัน (Hard 3, 6)",
  off: "ตอนนี้ไม่ได้ตั้งให้คู่กลุ่มเรียนรวมกัน ตัวตรวจของกรรมการอาจฟ้องชั่วโมงเกินและกลุ่มชน ถ้าคู่ลงทะเบียนวิชาตรงกัน",
};
async function loadJointMode() {
  const box = $("#jointmode"); if (!box) return;
  let j; try { j = await api("/api/joint-mode"); } catch { box.hidden = true; return; }
  box.hidden = !j.available; if (!j.available) return;
  $("#condpanel").hidden = false;   // even with no condition left, the switch back must stay reachable
  $$("#jm_seg button").forEach((b) => { b.setAttribute("aria-pressed", String(b.dataset.m === j.mode)); b.disabled = !me || me.role !== "admin"; });
  $("#jm_note").textContent = JM_NOTE[j.mode] || "";
}
$$("#jm_seg button").forEach((b) => b.addEventListener("click", async () => {
  if (b.getAttribute("aria-pressed") === "true") return;
  if (busyRegen) { toast("กำลังจัดตารางอยู่ รอสักครู่"); return; }
  if (!confirm("เปลี่ยนวิธีเรียนรวมของคู่กลุ่ม แล้วจัดตารางใหม่ใช่หรือไม่?")) return;
  try {
    const r = await api("/api/joint-mode", { method: "PUT", json: { mode: b.dataset.m } });
    renderConditions(r.conditions); loadJointMode();
    if (window.hasSchedule === false) { toast("เปลี่ยนแล้ว"); loadPrep(); return; }
    await regenerate(["เปลี่ยนวิธีเรียนรวมของคู่กลุ่ม: " + (r.mode === "all" ? "ทุกวิชาที่ลงทะเบียนตรงกัน" : "เฉพาะวิชาสามัญ")]);
  } catch (e) { toast(e.message); }
}));
async function loadConditions() { try { renderConditions(await api("/api/conditions")); } catch { /* ignore */ } }

function showNotice(kind, html) { const n = $("#notice"); n.className = "notice " + kind; n.innerHTML = html; n.hidden = false; n.scrollIntoView({ block: "nearest", behavior: "smooth" }); if (kind !== "busy" && window.lcNotice) window.lcNotice(kind, html); }
function goTab(name) { const b = $(`#subnav button[data-s="${name}"]`); if (b) b.click(); window.scrollTo({ top: 0, behavior: "smooth" }); }

async function regenerate(reasons, fresh) {   // fresh: a whole new timetable; otherwise the old one is disturbed as little as possible
  if (busyRegen) return;
  busyRegen = true; $("#go").disabled = true;
  const why = `<ul class="why">${reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>`;
  showNotice("busy", `<b>กำลังปรับตารางตามสิ่งที่เปลี่ยน</b>${why}<div class="bar2"><i id="nbar" style="width:3%"></i></div><p class="muted" id="ntext" style="margin:6px 0 0">เริ่มทำงาน…</p>`);
  const failed = (t, m) => {
    showNotice("bad", `<b>${t}</b><p>${esc(m)}</p><div class="row"><button class="btn primary" type="button" id="n_again">ลองอีกครั้ง</button><button class="btn" type="button" id="n_cond">ดูเงื่อนไขที่ตั้งไว้</button></div>`);
    $("#n_again").addEventListener("click", () => regenerate(reasons, fresh)); $("#n_cond").addEventListener("click", () => openView("conditions"));
  };
  let jobId;
  try { jobId = (await api("/api/generate", { json: { method: "cpsat", seed: 42, time_limit: null, quality: "normal", deterministic: false, stable: !fresh } })).job_id; }
  catch (e) { busyRegen = false; $("#go").disabled = false; failed("จัดตารางใหม่ไม่ได้", e.message); return; }
  curJob = jobId;
  const finish = async (j) => {
    busyRegen = false; $("#go").disabled = false;
    if (j.status === "error") { failed("จัดตารางใหม่ไม่สำเร็จ", j.error); return; }
    if (j.status === "cancelled" && !j.run_id) { showNotice("warn", "<b>ยกเลิกการจัดตารางแล้ว</b><p>เงื่อนไขที่ตั้งไว้ยังอยู่ สามารถคลิกจัดตารางใหม่ได้ที่เมนู จัดตาราง › เงื่อนไข</p>"); return; }
    await loadSchedule(); loadOverview();
    let rep = null; try { rep = await api("/api/report"); } catch { /* ignore */ }
    const m = rep && rep.metrics, v = rep && rep.verification;
    const full = rep && completeness(rep).full, clean = v && !v.conflicts;
    const una = v && v.checks.find((c) => c.key === "unavailable");
    const lines = [];
    if (m) lines.push(full ? `วางครบ ${m.demand_periods.toLocaleString()} คาบ` : `วางได้ ${m.placed_periods.toLocaleString()} จาก ${m.demand_periods.toLocaleString()} คาบ (ที่เหลือดูสาเหตุที่เมนู วิเคราะห์ผล › ผลตรวจตามเกณฑ์)`);
    if (v) lines.push(clean ? "ไม่มีคาบชนกัน" : `พบคาบชนกัน ${v.conflicts} จุด ดูที่เมนู วิเคราะห์ผล › ผลตรวจตามเกณฑ์`);
    if (una && una.ok) lines.push("ตรวจแล้ว ไม่มีคาบสอนในเวลาที่ครูไม่ว่าง");
    if (j.changes) {
      const mv = j.changes.moved, tot = j.changes.total;
      lines.push(!mv ? "ตารางเดิมยังใช้ได้ ไม่มีบล็อกไหนย้าย" : mv <= 0.3 * tot ? `ย้ายเพียง ${mv.toLocaleString()} จาก ${tot.toLocaleString()} บล็อก ที่เหลืออยู่ที่เดิม` : `${mv > 0.7 * tot ? "ต้องจัดใหม่เกือบทั้งตาราง " : ""}ย้าย ${mv.toLocaleString()} จาก ${tot.toLocaleString()} บล็อก`);
    }
    const ok = clean && full;
    showNotice(ok ? "good" : "warn", `<b>${ok ? "จัดตารางใหม่เสร็จแล้ว" : "จัดตารางใหม่แล้ว แต่มีเรื่องที่ต้องดู"}</b><div class="changed"><span>สิ่งที่เปลี่ยน</span>${why}</div><ul class="res">${lines.map((l) => `<li>${esc(l)}</li>`).join("")}</ul><div class="row">${!full ? '<button class="btn primary" type="button" id="n_short">ดูวิธีแก้คาบที่ขาด</button>' : !clean ? '<button class="btn primary" type="button" id="n_rep">ดูจุดที่ชน</button>' : ""}<button class="btn${ok ? " primary" : ""}" type="button" id="n_view">ดูตารางใหม่</button><button class="btn" type="button" id="n_close">ปิด</button></div>`);
    if ($("#n_short")) $("#n_short").addEventListener("click", openShortfall); if ($("#n_rep")) $("#n_rep").addEventListener("click", () => openView("report"));
    $("#n_view").addEventListener("click", () => openView("timetable")); $("#n_close").addEventListener("click", () => ($("#notice").hidden = true));
    aiBubble("bot", `จัดตารางใหม่เสร็จแล้ว ${ok ? "ผลเรียบร้อย" : "มีเรื่องที่ต้องดู"} ดูรายละเอียดในกล่องด้านบนของหน้า`);
  };
  (async function tick() {
    try {
      const j = await api("/api/jobs/" + jobId);
      if ($("#nbar")) liveBar("#nbar", j, j.status === "running");
      const t = $("#ntext"); if (t) t.textContent = nowText(j);
      if (j.status === "running") { setTimeout(tick, 800); return; }
      finish(j);
    } catch (e) {
      if (e.lost) { const t = $("#ntext"); if (t) t.textContent = LOST_TEXT; setTimeout(tick, LOST_WAIT); return; }
      busyRegen = false; $("#go").disabled = false; showNotice("bad", `<b>ติดตามงานไม่ได้</b><p>${esc(e.message)}</p>`); }
  })();
}

/* ---------- AI chat: history lives in the browser, the server stays stateless ---------- */
let aiHist = [];
const WHY_KIND = { teacher: "ชื่อครู", group: "กลุ่ม", room: "ห้อง", subject: "วิชา", name_unknown: "ชื่อที่ไม่พบ", day: "วัน", daypart: "ช่วงเวลา", time: "เวลา", period: "คาบ", number: "ตัวเลข", unit: "หน่วย", verb: "คำสั่ง" };
function renderWhy(ex) {
  if (!ex) return "";
  let at = 0, msg = "";
  (ex.spans || []).forEach((sp) => {
    msg += esc(ex.message.slice(at, sp.s)) + `<mark class="k-${esc(sp.kind)}" title="${esc(sp.means)}">${esc(ex.message.slice(sp.s, sp.e))}</mark>`;
    at = sp.e;
  });
  msg += esc(ex.message.slice(at));
  const kinds = [...new Set((ex.spans || []).map((x) => x.kind))];
  const legend = kinds.map((k) => `<mark class="k-${esc(k)}">${esc(WHY_KIND[k] || k)}</mark>`).join(" ");
  const means = (ex.spans || []).map((sp) => `<li><mark class="k-${esc(sp.kind)}">${esc(sp.text)}</mark> → ${esc(sp.means)}</li>`).join("");
  const ul = (arr) => (arr && arr.length ? `<ul>${arr.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : "");
  return `<details class="why"${ex.open ? " open" : ""}><summary>การตีความข้อความ: ระบบอ่านอะไร ทราบอะไร และประมวลผลอย่างไร</summary>
    <h5>การอ่านข้อความที่ท่านพิมพ์ <small>(ระบายสีตามชนิด)</small></h5>
    <p class="whymsg">${msg}</p>${legend ? `<p class="whyleg">${legend}</p>` : ""}
    ${means ? `<ul class="whymeans">${means}</ul>` : '<p class="muted">ไม่พบคำที่ระบบรู้จัก (ชื่อ วัน เวลา หรือคำสั่ง)</p>'}
    ${ex.unused && ex.unused.length ? `<h5>ส่วนที่ระบบไม่ได้ใช้</h5><p>${ex.unused.map((u) => `<mark class="k-unused">${esc(u)}</mark>`).join(" ")}</p>` : ""}
    ${ex.known && ex.known.length ? `<h5>ข้อมูลที่ระบบทราบ</h5>${ul(ex.known)}` : ""}
    <h5>ขั้นตอนการแปลงเป็นเงื่อนไข</h5><ol>${(ex.steps || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ol>
    ${ex.tips && ex.tips.length ? `<h5 class="tiph">ข้อเสนอแนะในการปรับข้อความ</h5>${ul(ex.tips)}` : ""}
  </details>`;
}
/* how the assistant read a message is hidden unless asked for (the assistant itself stays on) */
(function () {
  const box = $("#ai_showwhy"), log = $("#ai_log"); if (!box || !log) return;
  let on = false; try { on = localStorage.getItem("tt_show_why") === "1"; } catch { /* ignore */ }
  box.checked = on; log.classList.toggle("showwhy", on);
  box.addEventListener("change", () => { log.classList.toggle("showwhy", box.checked); try { localStorage.setItem("tt_show_why", box.checked ? "1" : "0"); } catch { /* ignore */ } });
})();
function aiBubble(cls, html) { const d = document.createElement("div"); d.className = "bub " + cls; d.innerHTML = html; const log = $("#ai_log"); log.appendChild(d); log.scrollTop = log.scrollHeight; return d; }
function aiReset() { aiHist = []; $("#ai_log").innerHTML = ""; }
async function aiSend() {
  const inp = $("#ai_text"), text = inp.value.trim();
  if (!text) { inp.focus(); return; }
  inp.value = ""; aiHist.push({ role: "user", content: text }); aiBubble("me", esc(text));
  const wait = aiBubble("bot", '<span class="muted">กำลังคิด…</span>');
  try {
    const r = await api("/api/assistant/chat", { json: { messages: aiHist } });
    wait.remove();
    aiHist.push({ role: "assistant", content: r.text, kind: r.type });
    const rej = (r.rejected || []).map((x) => `<div class="msg w">${esc(x.error)}</div>`).join("");
    const im = r.impact ? `<div class="impact"><b>ผลกระทบต่อตารางตอนนี้</b><span>${r.impact.blocks ? `ต้องย้ายหรือปรับ ${r.impact.blocks} บล็อก (${r.impact.periods} คาบ)` + (r.impact.groups.length ? ` ของกลุ่ม ${r.impact.groups.map(esc).join(", ")}${r.impact.groups_total > r.impact.groups.length ? ` และอีก ${r.impact.groups_total - r.impact.groups.length} กลุ่ม` : ""}` : "") : "ไม่กระทบตารางที่จัดไว้ตอนนี้"}</span></div>` : "";
    const acts = r.actions.length
      ? `<div class="acts"><b>ระบบจะตั้งเงื่อนไขต่อไปนี้:</b>${r.actions.map((a, i) => `<label class="${a.warn ? "flagged" : ""}"><input type="checkbox" data-i="${i}" ${a.warn ? "" : "checked"}> ${esc(a.text)}${a.warn ? `<small class="warnline">⚠ ${esc(a.warn)} เลือกเครื่องหมายเองหากถูกต้อง</small>` : ""}</label>`).join("")}${im}<button class="btn primary lg" type="button" data-apply>${window.hasSchedule === false ? "ยืนยันเงื่อนไขนี้" : "ยืนยัน แล้วจัดตารางใหม่"}</button><small>หากไม่ถูกต้อง สามารถพิมพ์ข้อความใหม่ได้ ระบบจะไม่เปลี่ยนแปลงข้อมูลจนกว่าจะคลิกยืนยัน</small></div>` : "";
    const choices = (r.choices || []).length ? `<div class="chips askchips" role="group" aria-label="เลือกคำตอบ">${r.choices.map((x) => `<button class="chip" type="button" data-choice="${esc(x)}">${esc(x)}</button>`).join("")}</div>` : "";
    const b = aiBubble("bot" + (r.type === "ask" ? " ask" : ""), esc(r.text) + choices + acts + rej + renderWhy(r.explain) + (r.mode !== "llm" ? `<div class="muted" style="font-size:13px;margin-top:4px">${esc(r.mode)}</div>` : ""));
    b.querySelectorAll("[data-choice]").forEach((x) => x.addEventListener("click", () => { $("#ai_text").value = x.dataset.choice; aiSend(); }));
    const ap = b.querySelector("[data-apply]");
    if (ap && window._gate && window._gate.stop) { ap.disabled = true; ap.title = "ยังเพิ่มเงื่อนไขไม่ได้ ข้อมูลมีปัญหาร้ายแรง"; }
    if (ap) ap.addEventListener("click", async () => {
      const chosen = [...b.querySelectorAll("input[type=checkbox]")].filter((c) => c.checked).map((c) => r.actions[+c.dataset.i]);
      if (!chosen.length) { toast("เลือกอย่างน้อยหนึ่งรายการ"); return; }
      if (busyRegen) { toast("กำลังจัดตารางอยู่ รอสักครู่"); return; }
      ap.disabled = true; b.querySelectorAll("input").forEach((c) => (c.disabled = true));
      try {
        const a = await api("/api/assistant/apply", { json: { actions: chosen } });
        renderConditions(a.conditions);
        aiHist.push({ role: "assistant", content: "ตั้งเงื่อนไขแล้ว: " + (a.applied.join(" · ") || "ไม่มีรายการใหม่") });
        if (!a.applied.length) { aiBubble("bot", esc((a.skipped || []).join(" · ") || "ไม่มีรายการที่ใช้ได้")); return; }
        if (window.hasSchedule === false) { loadPrep(); aiBubble("bot", "บันทึกเงื่อนไขแล้ว สามารถตั้งเพิ่มได้ หรือคลิก เริ่มจัดตาราง ด้านล่างเมื่อพร้อม"); toast("บันทึกเงื่อนไขแล้ว"); return; }
        aiBubble("bot", "รับเงื่อนไขแล้ว กำลังจัดตารางใหม่ให้ ดูความคืบหน้าในกล่องด้านบน");
        goTab("grid");
        await regenerate(a.applied);
      } catch (e) { ap.disabled = false; toast(e.message); }
    });
  } catch (e) { wait.remove(); aiBubble("bot", esc(e.message)); }
}

/* ---------- special rules of the round: pick from lists, nothing to type ---------- */
var specOpts = null, specSig = "", specPending = [];
const SPEC_KINDS = {
  teacher_unavailable: { label: "ครูห้ามสอนช่วงเวลา", f: ["teacher", "days", "range"] },
  room_unavailable: { label: "ห้องห้ามใช้ช่วงเวลา", f: ["room", "days", "range"] },
  group_unavailable: { label: "กลุ่มเรียนไม่ว่างช่วงเวลา", f: ["group", "days", "range"] },
  block_time: { label: "ปิดช่วงเวลาให้ทุกกลุ่ม ทุกครู", f: ["days", "range"] },
  group_practice_limit: { label: "จำกัดจำนวนวิชาปฏิบัติต่อวัน", f: ["days", "limit", "pkind"] },
  subject_forbid: { label: "ห้ามวิชาอยู่ในช่วงเวลา", f: ["subject", "group0", "days", "range"] },
  subject_pin: { label: "ล็อกวิชาให้เริ่มที่เวลา", f: ["subject", "group", "day1", "period1"] },
  teacher_max_per_day: { label: "ครูสอนไม่เกินกี่คาบต่อวัน", f: ["teacher", "n"] },
  teacher_max_per_week: { label: "ครูสอนไม่เกินกี่คาบต่อสัปดาห์", f: ["teacher", "n"] },
};
const specSel = (id, label, items, blank) => `<label>${label}<select id="${id}">${blank ? `<option value="">${esc(blank)}</option>` : ""}${items.map((x) => `<option value="${esc(x.id ?? x)}">${esc(x.name ?? x.label ?? x)}</option>`).join("")}</select></label>`;
function specFields() {
  const k = $("#sp_kind").value, o = specOpts, box = $("#sp_fields"); if (!o || !SPEC_KINDS[k]) { box.innerHTML = ""; return; }
  const per = o.periods;
  box.innerHTML = SPEC_KINDS[k].f.map((f) => ({
    teacher: () => specSel("sp_teacher", "ครู", o.teachers.map((t) => ({ id: t.id, name: `${t.id} ${t.name}` }))),
    room: () => specSel("sp_room", "ห้อง", o.rooms),
    group: () => specSel("sp_group", "กลุ่มเรียน", o.groups),
    group0: () => specSel("sp_group", "กลุ่มเรียน", o.groups, "ทุกกลุ่มที่เรียนวิชานี้"),
    subject: () => specSel("sp_subject", "วิชา", o.subjects),
    days: () => `<fieldset class="spec-days"><legend>วัน</legend>${o.days.map((d, i) => `<label class="chk"><input type="checkbox" name="sp_day" value="${esc(d)}"> ${esc(d)}</label>`).join("")}<label class="chk"><input type="checkbox" id="sp_alldays"> ทุกวัน</label></fieldset>`,
    day1: () => specSel("sp_day1", "วัน", o.days),
    period1: () => specSel("sp_period1", "เริ่มคาบที่", per.map((p) => ({ id: p.n, name: p.label }))),
    range: () => `<div class="spec-range">${specSel("sp_from", "ตั้งแต่", per.map((p) => ({ id: p.n, name: p.label })), "ทั้งวัน")}${specSel("sp_to", "ถึง", per.map((p) => ({ id: p.n, name: p.label })))}</div>`,
    limit: () => `<label>ไม่เกินกี่วิชา<input type="number" id="sp_limit" min="0" max="12" value="1"></label>`,
    n: () => `<label>ไม่เกินกี่คาบ<input type="number" id="sp_n" min="1" max="60" value="4"></label>`,
    pkind: () => `<div class="spec-pk">${specSel("sp_pk", "นับเฉพาะวิชา", [{ id: "", name: "ทุกวิชาที่มีชั่วโมงปฏิบัติ" }, { id: "1-4", name: "วิชา ทฤษฎี 1 ปฏิบัติ 4 (ท-ป 1-4)" }, { id: "x", name: "ชนิดอื่น (กรอกเอง)" }])}<span id="sp_pkx" hidden><label>ทฤษฎี<input type="number" id="sp_pt" min="0" max="9" value="1"></label><label>ปฏิบัติ<input type="number" id="sp_pp" min="0" max="9" value="4"></label></span></div>`,
  }[f]())).join("");
  const to = $("#sp_to"), fr = $("#sp_from");
  if (to) { to.value = String(per.length); to.disabled = true; fr.addEventListener("change", () => { to.disabled = !fr.value; if (fr.value && +to.value < +fr.value) to.value = fr.value; }); }
  const all = $("#sp_alldays"); if (all) all.addEventListener("change", () => $$("[name=sp_day]").forEach((c) => { c.checked = all.checked; }));
  const pk = $("#sp_pk"); if (pk) pk.addEventListener("change", () => { $("#sp_pkx").hidden = pk.value !== "x"; });
  $("#sp_msg").textContent = "";
}
function specBuild() {
  const k = $("#sp_kind").value, v = (id) => { const e = $("#" + id); return e ? e.value : ""; };
  const a = { action: k };
  for (const f of SPEC_KINDS[k].f) {
    if (f === "teacher") a.teacher = v("sp_teacher");
    else if (f === "room") a.room = v("sp_room");
    else if (f === "group" || f === "group0") { if (v("sp_group")) a.group = v("sp_group"); }
    else if (f === "subject") a.subject = v("sp_subject");
    else if (f === "days") {
      const ds = $$("[name=sp_day]:checked").map((c) => c.value);
      if (!ds.length) return { err: "เลือกวันอย่างน้อยหนึ่งวัน" };
      a.days = ds.length === $$("[name=sp_day]").length ? ["ทุกวัน"] : ds;
    } else if (f === "day1") a.day = v("sp_day1");
    else if (f === "period1") a.period = +v("sp_period1");
    else if (f === "range") { if (v("sp_from")) { a.from = +v("sp_from"); a.to = +v("sp_to") || specOpts.periods.length; } }
    else if (f === "limit") a.limit = +v("sp_limit");
    else if (f === "n") a.value = +v("sp_n");
    else if (f === "pkind") { const pk = v("sp_pk"); if (pk === "1-4") a.practice_kind = "1-4"; else if (pk === "x") a.practice_kind = `${+v("sp_pt")}-${+v("sp_pp")}`; }
  }
  return { a };
}
function specPaint() {
  $("#sp_list").innerHTML = specPending.map((r, i) => `<li><span>${esc(r.text)}</span><button class="btn sm" type="button" data-i="${i}" aria-label="เอาข้อนี้ออก">เอาออก</button></li>`).join("");
  $$("#sp_list [data-i]").forEach((b) => b.addEventListener("click", () => { specPending.splice(+b.dataset.i, 1); specPaint(); }));
  $("#sp_apply_row").hidden = !specPending.length;
  $("#sp_apply").textContent = `ใช้ข้อกำหนดเหล่านี้ ${specPending.length} ข้อ แล้วจัดตารางใหม่`;
}
async function specLoad() {
  const panel = $("#specpanel"); if (!panel) return;
  let o; try { o = await api("/api/special/options"); } catch { panel.hidden = true; return; }
  panel.hidden = false;
  const sig = JSON.stringify(o); if (sig === specSig) return;
  specSig = sig; specOpts = o; specPending = [];
  const sel = $("#sp_kind"); sel.innerHTML = Object.entries(SPEC_KINDS).map(([k, x]) => `<option value="${k}">${esc(x.label)}</option>`).join("");
  specFields(); specPaint();
}
$("#sp_kind").addEventListener("change", specFields);
$("#sp_add").addEventListener("click", async () => {
  const msg = $("#sp_msg"); msg.textContent = ""; msg.className = "muted";
  const b = specBuild(); if (b.err) { msg.textContent = b.err; msg.className = "bad"; return; }
  try {
    const r = await api("/api/special/check", { json: { action: b.a } });
    if (specPending.some((x) => x.text === r.text)) { msg.textContent = "มีข้อนี้ในรายการแล้ว"; return; }
    specPending.push({ action: b.a, text: r.text }); specPaint(); msg.textContent = "เพิ่มแล้ว";
  } catch (e) { msg.textContent = e.message; msg.className = "bad"; }
});
$("#sp_clear").addEventListener("click", () => { specPending = []; specPaint(); });
$("#sp_apply").addEventListener("click", async () => {
  if (busyRegen) { toast("กำลังจัดตารางอยู่ รอสักครู่"); return; }
  if (window._gate && window._gate.stop) { toast("ข้อมูลมีปัญหาร้ายแรง ยังเพิ่มเงื่อนไขไม่ได้"); return; }
  const btn = $("#sp_apply"); btn.disabled = true;
  try {
    const a = await api("/api/assistant/apply", { json: { actions: specPending.map((r) => r.action) } });
    renderConditions(a.conditions);
    specPending = []; specPaint();
    if (!a.applied.length) { toast((a.skipped || []).join(" · ") || "ไม่มีรายการที่ใช้ได้"); return; }
    if (window.hasSchedule === false) { loadPrep(); toast("บันทึกเงื่อนไขแล้ว"); return; }
    goTab("grid"); await regenerate(a.applied);
  } catch (e) { toast(e.message); } finally { btn.disabled = false; }
});

$("#ai_go").addEventListener("click", aiSend);
$("#ai_text").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); aiSend(); } });
$("#ai_reset").addEventListener("click", aiReset);

fixExportLinks();
boot();


/* ---------- administrator: system status and settings ---------- */
var admTimer = 0, admTab = "status";
function admStop() { if (admTimer) { clearInterval(admTimer); admTimer = 0; } }
function admOpen() { admTab = admTab || "status"; admShow(admTab); }
function admShow(tab) {
  admTab = tab; admStop();
  $$("#admsub button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.a === tab)));
  $("#adm-status").hidden = tab !== "status"; $("#adm-settings").hidden = tab !== "settings"; $("#adm-users").hidden = tab !== "users";
  if (tab === "status") { admLoadStatus(); admLoadSafety(); admTimer = setInterval(admLoadStatus, 5000); } else if (tab === "users") admLoadUsers(); else admLoadSettings();
}
$$("#admsub button").forEach((b) => b.addEventListener("click", () => admShow(b.dataset.a)));
const admFmtTime = (t) => t ? new Date(t * 1000).toLocaleString("th-TH", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "–";
const admFmtSpan = (s) => { s = Math.round(s); const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60); return d ? `${d} วัน ${h} ชม.` : h ? `${h} ชม. ${m} นาที` : m ? `${m} นาที` : `${s} วินาที`; };
const ADM_STATUS = { done: ["ok", "สำเร็จ"], cancelled: ["warn", "ยกเลิก"], error: ["bad", "ผิดพลาด"], running: ["", "กำลังทำ"] };
async function admLoadStatus() {
  let d; try { d = await api("/api/admin/status"); } catch (e) { $("#adm_refresh").textContent = e.message; return; }
  const s = d.system, card = (t, v, sub = "") => `<div class="admcard"><small>${esc(t)}</small><b>${esc(String(v))}</b>${sub ? `<span>${esc(sub)}</span>` : ""}</div>`;
  $("#adm_cards").innerHTML = card("เวอร์ชัน", s.version, "Python " + s.python + (s.ortools ? " · OR-Tools " + s.ortools : "")) + card("เปิดทำงานมาแล้ว", admFmtSpan(s.uptime_s))
    + card("วิทยาลัยในระบบ", s.colleges, `โหลดในหน่วยความจำ ${s.loaded}`) + card("งานที่กำลังทำ", d.running.length)
    + card("ฐานข้อมูล", s.db_mb + " MB") + card("พื้นที่ดิสก์ว่าง", s.free_gb === null ? "–" : s.free_gb + " GB", s.total_gb ? `จากทั้งหมด ${s.total_gb} GB` : "")
    + card("หน่วยความจำที่ใช้", s.memory_mb === null ? "–" : s.memory_mb + " MB") + card("จำนวน CPU", s.cpus);
  $("#adm_checks").innerHTML = d.checks.map((c) => `<li class="${c.ok ? "ok" : "warn"}"><span class="st" aria-hidden="true">${c.ok ? "✓" : "!"}</span><div><b>${esc(c.text)}</b>${c.hint ? `<small>${esc(c.hint)}</small>` : ""}${/^มีคำขอสมัคร/.test(c.text) ? ' <button class="linkbtn" type="button" data-to-users>ไปตรวจรายการ</button>' : ""}</div></li>`).join("");
  $$("#adm_checks [data-to-users]").forEach((b) => b.addEventListener("click", () => admShow("users")));
  $("#adm_running").innerHTML = d.running.length
    ? `<div class="tablewrap"><table><tr><th>วิทยาลัย</th><th>วิธี</th><th>ใช้เวลาแล้ว</th><th>เวลาสูงสุด</th><th></th></tr>${d.running.map((j) => `<tr><td>${esc(j.college || "(ยังไม่มีชื่อ)")}</td><td>${esc(j.method)}</td><td>${admFmtSpan(j.elapsed)}</td><td>${j.limit ? Math.round(j.limit) + " วิ" : "–"}</td><td>${j.cancelling ? '<span class="pill warn">กำลังหยุด…</span>' : `<button class="btn sm out" type="button" data-stop="${esc(j.id)}">หยุดงานนี้</button>`}</td></tr>`).join("")}</table></div>`
    : '<p class="muted">ตอนนี้ไม่มีงานจัดตารางที่กำลังทำ</p>';
  $$("#adm_running [data-stop]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm("หยุดงานจัดตารางนี้ใช่หรือไม่? ผลที่วางไปได้แล้วจะถูกเก็บไว้เท่าที่มี")) return;
    try { await api(`/api/admin/jobs/${b.dataset.stop}/cancel`, { method: "POST" }); toast("สั่งหยุดแล้ว", 3000); admLoadStatus(); } catch (e) { toast(e.message, 6000); }
  }));
  const c24 = d.last24h || {}; $("#adm_24h").textContent = `24 ชั่วโมงที่ผ่านมา: สำเร็จ ${c24.done || 0} · ยกเลิก ${c24.cancelled || 0} · ผิดพลาด ${c24.error || 0}`;
  $("#adm_history").innerHTML = d.history.length
    ? `<table><tr><th>เริ่มเมื่อ</th><th>วิทยาลัย</th><th>วิธี</th><th>ใช้เวลา</th><th>วางได้</th><th>สถานะ</th><th>ข้อผิดพลาด</th></tr>${d.history.map((j) => { const st = ADM_STATUS[j.status] || ["", j.status];
        return `<tr><td>${admFmtTime(j.started)}</td><td>${esc(j.college || "–")}</td><td>${esc(j.method)}</td><td>${j.seconds} วิ <small class="muted">(จำกัด ${j.time_limit ? Math.round(j.time_limit) : "–"})</small></td><td>${j.placed === null ? "–" : `${j.placed}/${j.demand}`}</td><td><span class="pill ${st[0]}">${st[1]}</span></td><td>${esc(j.error || "")}</td></tr>`; }).join("")}</table>`
    : '<p class="muted">ยังไม่มีประวัติ (บันทึกตั้งแต่เริ่มใช้เวอร์ชันนี้)</p>';
  $("#adm_refresh").textContent = "หน้านี้อัปเดตเองทุก 5 วินาที · ล่าสุด " + new Date().toLocaleTimeString("th-TH");
}
const SNAP_WHY = { delete: "ก่อนลบวิทยาลัย", replace: "ก่อนอัปโหลดทับ", manual: "สั่งเอง" };
async function admLoadSafety() {
  try {
    const sn = (await api("/api/admin/snapshots")).snapshots;
    $("#adm_snaps").innerHTML = sn.length
      ? `<table><tr><th>เมื่อ</th><th>เหตุผล</th><th>ขนาด</th><th></th></tr>${sn.map((x) => `<tr><td>${admFmtTime(x.time)}</td><td>${esc(SNAP_WHY[x.reason] || x.reason)}</td><td>${x.size >= 1048576 ? (x.size / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(x.size / 1024)) + " KB"}</td><td><button class="btn sm out" type="button" data-snap="${esc(x.name)}">ดูวิทยาลัยในสำเนานี้</button></td></tr><tr hidden data-box="${esc(x.name)}"><td colspan="4"></td></tr>`).join("")}</table>`
      : '<p class="muted">ยังไม่มีสำเนา (จะมีเมื่อมีการลบวิทยาลัยหรืออัปโหลดทับข้อมูลเดิม)</p>';
    $$("#adm_snaps [data-snap]").forEach((b) => b.addEventListener("click", async () => {
      const box = $(`#adm_snaps [data-box="${CSS.escape(b.dataset.snap)}"]`), cell = box.firstElementChild;
      if (!box.hidden) { box.hidden = true; return; }
      try {
        const cs = (await api(`/api/admin/snapshots/${encodeURIComponent(b.dataset.snap)}/colleges`)).colleges;
        cell.innerHTML = cs.length ? cs.map((c) => `<div class="row"><span>${esc(c.name)} <small class="muted">${c.groups} กลุ่ม · แก้ไขล่าสุด ${admFmtTime(c.updated)}</small></span><button class="btn sm primary" type="button" data-restore="${c.id}">กู้คืนเป็นวิทยาลัยใหม่</button></div>`).join("") : '<span class="muted">ไม่มีวิทยาลัยที่มีข้อมูลในสำเนานี้</span>';
        box.hidden = false;
        $$("[data-restore]", cell).forEach((r) => r.addEventListener("click", async () => {
          if (!confirm("กู้คืนวิทยาลัยนี้เป็นวิทยาลัยใหม่ (ไม่แตะข้อมูลที่มีอยู่) ใช่หรือไม่?")) return;
          try { const g = await api(`/api/admin/snapshots/${encodeURIComponent(b.dataset.snap)}/restore-college`, { json: { college_id: Number(r.dataset.restore) } }); toast(`กู้คืนแล้ว: ${g.name}`, 5000); admLoadSafety(); } catch (e) { toast(e.message, 6000); }
        }));
      } catch (e) { toast(e.message, 6000); }
    }));
    const au = (await api("/api/admin/audit?limit=200")).rows;
    $("#adm_audit").innerHTML = au.length
      ? `<table><tr><th>เมื่อ</th><th>ผู้ใช้</th><th>การกระทำ</th><th>วิทยาลัย</th><th>รายละเอียด</th></tr>${au.map((x) => `<tr><td>${admFmtTime(x.ts)}</td><td>${esc(x.actor || "–")}</td><td>${esc(x.action)}</td><td>${esc(x.college || "–")}</td><td>${esc(x.detail || "")}</td></tr>`).join("")}</table>`
      : '<p class="muted">ยังไม่มีบันทึก</p>';
  } catch (e) { $("#adm_snap_msg").textContent = e.message; }
}
$("#adm_snap_now").addEventListener("click", async () => {
  $("#adm_snap_msg").textContent = "กำลังสำรอง…";
  try { await api("/api/admin/snapshots", { json: {} }); $("#adm_snap_msg").textContent = "สำรองแล้ว"; admLoadSafety(); } catch (e) { $("#adm_snap_msg").textContent = e.message; }
});
let admSpecs = [];
async function admLoadSettings() {
  let d; try { d = await api("/api/admin/settings"); } catch (e) { toast(e.message, 6000); return; }
  admSpecs = d.settings; $("#adm_msg").textContent = "";
  const field = (x) => {
    const id = "as_" + x.key, ctl = x.kind === "bool" ? `<label class="chk"><input type="checkbox" id="${id}" ${x.value ? "checked" : ""}> เปิดใช้</label>`
      : x.kind === "text" ? `<input id="${id}" type="text" value="${esc(String(x.value))}" maxlength="${x.max}">`
      : `<input id="${id}" type="number" min="${x.min}" max="${x.max}" value="${esc(String(x.value))}">`;
    const dflt = x.kind === "bool" ? (x.default ? "เปิด" : "ปิด") : x.kind === "text" ? "" : x.default;
    return `<div class="admset" data-key="${esc(x.key)}"><label for="${id}"><b>${esc(x.label)}</b></label>${ctl}
      <small>${esc(x.help)}</small>
      <small class="muted">${x.is_default ? "ใช้ค่าตั้งต้น" : `แก้ล่าสุดโดย ${esc(x.updated_by || "–")} เมื่อ ${admFmtTime(x.updated)}`}${dflt !== "" ? ` · ค่าตั้งต้น: ${esc(String(dflt))}` : ""}
      ${x.is_default ? "" : ` · <button class="linkbtn" type="button" data-reset="${esc(x.key)}">กลับไปใช้ค่าตั้งต้น</button>`}</small></div>`;
  };
  $("#adm_settings_body").innerHTML = d.groups.map((g) => {
    const llm = g.id === "ai" ? `<p class="admllm ${d.llm.configured ? "ok" : ""}">${d.llm.configured ? `เซิร์ฟเวอร์ตั้งคีย์ AI ไว้แล้ว (${esc(d.llm.provider)} · ${esc(d.llm.model)}) คีย์ไม่แสดงในหน้านี้` : "เซิร์ฟเวอร์ยังไม่ได้ตั้งคีย์ AI ผู้ช่วยจึงใช้ตัวอ่านภาษาไทยแบบกฎในตัว (ตั้งคีย์ที่ตัวแปรสภาพแวดล้อม ดู DEPLOY.md)"}</p>` : "";
    return `<section class="panel"><h3>${esc(g.label)}</h3>${llm}${d.settings.filter((x) => x.group === g.id).map(field).join("")}</section>`;
  }).join("");
  $$("#adm_settings_body [data-reset]").forEach((b) => b.addEventListener("click", () => admSave({ [b.dataset.reset]: null })));
}
async function admSave(changes) {
  try {
    await api("/api/admin/settings", { method: "PUT", json: { settings: changes } });
    toast("บันทึกการตั้งค่าแล้ว ใช้ทันที", 4000); admLoadSettings(); $("#adm_msg").textContent = "บันทึกเมื่อ " + new Date().toLocaleTimeString("th-TH");
  } catch (e) { $("#adm_msg").textContent = e.message; toast(e.message, 8000); }
}
$("#adm_save").addEventListener("click", () => {
  const changes = {};
  for (const x of admSpecs) {
    const el = document.getElementById("as_" + x.key); if (!el) continue;
    const v = x.kind === "bool" ? el.checked : x.kind === "text" ? el.value : el.value.trim();
    if (String(v) !== String(x.value)) changes[x.key] = v;
  }
  if (!Object.keys(changes).length) { $("#adm_msg").textContent = "ไม่มีอะไรเปลี่ยน"; return; }
  admSave(changes);
});


/* ---------- administrator: accounts ---------- */
let usrData = null;
function paintPending(n) { ["#menupending", "#tabpending", "#usr_pending_n"].forEach((x) => { const e = $(x); if (e) { e.hidden = !n; e.textContent = n; } }); }
async function admLoadUsers() {
  let d; try { d = await api("/api/admin/users"); } catch (e) { toast(e.message, 6000); return; }
  usrData = d; usrRender();
}
const usrStatusLabel = (u) => u.status === "pending" ? ["รออนุมัติ", "p-w"] : u.status === "rejected" ? ["ไม่อนุมัติ", "p-off"] : u.active ? ["ใช้งานได้", "p-ok"] : ["ปิดอยู่", "p-off"];
function usrRender() {
  const d = usrData; if (!d) return;
  const names = Object.fromEntries(d.colleges.map((c) => [c.id, c.name]));
  const cols = (u) => u.role === "admin" || u.scope !== "some" ? "ทุกวิทยาลัย" : (u.colleges.length ? u.colleges.map((i) => esc(names[i] || "#" + i)).join(", ") : '<span class="muted">ยังไม่ได้เลือกวิทยาลัย (เปิดไม่ได้เลย)</span>');
  const waiting = d.users.filter((u) => u.status === "pending");
  paintPending(waiting.length);
  $("#usr_pending_box").hidden = !waiting.length;
  $("#usr_pending").innerHTML = waiting.length ? `<table class="usrtab"><thead><tr><th>ชื่อ-นามสกุล</th><th>รหัสประจำตัว</th><th>สมัครเป็น</th><th>สังกัดที่แจ้ง</th><th>สมัครเมื่อ</th><th></th></tr></thead><tbody>${waiting.map((u) =>
    `<tr data-id="${u.id}"><td><b>${esc(u.display_name)}</b><small>ชื่อผู้ใช้ ${esc(u.username)}</small></td><td>${esc(u.ref_id) || '<span class="muted">–</span>'}</td><td>${esc(u.role_th)}</td><td>${esc(u.affiliation) || '<span class="muted">–</span>'}${u.colleges.length ? `<small>ตรงกับในระบบ: ${u.colleges.map((i) => esc(names[i] || "#" + i)).join(", ")}</small>` : ""}</td><td>${admFmtTime(u.requested)}</td>
     <td><div class="acts"><button class="btn primary" type="button" data-ap="${u.id}">อนุมัติ</button><button class="btn" type="button" data-rj="${u.id}">ปฏิเสธ</button></div></td></tr>`).join("")}</tbody></table>` : "";
  const q = $("#usr_q").value.trim().toLowerCase(), st = $("#usr_status").value;
  const rows = d.users.filter((u) => u.status !== "pending").filter((u) => !st || (st === "active" ? u.status === "active" && u.active : st === "off" ? u.status === "active" && !u.active : u.status === "rejected"))
    .filter((u) => !q || [u.username, u.display_name, u.ref_id].some((x) => String(x || "").toLowerCase().includes(q)));
  $("#usr_msg").textContent = q || st ? `พบ ${rows.length} จาก ${d.users.filter((u) => u.status !== "pending").length} บัญชี` : "";
  $("#usr_list").innerHTML = rows.length
    ? `<table class="usrtab"><thead><tr><th>ผู้ใช้</th><th>บทบาท</th><th>วิทยาลัยที่เปิดได้</th><th>สถานะ</th><th>เข้าล่าสุด</th><th></th></tr></thead><tbody>${rows.map((u) => {
        const self = u.id === d.me, [stx, stc] = usrStatusLabel(u);
        return `<tr class="${u.active ? "" : "off"}" data-id="${u.id}"><td><b>${esc(u.username)}</b>${u.display_name ? `<small>${esc(u.display_name)}${u.ref_id ? " · " + esc(u.ref_id) : ""}</small>` : ""}${u.affiliation ? `<small>${esc(u.affiliation)}</small>` : ""}${self ? '<small>(บัญชีของคุณ)</small>' : ""}</td>
          <td>${esc(u.role_th)}</td><td>${cols(u)}</td><td><span class="pill ${stc}">${stx}</span>${u.must_change ? '<small>ต้องตั้งรหัสใหม่ตอนเข้าครั้งหน้า</small>' : ""}${u.delete_requested ? '<small><b>ขอให้ลบบัญชี</b></small>' : ""}</td>
          <td>${u.last_login ? admFmtTime(u.last_login) : "<span class='muted'>ยังไม่เคย</span>"}</td>
          <td><div class="acts"><button class="btn" type="button" data-e="${u.id}">แก้ไข</button><button class="btn" type="button" data-r="${u.id}">รีเซ็ตรหัส</button>
          ${u.status === "rejected" ? "" : `<button class="btn" type="button" data-t="${u.id}" ${self ? "disabled" : ""}>${u.active ? "ปิดบัญชี" : "เปิดบัญชี"}</button>`}<button class="btn" type="button" data-d="${u.id}" ${self ? "disabled" : ""}>ลบ</button></div></td></tr>`;
      }).join("")}</tbody></table>`
    : (q || st ? '<p class="muted">ไม่พบบัญชีที่ตรงกับที่ค้นหา</p>' : '<p class="muted">ยังไม่มีบัญชีที่สร้างเอง กด “+ เพิ่มผู้ใช้” หรือเปิดรับสมัครที่ตั้งค่าระบบ</p>');
  $("#usr_builtin").innerHTML = `<table class="usrtab"><thead><tr><th>ชื่อผู้ใช้</th><th>บทบาท</th><th>สถานะ</th></tr></thead><tbody>${d.builtin.map((b) =>
    `<tr class="${b.off ? "off" : ""}"><td><b>${esc(b.username)}</b><small>บัญชีเริ่มต้น รหัสผ่านตั้งใน environment</small></td><td>${esc(b.role_th)}</td><td><span class="pill ${b.off ? "p-off" : "p-ok"}">${b.off ? "ปิดอยู่ (ตั้งค่าระบบ)" : "ใช้งานได้"}</span></td></tr>`).join("")}</tbody></table>`;
  const find = (id) => d.users.find((u) => u.id === +id);
  $$("#usr_list [data-e]").forEach((b) => b.addEventListener("click", () => openUserDlg(find(b.dataset.e))));
  $$("#usr_list [data-r]").forEach((b) => b.addEventListener("click", () => resetUser(find(b.dataset.r))));
  $$("#usr_list [data-t]").forEach((b) => b.addEventListener("click", () => toggleUser(find(b.dataset.t))));
  $$("#usr_list [data-d]").forEach((b) => b.addEventListener("click", () => deleteUser(find(b.dataset.d))));
  $$("#usr_pending [data-ap]").forEach((b) => b.addEventListener("click", () => openUserDlg(find(b.dataset.ap), true)));
  $$("#usr_pending [data-rj]").forEach((b) => b.addEventListener("click", () => rejectUser(find(b.dataset.rj))));
}
$("#usr_q").addEventListener("input", usrRender); $("#usr_status").addEventListener("change", usrRender);
$("#usr_add").addEventListener("click", () => openUserDlg(null));
function usrScopeSync() { $("#usr_colleges").hidden = $("#usr_scope").value !== "some" || $("#usr_role").value === "admin"; $("#usr_scoperow").hidden = $("#usr_role").value === "admin"; }
$("#usr_scope").addEventListener("change", usrScopeSync); $("#usr_role").addEventListener("change", usrScopeSync);
function openUserDlg(u, approve) {
  $("#usr_title").textContent = approve ? `อนุมัติ ${u.display_name}` : u ? `แก้ไขบัญชี ${u.username}` : "เพิ่มผู้ใช้";
  $("#usr_name").value = u ? u.username : ""; $("#usr_name").disabled = false; $("#usr_disp").value = u ? u.display_name : "";
  $("#usr_role").value = u ? u.role : "teacher"; $("#usr_pw").value = ""; $("#usr_pwrow").hidden = !!u;
  $("#usr_refin").value = u ? u.ref_id || "" : "";
  $$("#usr_role option").forEach((o) => { o.hidden = !!approve && o.value === "admin"; o.disabled = !!approve && o.value === "admin"; });
  $("#usr_scope").value = u && u.scope === "some" ? "some" : "all";
  const have = new Set(u ? u.colleges : []);
  if (approve && u && u.affiliation) usrData.colleges.forEach((c) => { if (flatTh(c.name) === flatTh(u.affiliation)) have.add(c.id); });   // a college of that name made after the person signed up is ticked too
  $("#usr_colleges").innerHTML = usrData.colleges.length ? usrData.colleges.map((c) => `<label><input type="checkbox" value="${c.id}" ${have.has(c.id) ? "checked" : ""}> ${esc(c.name)}</label>`).join("") : '<span class="muted">ยังไม่มีวิทยาลัยในระบบ</span>';
  $("#usr_err").hidden = true; $("#usr_save").dataset.id = u ? u.id : ""; $("#usr_save").dataset.approve = approve ? "1" : ""; $("#usr_save").textContent = approve ? "อนุมัติ" : "บันทึก";
  const an = $("#usr_aff"); an.hidden = !(u && u.affiliation);
  if (u && u.affiliation) an.textContent = `สังกัดที่ผู้ใช้แจ้งไว้: ${u.affiliation}` + (approve && !have.size ? " · ยังไม่มีวิทยาลัยในระบบที่ชื่อตรงกัน เลือกวิทยาลัยที่ผู้ใช้เปิดได้ด้านล่าง" : "");
  usrScopeSync(); $("#usrdlg").showModal(); (u ? $("#usr_disp") : $("#usr_name")).focus();
}
$("#usr_cancel").addEventListener("click", () => $("#usrdlg").close());
$("#usr_save").addEventListener("click", async () => {
  const id = $("#usr_save").dataset.id, role = $("#usr_role").value;
  const body = { display_name: $("#usr_disp").value, role, scope: role === "admin" ? "all" : $("#usr_scope").value, colleges: $$("#usr_colleges input:checked").map((x) => +x.value) };
  body.username = $("#usr_name").value; body.ref_id = $("#usr_refin").value;
  if (!id) body.password = $("#usr_pw").value;
  $("#usr_save").disabled = true;
  try {
    const appr = !!$("#usr_save").dataset.approve;
    const r = await api(appr ? `/api/admin/users/${id}/approve` : id ? `/api/admin/users/${id}` : "/api/admin/users", { method: id && !appr ? "PUT" : "POST", json: body });
    $("#usrdlg").close(); toast(appr ? (role !== "admin" && body.scope === "some" && !body.colleges.length ? "อนุมัติแล้ว ผู้ใช้เข้าระบบได้ แต่จะยังไม่เห็นวิทยาลัยใดจนกว่าจะเพิ่มสิทธิ์ (ผู้ดูแลแก้ไขได้ทีหลังที่ปุ่ม แก้ไข)" : "อนุมัติแล้ว ผู้สมัครเข้าระบบได้ทันที") : id ? "บันทึกแล้ว" : "สร้างบัญชีแล้ว", 3500);
    if (r.temp_password) showTemp(r.user.username, r.temp_password);
    admLoadUsers();
  } catch (e) { $("#usr_err").textContent = e.message; $("#usr_err").hidden = false; } finally { $("#usr_save").disabled = false; }
});
function showTemp(name, pw) { $("#tmp_user").textContent = name; $("#tmp_pw").value = pw; $("#tmpdlg").showModal(); $("#tmp_pw").select(); }
$("#tmp_close").addEventListener("click", () => { $("#tmp_pw").value = ""; $("#tmpdlg").close(); });
$("#tmpdlg").addEventListener("close", () => { $("#tmp_pw").value = ""; });
$("#tmp_copy").addEventListener("click", async () => { try { await navigator.clipboard.writeText($("#tmp_pw").value); toast("คัดลอกแล้ว", 2500); } catch { $("#tmp_pw").select(); toast("เลือกข้อความไว้แล้ว กด Ctrl+C", 4000); } });
let rsUser = null;
function resetUser(u) {
  rsUser = u; $("#rs_user").textContent = u.username; $("#rs_mode").value = "random"; $("#rs_pw").value = ""; $("#rs_pwrow").hidden = true; $("#rs_err").hidden = true; $("#rsdlg").showModal();
}
$("#rs_mode").addEventListener("change", () => { $("#rs_pwrow").hidden = $("#rs_mode").value !== "own"; if (!$("#rs_pwrow").hidden) $("#rs_pw").focus(); });
$("#rs_cancel").addEventListener("click", () => $("#rsdlg").close());
$("#rs_go").addEventListener("click", async () => {
  const own = $("#rs_mode").value === "own"; $("#rs_go").disabled = true;
  try {
    const r = await api(`/api/admin/users/${rsUser.id}/reset`, { method: "POST", json: own ? { password: $("#rs_pw").value } : {} });
    $("#rsdlg").close(); if (own) toast("ตั้งรหัสชั่วคราวให้แล้ว เจ้าของต้องตั้งรหัสใหม่ตอนเข้าระบบครั้งถัดไป", 5000); else showTemp(rsUser.username, r.temp_password);
    admLoadUsers();
  } catch (e) { $("#rs_err").textContent = e.message; $("#rs_err").hidden = false; } finally { $("#rs_go").disabled = false; }
});
async function toggleUser(u) {
  if (u.active && !confirm(`ปิดบัญชี ${u.username} ใช่หรือไม่?\nคนที่ล็อกอินอยู่จะถูกออกจากระบบในคำขอถัดไป`)) return;
  try { await api(`/api/admin/users/${u.id}`, { method: "PUT", json: { active: !u.active } }); toast(u.active ? "ปิดบัญชีแล้ว" : "เปิดบัญชีแล้ว", 3000); admLoadUsers(); } catch (e) { toast(e.message, 6000); }
}
async function rejectUser(u) {
  if (!confirm(`ปฏิเสธคำขอสมัครของ ${u.display_name} (${u.username}) ใช่หรือไม่?\nผู้สมัครจะเข้าระบบไม่ได้และเห็นข้อความว่าไม่ได้รับการอนุมัติ`)) return;
  try { await api(`/api/admin/users/${u.id}/reject`, { method: "POST" }); toast("ปฏิเสธคำขอแล้ว", 3000); admLoadUsers(); } catch (e) { toast(e.message, 6000); }
}
async function deleteUser(u) {
  if (!confirm(`ลบบัญชี ${u.username} ถาวรใช่หรือไม่?`)) return;
  try { await api(`/api/admin/users/${u.id}`, { method: "DELETE" }); toast("ลบบัญชีแล้ว", 3000); admLoadUsers(); } catch (e) { toast(e.message, 6000); }
}
/* the account's own password (forced after the administrator reset it: it cannot be closed until a new one is chosen) */
let pwForced = false;
function openPwDlg(forced) {
  pwForced = !!forced; ["#pw_cur", "#pw_new", "#pw_new2"].forEach((x) => ($(x).value = "")); $("#pw_err").hidden = true;
  $("#pw_must").hidden = !forced; $("#pw_cancel").hidden = !!forced;
  if (!$("#pwdlg").open) $("#pwdlg").showModal();
  $("#pw_cur").focus();
}
$("#chgpw").addEventListener("click", () => openPwDlg(false));
$("#pwdlg").addEventListener("cancel", (e) => { if (pwForced) e.preventDefault(); });
$("#pw_cancel").addEventListener("click", () => $("#pwdlg").close());
$("#pw_save").addEventListener("click", async () => {
  const fail = (t) => { $("#pw_err").textContent = t; $("#pw_err").hidden = false; };
  if ($("#pw_new").value !== $("#pw_new2").value) return fail("รหัสใหม่ที่พิมพ์สองครั้งไม่ตรงกัน");
  $("#pw_save").disabled = true;
  try {
    await api("/api/me/password", { json: { current: $("#pw_cur").value, new: $("#pw_new").value } });
    const was = pwForced; pwForced = false; $("#pwdlg").close(); toast("เปลี่ยนรหัสผ่านแล้ว", 4000); if (was) location.reload();
  } catch (e) { fail(e.message); } finally { $("#pw_save").disabled = false; }
});


/* ---------- options when the timetable is incomplete: why (proved), what to decide, a draft, and "use this one" ---------- */
let sfDraft = null, sfPoll = 0;
$("#sf_close").addEventListener("click", closeShortfall);
$("#sfdlg").addEventListener("cancel", () => { sfStop(); });
function sfStop() { clearTimeout(sfPoll); sfPoll = 0; }
function closeShortfall() { sfStop(); if (sfDraft && !sfDraft.used) api("/api/shortfall/draft/" + sfDraft.id, { method: "DELETE" }).catch(() => {}); sfDraft = null; $("#sfdlg").close(); }
const sfCand = (x) => `${x.name}${x.dept ? ` (${x.dept})` : ""} · ภาระ ${x.before} → ${x.after} คาบ จากที่สอนได้ ${x.capacity}${x.fits ? "" : " · เกินเวลาว่าง"}`;
async function openShortfall() {
  const body = $("#sf_body"); body.innerHTML = '<p class="muted">กำลังตรวจจากข้อมูลจริง…</p>'; sfDraft = null;
  if (!$("#sfdlg").open) $("#sfdlg").showModal();
  let d; try { d = await api("/api/shortfall/options"); } catch (e) { body.innerHTML = `<div class="msg e">${esc(e.message)}</div>`; return; }
  const causes = d.causes || [];
  let h = `<p>ตอนนี้ตารางหลักขาด <b>${d.missing} คาบ</b> จาก ${d.demand} คาบ` + (d.proved_min ? ` · พิสูจน์ได้แล้วว่าขาดอย่างน้อย <b>${d.proved_min} คาบ</b> ไม่ว่าจัดแบบไหน` : "") + "</p>";
  h += "<p class=\"sub muted\">ทุกอย่างด้านล่างเป็นฉบับร่าง ตารางหลักจะเปลี่ยนก็ต่อเมื่อกด “ใช้ฉบับนี้” เท่านั้น เงื่อนไขพิเศษที่ตั้งไว้แล้วยังคงใช้ทุกข้อ</p>";
  causes.forEach((c) => { h += `<div class="sfcause"><b>สาเหตุที่พิสูจน์ได้</b><br>${esc(c.text)}</div>`; });
  causes.filter((c) => c.kind === "teacher_capacity").forEach((c) => {
    h += `<h4>ทางเลือกสำหรับครู ${esc(c.teacher)}</h4>`;
    (d.options[c.teacher_id] || []).forEach((o, n) => {
      const ok = !o.no_eligible && o.eligible.length;
      h += `<div class="sfopt" data-opt="${esc(c.teacher_id)}:${n}"><b>${esc(o.text)}</b>
        <div class="sub">ครู ${esc(o.from_name)}: ${o.from_before} → ${o.from_after} คาบ (สอนได้สูงสุด ${o.from_capacity}) · วิชา ${esc(o.subjects.join(", "))}</div>`;
      if (ok) {
        h += `<label>เลือกครูที่มีสิทธิ์สอนวิชานี้ใน teach.csv<br><select class="sf_t">${o.eligible.map((x) => `<option value="${esc(x.teacher_id)}">${esc(sfCand(x))}</option>`).join("")}</select></label>`;
      } else {
        h += `<div class="sfno"><b>ไม่มีครูทดแทน</b> ไม่มีครูคนอื่นมีสิทธิ์สอนวิชานี้ตามข้อมูล (teach.csv) ระบบจึงไม่โอนให้เอง</div>`;
        if (o.grantable.length) h += `<details><summary>ถ้ากติกาอนุญาตให้แก้ข้อมูล: เพิ่มครูที่สอนได้จริง</summary>
          <label>เลือกครูที่จะให้สอน (แสดงภาระก่อนและหลังรับงาน)<br><select class="sf_t">${o.grantable.map((x) => `<option value="${esc(x.teacher_id)}">${esc(sfCand(x))}</option>`).join("")}</select></label>
          <label class="sfconfirm"><input type="checkbox" class="sf_ok"><span>ยืนยันว่าจะมอบหมายวิชานี้ทั้ง ${o.groups.length} กลุ่ม (${esc(o.groups.join(", "))}) ให้ครูคนนี้ ทั้งที่ข้อมูลยังไม่มีสิทธิ์นี้ ระบบจะบันทึกไว้ในรายการเงื่อนไข และยกเลิกได้</span></label></details>`;
      }
      if (ok || o.grantable.length) h += `<div class="sfrow"><button type="button" class="btn sm primary sf_try" data-grant="${ok ? 0 : 1}">ลองจัดใหม่</button></div>`;
      h += "</div>";
    });
    if (!(d.options[c.teacher_id] || []).length) h += '<div class="sfno">ไม่พบชุดวิชาที่โอนแล้วแก้ปัญหานี้ได้ ต้องแก้ที่ข้อมูล</div>';
  });
  if (d.unproved) h += `<div class="sfno"><b>รอบนี้ยังจัดได้ไม่ครบ</b>${d.proved_min ? ` (ส่วนที่เหลืออีก ${d.unproved} คาบ)` : ""} · ${esc(d.note)}<div class="sfrow"><button type="button" class="btn sm sf_retry">ลองจัดใหม่ด้วยเวลานานขึ้น (ไม่แก้ข้อมูล)</button></div></div>`;
  if (!causes.length && !d.unproved) h += '<div class="sfno">ไม่พบส่วนที่ขาด</div>';
  const rec = d.recommended;
  const top = rec ? `<div class="sfrec"><span class="pill ok">วิธีที่ระบบเลือกให้ (ดีที่สุดที่หาได้)</span>
      <h4>${esc(rec.text)} → ครู ${esc(rec.teacher_name)}</h4>
      <p>ครู ${esc(rec.from_name)} สอน ${rec.from_before} → ${rec.from_after} คาบ (สอนได้สูงสุด ${rec.from_capacity}) · ครู ${esc(rec.teacher_name)} ภาระ ${rec.before} → ${rec.after} คาบ จากที่สอนได้ ${rec.capacity} · ครูที่รับมีสิทธิ์สอนวิชานี้ตามข้อมูล (teach.csv) อยู่แล้ว · เงื่อนไขที่ตั้งไว้ใช้ครบทุกข้อ</p>
      <p class="muted">กด “ใช้วิธีนี้” ระบบจัดตารางฉบับร่างให้ก่อน ถ้าวางได้ไม่น้อยกว่าเดิมและไม่มีคาบชน จะใช้เป็นตารางหลักทันที แล้วแสดงตารางสุดท้าย</p>
      <div class="sfrow"><button type="button" class="btn primary lg" id="sf_auto">ใช้วิธีนี้</button><button type="button" class="btn" id="sf_keep">ใช้ตารางที่ได้ตอนนี้ (ขาด ${d.missing} คาบ)</button></div>
      <div class="sfrow"><button type="button" class="btn sm" id="sf_moreb" aria-expanded="false">ทางเลือกอื่น</button><button type="button" class="btn sm" id="sf_retryb">จัดใหม่ด้วยเวลานานขึ้น</button></div></div>`
    : `<div class="sfno"><b>ยังไม่มีวิธีที่ระบบเลือกให้อัตโนมัติ</b> ไม่พบครูที่มีสิทธิ์สอนวิชานี้ตามข้อมูล (teach.csv) และมีเวลาพอ ระบบจึงไม่เสนอครูนอกบัญชีเป็นวิธีเริ่มต้น ถ้าจะใช้ครูนอก teach.csv ต้องเลือกเองและติ๊กยืนยันในทางเลือกด้านล่าง หรือแก้ที่ข้อมูล หรือจัดใหม่ด้วยเวลานานขึ้น</div>`;
  body.innerHTML = top + '<div id="sf_draft"></div>' + `<div id="sf_more"${rec ? " hidden" : ""}>${h}</div>`;
  if (rec) {
    $("#sf_auto").addEventListener("click", () => sfRun({ course_ids: rec.course_ids, teacher: rec.teacher, grant: false }, true));
    $("#sf_keep").addEventListener("click", () => closeShortfall());
    $("#sf_moreb").addEventListener("click", (e) => { const m = $("#sf_more"); m.hidden = !m.hidden; e.currentTarget.setAttribute("aria-expanded", m.hidden ? "false" : "true"); });
    $("#sf_retryb").addEventListener("click", () => sfRun({ retry: true }));
  }
  window._sfOpts = d.options;
  $$(".sf_try", body).forEach((b) => b.addEventListener("click", () => {
    const box = b.closest(".sfopt"), [tid, n] = box.dataset.opt.split(":"), o = window._sfOpts[tid][+n];
    const sel = box.querySelector(".sf_t"), grant = b.dataset.grant === "1";
    if (grant && !box.querySelector(".sf_ok").checked) { toast("ต้องติ๊กยืนยันการมอบหมายก่อน"); return; }
    sfRun({ course_ids: o.course_ids, teacher: sel.value, grant, confirm: grant });
  }));
  $$(".sf_retry", body).forEach((b) => b.addEventListener("click", () => sfRun({ retry: true })));
}
async function sfRun(payload, auto = false) {
  const out = $("#sf_draft"); sfStop();
  if (sfDraft && !sfDraft.used) api("/api/shortfall/draft/" + sfDraft.id, { method: "DELETE" }).catch(() => {});
  out.innerHTML = '<div class="sfres"><b id="sf_prog">กำลังจัดฉบับร่าง…</b> <button type="button" class="btn sm" id="sf_cancel">ยกเลิก</button></div>'; out.scrollIntoView({ block: "nearest" });
  let r; try { r = await api("/api/shortfall/draft", { json: payload }); } catch (e) { out.innerHTML = `<div class="msg e">${esc(e.message)}</div>`; return; }
  sfDraft = { id: r.draft_id, job: r.job_id, used: false };
  $("#sf_cancel").addEventListener("click", () => api(`/api/jobs/${r.job_id}/cancel`, { method: "POST" }).catch(() => {}));
  (async function tick() {
    try {
      const j = await api("/api/jobs/" + r.job_id);
      if (j.status === "running") { const p = $("#sf_prog"); if (p) p.textContent = `กำลังจัดฉบับร่าง… ${Math.round(j.elapsed)} / ${Math.round(j.limit)} วินาที`; sfPoll = setTimeout(tick, 1000); return; }
      if (j.status === "error") { out.innerHTML = `<div class="msg e">เกิดข้อผิดพลาด: ${esc(j.error)}</div>`; return; }
      if (j.status === "cancelled" && !j.run_id) { out.innerHTML = '<div class="sfno">ยกเลิกแล้ว ไม่มีฉบับร่าง</div>'; return; }
      const dd = await api("/api/shortfall/draft/" + r.draft_id);
      const sm = dd.summary;
      if (auto && !dd.stale && sm && sm.placed_after >= sm.placed_before && !sm.conflicts_after) {   // the agreed method: use it, then show the final table
        const ap = await api("/api/shortfall/apply", { json: { draft_id: dd.id } });
        try { sessionStorage.setItem("tt_sf_offered", String(ap.run_id)); } catch { /* ignore */ }   // the method was just chosen: not offered again for the timetable it made
        sfDraft.used = true; closeShortfall(); toast(`ใช้วิธีนี้แล้ว วางได้ ${sm.placed_after}/${sm.demand} คาบ`, 6000); await loadSchedule(); goTab("grid"); return;
      }
      if (auto) out.insertAdjacentHTML("beforebegin", '<div class="sfno">ฉบับร่างนี้ไม่ได้ผลดีกว่าตารางหลัก จึงยังไม่เปลี่ยนตารางหลัก ดูรายละเอียดด้านล่างแล้วเลือกเอง</div>');
      sfShow(dd);
    } catch (e) {
      if (e.lost) { const p = $("#sf_prog"); if (p) { p.textContent = LOST_TEXT; sfPoll = setTimeout(tick, LOST_WAIT); return; } }
      out.innerHTML = `<div class="msg e">${esc(e.message)}</div>`; }
  })();
}
const SF_ST = { ok: "ผ่าน", violate: "ไม่ผ่าน", na: "ตรวจไม่ได้" };
function sfShow(d) {
  const out = $("#sf_draft");
  if (d.stale) { out.innerHTML = '<div class="sfno">ข้อมูลหรือตารางหลักเปลี่ยนไปแล้ว ฉบับร่างนี้ใช้ไม่ได้ กรุณาลองจัดใหม่</div>'; return; }
  const s = d.summary, better = s.placed_after > s.placed_before, worse = s.placed_after < s.placed_before;
  const cls = s.missing_after === 0 && !s.conflicts_after ? "ok" : "warn";
  const changed = s.rubric.filter((i) => i.change !== "same");
  let h = `<div class="sfres ${cls}"><h4 style="margin-top:0">ฉบับร่าง: ${esc(d.option.text)}</h4>
    <p><b>ฉบับร่างวางได้ ${s.placed_after} / ${s.demand} คาบ</b> · ตารางหลักตอนนี้ ${s.placed_before} / ${s.demand} คาบ
    <span class="${better ? "sfgood" : worse ? "sfbad" : ""}">(${better ? "เพิ่ม " + (s.placed_after - s.placed_before) + " คาบ" : worse ? "ลด " + (s.placed_before - s.placed_after) + " คาบ" : "เท่าเดิม"})</span>
    · คาบชน ${s.conflicts_after} จุด · ใช้เวลา ${s.seconds} วินาที</p>`;
  if (s.outside_teach_csv.length) h += `<div class="sfno"><b>ใช้สิทธิ์นอก teach.csv:</b> ${s.outside_teach_csv.map(esc).join("; ")}</div>`;
  h += `<p><b>กลุ่มเรียนที่ได้รับผลกระทบ ${s.groups_total} กลุ่ม</b> (ฉบับร่างจัดใหม่ทั้งตาราง บล็อกที่ต่างจากตารางหลัก ${s.blocks_changed} จาก ${s.blocks_total}): ${s.groups.slice(0, 8).map((g) => `${esc(g.group)} (${g.blocks_changed})`).join(", ") || "ไม่มี"}</p>`;
  h += `<p><b>เงื่อนไขที่ยังใช้อยู่ ${s.conditions_kept.length} ข้อ</b> (ตรวจแล้วตามผลตรวจด้านล่าง):</p><ul>${s.conditions_kept.map((t) => `<li>${esc(t)}</li>`).join("") || "<li>ไม่มี</li>"}</ul>`;
  h += `<p><b>ผลตรวจแต่ละข้อ</b></p><table>${s.checks.map((c) => `<tr><td>${esc(c.label)}</td><td class="${c.na ? "" : c.ok ? "sfgood" : "sfbad"}">${c.na ? "ตรวจไม่ได้" : c.ok ? "ผ่าน" : "ไม่ผ่าน " + c.count}</td></tr>`).join("")}</table>`;
  if (changed.length) h += `<p style="margin-top:12px"><b>เกณฑ์กรรมการที่เปลี่ยนจากตารางหลัก</b></p><table>${changed.map((i) => `<tr><td>ข้อ ${i.n}</td><td>${esc(i.text)}</td><td>${SF_ST[i.before]} → <b class="${i.change === "better" ? "sfgood" : "sfbad"}">${SF_ST[i.after]}</b></td></tr>`).join("")}</table>`;
  if (s.rubric_counts) h += `<p class="muted" style="font-size:14px">เกณฑ์กรรมการในฉบับร่าง: ผ่าน ${s.rubric_counts.ok} · ไม่ผ่าน ${s.rubric_counts.violate} · ตรวจไม่ได้ ${s.rubric_counts.na}</p>`;
  if (s.still_missing.length) h += `<p class="sfbad"><b>ยังขาด ${s.missing_after} คาบ:</b> ${s.still_missing.slice(0, 5).map((m) => `${esc(m.subject)} (${esc(m.group)}) ขาด ${m.missing}`).join(" · ")}</p>`;
  h += `<div class="sfrow"><button type="button" class="btn primary" id="sf_use">ใช้ฉบับนี้</button><button type="button" class="btn" id="sf_drop">ทิ้งฉบับร่าง</button></div>
    <p class="muted" style="font-size:14px">${worse ? "ฉบับนี้วางได้น้อยกว่าตารางหลัก " : ""}กด “ใช้ฉบับนี้” แล้วตารางหลักจะเปลี่ยนเป็นฉบับนี้ ถ้าไม่กด ตารางหลักไม่เปลี่ยนเลย</p></div>`;
  out.innerHTML = h;
  $("#sf_drop").addEventListener("click", async () => { await api("/api/shortfall/draft/" + d.id, { method: "DELETE" }).catch(() => {}); sfDraft = null; out.innerHTML = '<div class="sfno">ทิ้งฉบับร่างแล้ว ตารางหลักไม่เปลี่ยน</div>'; });
  $("#sf_use").addEventListener("click", async () => {
    if (!confirm(`ใช้ฉบับร่างนี้เป็นตารางหลัก?\nวางได้ ${s.placed_after}/${s.demand} คาบ (เดิม ${s.placed_before}/${s.demand})`)) return;
    let ap; try { ap = await api("/api/shortfall/apply", { json: { draft_id: d.id } }); } catch (e) { toast(e.message, 7000); return; }
    try { sessionStorage.setItem("tt_sf_offered", String(ap.run_id)); } catch { /* ignore */ }
    sfDraft.used = true; closeShortfall(); toast("ใช้ฉบับร่างเป็นตารางหลักแล้ว"); await loadSchedule();
  });
}


/* ---------- output.csv: one click to download, one to read it on screen ---------- */
/* One answer to "can this go to the judges?": a verdict, the reasons when it cannot, and the file. Official-format data is judged by the
   judges' own rows (rubric), other data by clashes and missing periods only. */
function readyVerdict(rep) {
  const v = rep.verification, m = rep.metrics, rb = rep.rubric || {}, items = rb.items || [];
  const judge = items.length && (items[0].src === "validator" || items[0].src === "sections");
  const why = [];
  if (v.conflicts) why.push(`ตารางมีคาบชนกัน ${v.conflicts} จุด`);
  const miss = Math.max(0, m.demand_periods - m.placed_periods);
  if (miss) why.push(`ยังวางไม่ครบ ขาด ${miss.toLocaleString()} คาบ`);
  if (judge) items.filter((i) => i.status === "violate" && !i.soft).forEach((i) => why.push(`ไม่ผ่าน ${i.text}`));
  const na = judge ? items.filter((i) => i.status === "na").length : 0, pass = judge ? items.filter((i) => i.status === "ok").length : 0;
  return { ok: !why.length, why, judge, na, pass, total: items.length };
}
$("#ready_why").addEventListener("click", (e) => { const b = e.target.closest("[data-wfix]"); if (!b) return; if (b.dataset.wfix === "short") openShortfall(); else $("#ready_detail").onclick(); });
function paintReady(rep, official) {
  const box = $("#ready"); if (!box) return;
  if (!(me && me.role === "admin")) { box.hidden = true; return; }   // handing the file in is the administrator's job
  const r = readyVerdict(rep), m = rep.metrics;
  box.hidden = false; box.dataset.state = r.ok ? "ok" : "bad";
  $("#ready_mark").textContent = r.ok ? "✓" : "!";
  $("#ready_title").textContent = r.ok ? (official ? "พร้อมส่งกรรมการ" : "ตารางพร้อมใช้") : (official ? "ยังไม่ควรส่งกรรมการ" : "ตารางยังมีปัญหา");
  const rows = (m.output_rows ?? m.placed_periods).toLocaleString();
  $("#ready_sum").textContent = r.ok
    ? (r.judge ? `ผ่าน ${r.pass} ข้อ${r.na ? ` · ตรวจไม่ได้ ${r.na} ข้อ (ข้อมูลไม่มี)` : ""}` : `ไม่พบคาบชน วางครบ ${m.demand_periods.toLocaleString()} คาบ`) + (official ? ` · ไฟล์มี ${rows} แถว${$("#outdl").dataset.file === "timetable_result.csv" ? " (1 แถวต่อ 1 ช่วงเรียน)" : (m.output_rows ?? m.placed_periods) < m.placed_periods ? " (คาบเรียนรวมนับเป็นแถวเดียว)" : ""}` : "")
    : `พบ ${r.why.length} ปัญหา`;
  $("#ready_why").innerHTML = r.why.slice(0, 3).map((w) => `<li><span>${esc(w)}</span><button type="button" class="btn sm${/^ยังวางไม่ครบ/.test(w) ? " primary" : ""}" data-wfix="${/^ยังวางไม่ครบ/.test(w) ? "short" : "report"}">${/^ยังวางไม่ครบ/.test(w) ? "ดูวิธีแก้" : "ดูจุดที่ผิด"}</button></li>`).join("") + (r.why.length > 3 ? `<li class="muted">และอีก ${r.why.length - 3} ข้อ</li>` : "");
  $("#outdl").hidden = !official; $("#outview").hidden = !official || $("#outdl").dataset.file !== "output.csv";
  $("#outdl").classList.toggle("primary", r.ok); $("#outdl").dataset.ready = r.ok ? "1" : "0"; $("#outdl").textContent = `ดาวน์โหลด ${$("#outdl").dataset.file || "output.csv"}${r.ok ? "" : " (ยังไม่ผ่าน)"}`;
  $("#ready_detail").hidden = !r.judge && r.ok;
  $("#ready_detail").onclick = () => { goTab("report"); const p = $("#rubricpanel"); if (p) p.scrollIntoView({ behavior: "smooth", block: "start" }); };
}
var specAsked = false;
document.addEventListener("click", (e) => {   // before anything else: the link gets the college of THIS tab, whoever wrote the link and whenever
  const a = e.target.closest && e.target.closest('a[href^="/api/export"]'); if (!a) return;
  fixExportLinks();
  if (!/^\/api\/export\/(official|sections)(\?|$)/.test(a.getAttribute("href"))) return;   // only the file for the judges is asked about, from every button that gives it
  if ($("#outdl").dataset.ready === "0" && !confirm("ตารางนี้ยังมีข้อที่ไม่ผ่าน ถ้าส่งกรรมการอาจโดนตัดคะแนน ต้องการดาวน์โหลดต่อใช่หรือไม่?")) { e.preventDefault(); return; }
  const own = (window._condList || []).filter((c) => c.action !== "groups_joint_common");   // the two default joint-class rules do not count as the round's own rules
  if (!own.length && !specAsked) {
    if (!confirm("ยังไม่ได้ใส่ข้อกำหนดพิเศษของรอบนี้ (ที่กรรมการแจกในวันแข่ง) ถ้ามีแล้ว กดยกเลิกแล้วไปที่เมนู จัดตาราง › เงื่อนไข เพื่อใส่ก่อนส่ง ถ้าไม่มี กดตกลงเพื่อดาวน์โหลดต่อ")) { e.preventDefault(); return; }
    specAsked = true;
  }
}, true);
$("#oc_close").addEventListener("click", () => $("#ocdlg").close());
$("#outview").addEventListener("click", async () => {
  const body = $("#oc_body"); body.innerHTML = '<p class="muted">กำลังอ่านไฟล์…</p>'; $("#ocdlg").showModal();
  let d; try { d = await api("/api/export/official/preview"); } catch (e) { body.innerHTML = `<div class="msg e">${esc(e.message)}</div>`; return; }
  body.innerHTML = `<p><b>${d.total.toLocaleString()} แถว</b> · ${d.header.length} คอลัมน์ ${d.rows.length < d.total ? `· แสดง ${d.rows.length} แถวแรก ไฟล์ที่ดาวน์โหลดมีครบทุกแถว` : ""}</p>
    <div class="ocscroll"><table class="octable"><tr>${d.header.map((h) => `<th>${esc(h)}</th>`).join("")}</tr>${d.rows.map((r) => `<tr>${r.map((x) => `<td>${esc(x)}</td>`).join("")}</tr>`).join("")}</table></div>
    <h4 style="margin:14px 0 6px">ตรวจไฟล์นี้ก่อนส่ง</h4>${d.checks.map((c) => `<div class="check"><span class="pill ${c.ok ? "ok" : "bad"}">${c.ok ? "ผ่าน" : "ไม่ผ่าน"}</span><span>${esc(c.label)} <small class="muted">${esc(c.detail)}</small></span></div>`).join("")}
    <div class="sfrow"><a class="btn primary" href="/api/export/official" download="output.csv">ดาวน์โหลด output.csv</a></div>`;
  fixExportLinks();
});
