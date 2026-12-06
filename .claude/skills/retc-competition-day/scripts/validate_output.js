// Run the judges' real validator on an output.csv.
// usage: NODE_PATH=$(npm root -g) node validate_output.js <input-dir> <output.csv>
// <input-dir> must hold register, room, student_group, subject, teach, teacher, timeslot as .csv
const { chromium } = require('playwright');
const path = require('path');
const names = ['register', 'room', 'student_group', 'subject', 'teach', 'teacher', 'timeslot'];
(async () => {
  const [dir, out] = process.argv.slice(2);
  if (!dir || !out) { console.error('usage: node validate_output.js <input-dir> <output.csv>'); process.exit(2); }
  const b = await chromium.launch(); const p = await b.newPage();
  await p.goto('https://aitimetablevalidatorbytarn.vercel.app/', { waitUntil: 'networkidle' });
  const inputs = await p.$$('#files input[type=file]');
  for (let i = 0; i < names.length; i++) { await inputs[i].setInputFiles(path.join(dir, names[i] + '.csv')); await p.waitForTimeout(200); }
  await inputs[7].setInputFiles(out); await p.waitForTimeout(500);
  await p.click('#go'); await p.waitForTimeout(1500);
  const lines = (await p.$eval('#report', e => e.innerText)).split('\n').filter(l => l.trim());
  console.log(lines.slice(0, 48).join('\n'));
  const errs = lines.slice(48), codes = {};
  errs.forEach(l => { const c = l.split('\t')[0]; codes[c] = (codes[c] || 0) + 1; });
  console.log('error codes:', JSON.stringify(codes));
  console.log(errs.filter(l => !/^(GROUP|TEACHER|ROOM)_COLLISION/.test(l)).slice(0, 14).join('\n'));
  await b.close();
})();
