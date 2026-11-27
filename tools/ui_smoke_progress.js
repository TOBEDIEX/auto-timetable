// Browser check: the please-wait pop-up while a file is read, no quality menu, the plain-language "what is happening" line and a
// progress bar that keeps moving while a timetable is made, and the colour-coded step-2 panels.
//   TT_URL=http://127.0.0.1:8037 node tools/ui_smoke_progress.js [files-dir] [screenshot-prefix]
const { chromium } = require('playwright'); const fs = require('fs');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000', dir = process.argv[2] || '/tmp/paperfiles', out = process.argv[3] || '/tmp/ui_progress';
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1300, height: 900 } })).newPage(); const errs = []; p.on('pageerror', e => errs.push(e.message)); p.on('dialog', d => d.accept());
  await p.goto(base + '/'); await p.fill('#lu', 'admin'); await p.fill('#lp', process.env.TT_PASS || 'admin1234'); await p.click('#loginform button');
  await p.waitForSelector('#app:not([hidden])'); await p.evaluate(() => localStorage.setItem('tt_guide_off', '1')); await p.reload(); await p.waitForSelector('#app:not([hidden])');
  console.log('quality menu on the upload page:', await p.$('#qualityopt') ? 'STILL THERE' : 'gone', '| quality field visible in advanced:', await p.$eval('#quality', e => e.type));
  await p.route('**/api/auto/import', async r => { await new Promise(x => setTimeout(x, 4500)); r.continue(); });   // a slow upload, so the pop-up can be seen
  await p.fill('#cname', 'smoke-' + require('path').basename(__filename, '.js') + '-' + Math.random().toString(36).slice(2, 8)); await p.setInputFiles('#files', fs.readdirSync(dir).map(f => dir + '/' + f));
  await p.waitForSelector('#loadmodal[open]'); await p.waitForTimeout(2800); await p.screenshot({ path: out + '-loading.png' });
  console.log('pop-up open:', await p.evaluate(() => document.querySelector('#loadmodal').open), '| steps done/on:', await p.$$eval('#lm_steps li.done', e => e.length), await p.$$eval('#lm_steps li.on', e => e.length));
  await p.waitForSelector('#sec-prep-check:not([hidden])', { timeout: 30000 }); await p.waitForTimeout(500);
  console.log('pop-up closed after reading:', !(await p.evaluate(() => document.querySelector('#loadmodal').open)));
  await p.locator('#chk_findings').scrollIntoViewIfNeeded(); await p.addStyleTag({ content: '.bar,.toolbar,.warnbar,#stepper,.subnav{position:static!important}' });
  await p.locator('#sec-prep-check .panel').screenshot({ path: out + '-step2.png' });
  await p.click('#sec-prep-check [data-next]'); await p.click('#sec-prep-merge [data-next]'); await p.waitForTimeout(400);
  await p.click('#go'); await p.waitForSelector('#runbox2:not([hidden])');
  const widths = [], texts = new Set();
  for (let i = 0; i < 5; i++) { await p.waitForTimeout(1500); widths.push(await p.$eval('#jbar2', e => parseFloat(e.style.width))); texts.add(await p.textContent('#nowline2')); if (!(await p.$eval('#jbar2', e => e.parentElement.classList.contains('live')))) break; }
  await p.screenshot({ path: out + '-running.png' });
  console.log('bar widths while running:', widths.join(' → '), '| distinct "now" sentences:', texts.size);
  await p.waitForSelector('#grid td.cls', { timeout: 120000 });
  console.log('trace (plain words):'); for (const t of await p.$$eval('#trace2 li', e => e.slice(0, 40).map(x => x.textContent))) console.log('   ', t.slice(0, 150));
  console.log('technical words left in trace:', (await p.$$eval('#trace2 li', e => e.map(x => x.textContent).join(' '))).match(/CP-SAT|greedy|Genetic|seed|conflict|บล็อก|GA /gi) || 'none');
  console.log('errors:', errs); await b.close();
})();
