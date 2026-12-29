/* The live chat in the corner (administrator): order anything in Thai. The server only proposes; nothing changes until the button on the card is pressed. */
var LC = { hist: [], busy: false, college: null, job: 0, waiting: null };
const lcEl = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
const lcBtn = (cls, text, fn) => { const b = lcEl("button", "btn sm " + cls, text); b.type = "button"; b.addEventListener("click", fn); return b; };

function lcSay(who, text) {
  const b = lcEl("div", "bub " + who, text), log = $("#lc_log");
  log.append(b); log.scrollTop = log.scrollHeight;
  if (who !== "me" && $("#lc").hidden) $("#lc_dot").hidden = false;
  return b;
}
const lcEnd = () => { const log = $("#lc_log"); log.scrollTop = log.scrollHeight; };
function lcRemember(role, content, kind) { LC.hist.push({ role, content, kind }); LC.hist = LC.hist.slice(-12); }

async function lcOpen() {
  $("#lc").hidden = false; $("#lc_open").setAttribute("aria-expanded", "true"); $("#lc_dot").hidden = true; document.body.classList.add("lcopen");
  if (LC.college !== collegeId()) { LC.college = collegeId(); lcClear(); }
  await lcStatus();
  $("#lc_text").focus();
}
function lcClose() { $("#lc").hidden = true; $("#lc_open").setAttribute("aria-expanded", "false"); document.body.classList.remove("lcopen"); $("#lc_open").focus(); }
function lcClear() { LC.hist = []; $("#lc_log").replaceChildren(); lcSay("bot", "สั่งงานเป็นภาษาไทยได้เลย เช่น แก้ข้อมูลครู ย้ายคาบ หาครูสอนแทน ก่อนเปลี่ยนอะไรจะมีการ์ดให้ตรวจและกดยืนยันทุกครั้ง"); }
async function lcStatus() {
  if (!collegeId()) { $("#lc_ex").replaceChildren(); $("#lc_undo").hidden = true; return; }
  let s; try { s = await api("/api/live/status"); } catch { return; }
  $("#lc_mode").textContent = s.llm ? "AI พร้อมใช้งาน" : "โหมดคำสั่งพื้นฐาน (ไม่ได้ต่อ AI)";
  $("#lc_undo").hidden = !s.undo; $("#lc_undo").title = s.undo ? "ย้อนกลับ: " + s.undo : "";
  $("#lc_ex").hidden = LC.hist.length > 0;
  $("#lc_ex").replaceChildren(...s.examples.map((x) => { const b = lcEl("button", "chip", x.trim()); b.type = "button"; b.addEventListener("click", () => { if (/\s$/.test(x)) { $("#lc_text").value = x; $("#lc_text").focus(); } else lcSend(x); }); return b; }));
}

async function lcSend(text) {
  text = (text || $("#lc_text").value).trim();
  if (!text || LC.busy) return;
  LC.busy = true; $("#lc_text").value = ""; $("#lc_go").disabled = true; $("#lc_ex").hidden = true;
  $$("#lc_log .lcchoices").forEach((e) => e.remove());   // an old question is no longer waiting for an answer
  lcSay("me", text); lcRemember("user", text);
  const wait = lcSay("bot", "กำลังอ่านคำสั่ง…"); wait.classList.add("muted");
  try {
    const r = await api("/api/live/chat", { json: { messages: LC.hist } });
    wait.remove(); lcRemember("assistant", r.text || "", r.type); lcShow(r);
  } catch (e) { wait.remove(); lcSay("bot", e.message); }
  finally { LC.busy = false; $("#lc_go").disabled = false; if (matchMedia("(pointer:fine)").matches) $("#lc_text").focus(); }
}

