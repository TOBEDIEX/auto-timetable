// Browser check: complete files pass with a green "ผ่านอัตโนมัติ" panel and no repairs; the info panel lists what was read and not specified.
//   TT_URL=http://127.0.0.1:8037 TT_PY=/path/to/python node tools/ui_smoke_clean.js
const { chromium } = require('playwright'); const fs = require('fs'); const cp = require('child_process');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000';
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1300, height: 900 } })).newPage(); const errs = [];
  p.on('pageerror', e => errs.push(e.message)); p.on('dialog', d => d.accept());
  await p.goto(base + '/'); await p.fill('#lu', 'admin'); await p.fill('#lp', process.env.TT_PASS || 'admin1234'); await p.click('#loginform button');
  await p.waitForSelector('#app:not([hidden])'); await p.evaluate(() => localStorage.setItem('tt_guide_off', '1')); await p.reload(); await p.waitForSelector('#app:not([hidden])');
  const dir = '/tmp/ui_smoke_clean'; cp.execSync(`rm -rf ${dir} && mkdir -p ${dir} && cd ${dir} && ${process.env.TT_PY || 'python3'} -c "import sys; sys.path.insert(0,'${process.cwd()}'); from app import official; [open(n,'wb').write(d) for n,d in official.sample_files()]"`);
  await p.fill('#cname', 'smoke-' + require('path').basename(__filename, '.js') + '-' + Math.random().toString(36).slice(2, 8)); await p.setInputFiles('#files', fs.readdirSync(dir).map(f => dir + '/' + f));
  await p.waitForSelector('#sec-prep-check:not([hidden])', { timeout: 30000 });
  await p.waitForSelector('#chk_clean .okpanel', { timeout: 10000 });
  console.log('clean panel :', (await p.textContent('#chk_clean b')).trim());
  console.log('fix panel   :', (await p.textContent('#chk_fixes')).trim() || '(empty)');
  console.log('gate bar hidden (want true):', await p.$eval('#gatebar', e => e.hidden));
  await p.click('#chk_info summary');
  const t = await p.textContent('#chk_info');
  console.log('info lists  :', ['คาบพัก', 'เพดานคาบต่อวันของกลุ่ม', 'ความยาวช่วงเรียน', 'ไม่ได้ระบุ'].map(k => k + '=' + t.includes(k)).join(' | '));
  console.log('errors:', errs); await b.close();
})();
