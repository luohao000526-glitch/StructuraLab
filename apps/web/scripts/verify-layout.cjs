const {chromium,expect}=require('@playwright/test');
const assert=require('node:assert/strict');
const {writeFile,readFile}=require('node:fs/promises');
const path=require('node:path');
const [base,out,variant]=process.argv.slice(2);
assert.match(base,/^http:\/\/127\.0\.0\.1:\d+$/);
assert.ok(['baseline','candidate'].includes(variant));
const candidate=variant==='candidate';
const pdb=(()=>{
  const lines=['HEADER    SOFTWARE RENDERING FIXTURE ONLY'];let serial=0;
  for(let n=1;n<=8;n++) for(const [name,dx,dy,dz] of [['N',0,0,0],['CA',1.2,.4,.1],['C',2.5,0,.2],['O',2.7,-1.1,.2]]) {
    const p=[(n-4)*3.7+dx,Math.sin(n*.9)*1.4+dy,Math.cos(n*.9)*1.2+dz].map(t=>t.toFixed(3).padStart(8)).join('');
    const row='ATOM  '+String(++serial).padStart(5)+'  '+name.padEnd(3)+' GLY A'+String(n).padStart(4)+'    '+p+'  1.00 20.00          '+name[0].padStart(2)+'  ';
    assert.equal(row.length,80);lines.push(row);
  }
  return Buffer.from(lines.join('\n')+'\nTER\nEND\n');
})();
const data={'demo.pdb':pdb,'copy.pdb':pdb,'toy.fasta':Buffer.from('>software-test\nABCDXYZ\n')};
const refs=[];
const shot=(page,name)=>page.screenshot({path:path.join(out,name+'.png'),animations:'disabled'});
async function top(page) {await page.evaluate(async()=>{await document.fonts.ready;window.scrollTo({top:0,behavior:'instant'}); await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));});}
async function measure(locator) {
  return locator.evaluate(e=>{
    const r=e.getBoundingClientRect();
    return {y:r.y,h:r.height,visible:Math.min(innerHeight,r.bottom)-Math.max(0,r.top),width:innerWidth,
            height:innerHeight,pageWidth:document.documentElement.scrollWidth};
  });
}
async function contrast(page, selector) {
  return page.locator(selector).first().evaluate(e=>{
    const rgb=v=>v.match(/[\d.]+/g)?.map(Number)||[];
    const lum=rgb=>rgb.slice(0,3).map(v=>v/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4).reduce((sum,v,i)=>sum+v*[.2126,.7152,.0722][i],0);
    const text=rgb(getComputedStyle(e).color);let bg;
    for(let node=e;node;node=node.parentElement) {
      const color=rgb(getComputedStyle(node).backgroundColor);
      if(color.length===3||color[3]===1){bg=color;break;}
    }
    const parts=[lum(text),lum(bg||[255,255,255])].sort((a,b)=>a-b);
    return Number(((parts[1]+.05)/(parts[0]+.05)).toFixed(2));
  });
}
(async()=>{
  const edge=await chromium.launch({channel:'msedge',headless:true,chromiumSandbox:true});
  try {
    for(const scene of [{name:'desktop',width:1440,height:960},{name:'mobile',width:390,height:844}]) {
      let context;
      const capture={scene:scene.name,variant,external:[],pageErrors:[]};
      try {
        context=await edge.newContext({viewport:{width:scene.width,height:scene.height},locale:'zh-CN',serviceWorkers:'block',
          acceptDownloads:true,reducedMotion:'reduce'});
        await context.route('**/*',route=>{
          const u=new URL(route.request().url());
          if(u.origin===base||['blob:','data:'].includes(u.protocol))return route.continue();
          capture.external.push(u.origin);return route.abort();
        });
        const project=await context.request.post(base+'/api/projects',{data:{name:'合成界面验收项目'}});
        assert.equal(project.status(),201);
        const id=(await project.json()).id;
        const page=await context.newPage();
        page.on('pageerror',e=>capture.pageErrors.push(e.message));
        const tid=n=>page.getByTestId(n);
        const btn=n=>page.getByRole('button',{name:n,exact:true});
        await page.goto(base+'/');
        if(candidate) {
          await expect(page.getByRole('heading',{name:'项目文件',level:1})).toBeVisible();
          await expect(tid('cover')).toHaveCount(0);
          await expect(btn('选择本地文件')).toBeEnabled();
          capture.blockingScreens=0;
        } else {
          await expect(tid('cover')).toBeVisible();
          await shot(page,scene.name+'-initial');
          await tid('cover-enter').click();
          capture.blockingScreens=1;
          await page.goto(base+'/#files');
        }
        if(scene.name==='mobile') {
          await btn('打开导航').click();
          if(candidate) await expect(btn('关闭工作区侧栏')).toBeFocused();
        }
        const projectSelect=page.getByLabel('当前项目',{exact:true});
        await expect(projectSelect).toBeVisible();
        await projectSelect.selectOption(id);
        if(scene.name==='mobile') {
          const close=btn('关闭工作区侧栏');
          if(candidate) {
            await page.keyboard.press('Escape');
            await expect(btn('打开导航')).toBeFocused();
          } else if(await close.isVisible())await close.click();
          else await btn('关闭导航').click({position:{x:scene.width-15,y:scene.height/2}});
        }
        await expect(btn('选择本地文件')).toBeEnabled();
        await tid('upload-input').setInputFiles(Object.entries(data).map(([name,buffer])=>({name,buffer,mimeType:'application/octet-stream'})));
        await expect(tid('file-list').locator('.file-name')).toHaveCount(3,{timeout:25000});
        await expect(tid('file-list').locator('.file-name').filter({hasText:'toy.fasta'})).toBeVisible();
        if(candidate) {
          await expect(tid('upload-feedback')).toContainText('已保存 3 / 3');
          await expect(tid('upload-feedback').getByText(/demo.pdb/)).not.toBeVisible();
        }
        await top(page);
        capture.table=await measure(tid('file-list').locator('thead'));
        assert.ok(capture.table.pageWidth<=scene.width+1,JSON.stringify(capture));
        await shot(page,scene.name+'-files');
        if(candidate) {
          capture.lightText=await contrast(page,'main h1');
          capture.lightAction=await contrast(page,'.file-intake-actions .button.primary');
          capture.lightDescription=await contrast(page,'#upload-instructions');
          assert.ok(Math.min(capture.lightText,capture.lightAction,capture.lightDescription)>=4.5,JSON.stringify(capture));
          const controls=page.getByLabel('项目文件筛选与操作',{exact:true});
          await expect(controls.getByLabel('搜索项目文件')).toBeVisible();
          await expect(controls.getByLabel('文件排序')).toBeVisible();
          await expect(controls.getByRole('button',{name:'只看相同内容',exact:true})).toBeVisible();
        }
        await btn('打开三维视图 demo.pdb v1').click();
        await expect(tid('molstar-ready')).toHaveAttribute('data-ready','true',{timeout:40000});
        await top(page);
        capture.canvas=await measure(tid('molstar-host'));
        if(capture.canvas.pageWidth>scene.width+1) {
          capture.overflow=await page.evaluate(()=>Array.from(document.querySelectorAll('main *')).map(e=>({e,r:e.getBoundingClientRect()})).filter(x=>x.r.right>innerWidth+2 && x.r.height>0).slice(0,32).map(({e,r})=>({tag:e.tagName,role:e.getAttribute('role'),class:String(e.className).slice(0,150),right:r.right,width:r.width,parent:e.parentElement?.className,scroll:e.scrollWidth,client:e.clientWidth})));
          await shot(page,scene.name+'-overflow');
        }
        assert.ok(capture.canvas.pageWidth<=scene.width+1,JSON.stringify(capture));
        await shot(page,scene.name+'-viewer');
        if(candidate) {
          await expect(tid('structure-settings')).not.toHaveAttribute('open','');
          assert.ok(capture.canvas.visible>=(scene.name==='mobile'?364:528),JSON.stringify(capture));
          await btn('切换深色主题').click();
          capture.darkText=await contrast(page,'main h1');
          capture.darkAction=await contrast(page,'.page-heading .button.primary');
          capture.darkViewerLabel=await contrast(page,'.viewer-dock > label');
          assert.ok(Math.min(capture.darkText,capture.darkAction,capture.darkViewerLabel)>=4.5,JSON.stringify(capture));
          await shot(page,scene.name+'-viewer-dark');
          if(scene.name==='desktop'){
            await page.keyboard.press('Control+k');
            await expect(page.getByRole('combobox',{name:'搜索模块、当前项目文件或项目'})).toBeFocused();
            await page.keyboard.press('Escape');
            await expect(page.getByRole('combobox',{name:'搜索模块、当前项目文件或项目'})).toHaveCount(0);
          }
          await page.goto(base+'/#files');
          await tid('upload-input').setInputFiles({name:'unsupported.txt',buffer:Buffer.from('rejected local fixture'),mimeType:'text/plain'});
          await expect(tid('upload-feedback')).toContainText('1 个失败');
          await expect(tid('upload-feedback').getByText('unsupported.txt',{exact:true})).toBeVisible();
          await expect(tid('file-list').locator('.file-name')).toHaveCount(3);
        }
        if(scene.name==='desktop') {
          const files=await context.request.get(base+'/api/files?project_id='+id);
          const demo=(await files.json()).find(x=>x.name==='demo.pdb');
          await page.goto(base+'/#visualization?fileId='+demo.id);
          await expect(tid('molstar-ready')).toHaveAttribute('data-ready','true',{timeout:30000});
          await page.getByLabel('导出宽度',{exact:true}).fill('320');
          await page.getByLabel('导出高度',{exact:true}).fill('256');
          await btn('生成图片预览').click();
          await expect(tid('view-export-preview')).toBeVisible({timeout:30000});
          await page.getByLabel('视图名称',{exact:true}).fill('同一图件 · 下载操作核验');
          const saved=page.waitForResponse(res=>res.url().endsWith('/api/view-exports')&&res.request().method()==='POST');
          await btn('保存到项目').click();
          const res=await saved;
          assert.equal(res.status(),201,await res.text());
          const view=await res.json();
          await page.goto(base+'/#figures?viewId='+view.id);
          const panel=tid('view-export-detail');
          await expect(panel).toBeVisible();
          const individual=panel.locator('a[href*="/artifacts/"]');
          if(candidate) {
            const download=page.waitForEvent('download');
            await btn('下载图件 ZIP').click();
            const file=await download;
            const bytes=await readFile(await file.path());
            assert.match(file.suggestedFilename(),/^StructuraLab-view-[a-f0-9]+[.]zip$/);
            assert.equal(bytes.subarray(0,4).toString('hex'),'504b0304');
            capture.archiveDownloadClicks=1;
            capture.downloads=[file.suggestedFilename()];
            await panel.getByText('单独下载文件',{exact:true}).click();
            await expect(individual).toHaveCount(3);
          } else {
            await expect(individual).toHaveCount(3);
            capture.downloads=[];
            for(const control of await individual.all()) {
              const wait=page.waitForEvent('download');
              await control.click();
              const file=await wait;
              const payload=await readFile(await file.path());
              assert.ok(payload.length>32);
              capture.downloads.push(file.suggestedFilename());
            }
            assert.deepEqual(capture.downloads.sort(),['provenance.json','view-state.json','view.png']);
            capture.archiveDownloadClicks=capture.downloads.length;
          }
          await panel.scrollIntoViewIfNeeded();
          await shot(page,scene.name+'-figure-actions');
        }
        assert.deepEqual(capture.external,[]);
        assert.deepEqual(capture.pageErrors,[]);
        refs.push(capture);
        console.log(JSON.stringify(capture));
      } finally {await context?.close();}
    }
    await writeFile(path.join(out,'layout.json'),JSON.stringify(refs,null,2)+'\n','utf8');
  } finally {await edge.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});