function lcShow(r) {
  const b = lcSay("bot" + (r.type === "ask" ? " ask" : ""), r.text || "");
  if ((r.list || []).length) {
    const ul = lcEl("ul", "lclist"), all = r.list, first = 8;
    all.forEach((x, i) => { const sp = (r.spots || [])[i], li = lcEl("li", "", sp ? undefined : x);
      if (sp) { const g = lcEl("button", "lcgo", x); g.type = "button"; g.title = "เปิดตารางนี้"; g.addEventListener("click", () => lcGo(sp, r)); li.append(g); }
      if (i >= first) li.hidden = true; ul.append(li); });
    b.append(ul);
    if (all.length > first) { const m = lcBtn("linkish", `ดูอีก ${all.length - first} รายการ`, () => { ul.querySelectorAll("li").forEach((li) => (li.hidden = false)); m.remove(); }); b.append(m); }
  }
  if (r.mark && (r.spots || []).length) b.append(lcEl("small", "muted", "กดชื่อเพื่อเปิดตารางและดูคาบที่ว่าง (สีเขียว)"));
  if (r.go) b.append(lcBtn("out", "เปิดตารางนี้", () => lcGo(r.go, {})), " ");
  if (r.link) { const a = lcEl("a", "btn sm primary", r.link.label); a.href = r.link.url; a.setAttribute("download", ""); b.append(a); }
  if ((r.rejected || []).length) b.append(lcEl("div", "msg w", r.rejected.join(" · ")));
  if ((r.choices || []).length) {
    const box = lcEl("div", "chips lcchoices"); box.setAttribute("role", "group"); box.setAttribute("aria-label", "เลือกคำตอบ");
    r.choices.forEach((x) => { const c = lcEl("button", "chip", x); c.type = "button"; c.addEventListener("click", () => lcSend(x)); box.append(c); });
    b.append(box);
  }
  const why = /\((.+)\)/.exec(r.mode || ""); if (why) b.append(lcEl("small", "muted", why[1]));
  if (r.open) openView(r.open === "export" ? "export" : r.open);
  if (r.type === "undo") lcAskUndo();
  if (r.type === "propose") { const card = lcCard(r); if (r.plans) lcPlans(r, card); else if (r.what_if) lcTry(r, card); }
  lcEnd();
}

async function lcGo(sp, r) {   // the timetable of one room / teacher / group, with the free periods that were asked about coloured
  if (matchMedia("(max-width:640px)").matches) lcClose();
  await openEntity(sp.view, sp.id, r.mark ? { ...r.mark, view: sp.view, ids: r.spots.map((x) => x.id) } : null);
}

/* one command: what it is, and before → after */
function lcCommand(c) {
  const d = lcEl("div", "lccmd" + (c.danger ? " danger" : "")); d.append(lcEl("b", "", c.text));
  if ((c.rows || []).length) {
    const t = lcEl("table");
    c.rows.forEach(([k, a, z]) => {
      const tr = lcEl("tr"); tr.append(lcEl("th", "", k));
      const td = lcEl("td"); if (a) td.append(lcEl("del", "", a)); if (a && z) td.append(" → "); if (z) td.append(lcEl("ins", "", z));
      tr.append(td); t.append(tr);
    });
    d.append(t);
  }
  (c.also || []).forEach((x) => d.append(lcEl("div", "lcalso", x)));
  if (c.warn) d.append(lcEl("div", "lcalso", c.warn));
  return d;
}
function lcEffect(p) {
  if (!p.has_schedule) return "ยังไม่มีตาราง เปลี่ยนแล้วใช้ตอนจัดครั้งแรก";
  if (p.fresh) return "จัดใหม่ทั้งตาราง";
  if (p.loose) return `ตารางเดิมใช้ต่อได้ ${p.kept} จาก ${p.blocks} ช่วง อีก ${p.loose} ช่วงต้องหาที่ใหม่ ระบบจะจัดให้หลังยืนยัน`;
  return p.regenerate ? "ระบบจะปรับตารางให้หลังยืนยัน โดยย้ายเท่าที่จำเป็น" : "ไม่กระทบตารางหลัก";
}
function lcCard(r) {
  const p = r.preview, box = lcEl("div", "lccard");
  r.commands.forEach((c) => box.append(lcCommand(c)));
  box.append(lcEl("p", "lceffect", r.commands.some((c) => c.action === "teacher_leave") ? "แก้เฉพาะสัปดาห์นั้น ตารางหลักไม่เปลี่ยน" : lcEffect(p)));
  if (p.lost.length) box.append(lcEl("div", "msg w", "เงื่อนไขที่จะใช้ต่อไม่ได้: " + p.lost.join(" · ")));
  const row = lcEl("div", "lcrow"), danger = r.commands.some((c) => c.danger);
  const yes = lcBtn(danger ? "danger" : "primary", danger ? "ลบเลย" : "ยืนยัน", () => lcDo(r, box));
  row.append(yes);
  if (p.has_schedule && p.regenerate) row.append(lcBtn("out", "ลองดูผลก่อน", () => lcTry(r, box)), lcBtn("out", "เทียบหลายแผน", () => lcPlans(r, box)));
  row.append(lcBtn("linkish", "ไม่ทำ", () => { lcDone(box, "ไม่ได้ทำ"); lcRemember("assistant", "ผู้ใช้ไม่ยืนยัน จึงไม่ได้ทำ"); }));
  box.append(row); $("#lc_log").append(box); lcEnd();
  return box;
}
function lcDone(box, text) { const row = box.querySelector(".lcrow"); if (row) row.replaceChildren(lcEl("span", "muted", text)); box.classList.add("done"); }
function lcLock(box, on) { box.querySelectorAll("button").forEach((b) => (b.disabled = on)); }

