import { chromium, expect } from '@playwright/test';
import { readFile, writeFile } from 'node:fs/promises';
import assert from 'node:assert/strict';
import path from 'node:path';

const input=process.argv[2];
const records=JSON.parse(await readFile(input,'utf8'));
const browser=await chromium.launch({channel:'msedge',headless:true});
const results=[];
try {
  for(const record of records) {
    const page=await browser.newPage({viewport:{width:1500,height:1000},acceptDownloads:true});
    const errors=[];page.on('pageerror', e=>errors.push(e.message));
    await page.goto('http://localhost:3000');
    await expect(page.getByText('本地服务已连接')).toBeVisible();
    await page.getByLabel('当前项目',{exact:true}).selectOption(record.project_id);
    const mode=record.source_kind==='prepared'?'preparation':'explorer';
    await page.goto(`http://localhost:3000/#${mode}?viewId=${record.id}`);
    await expect(page.getByTestId('view-restore-status')).toContainText('已恢复',{timeout:60000});
    await expect(page.getByTestId('molstar-ready')).toHaveAttribute('data-ready','true');
    const canvas=await page.getByTestId('molstar-host').locator('canvas').elementHandle();
    await page.getByRole('button',{name:'切换深色主题',exact:true}).click();
    await page.keyboard.press('Control+k');
    await expect(page.getByRole('dialog')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toHaveCount(0);
    assert(await canvas.evaluate(e=>e.isConnected),'Theme/search rebuilt the existing Mol* canvas');
    await page.getByRole('button',{name:'生成图片预览',exact:true}).click();
    await expect(page.getByTestId('view-export-preview')).toBeVisible({timeout:60000});
    await expect(page.getByRole('button',{name:'生成图片预览',exact:true})).toBeEnabled();
    const pending=page.waitForEvent('download');
    await page.getByText('下载视图 JSON',{exact:true}).click();
    const state=JSON.parse(await readFile(await (await pending).path(),'utf8'));
    for(const key of ['source','model','selection','display','schema_version','molstar_version']) assert.deepEqual(state[key],record.state[key],`Changed restored ${key}`);
    assert(['0.6.0','0.7.0'].includes(record.state.app_version), 'Unapproved legacy view version');
    assert.equal(state.app_version, '0.7.0', 'New capture must report current renderer application version');
    for(const [key,value] of Object.entries(record.state.camera)) {
      if(Array.isArray(value)) value.forEach((n,i)=>assert(Math.abs(n-state.camera[key][i])<0.0001,`Camera ${key}`));
      else if(typeof value==='number') assert(Math.abs(value-state.camera[key])<0.0001,`Camera ${key}`);
      else assert.equal(state.camera[key],value);
    }
    for(const key of ['width','height','transparent']) assert.equal(state.image[key],record.state.image[key]);
    assert.deepEqual(errors,[]);
    await page.screenshot({path:path.join(path.dirname(input),`legacy-${record.source_kind}.png`),fullPage:true,animations:'disabled'});
    results.push({kind:record.source_kind,view_id:record.id,captured_before:record.state.created_at,restored:true,theme_search_preserved_canvas:true,camera_selection_source_preserved:true});
    await page.close();
  }
  await writeFile(path.join(path.dirname(input),'browser-evidence.json'),JSON.stringify(results,null,2));
  console.log(JSON.stringify(results,null,2));
} finally { await browser.close(); }
