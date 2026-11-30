// Browser check: the JSON file keeps joint classes; the chat shows "which group?" as buttons; a button completes the sentence.
//   TT_URL=http://127.0.0.1:8037 node tools/ui_smoke_choices.js   (fresh data dir)
const { chromium } = require('playwright');
(async () => {
  const base = process.env.TT_URL || 'http://127.0.0.1:8000';
  const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1300, height: 900 } })).newPage(); const errs = [];
  p.on('pageerror', (e) => errs.push(e.message)); p.on('dialog', (d) => d.accept());
  const ok = (m, v) => console.log(m.padEnd(62), v ? 'ok' : 'FAIL');
  await p.goto(base + '/'); await p.fill('#lu', 'admin'); await p.fill('#lp', process.env.TT_PASS || 'admin1234'); await p.click('#loginform button');
  await p.waitForSelector('#app:not([hidden])'); await p.evaluate(() => localStorage.setItem('tt_guide_off', '1')); await p.reload(); await p.waitForSelector('#app:not([hidden])');
  await p.fill('#cname', 'smoke-choices-' + Math.random().toString(36).slice(2, 7)); await p.setInputFiles('#files', 'tests/fixtures/qa04_realistic_timetable.json');
  await p.waitForSelector('#sec-prep-check:not([hidden])', { timeout: 30000 });
  ok('the page says the joint class and the every-day teachers were read', /วิชาเรียนรวม/.test(await p.textContent('#chk_info')) && /สอนทุกวัน/.test(await p.textContent('#chk_info')));
  await p.click('#sec-prep-check [data-next]'); await p.click('#sec-prep-merge [data-next]'); await p.waitForSelector('#sec-settings:not([hidden])');
  const send = async (t) => { await p.fill('#ai_text', t); await p.press('#ai_text', 'Enter'); await p.waitForTimeout(1500); };
  await send('ลูกเสือ เรียนวันพุธ คาบ 3 และ 4');
  ok('scouts: shows the real range and all nine groups', /ย้ายลูกเสือทั้ง 9 กลุ่มไปวันพุธ คาบ 3–4 \(10:00–12:00\)/.test(await p.textContent('#ai_log')));
  await p.click('#ai_reset');
  await send('วิชาภาษาไทยเพื่อการสื่อสาร เรียนวันอังคาร คาบ 3-4');
  const chips = await p.$$eval('#ai_log [data-choice]', (e) => e.map((x) => x.textContent));
  ok('asks which group, with a button per group', chips.join(',') === 'ปวช.1/1,ปวช.1/2,ปวช.1/3');
  await p.click('#ai_log [data-choice]:nth-child(2)'); await p.waitForSelector('#ai_log [data-apply]', { timeout: 10000 });
  ok('the button completes it for that group', /ปวช\.1\/2/.test(await p.textContent('#ai_log')) && /คาบ 3–4/.test(await p.textContent('#ai_log')));
  console.log('errors:', errs); await b.close();
})();
