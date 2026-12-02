// Browser check of the administrator pages: status (cards, health, jobs, history) and settings (save, refuse, reset, maintenance mode).
//   TT_URL=http://127.0.0.1:8037 TT_PY=/path/to/python node tools/ui_smoke_admin.js   (fresh data dir)
const { chromium } = require('playwright'); const fs = require('fs'); const cp = require('child_process');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000', py = process.env.TT_PY || 'python3', pass = process.env.TT_PASS || 'admin1234';
  const b = await chromium.launch(); const errs = [];
  const ok = (m, v) => console.log(m.padEnd(64), v ? 'ok' : 'FAIL');
  const open = async (user, pw) => {
    const p = await (await b.newContext({ viewport: { width: 1300, height: 900 } })).newPage();
    p.on('pageerror', (e) => errs.push(e.message)); p.on('dialog', (d) => d.accept());
    await p.goto(base + '/'); await p.fill('#lu', user); await p.fill('#lp', pw); await p.click('#loginform button');
    return p;
  };
  const p = await open('admin', pass); await p.waitForSelector('#app:not([hidden])');
  await p.evaluate(() => { localStorage.setItem('tt_guide_off', '1'); sessionStorage.setItem('tt_warn_off', '1'); });
  // a finished job, so the history has a line
  const dir = '/tmp/ui_smoke_admin'; cp.execSync(`rm -rf ${dir} && mkdir -p ${dir} && cd ${dir} && ${py} -c "import sys; sys.path.insert(0,'${process.cwd()}'); from app import sample; [open(n,'wb').write(d) for n,d in sample.sample_files('small')]"`);
  await p.reload(); await p.waitForSelector('#app:not([hidden])');
  await p.fill('#cname', 'smoke-admin-' + Math.random().toString(36).slice(2, 7)); await p.setInputFiles('#files', fs.readdirSync(dir).map((f) => dir + '/' + f));
  await p.waitForSelector('#sec-prep-check:not([hidden])', { timeout: 30000 });
  await p.click('#sec-prep-check [data-next]'); await p.click('#sec-prep-merge [data-next]'); await p.click('#go'); await p.waitForSelector('#grid td.cls', { timeout: 90000 });
  await p.waitForTimeout(1500);
  // status
  ok('admin sees the menu item', await p.isVisible('#menu a[data-v="admin"]'));
  await p.click('#menu a[data-v="admin"]', { force: true }); await p.waitForSelector('#adm_cards .admcard');
  ok('8 status cards', (await p.$$('#adm_cards .admcard')).length === 8);
  ok('health list has the disk and password checks', /พื้นที่ว่าง/.test(await p.textContent('#adm_checks')) && /รหัสผ่าน/.test(await p.textContent('#adm_checks')));
  ok('no running job is said plainly', /ไม่มีงาน/.test(await p.textContent('#adm_running')));
  await p.waitForSelector('#adm_history tr:nth-child(2)'); ok('the finished job is in the history as สำเร็จ', /สำเร็จ/.test(await p.textContent('#adm_history')) && /cpsat/.test(await p.textContent('#adm_history')));
  ok('the page refreshes itself (time shown)', /ล่าสุด/.test(await p.textContent('#adm_refresh')));
  // settings
  await p.click('#admsub [data-a="settings"]'); await p.waitForSelector('#as_upload_max_mb');
  ok('five groups of settings', (await p.$$('#adm_settings_body > .panel')).length === 5);
  await p.fill('#as_upload_max_mb', '12'); await p.click('#adm_save'); await p.waitForFunction(() => document.getElementById('as_upload_max_mb').value === '12' && /แก้ล่าสุดโดย admin/.test(document.querySelector('.admset[data-key="upload_max_mb"]').textContent));
  ok('saved: value kept, who/when shown', true);
  await p.fill('#as_session_hours', '0'); await p.click('#adm_save'); await p.waitForTimeout(800);
  ok('a wrong value is refused with the reason', /ระหว่าง/.test(await p.textContent('#adm_msg')));
  await p.click('[data-reset="upload_max_mb"]'); await p.waitForFunction(() => document.getElementById('as_upload_max_mb').value === '25');
  ok('back to the default', true);
  // maintenance: a teacher is told, the administrator is not
  await p.check('#as_maintenance'); await p.fill('#as_maintenance_message', 'สำรองข้อมูลอยู่ครับ'); await p.click('#adm_save'); await p.waitForTimeout(900);
  const t = await open('teacher', 'teacher1234'); await t.waitForSelector('#lerr:not([hidden])', { timeout: 10000 });
  ok('the teacher is told the system is closed', /สำรองข้อมูลอยู่ครับ/.test(await t.textContent('#lerr')));
  await p.uncheck('#as_maintenance'); await p.click('#adm_save'); await p.waitForTimeout(900);
  const t2 = await open('teacher', 'teacher1234'); await t2.waitForSelector('#app:not([hidden])', { timeout: 10000 });
  ok('closed mode off: the teacher gets in', true);
  ok('the teacher has no admin menu', !(await t2.isVisible('#menu a[data-v="admin"]')));
  await t2.goto(base + '/#admin'); await t2.waitForTimeout(800); const th = await t2.evaluate(() => [location.hash, document.body.dataset.page]); ok('#admin sends the teacher home', th[0] !== '#admin' && th[1] !== 'admin' && th[1] !== 'overview'); console.log('   ', JSON.stringify(th));
  // the administrator who has opened no college yet (a fresh browser) still gets the pages
  const fresh = await open('admin', pass); await fresh.waitForSelector('#app:not([hidden])'); await fresh.waitForTimeout(2500); await fresh.evaluate(() => { localStorage.setItem('tt_guide_off', '1'); sessionStorage.setItem('tt_warn_off', '1'); });
  await fresh.reload(); await fresh.waitForSelector('#app:not([hidden])');
  await fresh.evaluate(() => { sessionStorage.removeItem('tt_college'); document.cookie = 'tt_college=; Path=/; Max-Age=0'; }); await fresh.reload(); await fresh.waitForSelector('#app:not([hidden])');
  await fresh.click('#menu a[data-v="admin"]', { force: true }); await fresh.waitForSelector('#adm_cards .admcard', { timeout: 10000 }); ok('works with no college open', true);
  console.log('errors:', errs); await b.close();
})();
