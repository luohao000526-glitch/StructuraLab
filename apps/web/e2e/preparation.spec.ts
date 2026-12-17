import { test, expect, type Page, type APIRequestContext } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import path from 'node:path';

type FileRecord = { id: string; name: string; sha256: string };
const root=path.resolve('../..');
async function setup(page:Page, request:APIRequestContext, names:string[]) {
  const response=await request.post('/api/projects',{data:{name:`Preparation browser QA ${names.join(',')}`}});
  expect(response.status()).toBe(201); const project=await response.json();
  await page.goto('/#files'); await page.getByLabel('当前项目',{exact:true}).selectOption(project.id);
  await expect(page.getByText('为研究添加第一份数据')).toBeVisible();
  await page.getByTestId('upload-input').setInputFiles(names.map(name=>path.join(root,name==='ter-altloc.pdb'?'tests/browser-fixtures':name.includes('occupancy')||name.includes('complex')?'tests/preparation-fixtures':'tests/fixtures',name)));
  await expect(page.locator('.upload-result.done')).toHaveCount(names.length);
  await page.getByRole('button',{name:'关闭通知',exact:true}).click();
  const files=await (await request.get(`/api/files?project_id=${project.id}`)).json() as FileRecord[];
  await page.goto('/#preparation');
  await page.getByLabel('准备输入文件',{exact:true}).selectOption(files[0].id);
  await expect(page.getByRole('button',{name:'生成派生结构',exact:true})).toBeEnabled();
  return {project,files};
}
async function run(page:Page,request:APIRequestContext) {
  const submitted=page.waitForResponse(r=>r.url().endsWith('/api/tasks')&&r.request().method()==='POST');
  await page.getByRole('button',{name:'生成派生结构',exact:true}).click();
  const response=await submitted; expect(response.status()).toBe(202);
  const created=await response.json();
  await expect(page.getByTestId('preparation-results')).toHaveAttribute('data-task-id',created.id,{timeout:90000});
  await expect(page.getByTestId('task-status')).toHaveText('已完成');
  const task=await (await request.get(`/api/tasks/${created.id}`)).json();
  const artifact=task.results.find((r:{name:string})=>r.name==='prepared.cif');
  const reportArtifact=task.results.find((r:{name:string})=>r.name==='preparation.json');
  const report=await (await request.get(`/api/results/${reportArtifact.id}/raw`)).json();
  const structure=await (await request.get(`/api/results/${artifact.id}/structure`)).json();
  return {task,artifact,report,structure};
}
async function ready(page:Page,atoms:number) {
  await expect(page.getByTestId('molstar-ready')).toHaveAttribute('data-ready','true',{timeout:45000});
  await expect(page.getByTestId('molstar-ready')).toHaveAttribute('data-atom-count',String(atoms));
  await expect(page.getByTestId('molstar-host').locator('canvas')).toBeVisible();
}
async function visibleGeometry(page:Page) {
  // Inspect the rendered image, excluding the canvas edges/compass. A ready
  // plugin and a nonzero representation count can still mean an empty mesh.
  await expect.poll(async()=>{
    const png=await page.getByTestId('molstar-host').locator('canvas').screenshot();
    return page.evaluate(async encoded=>{
      const bytes=Uint8Array.from(atob(encoded),c=>c.charCodeAt(0));
      const bitmap=await createImageBitmap(new Blob([bytes],{type:'image/png'}));
      const canvas=new OffscreenCanvas(bitmap.width,bitmap.height);
      const context=canvas.getContext('2d')!;context.drawImage(bitmap,0,0);
      const pixels=context.getImageData(Math.floor(bitmap.width*.15),Math.floor(bitmap.height*.15),Math.floor(bitmap.width*.7),Math.floor(bitmap.height*.7)).data;
      const colors=new Set<number>();
      for(let i=0;i<pixels.length;i+=4)colors.add((pixels[i]<<16)|(pixels[i+1]<<8)|pixels[i+2]);
      bitmap.close();return colors.size;
    },png.toString('base64'));
  },{timeout:15000}).toBeGreaterThan(32);
}
async function modelOnly(page:Page,id:string) {
  await page.getByLabel('保留全部模型',{exact:true}).uncheck();
  await page.getByLabel(`保留模型 ${id}`,{exact:true}).check();
}

