// Arduino IDE の画面を利用者と同じように操作して、インストール・ビルド・書き込み・デバッグを確かめる
// （Windows・macOS・Linux）。
//
// 使い方：
//   node extras/test-ide.js --ide <IDE の実行ファイル> --files <build-package.py の出力> --work <作業フォルダ>
//   node extras/test-ide.js --ide <IDE の実行ファイル> --home <ユーザーのフォルダ> --book <スケッチブック> --work <作業フォルダ>
//                           [--deploy <コマンド>]
//
// - --files は、ボードマネージャで Core をインストールして、全部の項目を確かめる。--home は、make deploy などで
//   入れてある Core で、入れ方によって変わる項目（検証、書き込み、デバッグの開始・停止）だけを確かめる。
//   --deploy は、IDE を開いたまま make deploy を実行するコマンド。
// - Node.js の Playwright（1.63.0 で確認）と Python 3 が要る。
// - IDE と MAME のウィンドウが開く。Linux で画面がないときは、Xvfb とウィンドウマネージャーを使う。
// - --files のとき、IDE の設定・スケッチブック・インストール先は、<作業フォルダ> の home/ に作る（手元の設定は変えない）。
//   --home のときは、そのフォルダの IDE の設定を使い、スケッチブックに Debug を作る。
//   結果（項目ごとの画面と、IDE のログ）は out/ に置く。
// - 開始・停止を重ねる項目では、動いている MAME を数え、終わらせる。ほかの MAME が動いていると始めない。
// - Arduino IDE 2.3.11 は、AMX のある CPU の Windows では、IDE の中の arduino-cli が壊れることがある
//   （Go の不具合 golang/go#81238）。

const { _electron } = require('playwright');
const cp = require('child_process');
const fs = require('fs');
const path = require('path');

const ROOT = path.dirname(__dirname);
const WINDOWS = process.platform === 'win32', MAC = process.platform === 'darwin';
const PYTHON = WINDOWS ? 'python' : 'python3';
const COMMAND_KEY = MAC ? 'Meta' : 'Control';
const BOARD = 'CP/M';

const options = {};
for (let i = 2; i < process.argv.length; i += 2) options[process.argv[i].replace(/^--/, '')] = process.argv[i + 1];
if (!options.ide || !options.work || !(options.files || options.home && options.book)) {
  console.error('usage: node test-ide.js --ide <IDE executable> --work <work folder> '
    + '(--files <folder> | --home <user folder> --book <sketchbook>)');
  process.exit(2);
}
const work = path.resolve(options.work);
// 空白と、英語以外の文字が入ったユーザー名
const home = path.resolve(options.home || path.join(work, 'home', '山田 太郎'));
const out = path.join(work, 'out');
const ini = path.join(work, 'ini');           // 「書き込み」の MAME が読む mame.ini
// IDE の既定と違う場所のスケッチブック（IDE 2.3.11 の「デバッグの開始」は、この設定を使わない）
const book = path.resolve(options.book || path.join(home, 'Sketches'));
const data = path.join(home, ...(WINDOWS ? ['AppData', 'Local', 'Arduino15'] : MAC ? ['Library', 'Arduino15'] : ['.arduino15']));

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const log = text => console.log(text);

// ---------------------------------------------------------------------------
// 項目

let app, page;       // IDE と、操作しているウィンドウ
let passed = 0;
const failed = [];

async function item(name, check) {
  const start = Date.now(), number = passed + failed.length + 1;
  let error;
  try {
    const note = await check();
    if (note) log(String(note).replace(/^/gm, '     '));
    await readPopups();
    const popup = errors.splice(0);
    if (popup.length) throw new Error('the IDE showed an error: ' + popup.join(' | '));
  } catch (e) {
    error = e.message.split('Call log')[0].slice(0, 3000);
  }
  const seconds = ((Date.now() - start) / 1000).toFixed(0);
  log(`[${number}] ${error ? 'FAIL' : 'PASS'}: ${name} (${seconds} s)${error ? '\n' + error.replace(/^/gm, ' | ') : ''}`);
  if (error) failed.push(name); else passed++;
  await page.screenshot({ path: path.join(out, String(number).padStart(2, '0') + (error ? '-FAIL' : '') + '.jpg'),
    type: 'jpeg', quality: 50, timeout: 20000 }).catch(e => log('     cannot save the screen: ' + e.message.split('\n')[0]));
  return !error;
}

/** 失敗すると、その後の項目を確かめられない項目 */
async function required(name, check) {
  if (!await item(name, check)) throw new Error('cannot check the remaining items');
}

async function until(what, check, ms) {
  for (const end = Date.now() + ms; ;) {
    const value = await check().catch(() => null);
    if (value) return value;
    if (Date.now() > end) throw new Error(`not in ${ms / 1000} seconds: ${what}`);
    await sleep(500);
  }
}

// ---------------------------------------------------------------------------
// プロセス

