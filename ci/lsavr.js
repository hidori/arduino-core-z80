const { _electron } = require('playwright'), fs=require('fs'), path=require('path'), cp=require('child_process');
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const home=process.argv[2], names=process.argv.slice(3);
(async()=>{
 fs.rmSync(home,{recursive:true,force:true});
 const book=home+'/Arduino'; fs.mkdirSync(book+'/hardware/Z80Core',{recursive:true});
 
 for(const n of names) cp.execSync(`mkdir -p "${book}/${n}"; printf 'void setup() {\\n  pinMode(13, OUTPUT);\\n}\\n\\nvoid loop() {\\n}\\n' > "${book}/${n}/${n}.ino"`);
 const env={}; for(const [k,v] of Object.entries(process.env)) if(!/^(NODE_|Z80CORE_|ARDUINO_|XDG_|LC_|LANG$|PYTHON)/.test(k)) env[k]=v;
 env.HOME=home; env.NO_PROXY=env.no_proxy='127.0.0.1,localhost'; 
 const app=await _electron.launch({executablePath:''+process.env.IDE+'',env,args:['--no-sandbox','--disable-gpu'],timeout:60000});
 for(const s of [app.process().stdout,app.process().stderr]) s.on('data',c=>fs.appendFileSync(''+process.env.OUT+'/ide.log',c));
 const win=async(re,ms=60000)=>{for(const e=Date.now()+ms;Date.now()<e;){for(const w of app.windows()) if(re.test(await w.title().catch(()=>''))) return w; await sleep(300);} throw Error('no window '+re)};
 let page=await win(/Arduino IDE/); await page.locator('#arduino-verify-sketch--toolbar').waitFor({timeout:120000}); await sleep(8000);
 const rs=()=>app.evaluate(({BrowserWindow})=>{for(const w of BrowserWindow.getAllWindows()) if(w.isVisible()) w.setBounds({x:0,y:0,width:1280,height:900})}); await rs(); await page.locator('#shell-tab-arduino-sketchbook-widget').waitFor({timeout:180000}); await page.screenshot({path:''+process.env.OUT+'/first.jpg',type:'jpeg',quality:50}); for(let i=0;i<3&&await page.locator('.dialogOverlay').first().isVisible().catch(()=>false);i++){await page.keyboard.press('Escape');await sleep(1000)}
 const pop=async()=>{for(const w of app.windows()) for(const t of await w.evaluate(()=>[...document.querySelectorAll('.theia-notification-list-item')].map(e=>e.innerText.replace(/\s+/g,' ').slice(0,200))).catch(()=>[])) if(!/download|index/i.test(t)) console.log('  popup',(await w.title()).slice(0,20),t)};
 await sleep(75000);
 await page.locator('#shell-tab-boards-list-widget').click(); await sleep(2500);
 await page.locator('#boards-list-widget input').first().fill('megaAVR'); await sleep(6000);
 const en=page.locator('#boards-list-widget .component-list-item',{hasText:'Arduino megaAVR Boards'}).first(); await en.hover();
 await en.locator('button',{hasText:/install/i}).first().click({timeout:10000});
 for(const e=Date.now()+200000;Date.now()<e&&!/installed|remove/i.test(await en.innerText());) await sleep(1000);
 console.log('installed:',(await en.innerText()).replace(/\s+/g,' ').slice(0,120)); await sleep(5000);
 for(const n of names){
  if(!await page.locator('#arduino-sketchbook-widget').isVisible()) await page.locator('#shell-tab-arduino-sketchbook-widget').click();
  await sleep(1500);
  await page.locator('#arduino-sketchbook-widget').getByText(n,{exact:true}).first().dblclick({timeout:20000});
  page=await win(new RegExp('^'+n+' ')); await rs(); await sleep(6000);
  const b='.arduino-boards-toolbar-item-container';
  if(!/Arduino Nano Every/.test(await page.locator(b).innerText())){
   await page.locator(b).click(); await sleep(800); await page.getByText('Select other board and port').first().click(); await sleep(1200);
   await page.keyboard.type('Arduino Nano Every'); await sleep(2000); await page.locator('.dialogOverlay').getByText('Arduino Nano Every').first().click(); await sleep(500);
   await page.locator('.dialogOverlay .theia-button.main').click();
  }
  await sleep(15000); console.log(n, cp.execSync('pgrep -c als.real || true').toString().trim()); await pop();
  await page.screenshot({path:`${process.env.OUT}/${n}.jpg`,type:'jpeg',quality:50});
 }
 await Promise.race([app.close().catch(()=>{}),sleep(8000)]); process.exit(0);
})().catch(e=>{console.log(e.stack.slice(0,600));process.exit(1)});
