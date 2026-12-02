// Browser check: the optional-settings card at step 3 (desktop and phone width), the grid-settings dialog, the header dialog.
//   TT_URL=http://127.0.0.1:8037 TT_PY=/path/to/python node tools/ui_smoke_optional.js [outdir]
const { chromium } = require('playwright'); const fs = require('fs'); const cp = require('child_process');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000', out = process.argv[2] || '/tmp/ui_opt';
  fs.mkdirSync(out, { recursive: true });
  const b = await chromium.launch(); const errs = [];
  for (const [name, vp] of [['desktop', { width: 1300, height: 900 }], ['phone', { width: 390, height: 844 }]]) {
    const p = await (await b.newContext({ viewport: vp, deviceScaleFactor: 1 })).newPage();
    p.on('pageerror', e => errs.push(e.message)); p.on('dialog', d => d.accept());
    await p.goto(base + '/'); await p.fill('#lu', 'admin'); await p.fill('#lp', process.env.TT_PASS || 'admin1234'); await p.click('#loginform button');
    await p.waitForSelector('#app:not([hidden])'); await p.waitForTimeout(1800);   // a browser with nothing open is taken to the college opened last (the page reloads once)
    await p.evaluate(() => localStorage.setItem('tt_guide_off', '1')); await p.reload(); await p.waitForSelector('#app:not([hidden])');
    const dir = '/tmp/ui_opt_files'; cp.execSync(`rm -rf ${dir} && mkdir -p ${dir} && cd ${dir} && ${process.env.TT_PY || 'python3'} -c "import sys; sys.path.insert(0,'${process.cwd()}'); from app import official; [open(n,'wb').write(d) for n,d in official.sample_files()]"`);
    await p.evaluate(() => { location.hash = '#overview'; }); await p.waitForTimeout(500); await p.fill('#cname', 'smoke-' + require('path').basename(__filename, '.js') + '-' + Math.random().toString(36).slice(2, 8)); await p.setInputFiles('#files', fs.readdirSync(dir).map(f => dir + '/' + f));
    await p.waitForSelector('#sec-prep-check:not([hidden])', { timeout: 30000 });
    await p.screenshot({ path: `${out}/${name}_step2.png`, fullPage: true });
    await p.click('#sec-prep-check [data-next]');
    await p.waitForSelector('#opt_card .optrow', { timeout: 10000 });
    await p.screenshot({ path: `${out}/${name}_step3.png`, fullPage: true });
    console.log(name, 'rows:', await p.$$eval('#opt_card .optrow', e => e.length), '| badges:', await p.$$eval('#opt_card .opt', e => e.length),
      '| title:', (await p.textContent('#opt_card h4')).replace(/\s+/g, ' ').trim());
    await p.click('[data-opt="grid"]'); await p.waitForSelector('#setdlg[open]');
    await p.selectOption('#sd_break_mode', 'custom'); await p.fill('#sd_break', '6'); await p.selectOption('#sd_cap_mode', 'custom'); await p.fill('#sd_cap', '8');
    await p.screenshot({ path: `${out}/${name}_dialog.png` });
    await p.click('#sd_save'); await p.waitForFunction(() => !document.querySelector('#setdlg').open, null, { timeout: 15000 });
    await p.waitForSelector('#opt_card .optrow');
    await p.waitForTimeout(800);
    console.log(name, 'after save:', (await p.textContent('#opt_card ul')).replace(/\s+/g, ' ').trim().slice(0, 170));
    await p.click('[data-opt="meta"]'); await p.waitForSelector('#metadlg[open]'); await p.screenshot({ path: `${out}/${name}_meta.png` });
  }
  console.log('errors:', errs); await b.close();
})();
