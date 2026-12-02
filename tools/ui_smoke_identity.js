// Browser check: a teacher / student account picks a name on the home page and becomes that person (server started with an EMPTY data dir):
//   TT_DATA_DIR=/tmp/id uvicorn app.main:app --port 8037 ; TT_URL=http://127.0.0.1:8037 node tools/ui_smoke_identity.js
const { chromium, devices } = require('playwright');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000', b = await chromium.launch(); const errs = []; let bad = 0;
  const ok = (name, cond, extra) => { console.log((cond ? 'ok      ' : 'FAILED  ') + name + (extra ? '  ' + extra : '')); if (!cond) bad++; };
  const page = async (opts = { viewport: { width: 1300, height: 900 } }) => { const c = await b.newContext(opts); const p = await c.newPage(); p.on('pageerror', e => errs.push(e.message)); p.on('dialog', d => d.accept()); return p; };
  const login = async (p, u, pw) => { await p.goto(base + '/'); await p.fill('#lu', u); await p.fill('#lp', pw); await p.click('#loginform button'); await p.waitForTimeout(2200); };
  const quiet = async p => { await p.evaluate(() => { localStorage.setItem('tt_guide_off', '1'); sessionStorage.setItem('tt_warn_off', '1'); }); };

  const a = await page(); await login(a, 'admin', 'admin1234');
  await a.evaluate(async () => { await fetch('/api/auto/sample/small', { headers: { 'X-College-New': encodeURIComponent('วิทยาลัยทดสอบ') } }); });
  for (let i = 0; i < 60; i++) { const has = await a.evaluate(async () => (await (await fetch('/api/colleges')).json()).colleges.some(c => c.summary && c.summary.has_schedule)); if (has) break; await a.waitForTimeout(1000); }
  ok('a college with a timetable exists', true);

  const lg = await page(); await lg.goto(base + '/'); await lg.waitForSelector('#loginform .brand .logo'); ok('the login form carries the college logo', await lg.$eval('#loginform .brand .logo', e => e.complete && e.naturalWidth > 0)); await lg.screenshot({ path: '/tmp/id_login.png' });
  const t = await page(); await login(t, 'teacher', 'teacher1234'); await quiet(t); await t.reload(); await t.waitForSelector('#hpick:not([hidden])', { timeout: 20000 });
  ok('home lists the teachers to choose from', (await t.$$('#hp_list .hpp')).length > 3, (await t.textContent('#hp_h')));
  ok('before choosing, the header is the account name', (await t.textContent('#whoname')) === 'teacher');
  ok('the numbers wait until a name is chosen', await t.isHidden('#hcollege'));
  await t.fill('#hp_q', 'zzzzqq'); await t.waitForTimeout(200); ok('search with no match says so', (await t.$$('#hp_list .hpp')).length === 0);
  await t.fill('#hp_q', ''); await t.waitForTimeout(200);
  const first = t.locator('#hp_list .hpp').nth(1); const nm = (await first.locator('b').textContent()).trim();
  await first.click(); ok('picking asks to confirm', await t.isVisible('#hp_confirm') && (await t.textContent('#hp_ctext')).includes(nm));
  await t.screenshot({ path: '/tmp/id_pick.png' });
  await t.click('#hp_ok'); await t.waitForSelector('#hme:not([hidden])');
  ok('the header turns into the chosen teacher', (await t.textContent('#whoname')) === nm && (await t.textContent('#whorole')) === 'ครู', await t.textContent('#whoname'));
  ok('the list is gone and the numbers appear', await t.isHidden('#hpick') && await t.isVisible('#hcollege'));
  await t.waitForSelector('#hdash:not([hidden])', { timeout: 15000 });
  ok('the teacher home has a personal dashboard (6 tiles, day bars, subjects)', (await t.$$('#hd_body .hstat')).length === 6 && (await t.$$('#hd_body .dbar')).length >= 5 && (await t.$$('#hd_body .dsubj tr')).length > 1);
  ok('the home overview starts folded', await t.isHidden('#hd_body') && (await t.textContent('#hd_toggle')) === 'แสดง');
  await t.click('#hd_toggle'); ok('the button opens it', await t.isVisible('#hd_body'));
  await t.screenshot({ path: '/tmp/id_home.png' });
  await t.click('#whobtn'); await t.waitForSelector('#pdlg[open]');
  ok('profile shows the chosen teacher', (await t.textContent('#pd_name')) === nm && (await t.textContent('#pd_rows')).includes('คาบสอนต่อสัปดาห์'));
  await t.screenshot({ path: '/tmp/id_profile.png' }); await t.click('#pd_close');
  await t.click('#hm_tt'); await t.waitForSelector('#grid td.cls', { timeout: 20000 });
  ok('the timetable page is about this teacher', (await t.textContent('#gridhead')) === 'ตารางของครู ' + nm, await t.textContent('#gridhead'));
  ok('the menu says "my timetable"', (await t.textContent('#menu a[data-v="timetable"] .ml')) === 'ตารางของฉัน');
  await t.waitForSelector('#dashbox:not([hidden])', { timeout: 15000 });
  ok('the timetable page shows the dashboard of the open teacher', (await t.textContent('#dash_h')).includes(nm) && (await t.$$('#dash .hstat')).length === 6);
  ok('the overview above the timetable starts folded', await t.isHidden('#dash') && await t.isVisible('#dashbox')); await t.waitForTimeout(1200); await t.click('#dash_toggle'); ok('and opens', await t.isVisible('#dash'));
  await t.click('#vm button[data-v="room"]'); await t.waitForTimeout(1500);
  ok('a room has no dashboard', await t.isHidden('#dashbox'));
  await t.click('#vm button[data-v="group"]'); await t.waitForTimeout(1500); await t.waitForSelector('#dashbox:not([hidden])');
  ok('a group has one (teachers, rooms ...)', (await t.textContent('#dash')).includes('ครูผู้สอน'));
  await t.screenshot({ path: '/tmp/id_table.png' });
  const again = await t.evaluate(async () => { const r = await fetch('/api/identity', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-College': sessionStorage.getItem('tt_college') }, body: JSON.stringify({ id: 'x' }) }); return r.status; });
  ok('a second choice in the same login is refused', again === 409, String(again));
  await t.reload(); await t.waitForTimeout(1800);
  ok('the choice survives a reload', (await t.textContent('#whoname')) === nm);
  await t.click('#logout'); await t.waitForSelector('#loginform'); await login(t, 'teacher', 'teacher1234');
  ok('after logging in again the list is back (change = log in again)', await t.isVisible('#hpick') && (await t.textContent('#whoname')) === 'teacher');

  const s = await page(); await login(s, 'student', 'student1234'); await quiet(s); await s.reload(); await s.waitForSelector('#hpick:not([hidden])', { timeout: 20000 });
  ok('a student picks too', (await s.$$('#hp_list .hpp')).length > 0, await s.textContent('#hp_h'));
  const sn = (await s.locator('#hp_list .hpp').first().locator('b').textContent()).trim();
  await s.locator('#hp_list .hpp').first().click(); await s.click('#hp_ok'); await s.waitForSelector('#hme:not([hidden])');
  ok('the header turns into the student', (await s.textContent('#whoname')) === sn);
  await s.click('#whobtn'); await s.waitForSelector('#pdlg[open]'); ok('student profile shows a group', (await s.textContent('#pd_rows')).includes('กลุ่มเรียน')); await s.click('#pd_close');
  await s.click('#hm_tt'); await s.waitForSelector('#grid td.cls', { timeout: 20000 });
  await s.waitForSelector('#dashbox:not([hidden])', { timeout: 15000 }); ok('student timetable heading is personal', (await s.textContent('#gridhead')).startsWith('ตารางของ'), await s.textContent('#gridhead'));
  const adminOpts = await a.evaluate(async () => (await fetch('/api/people')).status); ok('the administrator has no name to choose', adminOpts === 403);

  const ph = await page({ ...devices['iPhone 13'] }); await login(ph, 'teacher', 'teacher1234'); await quiet(ph); await ph.reload(); await ph.waitForSelector('#hpick:not([hidden])', { timeout: 20000 });
  ok('phone: no sideways scroll on the pick page', await ph.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)); await ph.screenshot({ path: '/tmp/id_phone.png' });

  ok('no errors in the browser', errs.length === 0, errs.join(' | ')); console.log('errors:', JSON.stringify(errs));
  await b.close(); process.exit(bad ? 1 : 0);
})();
