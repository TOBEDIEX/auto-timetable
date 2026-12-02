// Browser check: the PDF is shown in a window and only downloaded on the button; the template links work; the priority explanation shows.
//   TT_URL=http://127.0.0.1:8037 TT_PY=/path/to/python node tools/ui_smoke_preview.js   (fresh data dir)
const { chromium } = require('playwright'); const fs = require('fs'); const cp = require('child_process');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000', py = process.env.TT_PY || 'python3';
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1300, height: 900 }, acceptDownloads: true })).newPage(); const errs = [];
  p.on('pageerror', (e) => errs.push(e.message)); p.on('dialog', (d) => d.accept());
  const ok = (m, v) => console.log(m.padEnd(60), v ? 'ok' : 'FAIL');
  await p.goto(base + '/'); await p.fill('#lu', 'admin'); await p.fill('#lp', process.env.TT_PASS || 'admin1234'); await p.click('#loginform button');
  await p.waitForSelector('#app:not([hidden])'); await p.evaluate(() => localStorage.setItem('tt_guide_off', '1')); await p.reload(); await p.waitForSelector('#app:not([hidden])');
  // templates on the home page
  const links = await p.$$eval('.hero-template a', (a) => a.map((x) => x.getAttribute('href')));
  ok('3 template links on the home page', links.length === 3);
  for (const h of links) { const r = await p.evaluate(async (u) => { const x = await fetch(u); return [x.status, (await x.blob()).size]; }, h); ok('template ' + h + ' downloads', r[0] === 200 && r[1] > 500); }
  // data + run
  const dir = '/tmp/ui_smoke_preview'; cp.execSync(`rm -rf ${dir} && mkdir -p ${dir} && cd ${dir} && ${py} -c "import sys; sys.path.insert(0,'${process.cwd()}'); from app import sample; [open(n,'wb').write(d) for n,d in sample.sample_files('small')]"`);
  await p.fill('#cname', 'smoke-preview-' + Math.random().toString(36).slice(2, 7)); await p.setInputFiles('#files', fs.readdirSync(dir).map((f) => dir + '/' + f));
  await p.waitForSelector('#sec-prep-check:not([hidden])', { timeout: 30000 });
  await p.click('#sec-prep-check [data-next]'); await p.waitForSelector('#sec-prep-merge:not([hidden])');
  await p.click('#sec-prep-merge [data-next]'); await p.waitForSelector('#sec-settings:not([hidden])');
  const rb = await p.$('#rulesbox summary'); await rb.click();
  ok('priority list has 4 levels', (await p.$$('#rulesbox .prio li')).length === 4);
  ok('neatness weights are listed', /\(\d+\)/.test(await p.textContent('#softlist')));
  ok('four factors explained', (await p.$$('#rulesbox .factors tr')).length === 5);
  await p.click('#go'); await p.waitForSelector('#grid td.cls', { timeout: 90000 });
  // the preview
  await p.click('#toexport'); await p.waitForSelector('#sec-export:not([hidden])'); await p.waitForTimeout(500); await p.click('#xpdf');
  await p.waitForSelector('#pvdlg[open]'); await p.waitForSelector('#pv_dl:not([hidden])', { timeout: 30000 });
  const pdf = await p.evaluate(async () => { const u = document.getElementById('pv_dl').href, r = await fetch(u), b = new Uint8Array(await (await r.blob()).arrayBuffer()); return [u.slice(0, 5), String.fromCharCode(...b.slice(0, 4)), b.length, document.getElementById('pv_frame').getAttribute('src').slice(0, 5)]; });
  ok('preview is a blob PDF (%PDF)', pdf[0] === 'blob:' && pdf[1] === '%PDF' && pdf[2] > 2000);
  ok('the window shows it (iframe src) and offers download', pdf[3] === 'blob:' && !(await p.$eval('#pv_tab', (e) => e.hidden)));
  const dl = await Promise.all([p.waitForEvent('download'), p.click('#pv_dl')]);
  console.log('   file name:', dl[0].suggestedFilename(), '| attr:', await p.$eval('#pv_dl', (e) => e.getAttribute('download'))); ok('download only on the button: file name', /^timetable_(group|teacher|room).*\.pdf$/.test(dl[0].suggestedFilename()));
  await p.click('#pv_close'); ok('close hides the window', !(await p.$eval('#pvdlg', (e) => e.open)));
  await p.click('#xpdfall'); await p.waitForSelector('#pv_dl:not([hidden])', { timeout: 30000 }); ok('"all" preview works too', true);
  await p.click('#pv_close');
  console.log('errors:', errs); await b.close();
})();
