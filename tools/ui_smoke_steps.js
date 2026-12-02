// Browser check of the step bar and the file dialog (run against a server started with an EMPTY data dir):
//   TT_DATA_DIR=/tmp/fd uvicorn app.main:app --port 8037 ; TT_URL=http://127.0.0.1:8037 node tools/ui_smoke_steps.js [m|d] [screenshot-prefix]
// Checks: locked steps cannot be opened, back is always possible, a cell edit is saved and never rendered as HTML.
const { chromium, devices } = require('playwright');
(async () => {
  const mobile = process.argv[2] === 'm', out = process.argv[3] || '/tmp/ui_steps', base = process.env.TT_URL || 'http://127.0.0.1:8000';
  const b = await chromium.launch(); const ctx = await b.newContext(mobile ? { ...devices['Pixel 7'], colorScheme: 'dark' } : { viewport: { width: 1300, height: 900 } });
  const p = await ctx.newPage(); const errs = []; p.on('pageerror', e => errs.push(e.message)); p.on('dialog', d => d.accept());
  const on = () => p.$$eval('#stepper li.on', e => e.map(x => x.dataset.n).join(','));
  const locked = () => p.$$eval('#stepper li.locked', e => e.map(x => x.dataset.n).join(','));
  const click = async n => { if (n === 6) { await p.click('#menu a[data-v="timetable"]', { force: true }); await p.waitForTimeout(500); await p.click('#exportmenu summary'); await p.waitForTimeout(400); return; } await p.click(`#menu a[data-v="${({1:'upload',2:'check',3:'merge',4:'conditions',5:'timetable',6:'export'})[n]}"]`, { force: true }); await p.waitForTimeout(700); };
  await p.goto(base + '/'); await p.fill('#lu', 'admin'); await p.fill('#lp', 'admin1234'); await p.click('#loginform button');
  await p.waitForSelector('#app:not([hidden])'); await p.evaluate(() => { localStorage.setItem('tt_guide_off', '1'); return fetch('/api/import/commit', { method: 'POST' }).catch(() => 0); });
  await p.reload(); await p.waitForSelector('#app:not([hidden])'); await p.waitForTimeout(800);
  console.log('A no data: locked =', await locked());
  await click(2); console.log('  click 2 -> on', await on(), '(want 1: refused)', '| toast:', (await p.textContent('#toast')).slice(0, 40));
  await p.evaluate(() => fetch('/api/auto/sample/small?start=false')); await p.goto(base + '/#schedule'); await p.reload(); await p.waitForTimeout(1500);
  console.log('B data, no timetable: on', await on(), 'locked', await locked());
  await click(5); console.log('  click 5 -> on', await on(), '(want 4: refused)');
  await click(3); console.log('  click 3 -> on', await on(), 'merge visible', await p.isVisible('#sec-prep-merge'));
  await click(2); console.log('  click 2 -> on', await on(), 'check visible', await p.isVisible('#sec-prep-check'));
  await p.screenshot({ path: out + '-step2.png' });
  // dialogs
  await p.click('#chk_files .filesok summary');   // the files that read fine are one folded line
  await p.click('#chk_files [data-act="pv"]'); await p.waitForTimeout(200);
  await p.click('#chk_files [data-act="all"]'); await p.waitForSelector('#filedlg[open]'); await p.waitForTimeout(400);
  await p.screenshot({ path: out + '-view.png' });
  await p.click('#fd_mode'); await p.waitForTimeout(300);
  const first = await p.$('#fd_table tbody tr:nth-child(2) td.v input'); await first.fill('<img src=x onerror=window.__xss=1>แก้ไข');
  await p.screenshot({ path: out + '-edit.png' });
  await p.click('#fd_save'); await p.waitForTimeout(2500);
  console.log('C after save: dialog open?', await p.evaluate(() => document.querySelector('#filedlg').open), '| on', await on(), '| xss flag', await p.evaluate(() => window.__xss || 0),
    '| edited pill', await p.isVisible('#chk_files .pill'));
  await p.click('#sec-prep-check [data-next]'); await p.click('#sec-prep-merge [data-next]'); await p.waitForTimeout(500);
  await p.click('#go'); await p.waitForSelector('#grid td.cls', { timeout: 120000 }); await p.waitForTimeout(1500);
  console.log('D timetable: on', await on(), 'locked', await locked());
  await click(2); console.log('  back to 2 -> on', await on(), 'grid hidden', !(await p.isVisible('#sec-grid')), 'check visible', await p.isVisible('#sec-prep-check'));
  await click(3); console.log('  3 ->', await on());
  await click(4); console.log('  4 -> on', await on(), 'settings visible', await p.isVisible('#sec-settings'), 'check hidden', !(await p.isVisible('#sec-prep-check')));
  await click(5); console.log('  5 -> on', await on(), 'grid visible', await p.isVisible('#sec-grid'));
  await click(6); console.log('  6 -> on', await on(), 'export open', await p.evaluate(() => document.querySelector('#exportmenu').open));
  await click(1); console.log('  1 -> hash', await p.evaluate(() => location.hash), 'on', await on());
  await click(5); console.log('  5 from overview -> hash', await p.evaluate(() => location.hash), 'on', await on());
  await p.screenshot({ path: out + '-final.png' });
  console.log('errors:', errs); await b.close();
})();
