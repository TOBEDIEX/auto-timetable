"use strict";
/* Step 2: look at a whole uploaded file, and (admin only) fix cells, delete or add rows.
   Everything that comes from a cell is put on the page with textContent / input.value, never as HTML:
   an uploaded file is untrusted text. */

const FD = { idx: 0, sheet: "", name: "", version: "", total: 0, cols: 0, offset: 0, headerRow: 0, rows: [], sheets: [], editable: false,
             editing: false, set: new Map(), del: new Set(), add: [], pageSize: 100, hadWork: false };

const fdEl = (tag, props = {}, kids = []) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) { if (k === "text") e.textContent = v; else if (k in e) e[k] = v; else e.setAttribute(k, v); }
  kids.forEach((c) => e.append(c));
  return e;
};
const fdKey = (r, c) => r + "," + c;
const fdChanges = () => FD.set.size + FD.del.size + FD.add.length;

async function openFile(idx, sheet, edit, row, dupview) {
  Object.assign(FD, { idx, sheet: sheet || "", editing: false, set: new Map(), del: new Set(), add: [], offset: row ? Math.floor((row - 1) / FD.pageSize) * FD.pageSize : 0, focus: row ? row - 1 : -1 });
  const ok = await fdLoad();
  if (!ok) return;
  if (edit && FD.editable) FD.editing = true;
  FD.dupview = !!dupview && FD.dups.length > 0;
  $("#filedlg").showModal();
  fdRender();
  const hit = $("#fd_table tr.focus"); if (hit) hit.scrollIntoView({ block: "center" });
}

async function fdLoad() {
  try {
    const p = await api(`/api/files/${FD.idx}/table?sheet=${encodeURIComponent(FD.sheet)}&offset=${FD.offset}&limit=${FD.pageSize}`);
    Object.assign(FD, { name: p.name, sheet: p.sheet, sheets: p.sheets, version: p.version, total: p.total, cols: p.cols, headerRow: p.header_row,
                        rows: p.rows, headers: p.headers || [], dups: p.dup_groups || [], editable: p.editable && p.name.toLowerCase().match(/\.(csv|tsv|txt|xlsx|xlsm)$/) !== null });
    return true;
  } catch (e) { toast(e.message, 6000); return false; }
}

function fdRender() {
  const editing = FD.editing;
  $("#fd_title").textContent = FD.name + (FD.sheet ? " › " + FD.sheet : "");
  const sel = $("#fd_sheet"); sel.replaceChildren(...FD.sheets.map((s) => fdEl("option", { value: s, text: s, selected: s === FD.sheet })));
  sel.hidden = FD.sheets.length < 2 || FD.sheets[0] === "";
  const last = Math.min(FD.total, FD.offset + FD.rows.length);
  $("#fd_range").textContent = FD.total ? `แถว ${FD.offset + 1}–${last} จาก ${FD.total.toLocaleString()}` : "ไฟล์ว่าง";
  $("#fd_prev").disabled = FD.offset <= 0; $("#fd_next").disabled = FD.offset + FD.pageSize >= FD.total;
  $("#fd_mode").hidden = !FD.editable;
  $("#fd_mode").textContent = editing ? "ดูอย่างเดียว" : "✎ แก้ไขข้อมูล";
  $("#fd_hint").textContent = editing
    ? "คลิกช่องใดก็ได้เพื่อแก้ไข รวมถึงหัวตาราง (แถวสีเข้ม) เมื่อเสร็จแล้วคลิก “บันทึก” ระบบจะอ่านไฟล์ทั้งหมดใหม่"
    : FD.editable ? "ดูข้อมูลทุกแถว คลิก “แก้ไขข้อมูล” หากต้องการแก้ไข" : "ไฟล์นี้ดูได้อย่างเดียว";
  const dupOf = new Map();   // row number -> the other rows with the same code
  FD.dups.forEach((g) => g.rows.forEach((n) => dupOf.set(n - 1, g.rows.filter((x) => x !== n))));
  const note = $("#fd_dups");
  note.hidden = !FD.dups.length;
  $("#fd_dtext").textContent = FD.dups.length ? `⚠ พบรหัสซ้ำ ${FD.dups.length} รหัส: ` + FD.dups.slice(0, 6).map((g) => `${g.code} อยู่ที่แถว ${g.rows.join(" และ ")}`).join(" · ") + (FD.dups.length > 6 ? ` · และอีก ${FD.dups.length - 6} รหัส` : "") + " · แถวที่ซ้ำทุกแถวในตารางถูกทำสีไว้" : "";
  $("#fd_dupview").textContent = FD.dupview ? "กลับไปดูทั้งตาราง" : "เทียบแถวที่ซ้ำเป็นคู่ๆ";
  $("#fd_dupcmp").hidden = !FD.dupview; $("#fd_scroll").hidden = FD.dupview;
  if (FD.dupview) fdDupCompare();
  const head = fdEl("tr", {}, [fdEl("th", { text: "#", className: "rn" })]);
  for (let c = 0; c < FD.cols; c++) head.append(fdEl("th", { text: c + 1, className: "ci" }));
  if (editing) head.append(fdEl("th", { text: "", className: "ac" }));
  const body = [];
  FD.rows.forEach((row, i) => {
    const r = FD.offset + i, isHead = r === FD.headerRow, gone = FD.del.has(r);
    const twin = dupOf.get(r);
    const tr = fdEl("tr", { className: (isHead ? "hd " : "") + (gone ? "gone " : "") + (twin ? "dup " : "") + (r === FD.focus ? "focus" : "") }, [fdEl("td", { className: "rn" }, [document.createTextNode(String(r + 1)), ...(twin ? [fdEl("small", { className: "dupb", text: "ซ้ำกับแถว " + twin.map((x) => x).join(", ") })] : [])])]);
    row.forEach((v, c) => tr.append(fdCell(r, c, FD.set.has(fdKey(r, c)) ? FD.set.get(fdKey(r, c)) : v, v, editing && !gone)));
    if (editing) tr.append(fdEl("td", { className: "ac" }, isHead ? [] : [fdEl("button", { type: "button", className: "rowbtn", text: gone ? "คืน" : "ลบ",
      title: gone ? "ยกเลิกการลบแถวนี้" : "ลบแถวนี้", onclick: () => { gone ? FD.del.delete(r) : FD.del.add(r); fdRender(); } })]));
    body.push(tr);
  });
  if (editing && FD.offset + FD.pageSize >= FD.total) FD.add.forEach((row, k) => {
    const tr = fdEl("tr", { className: "newrow" }, [fdEl("td", { text: "ใหม่", className: "rn" })]);
    for (let c = 0; c < FD.cols; c++) {
      const inp = fdEl("input", { type: "text", value: row[c] || "", "aria-label": `แถวใหม่ ช่อง ${c + 1}`, oninput: (e) => { row[c] = e.target.value; fdStatus(); } });
      tr.append(fdEl("td", {}, [inp]));
    }
    tr.append(fdEl("td", { className: "ac" }, [fdEl("button", { type: "button", className: "rowbtn", text: "ลบ", onclick: () => { FD.add.splice(k, 1); fdRender(); } })]));
    body.push(tr);
  });
  $("#fd_table").replaceChildren(fdEl("thead", {}, [head]), fdEl("tbody", {}, body));
  $("#fd_addrow").hidden = !editing;
  $("#fd_save").hidden = !editing; $("#fd_discard").hidden = !editing;
  fdStatus();
}

