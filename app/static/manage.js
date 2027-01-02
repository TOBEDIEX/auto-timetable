"use strict";
/* Master-data pages: the tables of the college's own files (teachers, groups, subjects, rooms ...) in plain Thai, with add / edit / delete forms.
   Every value that came from a file is put on the page with textContent / input.value, never as HTML. */

const MG = { tables: [], key: "", t: null, q: "", offset: 0, limit: 100, mode: "", row: null, hasSchedule: false, conds: 0, busy: false };
const mgEl = (tag, props = {}, kids = []) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) { if (k === "text") e.textContent = v; else if (k in e) e[k] = v; else e.setAttribute(k, v); }
  kids.forEach((c) => e.append(c));
  return e;
};

async function loadManage() {
  let d; try { d = await api("/api/manage"); } catch (e) { toast(e.message, 5000); return; }
  MG.tables = d.tables; MG.hasSchedule = !!d.has_schedule; MG.conds = d.conditions || 0;
  $("#mg_empty").hidden = !!MG.tables.length; $("#mg_body").hidden = !MG.tables.length;
  if (!MG.tables.length) return;
  if (!MG.tables.find((t) => t.key === MG.key)) { MG.key = MG.tables[0].key; MG.offset = 0; MG.q = ""; $("#mg_q").value = ""; }
  $("#mg_tabs").replaceChildren(...MG.tables.map((t) => {
    const b = mgEl("button", { type: "button", role: "tab", className: "mgtab" }, [mgEl("span", { text: t.title }), mgEl("em", { text: t.count.toLocaleString() })]);
    b.setAttribute("aria-selected", String(t.key === MG.key)); b.addEventListener("click", () => { MG.key = t.key; MG.offset = 0; MG.q = ""; $("#mg_q").value = ""; loadManage(); });
    return b;
  }));
  await mgRows();
}

let mgSeq = 0;
async function mgRows() {
  const my = ++mgSeq;   // answers can arrive out of order: only the newest question is shown
  let d; try { d = await api(`/api/manage/rows?key=${encodeURIComponent(MG.key)}&q=${encodeURIComponent(MG.q)}&offset=${MG.offset}&limit=${MG.limit}`); } catch (e) { toast(e.message, 5000); return; }
  if (my !== mgSeq) return;
  MG.t = d;
  $("#mg_title").textContent = d.title; $("#mg_hint").textContent = d.hint; $("#mg_file").textContent = "ไฟล์: " + d.file;
  $("#mg_add").textContent = "+ เพิ่ม" + d.title.split(" ")[0];
  const refText = (col, v) => { const o = ((d.refs || {})[col.ref] || []).find((x) => x.id === v); return o && o.label ? `${v} · ${o.label}` : v; };
  const cols = d.columns.slice(0, 8), usedHead = d.role === "teachers" || d.role === "groups" || d.role === "subjects";
  const head = mgEl("tr", {}, [...cols.map((c) => mgEl("th", { text: c.label })), ...(usedHead ? [mgEl("th", { text: "ถูกใช้ใน" })] : []), mgEl("th", { text: "", className: "ac" })]);
  const body = d.rows.map((r) => {
    const tr = mgEl("tr");
    cols.forEach((c) => tr.append(mgEl("td", { text: c.ref && r.cells[c.i] ? refText(c, r.cells[c.i]) : r.cells[c.i] })));
    if (usedHead) tr.append(mgEl("td", { className: "mono", text: r.used ? r.used + " รายการ" : "–" }));
    const ed = mgEl("button", { type: "button", className: "btn sm out", text: "แก้ไข" }), del = mgEl("button", { type: "button", className: "btn sm out danger", text: "ลบ" });
    ed.addEventListener("click", () => mgOpen("edit", r)); del.addEventListener("click", () => mgDelete(r));
    tr.append(mgEl("td", { className: "ac" }, [ed, del]));
    return tr;
  });
  $("#mg_table").replaceChildren(head, ...body);
  $("#mg_none").hidden = !!d.rows.length; $("#mg_none").textContent = MG.q ? "ไม่พบรายการที่ค้นหา" : "ยังไม่มีข้อมูลในตารางนี้ กด “เพิ่ม” ด้านบน";
  const last = Math.min(d.total, d.offset + d.rows.length);
  $("#mg_range").textContent = d.total ? `แสดง ${d.offset + 1}–${last} จาก ${d.total.toLocaleString()} รายการ` : "";
  $("#mg_prev").disabled = d.offset <= 0; $("#mg_next").disabled = d.offset + MG.limit >= d.total;
  $("#mg_warn").hidden = !(MG.hasSchedule || MG.conds);
}

let mgTimer; $("#mg_q").addEventListener("input", (e) => { clearTimeout(mgTimer); mgTimer = setTimeout(() => { MG.q = e.target.value; MG.offset = 0; mgRows(); }, 250); });
$("#mg_prev").addEventListener("click", () => { MG.offset = Math.max(0, MG.offset - MG.limit); mgRows(); });
$("#mg_next").addEventListener("click", () => { MG.offset += MG.limit; mgRows(); });
$("#mg_add").addEventListener("click", () => mgOpen("add"));

