// Browser check: adding files to a college that already has data (rows added, repeats skipped, conflicts asked once, cancel changes nothing).
//   TT_URL=http://127.0.0.1:8037 node tools/ui_smoke_append.js [screenshot-prefix]
const { chromium } = require('playwright'); const fs = require('fs'); const cp = require('child_process');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000', out = process.argv[2] || '/tmp/ui_append';
  const dir = '/tmp/ui_append_data'; cp.execSync(`rm -rf ${dir} && mkdir -p ${dir}/base ${dir}/more ${dir}/clash && cd ${dir} && ${process.env.TT_PY || 'python3'} -c "
import sys; sys.path.insert(0,'${process.cwd()}')
from app import official
f = dict(official.sample_files())
[open('base/'+n,'wb').write(d) for n,d in f.items()]
g = f['student_group.csv'].decode('utf-8-sig').splitlines(); r = f['register.csv'].decode('utf-8-sig').splitlines()
row = g[1].split(','); row[0], row[1] = 'G-NEW', 'NEWROOM'
open('more/student_group.csv','w',encoding='utf-8-sig').write(g[0]+'\\n'+','.join(row)+'\\n')
open('more/register.csv','w',encoding='utf-8-sig').write(r[0]+'\\nG-NEW,'+r[1].split(',')[1]+'\\n')
row[1] = 'OTHERNAME'
open('clash/student_group.csv','w',encoding='utf-8-sig').write(g[0]+'\\n'+','.join(row)+'\\n')"`);
  const files = (d) => fs.readdirSync(`${dir}/${d}`).map(f => `${dir}/${d}/${f}`);
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1300, height: 900 } })).newPage(); const errs = [];
  p.on('pageerror', e => errs.push(e.message));
  const ok = (label, v) => console.log(label.padEnd(50), v === true ? 'ok' : v === false ? 'FAIL' : v);
  const name = 'append-' + Math.random().toString(36).slice(2, 8);
  const info = () => p.evaluate(async () => { const h = { 'X-College': sessionStorage.getItem('tt_college') }; const d = (await (await fetch('/api/problem', { headers: h })).json()); return { groups: d.summary.groups, g: (d.data.groups.find(x => x.id === 'G-NEW') || {}).name }; });
  await p.goto(base + '/'); await p.fill('#lu', 'admin'); await p.fill('#lp', process.env.TT_PASS || 'admin1234'); await p.click('#loginform button');
  await p.waitForSelector('#app:not([hidden])'); await p.evaluate(() => localStorage.setItem('tt_guide_off', '1')); await p.reload(); await p.waitForSelector('#app:not([hidden])');
  await p.evaluate(() => { location.hash = '#overview'; }); await p.waitForTimeout(500); await p.fill('#cname', name); await p.setInputFiles('#files', files('base')); await p.waitForSelector('#sec-prep-check:not([hidden])', { timeout: 30000 });
  const n0 = (await info()).groups;
  await p.goto(base + '/#colleges'); await p.reload(); await p.waitForSelector('#collist .ccard.active');
  // 1 same files again -> nothing changes
  await p.evaluate(() => { location.hash = '#overview'; }); await p.waitForTimeout(500); await p.fill('#cname', name); await p.setInputFiles('#files', files('base')); await p.waitForSelector('#dupdlg[open]');
  ok('append button offered for an official-format college', await p.$eval('#dup_append', e => !e.hidden)); await p.screenshot({ path: out + '_dlg.png' });
  await p.click('#dup_append'); await p.waitForFunction(() => /ไม่มีอะไรเปลี่ยน/.test(document.querySelector('#toast').textContent), null, { timeout: 20000 });
  ok('same files: told nothing changed', (await info()).groups === n0);
  // 2 new rows
  await p.goto(base + '/#colleges'); await p.reload(); await p.waitForSelector('#collist .ccard.active');
  await p.evaluate(() => { location.hash = '#overview'; }); await p.waitForTimeout(500); await p.fill('#cname', name); await p.setInputFiles('#files', files('more')); await p.waitForSelector('#dupdlg[open]'); await p.click('#dup_append');
  await p.waitForFunction(() => /เพิ่มข้อมูลแล้ว/.test(document.querySelector('#toast').textContent), null, { timeout: 30000 });
  const t = await p.textContent('#toast'); const i2 = await info();
  ok('new group added, old ones kept', i2.groups === n0 + 1 && i2.g === 'NEWROOM'); console.log('   ', t);
  // 3 conflict -> asked; cancel keeps old
  await p.goto(base + '/#colleges'); await p.reload(); await p.waitForSelector('#collist .ccard.active');
  await p.evaluate(() => { location.hash = '#overview'; }); await p.waitForTimeout(500); await p.fill('#cname', name); await p.setInputFiles('#files', files('clash')); await p.waitForSelector('#dupdlg[open]'); await p.click('#dup_append');
  await p.waitForSelector('#cfdlg[open]'); ok('conflict dialog lists the difference', (await p.textContent('#cf_list')).includes('OTHERNAME')); await p.screenshot({ path: out + '_conflict.png' });
  await p.click('#cf_cancel'); await p.waitForTimeout(800);
  ok('cancel: old value kept', (await info()).g === 'NEWROOM');
  // 4 conflict -> take the new value
  await p.goto(base + '/#colleges'); await p.reload(); await p.waitForSelector('#collist .ccard.active');
  await p.evaluate(() => { location.hash = '#overview'; }); await p.waitForTimeout(500); await p.fill('#cname', name); await p.setInputFiles('#files', files('clash')); await p.waitForSelector('#dupdlg[open]'); await p.click('#dup_append');
  await p.waitForSelector('#cfdlg[open]'); await p.click('#cf_new');
  await p.waitForFunction(() => /เพิ่มข้อมูลแล้ว|ไม่มีแถวใหม่/.test(document.querySelector('#toast').textContent), null, { timeout: 30000 });
  ok('use new: value replaced', (await info()).g === 'OTHERNAME');
  // the "add data" item of a card's menu leads to the upload page with the name filled in (the form is not on the colleges page)
  await p.goto(base + '/#colleges'); await p.reload(); await p.waitForSelector('#collist .ccard.active');
  await p.locator('#collist .ccard.active .kebab summary').click(); await p.locator('#collist .ccard.active [data-add]').click(); await p.waitForTimeout(700);
  ok('add data: the upload page opens with the name filled in', (await p.evaluate(() => document.body.dataset.page)) === 'overview' && (await p.inputValue('#cname')) === name && await p.isVisible('#drop'));
  console.log('errors:', errs);
  await b.close();
})();
