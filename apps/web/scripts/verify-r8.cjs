// Invoked only by scripts/verify_r8.py against synthetic, newly extracted local builds.
const { chromium, expect } = require('@playwright/test');
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { readFile, writeFile } = require('node:fs/promises');
const path = require('node:path');
const [base,out,phase,build] = process.argv.slice(2);
assert.match(base,/^http:\/\/127\.0\.0\.1:\d+$/);
assert.ok(['fresh','restored','damaged'].includes(phase));
const target = file => path.join(out,file);
const save = (name,value) => writeFile(target(name),JSON.stringify(value,null,2)+'\n','utf8');
const hash = data => createHash('sha256').update(data).digest('hex');
const checks=[], external=[], errors=[];
const note = msg => { checks.push(msg); console.log(msg); };
const fixtureName='fixture.json';
const title='工作区演示 · 本地视图';
function syntheticPdb() {
  const lines=['HEADER    SOFTWARE RENDERING FIXTURE ONLY'];
  let serial=0;
  for (let n=1;n<=8;n++) {
    for (const [name,dx,dy,dz] of [['N',0,0,0],['CA',1.2,.4,.1],['C',2.5,0,.2],['O',2.7,-1.1,.2]]) {
      const x=(n-4)*3.7+dx, y=Math.sin(n*.9)*1.4+dy, z=Math.cos(n*.9)*1.2+dz;
      const pos=[x,y,z].map(t=>t.toFixed(3).padStart(8)).join('');
      const line='ATOM  '+String(++serial).padStart(5)+'  '+name.padEnd(3)+' GLY A'+String(n).padStart(4)+'    '+pos+'  1.00 20.00          '+name[0].padStart(2)+'  ';
      assert.equal(line.length,80);
      lines.push(line);
    }
  }
  return Buffer.from(lines.join('\n')+'\nTER\nEND\n','ascii');
}
let browser,ctx,page,state;
const button = name => page.getByRole('button',{name,exact:true});
const select = name => page.getByLabel(name,{exact:true});
const tid = name => page.getByTestId(name);
async function api(method,route,data,status=200) {
  const r=await ctx.request.fetch(base+route,{method,data,maxRedirects:0});
  if(r.status()!==status) throw new Error(route+' '+r.status()+' '+(await r.text()).slice(0,250));
  return r.json();
}
async function download(label) {
  const p=page.waitForEvent('download');
  await page.getByText(label,{exact:true}).click();
  return readFile(await (await p).path());
}
async function navigate(view) {
  await page.goto(base+'/#'+view,{waitUntil:'domcontentloaded'});
  await expect(select('当前项目')).toBeEnabled({timeout:20000});
  await select('当前项目').selectOption(state.project_id);
}
async function widths(label) {
  const d=await page.evaluate(()=>({width:innerWidth,height:innerHeight,document:document.documentElement.scrollWidth}));
  assert.ok(d.document<=d.width+1,label+' overflow '+JSON.stringify(d));
  note(label+': '+d.width+'px, no page overflow');
}
async function capture(name) {
  await page.screenshot({path:target(phase+'-'+name+'.png'),animations:'disabled',fullPage:false});
}
async function seed() {
  const project=await api('POST','/api/projects',{name:'示例工作区 · 本地验收'},201);
  state={project_id:project.id};
  await navigate('files');
  const pdb=syntheticPdb();
  const buffers={'demo.pdb':pdb,'copy.pdb':pdb,'toy.fasta':Buffer.from('>software-test\nABCDXYZ\n')};
  await tid('upload-input').setInputFiles(Object.entries(buffers).map(([name,buffer])=>({name,buffer,mimeType:'application/octet-stream'})));
  await expect(tid('file-list').locator('.file-name')).toHaveCount(3,{timeout:20000});
  const files=await api('GET','/api/files?project_id='+state.project_id);
  assert.equal(files.length,3);
  state.files=files.map(({name,id,sha256})=>({name,id,sha256}));
  for (const f of state.files) assert.equal(hash(buffers[f.name]),f.sha256);
  state.source=state.files.find(f=>f.name==='demo.pdb');
  note('real UI imported 3 synthetic files; all recorded SHA-256 match');
  await page.goto(base+'/#files');
  await expect(page.getByLabel('原始文件文本预览',{exact:true})).toContainText('ABCDXYZ');
  await select('文件排序').selectOption('name');
  await button('只看相同内容').click();
  await expect(tid('file-list').locator('.file-name')).toHaveCount(2);
  await expect(page.getByLabel('文件详情',{exact:true})).toHaveCount(0);
  await expect(page.locator('.preview-panel')).toHaveCount(0);
  await expect(page.getByText('ABCDXYZ',{exact:false})).toHaveCount(0);
  await button('取消同内容筛选').click();
  await expect(page.getByLabel('原始文件文本预览',{exact:true})).toContainText('ABCDXYZ');
  await select('搜索项目文件').fill('copy.');
  await expect(page.locator('.preview-panel')).toHaveCount(0);
  await tid('file-list').locator('.file-name').filter({hasText:'copy.pdb'}).click();
  const preview=page.getByLabel('原始文件文本预览',{exact:true});
  await expect(preview).toContainText('SOFTWARE RENDERING FIXTURE');
  await expect(preview).not.toContainText('ABCDXYZ');
  await select('搜索项目文件').fill('no results');
  await expect(page.locator('.preview-panel')).toHaveCount(0);
  await expect(page.getByLabel('文件详情',{exact:true})).toHaveCount(0);
  await select('搜索项目文件').fill('');
  await tid('file-list').locator('.file-name').filter({hasText:'toy.fasta'}).click();
  await expect(preview).toContainText('ABCDXYZ');
  await button('只看相同内容').click();
  await expect(page.locator('.preview-panel')).toHaveCount(0);
  note('hidden records hide both preview and detail; clear filter reopens the right file; no stale text when switching');

  await select('搜索项目文件').fill('DEMO');
  await expect(tid('file-list').locator('.file-name')).toHaveCount(1);
  await select('搜索项目文件').fill(state.source.sha256.slice(0,13));
  await expect(tid('file-list').locator('.file-name')).toHaveCount(2);
  await expect(select('文件排序')).toHaveValue('name');
  const manifest=JSON.parse(await download('导出清单 · JSON'));
  assert.deepEqual(manifest.files.map(f=>f.name),['copy.pdb','demo.pdb']);
  assert.equal(manifest.schema,'StructuraLab/file-list/v1');
  assert.equal(manifest.files[0].sha256,manifest.files[1].sha256);
  assert.ok(manifest.files.every(f=>!('id' in f)&&!('project_id' in f)));
  await save('filtered-files.json',manifest);
  await select('搜索项目文件').fill('');
  await select('搜索项目文件').blur();
  await widths('file table');
  await capture('files');
  note('duplicate filter, name/hash search, stable sort and two-row manifest verified');
  const result=await api('POST','/api/tasks',{tool_id:'structure_summary',file_id:state.source.id,parameters:{}},202);
  await expect.poll(async()=>{
    state.task=await api('GET','/api/tasks/'+result.id);
    return state.task.status;
  },{timeout:30000,intervals:[100,250,500]}).toBe('completed');
  assert.ok(state.task.results.length>0);
  state.task={id:state.task.id,results:state.task.results.map(({id,name,sha256})=>({id,name,sha256}))};
  note('one local summary job completed: '+state.task.results.length+' outputs');
  await button('打开三维视图 demo.pdb v1').click();
  await expect(page).toHaveURL(new RegExp('#visualization[?]fileId='+state.source.id+'$'));
  await ready();
  await capture('viewer');
  await select('导出宽度').fill('640'); await select('导出高度').fill('480');
  await select('导出透明背景').setChecked(true);
  await button('生成图片预览').click();
  await expect(tid('view-export-preview')).toBeVisible({timeout:45000});
  await expect(button('生成图片预览')).toBeEnabled();
  const png=await download('下载 PNG');
  assert.equal(png.subarray(0,8).toString('hex'),'89504e470d0a1a0a');
  assert.equal(png.readUInt32BE(16),640);
  assert.equal(png.readUInt32BE(20),480);
  const pixels=await tid('view-export-preview').evaluate(async img=>{
    await img.decode();
    const canvas=document.createElement('canvas'); canvas.width=img.naturalWidth;canvas.height=img.naturalHeight;
    const ctx=canvas.getContext('2d');ctx.drawImage(img,0,0);const p=ctx.getImageData(0,0,canvas.width,canvas.height).data;
    let clear=0,opaque=0;const colors=new Set();
    for(let i=0;i<p.length;i+=4) {
      if(p[i+3]===0) clear++;
      if(p[i+3]===255) opaque++;
      if(p[i+3]) colors.add((p[i]<<16)|(p[i+1]<<8)|p[i+2]);
    }
    return {clear,opaque,colors:colors.size};
  });
  assert.ok(pixels.clear>50 && pixels.opaque>50 && pixels.colors>24,JSON.stringify(pixels));
  state.pixels=pixels;
  await writeFile(target('render.png'),png);
  await select('视图名称').fill(title);
  const pending=page.waitForResponse(r=>r.url().endsWith('/api/view-exports')&&r.request().method()==='POST');
  await button('保存到项目').click();
  const response=await pending;
  assert.equal(response.status(),201,await response.text());
  const view=await response.json();
  state.view={id:view.id,artifacts:view.artifacts};
  assert.equal(view.artifacts.find(a=>a.name==='view.png').sha256,hash(png));
  assert.deepEqual(view.artifacts.map(a=>a.name).sort(),['provenance.json','view-state.json','view.png']);
  await save(fixtureName,state);
  note('one-click viewer, 32 atoms, real 640x480 transparent PNG and three saved attachments; '+JSON.stringify(pixels));
}
async function ready() {
  await expect(tid('molstar-ready')).toHaveAttribute('data-ready','true',{timeout:45000});
  await expect(tid('molstar-ready')).toHaveAttribute('data-atom-count','32');
}
async function checkHashes() {
  const targets=[];
  for(const f of state.files) targets.push(['/api/files/'+f.id+'/download',f.sha256]);
  for(const r of state.task.results) targets.push(['/api/results/'+r.id+'/download',r.sha256]);
  for(const a of state.view.artifacts) targets.push(['/api/view-exports/'+state.view.id+'/artifacts/'+a.name+'?project_id='+state.project_id,a.sha256]);
  for (const [route,digest] of targets) {
    const response=await ctx.request.get(base+route,{maxRedirects:0});
    assert.equal(response.status(),200,route);
    assert.equal(hash(await response.body()),digest,route);
  }
  note(targets.length+' downloaded originals/results/attachments match original SHA-256');
  return targets.length;
}
async function reopen() {
  await navigate('figures');
  const row=tid('view-export-row').filter({hasText:title});
  await expect(row).toHaveAttribute('data-view-id',state.view.id,{timeout:20000});
  await row.click();
  await button('恢复此视图').click();
  await expect(tid('view-restore-status')).toContainText('已恢复',{timeout:45000});
  await ready();
  await page.reload();
  await expect(tid('view-restore-status')).toContainText('已恢复',{timeout:45000});
  await ready();
  await capture('reopened');
  note('saved view restored from new installation and browser profile, then reloaded');
}
async function diagnostics(count) {
  await navigate('settings');
  await expect(tid('runtime-info')).toContainText('运行中');
  assert.equal((await tid('runtime-info').innerText()).split('未就绪（可选）').length-1,2);
  await button('校验当前项目').click();
  await expect(tid('audit-result')).toContainText(phase==='damaged'?'1 份异常':count+' / '+count+' 份校验一致',{timeout:15000});
  if (phase==='damaged') await expect(tid('audit-result')).toContainText('内容不符');
  const doc=JSON.parse(await download('下载诊断 JSON'));
  assert.equal(doc.build,build);assert.equal(doc.integrity.checked,count);
  assert.equal(doc.integrity.failed,phase==='damaged'?1:0);
  for(const s of [...state.files.flatMap(f=>[f.name,f.id,f.sha256]),state.project_id,'C:\\','示例工作区','\\Users\\']) assert.ok(!JSON.stringify(doc).includes(s));
  await save(phase+'-diagnostic.json',doc);
  await tid('audit-result').scrollIntoViewIfNeeded();
  await widths('diagnostics desktop');
  await capture('diagnostics');
  note('both optional tools absent, project audit and aggregate-only diagnostic download verified');
  if(phase==='fresh') {
    const theme=button('切换深色主题');
    if(await theme.isVisible()) await theme.click();
    await page.setViewportSize({width:390,height:844});
    await tid('audit-result').scrollIntoViewIfNeeded();
    await widths('diagnostics mobile');
    await capture('mobile');
    await page.goto(base+'/#files');
    await expect(tid('file-list').locator('.file-name')).toHaveCount(2);
    await button('取消同内容筛选').click();
    await expect(tid('file-list').locator('.file-name')).toHaveCount(3);
    await expect(button('打开序列 toy.fasta v1')).toBeVisible();
    await widths('files mobile');
    await capture('files-mobile');
  }
}
(async()=>{
  let passed=false;
  try {
    browser=await chromium.launch({channel:'msedge',headless:true,chromiumSandbox:true});
    ctx=await browser.newContext({viewport:{width:1440,height:960},acceptDownloads:true,serviceWorkers:'block',locale:'zh-CN'});
    await ctx.route('**/*',r=>{
      const u=new URL(r.request().url());
      if(u.origin===base || ['data:','blob:'].includes(u.protocol))return r.continue();
      external.push(u.origin);return r.abort();
    });
    page=await ctx.newPage();page.setDefaultTimeout(16000);
    page.on('pageerror',e=>errors.push(e.message));
    const status=await api('GET','/api/local/status');
    assert.equal(status.build,build);
    assert.deepEqual(status.optional_tools,{mafft:false,usalign:false});
    if(phase==='fresh') await seed();
    else state=JSON.parse(await readFile(target(fixtureName),'utf8'));
    if (phase==='restored') await reopen();
    const count=phase==='damaged' ? state.files.length+state.task.results.length+state.view.artifacts.length : await checkHashes();
    await diagnostics(count);
    assert.deepEqual(errors,[]);
    assert.deepEqual(external,[]);
    note('no out-of-origin page requests or uncaught browser errors');
    passed=true;
  } catch(e) {
    if(page) {
      await capture('failure').catch(()=>{});
      await writeFile(target(phase+'-failure.txt'),(await page.locator('body').innerText()).slice(-3200),'utf8').catch(()=>{});
    }
    throw e;
  } finally {
    await save(phase+'-browser.json',{phase,build,passed,browser:browser?.version(),checks,external,errors});
    await browser?.close();
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
