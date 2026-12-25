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
  if (/warning/i.test(t)) throw new Error('warning: ' + t.split('\n').filter(l => /warning/i.test(l)).join(' | '));
  await sleep(1500); return [...new Set(t.split('\n').filter(l => /Sketch uses|error|warning/i.test(l)))].join('\n');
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

const big = () => app.evaluate(({ BrowserWindow, screen }) => { const a = screen.getPrimaryDisplay().workArea; for (const b of BrowserWindow.getAllWindows()) if (b.isVisible()) b.setBounds({ x: a.x, y: a.y, width: Math.min(a.width, 1400), height: Math.min(a.height, 950) }); return a; });
(async () => {
  const env = { ...process.env }; for (const k of Object.keys(env)) if (/^(NODE_PATH|NODE_OPTIONS|Z80CORE_|ARDUINO_)/.test(k)) delete env[k];
  app = await _electron.launch({ executablePath: ide, args: P === 'linux' ? ['--no-sandbox', '--disable-gpu'] : [], env, cwd: path.dirname(ide), timeout: 180000 });
  for (const s of [app.process().stdout, app.process().stderr]) s.on('data', d => fs.appendFileSync(path.join(out, 'backend.txt'), d));
  await until('main window', async () => { for (const x of app.windows()) if (/Arduino IDE/.test(await x.title())) { w = x; return x; } }, 180000);
  await app.evaluate(({ BrowserWindow, Menu }) => { const o = BrowserWindow.prototype.setMenu; globalThis.__menus = []; const f = m => { if (m) { globalThis.__menus.push(m); if (globalThis.__menus.length > 20) globalThis.__menus.shift(); } };
    BrowserWindow.prototype.setMenu = function (m) { f(m); return o.call(this, m); }; const p = Menu.setApplicationMenu; try { Menu.setApplicationMenu = function (m) { f(m); return p.call(Menu, m); }; } catch (e) { } });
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

  const example = (click) => app.evaluate(({ Menu, BrowserWindow }, click) => {   // File > Examples > (board) > BDOS > UserMain
    const ms = [...(globalThis.__menus || [])].reverse(); const am = Menu.getApplicationMenu(); if (am) ms.unshift(am); let seen = [], hit; const all = new Set();
    const walk = (m, p) => { for (const i of m.items) { const q = [...p, i.label]; if (i.submenu) { const r = walk(i.submenu, q); if (r) return r; } else if (/BDOS$/.test(p[p.length - 1] || '')) { seen.push(q.join(' > ')); if (i.label === 'UserMain') hit = [i, q, i.enabled, i.visible]; } } };
    for (const m of ms) { seen = []; hit = undefined; walk(m, []); seen.forEach(x => all.add(x)); const r = hit; if (r) { if (click) setTimeout(() => r[0].click(undefined, BrowserWindow.getFocusedWindow() || BrowserWindow.getAllWindows().find(b => b.isVisible()), undefined), 200); return { path: r[1].join(' > '), enabled: r[2], visible: r[3], seen }; } }
    return { none: ms.length, seen: [...all], top: ms.map(m => m.items.map(i => i.label).join(',')).slice(0, 3) };
  }, click);
  await step('select Generic CP/M', selectBoard);
  await step('File > Examples > BDOS > UserMain opens the sample', async () => {
    const r = await until('UserMain in the examples menu', async () => { const r = await example(false); return r.path && r; }, 60000).catch(async e => { throw new Error(e.message + ' ' + JSON.stringify(await example(false))); });
    const names = r.seen.map(x => x.split(' > ').pop()).join(' '); if (names !== 'HelloWorld UserMain') throw new Error('samples: ' + names);
    const before = new Set(app.windows()); await example(true);
    const nw = await until('window of UserMain', async () => { for (const x of app.windows()) if (!before.has(x) && /^UserMain /.test(await x.title())) return x; }, 90000);
    w = nw; await big(); await until('editor', async () => (await w.locator('.monaco-editor .view-line').count()) > 3, 60000); await sleep(8000);
    const t = (await w.evaluate(() => [...document.querySelectorAll('#theia-main-content-panel .view-line')].map(e => e.innerText).join('\n'))).replace(/\u00a0/g, ' ');
    if (!/int main\(void\)/.test(t) || !/HELLO, USERMAIN!/.test(t)) throw new Error('not the sample: ' + t); return JSON.stringify(r) + '\n' + await w.title();
  });
  await step('board of the new window', selectBoard);
  await step('verify UserMain', verify);
  await step('upload runs UserMain in MAME', upload);
  await step('breakpoint at 15, start debugging, stops at the start of main()', async () => { await breakpoint(15); await w.locator('#arduino-start-debug').click(); await sleep(5000); await showDebug(); await paused(/main@\S+ UserMain\.ino ?15:/, 60000); return (await dbg()).replace(/\n+/g, ' ').slice(0, 600); });
  await step('step into c_writestr()', async () => { await act('Step Into'); await paused(/c_writestr@\S+ c_writestr\.c ?(9|10|11):/); });
  await step('step out', async () => { await act('Step Out'); await until('c_writestr left', async () => !/c_writestr@/.test(await dbg()), 20000); await paused(/main@\S+ UserMain\.ino ?16:/); });
  await step('step over', async () => { await act('Step Over'); await paused(/main@\S+ UserMain\.ino ?17:/); });
  await step('restart stops at 15 again', async () => { await act('Restart'); await sleep(4000); await paused(/main@\S+ UserMain\.ino ?15:/, 25000); });
  await step('step over prints the text', async () => { await act('Step Over'); await paused(/main@\S+ UserMain\.ino ?16:/); screen('mame-step'); });
  await step('reset device stops at 15 again', async () => { await w.locator('.debug-toolbar').getByText(/Reset\s+device/).first().click({ timeout: 8000 }); await sleep(4000); await paused(/main@\S+ UserMain\.ino ?15:/, 25000); });
  await step('continue, main() returns to CP/M', async () => { await act('Continue'); await until('running', async () => /RUNNING/i.test(await dbg()), 20000); await sleep(4000); screen('mame-end'); await act('Pause'); await paused(/./, 30000); });
  await step('stop debugging ends MAME', async () => { await act('Stop'); await until('MAME ended', async () => mames() === 0, 30000); });
  log(bad ? `RESULT: ${bad} failed` : `RESULT: all passed (${n} steps)`);
  await Promise.race([app.close(), sleep(15000)]); process.exit(bad ? 1 : 0);
})().catch(async e => { log('FATAL ' + e.stack); if (w) await shot('fatal'); process.exit(2); });