function mgOpen(mode, row) {
  const d = MG.t; if (!d) return;
  MG.mode = mode; MG.row = row || null;
  $("#mgd_title").textContent = (mode === "add" ? "เพิ่ม" : "แก้ไข") + d.title;
  $("#mgd_err").hidden = true;
  $("#mgd_warn").hidden = !(MG.hasSchedule || MG.conds);
  const box = $("#mgd_fields"); box.replaceChildren();
  const more = mgEl("details", { className: "more mgmore" }), extra = [];
  d.columns.forEach((c) => {
    const suggest = !row && c.own && d.next_code;   // a new row: the next free code is filled in (it can still be changed)
    const val = row ? row.cells[c.i] : (suggest ? d.next_code : "");
    let inp;
    if (c.ref) {
      inp = mgEl("select", { id: "mgf_" + c.i });
      const opts = (d.refs || {})[c.ref] || [];
      inp.append(mgEl("option", { value: "", text: c.free ? "(ไม่ระบุ)" : "– เลือก –" }));
      let hit = false;
      opts.forEach((o) => { const ov = c.free && o.label ? o.label : o.id, sel = ov === val || o.id === val; hit = hit || sel; inp.append(mgEl("option", { value: ov, text: o.label ? `${o.id} · ${o.label}` : o.id, selected: sel })); });   // a person written as a name in the file stays a name
      if (val && !hit) { const byName = opts.find((o) => o.label === val); if (byName) inp.value = byName.id; else inp.append(mgEl("option", { value: val, text: val + " (ไม่พบในระบบ)", selected: true })); }
    } else {
      inp = mgEl("input", { id: "mgf_" + c.i, type: c.num ? "number" : "text", value: val, maxLength: 200 });
      if (c.num) { inp.min = "0"; inp.step = "any"; inp.inputMode = "decimal"; }
      if (c.own && mode === "edit") inp.readOnly = true;
    }
    const lab = mgEl("label", { className: "mgfield" }, [mgEl("span", { text: c.label }), inp]);
    if (c.own && mode === "edit") lab.append(mgEl("small", { className: "muted", text: "รหัสแก้ไม่ได้ ถ้าจะเปลี่ยน ให้ลบแล้วเพิ่มใหม่" }));
    else if (suggest) lab.append(mgEl("small", { className: "muted", text: "ระบบใส่รหัสถัดไปให้ เปลี่ยนได้ถ้าต้องการ" }));
    else if (c.help) lab.append(mgEl("small", { className: "muted", text: c.help }));
    (c.own || c.name || c.num || (c.ref && !c.free) ? box : (extra.push([lab, !!val]), more)).append(lab);
  });
  if (extra.length && box.children.length) {   // what every row needs is in front; the rest opens when it is wanted
    const filled = extra.filter((x) => x[1]).length;
    more.prepend(mgEl("summary", { text: `ตั้งค่าเพิ่มเติม (ไม่บังคับ)${filled ? ` กรอกไว้ ${filled} ช่อง` : ""}` })); box.append(more);
  } else box.append(...extra.map((x) => x[0]));
  $("#mgdlg").showModal();
  const first = box.querySelector("input:not([readonly]), select"); if (first) first.focus();
}
$("#mgd_cancel").addEventListener("click", () => $("#mgdlg").close());

async function mgSend(body) {
  if (MG.busy) return false; MG.busy = true;
  let d;
  try {
    d = await api("/api/manage/save", { json: { key: MG.t.key, version: MG.t.version, ...body } });
  } catch (e) { MG.busy = false; throw e; }
  MG.busy = false;
  if (!d.kept) window.hasSchedule = false;
  try { await syncStepLocks(); if (typeof loadOverview === "function") await loadOverview(); } catch { /* the menu card refreshes later */ }
  if (d.kept) { renderConditions(d.conditions); await loadSchedule(); }
  await loadManage();
  if (d.kept && d.lost.length) toast("เงื่อนไขที่ใช้ต่อไม่ได้: " + d.lost.join(" · "), 9000);
  if (d.regenerate) regenerate([d.text]);
  return d;
}

$("#mgd_form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const values = {}; MG.t.columns.forEach((c) => { const el = $("#mgf_" + c.i); if (el) values[c.i] = el.value; });
  $("#mgd_save").disabled = true; $("#mgd_err").hidden = true;
  let saved;
  try { saved = await mgSend({ op: MG.mode, row: MG.row ? MG.row.r : undefined, values }); }
  catch (er) { $("#mgd_err").textContent = er.message; $("#mgd_err").hidden = false; $("#mgd_save").disabled = false; return; }
  $("#mgd_save").disabled = false; $("#mgdlg").close();
  if (!saved.regenerate && !(saved.lost || []).length) toast("บันทึกแล้ว", 4500);
});

async function mgDelete(r) {
  const nm = r.cells.filter((x) => x).slice(0, 2).join(" · ");
  if (!confirm(`ลบ “${nm}” ใช่หรือไม่?` + (MG.hasSchedule ? "\n\nคาบที่ใช้ข้อมูลนี้จะถูกจัดที่ใหม่ คาบอื่นอยู่ที่เดิม" : ""))) return;
  try { await mgSend({ op: "delete", row: r.r }); }
  catch (e) {
    if (!/ยังถูกใช้อยู่/.test(e.message)) { toast(e.message, 7000); return; }
    if (!confirm(`${e.message}\n\nลบต่อไปหรือไม่? (ระบบจะแจ้งที่หน้า ตรวจสอบ ว่ามีรายการที่ต้องแก้ และถ้าข้อมูลที่เหลือจัดตารางไม่ได้ ตารางกับเงื่อนไขเดิมจะถูกล้าง)`)) return;
    try { await mgSend({ op: "delete", row: r.r, force: true }); } catch (e2) { toast(e2.message, 7000); return; }
  }
  toast("ลบแล้ว", 4500);
}
