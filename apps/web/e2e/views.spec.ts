import { test, expect, type Page, type APIRequestContext } from '@playwright/test';
import { readFile, writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import path from 'node:path';

const root=path.resolve('../..');
type FileRecord={id:string;name:string;sha256:string;project_id:string};
async function setup(page:Page,request:APIRequestContext,names:string[]) {
  const p=await request.post('/api/projects',{data:{name:`View browser QA ${names.join(',')}`}});
  expect(p.status()).toBe(201);const project=await p.json();
  for(const name of names) {
    const content=await readFile(path.join(root,'tests',name==='selection-complex.cif'?'preparation-fixtures':name==='ter-altloc.pdb'?'browser-fixtures':'fixtures',name));
    const response=await request.post('/api/files',{multipart:{project_id:project.id,file:{name,mimeType:'application/octet-stream',buffer:content}}});expect(response.status()).toBe(201);
  }
  const files=await (await request.get(`/api/files?project_id=${project.id}`)).json() as FileRecord[];
  await page.goto('/#explorer');await page.getByLabel('当前项目',{exact:true}).selectOption(project.id);
  await page.getByLabel('结构文件',{exact:true}).selectOption(files[0].id);await ready(page);
  return {project,files};
}
async function ready(page:Page,atoms?:number) {
  await expect(page.getByTestId('molstar-ready')).toHaveAttribute('data-ready','true',{timeout:45000});
  if(atoms!==undefined)await expect(page.getByTestId('molstar-ready')).toHaveAttribute('data-atom-count',String(atoms));
}
async function downloaded(page:Page,label:string) {
  const wait=page.waitForEvent('download');await page.getByText(label,{exact:true}).click();return readFile((await (await wait).path())!);
}
async function capture(page:Page,width=800,height=600,transparent=false) {
  await page.getByLabel('导出宽度',{exact:true}).fill(String(width));await page.getByLabel('导出高度',{exact:true}).fill(String(height));
  await page.getByLabel('导出透明背景',{exact:true}).setChecked(transparent);
  await page.getByRole('button',{name:'生成图片预览',exact:true}).click();
  await expect(page.getByTestId('view-export-preview')).toBeVisible({timeout:45000});
  await expect(page.getByRole('button',{name:'生成图片预览',exact:true})).toBeEnabled();
  const png=await downloaded(page,'下载 PNG');const json=await downloaded(page,'下载视图 JSON');const state=JSON.parse(json.toString('utf8'));
  expect(png.subarray(0,8).toString('hex')).toBe('89504e470d0a1a0a');expect(png.readUInt32BE(16)).toBe(width);expect(png.readUInt32BE(20)).toBe(height);
  expect(state.image).toMatchObject({width,height,transparent,mime_type:'image/png',sha256:createHash('sha256').update(png).digest('hex')});
  expect(state.app_version).toBe('0.7.0');expect(state.molstar_version).toBe('5.13.1');
  const pixels=await page.evaluate(async encoded=>{
    const bytes=Uint8Array.from(atob(encoded),c=>c.charCodeAt(0));const bitmap=await createImageBitmap(new Blob([bytes],{type:'image/png'}));
    const canvas=new OffscreenCanvas(bitmap.width,bitmap.height);const ctx=canvas.getContext('2d')!;ctx.drawImage(bitmap,0,0);
    const data=ctx.getImageData(0,0,bitmap.width,bitmap.height).data;let zero=0,opaque=0;const colors=new Set<number>();
    for(let i=0;i<data.length;i+=4){if(data[i+3]===0)zero++;if(data[i+3]===255)opaque++;if(data[i+3]>0)colors.add((data[i]<<16)|(data[i+1]<<8)|data[i+2]);}
    bitmap.close();return {zero,opaque,colors:colors.size};
  },png.toString('base64'));
  expect(pixels.colors).toBeGreaterThan(32);expect(pixels.opaque).toBeGreaterThan(50);
  if(transparent)expect(pixels.zero).toBeGreaterThan(50);else expect(pixels.zero).toBe(0);
  return {png,json,state};
}
async function importState(page:Page,state:unknown) {
  await page.getByTestId('view-state-import').setInputFiles({name:'view-state.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(state))});
}
async function save(page:Page,title:string) {
  await page.getByLabel('视图名称',{exact:true}).fill(title);
  const pending=page.waitForResponse(r=>r.url().endsWith('/api/view-exports')&&r.request().method()==='POST');
  await page.getByRole('button',{name:'保存到项目',exact:true}).click();const response=await pending;expect(response.status()).toBe(201);return response.json();
}
function cameraClose(actual:Record<string,unknown>,expected:Record<string,unknown>) {
  for(const key of Object.keys(expected)){
    const value=expected[key];
    if(Array.isArray(value))value.forEach((number,index)=>expect((actual[key] as number[])[index]).toBeCloseTo(number,4));
    else if(typeof value==='number')expect(actual[key]).toBeCloseTo(value,4);else expect(actual[key]).toEqual(value);
  }
}

test('original PNG alpha, selected atoms, camera restore and saved-view history survive reload',async({page,request})=>{
  test.setTimeout(180000);const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));
  const {project,files}=await setup(page,request,['1CRN.pdb']);const report=await (await request.get(`/api/files/${files[0].id}/structure`)).json();
  await page.getByLabel('残基选择',{exact:true}).selectOption(report.residues[0].key);await expect(page.getByTestId('selected-atom-count')).toHaveText('7');
  const first=await capture(page,800,600,true);
  expect(first.state.source).toMatchObject({kind:'original',project_id:project.id,file_id:files[0].id,sha256:files[0].sha256});
  expect(first.state.selection.count).toBe(7);expect(first.state.selection.atom_indices).toHaveLength(7);
  const view=await save(page,'Crambin transparent view');expect(view.state).toEqual(first.state);expect(view.artifacts).toHaveLength(3);
  const canvas=page.getByTestId('molstar-host').locator('canvas');await canvas.scrollIntoViewIfNeeded();const box=(await canvas.boundingBox())!;
  await page.mouse.move(box.x+box.width*.45,box.y+box.height*.5);await page.mouse.down();await page.mouse.move(box.x+box.width*.7,box.y+box.height*.65,{steps:12});await page.mouse.up();await page.waitForTimeout(400);
  const rotated=await capture(page,800,600,true);expect(rotated.state.camera.position).not.toEqual(first.state.camera.position);
  await importState(page,first.state);await expect(page.getByTestId('view-restore-status')).toContainText('已恢复',{timeout:45000});
  const restored=await capture(page,800,600,true);cameraClose(restored.state.camera,first.state.camera);expect(restored.state.selection.atom_indices).toEqual(first.state.selection.atom_indices);
  await page.getByRole('navigation').getByRole('button',{name:'科学绘图',exact:true}).click();const row=page.getByTestId('view-export-row').filter({hasText:'Crambin transparent view'});
  await expect(row).toHaveAttribute('data-view-id',view.id);await page.reload();await expect(row).toBeVisible();
  await row.click();await page.getByRole('button',{name:'恢复此视图',exact:true}).click();await expect(page.getByTestId('view-restore-status')).toContainText('已恢复',{timeout:45000});
  await ready(page,327);await expect(page.getByTestId('selected-atom-count')).toHaveText('7');
  await page.reload();await expect(page.getByTestId('view-restore-status')).toContainText('已恢复',{timeout:45000});
  const historical=await capture(page,800,600,true);cameraClose(historical.state.camera,first.state.camera);
  await writeFile('../../.runtime/view-export-transparent.png',first.png);await page.getByTestId('view-export-preview').screenshot({path:'../../.runtime/view-export-preview.png'});expect(errors).toEqual([]);
});

test('import restores nondefault source model and TER residue selection without renumbering',async({page,request})=>{
  test.setTimeout(150000);const {files}=await setup(page,request,['ter-altloc.pdb']);const report=await (await request.get(`/api/files/${files[0].id}/structure`)).json();
  const target=report.models[1];await page.getByLabel('结构模型',{exact:true}).selectOption(target.model_id);await ready(page,target.atom_count);
  const residue=report.residues.filter((r:{model_id:string})=>r.model_id===target.model_id).at(-1);await page.getByLabel('残基选择',{exact:true}).selectOption(residue.key);
  await expect(page.getByTestId('selected-atom-count')).toHaveText(String(residue.atom_count));await page.getByLabel('结构表示',{exact:true}).selectOption('ball-and-stick');await ready(page);
  const first=await capture(page,640,480,false);await page.getByLabel('结构模型',{exact:true}).selectOption(report.models[0].model_id);await ready(page);
  await importState(page,first.state);await expect(page.getByTestId('view-restore-status')).toContainText('已恢复',{timeout:45000});await expect(page.getByLabel('结构模型',{exact:true})).toHaveValue(target.model_id);
  const restored=await capture(page,640,480,false);expect(restored.state.model).toEqual(first.state.model);expect(restored.state.selection).toEqual(first.state.selection);cameraClose(restored.state.camera,first.state.camera);
});

test('prepared single-residue export uses derived hash and gallery restores actual prepared model',async({page,request})=>{
  test.setTimeout(150000);const {project,files}=await setup(page,request,['selection-complex.cif']);
  const submitted=await request.post('/api/tasks',{data:{tool_id:'structure_prepare',file_id:files[0].id,parameters:{model_ids:['19'],chain_keys:['["19","A","X",0]'],altloc_policy:'label',altloc_label:'B'}}});expect(submitted.status()).toBe(202);const task=await submitted.json();
  await page.goto(`/#preparation?taskId=${task.id}`);await expect(page.getByTestId('preparation-results')).toHaveAttribute('data-task-id',task.id,{timeout:60000});await ready(page,3);await expect(page.getByTestId('molstar-polymer-fallback')).toBeVisible();
  const first=await capture(page,800,600,false);expect(first.state.source).toMatchObject({kind:'prepared',project_id:project.id,file_id:files[0].id,task_id:task.id,original_sha256:files[0].sha256,format:'cif'});
  expect(first.state.source.sha256).not.toBe(files[0].sha256);expect(first.state.model.id).toBe('19');expect(first.state.display.polymer_fallback).toBe(true);const view=await save(page,'Prepared Model 19');
  await page.getByRole('navigation').getByRole('button',{name:'科学绘图',exact:true}).click();await page.getByTestId('view-export-row').filter({hasText:'Prepared Model 19'}).click();await page.getByRole('button',{name:'恢复此视图',exact:true}).click();
  await expect(page.getByTestId('view-restore-status')).toContainText('已恢复',{timeout:45000});await ready(page,3);
  const detail=await (await request.get(`/api/view-exports/${view.id}?project_id=${project.id}`)).json();expect(detail.state).toEqual(first.state);await writeFile('../../.runtime/view-export-prepared.png',first.png);
});

test('wrong source, incompatible version and invalid dimensions are rejected without saving',async({page,request})=>{
  test.setTimeout(150000);const {project}=await setup(page,request,['1CRN.pdb']);const original=await capture(page,640,480,false);
  for(const invalid of [{...original.state,molstar_version:'0.0.0'},{...original.state,source:{...original.state.source,sha256:'0'.repeat(64)}}]){
    await importState(page,invalid);await expect(page.getByRole('alert').filter({hasText:/版本|来源|SHA|匹配/})).toBeVisible();
  }
  await page.getByLabel('导出宽度',{exact:true}).fill('99999');await page.getByRole('button',{name:'生成图片预览',exact:true}).click();
  await expect(page.getByRole('alert').filter({hasText:/尺寸|4096|范围|宽度/})).toBeVisible();expect(await (await request.get(`/api/view-exports?project_id=${project.id}`)).json()).toEqual([]);
  await page.getByLabel('导出宽度',{exact:true}).fill('640');await capture(page,640,480,false);
});

test('saved view project isolation and narrow layout preserve a usable export workflow',async({page,request})=>{
  test.setTimeout(150000);const {project}=await setup(page,request,['1CRN.cif']);await capture(page,640,480,false);const view=await save(page,'Isolated view');
  const other=await (await request.post('/api/projects',{data:{name:'Empty view project'}})).json();await page.reload();await ready(page);await page.getByLabel('当前项目',{exact:true}).selectOption(other.id);
  await page.goto(`/#figures?viewId=${view.id}`);await expect(page.getByTestId('view-export-row')).toHaveCount(0);expect((await request.get(`/api/view-exports/${view.id}?project_id=${other.id}`)).status()).toBe(404);
  await page.getByLabel('当前项目',{exact:true}).selectOption(project.id);await page.goto('/#figures');await expect(page.getByTestId('view-export-row')).toHaveCount(1);
  await page.setViewportSize({width:390,height:844});await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)).toBeLessThanOrEqual(1);await page.screenshot({path:'../../.runtime/view-gallery-mobile.png',fullPage:true,animations:'disabled'});
});