async function lcRefresh(d) {   // the page behind the chat shows the new state
  renderConditions(d.conditions);
  await loadConditions(); await loadSchedule(); await syncStepLocks();
  if (document.body.dataset.page === "manage") loadManage();
  if (d.week && document.body.dataset.page === "schedule") wkGo(d.week);
  lcStatus();
}
async function lcDo(r, box) {
  if (busyRegen) { toast("กำลังจัดตารางอยู่ รอสักครู่"); return; }
  lcLock(box, true);
  let d; try { d = await api("/api/live/do", { json: { commands: r.commands } }); } catch (e) { lcLock(box, false); lcSay("bot", e.message); return; }
  lcDone(box, "✓ ทำแล้ว"); lcRemember("assistant", "ทำแล้ว: " + d.done.join(" · "));
  if (d.regenerate) {
    LC.waiting = lcSay("bot", "บันทึกแล้ว กำลังปรับตาราง…");
    await lcRefresh(d); regenerate(d.done, d.fresh);
  } else { const b = lcSay("bot", d.week ? "บันทึกแล้ว ตารางหลักไม่เปลี่ยน " : "เรียบร้อย "); if (d.week) b.append(lcBtn("out", "ดูตารางสัปดาห์นั้น", async () => { await openView("timetable"); wkGo(d.week); })); await lcRefresh(d); }
}
/* showNotice (app.js) tells the chat how a run it started ended */
window.lcNotice = (kind, html) => {
  if (!LC.waiting) return;
  const b = LC.waiting; LC.waiting = null;
  const t = lcEl("div"); t.innerHTML = html; t.querySelectorAll(".why,button").forEach((e) => e.remove());   // our own page's text, already escaped where it was made
  const line = [...t.querySelectorAll("b,li,p")].map((e) => e.textContent.trim()).filter(Boolean);
  b.textContent = line.length ? line.join("\n") : t.textContent.trim();
  if (kind === "good" || kind === "warn") b.append(lcEl("br"), lcBtn("out", "ดูตาราง", () => openView("timetable")));
  if (kind === "warn" && /วางได้/.test(b.textContent)) b.append(" ", lcBtn("out", "ดูวิธีแก้คาบที่ขาด", () => openShortfall()));
  if ($("#lc").hidden) $("#lc_dot").hidden = false;
  lcEnd(); lcStatus();
};

