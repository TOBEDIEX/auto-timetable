// Browser check of sign-up (server started with an EMPTY data dir):
//   TT_DATA_DIR=/tmp/sg uvicorn app.main:app --port 8037 ; TT_URL=http://127.0.0.1:8037 node tools/ui_smoke_signup.js
// Checks: no link while sign-up is closed; the form; the waiting account cannot sign in; the administrator finds it, approves it, the person gets
// only the chosen college; a reset password forces a new one before anything else; a refused request is told so; the phone layout.
const { chromium, devices } = require('playwright');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000', b = await chromium.launch(); const errs = []; let bad = 0;
  const ok = (name, cond, extra) => { console.log((cond ? 'ok      ' : 'FAILED  ') + name + (extra ? '  ' + extra : '')); if (!cond) bad++; };
  const page = async (opts = { viewport: { width: 1300, height: 900 } }) => { const c = await b.newContext(opts); const p = await c.newPage(); p.on('pageerror', e => errs.push(e.message)); p.on('dialog', d => d.accept()); return p; };
  const tryLogin = async (p, u, pw) => { await p.goto(base + '/'); await p.waitForSelector('#login:not([hidden])'); await p.fill('#lu', u); await p.fill('#lp', pw); await p.click('#loginform button'); await p.waitForTimeout(1300); };
  const ready = async p => { await p.waitForSelector('#app:not([hidden])'); await p.evaluate(() => { localStorage.setItem('tt_guide_off', '1'); sessionStorage.setItem('tt_warn_off', '1'); }); await p.reload(); await p.waitForSelector('#app:not([hidden])'); await p.waitForTimeout(900); };
  const fillForm = async (p, v) => { await p.selectOption('#sg_role', v.role); await p.fill('#sg_disp', v.disp); await p.fill('#sg_ref', v.ref); await p.fill('#sg_aff', v.aff || 'วิทยาลัยหนึ่ง'); await p.press('#sg_aff', 'Escape'); await p.fill('#sg_name', v.name); await p.fill('#sg_pw', v.pw); await p.fill('#sg_pw2', v.pw2 || v.pw); };

  const a = await page(); await tryLogin(a, 'admin', 'admin1234'); await ready(a);
  await a.evaluate(async () => { for (const n of ['วิทยาลัยหนึ่ง', 'วิทยาลัยสอง']) await fetch('/api/auto/sample/small?start=false', { headers: { 'X-College-New': encodeURIComponent(n) } }); });
  const anon = await page(); await anon.goto(base + '/'); await anon.waitForSelector('#login:not([hidden])'); await anon.waitForTimeout(800);
  ok('closed: no sign-up link', await anon.isHidden('#signuplink'));
  ok('the forgotten-password note is on the login page', /ลืมรหัสผ่าน/.test(await anon.textContent('.forgot')) && /รหัสประจำตัว/.test(await anon.textContent('.forgot')));
  await a.evaluate(async () => { await fetch('/api/admin/settings', { method: 'PUT', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ settings: { signup_open: true } }) }); });
  await new Promise(r => setTimeout(r, 2300));

  await anon.reload(); await anon.waitForSelector('#login:not([hidden])'); await anon.waitForTimeout(800);
  ok('open: the sign-up link appears', await anon.isVisible('#signuplink'));
  await anon.click('#signupbtn'); await anon.waitForSelector('#sgdlg[open]');
  // the college is searched in the national list, not in the colleges of the system
  const opts = () => anon.$$eval('#sg_afflist li[role=option]', o => o.map(x => x.textContent));
  await anon.fill('#sg_aff', 'เทคนิคร้อยเอ็ด'); await anon.waitForSelector('#sg_afflist:not([hidden])');
  ok('typing part of a name lists the matching colleges', (await opts()).some(t => t.startsWith('วิทยาลัยเทคนิคร้อยเอ็ด')), JSON.stringify((await opts()).slice(0, 2)));
  await anon.fill('#sg_aff', 'ร้อยเอ็ด'); await anon.waitForTimeout(200);
  const prov = await opts(); ok('typing a province lists its colleges', prov.length >= 6 && prov.every(t => /ร้อยเอ็ด/.test(t)), String(prov.length));
  await anon.fill('#sg_aff', 'วิทยาลัยสอง'); await anon.waitForTimeout(200);
  ok('the colleges of the system are not offered', (await opts()).length === 0 && /ไม่พบในรายชื่อ/.test(await anon.textContent('#sg_afflist')));
  await anon.fill('#sg_aff', 'เทคนิคร้อยเอ็ด'); await anon.waitForTimeout(200); await anon.press('#sg_aff', 'ArrowDown'); await anon.press('#sg_aff', 'Enter');
  ok('arrow keys and Enter pick one', (await anon.inputValue('#sg_aff')) === 'วิทยาลัยเทคนิคร้อยเอ็ด' && await anon.isHidden('#sg_afflist'));
  await anon.fill('#sg_aff', 'ร้อยเอ็ด'); await anon.waitForTimeout(200); await anon.press('#sg_aff', 'Escape');
  ok('Escape closes the list and not the form', (await anon.isHidden('#sg_afflist')) && await anon.evaluate(() => document.querySelector('#sgdlg').open));
  await anon.fill('#sg_aff', '');
  await anon.selectOption('#sg_role', 'teacher'); ok('the teacher number is optional', /ถ้ามี/.test(await anon.textContent('#sg_reflabel')));
  await anon.selectOption('#sg_role', 'student'); ok('the student number label', /รหัสนักศึกษา/.test(await anon.textContent('#sg_reflabel')));
  await fillForm(anon, { role: 'student', disp: 'สมชาย ใจดี', ref: '6401234', name: 'somchai.s', pw: 'longenough1', pw2: 'different11' }); await anon.click('#sg_save'); await anon.waitForTimeout(500);
  ok('two different passwords are refused', /ไม่ตรงกัน/.test(await anon.textContent('#sg_err')));
  await anon.fill('#sg_pw2', 'longenough1'); await anon.fill('#sg_disp', 'ก'); await anon.click('#sg_save'); await anon.waitForTimeout(600);
  ok('a one-letter name is refused by the server', /ชื่อ-นามสกุล/.test(await anon.textContent('#sg_err')));
  await anon.fill('#sg_disp', 'สมชาย ใจดี'); await anon.click('#sg_save'); await anon.waitForSelector('#sg_done:not([hidden])');
  ok('the request is sent', /รอผู้ดูแล/.test(await anon.textContent('#sg_done')));
  await anon.screenshot({ path: (process.argv[2] || '/tmp/ui_signup') + '-1-form.png' });
  await anon.click('#sg_cancel');
  await anon.fill('#lu', 'somchai.s'); await anon.fill('#lp', 'longenough1'); await anon.click('#loginform button'); await anon.waitForTimeout(900);
  ok('a waiting account is told to wait', /รอผู้ดูแล/.test(await anon.textContent('#lerr')));

  // the administrator
  await a.reload(); await a.waitForSelector('#app:not([hidden])'); await a.waitForTimeout(900);
  ok('the menu shows how many are waiting', (await a.textContent('#menupending')).trim() === '1');
  await a.goto(base + '/#admin'); await a.reload(); await a.waitForSelector('#adm_cards .admcard'); await a.click('#admsub [data-a="users"]'); await a.waitForSelector('#usr_pending_box:not([hidden])');
  const waiting = await a.textContent('#usr_pending');
  ok('the waiting list shows the name, the student number, the role and the college', /สมชาย ใจดี/.test(waiting) && /6401234/.test(waiting) && /นักเรียน/.test(waiting) && /วิทยาลัยหนึ่ง/.test(waiting));
  await a.screenshot({ path: (process.argv[2] || '/tmp/ui_signup') + '-2-admin.png' });
  await a.click('#usr_pending [data-ap]'); await a.waitForSelector('#usrdlg[open]');
  ok('the approve dialog shows the student number (and it can be corrected)', (await a.inputValue('#usr_refin')) === '6401234' && !(await a.$eval('#usr_refin', e => e.disabled)));
  ok('an administrator role is not offered when approving', (await a.$$eval('#usr_role option', o => o.filter(x => !x.disabled).map(x => x.value))).join() === 'teacher,student');
  await a.click('#usr_save'); await a.waitForTimeout(1200);
  ok('approved: the box is gone and the account is in the list', (await a.isHidden('#usr_pending_box')) && /somchai\.s/.test(await a.textContent('#usr_list')) && /ใช้งานได้/.test(await a.textContent('#usr_list')));
  await a.fill('#usr_q', '6401234'); await a.waitForTimeout(300);
  ok('found again by student number', /somchai\.s/.test(await a.textContent('#usr_list')) && /พบ 1/.test(await a.textContent('#usr_msg')));
  await a.fill('#usr_q', 'ไม่มีชื่อนี้'); await a.waitForTimeout(300);
  ok('nothing found says so', /ไม่พบ/.test(await a.textContent('#usr_list'))); await a.fill('#usr_q', '');

  // the administrator corrects the user name and the number afterwards
  await a.fill('#usr_q', ''); await a.waitForTimeout(200); await a.click('#usr_list [data-e]'); await a.waitForSelector('#usrdlg[open]');
  ok('the edit dialog has the number and an editable user name', (await a.inputValue('#usr_refin')) === '6401234' && !(await a.$eval('#usr_name', e => e.disabled)));
  await a.fill('#usr_name', 'somchai.sup'); await a.fill('#usr_refin', '6401299'); await a.click('#usr_save'); await a.waitForTimeout(1200);
  ok('renamed, and the number is corrected in the list', /somchai\.sup/.test(await a.textContent('#usr_list')) && /6401299/.test(await a.textContent('#usr_list')));
  await a.fill('#usr_q', '6401299'); await a.waitForTimeout(300); ok('found by the corrected number', /somchai\.sup/.test(await a.textContent('#usr_list'))); await a.fill('#usr_q', '');
  // the person signs in: one college only
  const s = await page(); await tryLogin(s, 'somchai.sup', 'longenough1'); await ready(s);
  ok('the student sees only the chosen college', await s.evaluate(async () => (await (await fetch('/api/colleges')).json()).colleges.map(c => c.name).join()) === 'วิทยาลัยหนึ่ง');
  ok('the student has no administrator menu', !(await s.$$eval('#menu a[data-v]', e => e.some(x => x.offsetParent !== null && ['admin', 'upload', 'conditions', 'generate'].includes(x.dataset.v)))));

  // forgotten password: the administrator resets it, the person must choose a new one
  await a.fill('#usr_q', 'somchai'); await a.waitForTimeout(300); await a.click('#usr_list [data-r]'); await a.waitForSelector('#rsdlg[open]'); await a.click('#rs_go'); await a.waitForSelector('#tmpdlg[open]');
  const temp = await a.inputValue('#tmp_pw'); await a.click('#tmp_close');
  ok('the list says the new password must be changed', /ต้องตั้งรหัสใหม่/.test(await a.textContent('#usr_list')));
  const f = await page(); await tryLogin(f, 'somchai.sup', temp); await f.waitForSelector('#pwdlg[open]');
  ok('a forced change dialog opens at once and has no cancel', (await f.isVisible('#pw_must')) && (await f.isHidden('#pw_cancel')));
  await f.keyboard.press('Escape'); await f.waitForTimeout(300);
  ok('Escape does not close it', await f.evaluate(() => document.querySelector('#pwdlg').open));
  await f.fill('#pw_cur', temp); await f.fill('#pw_new', 'my-new-password'); await f.fill('#pw_new2', 'my-new-password'); await f.click('#pw_save'); await f.waitForTimeout(1800);
  ok('after the change the app opens normally', (await f.isVisible('#app')) && !(await f.evaluate(() => document.querySelector('#pwdlg').open)));
  const f2 = await page(); await tryLogin(f2, 'somchai.sup', 'my-new-password'); ok('the new password works', await f2.isVisible('#app:not([hidden])'));
  await a.click('#usr_list [data-r]'); await a.waitForSelector('#rsdlg[open]'); await a.selectOption('#rs_mode', 'own'); await a.fill('#rs_pw', 'short'); await a.click('#rs_go'); await a.waitForTimeout(600);
  ok('a too-short chosen password is refused in the dialog', /8 ตัว/.test(await a.textContent('#rs_err')));
  await a.fill('#rs_pw', 'chosen-by-admin'); await a.click('#rs_go'); await a.waitForTimeout(1000);
  const own = await page(); await tryLogin(own, 'somchai.sup', 'chosen-by-admin'); await own.waitForSelector('#pwdlg[open]');
  ok('a password the administrator typed also has to be replaced at once', await own.isVisible('#pw_must'));

  // a second request is refused
  const r = await page(); await r.goto(base + '/'); await r.waitForSelector('#login:not([hidden])'); await r.waitForTimeout(800);
  await r.click('#signupbtn'); await r.waitForSelector('#sgdlg[open]'); await fillForm(r, { role: 'teacher', disp: 'ครูสมหญิง ใจงาม', ref: '', name: 'somying.t', pw: 'longenough1', aff: 'วิทยาลัยเทคนิคร้อยเอ็ด' });
  await r.click('#sg_save'); await r.waitForSelector('#sg_done:not([hidden])');
  await a.reload(); await a.waitForSelector('#app:not([hidden])'); await a.goto(base + '/#admin'); await a.reload(); await a.waitForSelector('#adm_cards .admcard'); await a.click('#admsub [data-a="users"]'); await a.waitForSelector('#usr_pending [data-rj]');
  await a.click('#usr_pending [data-ap]'); await a.waitForSelector('#usrdlg[open]');
  ok('the approve dialog shows the college the person named, and says no college of the system matches', /วิทยาลัยเทคนิคร้อยเอ็ด/.test(await a.textContent('#usr_aff')) && /ยังไม่มีวิทยาลัยในระบบที่ชื่อตรงกัน/.test(await a.textContent('#usr_aff')));
  await a.click('#usr_cancel');
  // a college of that name that is made after the request was sent is ticked for the person when the administrator opens the request
  await a.evaluate(async () => { const files = ['teacher', 'room', 'student_group', 'subject', 'teach', 'register', 'timeslot']; await fetch('/api/auto/sample/small?start=false', { headers: { 'X-College-New': encodeURIComponent('วิทยาลัยเทคนิคร้อยเอ็ด') } }); });
  await a.reload(); await a.waitForSelector('#app:not([hidden])'); await a.goto(base + '/#admin'); await a.reload(); await a.waitForSelector('#adm_cards .admcard'); await a.click('#admsub [data-a="users"]'); await a.waitForSelector('#usr_pending [data-ap]');
  await a.click('#usr_pending [data-ap]'); await a.waitForSelector('#usrdlg[open]');
  ok('a college made later with the same name is ticked, and the note no longer says there is none', (await a.$$eval('#usr_colleges label', l => l.filter(x => x.querySelector('input').checked).map(x => x.textContent.trim()))).join() === 'วิทยาลัยเทคนิคร้อยเอ็ด' && !/ยังไม่มีวิทยาลัยในระบบที่ชื่อตรงกัน/.test(await a.textContent('#usr_aff')));
  await a.click('#usr_cancel');
  await a.click('#usr_pending [data-rj]'); await a.waitForTimeout(1200);
  ok('refused: it leaves the waiting list and is marked', (await a.isHidden('#usr_pending_box')) && /ไม่อนุมัติ/.test(await a.textContent('#usr_list')));
  // approving with no college chosen is allowed: the person signs in and sees nothing until the administrator adds a college later
  await r.evaluate(async () => { await fetch('/api/signup', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ username: 'noaccess.s', display_name: 'ไม่มีสิทธิ์ ก่อน', ref_id: '6409999', role: 'student', affiliation: 'วิทยาลัยที่ไม่มีในระบบ', password: 'longenough1' }) }); });
  await a.reload(); await a.waitForSelector('#app:not([hidden])'); await a.goto(base + '/#admin'); await a.reload(); await a.waitForSelector('#adm_cards .admcard'); await a.click('#admsub [data-a="users"]'); await a.waitForSelector('#usr_pending [data-ap]');
  await a.click('#usr_pending [data-ap]'); await a.waitForSelector('#usrdlg[open]'); await a.click('#usr_save'); await a.waitForTimeout(1200);
  ok('approved with no college chosen: it works and the list says nothing is open yet', !(await a.evaluate(() => document.querySelector('#usrdlg').open)) && /noaccess\.s/.test(await a.textContent('#usr_list')) && /ยังไม่ได้เลือกวิทยาลัย/.test(await a.textContent('#usr_list')));
  const na = await page(); await tryLogin(na, 'noaccess.s', 'longenough1'); await na.waitForSelector('#app:not([hidden])');
  ok('that person signs in and sees no college', await na.evaluate(async () => (await (await fetch('/api/colleges')).json()).colleges.length) === 0);
  await a.fill('#usr_q', 'noaccess'); await a.waitForTimeout(300); await a.click('#usr_list [data-e]'); await a.waitForSelector('#usrdlg[open]'); await a.selectOption('#usr_scope', 'all'); await a.click('#usr_save'); await a.waitForTimeout(1200);
  ok('the administrator adds access later: all colleges', await na.evaluate(async () => (await (await fetch('/api/colleges')).json()).colleges.length) >= 1);
  await a.fill('#usr_q', '');
  await tryLogin(r, 'somying.t', 'longenough1');
  ok('a refused person is told so', /ไม่ได้รับการอนุมัติ/.test(await r.textContent('#lerr')));

  // phone
  const m = await page({ ...devices['Pixel 7'] }); await m.goto(base + '/'); await m.waitForSelector('#login:not([hidden])'); await m.waitForTimeout(800);
  await m.click('#signupbtn'); await m.waitForSelector('#sgdlg[open]'); await m.waitForTimeout(400);
  ok('phone: the form does not scroll sideways', await m.evaluate(() => { const d = document.querySelector('#sgdlg'); return d.scrollWidth <= d.clientWidth + 1; }));
  await m.screenshot({ path: (process.argv[2] || '/tmp/ui_signup') + '-3-phone.png' });

  console.log('errors:', JSON.stringify(errs)); await b.close(); process.exit(bad || errs.length ? 1 : 0);
})();
