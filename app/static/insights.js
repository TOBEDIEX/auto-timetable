/* The dashboard page: five questions, one answer on each card, one chart at a time, and the details of a mark in the panel at the side. */
const IN = { d: null, tab: "", sort: "busy", metric: "gaps", all: false, seq: 0 };
const IN_TABS = [["health", "สุขภาพตาราง", "checkc"], ["rooms", "การใช้ห้อง", "door"], ["teachers", "ภาระครู", "user"], ["comfort", "ความสบายของนักศึกษา", "users"], ["bottleneck", "คอขวดของวิทยาลัย", "layers"]];
const inDay = (s) => s.replace(/^วัน/, "").replace("พฤหัสบดี", "พฤหัสฯ");
const inShort = (s) => ({ จันทร์: "จ.", อังคาร: "อ.", พุธ: "พ.", พฤหัสบดี: "พฤ.", ศุกร์: "ศ.", เสาร์: "ส.", อาทิตย์: "อา." }[s.replace(/^วัน/, "")] || s);
const inAdmin = () => !!me && me.role === "admin";
const inTag = (lv, t) => `<span class="intag ${lv}"><i aria-hidden="true">${lv === "bad" ? "!" : lv === "warn" ? "▲" : lv === "ok" ? "✓" : "–"}</i>${esc(t)}</span>`;

async function loadInsights() {
  const box = $("#in_body"), my = ++IN.seq;
  if (!IN.d) box.innerHTML = '<p class="muted">กำลังคำนวณจากตารางปัจจุบัน…</p>';
  let d; try { d = await api("/api/insights"); } catch (e) {
    if (my !== IN.seq) return;
    IN.d = null; $("#in_cards").innerHTML = "";
    box.innerHTML = `<div class="inempty"><b>${esc(e.message)}</b>${inAdmin() ? '<button class="btn primary" type="button" data-infix="upload">นำเข้าข้อมูล</button>' : ""}</div>`; return;
  }
  if (my !== IN.seq) return;
  IN.d = d; IN.all = false;
  if (!IN.tab || (!d.has_run && !["teachers", "bottleneck"].includes(IN.tab))) IN.tab = d.has_run ? "health" : "bottleneck";
  inPaint();
}
function inAnswers(d) {   // one line for each question
  const n = (a, f) => (a || []).filter(f).length, t = d.teachers.rows, b = [...d.bottleneck.rooms, ...d.bottleneck.teachers], wait = ["–", "ดูได้หลังจัดตาราง", ""];
  const over = n(t, (x) => x.level === "over"), near = n(t, (x) => x.level === "near"), sh = n(b, (x) => x.level === "short"), ti = n(b, (x) => x.level === "tight");
  const o = {
    teachers: over ? [`${over} คน`, "ภาระเกินเวลาที่สอนได้", "bad"] : near ? [`${near} คน`, `ภาระตั้งแต่ ${d.limits.near}% ไม่มีใครเกิน`, "warn"] : ["ไม่มีใครเกิน", `เฉลี่ยคนละ ${d.teachers.avg} คาบ`, "ok"],
    bottleneck: sh ? [`${sh} จุด`, "ครูหรือห้องไม่พอ", "bad"] : ti ? [`${ti} จุด`, "พอ แต่แทบไม่เหลือเผื่อ", "warn"] : ["พอทุกด้าน", "ทั้งครูและห้อง", "ok"],
    health: wait, rooms: wait, comfort: wait,
  };
  if (d.has_run) {
    const h = d.health, hv = n(d.rooms, (r) => r.level === "heavy"), lt = n(d.rooms, (r) => r.level === "light"), un = n(d.groups, (g) => g.gaps || g.run >= d.limits.run);
    o.health = h.must.length ? [`ต้องแก้ ${h.must.length} เรื่อง`, "ก่อนนำไปใช้", "bad"] : [`${h.pct}%`, "ของวันเรียนไม่มีข้อสังเกต", h.pct >= 80 ? "ok" : "warn"];
    o.rooms = hv ? [`${hv} ห้อง`, `ใช้หนัก · ว่างบ่อย ${lt} ห้อง`, "warn"] : [`${lt} ห้อง`, "ว่างบ่อย · ไม่มีห้องที่ใช้หนัก", ""];
    o.comfort = un ? [`${un} กลุ่ม`, "มีคาบว่างคั่นหรือเรียนติดกันนาน", "warn"] : ["ทุกกลุ่มสบาย", "ไม่มีคาบว่างคั่น", "ok"];
  }
  return o;
}
function inPaint() {
  const d = IN.d, a = inAnswers(d);
  $("#in_cards").innerHTML = IN_TABS.map(([k, name, ic]) => `<button type="button" role="tab" class="incard ${a[k][2]}" data-k="${k}" aria-selected="${k === IN.tab}" aria-controls="in_body"${a[k][0] === "–" ? " disabled" : ""}>
    <span><svg aria-hidden="true"><use href="#i-${ic}"/></svg>${name}</span><b>${esc(a[k][0])}</b><small>${esc(a[k][1])}</small></button>`).join("");
  sideClose();
  $("#in_body").innerHTML = (d.has_run ? "" : `<div class="inempty"><b>ยังไม่ได้จัดตาราง</b><span>ตอนนี้ดูได้จากข้อมูลว่าครูและห้องพอไหม</span>${inAdmin() ? '<button class="btn primary sm" type="button" data-infix="generate">จัดตาราง</button>' : ""}</div>`)
    + { health: inHealth, rooms: inRooms, teachers: inTeachers, comfort: inComfort, bottleneck: inBottle }[IN.tab](d);
}
const inHead = (h, p, right = "") => `<div class="inhead"><div><h3>${h}</h3><p>${p}</p></div>${right}</div>`;
const inSeg = (name, cur, opts) => `<div class="seg" role="group" data-inseg="${name}">${opts.map(([k, t]) => `<button type="button" data-o="${k}" aria-pressed="${k === cur}">${t}</button>`).join("")}</div>`;
/* one row of a bar chart; the whole row is the button */
const inBar = (o) => `<button type="button" class="inbar${o.tone ? " " + o.tone : ""}" data-pick="${esc(o.pick)}" title="${esc(o.tip)}"><span class="nm">${esc(o.name)}</span><span class="tr"><i style="width:${Math.max(o.w, o.w ? 1 : 0)}%"></i>${o.mark ? `<u style="left:${o.mark}%"></u>` : ""}</span><span class="v">${o.v}</span></button>`;
const inMore = (n, lim) => (n > lim && !IN.all ? `<button type="button" class="btn sm out" data-inall>แสดงทั้งหมด ${n} รายการ</button>` : "");

