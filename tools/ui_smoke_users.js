// Browser check of the accounts page (server started with an EMPTY data dir):
//   TT_DATA_DIR=/tmp/us uvicorn app.main:app --port 8037 ; TT_URL=http://127.0.0.1:8037 node tools/ui_smoke_users.js
// Checks: the administrator makes an account limited to one college, that account sees only that college and can change its own password,
// a closed account is turned away, a built-in name is refused, nothing breaks in the browser.
const { chromium, devices } = require('playwright');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000', b = await chromium.launch(); const errs = []; let bad = 0;
  const ok = (name, cond, extra) => { console.log((cond ? 'ok      ' : 'FAILED  ') + name + (extra ? '  ' + extra : '')); if (!cond) bad++; };
  const page = async (opts = { viewport: { width: 1300, height: 900 } }) => { const c = await b.newContext(opts); const p = await c.newPage(); p.on('pageerror', e => errs.push(e.message)); p.on('dialog', d => d.accept()); return p; };
  const login = async (p, u, pw) => { await p.goto(base + '/'); await p.fill('#lu', u); await p.fill('#lp', pw); await p.click('#loginform button'); await p.waitForTimeout(1200); };
  const ready = async p => { await p.waitForSelector('#app:not([hidden])'); await p.evaluate(() => { localStorage.setItem('tt_guide_off', '1'); sessionStorage.setItem('tt_warn_off', '1'); }); await p.reload(); await p.waitForSelector('#app:not([hidden])'); await p.waitForTimeout(900); };

  const a = await page(); await login(a, 'admin', 'admin1234'); await ready(a);
  const names = await a.evaluate(async () => {   // two colleges with data, made the way the page does
    for (const n of ['วิทยาลัยหนึ่ง', 'วิทยาลัยสอง']) await fetch('/api/auto/sample/small?start=false', { headers: { 'X-College-New': encodeURIComponent(n) } });
    return (await (await fetch('/api/colleges')).json()).colleges.map(c => c.name).sort();
  });
  ok('two colleges exist', names.length === 2, names.join(' / '));
  await a.goto(base + '/#admin'); await a.reload(); await a.waitForSelector('#adm_cards .admcard'); await a.click('#admsub [data-a="users"]'); await a.waitForSelector('#usr_builtin tr');
  ok('the built-in accounts are listed', (await a.$$('#usr_builtin tbody tr')).length === 3);
  ok('no account of our own yet', /ยังไม่มีบัญชี/.test(await a.textContent('#usr_list')));

  await a.click('#usr_add'); await a.waitForSelector('#usrdlg[open]');
  await a.fill('#usr_name', 'teacher'); await a.click('#usr_save'); await a.waitForTimeout(600);
  ok('a built-in name is refused in the dialog', !(await a.isHidden('#usr_err')) && /เริ่มต้น/.test(await a.textContent('#usr_err')));
  await a.fill('#usr_name', 'somsri.t'); await a.fill('#usr_disp', 'ครูสมศรี'); await a.selectOption('#usr_role', 'teacher'); await a.selectOption('#usr_scope', 'some');
  ok('the college list appears when "only the chosen" is picked', await a.isVisible('#usr_colleges'));
  await a.check('#usr_colleges label:has-text("วิทยาลัยหนึ่ง") input');
  await a.click('#usr_save'); await a.waitForSelector('#tmpdlg[open]');
  const temp = await a.inputValue('#tmp_pw'); ok('a temporary password is shown once', temp.length === 10, temp.length + ' chars');
  await a.click('#tmp_close'); await a.waitForTimeout(500);
  ok('the new account is in the list, limited to one college', (await a.textContent('#usr_list')).includes('somsri.t') && /วิทยาลัยหนึ่ง/.test(await a.textContent('#usr_list')) && !/วิทยาลัยสอง/.test(await a.textContent('#usr_list')));
  await a.screenshot({ path: (process.argv[2] || '/tmp/ui_users') + '-1-admin.png' });

  // the new teacher
  const t = await page(); await login(t, 'somsri.t', temp); await ready(t);
  const vis = await t.$$eval('#menu a[data-v]', e => e.filter(x => x.offsetParent !== null).map(x => x.dataset.v).join(','));
  ok('the teacher sees the viewing menu only', vis === 'colleges,timetable,find,report,export,manual', vis);
  ok('the card in the menu is the allowed college', /วิทยาลัยหนึ่ง/.test(await t.textContent('#side .current')));
  ok('the college list holds only the allowed one', await t.evaluate(async () => (await (await fetch('/api/colleges')).json()).colleges.length) === 1);
  const forbidden = await t.evaluate(async () => { const l = await (await fetch('/api/colleges')).json(); return 0; });
  const other = await a.evaluate(async () => (await (await fetch('/api/colleges')).json()).colleges.find(c => c.name === 'วิทยาลัยสอง').id);
  ok('the other college is refused for the teacher', await t.evaluate(async (id) => (await fetch('/api/colleges/' + id + '/open', { method: 'POST' })).status, other) === 403);
  ok('the change-password button is there', await t.isVisible('#chgpw'));
  await t.click('#chgpw'); await t.waitForSelector('#pwdlg[open]');
  await t.fill('#pw_cur', temp); await t.fill('#pw_new', 'newpassword1'); await t.fill('#pw_new2', 'different'); await t.click('#pw_save');
  ok('two different new passwords are refused', /ไม่ตรงกัน/.test(await t.textContent('#pw_err')));
  await t.fill('#pw_new2', 'newpassword1'); await t.click('#pw_save'); await t.waitForTimeout(800);
  ok('the password is changed', !(await t.evaluate(() => document.querySelector('#pwdlg').open)));
  await t.screenshot({ path: (process.argv[2] || '/tmp/ui_users') + '-2-teacher.png' });
  const t2 = await page(); await login(t2, 'somsri.t', 'newpassword1'); ok('the new password works', await t2.isVisible('#app:not([hidden])'));

  // close the account: the open session is turned away at its next request
  await a.click('#usr_list [data-t]'); await a.waitForTimeout(900);
  ok('the account shows as closed', /ปิดอยู่/.test(await a.textContent('#usr_list')));
  await t.waitForTimeout(2300); await t.reload(); await t.waitForTimeout(1200);
  ok('the open session of a closed account lands on the login page', await t.isVisible('#login'));
  const t3 = await page(); await t3.goto(base + '/'); await t3.fill('#lu', 'somsri.t'); await t3.fill('#lp', 'newpassword1'); await t3.click('#loginform button'); await t3.waitForTimeout(900);
  ok('a closed account is told so', /ปิดการใช้งาน/.test(await t3.textContent('#lerr')));
  await a.click('#usr_list [data-d]'); await a.waitForTimeout(900);
  ok('the account is deleted', /ยังไม่มีบัญชี/.test(await a.textContent('#usr_list')));

  // phone: the table turns into cards, nothing scrolls sideways
  await a.click('#usr_add'); await a.waitForSelector('#usrdlg[open]'); await a.fill('#usr_name', 'phone.user'); await a.click('#usr_save'); await a.waitForSelector('#tmpdlg[open]'); await a.click('#tmp_close'); await a.waitForTimeout(500);
  const m = await page({ ...devices['Pixel 7'] }); await login(m, 'admin', 'admin1234'); await ready(m);
  await m.goto(base + '/#admin'); await m.reload(); await m.waitForSelector('#adm_cards .admcard'); await m.click('#admsub [data-a="users"]'); await m.waitForSelector('#usr_list tbody tr');
  ok('phone: no sideways scroll on the accounts page', await m.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));
  await m.screenshot({ path: (process.argv[2] || '/tmp/ui_users') + '-3-phone.png' });

  console.log('errors:', JSON.stringify(errs)); await b.close(); process.exit(bad || errs.length ? 1 : 0);
})();