function run(command, args) {
  try {
    return cp.execFileSync(command, args, { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'], timeout: 60000 });
  } catch (e) {
    return '';           // pkill と ps は、見つからないときも失敗になる
  }
}

/** 動いている、名前が name のプログラムのプロセス ID */
function programs(name) {
  if (WINDOWS) {
    return run('tasklist', ['/FI', `IMAGENAME eq ${name}.exe`, '/NH', '/FO', 'CSV']).split('\n')
      .filter(line => line.toLowerCase().startsWith(`"${name}.exe"`)).map(line => line.split('","')[1]);
  }
  // Linux のプログラムの名前（comm）は 15 文字までで、clangd は自分の名前を clangd.main に変える
  return run('ps', ['axo', 'pid,comm']).split('\n').map(line => line.trim().split(/\s+(.*)/))
    .filter(([, comm]) => comm && [name, name.slice(0, 15), name + '.main'].includes(path.basename(comm))).map(([pid]) => pid);
}
const mames = () => programs('mame');

function killMames() {
  if (WINDOWS) run('taskkill', ['/F', '/IM', 'mame.exe']); else run('pkill', ['-9', '-x', 'mame']);
}

/** 失敗したときの調査用：MAME と GDB、それを起動したスクリプト */
function processes() {
  if (WINDOWS) {
    return run('powershell', ['-NoProfile', '-Command', 'Get-CimInstance Win32_Process | ? { $_.Name -match "mame|gdb" -or '
      + '$_.CommandLine -match "gdbserver|run-cpm" } | % { "{0} {1} {2}" -f $_.ProcessId, $_.ParentProcessId, $_.Name }']);
  }
  return run('ps', ['axo', 'pid,ppid,stat,args']).split('\n').filter(line => /mame|gdb|run-cpm/.test(line))
    .map(line => line.slice(0, 160)).join('\n');
}

// ---------------------------------------------------------------------------
// IDE の画面

const text = selector => page.evaluate(s => {
  const e = document.querySelector(s);
  return e ? e.innerText.replace(/\u00a0/g, ' ') : '';
}, selector);
const output = () => page.evaluate(() => [...document.querySelectorAll('#outputView .view-line')]
  .map(e => e.innerText).join('\n').replace(/\u00a0/g, ' '));
const debugView = () => text('#debug');
const oneLine = value => value.replace(/\s+/g, ' ').trim();

/** デバッグの画面の、見出し from から見出し to まで */
async function section(from, to) {
  const all = await debugView();
  return oneLine(all.slice(all.search(from), all.search(to))).replace(from, '').trim();
}
const threads = () => section(/THREADS/i, /CALL STACK/i);
const variables = () => section(/VARIABLES/i, /WATCH/i);

// IDE が表示した、エラーと警告の知らせ（項目ごとに確かめる）
const errors = [];
let killedUpload = false;      // 「書き込み」の MAME を、このテストが終わらせた
let stoppedStarting = false;   // デバッグの開始の途中で停止した

/** 画面に出ている知らせを調べる。見つけた知らせの文を返す */
async function readPopups() {
  const found = await page.evaluate(() => [...document.querySelectorAll('.theia-notification-list-item')].map(e => {
    const icon = e.querySelector('.theia-notification-icon'), popup = e.innerText.replace(/\s+/g, ' ').slice(0, 300);
    const seen = e.dataset.seen === popup;
    e.dataset.seen = popup;
    return { bad: /\b(error|warning)\b/.test(icon ? icon.className : ''), popup, seen };
  })).catch(() => []);
  for (const { bad, popup, seen } of found) {
    if (seen) continue;
    log(`     notification${bad ? ' (error or warning)' : ''}: ${popup}`);
    // IDE に最初から入っているものの更新や取得の知らせは、Core と関係がない
    const other = /downloads?\.arduino|AVR|built-?in|updates/i.test(popup)
      || killedUpload && /^Upload error/.test(popup)
      || stoppedStarting && /^Request \d+ cancelled on connection close/.test(popup);
    if ((bad || /unexpectedly|failed|error/i.test(popup)) && !other) errors.push(popup);
  }
  return found.map(({ popup }) => popup);
}

const resize = () => app.evaluate(({ BrowserWindow, screen }) => {
  const area = screen.getPrimaryDisplay().workArea;
  for (const window of BrowserWindow.getAllWindows()) {
    if (window.isVisible()) {
      window.setBounds({ x: area.x, y: area.y, width: Math.min(area.width, 1400), height: Math.min(area.height, 950) });
    }
  }
});

async function launch() {
  const env = {};
  for (const [name, value] of Object.entries(process.env)) {
    if (!/^(NODE_|Z80CORE_|ARDUINO_|XDG_(CONFIG|DATA|CACHE)_HOME$|LC_|LANG$|PYTHON|CPATH$|C_INCLUDE_PATH$)/.test(name)) env[name] = value;
  }
  env.NO_PROXY = env.no_proxy = '127.0.0.1,localhost';
  if (WINDOWS) {
    const local = path.join(home, 'AppData', 'Local'), temp = path.join(local, 'Temp');
    Object.assign(env, { USERPROFILE: home, APPDATA: path.join(home, 'AppData', 'Roaming'), LOCALAPPDATA: local, TEMP: temp, TMP: temp });
  } else {
    env.HOME = home;
  }
  app = await _electron.launch({ executablePath: options.ide, env, cwd: path.dirname(options.ide), timeout: 180000,
    args: process.platform === 'linux' ? ['--no-sandbox', '--disable-gpu'] : [] });
  for (const stream of [app.process().stdout, app.process().stderr]) {
    stream.on('data', chunk => fs.appendFileSync(path.join(out, 'ide.log'), chunk));
  }
  page = await until('the IDE window opens', async () => {
    for (const window of app.windows()) if (/Arduino IDE/.test(await window.title())) return window;
  }, 180000);
  await until('the toolbar is shown', () => page.locator('#arduino-verify-sketch--toolbar').isVisible(), 120000);
  await sleep(60000);          // 一覧の取得など、起動した後の処理が終わるまで
  await resize();
  for (let i = 0; i < 4 && await page.locator('.dialogOverlay').first().isVisible().catch(() => false); i++) {
    log('     closing a dialog: ' + oneLine(await text('.dialogOverlay')).slice(0, 200));
    await page.keyboard.press('Escape');
    await sleep(1500);
  }
}

async function openTab(widget, tab) {
  if (!await page.locator(widget).isVisible().catch(() => false)) await page.locator(tab).click();
  await sleep(2500);
}

/** スケッチブックの一覧から開く（別のウィンドウで開く）。ボードは、ウィンドウごとに選ぶ。ボードを選ぶと、補完などをする
 * 言語サーバーが起動し、スケッチをビルドできたら clangd を起動する */
async function openSketch(name) {
  const before = programs('clangd').length;
  await openTab('#arduino-sketchbook-widget', '#shell-tab-arduino-sketchbook-widget');
  await page.locator('#arduino-sketchbook-widget').getByText(name, { exact: true }).first().dblclick({ timeout: 20000 });
  page = await until(`the window of ${name} opens`, async () => {
    for (const window of app.windows()) if ((await window.title()).startsWith(name + ' ')) return window;
  }, 90000);
  await resize();
  await until('the source is shown', async () => await page.locator('.monaco-editor .view-line').count() > 3, 60000);
  await sleep(8000);
  const board = '.arduino-boards-toolbar-item-container';
  const selected = async () => (await text(board)).trim() === BOARD;
  if (!await selected()) {
    await page.locator(board).click({ timeout: 8000 });
    await sleep(1000);
    await page.getByText('Select other board and port').first().click({ timeout: 8000 });
    await sleep(1500);
    await page.keyboard.type(BOARD);
    await sleep(2500);
    // ほかの文字の一部に当たらないように、ボードの一覧から、名前がまったく同じものを選ぶ（2 つ以上あれば失敗する）
    await page.locator('.dialogOverlay .boards.list').getByText(BOARD, { exact: true }).click({ timeout: 8000 });
    await sleep(500);
    await page.locator('.dialogOverlay .theia-button.main').click({ timeout: 8000 });
    await until('the selected board is shown', selected, 10000);
  }
  await until('clangd, which completes the sketch, starts', async () => programs('clangd').length > before, 120000);
  await sleep(5000);
  if (programs('clangd').length <= before) throw new Error('clangd, which completes the sketch, ended');
}

function checkOutput(all) {
  // GitHub Actions の Windows など、画面の明るさの調整ができないグラフィックスでは、MAME がそのことを表示する
  const wrong = all.split('\n').filter(line => /error|warning|failed/i.test(line)
    && !(WINDOWS && /device does not support full screen gamma correction\.\s*$/.test(line)));
  if (wrong.length) throw new Error('the output has errors or warnings:\n' + all.slice(-2500));
}

async function verify() {
  await page.locator('#arduino-verify-sketch--toolbar').click();
  const all = await until('Verify ends', async () => {
    const now = await output();
    return /Sketch uses \d+ bytes|Compilation error|Error during build/i.test(now) && now;
  }, 420000);
  checkOutput(all);
  await sleep(1500);
  return all.match(/Sketch uses.*/)[0];
}

/** 「書き込み」：MAME のウィンドウが開いてプログラムが動き、画面に expected.txt の内容が出る */
async function upload(name) {
  const snapshots = path.join(out, 'upload-' + name);
  fs.writeFileSync(path.join(ini, 'mame.ini'), `seconds_to_run 15\nsnapshot_directory "${snapshots}"\n`);
  await page.locator('#arduino-upload-sketch--toolbar').click();
  await until('MAME starts', async () => mames().length === 1, 120000)
    .catch(async e => { throw new Error(e.message + '\n' + (await output()).slice(-1500)); });
  await until('MAME ends', async () => mames().length === 0, 120000);
  const all = await until('the speed is shown', async () => {
    const now = await output();
    return /Average speed/.test(now) && now;
  }, 20000).catch(async e => { throw new Error(e.message + '\n' + (await output()).slice(-1500)); });
  checkOutput(all);
  await until('the end of the upload is shown', async () => (await readPopups()).some(popup => /^Done uploading/.test(popup)), 20000);
  const shots = fs.readdirSync(path.join(snapshots, 'rc2014pro'));
  if (shots.length !== 1) throw new Error('the screen of MAME was not saved: ' + shots);
  cp.execFileSync(PYTHON, [path.join(ROOT, 'extras', 'screencheck.py'), path.join(snapshots, 'rc2014pro', shots[0]), name,
    path.join(ROOT, 'tests', 'cpm', name, 'expected.txt')], { encoding: 'utf8', env: { ...process.env, PYTHONUTF8: '1' } });
  return all.match(/Average speed.*/)[0];
}

// ---------------------------------------------------------------------------
// デバッグ

// 実行が止まっている行のブレークポイントは、stackframe-dot の印になる
const MARKS = ['codicon-debug-breakpoint', 'theia-debug-breakpoint', 'codicon-debug-stackframe-dot']
  .map(name => `#theia-main-content-panel [class*="${name}"]:visible`).join(', ');

/** 行番号の左を押して、ブレークポイントを置く（set が false なら外す） */
async function breakpoint(line, set = true) {
  const find = () => page.evaluate(number => {
    const visible = e => e.getBoundingClientRect().height > 0;
    const editor = [...document.querySelectorAll('#theia-main-content-panel .monaco-editor')]
      .find(e => e.offsetParent && e.getBoundingClientRect().height > 60);
    const box = editor.getBoundingClientRect();
    const mark = [...editor.querySelectorAll('.line-numbers')].find(e => e.innerText.trim() === String(number)
      && visible(e) && e.getBoundingClientRect().top >= box.top && e.getBoundingClientRect().bottom < box.bottom);
    const r = mark && mark.getBoundingClientRect();
    return { x: box.left + box.width / 2, y: box.top + box.height / 2, mark: r && [r.left, r.top + r.height / 2] };
  }, line);
  let place = await find();
  await page.mouse.move(place.x, place.y);
  await page.mouse.wheel(0, -3000);
  await sleep(800);
  for (let i = 0; i < 40 && !(place = await find()).mark; i++) {
    await page.mouse.wheel(0, 60);
    await sleep(400);
  }
  if (!place.mark) throw new Error(`line ${line} is not shown`);
  const before = await page.locator(MARKS).count();
  await page.mouse.click(place.mark[0] - 5, place.mark[1]);
  await page.mouse.move(place.x, place.y);
  await sleep(1500);
  const after = await page.locator(MARKS).count();
  if (set ? after <= before : after >= before) {
    throw new Error(`the breakpoint at line ${line} does not change (marks: ${before} -> ${after})`);
  }
}

const clickStart = async (times = 1, interval = 0) => {
  for (let i = 0; i < times; i++) {
    await page.locator('#arduino-start-debug').click({ noWaitAfter: true, timeout: 8000 });
    await sleep(interval);
  }
};
const press = title => page.locator(`.debug-toolbar [title="${title}"]`).first().click({ timeout: 8000 });

/** place（関数とファイルの行の正規表現）で止まるのを待つ */
async function paused(place, ms = 30000) {
  return until(`stops at ${place}`, async () => {
    const all = oneLine(await debugView());
    return /PAUSED|STOPPED/i.test(all) && place.test(all) && all;
  }, ms).catch(async e => {
    // MAME を起動できない理由は、「gdb-server」のタブにだけ出る
    throw new Error(`${e.message}\n${(await debugView()).slice(0, 1500)}\n${await text('.xterm-rows')}\n${processes()}`);
  });
}
const inSetup = /setup@\S+ Debug\.ino ?19:/, afterAdd = /setup@\S+ Debug\.ino ?(19|20):/;
const running = () => until('the program is running', async () => /RUNNING/i.test(await debugView()), 20000);

/** 変数のグループ（Local など）を、value が見えるまで開く */
async function expand(group, value) {
  for (let i = 0; i < 6; i++) {
    const shown = await variables();
    if (value.test(shown)) return shown.match(value)[0];
    const row = page.locator('#debug').getByText(group, { exact: true }).first();
    await row.scrollIntoViewIfNeeded().catch(() => { });
    await row.click({ timeout: 5000 }).catch(() => { });
    await sleep(3000);
  }
  throw new Error(`${group} does not have ${value}: ${await variables()}`);
}

/** 「デバッグ コンソール」を、下から上まで読み、赤い字（GDB と拡張のエラーと警告）がないことを確かめる。
 * 一覧は、見えている行だけが作られる */
async function checkConsole() {
  const list = page.locator('#debug-console');
  if (!await list.isVisible()) await page.locator('#shell-tab-debug-console').click({ timeout: 8000 });
  await sleep(1000);
  const box = await list.boundingBox();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  // 一覧は、開いた直後は先頭を表示していることがあるので、先に末尾まで動かす
  const position = () => page.evaluate(() =>
    Math.max(...[...document.querySelectorAll('#debug-console *')].map(e => e.scrollTop)));
  for (let last = -1, now = await position(); now !== last;) {
    await page.mouse.wheel(0, 100000);
    await sleep(500);
    [last, now] = [now, await position()];
  }
  const lines = new Set(), red = new Set();
  // cortex-debug は、起動した命令や、変数の一覧を読んだことも、エラーと同じ赤い字で書く
  const own = /^(Launching GDB:|Launching gdb-server:|Reading symbols from |Finished reading symbols from |Thread Warning: watch: )/;
  for (let top = 1, i = 0; top > 0; i++) {
    if (i > 300) throw new Error('cannot read the Debug Console up to the top');
    const now = await page.evaluate(() => ({
      top: Math.max(...[...document.querySelectorAll('#debug-console *')].map(e => e.scrollTop)),
      rows: [...document.querySelectorAll('#debug-console [class*="theia-console-"]')]
        .map(e => ({ line: e.innerText.trim(), red: !!e.closest('.theia-console-error') })),
    }));
    for (const row of now.rows) {
      lines.add(row.line);
      if (row.red && !own.test(row.line)) red.add(row.line);
    }
    top = now.top;
    await page.mouse.wheel(0, -100);
    await sleep(300);
  }
  const all = [...lines].join('\n');
  if (!/Temporary breakpoint 1, /.test(all)) throw new Error('cannot read the Debug Console:\n' + all.slice(-1500));
  if (red.size) throw new Error('the Debug Console has errors or warnings:\n' + [...red].join('\n'));
  return `${lines.size} lines`;
}

/** 「停止」：MAME が終わり、一覧にデバッグが残らない */
async function stop() {
  await press('Stop');
  await until('MAME ends', async () => mames().length === 0, 30000).catch(e => {
    const left = processes();
    killMames();
    throw new Error(`${e.message}\n${left}`);
  });
  await noSession();
}
const noSession = () => until('no debug session is left in the list', async () => await threads() === '', 15000)
  .catch(async e => { throw new Error(`${e.message}: ${await threads()}`); });

/** 一覧にあるデバッグが 1 つだけで、止まっている */
async function oneSession() {
  const list = await threads();
  if (!/Thread 1 PAUSED/.test(list) || list.includes(BOARD) || (list.match(/Thread/g) || []).length !== 1) {
    throw new Error('debug sessions in the list: ' + list);
  }
}

/** seconds 秒の間、MAME の数と IDE の表示を調べる：{max: 同時に動いた最大の数, now: 最後の数} */
async function watch(seconds) {
  const start = Date.now(), changes = [];
  let max = 0;
  while (Date.now() - start < seconds * 1000) {
    const now = mames();
    max = Math.max(max, now.length);
    if (String(now) !== changes[changes.length - 1]) changes.push(String(now));
    await readPopups();
    await sleep(700);
  }
  return { max, now: mames().length, changes: changes.map(ids => `[${ids}]`).join(' -> ') };
}

/** 動いた MAME が 1 つだけで、setup() で止まり、操作できる */
async function startedOnce(seconds) {
  const result = await watch(seconds);
  if (result.max !== 1 || result.now !== 1) {
    throw new Error(`not exactly one MAME: at most ${result.max}, ${result.now} at the end (${result.changes})\n${processes()}`);
  }
  await paused(inSetup);
  await oneSession();
}
async function steps() {
  await press('Step Into');
  await paused(/add@\S+ Debug\.ino ?13:/);
  await press('Step Out');
  await paused(afterAdd);
}

// ---------------------------------------------------------------------------

async function installItems(url) {
  await required('add the URL to Preferences', async () => {
    await page.locator('.monaco-editor').first().click({ timeout: 5000 }).catch(() => { });
    await page.keyboard.press(COMMAND_KEY + '+Comma');
    await page.locator('#arduino-settings-dialog-container .theia-input.stretch.with-margin').fill(url, { timeout: 15000 });
    await page.locator('#arduino-settings-dialog-container .theia-button.main').click();
    await until('the index is downloaded', async () => fs.existsSync(path.join(data, path.basename(url))), 60000);
    await sleep(15000);
  });
  await required('install with Boards Manager (the tools are downloaded too)', async () => {
    await openTab('#boards-list-widget', '#shell-tab-boards-list-widget');
    await page.locator('#boards-list-widget input').first().fill('Z80 Core');
    await sleep(6000);
    const entry = page.locator('#boards-list-widget .component-list-item', { hasText: 'Z80 Core' }).first();
    await entry.hover();
    await entry.locator('button', { hasText: /install/i }).first().click({ timeout: 10000 });
    await until('the installation ends', async () => {
      const now = await entry.innerText();
      return /installed|remove/i.test(now) && !/^\s*install\s*$/im.test(now);
    }, 900000).catch(async e => { throw new Error(`${e.message}\n${(await output()).slice(-2000)}`); });
    await sleep(3000);
    checkOutput(await output());
    const tools = path.join(data, 'packages', 'Z80Core', 'tools', 'z80-tools');
    const deps = path.join(tools, fs.readdirSync(tools)[0], 'deps');
    if (!fs.existsSync(path.join(deps, 'packages'))) throw new Error('the tools were not downloaded at the installation: ' + deps);
    await readPopups();
  });
}

/** 入っている Core のフォルダ */
function core() {
  const cores = path.join(data, 'packages', 'Z80Core', 'hardware', 'z80');
  return path.join(cores, fs.readdirSync(cores)[0]);
}

/** 「書き込み」の MAME に mame.ini を読ませて、終わる時刻と、画面を保存する場所を決める。Core のファイルを変えると、
 * 次の検証か書き込みまで言語サーバーが起動できないので、インストールした後の確認が済んでから変える */
function setMameOptions() {
  fs.writeFileSync(path.join(core(), 'boards.local.txt'), `cpm.menu.mamedebug.none.upload.mame_flags=-inipath "${ini}"\n`);
}

async function sketchItems() {
  await required('open multi_file-1 and select the board', () => openSketch('multi_file-1'));
  await item('verify multi_file-1', verify);
  await item('stop at a breakpoint in the second tab, and show the Global and Static variables', async () => {
    await page.locator('#theia-main-content-panel .p-TabBar-tab:visible', { hasText: 'tab-2.c' }).first().click({ timeout: 8000 });
    await sleep(3000);
    await breakpoint(11);
    await clickStart();
    await sleep(5000);
    await openTab('#debug', '#shell-tab-debug');
    await paused(/tab_message@\S+ tab-2\.c ?11:/, 60000);
    const shown = [await expand('Global', /tab_count: ?41/)];
    await page.locator('#debug').getByText('Global', { exact: true }).first().click();
    await sleep(1500);
    shown.push(await expand('Static', /tab_calls: ?0/));
    return shown.join(', ');
  });
  await item('no errors or warnings in the Debug Console', checkConsole);
  await item('MAME ends after Stop', stop);
  setMameOptions();
  await item('upload multi_file-1', () => upload('multi_file-1'));
  await required('open StdLib and select the board', () => openSketch('StdLib'));
  await item('verify StdLib', verify);
  await item('upload StdLib', () => upload('StdLib'));
}

/** Debug を検証して、デバッグを開始する。その間に、verified を実行する */
async function openDebug(verified = async () => { }) {
  await required('open Debug and select the board', () => openSketch('Debug'));
  await item('verify Debug', verify);
  await verified();
  await item('Start Debugging stops at a breakpoint', async () => {
    await breakpoint(19);
    await clickStart();
    await sleep(5000);
    await openTab('#debug', '#shell-tab-debug');
    await paused(inSetup, 60000);
  });
}

/** 入れてある Core（--home）で、入れ方によって変わる項目 */
async function installedItems() {
  await openDebug(async () => {
    setMameOptions();
    await item('upload Debug', () => upload('Debug'));
  });
  await item('no errors or warnings in the Debug Console', checkConsole);
  await item('MAME ends after Stop', stop);
  if (options.deploy) await item('make deploy while the IDE is open: the Core is replaced, or the previous one is kept', deploy);
  await Promise.race([app.close().catch(() => { }), sleep(15000)]);
}

/** Core を入れ替えるか、前の Core（setMameOptions のファイルがある）を残したまま、IDE を閉じるように案内して失敗する */
async function deploy() {
  let output, replaced = true;
  try {
    output = cp.execSync(options.deploy, { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'], timeout: 300000 });
  } catch (e) {
    [output, replaced] = [e.stdout + e.stderr, false];
  }
  const files = ['boards.txt', 'boards.local.txt'].map(name => fs.existsSync(path.join(core(), name)));
  if (String(files) !== String([true, !replaced]) || !replaced && !/Close Arduino IDE/.test(output)) {
    throw new Error(`replaced: ${replaced}, boards.txt and boards.local.txt exist: ${files}\n${output}`);
  }
  return output.trim();
}

async function debugItems() {
  await openDebug();
  await item('step into', async () => {
    await press('Step Into');
    await paused(/add@\S+ Debug\.ino ?13:/);
  });
  await item('watch expression', async () => {
    await page.locator('#debug .theia-view-container-part-header', { hasText: /^\s*watch/i }).first().hover({ timeout: 8000 });
    await sleep(500);
    await page.locator('#debug [title="Add Expression"]').first().click({ timeout: 8000 });
    await sleep(1000);
    await page.keyboard.type('a * 10 + b');
    await page.keyboard.press('Enter');
    await until('a * 10 + b is 34', async () => /a \* 10 \+ b: ?34\b/.test(oneLine(await debugView())), 15000);
  });
  await item('step over, and the Local variables change', async () => {
    await press('Step Over');
    await paused(/add@\S+ Debug\.ino ?14:/);
    return expand('Local', /sum: ?7\b/);
  });
  await item('show the register values', () => expand('Registers', /\bpc: ?\S+/i));
  await item('step out', async () => {
    await press('Step Out');
    await paused(afterAdd);
  });
  await item('continue to a breakpoint added while paused', async () => {
    await breakpoint(31);
    await press('Continue');
    await paused(/next@\S+ Debug\.ino ?31:/);
  });
  await item('after removing a breakpoint, restart and continue do not stop there', async () => {
    await breakpoint(31, false);
    await press('Restart');
    await sleep(4000);
    await paused(inSetup);
    await press('Continue');
    await running();
    await sleep(5000);
    if (/PAUSED/i.test(await debugView())) throw new Error('stopped: ' + (await debugView()).slice(0, 800));
  });
  await item('restart while running stops at the first breakpoint', async () => {
    await press('Restart');
    await sleep(4000);
    await paused(inSetup);
  });
  await item('restart while paused stops at the first breakpoint', async () => {
    await press('Continue');
    await running();
    await sleep(2000);
    await press('Pause');
    await paused(/./);
    await press('Restart');
    await sleep(4000);
    await paused(inSetup);
  });
  await item('Reset device stops at the first breakpoint', async () => {
    await page.locator('.debug-toolbar').getByText(/Reset\s+device/).first().click({ timeout: 8000 });
    await sleep(4000);
    await paused(inSetup);
  });
  await item('no errors or warnings in the Debug Console (2)', checkConsole);
  await item('MAME ends after Stop (2)', stop);
  await item('export the compiled files to the sketch folder', async () => {
    await page.locator('#theia-main-content-panel .monaco-editor .view-line').first().click({ timeout: 8000 });
    await page.keyboard.press(COMMAND_KEY + '+Alt+KeyS');
    const folder = path.join(book, 'Debug', 'build', 'Z80Core.z80.cpm');
    return until('8 kinds of files are created', async () => {
      const files = fs.readdirSync(folder);
      return ['.com', '.elf', '.gdb', '.map', '.cdb', '.hex', '.ihx', '.noi'].every(x => files.includes('Debug.ino' + x)) && files.join(' ');
    }, 90000);
  });
}

/** 「デバッグの開始」「停止」が重なったときと、MAME・IDE を閉じたとき */
async function startItems() {
  for (const [times, interval] of [[5, 150], [2, 300], [4, 1500]]) {
    await item(`Start Debugging ${times} times every ${interval} ms: one MAME, and it can be operated`, async () => {
      await clickStart(times, interval);
      await startedOnce(30);
      await steps();
      await stop();
    });
    await sleep(3000);
  }
  await item('Start Debugging while debugging: one MAME, and it can be operated', async () => {
    await clickStart();
    await startedOnce(15);
    await clickStart();
    await startedOnce(20);
    await steps();
  });
  await item('stop and start at once, 3 times', async () => {
    stoppedStarting = true;
    for (let i = 0; i < 3; i++) {
      await press('Stop');
      await clickStart();
      await startedOnce(15);
    }
    await steps();
    await stop();
  });
  for (const ms of [1000, 2500, 5000]) {
    await item(`stop ${ms / 1000} seconds after the start: no MAME is left`, async () => {
      await sleep(3000);
      await clickStart();
      await sleep(ms);
      stoppedStarting = true;
      await press('Stop');
      const result = await watch(15);
      if (result.now) {
        killMames();
        throw new Error('MAME is left: ' + result.changes);
      }
      await noSession();
    });
  }
  for (const ms of [800, 2500, 5000]) {
    await item(`stop ${ms / 1000} seconds after the start, and start at once: stops, and it can be operated`, async () => {
      await sleep(3000);
      await clickStart();
      await sleep(ms);
      stoppedStarting = true;
      await press('Stop');
      await clickStart();
      await startedOnce(20);
      await stop();
    });
  }
  await item('change the source while debugging, verify and start: the new program runs', async () => {
    await clickStart();
    await startedOnce(15);
    const [before] = mames(), sketch = path.join(book, 'Debug', 'Debug.ino');
    fs.writeFileSync(sketch, fs.readFileSync(sketch, 'utf8').replace('{ 3, 4 }', '{ 5, 6 }'));
    await sleep(4000);
    await verify();
    await clickStart();
    await startedOnce(20);
    if (mames()[0] === before) throw new Error('MAME still runs the previous program');
    await press('Step Into');
    await paused(/add@\S+ Debug\.ino ?13:/);
    const shown = await expand('Local', /a: ?5\b/);
    await stop();
    return shown;
  });
  await item('close MAME while running: the debug session ends', async () => {
    await clickStart();
    await startedOnce(15);
    await press('Continue');
    await running();
    await sleep(3000);
    killMames();
    await noSession();
    await readPopups();
  });
  await item('close MAME while paused: the debug session ends', async () => {
    await clickStart();
    await startedOnce(15);
    await steps();
    killMames();
    await noSession();
    await readPopups();
  });
  await item('debug while the MAME of an upload is open: it stays open after Stop', async () => {
    fs.writeFileSync(path.join(ini, 'mame.ini'), '');
    await page.locator('#arduino-upload-sketch--toolbar').click();
    await until('the MAME of the upload starts', async () => mames().length === 1, 120000);
    const [uploaded] = mames();
    await sleep(6000);
    killedUpload = true;
    await clickStart();
    const result = await watch(20);
    if (result.max !== 2 || result.now !== 2) throw new Error('not exactly two MAMEs: ' + result.changes);
    await paused(inSetup, 60000);
    await oneSession();
    await press('Stop');
    await sleep(5000);
    const left = mames();
    killMames();
    if (String(left) !== uploaded) throw new Error(`MAME left: [${left}] (the MAME of the upload is ${uploaded})`);
    await sleep(3000);
  });
  await item('close the IDE while debugging: MAME ends', async () => {
    await clickStart();
    await startedOnce(15);
    await readPopups();
    const closing = app.close().catch(() => { });
    await Promise.race([closing, sleep(15000)]);
    await until('MAME ends', async () => mames().length === 0, 20000)
      .catch(e => { throw new Error(`${e.message}\n${processes()}`); });
  });
}

// ---------------------------------------------------------------------------

/** インデックスとアーカイブを配るサーバー（extras/test-package.py）を起動して、URL を返す */
function serve() {
  const server = cp.spawn(PYTHON, [path.join(ROOT, 'extras', 'test-package.py'), '--work', path.join(work, 'server'),
    '--files', path.resolve(options.files), 'serve'], { stdio: ['pipe', 'pipe', 'inherit'] });
  return new Promise((resolve, reject) => {
    let all = '';
    server.stdout.on('data', chunk => {
      all += chunk;
      const url = all.match(/^http:\S+/m);
      if (url) resolve(url[0]);
    });
    server.on('exit', code => reject(new Error(`the server ended (${code}): ${all}`)));
  });
}

function prepare() {
  if (mames().length) throw new Error('MAME is running. Quit it before running this.');
  for (const folder of [out, ini, book]) fs.mkdirSync(folder, { recursive: true });
  for (const name of options.home ? ['Debug'] : ['multi_file-1', 'StdLib', 'Debug']) {
    const target = path.join(book, name);
    fs.mkdirSync(target);
    for (const file of fs.readdirSync(path.join(ROOT, 'tests', 'cpm', name))) {
      if (/\.(ino|c|h|S)$/.test(file)) fs.copyFileSync(path.join(ROOT, 'tests', 'cpm', name, file), path.join(target, file));
    }
  }
  const config = path.join(home, '.arduinoIDE', 'arduino-cli.yaml'), slash = name => name.replace(/\\/g, '/');
  if (!options.home) {
    fs.mkdirSync(path.dirname(config));
    fs.writeFileSync(config, 'board_manager:\n  additional_urls: []\n'
      + `directories:\n  data: "${slash(data)}"\n  user: "${slash(book)}"\n`);
    // Windows で「ドキュメント」がないと、IDE の中の arduino-cli が警告を出し、IDE はそれをエラーと見なして、起動が終わらない
    if (WINDOWS) {
      for (const name of [['Documents'], ['AppData', 'Local', 'Temp'], ['AppData', 'Roaming']]) {
        fs.mkdirSync(path.join(home, ...name), { recursive: true });
      }
    }
  }
  if (!WINDOWS) return;
  // IDE は最初の起動で arduino:avr を入れ、そのドライバーの確認の画面で止まる。先に、ドライバーなしで入れておく
  const cli = path.join(path.dirname(options.ide), 'resources', 'app', 'lib', 'backend', 'resources', 'arduino-cli.exe');
  for (const args of [['core', 'update-index'], ['core', 'install', 'arduino:avr', '--skip-post-install']]) {
    cp.execFileSync(cli, ['--config-file', config, ...args], { stdio: ['ignore', 'ignore', 'inherit'] });
  }
}

(async () => {
  prepare();
  const url = options.files && await serve();
  await launch();
  if (url) {
    await installItems(url);
    await sketchItems();
    await debugItems();
    await startItems();
  } else {
    await installedItems();
  }
  log(`\npassed: ${passed}, failed: ${failed.length}`);
  for (const name of failed) log(' ' + name);
  process.exit(failed.length ? 1 : 0);
})().catch(async e => {
  log(`FAIL: ended before all the items were checked (passed: ${passed}, failed: ${failed.length}): ${e.stack}`);
  if (page) await page.screenshot({ path: path.join(out, 'FAIL.jpg'), type: 'jpeg', timeout: 20000 }).catch(() => { });
  process.exit(1);
});
