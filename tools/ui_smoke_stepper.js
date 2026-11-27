// Browser check: after a re-schedule the step bar must stay on "5 ดูตาราง" (it used to jump back to step 1).
//   TT_URL=http://127.0.0.1:8037 TT_PY=/path/to/python node tools/ui_smoke_stepper.js
const { chromium } = require('playwright'); const fs = require('fs'); const cp = require('child_process');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000';
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1300, height: 900 } })).newPage(); const errs = [];
  p.on('pageerror', e => errs.push(e.message)); p.on('dialog', d => d.accept());
  await p.goto(base + '/'); await p.fill('#lu', 'admin'); await p.fill('#lp', process.env.TT_PASS || 'admin1234'); await p.click('#loginform button');
  await p.waitForSelector('#app:not([hidden])'); await p.evaluate(() => localStorage.setItem('tt_guide_off', '1')); await p.reload(); await p.waitForSelector('#app:not([hidden])');
  const dir = '/tmp/ui_smoke_step'; cp.execSync(`rm -rf ${dir} && mkdir -p ${dir} && cd ${dir} && ${process.env.TT_PY || 'python3'} -c "import sys; sys.path.insert(0,'${process.cwd()}'); from app import sample; [open(n,'wb').write(d) for n,d in sample.sample_files('small')]"`);
  await p.fill('#cname', 'smoke-' + require('path').basename(__filename, '.js') + '-' + Math.random().toString(36).slice(2, 8)); await p.setInputFiles('#files', fs.readdirSync(dir).map(f => dir + '/' + f));
  await p.waitForSelector('#sec-prep-check:not([hidden])', { timeout: 30000 });
  await p.click('#sec-prep-check [data-next]'); await p.click('#sec-prep-merge [data-next]'); await p.click('#go');
  await p.waitForSelector('#grid td.cls', { timeout: 90000 });
  const on = () => p.$$eval('#stepper li.on', e => e.map(x => x.dataset.n).join(','));
  console.log('hash:', await p.evaluate(() => location.hash), '| step on view :', await on());
  // add a condition from the schedule page and let the page re-schedule exactly as the chat flow does
  await p.evaluate(async () => {
    await fetch('/api/assistant/apply', { method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ actions: [{ action: 'block_time', days: ['ศุกร์'], periods: [8] }] }) });
    await regenerate(['ปิดคาบ 8 วันศุกร์']);
  });
  await p.waitForFunction(() => busyRegen === false, null, { timeout: 120000 });   // the re-schedule has finished
  await p.waitForTimeout(2500);   // let the background refresh that follows a finished run settle
  console.log('hash:', await p.evaluate(() => location.hash), '| step after re-schedule (want 5):', await on());
  console.log('errors:', errs); await b.close();
})();