/* every repeated code with all of its rows side by side, the cells that differ marked: no need to scroll to find the other row */
function fdDupCompare() {
  const box = $("#fd_dupcmp"), heads = FD.headers || [];
  box.replaceChildren(...FD.dups.map((g) => {
    const n = Math.max(...g.cells.map((r) => { let k = r.length; while (k > 0 && !r[k - 1]) k--; return k; }), 1);
    const differs = (c) => !g.same && new Set(g.cells.map((r) => r[c])).size > 1;
    const head = fdEl("tr", {}, [fdEl("th", { text: "แถวที่", className: "rn" }), ...Array.from({ length: n }, (_, c) => fdEl("th", { text: heads[c] || "ช่อง " + (c + 1), className: differs(c) ? "diff" : "" })), fdEl("th", { text: "" })]);
    const rows = g.rows.map((rn, k) => fdEl("tr", {}, [fdEl("td", { text: String(rn), className: "rn" }), ...Array.from({ length: n }, (_, c) => fdEl("td", { text: g.cells[k][c] || "", className: differs(c) ? "diff" : "" })),
      fdEl("td", { className: "ac" }, [fdEl("button", { type: "button", className: "rowbtn", text: "ไปที่แถว " + rn, onclick: () => fdJump(rn) })])]));
    return fdEl("section", { className: "dupgrp" }, [
      fdEl("h4", {}, [document.createTextNode(`รหัส ${g.code} ซ้ำกัน ${g.rows.length} แถว (แถว ${g.rows.join(", ")})`), fdEl("span", { className: g.same ? "pill ok" : "pill warn", text: g.same ? "ข้อมูลเหมือนกันทุกช่อง" : "ข้อมูลต่างกัน (ช่องที่ต่างทำสีไว้)" })]),
      fdEl("div", { className: "tablewrap" }, [fdEl("table", {}, [fdEl("thead", {}, [head]), fdEl("tbody", {}, rows)])]),
    ]);
  }));
}
async function fdJump(rowNo) {   // leave the comparison and show the whole table at that row
  FD.dupview = false; FD.focus = rowNo - 1; FD.offset = Math.floor((rowNo - 1) / FD.pageSize) * FD.pageSize;
  if (await fdLoad()) { fdRender(); const hit = $("#fd_table tr.focus"); if (hit) hit.scrollIntoView({ block: "center" }); }
}
$("#fd_dupview").addEventListener("click", () => { FD.dupview = !FD.dupview; fdRender(); });