test('public PDB preparation preserves coordinates and opens real derived Molstar, exports and history',async({page,request})=>{
  test.setTimeout(180000); const errors:string[]=[],external:string[]=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.on('request',r=>{const u=new URL(r.url());if(u.protocol.startsWith('http')&&!['localhost','127.0.0.1'].includes(u.hostname))external.push(r.url());});
  const {files}=await setup(page,request,['1CRN.pdb']);
  await expect(page.getByLabel('保留全部模型',{exact:true})).toBeChecked();
  await expect(page.getByLabel('保留全部链',{exact:true})).toBeChecked();
  await expect(page.getByLabel('替代构象策略',{exact:true})).toHaveValue('all');
  const {task,structure,report}=await run(page,request);
  expect(report.metrics).toMatchObject({input_atoms:327,output_atoms:327,removed_atoms:0});
  await ready(page,327);
  await page.getByLabel('派生作者链',{exact:true}).selectOption(structure.chains[0].key);
  await expect(page.getByTestId('selected-atom-count')).toHaveText('327');
  await page.getByLabel('派生残基选择',{exact:true}).selectOption(structure.residues[0].key);
  await expect(page.getByTestId('selected-atom-count')).toHaveText('7');
  expect(task.results).toHaveLength(4);
  for(const artifact of task.results) {
    const pending=page.waitForEvent('download');
    await page.getByRole('link',{name:`下载结果 ${artifact.name}`,exact:true}).click();
    const bytes=await readFile((await (await pending).path())!);
    expect(createHash('sha256').update(bytes).digest('hex')).toBe(artifact.sha256);
  }
  await page.getByRole('button',{name:'清除派生选择',exact:true}).click();
  await page.getByRole('button',{name:'重置视角',exact:true}).click();
  await page.waitForTimeout(400); // Mol* camera-reset animation.
  await visibleGeometry(page);
  await page.locator('.molstar-viewer').screenshot({path:'../../.runtime/preparation-viewer.png',animations:'disabled'});
  await page.reload(); await expect(page.getByTestId('preparation-results')).toHaveAttribute('data-task-id',task.id); await ready(page,327);
  await page.goto(`/#workflow?taskId=${task.id}`);
  await page.getByRole('button',{name:'打开结构准备结果',exact:true}).click();
  await expect(page.getByTestId('preparation-results')).toHaveAttribute('data-task-id',task.id);
  await page.getByRole('navigation').getByRole('button',{name:'工作台概览',exact:true}).click();
  await page.locator(`[data-testid="dashboard-task-row"][data-task-id="${task.id}"]`).click();
  await expect(page.getByTestId('preparation-results')).toHaveAttribute('data-task-id',task.id);
  const original=await request.get(`/api/files/${files[0].id}/raw`);
  expect(createHash('sha256').update(await original.body()).digest('hex')).toBe(files[0].sha256);
  expect(errors).toEqual([]);expect(external).toEqual([]);
});

