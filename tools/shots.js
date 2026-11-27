// Takes the screenshots in screenshots/ (the guide's pictures) from a running server, using the demonstration data.
//   TT_URL=http://127.0.0.1:8037 TT_PY=python node tools/shots.js
const { chromium } = require('playwright'); const fs = require('fs');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000', out = 'screenshots';
  const files = fs.readdirSync('docs/demo-data/paper_set').map(f => 'docs/demo-data/paper_set/' + f);
  const b = await chromium.launch();
  const mk = async (vp, dark) => {
    const ctx = await b.newContext({ viewport: vp, deviceScaleFactor: 1 }); const p = await ctx.newPage();
    p.on('dialog', d => d.accept());
    await p.goto(base + '/'); await p.fill('#lu', 'admin'); await p.fill('#lp', process.env.TT_PASS || 'admin1234'); await p.click('#loginform button');
    await p.waitForSelector('#app:not([hidden])'); await p.evaluate((d) => { localStorage.setItem('tt_guide_off', '1'); if (d) localStorage.setItem('tt-theme', 'dark'); }, !!dark);
    await p.reload(); await p.waitForSelector('#app:not([hidden])');
    await p.addStyleTag({ content: '#toast{display:none!important}' });   // a toast would cover the picture
    return p;
  };
  const hideBanner = (p) => p.addStyleTag({ content: '.sec-banner,#secbanner,.banner{display:none!important}' });
  const desk = { width: 1440, height: 900 };
  let p = await mk(desk);
  await p.waitForTimeout(800); await p.screenshot({ path: `${out}/ui_overview_empty.png` });
  await p.addStyleTag({ content: '#toast{display:none!important}' });
  await p.fill('#cname', 'smoke-' + require('path').basename(__filename, '.js') + '-' + Math.random().toString(36).slice(2, 8)); await p.setInputFiles('#files', files);
  await p.waitForSelector('#sec-prep-check:not([hidden])', { timeout: 30000 });
  await p.waitForSelector('#chk_clean .okpanel'); await p.waitForTimeout(500);
  await p.screenshot({ path: `${out}/ui_step2_clean.png`, fullPage: true });
  await p.click('#sec-prep-check [data-next]'); await p.waitForSelector('#opt_card .optrow'); await p.waitForTimeout(500);
  await p.screenshot({ path: `${out}/ui_step3_optional.png`, fullPage: true });
  await p.click('#sec-prep-merge [data-next]'); await p.waitForTimeout(500);
  await p.screenshot({ path: `${out}/ui_step4_conditions.png`, fullPage: true });
  await p.click('#go'); await p.waitForSelector('#grid td.cls', { timeout: 120000 });
  await p.waitForTimeout(1500); await p.screenshot({ path: `${out}/ui_schedule.png` });
  await p.click('#subnav button[data-s="report"]'); await p.waitForTimeout(1500); await p.screenshot({ path: `${out}/ui_report.png`, fullPage: true });
  await p.goto(base + '/#overview'); await p.waitForTimeout(1800); await p.screenshot({ path: `${out}/ui_overview.png` });
  // phone and dark: the same college, opened in two more browsers
  const cid = await p.evaluate(() => sessionStorage.getItem('tt_college'));
  const same = async (x) => { await x.evaluate((id) => sessionStorage.setItem('tt_college', id), cid); };
  const m = await mk({ width: 390, height: 844 }); await same(m); await m.goto(base + '/#schedule'); await m.reload(); await m.waitForSelector('#grid td.cls', { timeout: 30000 }); await m.waitForTimeout(1200);
  await m.screenshot({ path: `${out}/ui_mobile.png`, fullPage: true });
  const d = await mk(desk, true); await same(d); await d.goto(base + '/#schedule'); await d.reload(); await d.waitForSelector('#grid td.cls', { timeout: 30000 }); await d.waitForTimeout(1200);
  await d.screenshot({ path: `${out}/ui_dark.png` });
  await b.close(); console.log('done');
})();