function fdCell(r, c, value, original, editable) {
  const td = fdEl("td", { className: "v" });
  if (!editable) { td.textContent = value; return td; }
  const inp = fdEl("input", { type: "text", value, maxLength: 500, "aria-label": `แถว ${r + 1} ช่อง ${c + 1}` });
  if (FD.set.has(fdKey(r, c))) td.classList.add("chg");
  inp.addEventListener("input", () => {
    if (inp.value === original) FD.set.delete(fdKey(r, c)); else FD.set.set(fdKey(r, c), inp.value);
    td.classList.toggle("chg", FD.set.has(fdKey(r, c)));
    fdStatus();
  });
  td.append(inp);
  return td;
}

function fdStatus() {
  const n = fdChanges();
  const parts = [];
  if (FD.set.size) parts.push(`แก้ ${FD.set.size} ช่อง`);
  if (FD.del.size) parts.push(`ลบ ${FD.del.size} แถว`);
  if (FD.add.length) parts.push(`เพิ่ม ${FD.add.length} แถว`);
  $("#fd_status").textContent = FD.editing ? (n ? parts.join(" · ") : "ยังไม่ได้แก้อะไร") : "";
  $("#fd_save").disabled = !n;
}

async function fdGo(offset) {
  FD.offset = Math.max(0, offset);
  if (await fdLoad()) { fdRender(); $("#fd_scroll").scrollTop = 0; }
}

async function fdSave() {
  const n = fdChanges();
  if (!n) return;
  const hasWork = window.hasSchedule === true || (typeof condCount === "function" && condCount() > 0);
  const warn = hasWork ? "\n\nเงื่อนไขที่ตั้งไว้และตารางเดิมจะถูกล้าง เพราะเป็นของข้อมูลชุดเก่า" : "";
  if (!confirm(`บันทึกการแก้ไข (${$("#fd_status").textContent}) แล้วอ่านไฟล์ทั้งหมดใหม่ใช่หรือไม่?${warn}`)) return;
  const body = { version: FD.version, sheet: FD.sheet,
                 set: [...FD.set].map(([k, v]) => { const [r, c] = k.split(",").map(Number); return [r, c, v]; }),
                 delete: [...FD.del], append: FD.add.filter((row) => row.some((v) => String(v || "").trim())) };
  $("#fd_save").disabled = true;
  try {
    await api(`/api/files/${FD.idx}/table`, { method: "PUT", json: body });
  } catch (e) { toast(e.message, 8000); $("#fd_save").disabled = false; fdStatus(); return; }
  $("#filedlg").close();
  toast("บันทึกแล้ว ระบบอ่านไฟล์ทั้งหมดใหม่ " + (hasWork ? "(เงื่อนไขและตารางเดิมถูกล้าง)" : ""), 6000);
  if (typeof afterFileEdit === "function") await afterFileEdit();
}

function fdClose() {
  if (FD.editing && fdChanges() && !confirm("ยังไม่ได้บันทึกการแก้ไข ต้องการปิดและยกเลิกการแก้ไขใช่หรือไม่?")) return;
  $("#filedlg").close();
}

$("#fd_close").addEventListener("click", fdClose);
$("#filedlg").addEventListener("cancel", (e) => { if (FD.editing && fdChanges() && !confirm("ยังไม่ได้บันทึกการแก้ไข ต้องการปิดและยกเลิกการแก้ไขใช่หรือไม่?")) e.preventDefault(); });
$("#fd_prev").addEventListener("click", () => fdGo(FD.offset - FD.pageSize));
$("#fd_next").addEventListener("click", () => fdGo(FD.offset + FD.pageSize));
$("#fd_mode").addEventListener("click", () => { FD.editing = !FD.editing; if (!FD.editing) { FD.set.clear(); FD.del.clear(); FD.add = []; } fdRender(); });
$("#fd_addrow").addEventListener("click", async () => {
  if (FD.offset + FD.pageSize < FD.total) await fdGo(Math.floor((FD.total - 1) / FD.pageSize) * FD.pageSize);
  FD.add.push(Array(FD.cols).fill("")); fdRender();
  const last = $("#fd_table tbody tr:last-child input"); if (last) last.focus();
});
$("#fd_save").addEventListener("click", fdSave);
$("#fd_discard").addEventListener("click", () => { FD.set.clear(); FD.del.clear(); FD.add = []; fdRender(); });
$("#fd_sheet").addEventListener("change", async (e) => {
  if (FD.editing && fdChanges() && !confirm("ยังไม่ได้บันทึกการแก้ไข ต้องการเปลี่ยนชีตและยกเลิกการแก้ไขใช่หรือไม่?")) { e.target.value = FD.sheet; return; }
  Object.assign(FD, { sheet: e.target.value, set: new Map(), del: new Set(), add: [], offset: 0 });
  if (await fdLoad()) fdRender();
});