function inHealth(d) {
  const h = d.health, mx = Math.max(1, ...h.soft.map((s) => s.days));
  const must = h.must.map((m, i) => `<div class="inmust"><span class="inmark" aria-hidden="true">!</span><b>${esc(m.label)}</b><button type="button" class="btn sm" data-pick="must:${i}">ดูรายการ</button>${inAdmin() || m.fix === "teachers" ? `<button type="button" class="btn sm primary" data-infix="${m.fix}">${m.fix === "shortfall" ? "ดูวิธีแก้" : m.fix === "teachers" ? "ดูภาระครู" : "ดูผลตรวจ"}</button>` : ""}</div>`).join("");
  return `<section class="panel inpanel">${inHead("สุขภาพของตารางโดยรวม", h.must.length ? "มีเรื่องที่ต้องแก้ก่อนนำตารางไปใช้" : "ไม่มีเรื่องที่ต้องแก้ ที่เหลือเป็นข้อสังเกตเรื่องความสบาย")}
    ${must}
    <div class="inhero"><b>${h.pct}%</b><p>ของวันเรียนไม่มีข้อสังเกต<small>${h.clean.toLocaleString()} จาก ${h.total.toLocaleString()} วันเรียน (หนึ่งกลุ่ม หนึ่งวัน นับเป็น 1)</small></p></div>
    <h4>${h.soft.length ? "สาเหตุที่ทำให้คุณภาพลดลง" : "ไม่พบสาเหตุที่ทำให้คุณภาพลดลง"}</h4>
    <div class="inbars">${h.soft.map((s, i) => inBar({ pick: "soft:" + i, name: s.label, w: Math.round(100 * s.days / mx), v: `${s.days} วัน <small>${s.pct}%</small>`, tip: `${s.label} ${s.days} จาก ${h.total} วันเรียน` })).join("")}</div>
    ${h.soft.length ? '<p class="innote">กดที่แท่งเพื่อดูว่าเกิดกับกลุ่มไหน วันไหน · วันเดียวมีได้หลายสาเหตุ</p>' : ""}
    ${h.soft.length && inAdmin() ? '<button type="button" class="btn" data-infix="plans">ลองจัดใหม่แล้วดูผลก่อน</button>' : ""}</section>`;
}
function inRooms(d) {
  const rs = IN.sort === "busy" ? d.rooms : [...d.rooms].reverse(), lim = 20, show = IN.all ? rs : rs.slice(0, lim);
  return `<section class="panel inpanel">${inHead("ห้องไหนใช้หนัก ห้องไหนว่างบ่อย", "ตัวเลขคือร้อยละของเวลาที่ห้องเปิด กดที่แถวเพื่อดูทั้งสัปดาห์", inSeg("sort", IN.sort, [["busy", "ใช้หนักก่อน"], ["free", "ว่างก่อน"]]))}
    <div class="tablewrap"><table class="inheat"><thead><tr><th>ห้อง</th>${d.days.map((x) => `<th><span class="dl">${esc(inDay(x))}</span><span class="ds" aria-hidden="true">${esc(inShort(x))}</span></th>`).join("")}<th>ทั้งสัปดาห์</th></tr></thead><tbody>
    ${show.map((r) => `<tr tabindex="0" role="button" data-pick="room:${esc(r.id)}" aria-label="${esc(r.name)} ใช้ ${r.pct}%"><th>${esc(r.name)}<small>${esc(inKind(r.type))} · ${r.seats} ที่นั่ง</small></th>${r.days.map((x, i) => { const v = x.open ? Math.round(100 * x.used / x.open) : 0; return `<td title="${esc(r.name)} ${esc(d.days[i])}: ใช้ ${x.used} จาก ${x.open} คาบ"><span class="c${v >= 72 ? " hi" : v >= 58 ? " mid" : ""}" style="--v:${v}">${x.open ? v : "ปิด"}</span></td>`; }).join("")}
      <td class="sum"><b>${r.pct}%</b>${r.level === "heavy" ? inTag("warn", "ใช้หนัก") : r.level === "light" ? inTag("", "ว่างบ่อย") : ""}</td></tr>`).join("")}</tbody></table></div>
    <div class="inlegend"><span>ว่าง</span><i></i><span>เต็ม</span><span class="sep">ใช้หนัก = ตั้งแต่ ${d.limits.heavy}% · ว่างบ่อย = ไม่เกิน ${d.limits.light}%</span></div>${inMore(rs.length, lim)}</section>`;
}
function inTeachers(d) {
  const t = d.teachers, lim = 15, rows = [...t.rows].sort((a, b) => (b.level === "over") - (a.level === "over") || b.periods - a.periods), show = IN.all ? rows : rows.slice(0, lim);
  const mx = Math.max(1, ...rows.map((x) => Math.max(x.wanted, x.capacity)));
  return `<section class="panel inpanel">${inHead("ครูคนไหนภาระงานมากเกินไป", `เฉลี่ยคนละ ${t.avg} คาบต่อสัปดาห์ ขีดดำคือเวลาที่ครูคนนั้นสอนได้สูงสุด`)}
    <div class="inbars">${show.map((x) => inBar({ pick: "teacher:" + x.id, name: x.name, w: Math.round(100 * x.wanted / mx), mark: Math.min(99.5, 100 * x.capacity / mx), tone: x.level === "over" ? "bad" : "", tip: `${x.name}: ${x.wanted} คาบ จากที่สอนได้ ${x.capacity}`, v: `${x.wanted} คาบ ${x.level === "over" ? inTag("bad", "เกิน " + (x.wanted - x.capacity)) : `<span class="pc">${x.pct}%</span>`}` })).join("")}</div>
    ${inMore(rows.length, lim)}${t.idle ? `<p class="innote">มีครูอีก ${t.idle} คนในข้อมูลที่ยังไม่มีวิชาสอน</p>` : ""}</section>`;
}
function inComfort(d) {
  const M = { gaps: ["คาบว่างคั่น", "คาบ", (g) => g.gaps, 1], run: ["เรียนติดกันนานสุด", "คาบ", (g) => g.run, d.limits.run], late_days: ["วันที่เลิกหลัง 16:00", "วัน", (g) => g.late_days, 1] }, m = M[IN.metric];
  const rows = [...d.groups].sort((a, b) => m[2](b) - m[2](a) || a.name.localeCompare(b.name, "th")), lim = 15, show = IN.all ? rows : rows.slice(0, lim), mx = Math.max(1, ...rows.map(m[2])), bad = rows.filter((g) => m[2](g) >= m[3]).length;
  const say = { gaps: bad ? `${bad} จาก ${rows.length} กลุ่มมีคาบว่างระหว่างวัน (ไม่นับพักเที่ยง)` : "ไม่มีกลุ่มไหนมีคาบว่างระหว่างวัน", run: bad ? `${bad} จาก ${rows.length} กลุ่มเรียนติดกัน ${d.limits.run} คาบขึ้นไปโดยไม่พัก` : `ไม่มีกลุ่มไหนเรียนติดกันถึง ${d.limits.run} คาบ`, late_days: bad ? `${bad} จาก ${rows.length} กลุ่มมีวันที่เลิกหลัง 16:00` : "ทุกกลุ่มเลิกไม่เกิน 16:00" }[IN.metric];
  return `<section class="panel inpanel">${inHead("กลุ่มไหนเรียนติดกันนาน หรือว่างกลางวันมาก", say, inSeg("metric", IN.metric, Object.entries(M).map(([k, v]) => [k, v[0]])))}
    <div class="inbars">${show.map((g) => inBar({ pick: "group:" + g.id, name: g.name, w: Math.round(100 * m[2](g) / mx), v: `${m[2](g)} ${m[1]}`, tip: `${g.name}: ว่างคั่น ${g.gaps} คาบ ติดกันนานสุด ${g.run} คาบ เลิกหลัง 16:00 ${g.late_days} วัน` })).join("")}</div>${inMore(rows.length, lim)}</section>`;
}
const inKind = (k) => (IN.d.kind_names || {})[k] || k || "ห้องเรียน";
function inBottle(d) {
  const b = d.bottleneck, row = (pick, name, x) => inBar({ pick, name, w: Math.min(100, Math.round(x.pct / 1.25)), mark: 80, tone: x.level === "short" ? "bad" : "", tip: `${name}: ต้องใช้ ${x.need} จาก ${x.open} คาบ`, v: `${x.open ? x.pct + "%" : "ไม่มีเลย"} ${x.level === "short" ? inTag("bad", "ไม่พอ") : x.level === "tight" ? inTag("warn", "ตึง") : ""}` });
  const kinds = b.rooms.filter((x) => x.need), sh = [...kinds.filter((x) => x.level === "short").map((x) => "ห้อง" + inKind(x.kind)), ...b.teachers.filter((x) => x.level === "short").map((x) => "ครู" + x.dept)];
  return `<section class="panel inpanel">${inHead("วิทยาลัยขาดครูหรือห้องประเภทไหน", sh.length ? "ไม่พอ: " + esc(sh.slice(0, 4).join(", ")) + (sh.length > 4 ? ` และอีก ${sh.length - 4}` : "") : "ครูและห้องพอกับคาบที่ต้องสอน")}
    <p class="innote">ความยาวแท่ง = เวลาที่ต้องใช้ เทียบกับเวลาที่มี ขีดดำคือ 100%</p>
    <h4>ห้องแต่ละประเภท</h4><div class="inbars">${kinds.map((x) => row("kind:" + x.kind, inKind(x.kind), x)).join("")}</div>
    <h4>ครู${b.dept_known ? "แต่ละแผนก" : "ทั้งหมด"}</h4><div class="inbars">${(IN.all ? b.teachers : b.teachers.slice(0, 12)).map((x) => row("dept:" + x.dept, b.dept_known ? x.dept : "ครูทุกคน", x)).join("")}</div>${inMore(b.teachers.length, 12)}</section>`;
}

