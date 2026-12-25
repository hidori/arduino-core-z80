// Drive the Arduino IDE like a person does. node gui.js <ide> <sketchbook> <out dir>
const { _electron } = require('playwright'), fs = require('fs'), os = require('os'), path = require('path'), cp = require('child_process');
const [ide, book, out] = process.argv.slice(2), P = process.platform, mod = P === 'darwin' ? 'Meta' : 'Control';
const URL_ = process.env.INDEX_URL || 'https://github.com/hidori/arduino-core-z80/releases/download/boards-manager/package_z80core_index.json';
const data = process.env.DATA_DIR ? process.env.DATA_DIR : P === 'win32' ? path.join(process.env.LOCALAPPDATA, 'Arduino15') : P === 'darwin' ? path.join(os.homedir(), 'Library/Arduino15') : path.join(os.homedir(), '.arduino15');
fs.mkdirSync(out, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms)), log = s => console.log(s);
let app, w, bad = 0, n = 0;
const sh = (c, a) => { try { return cp.execFileSync(c, a, { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'], timeout: 60000 }); } catch (e) { return 'ERR ' + e.message.slice(0, 300); } };
const mames = () => P === 'win32' ? sh('tasklist', ['/FI', 'IMAGENAME eq mame.exe', '/NH']).split('\n').filter(l => /mame/i.test(l)).length
  : sh('ps', ['axo', 'comm']).split('\n').filter(l => /(^|\/)(mame|rc2014)$/.test(l.trim())).length;
async function shot(name) { try { await w.screenshot({ path: path.join(out, String(n).padStart(2, '0') + '-' + name + '.jpg'), type: 'jpeg', quality: 45, timeout: 20000 }); } catch (e) { log('  no screenshot: ' + e.message.split('\n')[0]); } }
function screen(name) {
  const f = path.join(out, String(n).padStart(2, '0') + '-' + name + (P === 'win32' ? '.png' : P === 'darwin' ? '.jpg' : '.jpg'));
  if (P === 'darwin') log('  ' + sh('screencapture', ['-x', '-t', 'jpg', f]));
  else if (P === 'win32') log('  ' + sh('powershell', ['-NoProfile', '-Command', `Add-Type -AssemblyName System.Windows.Forms,System.Drawing;$b=[Windows.Forms.Screen]::PrimaryScreen.Bounds;$i=New-Object Drawing.Bitmap $b.Width,$b.Height;[Drawing.Graphics]::FromImage($i).CopyFromScreen(0,0,0,0,$i.Size);$i.Save('${f.replace('.png', '.jpg')}',[Drawing.Imaging.ImageFormat]::Jpeg)`]));
  else log('  ' + sh('import', ['-window', 'root', f]));
}
async function step(name, f) {
  n++; const t = Date.now();
  try { const r = await f(); log(`OK   ${name} (${((Date.now() - t) / 1000).toFixed(0)}s)${r ? '\n' + String(r).replace(/^/gm, '     ') : ''}`); }
  catch (e) { bad++; log(`FAIL ${name}: ${e.message.split('Call log')[0].slice(0, 2500)}`); }
  await shot(name.replace(/[^A-Za-z0-9]+/g, '_').slice(0, 40));
  if (bad && process.env.STOP_ON_FAIL) process.exit(1);
}
async function until(what, f, ms) { const end = Date.now() + ms; let v; for (;;) { v = await f().catch(e => null); if (v) return v; if (Date.now() > end) throw new Error('timeout: ' + what); await sleep(500); } }
const text = sel => w.evaluate(s => { const e = document.querySelector(s); return e ? e.innerText : ''; }, sel);
const outText = () => w.evaluate(() => { try { return [...document.querySelectorAll('#outputView .view-line, #outputView')].map(e => e.innerText).join('\n').replace(/\u00a0/g, ' '); } catch (e) { return ''; } });
const dbg = async () => (await text('#debug')).replace(/\u00a0/g, ' ');
const act = t => w.locator(`.debug-toolbar [title="${t}"]`).first().click({ timeout: 8000 });
async function openSketch(name, file) {
  const before = app.windows();
  if (!await w.locator('#arduino-sketchbook-widget').isVisible().catch(() => false)) await w.locator('#shell-tab-arduino-sketchbook-widget').click();
  await sleep(2500);
  await w.locator('#arduino-sketchbook-widget').getByText(name, { exact: true }).first().dblclick({ timeout: 20000 });
  const nw = await until('window of ' + name, async () => { for (const x of app.windows()) if ((await x.title()).startsWith(name + ' ')) return x; }, 90000);
  w = nw; await big(); await until('editor', async () => (await w.locator('.monaco-editor .view-line').count()) > 3, 60000); await sleep(8000);
}
async function selectBoard() {
  if (/Generic CP\/M/.test(await text('#theia-top-panel, #arduino-toolbar-container'))) return 'already selected';
  await w.locator('.arduino-boards-toolbar-item-container, #arduino-toolbar-container .arduino-boards-toolbar-item').first().click({ timeout: 8000 }).catch(() => w.mouse.click(240, 20));
  await sleep(1000); await w.getByText('Select other board and port').first().click({ timeout: 8000 }); await sleep(1500);
  await w.keyboard.type('Generic CP'); await sleep(2500);
  await w.locator('.dialogOverlay').getByText('Generic CP/M').first().click({ timeout: 8000 }); await sleep(500);
  await w.locator('.dialogOverlay .theia-button.main').click({ timeout: 8000 }); await sleep(3000);
}
async function verify() {
  await w.locator('#arduino-verify-sketch--toolbar').click();
  const t = await until('Sketch uses', async () => { const t = await outText(); if (/Compilation error|Error during build/i.test(t)) return t; return /Sketch uses \d+ bytes/.test(t) && t; }, 420000);
  if (!/Sketch uses/.test(t)) throw new Error(t.slice(-1500));
  if (/warning|警告/i.test(t)) throw new Error('warning: ' + t.split('\n').filter(l => /warning|警告/i.test(l)).join(' | '));
  await sleep(1500); return [...new Set(t.split('\n').filter(l => /Sketch uses|error|warning/i.test(l)))].join('\n');
}
async function toggle(line) {   // click the margin left of a visible line number
  const b = await w.evaluate(l => { const e = [...document.querySelectorAll('.monaco-editor .line-numbers')].find(e => e.innerText.trim() === String(l) && e.getBoundingClientRect().height > 0 && e.closest('#theia-main-content-panel')); const r = e && e.getBoundingClientRect(); return r && [r.left, r.top + r.height / 2]; }, line);
  if (!b) throw new Error('line ' + line + ' not visible'); await w.mouse.click(b[0] - 5, b[1]); await sleep(1500);
}
async function breakpoint(line) {   // scroll to the line and click the margin left of its number
  const e = await w.evaluate(() => { const e = [...document.querySelectorAll('.monaco-editor')].find(e => e.offsetParent && e.closest('#theia-main-content-panel') && e.getBoundingClientRect().height > 60); const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; });
  await w.mouse.move(e[0], e[1]); await w.mouse.wheel(0, -3000); await sleep(500); 
  const find = () => w.evaluate(l => { const e = [...document.querySelectorAll('.monaco-editor .line-numbers')].find(e => e.innerText.trim() === String(l) && e.getBoundingClientRect().height > 0 && e.closest('#theia-main-content-panel') && e.closest('.monaco-editor').getBoundingClientRect().bottom > e.getBoundingClientRect().bottom && e.closest('.monaco-editor').getBoundingClientRect().height > 60); const r = e && e.getBoundingClientRect(); return r && [r.left, r.top + r.height / 2]; }, line);
  let b = await find(); for (let i = 0; i < 30 && !b; i++) { await w.mouse.wheel(0, 60); await sleep(400); b = await find(); }
  if (!b) throw new Error('line ' + line + ' not visible'); const count = () => w.locator('#theia-main-content-panel [class*="codicon-debug-breakpoint"]:visible, #theia-main-content-panel [class*="theia-debug-breakpoint"]:visible, #theia-main-content-panel [class*="codicon-debug-stackframe"]:visible').count();
  const c0 = await count(); await w.mouse.click(b[0] - 5, b[1]); await sleep(1500); let c1 = await count(); if (c1 < c0) { await w.mouse.move(b[0] + 200, b[1]); await w.mouse.click(b[0] - 5, b[1]); await sleep(1500); c1 = await count() + 1; } if (c1 <= c0) { await shot('nobp'); throw new Error(`breakpoint not set at ${line} (${c0} -> ${c1}) ${b}`); }
}
async function paused(re, ms = 20000) { const t = await until('paused at ' + re, async () => { const t = await dbg(); return /PAUSED|STOPPED/i.test(t) && re.test(t.replace(/\s+/g, ' ')) && t; }, ms).catch(async e => { throw new Error(e.message + '\n' + (await dbg()).slice(0, 1200) + '\n--\n' + (await text('#theia-bottom-content-panel')).slice(-1500)); }); return t; }
async function expand(x, re) {   // open one group of the variables until the value shows
  for (let i = 0; i < 6; i++) {
    const v = await vars(); if (re.test(v)) return v;
    const row = w.locator('#debug').getByText(x, { exact: true }).first(); await row.scrollIntoViewIfNeeded().catch(() => { });
    await row.click({ timeout: 5000 }).catch(e => log('     click: ' + e.message.split('\n')[0])); await sleep(3000);
  }
  throw new Error(x + ' does not show ' + re + ': ' + await vars());
}
const vars = async () => { const t = await dbg(); const i = t.search(/VARIABLES/i), j = t.search(/WATCH/i); return t.slice(i, j).replace(/\n+/g, ' '); };
const showDebug = async () => { if (!await w.locator('#debug').isVisible().catch(() => false)) await w.locator('#shell-tab-debug').click(); await sleep(1500); };


// --- several debug starts
const pids = () => P === 'win32' ? sh('tasklist', ['/FI', 'IMAGENAME eq mame.exe', '/NH', '/FO', 'CSV']).split('\n').filter(l => /mame/i.test(l)).map(l => l.split('","')[1])
  : sh('ps', ['axo', 'pid,comm']).split('\n').filter(l => /(^|\/| )(mame|rc2014)$/.test(l.trim())).map(l => l.trim().split(/\s+/)[0]);
const procs = () => P === 'win32' ? sh('powershell', ['-NoProfile', '-Command', `Get-CimInstance Win32_Process | ? { $_.Name -match 'mame|gdb' -or ($_.Name -match 'powershell' -and $_.CommandLine -match 'gdbserver|run-cpm') } | % { '{0} {1} {2}' -f $_.ProcessId, $_.ParentProcessId, $_.Name }`])
  : sh('ps', ['axo', 'pid,ppid,stat,args']).split('\n').filter(l => /mame|gdb|run-cpm/.test(l) && !/gui\.js|serve\.py|xvfb/i.test(l)).map(l => l.slice(0, 150)).join('\n');
const popups = () => w.evaluate(() => [...document.querySelectorAll('.theia-notification-list-item, .theia-notification-toasts .theia-notification-message')].map(e => e.innerText.replace(/\s+/g, ' ').slice(0, 250)));
const seen = new Set(), errors = []; let uploadKilled = false;   // this test kills the MAME of the upload
async function watch(what, sec) {   // the number of MAMEs, the threads view and the notifications, once a second
  let max = 0, last = ''; const t0 = Date.now(), ids = new Set();
  while (Date.now() - t0 < sec * 1000) {
    const p = pids(); max = Math.max(max, p.length); p.forEach(x => ids.add(x));
    for (const x of await popups().catch(() => [])) if (!seen.has(x)) { seen.add(x); if (/quit unexpectedly|failed to|launch|error/i.test(x) && !/downloads?\.arduino|AVR platform|BuiltIn|updates/i.test(x) && !(uploadKilled && /^Upload error/.test(x))) errors.push(x); log(`     ${((Date.now() - t0) / 1000).toFixed(1)}s popup: ${x}`); }
    const d = await dbg().catch(() => ''), th = d.slice(d.search(/THREADS/i), d.search(/CALL STACK/i)).replace(/\s+/g, ' ');
    const s = `mame ${p.length} [${p}] | ${th}`; if (s !== last) { last = s; log(`     ${((Date.now() - t0) / 1000).toFixed(1)}s ${s}`); }
    await sleep(700);
  }
  log(`     ${what}: max ${max}, ${ids.size} in total, now ${pids().length}`); return { max, total: ids.size, now: pids().length };
}
const killAll = () => { if (P === 'win32') sh('taskkill', ['/F', '/IM', 'mame.exe']); else sh('pkill', ['-9', '-x', 'mame']); };
async function clicks(n, gap) { const b = w.locator('#arduino-start-debug'); for (let i = 0; i < n; i++) { await b.click({ noWaitAfter: true, timeout: 5000 }); await sleep(gap); } }
const one = r => { if (r.max !== 1 || r.now !== 1) throw new Error('MAME: ' + JSON.stringify(r)); return JSON.stringify(r); };
const alone = async () => { const e = errors.splice(0); if (e.length) throw new Error('popup: ' + e.join(' | ')); const d = await dbg(), th = d.slice(d.search(/THREADS/i), d.search(/CALL STACK/i)).replace(/\s+/g, ' '); if (/Generic CP/.test(th) || !/Thread 1 PAUSED/.test(th)) throw new Error('sessions: ' + th); return th; };
async function rapid() {
  const STEPS = async () => { await act('Step Into'); await paused(/add@\S+ Debug\.ino ?13:/); await act('Step Out'); await paused(/setup@\S+ Debug\.ino ?(19|20):/); };
  const stop = async () => { await act('Stop'); await until('MAME ended', async () => pids().length === 0, 30000).catch(e => { const p = procs(); log(p); killAll(); throw e; }); };
  await step('open sketch Debug', () => openSketch('Debug'));
  await step('select Generic CP/M (2)', selectBoard);
  await step('verify Debug', verify);
  await breakpoint(19); await showDebug();
  const updbg = async () => {
    await stop(); await sleep(2000); await w.locator('#arduino-upload-sketch--toolbar').click();
    await until('MAME', async () => pids().length === 1, 60000).catch(async e => { throw new Error(e.message + ': ' + (await outText()).slice(-800)); });
    await sleep(6000); const up = pids()[0]; await showDebug();
    await clicks(3, 300); const r = await watch('debug', 25); noError(); const t0 = Date.now(); await paused(/setup@\S+ Debug\.ino ?19:/, 60000).catch(e => { log(procs()); uploadKilled = true; killAll(); throw e; }); log('     paused after 25 s + ' + (Date.now() - t0) / 1000 + ' s'); await alone();
    await act('Stop'); await sleep(5000); const left = pids(); uploadKilled = true; killAll(); await sleep(3000);
    if (r.max !== 2 || r.now !== 2 || String(left) !== up) throw new Error(JSON.stringify(r) + ' ' + up + ' -> ' + left);
    await start19(); return JSON.stringify(r); };
  const start19 = async () => { await clicks(1, 0); const r = await watch('start', 15); await paused(/setup@\S+ Debug\.ino ?19:/, 30000); await alone(); return one(r); };
  if (+process.env.UPDBG) { for (let i = 0; i < +process.env.UPDBG; i++) await step('upload, and debug while its MAME is open ' + i, updbg); return; }
  if (+process.env.ONLYB) {
    const diag = async e => { log(procs()); for (const t of await w.locator('.p-TabBar-tab', { hasText: /^gdb-server/ }).all()) { await t.click().catch(() => { }); await sleep(500); log('-- ' + await t.innerText() + '\n' + await w.evaluate(() => [...document.querySelectorAll('.xterm-rows')].filter(e => e.offsetParent).map(e => e.innerText).join('\n').replace(/\n\s*\n+/g, '\n').slice(-700))); } throw e; };
    const settle = async () => { for (let i = 0; ; i++) { await watch('settle', 12); try { return await alone(); } catch (e) { if (i === 3 || /popup/.test(e.message)) return diag(e); } } };
    for (let i = 0; i < +process.env.ONLYB; i++) {
      const [n, gap] = i % 3 ? [4, 1500] : [5, 150];
      await step(`burst ${i}: ${n} clicks every ${gap} ms`, async () => { await clicks(n, gap); return settle(); });
      await step(`  ${i}: stop and start at once, 2 times`, async () => { for (let k = 0; k < 2; k++) { await act('Stop'); await clicks(1, 0); await settle(); } });
      await stop().catch(e => log(e.message)); await sleep(3000);
      const ms = [800, 2500, 5000][i % 3];
      await step(`  ${i}: stop ${ms} ms after the start, and start at once`, async () => { await clicks(1, 0); await sleep(ms); await act('Stop').catch(e => log('     ' + e.message.split('\n')[0])); await clicks(1, 0); return settle(); });
      await stop().catch(e => log(e.message)); await sleep(3000); log('     after stop: ' + (await dbg()).slice(0, 160).replace(/\s+/g, ' '));
    }
    return;
  }
  if (!process.env.LAST) {
  for (const [n, gap] of JSON.parse(process.env.BURSTS || '[[5,150],[2,300],[4,1500]]')) {
    await step(`${n} clicks every ${gap} ms`, async () => { await clicks(n, gap); const r = await watch('clicks', 35); screen('screen'); log(procs()); await shot('after-clicks'); return one(r); });
    await step('  stops at line 19', () => paused(/setup@\S+ Debug\.ino ?19:/, 20000).then(() => ''));
    await step('  only one session, no error', alone);
    await step('  step into, step out', STEPS);
    await step('  stop debugging ends MAME', stop);
    if (pids().length) killAll(); await sleep(3000); log(await dbg().then(d => '     ' + d.slice(0, 200).replace(/\s+/g, ' ')));
  }
  await step('start again after the stop', async () => { await clicks(1, 0); return one(await watch('start', 20)); });
  await step('  stops at line 19', () => paused(/setup@\S+ Debug\.ino ?19:/, 30000).then(() => ''));
  await step('click while debugging', async () => { await clicks(1, 0); const r = await watch('click', 25); screen('screen'); log(procs()); if (r.now !== 1) throw new Error(JSON.stringify(r)); return JSON.stringify(r); });
  await step('  stops at line 19', () => paused(/setup@\S+ Debug\.ino ?19:/, 30000).then(() => ''));
  await step('  only one session, no error', alone);
  await step('  step into, step out', STEPS);
  await step('stop and start at once, 3 times', async () => { for (let i = 0; i < 3; i++) { await act('Stop'); await clicks(1, 0); await watch('stop+start', 15); } const r = await watch('last', 10); return one(r); });
  await step('  stops at line 19', () => paused(/setup@\S+ Debug\.ino ?19:/, 30000).then(() => ''));
  await step('  step into, step out', STEPS);
  await step('  stop debugging ends MAME', stop);
  for (const ms of [1000, 2500, 5000]) {
    await step(`stop ${ms} ms after the start`, async () => { await clicks(1, 0); await sleep(ms); await act('Stop').catch(e => log('     ' + e.message.split('\n')[0])); const r = await watch('stop', 20); if (r.now) { log(procs()); throw new Error(JSON.stringify(r)); } });
    if (pids().length) { await act('Stop').catch(() => { }); await sleep(3000); killAll(); await sleep(2000); }
  }
  for (const ms of [800, 2500, 5000]) {
    await step(`stop ${ms} ms after the start, and start at once`, async () => { await clicks(1, 0); await sleep(ms); await act('Stop').catch(e => log('     ' + e.message.split('\n')[0])); await clicks(1, 0); const r = await watch('stop+start', 20); if (r.max !== 1 || r.now !== 1) { log(procs()); throw new Error(JSON.stringify(r)); } await paused(/setup@\S+ Debug\.ino ?19:/, 15000); return alone(); });
    await step('  stop debugging ends MAME', stop); await sleep(3000);
  }
  await step('  no error', async () => { const e = errors.splice(0); if (e.length) throw new Error('popup: ' + e.join(' | ')); });
  }
  await step('start again', async () => { await clicks(1, 0); return one(await watch('start', 20)); });
  await step('  stops at line 19', () => paused(/setup@\S+ Debug\.ino ?19:/, 30000).then(() => ''));
  const ino = path.join(book, 'Debug', 'Debug.ino'), before = pids()[0];
  await step('change the source, verify and start while debugging', async () => {
    fs.writeFileSync(ino, fs.readFileSync(ino, 'utf8').replace('{ 3, 4 }', '{ 5, 6 }')); await sleep(4000); await verify();
    await clicks(1, 0); const r = await watch('new program', 25); if (r.now !== 1 || r.max !== 1 || pids()[0] === before) throw new Error(JSON.stringify(r) + ' ' + before + ' -> ' + pids()); return JSON.stringify(r); });
  await step('  stops at line 19', () => paused(/setup@\S+ Debug\.ino ?19:/, 30000).then(() => ''));
  await step('  only one session, no error', async () => { await shot('new-program'); return alone(); });
  await step('  the new program', async () => { await act('Step Into'); const t = await paused(/add@\S+ Debug\.ino ?13:/); await act('Step Out'); await paused(/setup@\S+ Debug\.ino ?(19|20):/); return t.slice(0, 300).replace(/\s+/g, ' '); });
  const threads = async () => { const d = await dbg(); return d.slice(d.search(/THREADS/i) + 7, d.search(/CALL STACK/i)).replace(/\s+/g, ' ').trim(); };
  const gone = () => until('no session', async () => await threads() === '', 12000).catch(async e => { throw new Error(e.message + ': ' + await threads()); });
  const noError = () => { const e = errors.splice(0); if (e.length) throw new Error('popup: ' + e.join(' | ')); };
  await step('  stop: no session', async () => { await act('Stop'); await gone(); await watch('stop', 3); noError(); });
  await step('start', start19);
  for (let k = 0; k < 3; k++) await step(`paused, verify another program and start ${k}: only one session`, async () => {
    const t = fs.readFileSync(ino, 'utf8'), old = pids()[0]; fs.writeFileSync(ino, t.includes('{ 5, 6 }') ? t.replace('{ 5, 6 }', '{ 7, 8 }') : t.replace(/\{ [37], [48] \}/, '{ 5, 6 }')); await sleep(4000); await verify();
    await clicks(1, 0); const r = await watch('new program', 20); await paused(/setup@\S+ Debug\.ino ?19:/, 30000); await alone(); if (r.now !== 1 || r.max !== 1 || pids()[0] === old) throw new Error(JSON.stringify(r) + ' ' + old + ' -> ' + pids()); return JSON.stringify(r); });
  await stop(); await sleep(2000);
  await step('MAME closed while running: no session', async () => { await start19(); await act('Continue'); await sleep(3000); killAll(); await gone(); await watch('closed', 3); noError(); });
  for (const ms of [0, 4000]) await step(`MAME closed ${ms} ms after the pause: no session`, async () => { await start19(); await act('Step Into'); await paused(/add@\S+ Debug\.ino ?13:/); await sleep(ms); killAll(); await watch('closed', 5); const t = await threads(); await shot('closed'); if (t) throw new Error('sessions: ' + t); noError(); });
  await step('MAME closed while starting: no session', async () => { await clicks(1, 0); await until('MAME', async () => pids().length > 0, 20000); await sleep(1500); killAll(); await watch('closed', 8); await gone(); return errors.splice(0).join(' | '); });
  await step('start again', start19);
  await step('upload, and debug while its MAME is open', updbg);
  await step('close the IDE while debugging: MAME ends', async () => { await Promise.race([app.close(), sleep(15000)]); await until('MAME ended', async () => pids().length === 0, 20000).catch(e => { log(procs()); throw e; }); });
}

const big = () => app.evaluate(({ BrowserWindow, screen }) => { const a = screen.getPrimaryDisplay().workArea; for (const b of BrowserWindow.getAllWindows()) if (b.isVisible()) b.setBounds({ x: a.x, y: a.y, width: Math.min(a.width, 1400), height: Math.min(a.height, 950) }); return a; });
(async () => {
  const env = { ...process.env }; for (const k of Object.keys(env)) if (/^(NODE_PATH|NODE_OPTIONS|Z80CORE_|ARDUINO_)/.test(k)) delete env[k];
  app = await _electron.launch({ executablePath: ide, args: P === 'linux' ? ['--no-sandbox', '--disable-gpu'] : [], env, cwd: path.dirname(ide), timeout: 180000 });
  for (const s of [app.process().stdout, app.process().stderr]) s.on('data', d => fs.appendFileSync(path.join(out, 'backend.txt'), d));
  await until('main window', async () => { for (const x of app.windows()) if (/Arduino IDE/.test(await x.title())) { w = x; return x; } }, 180000);
  await until('toolbar', async () => w.locator('#arduino-verify-sketch--toolbar').isVisible(), 120000); await sleep(+(process.env.SETTLE || 60) * 1000);
  log('screen ' + JSON.stringify(await big())); n = 0; await shot('start');
  for (let i = 0; i < 4 && await w.locator('.dialogOverlay').first().isVisible().catch(() => false); i++) { log('dialog: ' + (await text('.dialogOverlay')).replace(/\n+/g, ' | ').slice(0, 300)); await shot('dialog'); await w.keyboard.press('Escape'); await sleep(1500); }
  if (!process.env.SKIP_INSTALL) {
    await step('add the URL in the settings', async () => {
      await w.locator('.monaco-editor').first().click({ timeout: 5000 }).catch(() => { }); await w.keyboard.press(mod + '+Comma');
      const f = w.locator('#arduino-settings-dialog-container .theia-input.stretch.with-margin'); await f.fill(URL_, { timeout: 15000 }); await shot('settings');
      await w.locator('#arduino-settings-dialog-container .theia-button.main').click(); await sleep(15000);
    });
    await step('install Z80 Core in the boards manager', async () => {
      if (!await w.locator('#boards-list-widget').isVisible().catch(() => false)) await w.locator('#shell-tab-boards-list-widget').click(); await sleep(3000);
      const q = w.locator('#boards-list-widget input').first(); await q.fill('Z80 Core'); await sleep(6000);
      const item = w.locator('#boards-list-widget .component-list-item', { hasText: 'Z80 Core' }).first(); log('     ' + (await item.innerText()).replace(/\n+/g, ' | ')); await item.hover(); await shot('found');
      await item.locator('button', { hasText: /install/i }).first().click({ timeout: 10000 });
      const t = await until('installed', async () => { const t = await item.innerText(); return /installed|remove/i.test(t) && !/^\s*install\s*$/im.test(t) && t; }, +(process.env.INST_MS || 900000)).catch(async e => { log(await outText()); await shot('stuck'); log(await w.evaluate(() => document.querySelector('#theia-statusBar') ? document.body.innerText.slice(-1500) : '')); process.exit(3); });
      await sleep(3000); const o = await outText(); if (/Error:|Failed to/.test(o)) throw new Error('the output has an error: ' + o); return t.replace(/\n+/g, ' | ') + '\n' + (await outText()).split('\n').slice(-6).join('\n');
    });
    await step('tools downloaded at the installation', async () => { const d = path.join(data, 'packages/Z80Core/tools/z80-tools'); const v = fs.readdirSync(d)[0]; if (!fs.existsSync(path.join(d, v, 'deps/packages'))) throw new Error('no deps in ' + v); return v + ': ' + fs.readdirSync(path.join(d, v, 'deps/bin')).filter(f => !/\.dll$/i.test(f)).slice(0, 12).join(' '); });
  }
  if (process.env.MILOG) { const b = path.join(data, 'packages/Z80Core/tools/z80-tools'); const g = path.join(b, fs.readdirSync(b)[0], 'deps/bin/z80-unknown-elf-gdb'); fs.renameSync(g, g + '.real'); fs.writeFileSync(g, fs.readFileSync(process.env.MILOG, 'utf8')); fs.chmodSync(g, 0o755); }
  const upload = async () => {
    await w.locator('#arduino-upload-sketch--toolbar').click(); await until('MAME process', async () => mames() > 0, 90000); await sleep(25000); screen('mame');
    const k = mames(); if (P === 'win32') sh('taskkill', ['/F', '/IM', 'mame.exe']); else sh('pkill', ['-9', '-x', process.platform === 'linux' && process.env.SKIP_INSTALL ? 'rc2014' : 'mame']); await sleep(4000); if (!k) throw new Error('MAME ended by itself: ' + (await outText()).slice(-800)); return (await outText()).split('\n').slice(-12).join('\n');
  };
  if (process.env.RAPID) { await rapid(); log(bad ? `RESULT: ${bad} failed` : 'RESULT: all passed'); await Promise.race([app.close().catch(() => 0), sleep(15000)]); await sleep(5000); log('left after the IDE is closed:\n' + procs()); process.exit(bad ? 1 : 0); }
  if (!process.env.ONLY_DEBUG) {
  await step('open sketch multi_file-1', () => openSketch('multi_file-1'));
  await step('select Generic CP/M', selectBoard);
  await step('verify multi_file-1', verify);
  await step('upload runs it in MAME', upload);
  for (let i = 1; i < +(process.env.UPLOAD_ONLY || 0) && !bad; i++) { await step('verify again ' + i, verify); await step('upload again ' + i, upload); }
  if (process.env.UPLOAD_ONLY) { log(bad ? `RESULT: ${bad} failed` : 'RESULT: all passed'); process.exit(bad ? 1 : 0); }
  await step('breakpoint in tab-2.c, start debugging', async () => {
    await w.locator('#theia-main-content-panel .p-TabBar-tab:visible', { hasText: 'tab-2.c' }).first().click({ timeout: 8000 }); await sleep(3000); await breakpoint(11);
    await w.locator('#arduino-start-debug').click(); await sleep(5000); await showDebug(); await paused(/tab-2\.c ?11:/, 60000); const v = [await expand('Global', /tab_count: ?41/)]; await shot('global'); await w.locator('#debug').getByText('Global', { exact: true }).first().click(); await sleep(1500); v.push(await expand('Static', /tab_calls: ?0/)); return v.join('\n');
  });
  await step('stop debugging ends MAME', async () => { await act('Stop'); await until('MAME ended', async () => mames() === 0, 30000); });
  }
  await step('open sketch Debug', () => openSketch('Debug'));
  await step('select Generic CP/M (2)', selectBoard);
  await step('verify Debug', verify);
  await step('start debugging, stop at line 19', async () => { await breakpoint(19); await w.locator('#arduino-start-debug').click(); await sleep(5000); await showDebug(); await paused(/setup@\S+ Debug\.ino ?19:/, 60000); });
  await step('step into add()', async () => { await act('Step Into'); await paused(/add@\S+ Debug\.ino ?13:/); });
  await step('watch expression a * 10 + b', async () => {
    const h = w.locator('#debug .theia-view-container-part-header, #debug .theia-header', { hasText: /^\s*watch/i }).first(); await h.hover({ timeout: 8000 }); await sleep(500);
    await w.locator('#debug [title="Add Expression"]').first().click({ timeout: 8000 }); await sleep(1000); await w.keyboard.type('a * 10 + b'); await w.keyboard.press('Enter');
    return await until('watch value', async () => { const t = await dbg(); const m = t.replace(/\s+/g, ' ').match(/a \* 10 \+ b: ?34/); return m && m[0]; }, 15000).catch(async e => { throw new Error(e.message + ' ' + (await dbg()).replace(/\s+/g, ' ').slice(0, 1500)); });
  });
  await step('step over', async () => { await act('Step Over'); await paused(/add@\S+ Debug\.ino ?14:/); return await expand('Local', /sum: ?7/); });
  await step('registers', async () => (await expand('Registers', /\bpc: ?\S+/i)).slice(-400));
  await step('step out', async () => { await act('Step Out'); await paused(/setup@\S+ Debug\.ino ?(19|20):/); });
  await step('continue to a new breakpoint (31)', async () => { await breakpoint(31); await act('Continue'); await paused(/next@\S+ Debug\.ino ?31:/); });
  await step('remove the breakpoint at 31, restart, and continue to the end without a stop', async () => {
    const bps = () => w.locator('#theia-main-content-panel [class*="codicon-debug-breakpoint"]:visible, #theia-main-content-panel [class*="theia-debug-breakpoint"]:visible, #theia-main-content-panel [class*="codicon-debug-stackframe"]:visible').count();
    const c0 = await bps(); await toggle(31); const c1 = await bps(); await act('Restart'); await sleep(4000); await paused(/setup@\S+ Debug\.ino ?19:/, 25000); await act('Continue'); await until('running', async () => /RUNNING/i.test(await dbg()), 20000); await sleep(5000);
    const t = await dbg(); if (!/RUNNING/i.test(t) || /PAUSED/i.test(t)) throw new Error('stopped: ' + t.slice(0, 800)); return `breakpoint marks ${c0} -> ${c1}`;
  });
  await step('restart while running stops at 19, and the breakpoint at 31 again', async () => { await act('Restart'); await sleep(4000); await paused(/setup@\S+ Debug\.ino ?19:/, 25000); await breakpoint(31); });
  await step('restart stops at 19 again', async () => { await act('Restart'); await sleep(4000); await paused(/setup@\S+ Debug\.ino ?19:/, 25000); });
  await step('reset device stops at 19 again', async () => { await w.locator('.debug-toolbar').getByText(/Reset\s+device/).first().click({ timeout: 8000 }); await sleep(4000); await paused(/setup@\S+ Debug\.ino ?19:/, 25000); });
  await step('continue to the end, pause', async () => { await act('Continue'); await sleep(1500); await paused(/ino ?31:/, 30000); await act('Continue'); await until('running', async () => /RUNNING/i.test(await dbg()), 20000); await sleep(3000); await act('Pause'); await paused(/./, 30000); });
  await step('stop debugging ends MAME (2)', async () => { await act('Stop'); await until('MAME ended', async () => mames() === 0, 30000); });
  await step('export the compiled binary', async () => {
    await w.locator('#theia-main-content-panel .monaco-editor .view-line').first().click({ timeout: 8000 }).catch(() => { }); await w.keyboard.press(mod + '+Alt+KeyS');
    const d = path.join(book, 'Debug', 'build', 'Z80Core.z80.cpm'); return await until('files in ' + d, async () => { const f = fs.readdirSync(d); return ['.com', '.elf', '.gdb', '.map', '.cdb', '.hex', '.ihx', '.noi'].every(x => f.includes('Debug.ino' + x)) && f.join(' '); }, 90000);
  });
  await step('open sketch StdLib', () => openSketch('StdLib'));
  await step('select Generic CP/M (3)', selectBoard);
  await step('verify StdLib', verify);
  await step('upload runs StdLib in MAME', upload);
  log(bad ? `RESULT: ${bad} failed` : 'RESULT: all passed');
  await Promise.race([app.close(), sleep(15000)]); process.exit(bad ? 1 : 0);
})().catch(async e => { log('FATAL ' + e.stack); if (w) await shot('fatal'); process.exit(2); });
