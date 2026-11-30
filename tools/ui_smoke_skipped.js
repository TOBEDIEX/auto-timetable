// Browser check: a registration row that points at a subject that does not exist must never be shown as "complete".
//   TT_URL=http://127.0.0.1:8034 node tools/ui_smoke_skipped.js
const { chromium } = require('playwright'); const fs = require('fs'); const cp = require('child_process');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000';
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1300, height: 900 } })).newPage(); const errs = [];
  p.on('pageerror', e => errs.push(e.message)); p.on('dialog', d => d.accept());
  await p.goto(base + '/'); await p.fill('#lu', 'admin'); await p.fill('#lp', process.env.TT_PASS || 'admin1234'); await p.click('#loginform button');
  await p.waitForSelector('#app:not([hidden])'); await p.evaluate(() => localStorage.setItem('tt_guide_off', '1')); await p.reload(); await p.waitForSelector('#app:not([hidden])');
  const dir = '/tmp/ui_smoke_set'; cp.execSync(`rm -rf ${dir} && mkdir -p ${dir} && cd ${dir} && ${process.env.TT_PY || 'python3'} -c "import sys; sys.path.insert(0,'${process.cwd()}'); from app import official; [open(n,'wb').write(d) for n,d in official.sample_files()]"`);
  fs.appendFileSync(dir + '/register.csv', 'G1,UNKNOWN1\n');
  await p.fill('#cname', 'smoke-' + require('path').basename(__filename, '.js') + '-' + Math.random().toString(36).slice(2, 8)); await p.setInputFiles('#files', fs.readdirSync(dir).map(f => dir + '/' + f));
  await p.waitForSelector('#sec-prep-check:not([hidden])', { timeout: 30000 });
  console.log('step 2 red finding:', await p.$$eval('#chk_findings .finding .st.error', e => e.length) > 0);
  await p.click('#sec-prep-check [data-next]'); await p.click('#sec-prep-merge [data-next]'); await p.waitForTimeout(300);
  console.log('step 4 warning shown:', await p.isVisible('#blockwarn'));
  await p.click('#go');                                            // the confirm dialog is accepted above
  await p.waitForSelector('#grid td.cls', { timeout: 90000 }); await p.waitForTimeout(500);
  const chips = (await p.textContent('#sum')).replace(/\s+/g, ' ');
  console.log('summary chips:', chips.slice(0, 160));
  console.log('says complete (should be false):', /วางครบ/.test(chips));
  await p.click('#menu a[data-v="report"]', { force: true }); await p.waitForTimeout(300);
  const card = (await p.textContent('#tests4')).replace(/\s+/g, ' ');
  console.log('test card:', card.slice(card.indexOf('ชั่วโมง'), card.indexOf('ชั่วโมง') + 130));
  await p.evaluate(() => { location.hash = '#overview'; }); await p.waitForTimeout(700);
  console.log('home state:', (await p.textContent('#cur_state')).replace(/\s+/g, ' '));
  console.log('errors:', errs); await b.close();
})();