/* ---------- the details of one mark ---------- */
const inFact = (rows) => `<dl class="sfacts">${rows.filter(Boolean).map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("")}</dl>`;
const inList = (items) => `<ul class="slist">${items.map((x) => `<li>${x.view ? `<button type="button" data-goent="${esc(x.view)}" data-goid="${esc(x.id)}">${esc(x.text)}<small>เปิดตาราง</small></button>` : `<span>${esc(x.text)}</span>`}</li>`).join("")}</ul>`;
const inOpen = (view, id, text) => `<button type="button" class="btn primary" data-goent="${view}" data-goid="${esc(id)}">${text}</button>`;
function inWeek(g, gaps) {   // the week of one room / teacher / group as a small grid: taken, free, and (for a group) the gaps
  const brk = new Set(g.breaks), N = g.periods.length, used = g.cells.map((row) => { const o = new Array(N).fill(null); row.forEach((c, p) => { if (c) for (let i = 0; i < c.length; i++) o[p + i] = c; }); return o; });
  return `<div class="sweek" role="img" aria-label="ภาพทั้งสัปดาห์" style="--n:${N}"><span></span>${g.times.map((t, p) => `<em>${p % 2 ? "" : t.slice(0, 2)}</em>`).join("")}${g.days.map((dn, d) => {
    const on = used[d].map((c, p) => (c ? p : -1)).filter((p) => p >= 0), a = Math.min(...on), z = Math.max(...on);
    return `<span>${esc(inDay(dn))}</span>` + used[d].map((c, p) => { const gap = gaps && !c && !brk.has(p) && p > a && p < z; return `<i class="${c ? "on" : brk.has(p) ? "brk" : gap ? "gap" : ""}" title="${esc(`${dn} ${g.times[p]} ${c ? c.subject : brk.has(p) ? "พัก" : gap ? "ว่างคั่น" : "ว่าง"}`)}"></i>`; }).join(""); }).join("")}</div>
    <p class="skey"><i class="on"></i>${g.view === "group" ? "เรียน" : g.view === "teacher" ? "สอน" : "ใช้ห้อง"}${gaps ? '<i class="gap"></i>ว่างคั่น' : ""}<i></i>ว่าง<i class="brk"></i>พัก</p>`;
}
let inPickSeq = 0;
async function inPick(key) {
  const at = key.indexOf(":"), kind = key.slice(0, at), id = key.slice(at + 1), d = IN.d, my = ++inPickSeq;
  $$("#in_body [data-pick]").forEach((e) => e.classList.toggle("sel", e.dataset.pick === key));
  if (kind === "must" || kind === "soft") {
    const s = d.health[kind][+id]; sideOpen(s.label, (s.rule ? `<p class="muted">${esc(s.rule)}</p>` : "") + inList(s.items) + (s.days > s.items.length ? `<p class="muted">แสดง ${s.items.length} รายการที่หนักที่สุด</p>` : "")); return;
  }
  if (kind === "kind") {
    const x = d.bottleneck.rooms.find((r) => r.kind === id), nm = "ห้อง" + inKind(id).replace(/^ห้อง/, "");
    sideOpen(nm, `<p class="sverdict">${x.level === "short" ? `ไม่พอ ขาด ${x.short} คาบต่อสัปดาห์` : x.level === "tight" ? "พอ แต่แทบไม่เหลือเผื่อ" : "พอใช้"}</p>` + inFact([["จำนวนห้อง", `${x.rooms} ห้อง`], ["ต้องใช้", `${x.need} คาบต่อสัปดาห์`], ["ห้องเปิดรวม", `${x.open} คาบต่อสัปดาห์`], x.size ? ["จุดที่ตึงที่สุด", `กลุ่ม ${x.size} คนขึ้นไป ใช้ได้ ${x.fit_rooms} ห้อง`] : null, x.peak_at ? ["ใช้พร้อมกันมากสุด", `${x.peak} ห้อง (${esc(x.peak_at)} น.)`] : null])
      + `<p>${x.add ? `ต้องเพิ่มอย่างน้อย ${x.add} ห้อง` : `ถ้าเพิ่ม 1 ห้อง การใช้จะลดจาก ${x.pct}% เหลือ ${x.pct_plus}%`}</p>` + (inAdmin() && x.level !== "ok" ? '<button type="button" class="btn primary" data-infix="manage">เพิ่มหรือแก้ไขห้อง</button>' : "")); return;
  }
  if (kind === "dept") {
    const x = d.bottleneck.teachers.find((r) => r.dept === id), rows = d.teachers.rows.filter((t) => (t.dept || "ไม่ระบุแผนก") === id);
    sideOpen(d.bottleneck.dept_known ? id : "ครูทุกคน", `<p class="sverdict">${x.over.length ? `มีครู ${x.over.length} คนถูกกำหนดคาบเกินเวลาที่สอนได้` : x.level === "short" ? "เวลาสอนรวมไม่พอ" : x.level === "tight" ? "พอ แต่แทบไม่เหลือเผื่อ" : "พอใช้"}</p>` + inFact([["ครู", `${x.teachers} คน`], ["ต้องสอน", `${x.need} คาบต่อสัปดาห์`], ["สอนได้รวม", `${x.open} คาบต่อสัปดาห์`]])
      + inList(rows.slice(0, 30).map((t) => ({ text: `${t.name} ${t.wanted}/${t.capacity} คาบ`, view: d.has_run ? "teacher" : "", id: t.id }))) + (inAdmin() && x.level === "short" ? '<button type="button" class="btn primary" data-infix="manage">เปลี่ยนครูของรายวิชา</button>' : "")); return;
  }
  const view = kind, o = kind === "room" ? d.rooms.find((x) => x.id === id) : kind === "teacher" ? d.teachers.rows.find((x) => x.id === id) : d.groups.find((x) => x.id === id);
  let facts, say = "";
  if (kind === "room") { say = o.level === "heavy" ? "ใช้หนัก แทบไม่เหลือเวลาว่าง" : o.level === "light" ? "ว่างบ่อย ใช้รองรับวิชาเพิ่มได้" : "ใช้พอดี"; facts = [["ใช้", `${o.used} จาก ${o.open} คาบ (${o.pct}%)`], ["ประเภท", esc(inKind(o.type))], ["ที่นั่ง", o.seats]]; }
  else if (kind === "teacher") { say = o.level === "over" ? `เกินเวลาที่สอนได้ ${o.wanted - o.capacity} คาบ` : o.level === "near" ? "ใกล้เต็มเวลาที่สอนได้" : "ยังรับได้อีก " + (o.capacity - o.wanted) + " คาบ"; facts = [["ต้องสอน", `${o.wanted} คาบต่อสัปดาห์`], ["สอนได้สูงสุด", `${o.capacity} คาบ`], d.has_run ? ["หนักสุดในหนึ่งวัน", `${o.peak} คาบ`] : null, d.has_run ? ["สอนติดกันนานสุด", `${o.run} คาบ`] : null, o.dept ? ["แผนก", esc(o.dept)] : null]; }
  else { say = o.gaps || o.run >= d.limits.run ? [o.gaps ? `ว่างคั่น ${o.gaps} คาบ` : "", o.run >= d.limits.run ? `เรียนติดกันนานสุด ${o.run} คาบ` : ""].filter(Boolean).join(" · ") : "ตารางสบาย ไม่มีคาบว่างคั่น"; facts = [["วันที่มีเรียน", `${o.study_days} วัน`], ["วันที่หนักสุด", `${o.peak} คาบ`], ["เลิกหลัง 16:00", `${o.late_days} วัน`], ["นักศึกษา", `${o.size} คน`]]; }
  const body = (wk) => `<p class="sverdict">${say}</p>${wk}${inFact(facts)}` + (d.has_run ? inOpen(view, id, "เปิดตารางเต็ม") : "") + (kind === "teacher" && o.level === "over" && inAdmin() ? ' <button type="button" class="btn" data-infix="manage">เปลี่ยนครูของรายวิชา</button>' : "");
  sideOpen(o.name, body(""));
  if (!d.has_run) return;
  try { const g = await api(`/api/timetable?view=${view}&id=${encodeURIComponent(id)}`); if (my === inPickSeq && !$("#sidep").hidden) $("#sp_body").innerHTML = body(inWeek(g, kind === "group")); } catch { /* the numbers stand on their own */ }
}
async function inFix(what) {
  if (what === "teachers") { IN.tab = "teachers"; inPaint(); return; }
  sideClose();
  if (what === "shortfall") { openShortfall(); return; }
  if (what === "plans") { await lcOpen(); lcSend("จัดตารางใหม่"); return; }
  openView(what);
}
$("#insights").addEventListener("click", (e) => {
  const t = (s) => e.target.closest(s); let b;
  if ((b = t(".incard"))) { IN.tab = b.dataset.k; IN.all = false; inPaint(); $(`.incard[data-k="${IN.tab}"]`).focus(); return; }
  if ((b = t("[data-infix]"))) { inFix(b.dataset.infix); return; }
  if (t("[data-inall]")) { IN.all = true; inPaint(); return; }
  if ((b = t("[data-inseg] button"))) { IN[b.closest("[data-inseg]").dataset.inseg] = b.dataset.o; inPaint(); return; }
  if ((b = t("[data-pick]"))) inPick(b.dataset.pick);
});
$("#insights").addEventListener("keydown", (e) => { const r = e.target.closest("tr[data-pick]"); if (r && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); inPick(r.dataset.pick); } });
$("#sidep").addEventListener("click", (e) => {
  const g = e.target.closest("[data-goent]"), f = e.target.closest("[data-infix]");
  if (g) { sideClose(); openEntity(g.dataset.goent, g.dataset.goid); } else if (f) inFix(f.dataset.infix);
});
