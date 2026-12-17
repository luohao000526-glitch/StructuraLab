// An already-running extracted release and a seeded QA project are required.
import { chromium, expect } from '@playwright/test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { parseArgs } from 'node:util';

const { values } = parseArgs({ options: { base: { type: 'string' }, out: { type: 'string' }, transport: { type: 'string' } } });
const releaseInfo = await readFile(new URL('../../api/release_info.py', import.meta.url), 'utf8');
const build = /^BUILD = "([^"]+)"/m.exec(releaseInfo)[1];
const port = /^DEFAULT_PORT = (\d+)/m.exec(releaseInfo)[1];
assert.equal(values.base, 'http://127.0.0.1:' + port, 'Only the extracted local release is valid');
assert.ok(values.out, '--out evidence directory is required');
const base = values.base, out = path.resolve(values.out);
const transport = values.transport ?? base;
assert.match(transport, /^http:\/\/127\.0\.0\.1:\d+$/);
await mkdir(out, { recursive: true });
const result = { base, checkedAt: new Date().toISOString(), result: 'failed' };
let browser, page;
async function json(route) {
  const response = await fetch(transport + route, { redirect: 'error', signal: AbortSignal.timeout(20000) });
  assert.equal(response.status, 200, route);
  return response.json();
}
try {
  const health = await json('/api/health');
  assert.equal(health.app, 'StructuraLab');
  assert.equal(health.status, 'ok');
  assert.equal(health.build_id, build);
  const matches = (await json('/api/projects')).filter(p => p.name === 'RELEASE-QA-SMOKE');
  assert.equal(matches.length, 1, 'Expected exactly one RELEASE-QA-SMOKE project');
  const project = matches[0];
  const files = (await json('/api/files?project_id=' + encodeURIComponent(project.id))).filter(f => f.name === '1CRN.pdb');
  assert.equal(files.length, 1, 'Expected exactly one pre-seeded 1CRN.pdb');
  const file = files[0];
  const structure = await json('/api/files/' + encodeURIComponent(file.id) + '/structure');
  assert.equal(structure.summary.atom_count, 327);
  const first = structure.residues[0];
  assert.equal(first.comp_id, 'THR'); assert.equal(String(first.auth_seq_id), '1'); assert.equal(first.atom_count, 7);
  Object.assign(result, { build: health.build_id, project: project.name, file: file.name, sourceSHA256: file.sha256 });
  browser = await chromium.launch({ channel: 'msedge', headless: true });
  page = await browser.newPage({ baseURL: base, viewport: { width: 1450, height: 960 }, acceptDownloads: true });
  if (transport !== base) {
    await page.route(base + '/**', async route => {
      const url = transport + route.request().url().slice(base.length);
      await route.fulfill({ response: await route.fetch({ url, maxRedirects: 0 }) });
    });
  }
  const errors = [], missingResources = [], externalRequests = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('request', req => {
    if (/^https?:/.test(req.url()) && new URL(req.url()).origin !== base) externalRequests.push(req.url());
  });
  page.on('response', r => {
    if (r.status() >= 400 && ['document','script','stylesheet','font','worker'].includes(r.request().resourceType())) missingResources.push([r.status(),r.url()]);
  });
  await page.goto('/#dashboard');
  await page.getByLabel('当前项目', { exact: true }).selectOption(project.id);
  await expect(page.getByRole('figure', { name: /1CRN/ })).toBeVisible();
  await expect(page.getByRole('heading', { name: '研究路径' })).toBeVisible();
  await expect(page.getByRole('heading', { name: '数据就位，继续研究。' })).toBeVisible();
  await page.screenshot({path:path.join(out,'atlas-home.png'),animations:'disabled'});
  const plate=page.getByRole('figure',{name:/1CRN/});
  await plate.getByRole('button',{name:'残基定位'}).click();
  const residueControl=plate.getByRole('slider',{name:'参考图残基'});
  await expect(residueControl).toHaveAttribute('aria-valuetext','THR 1');
  await residueControl.focus();await page.keyboard.press('End');
  await expect(residueControl).toHaveAttribute('aria-valuetext','ASN 46');
  await expect(plate.getByRole('button',{name:'下一个参考残基'})).toBeDisabled();
  await plate.getByRole('button',{name:'上一个参考残基'}).click();
  await expect(residueControl).toHaveValue('45');
  await page.screenshot({path:path.join(out,'atlas-residue.png'),animations:'disabled'});
  const formats=page.getByRole('region',{name:'项目文件构成'});
  await expect(formats.getByRole('button',{name:'查看 FASTA 文件，1 份'})).toBeVisible();
  await formats.getByRole('button',{name:'查看 PDB 文件，1 份'}).click();
  await expect(page).toHaveURL(/#files/);
  await expect.poll(()=>page.evaluate(()=>window.scrollY)).toBe(0);
  await expect(page.getByTestId('file-list')).toContainText(file.name, { timeout: 20000 });
  await expect(page.getByTestId('file-list')).not.toContainText('release-test.fasta');
  await page.getByRole('button',{name:file.name,exact:false}).first().click();
  await page.locator('summary').filter({hasText:'使用指南 · 从文件开始'}).click();
  await page.getByRole('button',{name:'浏览这份结构'}).click();
  await expect(page.getByLabel('结构文件',{exact:true})).toHaveValue(file.id);
  const ready = page.getByTestId('molstar-ready');
  await expect(ready).toHaveAttribute('data-ready','true',{ timeout: 60000 });
  await expect(ready).toHaveAttribute('data-atom-count','327');
  await page.locator('summary').filter({hasText:'使用指南 · 定位链与残基'}).click();
  await page.getByRole('button',{name:'定位当前范围的首个残基'}).click();
  await expect(page.getByTestId('selected-atom-count')).toHaveText('7');
  await expect.poll(async () => Number(await ready.getAttribute('data-representation-count'))).toBeGreaterThan(0);
  await expect(page.getByTestId('molstar-host').locator('canvas')).toBeVisible();
  await page.getByRole('button',{name:'清除选择',exact:true}).click();
  await page.getByLabel('作者链', { exact: true }).selectOption(structure.chains[0].key);
  await expect(page.getByTestId('selected-atom-count')).toHaveText('327');
  await page.getByLabel('残基选择', { exact: true }).selectOption(first.key);
  await expect(page.getByTestId('selected-atom-count')).toHaveText('7');
  await expect(page.getByTestId('selection-summary')).toContainText('THR');
  await page.locator('.structure-layout').screenshot({ path: path.join(out, 'viewer.png'), animations:'disabled' });
  await page.getByLabel('导出宽度', {exact:true}).fill('800');
  await page.getByLabel('导出高度', {exact:true}).fill('600');
  await page.getByRole('button', {name:'生成图片预览', exact:true}).click();
  const preview = page.getByTestId('view-export-preview');
  await expect(preview).toBeVisible({timeout:60000});
  const distinctColors = await preview.evaluate(async img => {
    await img.decode();
    const c=document.createElement('canvas'); c.width=img.naturalWidth; c.height=img.naturalHeight;
    const ctx=c.getContext('2d'); ctx.drawImage(img,0,0);
    return new Set(new Uint32Array(ctx.getImageData(0,0,c.width,c.height).data.buffer)).size;
  });
  assert.ok(distinctColors > 16, 'Export must contain rendered model pixels');
  async function download(label, name) {
    const wait = page.waitForEvent('download');
    await page.getByText(label, {exact:true}).click();
    const dest = path.join(out,name);
    await (await wait).saveAs(dest);
    return readFile(dest);
  }
  const png = await download('下载 PNG', '1CRN-first-residue.png');
  const state = JSON.parse(await download('下载视图 JSON','1CRN-first-residue.json'));
  assert.equal(png.subarray(0,8).toString('hex'),'89504e470d0a1a0a');
  assert.equal(png.readUInt32BE(16),800); assert.equal(png.readUInt32BE(20),600);
  assert.equal(state.image.sha256, createHash('sha256').update(png).digest('hex'));
  assert.equal(state.source.project_id,project.id); assert.equal(state.source.sha256,file.sha256);
  assert.equal(state.selection.count,7); assert.equal(new Set(state.selection.atom_indices).size,7);
  await page.getByRole('navigation').getByRole('button',{name:'设置',exact:true}).click();
  await expect(page.locator('.version-label')).toContainText(build);
  await expect(page.locator('.version-label')).toContainText('本地正式版');
  await page.screenshot({path:path.join(out,'settings.png'),fullPage:true,animations:'disabled'});
  const motion=page.getByRole('combobox',{name:'界面动效'});
  await page.emulateMedia({reducedMotion:'reduce'});
  await expect(motion).toHaveValue('system');
  await expect(page.locator('.page-heading')).toHaveCSS('animation-name','none');
  await motion.selectOption('full');
  await expect(page.locator('.page-heading')).toHaveCSS('animation-name','atlas-route-reveal');
  await page.reload();
  await expect(motion).toHaveValue('full');
  await motion.selectOption('quiet');
  await expect(page.locator('.page-heading')).toHaveCSS('animation-name','none');
  await motion.selectOption('system');
  for (const mode of ['system','full','quiet']) {
    await motion.selectOption(mode);
    await page.goto(values.base + '/#dashboard');
    const step=page.getByTestId('research-step-files');
    await step.hover();
    const arrow=step.locator('.research-step-link>svg');
    if (mode==='full') await expect(arrow).not.toHaveCSS('transform','none');
    else await expect(arrow).toHaveCSS('transform','none');
    await page.getByRole('navigation').getByRole('button',{name:'设置',exact:true}).click();
  }
  assert.deepEqual(errors,[]); assert.deepEqual(missingResources,[]); assert.deepEqual(externalRequests,[]);
  Object.assign(result, { result:'passed', browser:browser.version(), modelAtoms:327, residue:'THR 1', selectedAtoms:7,
    png:{width:800,height:600,sha256:state.image.sha256,distinctColors}, errors, missingResources, externalRequests });
} catch (e) {
  result.error = String(e.stack || e);
  if (page) await page.screenshot({path:path.join(out,'failure.png'),timeout:5000}).catch(()=>{});
  throw e;
} finally {
  await browser?.close();
  await writeFile(path.join(out,'release-ui-report.json'),JSON.stringify(result,null,2)+'\n');
}
