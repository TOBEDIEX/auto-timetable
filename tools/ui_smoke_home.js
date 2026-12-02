// Browser check of the home page: college name is required, each college is kept, can be reopened, and a repeated name asks first.
//   (needs an EMPTY data folder: it counts colleges)  TT_DATA_DIR=/tmp/fd uvicorn app.main:app --port 8037 ; TT_URL=http://127.0.0.1:8037 node tools/ui_smoke_home.js [screenshot-prefix]
const { chromium, devices } = require('playwright');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000', out = process.argv[2] || '/tmp/ui_home';
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1300, height: 900 } })).newPage(); const errs = [];
  p.on('pageerror', e => errs.push(e.message));
  const A = 'วิทยาลัยเทคนิคเชียงใหม่', B = 'วิทยาลัยการอาชีพบ้านไผ่';
  const list = () => p.evaluate(async () => (await (await fetch('/api/colleges', { headers: { 'X-College': sessionStorage.getItem('tt_college') || '' } })).json()).colleges.map(c => [c.name, c.summary.groups, c.summary.courses]));
  const ok = (label, v) => console.log(label.padEnd(46), v === true ? 'ok' : v === false ? 'FAIL' : v);
  await p.goto(base + '/'); await p.fill('#lu', 'admin'); await p.fill('#lp', process.env.TT_PASS || 'admin1234'); await p.click('#loginform button');
  await p.waitForSelector('#app:not([hidden])'); await p.evaluate(() => localStorage.setItem('tt_guide_off', '1')); await p.reload(); await p.waitForSelector('#app:not([hidden])');
  ok('menu says นำเข้าข้อมูล and has the home page, never ภาพรวม', (await p.textContent('#menu')).includes('นำเข้าข้อมูล') && (await p.textContent('#menu')).includes('หน้าแรก') && !/ภาพรวม/.test(await p.textContent('#menu')));
  ok('empty state shown', await p.$eval('#colempty', e => !e.hidden));
  await p.click('[data-sample="small"]'); await p.waitForTimeout(600);
  ok('no name: refused, nothing created', (await list()).length === 0 && await p.evaluate(() => document.activeElement.id === 'cname'));
  await p.fill('#cname', A); await p.click('[data-sample="small"]'); await p.waitForSelector('#grid, #sec-prep-check:not([hidden])', { timeout: 30000 });
  await p.goto(base + '/#colleges'); await p.reload(); await p.waitForSelector('#collist .ccard');
  ok('college A saved and open', (await p.$$eval('#collist .ccard.active h3', e => e.map(x => x.textContent))).join() === A);
  await p.evaluate(() => { sessionStorage.removeItem('tt_college'); document.cookie = 'tt_college=; Path=/; Max-Age=0'; }); await p.reload(); await p.waitForSelector('#hc_name'); await p.waitForTimeout(600);
  // a browser with nothing open comes back to the college it opened last (its home page), not to a list
  const un = [(await p.$$eval('#ho_list .ccard', e => e.length)) + 1, true, true, await p.$eval('#cname', e => e.value)];
  ok('a new tab opens the home page of the college opened last', (await p.evaluate(() => document.body.dataset.page)) === 'home' && (await p.$eval('#hc_name', e => e.textContent)) === A && un[0] === 1); console.log('   ', JSON.stringify(un));
  await p.click('#menu a[data-v="upload"]', { force: true }); await p.waitForTimeout(500); await p.fill('#cname', B); await p.click('[data-sample="medium"]'); await p.waitForSelector('#sec-prep-check:not([hidden]), #grid', { timeout: 40000 });
  await p.goto(base + '/#colleges'); await p.reload(); await p.waitForSelector('#collist .ccard.active');
  const two = await list(); ok('two colleges kept, different data', two.length === 2 && two[0][1] !== two[1][1]); console.log('   ', JSON.stringify(two));
  await p.screenshot({ path: out + '_two.png' });
  await Promise.all([p.waitForEvent('load'), p.click('#collist .ccard:not(.active) [data-open]')]); await p.waitForTimeout(1800);
  ok('opening a college lands where its work is, not on a list', !['overview', 'colleges'].includes(await p.evaluate(() => document.body.dataset.page)));
  await p.click('#menu a[data-v="colleges"]', { force: true }); await p.waitForSelector('#collist .ccard.active'); await p.waitForTimeout(400);   // opening reloads the page
  const act = await p.$eval('#collist .ccard.active h3', e => e.textContent); ok('open the other one', act === A);
  ok('name box follows the open college', await p.$eval('#cname', e => e.value) === A);
  ok('summary tiles belong to A', await p.$eval('#s_groups', e => e.textContent) === '6');
  await p.click('#menu a[data-v="upload"]', { force: true }); await p.waitForTimeout(500);
  // same name -> asks; cancel changes nothing
  await p.click('[data-sample="medium"]'); await p.waitForSelector('#dupdlg[open]');
  ok('duplicate name warns about losing data', (await p.textContent('#dup_warn')).includes('หายไป'));
  await p.screenshot({ path: out + '_dup.png' }); await p.click('#dup_cancel'); await p.waitForTimeout(500);
  const after = await list(); ok('cancel: nothing changed', JSON.stringify(after) === JSON.stringify(two));
  // a near name -> "same college?"
  await p.fill('#cname', 'เทคนิคเชียงใหม่'); await p.click('[data-sample="small"]'); await p.waitForSelector('#simdlg[open]');
  ok('similar name asks if it is the same', (await p.textContent('#sim_info')).includes(A)); await p.screenshot({ path: out + '_sim.png' });
  await p.click('#sim_actions [data-v=""]'); await p.waitForTimeout(400); ok('cancel the question: nothing created', (await list()).length === 2);
  // replace
  await p.fill('#cname', A); await p.click('[data-sample="medium"]'); await p.waitForSelector('#dupdlg[open]'); await p.click('#dup_replace');
  await p.waitForSelector('#sec-prep-check:not([hidden]), #grid', { timeout: 40000 });
  const rep = await list(); const a = rep.find(r => r[0] === A), bb = rep.find(r => r[0] === B);
  ok('replace: A has the new data, B untouched, still 2', rep.length === 2 && a[1] !== 6 && bb[1] === two.find(r => r[0] === B)[1]);
  // download the originals, then delete B (typing the name is required)
  await p.goto(base + '/#colleges'); await p.reload(); await p.waitForSelector('#collist .ccard');
  const dl = await p.$$eval('#collist .ccard', cs => cs.map(c => [c.querySelector('h3').textContent, c.querySelector('a[download]').getAttribute('href')]));
  const bl = dl.find(x => x[0] === B)[1]; const code = await p.evaluate(async u => (await fetch(u)).status, bl); ok('originals download as a zip', code === 200);
  await p.click(`#collist .ccard:has(h3:text-is("${B}")) summary`); await p.click(`#collist .ccard:has(h3:text-is("${B}")) [data-del]`); await p.waitForSelector('#deldlg[open]'); await p.screenshot({ path: out + '_delete.png' });
  ok('delete is locked until the name is typed', await p.$eval('#del_go', e => e.disabled));
  await p.fill('#del_confirm', 'ชื่ออื่น'); ok('wrong name keeps it locked', await p.$eval('#del_go', e => e.disabled));
  await p.fill('#del_confirm', B); ok('right name unlocks', !(await p.$eval('#del_go', e => e.disabled)));
  await p.click('#del_go'); await p.waitForTimeout(1500);
  const left = await list(); ok('B deleted, A still there', left.length === 1 && left[0][0] === A);
  // an incomplete set first, then only the missing file under the same name: no "data will be lost" question (nothing exists yet)
  const fs = require('fs'), cp = require('child_process'), dir = '/tmp/ui_home_partial';
  cp.execSync(`rm -rf ${dir} && mkdir -p ${dir}/a ${dir}/b && ${process.env.TT_PY || 'python3'} -c "
import sys; sys.path.insert(0,'${process.cwd()}')
from app import official
for n, d in official.sample_files():
    open('${dir}/' + ('b' if n == 'register.csv' else 'a') + '/' + n, 'wb').write(d)"`);
  const C = 'วิทยาลัยส่งไฟล์ทีละส่วน';
  await p.goto(base + '/#colleges'); await p.reload(); await p.waitForSelector('#collist .ccard');
  await p.click('#menu a[data-v="upload"]', { force: true }); await p.waitForTimeout(500); await p.fill('#cname', C); await p.setInputFiles('#files', fs.readdirSync(dir + '/a').map(f => dir + '/a/' + f)); await p.waitForFunction(() => /ขาด|register/.test(document.querySelector('#toast').textContent), null, { timeout: 20000 });
  ok('incomplete set: told what is missing', true);
  await p.waitForTimeout(500); await p.goto(base + '/#colleges'); await p.reload(); await p.waitForSelector('#collist .ccard'); await p.waitForTimeout(500);
  await p.click('#menu a[data-v="upload"]', { force: true }); await p.waitForTimeout(500); await p.fill('#cname', C); await p.setInputFiles('#files', fs.readdirSync(dir + '/b').map(f => dir + '/b/' + f));
  await p.waitForSelector('#sec-prep-check:not([hidden])', { timeout: 30000 });
  ok('the missing file completes it, no replace question', !(await p.$eval('#dupdlg', e => e.open)) && (await list()).some(r => r[0] === C && r[1] > 0));
  console.log('errors:', errs);
  await b.close();
})();
