// Browser check: a fatal problem in the files stops the page (red bar, locked steps, disabled start), and fixing the files unlocks it.
//   TT_URL=http://127.0.0.1:8037 TT_PY=/path/to/python node tools/ui_smoke_gate.js
const { chromium } = require('playwright'); const fs = require('fs'); const cp = require('child_process');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000';
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1300, height: 900 } })).newPage(); const errs = [];
  p.on('pageerror', e => errs.push(e.message)); p.on('dialog', d => d.accept());
  await p.goto(base + '/'); await p.fill('#lu', 'admin'); await p.fill('#lp', process.env.TT_PASS || 'admin1234'); await p.click('#loginform button');
  await p.waitForSelector('#app:not([hidden])'); await p.evaluate(() => localStorage.setItem('tt_guide_off', '1')); await p.reload(); await p.waitForSelector('#app:not([hidden])');
  const dir = '/tmp/ui_smoke_gate'; cp.execSync(`rm -rf ${dir} && mkdir -p ${dir} && cd ${dir} && ${process.env.TT_PY || 'python3'} -c "
import sys; sys.path.insert(0,'${process.cwd()}')
from app import official
files = dict(official.sample_files())
rows = files['register.csv'].decode('utf-8-sig').splitlines()
files['register.csv'] = ('\\n'.join([rows[0]] + [r if i < 2 else r.split(',')[0] + ',BAD-%d' % i for i, r in enumerate(rows[1:])]) + '\\n').encode()
[open(n, 'wb').write(d) for n, d in files.items()]"`);
  await p.fill('#cname', 'smoke-' + require('path').basename(__filename, '.js') + '-' + Math.random().toString(36).slice(2, 8)); await p.setInputFiles('#files', fs.readdirSync(dir).map(f => dir + '/' + f));
  await p.waitForSelector('#sec-prep-check:not([hidden])', { timeout: 30000 });
  await p.waitForSelector('#gatebar:not([hidden])', { timeout: 10000 });
  console.log('gatebar:', (await p.textContent('#gatebar')).slice(0, 90));
  console.log('chips   :', await p.$$eval('#chk_findings .wt', e => e.map(x => x.textContent.trim())));
  console.log('summary :', (await p.textContent('#chk_gate')).replace(/\s+/g, ' ').slice(0, 80));
  console.log('locked steps (want 4,5,6):', await p.$$eval('#stepper li.locked', e => e.map(x => x.dataset.n).join(',')));
  await p.click('#sec-prep-check [data-next]');   // to step 3 is fine
  await p.click('#sec-prep-merge [data-next]');   // to step 4 must be refused
  console.log('still on merge page (want true):', await p.$eval('#sec-prep-merge', e => !e.hidden));
  await p.click('#stepper li[data-n="4"] button', { force: true });
  console.log('step 4 refused, merge still shown (want true):', await p.$eval('#sec-prep-merge', e => !e.hidden));
  // the way out: edit the file (delete the wrong rows) from the dialog's own API call, then the page unlocks
  const st = await p.evaluate(async () => {
    const prep = await (await fetch('/api/prep')).json(); const i = prep.files.find(f => f.file === 'register.csv').idx;
    const pg = await (await fetch(`/api/files/${i}/table?limit=100`)).json();
    const bad = pg.rows.map((r, n) => (r[1].startsWith('BAD-') ? n : -1)).filter(n => n >= 0);
    const r = await fetch(`/api/files/${i}/table`, { method: 'PUT', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ version: pg.version, delete: bad }) });
    await afterFileEdit(); return r.status;
  });
  await p.waitForTimeout(800);
  console.log('edit status:', st, '| gatebar hidden (want true):', await p.$eval('#gatebar', e => e.hidden), '| locked steps now:', await p.$$eval('#stepper li.locked', e => e.map(x => x.dataset.n).join(',')));
  console.log('errors:', errs); await b.close();
})();
