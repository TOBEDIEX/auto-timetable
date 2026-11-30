// Browser check: files picked before the name is typed wait on the page (no re-pick), an incomplete set is told what is missing,
// and the "let the system fix it" button clears an impossible minimum-hours condition.
//   TT_URL=http://127.0.0.1:8037 TT_PY=/path/to/python node tools/ui_smoke_staging.js   (fresh data dir)
const { chromium } = require('playwright'); const cp = require('child_process');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000', py = process.env.TT_PY || 'python3';
  const dir = '/tmp/ui_smoke_staging'; cp.execSync(`rm -rf ${dir} && mkdir -p ${dir} && cd ${dir} && ${py} -c "import sys; sys.path.insert(0,'${process.cwd()}'); from app import official; [open(n,'wb').write(d) for n,d in official.sample_files()]"`);
  const all = ['teacher', 'room', 'student_group', 'subject', 'teach', 'timeslot', 'register'].map((n) => `${dir}/${n}.csv`);
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1300, height: 900 } })).newPage(); const errs = [];
  p.on('pageerror', (e) => errs.push(e.message)); p.on('dialog', (d) => d.accept());
  await p.goto(base + '/'); await p.fill('#lu', 'admin'); await p.fill('#lp', process.env.TT_PASS || 'admin1234'); await p.click('#loginform button');
  await p.waitForSelector('#app:not([hidden])'); await p.evaluate(() => localStorage.setItem('tt_guide_off', '1')); await p.reload(); await p.waitForSelector('#app:not([hidden])');
  const ok = (m, v) => console.log(m.padEnd(58), v ? 'ok' : 'FAIL');
  // 1. incomplete set, no name: staged, told what is missing, nothing sent
  await p.setInputFiles('#files', all.slice(0, 3));
  await p.waitForSelector('#staged:not([hidden])');
  ok('3 files wait on the page', (await p.$$('#staged_list li')).length === 3);
  const miss = await p.textContent('#staged_miss');
  ok('missing files are named', /ยังไม่เห็น/.test(miss) && /timeslot/.test(miss));
  ok('teacher.csv is not mistaken for teach.csv', /teach\.csv/.test(miss) && /เห็น 3 ไฟล์/.test(miss));
  ok('nothing was sent yet', !(await p.isVisible('#sec-prep-check')));
  // 2. add the rest while still unnamed
  await p.setInputFiles('#files', all);
  await p.waitForFunction(() => document.querySelectorAll('#staged_list li').length === 7);
  ok('all 7 listed once each', true);
  ok('no missing note for a full set', await p.$eval('#staged_miss', (e) => e.hidden));
  // 3. start with an empty name: asked for the name, files kept
  await p.click('#stage_go'); await p.waitForTimeout(400);
  ok('empty name: files still kept', (await p.$$('#staged_list li')).length === 7);
  // 4. type the name, go
  await p.fill('#cname', 'smoke-staging-' + Math.random().toString(36).slice(2, 7)); await p.click('#stage_go');
  await p.waitForSelector('#sec-prep-check:not([hidden])', { timeout: 30000 });
  ok('named + started: check step shown, list emptied', await p.$eval('#staged', (e) => e.hidden));
  // 5. an impossible minimum, then the system fixes it
  await p.evaluate(async () => { const r = await fetch('/api/assistant/apply', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ actions: [{ action: 'teacher_hours', who: { all: true }, min: 30 }] }) }); await r.text(); await loadPrep(); });
  await p.click('#sec-prep-check [data-next]'); await p.waitForSelector('#merge_findings .finding', { timeout: 15000 });
  ok('impossible minimum is offered both choices', !!(await p.$('#merge_findings [data-relax]')) && !!(await p.$('#merge_findings [data-manual]')));
  await p.click('#merge_findings [data-relax]');
  await p.waitForFunction(() => !document.querySelector('#merge_findings [data-relax]'), null, { timeout: 20000 });
  ok('after "let the system fix it" the finding is gone', true);
  console.log('errors:', errs); await b.close();
})();
