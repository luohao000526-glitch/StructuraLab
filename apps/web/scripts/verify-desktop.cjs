// Invoked only by scripts/verify_r8.py against synthetic, newly extracted local builds.
const { chromium, expect } = require('@playwright/test');
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { readFile, writeFile } = require('node:fs/promises');
const path = require('node:path');
const [base,out,phase,build] = process.argv.slice(2);
assert.match(base,/^http:\/\/127\.0\.0\.1:\d+$/);
assert.ok(['fresh','restored','damaged','legacy-seed','legacy-rollback','migrated','no-webgl','pagination'].includes(phase));
const target = file => path.join(out,file);
const save = (name,value) => writeFile(target(name),JSON.stringify(value,null,2)+'\n','utf8');
const hash = data => createHash('sha256').update(data).digest('hex');
const checks=[], external=[], errors=[];
const note = msg => { checks.push(msg); console.log(msg); };
const fixtureName='fixture.json';
const title='工作区演示 · 本地视图';
function syntheticPdb(count=8) {
  const lines=['HEADER    SOFTWARE RENDERING FIXTURE ONLY'];
  let serial=0;
  for (let n=1;n<=count;n++) {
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
async function seed(legacy=false) {
  const project=await api('POST','/api/projects',{name:'示例工作区 · 本地验收'},201);
  state={project_id:project.id};
  if (!legacy) { await page.reload({waitUntil:'domcontentloaded'}); await navigate('files'); }
  const pdb=syntheticPdb();
  const buffers={'demo.pdb':pdb,'copy.pdb':pdb,'toy.fasta':Buffer.from('>software-test\nABCDXYZ\n')};
  if(legacy) {
    for(const [name,buffer] of Object.entries(buffers)) {
      const uploaded=await ctx.request.post(base+'/api/files',{multipart:{project_id:state.project_id,file:{name,buffer,mimeType:'application/octet-stream'}}});
      assert.equal(uploaded.status(),201,await uploaded.text());
    }
  } else await tid('upload-input').setInputFiles(Object.entries(buffers).map(([name,buffer])=>({name,buffer,mimeType:'application/octet-stream'})));
  if (!legacy) await expect(tid('file-list').locator('.file-name')).toHaveCount(3,{timeout:20000});
  const files=await api('GET','/api/files?project_id='+state.project_id);
  assert.equal(files.length,3);
  state.files=files.map(({name,id,sha256})=>({name,id,sha256}));
  for (const f of state.files) assert.equal(hash(buffers[f.name]),f.sha256);
  state.source=state.files.find(f=>f.name==='demo.pdb');
  note((legacy?'legacy API seeded':'real UI imported')+' 3 synthetic files; all recorded SHA-256 match');
  if(!legacy) {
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
  }
  let result;
  if (legacy) {
    result=await api('POST','/api/tasks',{tool_id:'structure_summary',file_id:state.source.id,parameters:{}},202);
    await page.reload({waitUntil:'domcontentloaded'});
    await navigate('explorer');
    await select('结构文件').selectOption(state.source.id);
    await ready();
  } else {
    await button('打开三维视图 demo.pdb v1').click();
    await expect(page).toHaveURL(new RegExp('#visualization[?]fileId='+state.source.id+'$'));
    await ready();
    await canvasFirst('desktop');
    await capture('viewer');
    await tid('molstar-host').screenshot({path:target('viewer-canvas.png')});
    await button('测量距离').focus();
    await page.keyboard.press('Enter');
    const options=await api('GET','/api/files/'+state.source.id+'/atom-options?project_id='+state.project_id);
    const atoms=options.atoms.slice(0,2);
    assert.equal(atoms.length,2);
    await select('测距模型').selectOption(atoms[0].model_id);
    for(const [index,label] of ['A','B'].entries()) {
      const atom=atoms[index];
      await select('原子 '+label+' 完整链').selectOption(atom.chain_key);
      await select('原子 '+label+' 残基').selectOption(atom.residue_key);
      await select('原子 '+label+' 记录').selectOption(String(atom.source_atom_index));
    }
    const postDistance=page.waitForResponse(r=>r.url().endsWith('/api/tasks')&&r.request().method()==='POST');
    await button('创建测距任务').click();
    const queued=await postDistance;
    assert.equal(queued.status(),202,await queued.text());
    const distanceTask=await queued.json();
    await expect(tid('distance-value')).toBeVisible({timeout:30000});
    const reported=Number(await tid('distance-value').getAttribute('data-distance'));
    const exact=Math.hypot(...["x","y","z"].map(axis=>atoms[0][axis]-atoms[1][axis]));
    assert.ok(Number.isFinite(reported) && Math.abs(exact-reported)<1e-6,[exact,reported]);
    await tid('distance-result').scrollIntoViewIfNeeded();
    await capture('distance');
    state.measurement={id:distanceTask.id,angstrom:reported};
    note('keyboard dock → actual UI atom-distance task → independently calculated synthetic geometry, '+reported+' Å');
    await page.goto(base+'/#visualization?fileId='+state.source.id);
    await ready();
    await ensureSettings();
    const postSummary=page.waitForResponse(r=>r.url().endsWith('/api/tasks')&&r.request().method()==='POST');
    await button('保存结构报告').click();
    const queuedSummary=await postSummary;
    assert.equal(queuedSummary.status(),202,await queuedSummary.text());
    result=await queuedSummary.json();
    await page.goto(base+'/#visualization?fileId='+state.source.id);
    await ready();
    await button('出图与保存').focus();
    await page.keyboard.press('Enter');
    await expect(tid('view-export-panel').getByRole('heading',{name:'三维视图导出'})).toBeFocused();
  }
  await expect.poll(async()=>{
    state.task=await api('GET','/api/tasks/'+result.id);
    return state.task.status;
  },{timeout:30000,intervals:[100,250,500]}).toBe('completed');
  assert.ok(state.task.results.length>0);
  state.task={id:state.task.id,results:state.task.results.map(({id,name,sha256})=>({id,name,sha256}))};
  if(state.measurement) {
    const completed=await api('GET','/api/tasks/'+state.measurement.id);
    assert.equal(completed.status,'completed');
    state.measurement.results=completed.results.map(({id,name,sha256})=>({id,name,sha256}));
    assert.ok(state.measurement.results.length>0);
  }
  note('one summary job saved: '+state.task.results.length+' outputs');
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
  state.app_version=legacy?'0.7.0':build;
  assert.equal(view.artifacts.find(a=>a.name==='view.png').sha256,hash(png));
  assert.deepEqual(view.artifacts.map(a=>a.name).sort(),['provenance.json','view-state.json','view.png']);
  await save(fixtureName,state);
  note('one-click viewer, 32 atoms, real 640x480 transparent PNG and three saved attachments; '+JSON.stringify(pixels));
}
async function ensureSettings() {
  const q=tid('structure-settings');
  if((await q.getAttribute('open'))===null) await q.locator('summary').click();
  await expect(select('结构模型')).toBeEnabled();
}
async function canvasFirst(label) {
  assert.equal(await tid('structure-settings').getAttribute('open'),null);
  const host=tid('molstar-host');
  await expect(host).toBeVisible();
  const metrics=await host.evaluate(e=>{const r=e.getBoundingClientRect();return {y:r.y,h:r.height,window:innerHeight,view:r.bottom>0?Math.min(innerHeight,r.bottom)-Math.max(0,r.top):0}});
  assert.ok(metrics.y>=0 && metrics.view>=160,JSON.stringify(metrics));
  await widths('canvas '+label);
  note('canvas '+label+': '+Math.floor(metrics.view)+' visible px in first viewport; advanced settings folded');
}
async function ready() {
  await expect(tid('molstar-ready')).toHaveAttribute('data-ready','true',{timeout:45000});
  await expect(tid('molstar-ready')).toHaveAttribute('data-atom-count','32');
}
async function checkHashes() {
  const targets=[];
  for(const f of state.files) targets.push(['/api/files/'+f.id+'/download',f.sha256]);
  for(const r of [...state.task.results,...(state.measurement?.results||[])]) targets.push(['/api/results/'+r.id+'/download',r.sha256]);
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
  await tid('molstar-host').scrollIntoViewIfNeeded();
  await capture('reopened');
  note('saved view restored from new installation and browser profile, then reloaded');
}
async function packagedView() {
  await navigate('figures');
  const row=tid('view-export-row').filter({hasText:title});
  await expect(row).toHaveAttribute('data-view-id',state.view.id);
  await row.click();
  const detail=tid('view-export-detail');
  await expect(detail).toBeVisible();
  await expect(detail.getByText('单独下载文件',{exact:true})).toBeVisible();
  const result=page.waitForEvent('download',{timeout:20000});
  await button('下载图件 ZIP').click();
  const download=await result;
  assert.match(download.suggestedFilename(),/^StructuraLab-view-[a-f0-9]{12}[.]zip$/);
  const bytes=await readFile(await download.path());
  assert.equal(bytes.subarray(0,4).toString('hex'),'504b0304');
  assert.ok(bytes.length>1000);
  await writeFile(target(phase+'-figure.zip'),bytes);
  await detail.getByText('单独下载文件',{exact:true}).click();
  await expect(detail.getByRole('link').filter({hasText:/^(view[.]png|view-state[.]json|provenance[.]json)$/})).toHaveCount(3);
  await detail.getByText('单独下载文件',{exact:true}).click();
  const preview=detail.getByRole('img');
  await expect(preview).toBeVisible();
  await preview.scrollIntoViewIfNeeded();
  await capture('figure-detail');
  note('one user action downloaded a verified bundle; all three separate artifact downloads still exist');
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
    await button('打开三维视图 demo.pdb v1').click();
    await ready();
    await canvasFirst('mobile');
    await capture('viewer-mobile');
  }
}
(async()=>{
  let passed=false;
  try {
    browser=await chromium.launch({channel:'msedge',headless:true,chromiumSandbox:true});
    ctx=await browser.newContext({viewport:{width:1440,height:960},acceptDownloads:true,serviceWorkers:'block',locale:'zh-CN',reducedMotion:'reduce'});
    if(phase==='no-webgl') await ctx.addInitScript(()=>{
      const get=HTMLCanvasElement.prototype.getContext;
      HTMLCanvasElement.prototype.getContext=function(kind,...args) {
        return /webgl/i.test(kind)?null:get.call(this,kind,...args);
      };
    });
    await ctx.route('**/*',r=>{
      const u=new URL(r.request().url());
      if(u.origin===base || ['data:','blob:'].includes(u.protocol))return r.continue();
      external.push(u.origin);return r.abort();
    });
    page=await ctx.newPage();page.setDefaultTimeout(16000);
    page.on('pageerror',e=>errors.push(e.message));
    const legacy=phase.startsWith('legacy-');
    if(legacy) {
      await page.goto(base+'/#dashboard');
      const cover=page.locator('.cover-enter');
      if(build==='0.7.0-r6') await expect(cover).toBeVisible({timeout:20000});
      else await expect(select('当前项目')).toBeEnabled({timeout:20000});
      if(await cover.isVisible()) { await cover.click(); await expect(tid('cover')).toHaveCount(0); }
    }
    if(!legacy) {
      const status=await api('GET','/api/local/status');
      assert.equal(status.build,build);
      assert.deepEqual(status.optional_tools,{mafft:false,usalign:false});
    }
    if(phase==='fresh') {
      await page.goto(base+'/');
      await expect(tid('cover')).toHaveCount(0);
      await expect(page.getByRole('heading',{name:'项目文件',level:1})).toBeVisible();
      await expect(button('选择本地文件')).toBeEnabled();
      note('first launch opens project files without a cover or intermediary click');
    }
    if(phase==='fresh'||phase==='legacy-seed') await seed(legacy);
    else state=JSON.parse(await readFile(target(fixtureName),'utf8'));
    if(phase==='pagination') {
      const scratch=await api('POST','/api/projects',{name:'分页布局合成示例'},201);
      const file=await ctx.request.post(base+'/api/files',{multipart:{project_id:scratch.id,
        file:{name:'synthetic-layout.pdb',buffer:syntheticPdb(151),mimeType:'application/octet-stream'}}});
      assert.equal(file.status(),201);
      const row=await file.json();
      state={project_id:scratch.id};
      await navigate('visualization?fileId='+row.id);
      await expect(tid('molstar-ready')).toHaveAttribute('data-atom-count','604',{timeout:30000});
      const table=tid('residue-scroll');
      await table.scrollIntoViewIfNeeded(); 
      await expect(table.locator('tbody tr')).toHaveCount(150);
      const measured=await table.evaluate(e=>{const before=e.getBoundingClientRect(), head=e.querySelector('thead th');const a=head.getBoundingClientRect().top;e.scrollTop=250;return {height:e.clientHeight,total:e.scrollHeight,scroll:e.scrollTop,header:Math.abs(head.getBoundingClientRect().top-a),container:Math.abs(e.getBoundingClientRect().top-before.top)}});
      assert.ok(measured.total>measured.height && measured.scroll>0 && measured.header<3 && measured.container<2,JSON.stringify(measured));
      await capture('table-first');
      await button('下一页残基').focus(); await page.keyboard.press('Enter');
      await expect(table.locator('tbody tr')).toHaveCount(1);
      await expect(table.locator('tbody tr').first()).toContainText('151');
      await ensureSettings();
      await expect(select('残基选择').locator('option')).toHaveCount(2);
      await select('搜索残基编号').fill('1');
      await expect(button('上一页残基')).toHaveCount(0);
      await page.setViewportSize({width:390,height:844});
      await widths('paged residues mobile');
      note('151 synthetic residues: independent vertical scroll, sticky headings, keyboard next page and capped selector');
    } else if(phase==='no-webgl') {
      await navigate('visualization?fileId='+state.source.id);
      await expect(page.getByText(/无法初始化 WebGL|WebGL.*(?:不可用|不支持)/).first()).toBeVisible({timeout:20000});
      await ensureSettings();
      await expect(button('保存结构报告')).toBeEnabled();
      await widths('WebGL fallback');
      await capture('fallback');
      note('WebGL unavailable shows recovery message; non-rendering report remains available');
    } else {
      if(['restored','migrated','legacy-rollback'].includes(phase)) await reopen();
      const count=phase==='damaged' ? state.files.length+state.task.results.length+state.view.artifacts.length+(state.measurement?.results.length||0) : await checkHashes();
      if(['fresh','restored'].includes(phase)) await packagedView();
      if(!legacy) await diagnostics(count);
      if(phase==='migrated') {
        const stored=await ctx.request.get(base+'/api/view-exports/'+state.view.id+'/artifacts/view-state.json?project_id='+state.project_id);
        assert.equal((await stored.json()).app_version,'0.7.0');
        assert.equal(state.app_version,'0.7.0');
        await api('PATCH','/api/projects/'+state.project_id,{name:'仅 1.0 的修改'});
        note('preserved 0.7.0 snapshot and wrote a change only in the migrated copy');
      }
      if(phase==='legacy-rollback') {
        const projects=await api('GET','/api/projects');
        assert.equal(projects.find(p=>p.id===state.project_id).name,'示例工作区 · 本地验收');
        note('legacy program reopens original project/data, no change leaked from 1.0');
      }
    }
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
