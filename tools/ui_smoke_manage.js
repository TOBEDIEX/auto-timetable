// Browser check: the master-data pages (server started with an EMPTY data dir):
//   TT_DATA_DIR=/tmp/mg uvicorn app.main:app --port 8037 ; TT_URL=http://127.0.0.1:8037 node tools/ui_smoke_manage.js
const { chromium, devices } = require('playwright');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000', b = await chromium.launch(); const errs = []; let bad = 0;
  const ok = (name, cond, extra) => { console.log((cond ? 'ok      ' : 'FAILED  ') + name + (extra ? '  ' + extra : '')); if (!cond) bad++; };
  const page = async (opts = { viewport: { width: 1300, height: 900 } }) => { const c = await b.newContext(opts); const p = await c.newPage(); p.on('pageerror', e => errs.push(e.message)); p.on('dialog', d => d.accept()); return p; };
  const login = async (p, u, pw) => { await p.goto(base + '/'); await p.fill('#lu', u); await p.fill('#lp', pw); await p.click('#loginform button'); await p.waitForTimeout(2200); };
  const quiet = async p => { await p.evaluate(() => { localStorage.setItem('tt_guide_off', '1'); sessionStorage.setItem('tt_warn_off', '1'); }); };
  const summary = p => p.evaluate(async () => (await (await fetch('/api/status', { headers: { 'X-College': sessionStorage.getItem('tt_college') } })).json()).summary);

  const a = await page(); await login(a, 'admin', 'admin1234');
  await a.evaluate(async () => { await fetch('/api/auto/sample/small?start=false', { headers: { 'X-College-New': encodeURIComponent('วิทยาลัยจัดการข้อมูล') } }); });
  await a.goto(base + '/'); await quiet(a);
  await a.waitForSelector('#hcollege:not([hidden])', { timeout: 20000 }); await a.waitForTimeout(800); await a.click('#menu a[data-v="manage"]', { force: true }); await a.waitForSelector('#mg_body:not([hidden])', { timeout: 15000 }); await a.waitForSelector('#mg_table tr td');
  const tabs = await a.$$eval('#mg_tabs .mgtab span', e => e.map(x => x.textContent)); ok('tables are listed in Thai', tabs.includes('ครู') && tabs.includes('กลุ่มเรียน') && tabs.includes('ห้องเรียน') && tabs.some(x => x.startsWith('รายการสอน')), tabs.join(' | '));
  ok('the menu marks this page', (await a.getAttribute('#menu a[data-v="manage"]', 'aria-current')) === 'page');
  await a.screenshot({ path: '/tmp/mg_list.png' });

  await a.click('#mg_tabs .mgtab:has-text("ครู")'); await a.waitForTimeout(600);
  const t0 = (await summary(a)).teachers;
  await a.click('#mg_add'); await a.waitForSelector('#mgdlg[open]');
  await a.screenshot({ path: '/tmp/mg_form.png' });
  const f = await a.$$('#mgd_fields input'); await f[0].fill('TNEW'); await f[1].fill('ครูใหม่ทดสอบ');
  await a.click('#mgd_save'); await a.waitForFunction(() => !document.getElementById('mgdlg').open); await a.waitForTimeout(800);
  ok('adding a teacher reads the data again', (await summary(a)).teachers === t0 + 1, String(t0) + ' -> ' + (await summary(a)).teachers);
  await a.fill('#mg_q', 'ครูใหม่ทดสอบ'); await a.waitForTimeout(1500);
  ok('search finds the new teacher', (await a.$$('#mg_table tr')).length === 2, (await a.$$eval('#mg_table tr', e => e.map(x => x.textContent.slice(0, 30)))).join(' / ') + ' | q=' + (await a.inputValue('#mg_q')));
  await a.click('#mg_table button:has-text("แก้ไข")'); await a.waitForSelector('#mgdlg[open]');
  ok('the code cannot be edited', await a.$eval('#mgd_fields input', e => e.readOnly));
  const g = await a.$$('#mgd_fields input'); await g[1].fill('ครูแก้ชื่อแล้ว'); await a.click('#mgd_save'); await a.waitForFunction(() => !document.getElementById('mgdlg').open); await a.waitForTimeout(800);
  await a.fill('#mg_q', 'ครูแก้ชื่อแล้ว'); await a.waitForTimeout(1500); ok('the new name is shown', (await a.$$('#mg_table tr')).length === 2);
  await a.click('#mg_add'); await a.waitForSelector('#mgdlg[open]'); const h = await a.$$('#mgd_fields input'); await h[0].fill('TNEW'); await h[1].fill('ซ้ำ'); await a.click('#mgd_save'); await a.waitForTimeout(800);
  ok('a duplicate code is refused with a message', await a.isVisible('#mgd_err') && /มีอยู่แล้ว/.test(await a.textContent('#mgd_err')), await a.textContent('#mgd_err')); await a.click('#mgd_cancel');
  await a.fill('#mg_q', 'ครูแก้ชื่อแล้ว'); await a.waitForTimeout(1500); await a.click('#mg_table button:has-text("ลบ")'); await a.waitForTimeout(3000);
  ok('deleting removes the teacher', (await summary(a)).teachers === t0);

  await a.fill('#mg_q', ''); await a.click('#mg_tabs .mgtab:has-text("รายการสอน")'); await a.waitForTimeout(2000);
  await a.click('#mg_table button:has-text("แก้ไข")'); await a.waitForSelector('#mgdlg[open]');
  ok('group and teacher of a course are lists to choose from', (await a.$$('#mgd_fields select')).length >= 2 && (await a.$$('#mgd_fields select:first-of-type option')).length > 2);
  await a.click('#mgd_cancel');
  await a.screenshot({ path: '/tmp/mg_groups.png' });

  const t = await page(); await login(t, 'teacher', 'teacher1234'); await quiet(t); await t.goto(base + '/#manage'); await t.waitForTimeout(1500);
  ok('a teacher is not given the page', await t.isHidden('#manage') && (await t.$$('#menu a[data-v="manage"]:visible')).length === 0);
  const ph = await page({ ...devices['iPhone 13'] }); await login(ph, 'admin', 'admin1234'); await quiet(ph); await ph.goto(base + '/#manage'); await ph.waitForSelector('#mg_body:not([hidden])', { timeout: 15000 });
  ok('phone: no sideways scroll', await ph.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)); await ph.screenshot({ path: '/tmp/mg_phone.png' });
  ok('no errors in the browser', errs.length === 0, errs.join(' | ')); console.log('errors:', JSON.stringify(errs));
  await b.close(); process.exit(bad ? 1 : 0);
})();
