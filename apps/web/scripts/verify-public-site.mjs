import { chromium, expect } from '@playwright/test';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import assert from 'node:assert/strict';
import path from 'node:path';
import { createHash } from 'node:crypto';

const base=process.argv[2] || 'http://127.0.0.1:4173';
const output=path.resolve(process.argv[3] || '../../.runtime/website-ui-qa');
await mkdir(output,{recursive:true});
const browser=await chromium.launch({channel:'msedge',headless:true});
const report={base,started_at:new Date().toISOString(),checks:[],result:'running'};
const checked=(name,detail={})=>{report.checks.push({name,passed:true,...detail});console.log(`Passed ${name}`);};
const ready=async p=>{await expect(p.locator('#viewer-status')).toHaveText('已校验 · 已渲染',{timeout:60000});};
try {
  const context=await browser.newContext({viewport:{width:1440,height:1000},acceptDownloads:true});
  const page=await context.newPage();const errors=[],external=[];
  page.on('pageerror',e=>errors.push(e.message));page.on('request',r=>{if(!r.url().startsWith(base) && !r.url().startsWith('blob:') && !r.url().startsWith('data:'))external.push(r.url());});
  await page.goto(base);await ready(page);
  for(const [id,count] of [['1CA2',2207],['1CRN',327],['1STP',1001]]) {
    await page.locator(`button[data-sample="${id}"]`).click();await ready(page);
    await expect(page.locator('#pdb-id')).toContainText(id);
    await expect(page.locator('.viewer-stage')).toHaveAttribute('data-atom-count',String(count));
    await expect(page.locator('#source-link')).toHaveAttribute('href',`https://www.rcsb.org/structure/${id}`);
    await expect(page.locator('#record-entry')).toContainText(id);
    const source=await page.request.get(`${base}/samples/${id}.cif`);
    const pending=page.waitForEvent('download');await page.locator('#sample-download').click();
    const bytes=await readFile(await (await pending).path());assert.equal(createHash('sha256').update(bytes).digest('hex'),createHash('sha256').update(await source.body()).digest('hex'));
    checked(`sample ${id}`,{atoms:count,download_matches:true});
  }
  for(const representation of ['molecular-surface','ball-and-stick','cartoon']) {await page.locator('#representation').selectOption(representation);await ready(page);}
  await page.locator('#show-water').check();await ready(page);await page.locator('#show-water').uncheck();await ready(page);
  for(const action of ['left','right','in','out'])await page.locator(`[data-camera="${action}"]`).click();
  await page.locator('#reset-view').click();checked('representations, water and camera controls');
  const flow=page.locator('[data-flow]');
  await flow.first().click();await flow.first().press('End');await expect(flow.last()).toHaveAttribute('aria-selected','true');
  const panelId=await flow.last().getAttribute('aria-controls');assert(panelId);await expect(page.locator(`[id="${panelId}"]`)).toBeVisible();
  await flow.last().press('Home');await expect(flow.first()).toHaveAttribute('aria-selected','true');checked('workflow explanation keyboard tabs');
  const motion = page.locator('#motion-toggle');
  if (await motion.evaluate(el => el.tagName === 'SELECT')) {
    await motion.selectOption('off');
    await expect(motion).toHaveValue('off');
  } else {
    await motion.click();
    await expect(motion).toHaveAttribute('aria-pressed','true');
  }
  assert(await page.locator('html').evaluate(e=>e.classList.contains('motion-off')));checked('visible motion pause control');
  assert.deepEqual(errors,[]);assert.deepEqual(external,[]);checked('no page errors or external resource requests');
  await page.locator('.brand').first().click();await page.screenshot({path:path.join(output,'website-desktop.png'),animations:'disabled'});
  await page.setViewportSize({width:390,height:844});
  await page.locator('#mobile-nav summary').focus();await page.locator('#mobile-nav summary').press('Enter');await expect(page.locator('#mobile-nav')).toHaveAttribute('open','');
  await page.keyboard.press('Escape');await expect(page.locator('#mobile-nav')).not.toHaveAttribute('open','');checked('mobile keyboard navigation menu');
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
  await page.screenshot({path:path.join(output,'website-mobile.png'),fullPage:true,animations:'disabled'});checked('390px layout without horizontal overflow');
  await context.close();

  const reduced=await browser.newContext({reducedMotion:'reduce',viewport:{width:390,height:844}});const rp=await reduced.newPage();await rp.goto(base);await ready(rp);
  const active=await rp.evaluate(()=>document.getAnimations().filter(a=>a.playState==='running'&&a.effect?.getTiming().iterations===Infinity).length);
  assert.equal(active,0,'Reduced-motion mode still has continuous animation');checked('reduced-motion continuous animations disabled');await reduced.close();

  const fault=await browser.newContext();const fp=await fault.newPage();
  await fp.route('**/samples/1CA2.cif',async route=>{const response=await route.fetch();await route.fulfill({response,body:Buffer.concat([await response.body(),Buffer.from('\n')])});});
  await fp.goto(base);await expect(fp.locator('#loading-label')).toContainText('不一致',{timeout:60000});
  await expect(fp.locator('#retry')).toBeVisible();await fp.unroute('**/samples/1CA2.cif');await fp.locator('#retry').click();await ready(fp);checked('integrity mismatch blocks rendering and retry recovers');await fault.close();

  const switchFault=await browser.newContext();const sp=await switchFault.newPage();await sp.goto(base);await ready(sp);
  await sp.route('**/samples/1CRN.cif',route=>route.fulfill({status:503,body:'Unavailable'}));
  await sp.locator('button[data-sample="1CRN"]').click();await expect(sp.locator('#retry')).toBeVisible();
  await expect(sp.locator('#pdb-id')).toHaveText('PDB 1CRN');await expect(sp.locator('#record-entry')).toHaveText('1CRN');
  await expect(sp.locator('#sample-download')).toHaveAttribute('href','samples/1CRN.cif');
  await expect(sp.locator('button[data-sample="1CRN"]')).toHaveAttribute('aria-pressed','true');
  await expect(sp.locator('#model')).toBeDisabled();await expect(sp.locator('.viewer-stage')).toHaveAttribute('data-ready','false');
  await sp.unroute('**/samples/1CRN.cif');await sp.locator('#retry').click();await ready(sp);await expect(sp.locator('.viewer-stage')).toHaveAttribute('data-sample','1CRN');
  checked('failed sample switch retains consistent requested source and retries');await switchFault.close();

  const slow=await browser.newContext();const slp=await slow.newPage();let manifestRequests=0;
  slp.on('request',r=>{if(r.url().endsWith('/samples/manifest.json'))manifestRequests++;});
  await slp.route('**/samples/manifest.json',()=>{});
  await slp.goto(base);await expect(slp.locator('#loading-label')).toContainText('超时',{timeout:25000});
  await expect(slp.locator('#retry')).toBeVisible();await slp.unroute('**/samples/manifest.json');
  await slp.evaluate(()=>{document.getElementById('retry').click();document.getElementById('retry').click();});await ready(slp);
  assert.equal(manifestRequests,2,'Repeated retry created concurrent initialization requests');
  checked('bounded resource timeout and repeated retry recovery');await slow.close();

  const noGL=await browser.newContext();await noGL.addInitScript(()=>{const original=HTMLCanvasElement.prototype.getContext;HTMLCanvasElement.prototype.getContext=function(type,...args){if(String(type).includes('webgl'))return null;return original.call(this,type,...args);};});
  const gp=await noGL.newPage();await gp.goto(base);await expect(gp.locator('#retry')).toBeVisible({timeout:60000});await expect(gp.locator('#viewer-status')).not.toHaveText('已校验 · 已渲染');checked('WebGL unavailable shows retry without claiming success');await noGL.close();

  const noJS=await browser.newContext({javaScriptEnabled:false});const np=await noJS.newPage();await np.goto(base);await expect(np.locator('h1')).toBeVisible();await expect(np.locator('#guide')).toBeVisible();await expect(np.locator('noscript')).toBeVisible();checked('JavaScript disabled retains readable content and guidance');await noJS.close();
  report.result='passed';
} catch(error) {report.result='failed';report.error=String(error);throw error;}
finally {report.finished_at=new Date().toISOString();await writeFile(path.join(output,'report.json'),JSON.stringify(report,null,2));await browser.close();}