/* what-if: the same commands on a copy, compared with the timetable in use */
async function lcTry(r, box) {
  lcLock(box, true);
  const b = lcSay("bot", "กำลังลองจัดบนสำเนา ตารางจริงไม่เปลี่ยน…"), my = ++LC.job;
  const fail = (m) => { b.textContent = m; lcLock(box, false); lcEnd(); };
  let w; try { w = await api("/api/live/whatif", { json: { commands: r.commands } }); } catch (e) { return fail(e.message); }
  const stop = w.job_id ? lcBtn("linkish", "หยุด", () => api(`/api/jobs/${w.job_id}/cancel`, { method: "POST" }).catch(() => {})) : null;
  const t = lcEl("span"); b.replaceChildren(t); if (stop) b.append(" ", stop);
  for (;;) {
    if (my !== LC.job) { b.remove(); return; }
    let j = null;
    if (w.job_id) {
      try { j = await api("/api/jobs/" + w.job_id); } catch (e) { if (e.lost) { t.textContent = LOST_TEXT; await new Promise((ok) => setTimeout(ok, LOST_WAIT)); continue; } return fail(e.message); }
      if (j.status === "running") { t.textContent = `กำลังลองจัดบนสำเนา ตารางจริงไม่เปลี่ยน (${Math.round(j.elapsed)} วินาที)`; await new Promise((ok) => setTimeout(ok, 800)); continue; }
      if (j.status !== "done") return fail(j.status === "error" ? "ลองจัดไม่สำเร็จ: " + j.error : "หยุดแล้ว ตารางจริงไม่เปลี่ยน");
    }
    break;
  }
  let d; try { d = await api("/api/shortfall/draft/" + w.draft_id); } catch (e) { return fail(e.message); }
  if (d.stale || !d.summary) return fail("ข้อมูลเปลี่ยนไประหว่างลอง สั่งใหม่อีกครั้ง");
  b.remove(); lcCompare(r, box, d);
}
function lcCompare(r, box, d) {
  const s = d.summary, c = lcEl("div", "lccard lcwhat");
  c.append(lcEl("b", "", "ถ้าทำแบบนี้"));
  const worse = s.missing_after > s.missing_before || s.conflicts_after > s.conflicts_before;
  const t = lcEl("table"), hd = lcEl("tr"); ["", "ตอนนี้", "หลังทำ"].forEach((x) => hd.append(lcEl("th", "", x))); t.append(hd);
  const line = (k, a, z, bad) => { const tr = lcEl("tr"); tr.append(lcEl("th", "", k), lcEl("td", "", String(a)), lcEl("td", bad ? "bad" : "", String(z))); t.append(tr); };
  line("วางไม่ได้ (คาบ)", s.missing_before, s.missing_after, s.missing_after > s.missing_before);
  line("คาบชน", s.conflicts_before, s.conflicts_after, s.conflicts_after > s.conflicts_before);
  line("ช่วงที่ต้องย้าย", "–", `${s.blocks_changed} จาก ${s.blocks_total}`);
  c.append(t);
  if (s.groups.length) c.append(lcEl("p", "", `กลุ่มที่ตารางเปลี่ยน ${s.groups_total} กลุ่ม: ` + s.groups.slice(0, 4).map((g) => g.group).join(", ") + (s.groups_total > 4 ? " และอื่นๆ" : "")));
  if (s.still_missing.length && worse) c.append(lcEl("p", "", "ที่วางไม่ได้: " + s.still_missing.slice(0, 3).map((m) => `${m.subject} (${m.group})`).join(", ")));
  const row = lcEl("div", "lcrow");
  row.append(lcBtn(worse ? "out" : "primary", "ใช้แบบนี้", async () => {
    lcLock(c, true);
    let a; try { a = await api("/api/shortfall/apply", { json: { draft_id: d.id } }); } catch (e) { lcLock(c, false); lcSay("bot", e.message); return; }
    try { sessionStorage.setItem("tt_sf_offered", String(a.run_id)); } catch { /* ignore */ }
    lcDone(c, "✓ ใช้แล้ว"); lcRemember("assistant", "ทำแล้ว: " + d.option.text); lcSay("bot", "ใช้ตารางใหม่แล้ว"); await lcRefresh(a);
  }), lcBtn("linkish", "ไม่ใช้", () => { api("/api/shortfall/draft/" + d.id, { method: "DELETE" }).catch(() => {}); lcDone(c, "ไม่ได้ใช้ ตารางเดิมอยู่ครบ"); }));
  c.append(row); lcDone(box, "ดูผลด้านล่าง"); $("#lc_log").append(c); lcRemember("assistant", `ลองแล้ว: วางไม่ได้ ${s.missing_after} คาบ ย้าย ${s.blocks_changed} ช่วง`); lcEnd();
}

