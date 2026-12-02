// Browser check: a repeated code is shown clearly on the check page, and "compare" lays every row of the repeat side by side.
//   TT_URL=http://127.0.0.1:8037 node tools/ui_smoke_dups.js
const { chromium } = require('playwright'); const fs = require('fs'); const cp = require('child_process');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000';
  const dir = '/tmp/ui_dups_data'; cp.execSync(`rm -rf ${dir} && mkdir -p ${dir} && cd ${dir} && ${process.env.TT_PY || 'python3'} -c "
import sys; sys.path.insert(0,'${process.cwd()}')
from app import official
f = dict(official.sample_files())
r = f['room.csv'].decode('utf-8-sig').splitlines()
r += [r[2], r[2].split(',')[0] + ',ชื่ออื่น']   # the third line twice: once identical, once with another name
f['room.csv'] = ('\\n'.join(r) + '\\n').encode('utf-8-sig')
[open(n,'wb').write(d) for n,d in f.items()]"`);
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1300, height: 900 } })).newPage(); const errs = []; let bad = 0;
  p.on('pageerror', e => errs.push(e.message));
  const ok = (name, cond, extra) => { console.log((cond ? 'ok      ' : 'FAILED  ') + name + (extra ? '  ' + extra : '')); if (!cond) bad++; };
  await p.goto(base + '/'); await p.fill('#lu', 'admin'); await p.fill('#lp', process.env.TT_PASS || 'admin1234'); await p.click('#loginform button');
  await p.waitForSelector('#app:not([hidden])'); await p.evaluate(() => { localStorage.setItem('tt_guide_off', '1'); sessionStorage.setItem('tt_warn_off', '1'); }); await p.reload(); await p.waitForSelector('#app:not([hidden])');
  await p.evaluate(() => { location.hash = '#overview'; }); await p.waitForTimeout(500); await p.fill('#cname', 'ห้องซ้ำ'); await p.setInputFiles('#files', fs.readdirSync(dir).map(f => `${dir}/${f}`));
  await p.waitForSelector('#sec-prep-check:not([hidden])', { timeout: 30000 }); await p.waitForSelector('.note.dupalert', { timeout: 15000 });
  ok('the repeat is a boxed alert, not a plain note', (await p.textContent('.note.dupalert')).includes('พบรหัสซ้ำ') && /แถว \d+/.test(await p.textContent('.note.dupalert')));
  await p.screenshot({ path: '/tmp/dup_check.png' });
  await p.click('.note.dupalert .linkbtn'); await p.waitForSelector('#filedlg[open]'); await p.waitForSelector('#fd_dupcmp:not([hidden]) .dupgrp');
  const rows = await p.$$eval('#fd_dupcmp .dupgrp tbody tr', e => e.map(r => r.firstChild.textContent));
  ok('the comparison lists every row of the repeat, together', rows.length === 3 && new Set(rows).size === 3, rows.join(','));
  ok('rows that differ are marked', (await p.$$('#fd_dupcmp td.diff')).length >= 2);
  ok('the whole table is hidden while comparing', await p.isHidden('#fd_table'));
  await p.screenshot({ path: '/tmp/dup_compare.png' });
  await p.click('#fd_dupcmp tbody tr:nth-child(3) .rowbtn'); await p.waitForSelector('#fd_table tr.focus');
  ok('"go to row" shows the table at that row, every repeated row coloured', (await p.$$('#fd_table tr.dup')).length === 3 && await p.isVisible('#fd_table'));
  await p.screenshot({ path: '/tmp/dup_table.png' });
  await p.click('#fd_dupview'); await p.waitForSelector('#fd_dupcmp:not([hidden])'); await p.click('#fd_dupview'); await p.waitForSelector('#fd_table', { state: 'visible' });
  ok('the button toggles between the two views', true);
  ok('no errors in the browser', errs.length === 0, errs.join(' | ')); console.log('errors:', JSON.stringify(errs));
  await b.close(); process.exit(bad ? 1 : 0);
})();
