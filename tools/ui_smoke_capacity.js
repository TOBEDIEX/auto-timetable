// Browser check: a room list where only ONE room states a capacity must not look like a clean "passed".
//   TT_URL=http://127.0.0.1:8036 TT_PY=/path/to/python node tools/ui_smoke_capacity.js
const { chromium } = require('playwright'); const fs = require('fs'); const cp = require('child_process');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000';
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1300, height: 900 } })).newPage(); const errs = [];
  p.on('pageerror', e => errs.push(e.message)); p.on('dialog', d => d.accept());
  await p.goto(base + '/'); await p.fill('#lu', 'admin'); await p.fill('#lp', process.env.TT_PASS || 'admin1234'); await p.click('#loginform button');
  await p.waitForSelector('#app:not([hidden])'); await p.evaluate(() => localStorage.setItem('tt_guide_off', '1')); await p.reload(); await p.waitForSelector('#app:not([hidden])');
  const dir = '/tmp/ui_smoke_cap'; cp.execSync(`rm -rf ${dir} && mkdir -p ${dir} && cd ${dir} && ${process.env.TT_PY || 'python3'} -c "import sys; sys.path.insert(0,'${process.cwd()}'); from app import official; [open(n,'wb').write(d) for n,d in official.sample_files()]"`);
  const lines = fs.readFileSync(dir + '/room.csv', 'utf8').trim().split('\n');
  fs.writeFileSync(dir + '/room.csv', [lines[0] + ',capacity', lines[1] + ',1', ...lines.slice(2).map(l => l + ',')].join('\n') + '\n');
  await p.fill('#cname', 'smoke-' + require('path').basename(__filename, '.js') + '-' + Math.random().toString(36).slice(2, 8)); await p.setInputFiles('#files', fs.readdirSync(dir).map(f => dir + '/' + f));
  await p.waitForSelector('#sec-prep-check:not([hidden])', { timeout: 30000 });
  await p.click('#sec-prep-check [data-next]'); await p.click('#sec-prep-merge [data-next]'); await p.click('#go');
  await p.waitForSelector('#grid td.cls', { timeout: 90000 });
  await p.click('#menu a[data-v="report"]', { force: true }); await p.waitForTimeout(300);
  const row = (await p.$$eval('#checks .check', e => e.map(x => x.textContent.replace(/\s+/g, ' ').trim()))).find(t => t.includes('ห้องจุพอ'));
  console.log('room check row :', row);
  console.log('plain "ผ่าน" (should be false):', /^ผ่าน/.test(row || ''));
  const card = (await p.textContent('#tests4')).replace(/\s+/g, ' ');
  console.log('test card      :', card.slice(card.indexOf('ผ่านเงื่อนไข'), card.indexOf('ผ่านเงื่อนไข') + 150));
  console.log('errors:', errs); await b.close();
})();