/* several plans: each way is really scheduled on a copy, one after the other, and shown as soon as it is ready */
async function lcPlans(r, box) {
  lcLock(box, true);
  const b = lcSay("bot", "กำลังคิดแผน…"), my = ++LC.job, ready = {};
  const fail = (m) => { b.textContent = m; lcLock(box, false); lcEnd(); };
  let list; try { list = (await api("/api/live/plans", { json: { commands: r.commands } })).plans; } catch (e) { return fail(e.message); }
  if (list.length < 2) return fail("คำสั่งนี้ทำได้ทางเดียว ใช้ปุ่มบนการ์ดด้านบนได้เลย");
  const wrap = lcEl("div", "lcplans"), t = lcEl("span"); $("#lc_log").append(wrap); lcEnd();
  let halt = false, job = null;
  b.replaceChildren(t, " ", lcBtn("linkish", "พอแค่นี้", () => { halt = true; if (job) api(`/api/jobs/${job}/cancel`, { method: "POST" }).catch(() => {}); }));
  for (const [i, p] of list.entries()) {
    if (halt) break;
    const say = (sec) => { t.textContent = `กำลังลองแผน ${i + 1} จาก ${list.length}: ${p.title}${sec ? ` (${sec} วินาที)` : ""} ตารางจริงไม่เปลี่ยน`; };
    say(0);
    let w; try { w = await api("/api/live/whatif", { json: { commands: r.commands, plan: p.id } }); } catch (e) { wrap.append(lcEl("div", "msg w", `${p.title}: ${e.message}`)); continue; }
    job = w.job_id;
    let ok = !job, j = null;
    while (job) {
      if (my !== LC.job) { b.remove(); return; }
      try { j = await api("/api/jobs/" + job); } catch (e) { if (e.lost) { await new Promise((k) => setTimeout(k, LOST_WAIT)); continue; } break; }
      if (j.status !== "running") { ok = j.status === "done"; break; }
      say(Math.round(j.elapsed)); await new Promise((k) => setTimeout(k, 700));
    }
    job = null;
    if (!ok) { if (!halt) wrap.append(lcEl("div", "msg w", `${p.title}: ลองจัดไม่สำเร็จ`)); continue; }
    ready[p.id] = w.draft_id;
    try { lcPlanCards(r, box, wrap, list, await api("/api/live/plans/compare?ids=" + Object.values(ready).join(",")), false); } catch (e) { b.remove(); wrap.remove(); lcLock(box, false); lcSay("bot", e.message); return; }
  }
  b.remove();
  if (!Object.keys(ready).length) { wrap.remove(); lcLock(box, false); lcSay("bot", "ยังไม่มีแผนที่ลองเสร็จ ตารางจริงไม่เปลี่ยน"); return; }
  const c = await api("/api/live/plans/compare?ids=" + Object.values(ready).join(",")).catch(() => null);
  if (!c) { wrap.remove(); lcLock(box, false); lcSay("bot", "ข้อมูลเปลี่ยนไประหว่างลอง สั่งใหม่อีกครั้ง"); return; }
  lcPlanCards(r, box, wrap, list, c, true); lcDone(box, "เลือกแผนด้านล่าง");
  lcRemember("assistant", "เสนอแผนแล้ว: " + c.rows.map((x) => `${list.find((p) => p.id === x.id).title} (${x.reason})`).join(" / "));
}
function lcPlanCards(r, box, wrap, list, c, final) {
  wrap.querySelectorAll(".lcplan,.lcplanend").forEach((e) => e.remove());
  const names = list.filter((p) => c.rows.some((x) => x.id === p.id));
  names.forEach((p) => {
    const x = c.rows.find((y) => y.id === p.id), best = final && c.best === p.id && c.rows.length > 1, d = lcEl("section", "lccard lcplan" + (best ? " best" : ""));
    const h = lcEl("h4", "", p.title); if (best) h.append(" ", lcEl("span", "pill ok", "แนะนำ")); d.append(h, lcEl("p", "", p.why));
    const t = lcEl("table"), line = (k, v, bad) => { const tr = lcEl("tr"); tr.append(lcEl("th", "", k), lcEl("td", bad ? "bad" : "", v)); t.append(tr); };
    line("ผู้ได้รับผลกระทบ", `ครู ${x.teachers} คน, ${x.groups} กลุ่ม` + (x.students ? ` (${x.students.toLocaleString()} คน)` : ""));
    line("ช่วงที่ย้ายเวลา", `${x.moved} จาก ${x.blocks}` + (x.rooms ? `, ย้ายห้องอย่างเดียว ${x.rooms}` : ""));
    line("วางไม่ได้", x.missing ? `${x.missing} คาบ` : "ไม่มี", x.missing > 0);
    line("คาบชน", x.conflicts ? `${x.conflicts} จุด` : "ไม่มี", x.conflicts > 0);
    line("คาบว่างคั่นของกลุ่ม", `${x.idle_before} → ${x.idle}`);
    if (x.late !== x.late_before) line("วันที่เลิกเย็น", `${x.late_before} → ${x.late}`);
    if (x.left) line("ยังต้องสอนช่วงที่ขอไว้", `${x.left} คาบ`, true);
    d.append(t);
    if (final) d.append(lcEl("p", "lcwhy", x.reason));
    if (x.changes.length) {
      const e = lcEl("details"), ul = lcEl("ul", "lclist"); e.append(lcEl("summary", "", `ดูสิ่งที่เปลี่ยน ${x.changes_total} รายการ`));
      x.changes.forEach((s) => ul.append(lcEl("li", "", s))); if (x.changes_total > x.changes.length) ul.append(lcEl("li", "muted", `และอีก ${x.changes_total - x.changes.length} รายการ`));
      e.append(ul); d.append(e);
    }
    if (final) {
      const row = lcEl("div", "lcrow"); row.append(lcBtn(best ? "primary" : "out", "ใช้แผนนี้", async () => {
        lcLock(wrap, true);
        let a; try { a = await api("/api/shortfall/apply", { json: { draft_id: x.draft_id } }); } catch (e) { lcLock(wrap, false); lcSay("bot", e.message); return; }
        try { sessionStorage.setItem("tt_sf_offered", String(a.run_id)); } catch { /* ignore */ }
        wrap.querySelectorAll(".lcrow").forEach((q) => q.remove()); d.classList.add("used"); d.append(lcEl("p", "muted", "✓ ใช้แผนนี้แล้ว"));
        lcRemember("assistant", "ทำแล้วตามแผน: " + p.title); lcSay("bot", "ใช้ตารางใหม่แล้ว ถ้าเปลี่ยนใจกด “ย้อนกลับ” ได้"); await lcRefresh(a);
      })); d.append(row);
    }
    wrap.append(d);
  });
  const title = (id) => list.find((p) => p.id === id).title;
  if (final) c.twins.forEach((x) => wrap.append(lcEl("p", "muted lcplanend", `“${title(x.id)}” ได้ตารางเดียวกับ “${title(x.of)}” จึงไม่แสดงซ้ำ`)));
  if (final) {
    const end = lcEl("div", "lcplanend lcrow"); end.append(lcBtn("linkish", "ไม่ใช้แผนไหน", () => {
      c.rows.forEach((x) => api("/api/shortfall/draft/" + x.draft_id, { method: "DELETE" }).catch(() => {}));
      wrap.querySelectorAll(".lcrow").forEach((q) => q.remove()); wrap.append(lcEl("p", "muted", "ไม่ได้ใช้ ตารางเดิมอยู่ครบ")); lcRemember("assistant", "ผู้ใช้ไม่เลือกแผนใด ตารางเดิมอยู่ครบ");
    })); wrap.append(end);
    const top = wrap.querySelector(".lcplan"); if (top) top.scrollIntoView({ block: "start" });
  } else lcEnd();
}

