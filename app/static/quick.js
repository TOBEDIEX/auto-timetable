/* Quick search (Ctrl+K) from every page: a teacher, room or group opens that timetable, a subject opens the search page, a menu name opens the menu. */
var QK = { ents: null, items: [], at: 0, seq: 0, timer: 0 };
const qkPlain = (s) => String(s).toLowerCase().replace(/[\s\-_./]/g, "");
const QK_KIND = { group: "กลุ่มเรียน", teacher: "ครู", room: "ห้อง" };

async function qkOpen() {
  if (!me || document.querySelector("dialog[open]")) return;
  QK.ents = null; $("#qk").value = ""; $("#qkdlg").showModal(); $("#qk").focus(); qkFind();
  if (stepInfo.hasSchedule && collegeId()) {
    const all = await Promise.all(["teacher", "room", "group"].map((v) => api("/api/entities?view=" + v).then((l) => l.map((e) => ({ kind: v, id: e.id, name: e.name })), () => [])));
    QK.ents = all.flat(); if ($("#qkdlg").open) qkFind();
  }
}
function qkMenus() {
  return $$("#menu a[data-v]").filter((a) => !a.hidden && !a.closest("[hidden]") && a.getAttribute("aria-disabled") !== "true")
    .map((a) => ({ kind: "menu", name: a.querySelector(".ml").textContent, go: () => openView(a.dataset.v) }));
}
async function qkFind() {
  const raw = $("#qk").value.trim(), q = qkPlain(raw), my = ++QK.seq, hit = (...t) => t.some((x) => qkPlain(x).includes(q));
  const menus = qkMenus().filter((m) => !q || hit(m.name));
  const ents = !q ? [] : (QK.ents || []).filter((e) => hit(e.name, e.id)).sort((a, b) => qkPlain(a.name).indexOf(q) - qkPlain(b.name).indexOf(q)).slice(0, 8)
    .map((e) => ({ ...e, go: () => openEntity(e.kind, e.id) }));
  const wait = q && collegeId() && !QK.ents && stepInfo.hasSchedule;
  qkPaint([...ents, ...menus], raw, wait);
  if (!q || !stepInfo.hasSchedule) return;
  clearTimeout(QK.timer);
  QK.timer = setTimeout(async () => {
    let rows = []; try { rows = await api("/api/search?q=" + encodeURIComponent(raw)); } catch { return; }
    if (my !== QK.seq) return;
    const seen = new Map();
    rows.forEach((r) => { if (hit(r["รหัสวิชา"], r["วิชา"])) seen.set(r["รหัสวิชา"], r["วิชา"]); });
    const subs = [...seen].slice(0, 6).map(([code, name]) => ({ kind: "subject", name: `${code} ${name}`, go: () => qkSearch(code) }));
    if (rows.length) subs.push({ kind: "search", name: `ดูคาบทั้งหมดที่ตรงกับ “${raw}”`, go: () => qkSearch(raw) });
    qkPaint([...ents, ...subs, ...menus], raw, false);
  }, 180);
}
async function qkSearch(q) { seenFor = collegeId(); $("#q").value = q; keepSeen(); await openView("find"); doSearch(); }
function qkPaint(items, raw, wait) {
  QK.items = items; QK.at = 0;
  const label = { ...QK_KIND, subject: "วิชา", search: "ค้นหา", menu: "เมนู" };
  $("#qk_list").replaceChildren(...items.map((x, i) => {
    const d = document.createElement("div"); d.setAttribute("role", "option"); d.id = "qk_" + i; d.className = "qkrow";
    const n = document.createElement("span"), k = document.createElement("small"); n.textContent = x.name; k.textContent = label[x.kind]; d.append(n, k);
    d.addEventListener("click", () => qkGo(i)); d.addEventListener("mousemove", () => { if (QK.at !== i) qkMark(i); });
    return d;
  }));
  $("#qk_none").hidden = items.length > 0; $("#qk_none").textContent = wait ? "กำลังค้นหา…" : `ไม่พบ “${raw}” ลองพิมพ์สั้นลงหรือใช้รหัส`;
  qkMark(0);
}
function qkMark(i) {
  QK.at = i;
  $$("#qk_list .qkrow").forEach((d, k) => d.setAttribute("aria-selected", String(k === i)));
  const d = $("#qk_" + i); if (d) { $("#qk").setAttribute("aria-activedescendant", d.id); d.scrollIntoView({ block: "nearest" }); } else $("#qk").removeAttribute("aria-activedescendant");
}
function qkGo(i) { const x = QK.items[i]; if (!x) return; $("#qkdlg").close(); Promise.resolve(x.go()).catch((e) => toast(e.message, 6000)); }

$("#qk_open").addEventListener("click", qkOpen);
$("#qk").addEventListener("input", qkFind);
$("#qk").addEventListener("keydown", (e) => {
  if (e.isComposing) return;
  const n = QK.items.length;
  if (e.key === "ArrowDown" && n) { e.preventDefault(); qkMark((QK.at + 1) % n); }
  else if (e.key === "ArrowUp" && n) { e.preventDefault(); qkMark((QK.at - 1 + n) % n); }
  else if (e.key === "Enter") { e.preventDefault(); qkGo(QK.at); }
});
$("#qkdlg").addEventListener("click", (e) => { if (e.target === $("#qkdlg")) $("#qkdlg").close(); });
document.addEventListener("keydown", (e) => {   // by the key's place too: with a Thai keyboard the K key types another letter
  if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && (e.code === "KeyK" || e.key.toLowerCase() === "k")) { if (!me) return; e.preventDefault(); if ($("#qkdlg").open) $("#qkdlg").close(); else qkOpen(); }
});
