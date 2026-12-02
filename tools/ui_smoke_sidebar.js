// Browser check of the left menu (run against a server started with an EMPTY data dir):
//   TT_DATA_DIR=/tmp/sb uvicorn app.main:app --port 8037 ; TT_URL=http://127.0.0.1:8037 node tools/ui_smoke_sidebar.js [screenshot-prefix]
// Checks: locked items refuse with a reason, every item shows its own page, old addresses still work, the page opened by an address
// without a hash is where the work is, a teacher sees no admin item, and on a phone the menu is a drawer.
const { chromium, devices } = require('playwright');
(async () => {
  const out = process.argv[2] || '/tmp/ui_side', base = process.env.TT_URL || 'http://127.0.0.1:8000';
  const b = await chromium.launch(); const errs = []; let bad = 0;
  const ok = (name, cond, extra) => { console.log((cond ? 'ok      ' : 'FAILED  ') + name + (extra ? '  ' + extra : '')); if (!cond) bad++; };
  const newPage = async (ctxOpts) => { const ctx = await b.newContext(ctxOpts); const p = await ctx.newPage(); p.on('pageerror', e => errs.push(e.message)); p.on('dialog', d => d.accept()); return p; };
  const login = async (p, user, pw) => {
    await p.goto(base + '/'); await p.fill('#lu', user); await p.fill('#lp', pw); await p.click('#loginform button');
    await p.waitForSelector('#app:not([hidden])'); await p.waitForTimeout(1800); await p.evaluate(() => localStorage.setItem('tt_guide_off', '1'));
    await p.reload(); await p.waitForSelector('#app:not([hidden])'); await p.waitForTimeout(700);
  };
  const cur = p => p.$$eval('#menu a[aria-current="page"]', e => e.map(x => x.dataset.v).join(','));
  const locked = p => p.$$eval('#menu a.locked', e => e.map(x => x.dataset.v).join(','));
  const shown = (p, sel) => p.isVisible(sel);
  const go = async (p, v) => { await p.click(`#menu a[data-v="${v}"]`, { force: true }); await p.waitForTimeout(900); };
  const toastText = p => p.evaluate(() => (document.querySelector('#toast') || {}).textContent || '');

  // ---- admin, desktop
  const p = await newPage({ viewport: { width: 1300, height: 900 } });
  await login(p, 'admin', 'admin1234');
  ok('old top menu, six-step bar and tabs are hidden', !(await shown(p, '#nav')) && !(await shown(p, '#stepper')) && !(await shown(p, '#subnav')));
  ok('the menu has the import group with three sub items', (await p.$$eval('#menu .mgroup a.sub', e => e.map(x => x.dataset.v).join(','))) === 'upload,check,merge');
  ok('no data: only "upload" is open', (await locked(p)) === 'check,merge,conditions,generate,timetable,find,report,export', await locked(p));
  ok('no data: the page is upload', (await cur(p)) === 'upload' && (await shown(p, '#overview')));
  await go(p, 'check');
  ok('locked item refuses and says why', (await cur(p)) === 'upload' && /ยังไม่มีข้อมูล/.test(await toastText(p)));
  await p.screenshot({ path: out + '-1-upload.png' });

  await p.evaluate(() => fetch('/api/auto/sample/small?start=false')); await p.goto(base + '/#schedule'); await p.reload(); await p.waitForTimeout(1500);
  ok('data, no timetable: timetable items locked', (await locked(p)) === 'timetable,find,report,export', await locked(p));
  await go(p, 'check');
  ok('check shows the file check', (await cur(p)) === 'check' && (await shown(p, '#sec-prep-check')));
  await go(p, 'merge');
  ok('merge shows the merge step', (await cur(p)) === 'merge' && (await shown(p, '#sec-prep-merge')));
  await go(p, 'conditions');
  ok('before the first timetable, conditions and start are one short page', (await shown(p, '#sec-settings')) && (await shown(p, '#go')) && (await shown(p, '#ai_text')));
  await go(p, 'timetable');
  ok('timetable is refused with a reason', (await cur(p)) !== 'timetable' && /ยังไม่มีตาราง/.test(await toastText(p)));
  await p.screenshot({ path: out + '-2-conditions.png' });
  await p.click('#go'); await p.waitForSelector('#grid td.cls', { timeout: 180000 }); await p.waitForTimeout(1500);

  // ---- admin with a timetable
  ok('timetable made: nothing is locked', (await locked(p)) === '', await locked(p));
  ok('after generating the page is the timetable', (await cur(p)) === 'timetable' && (await shown(p, '#sec-grid')), await cur(p));
  await go(p, 'find');
  ok('find', (await cur(p)) === 'find' && (await shown(p, '#sec-find')) && !(await shown(p, '#sec-grid')));
  await go(p, 'report');
  ok('report', (await cur(p)) === 'report' && (await shown(p, '#sec-report')));
  await p.screenshot({ path: out + '-3-report.png' });
  await go(p, 'export');
  ok('export is a page of its own (not the timetable)', (await cur(p)) === 'export' && (await shown(p, '#sec-export')) && !(await shown(p, '#sec-grid')));
  await go(p, 'timetable');
  ok('timetable again leaves the export page', (await cur(p)) === 'timetable' && (await shown(p, '#sec-grid')) && !(await shown(p, '#sec-export')));
  await p.screenshot({ path: out + '-4-timetable.png' });
  await go(p, 'conditions');
  ok('conditions: chat only, no start button', (await cur(p)) === 'conditions' && (await shown(p, '#ai_text')) && !(await shown(p, '#go')));
  await p.screenshot({ path: out + '-5-conditions.png' });
  await go(p, 'generate');
  ok('generate: start button only, no chat', (await cur(p)) === 'generate' && (await shown(p, '#go')) && !(await shown(p, '#ai_text')));
  await p.screenshot({ path: out + '-6-generate.png' });
  await go(p, 'upload');
  ok('upload', (await cur(p)) === 'upload' && (await shown(p, '#overview')) && (await shown(p, '#import')));
  ok('upload page has the form and no college list', !(await shown(p, '#collist')) && (await shown(p, '#drop')));
  await go(p, 'colleges');
  ok('colleges page has the list and no upload form', (await cur(p)) === 'colleges' && (await shown(p, '#colleges')) && (await shown(p, '#collist')) && !(await shown(p, '#drop')) && !(await shown(p, '#overview')));
  await go(p, 'manual');
  ok('manual', (await cur(p)) === 'manual' && (await shown(p, '#manual')));
  await go(p, 'admin');
  ok('admin page', (await cur(p)) === 'admin' && (await shown(p, '#admin')));
  for (const [h, want, sec] of [['#overview', 'upload', '#overview'], ['#schedule', null, '#schedule'], ['#manual', 'manual', '#manual'], ['#admin', 'admin', '#admin']]) {
    await p.goto(base + '/' + h); await p.reload(); await p.waitForTimeout(1200);
    ok('old address ' + h + ' still works', (await shown(p, sec)) && (want === null || (await cur(p)) === want));
  }
  await p.goto(base + '/'); await p.reload(); await p.waitForTimeout(1800);
  ok('address with no hash opens the home page of the open college', (await p.evaluate(() => document.body.dataset.page)) === 'home' && (await shown(p, '#hcollege')) && (await cur(p)) === 'home', await cur(p));

  // ---- a teacher sees no admin item
  const acc = await p.evaluate(() => fetch('/api/loginhint').then(r => r.json()).catch(() => ({})));
  const t = (acc.accounts || {}).teacher;
  if (t) {
    const q = await newPage({ viewport: { width: 1300, height: 900 } });
    await login(q, 'teacher', t);
    const vis = await q.$$eval('#menu a[data-v]', e => e.filter(x => x.offsetParent !== null).map(x => x.dataset.v).join(','));
    ok('teacher menu', vis === 'home,colleges,timetable,find,report,export,manual', vis);
    ok('teacher has the colleges menu and no admin page', vis.includes('colleges') && !vis.includes('admin'));
    await q.goto(base + '/#overview'); await q.reload(); await q.waitForTimeout(1200);
    ok('the upload address sends a teacher to the home page', (await q.evaluate(() => location.hash)) === '#home' || (await q.evaluate(() => location.hash)) === '#colleges' || (await cur(q)) === 'colleges' || (await cur(q)) === 'timetable');
    await q.close();
  } else console.log('skip    teacher check (default passwords not listed)');

  // ---- phone: the menu is a drawer
  const m = await newPage({ ...devices['Pixel 7'] });
  await login(m, 'admin', 'admin1234');
  ok('colleges exist but none is open here: the home page of the college opened last opens', (await m.evaluate(() => document.body.dataset.page)) === 'home');
  ok('phone: menu starts closed, burger visible', (await m.isVisible('#burger')) && !(await m.evaluate(() => document.body.classList.contains('sideopen'))));
  const off = await m.evaluate(() => document.querySelector('#side').getBoundingClientRect().right <= 2);
  ok('phone: the menu is off screen while closed', off);
  await m.click('#burger'); await m.waitForTimeout(400);
  ok('phone: burger opens the menu', await m.evaluate(() => document.querySelector('#side').getBoundingClientRect().left >= -1));
  await m.screenshot({ path: out + '-7-phone-open.png' });
  await m.click('#menu a[data-v="manual"]'); await m.waitForTimeout(900);
  ok('phone: choosing an item closes the menu', !(await m.evaluate(() => document.body.classList.contains('sideopen'))));
  ok('phone: no sideways scroll', await m.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));
  await m.screenshot({ path: out + '-8-phone-page.png' });

  console.log('errors:', JSON.stringify(errs));
  await b.close();
  process.exit(bad || errs.length ? 1 : 0);
})();