async function lcAskUndo() {
  let s; try { s = await api("/api/live/status"); } catch (e) { lcSay("bot", e.message); return; }
  if (!s.undo) { lcSay("bot", "ไม่มีคำสั่งจากแชทให้ย้อนกลับ"); return; }
  const box = lcEl("div", "lccard"); box.append(lcEl("b", "", "ย้อนกลับ: " + s.undo), lcEl("p", "lceffect", "ข้อมูล เงื่อนไข และตารางจะกลับไปเป็นเหมือนก่อนสั่ง สิ่งที่แก้ที่หน้าอื่นหลังจากนั้นจะหายไปด้วย"));
  const row = lcEl("div", "lcrow");
  row.append(lcBtn("primary", "ย้อนกลับ", async () => {
    lcLock(box, true);
    let d; try { d = await api("/api/live/undo", { method: "POST" }); } catch (e) { lcLock(box, false); lcSay("bot", e.message); return; }
    $("#notice").hidden = true;   // it told about the change that is gone now
    lcDone(box, "✓ ย้อนกลับแล้ว"); lcRemember("assistant", "ย้อนกลับแล้ว: " + d.undone); await lcRefresh(d);
  }), lcBtn("linkish", "ไม่ทำ", () => lcDone(box, "ไม่ได้ทำ")));
  box.append(row); $("#lc_log").append(box); lcEnd();
}

$("#lc_open").addEventListener("click", () => ($("#lc").hidden ? lcOpen() : lcClose()));
$("#lc_close").addEventListener("click", lcClose);
$("#lc_undo").addEventListener("click", lcAskUndo);
$("#lc_go").addEventListener("click", () => lcSend());
$("#lc_text").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); lcSend(); } });
$("#lc").addEventListener("keydown", (e) => { if (e.key === "Escape") lcClose(); });
$$("[data-lcopen]").forEach((b) => b.addEventListener("click", lcOpen));
$("#spec_show").addEventListener("click", () => { document.body.classList.toggle("specopen"); });
