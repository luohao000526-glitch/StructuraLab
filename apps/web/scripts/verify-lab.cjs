// Real Edge canvas, no network bytes or real research inputs.
const { chromium, expect } = require('@playwright/test');
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { readFile, writeFile } = require('node:fs/promises');
const path = require('node:path');
const [base,out,phase]=process.argv.slice(2);
assert.match(base,/^http:\/\/127\.0\.0\.1:\d+$/);
assert.ok(['original','restored'].includes(phase));
const file=n=>path.join(out,n), hash=b=>createHash('sha256').update(b).digest('hex');
const json=async n=>JSON.parse(await readFile(file(n),'utf8'));
const save=(n,obj)=>writeFile(file(n),JSON.stringify(obj,null,2)+'\n','utf8');
const receipt={phase,checks:[],external:[],writes:[],pageErrors:[]};
function pass(name,extra={}) { receipt.checks.push({name,...extra}); console.log(name,JSON.stringify(extra)); }

(async()=>{
  const seed=await json('synthetic-seed.json');
  const scope='/api/projects/'+seed.project;
  const edge=await chromium.launch({channel:'msedge',headless:true,chromiumSandbox:true});
  try {
    const ctx=await edge.newContext({viewport:{width:1440,height:960},locale:'zh-CN',acceptDownloads:true,serviceWorkers:'block',reducedMotion:'reduce'});
    await ctx.route('**/*',route=>{
      const u=new URL(route.request().url());
      if (u.origin===base || ['blob:','data:'].includes(u.protocol)) return route.continue();
      receipt.external.push(u.origin); return route.abort();
    });
    const page=await ctx.newPage();
    page.on('pageerror',e=>receipt.pageErrors.push(e.message));
    page.on('request',r=>{if(r.method()==='POST')receipt.writes.push(new URL(r.url()).pathname);});
    const tid=n=>page.getByTestId(n), btn=n=>page.getByRole('button',{name:n,exact:true}), label=n=>page.getByLabel(n,{exact:true});
    const nav=async anchor=>{
      await page.goto(base+'/#'+anchor,{waitUntil:'domcontentloaded'});
      const proj=label('当前项目');
      await expect(proj).toBeEnabled({timeout:20000});
      if (await proj.inputValue()!==seed.project) await proj.selectOption(seed.project);
      await expect(proj).toHaveValue(seed.project);
    };
    const shot=async (name,locator)=>{
      if (locator) await locator.scrollIntoViewIfNeeded();
      await page.screenshot({path:file(phase+'-'+name+'.png'),animations:'disabled'});
    };
    const get=async url=>{
      const r=await ctx.request.get(base+url);
      assert.equal(r.status(),200,await r.text());
      return r;
    };
    const captureDownload=async (locator,filename)=>{
      const pending=page.waitForEvent('download',{timeout:25000});
      await locator.click();
      const download=await pending;
      const bytes=await readFile(await download.path());
      await writeFile(file(phase+'-'+filename),bytes);
      return bytes;
    };
    const verifyWidth=async width=>{
      const metrics=await page.evaluate(()=>({w:innerWidth,doc:document.documentElement.scrollWidth}));
      assert.equal(metrics.w,width); assert.ok(metrics.doc<=width+1,JSON.stringify(metrics));
      return metrics.doc;
    };
    const compareCanvas=async()=>{
      await expect(tid('alignment-overlay-ready')).toHaveAttribute('data-ready','true',{timeout:45000});
      await expect(tid('alignment-overlay-ready')).toHaveAttribute('data-atom-count','12');
    };
    const verifyPng=async (locator,width,height)=>{
      await expect(locator).toBeVisible();
      const values=await locator.evaluate(async img=>{
        await img.decode();
        const c=document.createElement('canvas'); c.width=img.naturalWidth; c.height=img.naturalHeight;
        const g=c.getContext('2d'); g.drawImage(img,0,0);
        const pixels=g.getImageData(0,0,c.width,c.height).data;
        const counts=new Set();
        for(let i=0;i<pixels.length;i+=4) if(pixels[i+3]) counts.add(pixels[i]*65536+pixels[i+1]*256+pixels[i+2]);
        return [c.width,c.height,counts.size];
      });
      assert.deepEqual(values.slice(0,2),[width,height]); assert.ok(values[2]>15,JSON.stringify(values));
      return values[2];
    };
    let expected={};
    if (phase==='original') {
      await nav('files');
      await page.getByText('批量导入体检',{exact:true}).click();
      const qc=tid('intake-qc');
      await expect(qc).toBeVisible();
      for (const name of [seed.bad.name+' · v1',seed.reference.name+' · v1',seed.formula.name+' · v1']) await qc.getByLabel(name,{exact:true}).check();
      await btn('体检所选文件').click();
      await expect(qc.getByRole('status')).toContainText('2 / 3 份解析成功',{timeout:20000});
      const parsed=qc.locator('details[data-status="parsed"]').first();
      await parsed.locator('summary').click();
      await expect(parsed.getByText('未见声明（不是零缺失）',{exact:false})).toBeVisible();
      await expect(parsed.getByRole('columnheader',{name:'作者链'})).toBeVisible();
      await expect(parsed.getByRole('columnheader',{name:'标签链'})).toBeVisible();
      await expect(qc.locator('details[data-status="parse_error"]')).toHaveCount(1);
      const csv=await captureDownload(btn('导出体检 CSV'),'intake-qc.csv');
      const raw=csv.toString('utf8');
      assert.deepEqual(csv.subarray(0,3),Buffer.from([239,187,191]));
      assert.ok(raw.includes('parse_error') && raw.includes("'\x3dSYNTHETIC formula text.pdb") && raw.includes('author_chain'));
      pass('真实浏览器批量体检：真正的解析失败不阻断另外两份；CSV 公式处理与 UTF-8', {sha256:hash(csv)});
      await shot('intake-qc',qc);

      await nav('files?fileId='+seed.newer.id);
      await page.getByText('此文件版本的结果与图件',{exact:true}).click();
      await expect(tid('file-ledger').getByText('此版本暂无关联的任务或图件。')).toBeVisible();
      await nav('files?fileId='+seed.reference.id);
      const ledgerDetails=page.locator('details.file-ledger');
      if (!(await ledgerDetails.getAttribute('open')!==null)) await ledgerDetails.locator('summary').click();
      const ledger=tid('file-ledger');
      await expect(ledger.getByRole('checkbox',{name:/US-align/})).toHaveCount(1);
      await ledger.getByRole('checkbox',{name:/US-align/}).check();
      const ledgerExport=await captureDownload(btn('导出所选台账 1'),'file-ledger.json');
      const list=JSON.parse(ledgerExport);
      assert.equal(list.file.id,seed.reference.id);
      assert.deepEqual(list.entries.map(x=>x.id),[seed.task]);
      assert.deepEqual(list.entries[0].inputs.map(x=>x.role).sort(),['mobile','reference']);
      assert.ok(!ledgerExport.includes('Cartn_x')&&!ledgerExport.includes('GGGGGG'));
      pass('精确版本台账：同名新版本不串，参考输入可回链，仅导出元数据',{sha256:hash(ledgerExport)});
      await shot('file-ledger',ledger);
      await ledger.getByRole('button',{name:/打开 US-align/}).click();

      await compareCanvas();
      await btn('聚焦配对 2').click();
      await expect(tid('alignment-selected-atom-count')).toHaveText('2',{timeout:15000});
      await label('显示参考结构').uncheck();
      await label('比较场景名称').fill('合成双轨迹对照');
      await btn('保存比较场景').click();
      const view=tid('saved-comparison');
      await expect(view).toBeVisible({timeout:50000});
      expected.comparison=await view.getAttribute('data-record-id');
      await compareCanvas();
      await expect(label('显示参考结构')).not.toBeChecked();
      await expect(tid('alignment-selected-atom-count')).toHaveText('2',{timeout:15000});
      await expect(tid('saved-comparison-pair')).toContainText('A:2');
      const comparePath=scope+'/lab-records/'+expected.comparison;
      const comparison=await (await get(comparePath)).json();
      assert.deepEqual(comparison.descriptor.binding.transform.translation,[12,-4,5]);
      assert.equal(comparison.descriptor.binding.sources.reference.sha256,seed.reference.sha256);
      assert.equal(comparison.descriptor.capture.pair_index,1);
      assert.equal(comparison.descriptor.binding.atom_scope,'derived_ca_trace_only');
      await shot('comparison-webgl',tid('alignment-overlay-host'));
      await btn('查看保存的 PNG').click();
      const colors=await verifyPng(view.getByRole('img',{name:'保存时的派生 Cα 叠合图'}),640,480);
      const zip=await captureDownload(view.getByRole('link',{name:'下载比较 ZIP'}),'comparison.zip');
      expected.comparisonSha=hash(zip);
      pass('原有对齐记录的真实 WebGL 保存与重开：12 个 Cα、隐藏参考、保留第 2 对、变换与派生 PNG', {uniqueColors:colors, archive_sha256:expected.comparisonSha});

      expected.figures=[];
      for (const [index,item] of [seed.mobile,seed.reference].entries()) {
        await nav('explorer?fileId='+item.id);
        await expect(tid('molstar-ready')).toHaveAttribute('data-ready','true',{timeout:45000});
        const details=page.locator('details.view-export-panel').first();
        const exportActivator=page.getByText('出图与保存',{exact:true}).first();
        const render=btn('生成图片预览');
        if (!(await render.isVisible())) await exportActivator.click();
        await render.click();
        await expect(tid('view-export-preview')).toBeVisible({timeout:45000});
        await label('视图名称').fill('合成原图 '+(index+1));
        const pending=page.waitForResponse(r=>new URL(r.url()).pathname==='/api/view-exports'&&r.request().method()==='POST');
        await btn('保存到项目').click();
        const r=await pending; assert.equal(r.status(),201,await r.text());
        expected.figures.push((await r.json()).id);
      }
      await nav('figures');
      await btn('图版编辑与历史').click();
      await label('图版标题').fill('两图拼版 · TOY');
      await label('图版版式').selectOption('1x2');
      await label('面板 1 标签').fill('A. 视图');
      await label('面板 2 标签').fill('B. 参考');
      await label('面板 1 原图件').selectOption(expected.figures[0]);
      await label('面板 2 原图件').selectOption(expected.figures[1]);
      await btn('保存图版').click();
      const plate=tid('saved-plate');
      await expect(plate).toBeVisible({timeout:40000});
      expected.plate=await plate.getAttribute('data-record-id');
      const svg=await captureDownload(plate.getByRole('link',{name:'下载可编辑 SVG'}),'figure-plate.svg');
      expected.plateSha=hash(svg);
      assert.ok(!svg.includes('<script')&&!svg.includes('Cartn_x'));
      const xml=await page.evaluate(raw=>{
        const s=new DOMParser().parseFromString(raw,'image/svg+xml');
        return {labels:Array.from(s.querySelectorAll('text')).map(n=>n.textContent),images:Array.from(s.querySelectorAll('image')).map(n=>n.getAttribute('href').slice(0,22)),groups:s.querySelectorAll('g[id^=panel]').length};
      },svg.toString('utf8'));
      assert.ok(xml.labels.includes('A. 视图')&&xml.labels.includes('B. 参考'));
      assert.equal(xml.groups,2); assert.deepEqual(xml.images,['data:image/png;base64,','data:image/png;base64,']);
      await expect(plate.getByRole('img')).toBeVisible();
      await plate.getByRole('img').evaluate(img=>img.decode());
      const anchors=await (await get(scope+'/lab-records/'+expected.plate)).json();
      assert.deepEqual(anchors.descriptor.panels.map(p=>p.view_id),expected.figures);
      const newLedger=await (await get(scope+'/files/'+seed.mobile.id+'/ledger')).json();
      assert.ok(newLedger.entries.some(e=>e.id===expected.plate)&&newLedger.entries.some(e=>e.id===expected.comparison));
      await shot('plate-desktop',plate);
      await verifyWidth(1440);
      await page.setViewportSize({width:390,height:844});
      await verifyWidth(390); await shot('plate-mobile',plate);
      pass('真实图件拼版：SVG 标签和面板组可编辑，两张 PNG 均内嵌，原图件与文件可回链；1440/390 px 无页面横溢',{sha256:expected.plateSha});
      await save('records.json',expected);
    } else {
      expected=await json('records.json');
      await nav('alignment?sceneId='+expected.comparison);
      await compareCanvas();
      await expect(tid('saved-comparison')).toBeVisible();
      await expect(label('显示参考结构')).not.toBeChecked();
      await expect(tid('alignment-selected-atom-count')).toHaveText('2',{timeout:15000});
      const zip=await captureDownload(tid('saved-comparison').getByRole('link',{name:'下载比较 ZIP'}),'comparison.zip');
      assert.equal(hash(zip),expected.comparisonSha);
      await shot('comparison-webgl',tid('alignment-overlay-host'));
      await nav('figures?plateId='+expected.plate);
      await expect(tid('saved-plate')).toBeVisible();
      const svg=await captureDownload(tid('saved-plate').getByRole('link',{name:'下载可编辑 SVG'}),'figure-plate.svg');
      assert.equal(hash(svg),expected.plateSha);
      await tid('saved-plate').getByRole('img').evaluate(img=>img.decode());
      assert.deepEqual(receipt.writes,[]);
      pass('新解压目录、全新 Edge 配置：备份还原后 Cα 场景重渲染，比较 ZIP 与图版 SVG 字节完全相同；无任何 POST');
    }
    assert.ok(!receipt.writes.includes('/api/tasks'),JSON.stringify(receipt.writes));
    assert.deepEqual(receipt.external,[]);
    assert.deepEqual(receipt.pageErrors,[]);
    pass('无第三方网页请求、无浏览器 JavaScript 错误、未提交任何新对齐任务');
    await ctx.close();
  } catch(e) {
    const pages=edge.contexts().flatMap(c=>c.pages());
    if (pages.length) {
      const p=pages[0]; try { await p.screenshot({path:file(phase+'-failure.png')}); receipt.failure={message:e.message, url:p.url(), alerts:await p.getByRole('alert').allTextContents()}; } catch {}
    }
    throw e;
  } finally {
    await save('edge-'+phase+'.json',receipt);
    await edge.close();
  }
})().catch(error=>{console.error(error);process.exitCode=1;});