test('model plus exact label chain and explicit alternate conformer render only retained atoms',async({page,request})=>{
  test.setTimeout(150000);
  await setup(page,request,['selection-complex.cif']);
  await modelOnly(page,'19');
  await page.getByLabel('保留全部链',{exact:true}).uncheck();
  const key=JSON.stringify(['19','A','X',0]);
  const chain=page.getByTestId('preparation-chain-checkbox').filter({visible:true});
  const candidates=await chain.all();
  for(const checkbox of candidates) if(await checkbox.getAttribute('data-chain-key')===key)await checkbox.check();
  await page.getByLabel('替代构象策略',{exact:true}).selectOption('label');
  await page.getByLabel('指定替代构象',{exact:true}).selectOption('B');
  const {report,structure}=await run(page,request);
  expect(report.metrics.output_atoms).toBe(3);expect(report.metrics.removed_atoms).toBe(27);
  expect(structure.models.map((m:{model_id:string})=>m.model_id)).toEqual(['19']);
  await ready(page,3);
  await expect(page.getByTestId('molstar-polymer-fallback')).toBeVisible();
  await visibleGeometry(page);
  await page.locator('.molstar-viewer').screenshot({path:'../../.runtime/preparation-single-residue.png',animations:'disabled'});
  await page.getByLabel('派生残基选择',{exact:true}).selectOption(structure.residues[0].key);
  await expect(page.getByTestId('selected-atom-count')).toHaveText('3');
  expect(structure.residues[0]).toMatchObject({auth_seq_id:'101',insertion_code:'A',label_asym_id:'X'});
  await page.setViewportSize({width:390,height:844});
  await expect.poll(async()=>page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({path:'../../.runtime/preparation-mobile.png',fullPage:true,animations:'disabled'});
});

test('default retains all models, components and alternates; model switching selects correct derived coordinates',async({page,request})=>{
  test.setTimeout(150000);
  await setup(page,request,['selection-complex.cif']);
  const {report,structure}=await run(page,request);
  expect(report.metrics).toMatchObject({input_atoms:30,output_atoms:30,removed_atoms:0,output_models:2});
  await ready(page,15);
  await page.getByLabel('派生结构模型',{exact:true}).selectOption('19');await ready(page,15);
  const residue=structure.residues.find((r:{model_id:string;label_asym_id:string})=>r.model_id==='19'&&r.label_asym_id==='Q');
  await page.getByLabel('派生残基选择',{exact:true}).selectOption(residue.key);
  await expect(page.getByTestId('selected-atom-count')).toHaveText('3');
  await page.getByRole('button',{name:'切换深色主题',exact:true}).click();
  await page.getByTestId('preparation-derived-view').screenshot({path:'../../.runtime/preparation-dark.png',animations:'disabled'});
});

test('component filters and highest occupancy work while ties require explicit choice',async({page,request})=>{
  test.setTimeout(150000);
  const {files}=await setup(page,request,['selection-complex.cif','equal-occupancy.cif']);
  await page.getByLabel('准备输入文件',{exact:true}).selectOption(files.find(f=>f.name==='selection-complex.cif')!.id);
  await modelOnly(page,'7');
  await page.getByLabel('保留类别 配体',{exact:true}).uncheck();
  await page.getByLabel('保留类别 水',{exact:true}).uncheck();
  await page.getByLabel('替代构象策略',{exact:true}).selectOption('highest_occupancy');
  const {report}=await run(page,request);expect(report.metrics.output_atoms).toBe(10);await ready(page,10);
  const file=files.find(f=>f.name==='equal-occupancy.cif')!;
  await page.getByLabel('准备输入文件',{exact:true}).selectOption(file.id);
  await expect(page.getByLabel('保留全部模型',{exact:true})).toBeChecked();
  await expect(page.getByLabel('保留类别 水',{exact:true})).toBeChecked();
  await expect(page.getByLabel('替代构象策略',{exact:true})).toHaveValue('all');
  await page.getByLabel('替代构象策略',{exact:true}).selectOption('highest_occupancy');
  const rejected=page.waitForResponse(r=>r.url().endsWith('/api/tasks')&&r.request().method()==='POST');
  await page.getByRole('button',{name:'生成派生结构',exact:true}).click();expect((await rejected).status()).toBe(422);
  await expect(page.getByRole('alert').filter({hasText:/occupancy|占有|并列|tie/i})).toBeVisible();
  await page.getByLabel('替代构象策略',{exact:true}).selectOption('label');
  await page.getByLabel('指定替代构象',{exact:true}).selectOption('A');
  const retried=await run(page,request);expect(retried.report.metrics.output_atoms).toBe(26);
});

test('TER-separated duplicate author residue numbers stay selectable in prepared mmCIF',async({page,request})=>{
  test.setTimeout(150000);await setup(page,request,['ter-altloc.pdb']);
  await modelOnly(page,'7');await page.getByLabel('替代构象策略',{exact:true}).selectOption('label');
  await page.getByLabel('指定替代构象',{exact:true}).selectOption('A');
  const {report,structure}=await run(page,request);expect(report.metrics.output_atoms).toBe(8);await ready(page,8);
  expect(structure.residues).toHaveLength(2);
  expect(new Set(structure.residues.map((r:{label_asym_id:string})=>r.label_asym_id)).size).toBe(2);
  for(const residue of structure.residues){
    await page.getByLabel('派生残基选择',{exact:true}).selectOption(residue.key);
    await expect(page.getByTestId('selected-atom-count')).toHaveText('4');
  }
});

test('derived report failure retries, invalid task clears old view, and project switches remain isolated',async({page,request})=>{
  test.setTimeout(150000);const {files}=await setup(page,request,['1CRN.cif']);
  const {task,artifact}=await run(page,request);await ready(page,327);
  await page.route(`**/api/results/${artifact.id}/structure`,route=>route.abort());
  await page.reload();
  await expect(page.getByRole('button',{name:'重新读取派生结构',exact:true})).toBeVisible();
  await page.unroute(`**/api/results/${artifact.id}/structure`);
  await page.getByRole('button',{name:'重新读取派生结构',exact:true}).click();await ready(page,327);
  await page.goto('/#preparation?taskId=00000000-0000-0000-0000-000000000000');
  await expect(page.getByTestId('preparation-results')).toHaveCount(0);
  await expect(page.getByRole('alert').filter({hasText:'当前项目中找不到指定任务'})).toBeVisible();
  await page.goto(`/#preparation?taskId=${task.id}&fileId=${files[0].id}`);
  await expect(page.getByTestId('preparation-results')).toHaveAttribute('data-task-id',task.id);
  const empty=await (await request.post('/api/projects',{data:{name:'Empty preparation project'}})).json();
  // Refresh the project inventory after an out-of-band API creation.
  await page.reload();
  await expect(page.getByTestId('preparation-results')).toHaveAttribute('data-task-id',task.id);
  await page.getByLabel('当前项目',{exact:true}).selectOption(empty.id);
  await expect(page).toHaveURL(/#preparation$/);await expect(page.getByTestId('preparation-results')).toHaveCount(0);
  await page.reload();await expect(page.getByTestId('preparation-results')).toHaveCount(0);
});
