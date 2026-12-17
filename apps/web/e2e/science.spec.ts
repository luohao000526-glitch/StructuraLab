import { test, expect, type Page, type APIRequestContext } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import path from 'node:path';

type FileRecord = { id: string; name: string; sha256: string };
const root = path.resolve('../..');
async function setup(page: Page, request: APIRequestContext, names: string[]) {
  const response = await request.post('/api/projects', { data: { name: `Scientific browser QA ${names.join(',')}` } });
  expect(response.status()).toBe(201);
  const project = await response.json();
  await page.goto('/#files');
  await page.getByLabel('当前项目', { exact: true }).selectOption(project.id);
  await expect(page.getByText('为研究添加第一份数据')).toBeVisible();
  await page.getByTestId('upload-input').setInputFiles(names.map(name => path.join(root, ['identity.cif', 'ter-altloc.pdb', 'label-names.cif'].includes(name) ? 'tests/browser-fixtures' : 'tests/fixtures', name)));
  await expect(page.locator('.upload-result.done')).toHaveCount(names.length);
  await expect(page.getByTestId('file-list').locator('tbody tr')).toHaveCount(names.length);
  await page.getByRole('button', { name: '关闭通知', exact: true }).click();
  return (await (await request.get(`/api/files?project_id=${project.id}`)).json()) as FileRecord[];
}
async function structure(page: Page, request: APIRequestContext, file: FileRecord) {
  await page.goto('/#explorer');
  await page.getByLabel('结构文件', { exact: true }).selectOption(file.id);
  const data = await (await request.get(`/api/files/${file.id}/structure`)).json();
  await ready(page, data.models[0].atom_count);
  return data;
}
async function ready(page: Page, atoms: number) {
  await expect(page.getByTestId('molstar-ready')).toHaveAttribute('data-ready', 'true', { timeout: 45_000 });
  await expect(page.getByTestId('molstar-ready')).toHaveAttribute('data-atom-count', String(atoms));
  await expect.poll(async () => Number(await page.getByTestId('molstar-ready').getAttribute('data-representation-count'))).toBeGreaterThan(0);
  await expect(page.getByTestId('molstar-host').locator('canvas')).toBeVisible();
}

test('real PDB WebGL, actual chain/residue selection and representations', async ({ page, request }) => {
  test.setTimeout(180_000);
  const errors: string[] = [], external: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', req => { const url = new URL(req.url()); if (url.protocol.startsWith('http') && !['localhost', '127.0.0.1'].includes(url.hostname)) external.push(req.url()); });
  const files = await setup(page, request, ['1CRN.pdb']);
  const report = await structure(page, request, files[0]);
  expect(report.summary.atom_count).toBe(327);
  await page.getByLabel('作者链', { exact: true }).selectOption(report.chains[0].key);
  await expect(page.getByTestId('selected-atom-count')).toHaveText('327');
  const residue = report.residues.find((r: { auth_seq_id: string }) => r.auth_seq_id === '1');
  expect(residue.atom_count).toBe(7);
  await page.getByLabel('残基选择', { exact: true }).selectOption(residue.key);
  await expect(page.getByTestId('selected-atom-count')).toHaveText('7');
  await expect(page.getByTestId('selection-summary')).toContainText('THR');
  await page.locator('.structure-layout').screenshot({ path: '../../.runtime/science-viewer.png', animations: 'disabled' });
  await page.screenshot({ path: '../../.runtime/science-crambin.png', fullPage: true, animations: 'disabled' });
  for (const representation of ['ball-and-stick', 'spacefill', 'molecular-surface']) {
    await page.getByLabel('结构表示', { exact: true }).selectOption(representation);
    await ready(page, 327);
    await expect(page.getByTestId('selected-atom-count')).toHaveText('7');
  }
  await page.getByLabel('结构着色', { exact: true }).selectOption('element-symbol');
  await ready(page, 327);
  await page.getByRole('button', { name: '清除选择', exact: true }).click();
  await expect(page.getByTestId('selected-atom-count')).toHaveText('0');
  expect(errors).toEqual([]);
  expect(external).toEqual([]);
});

test('mmCIF ligand/metal selection and NMR model switching use real rendered atoms', async ({ page, request }) => {
  test.setTimeout(180_000);
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  const files = await setup(page, request, ['1STP.cif', '1CA2.cif', '1D3Z.cif']);
  for (const [name, comp] of [['1STP.cif', 'BTN'], ['1CA2.cif', 'ZN']]) {
    const report = await structure(page, request, files.find(f => f.name === name)!);
    const residue = report.residues.find((r: { comp_id: string }) => r.comp_id === comp);
    await page.getByLabel('残基选择', { exact: true }).selectOption(residue.key);
    await expect(page.getByTestId('selected-atom-count')).toHaveText(String(residue.atom_count));
    await expect(page.getByTestId('selection-summary')).toContainText(comp);
    if (comp === 'BTN') await page.screenshot({ path: '../../.runtime/science-biotin.png', fullPage: true, animations: 'disabled' });
  }
  const report = await structure(page, request, files.find(f => f.name === '1D3Z.cif')!);
  expect(report.models).toHaveLength(10);
  await page.getByLabel('结构模型', { exact: true }).selectOption('2');
  await ready(page, report.models[1].atom_count);
  const residue = report.residues.find((r: { model_id: string; auth_seq_id: string }) => r.model_id === '2' && r.auth_seq_id === '1');
  await page.getByLabel('残基选择', { exact: true }).selectOption(residue.key);
  await expect(page.getByTestId('selected-atom-count')).toHaveText(String(residue.atom_count));
  expect(errors).toEqual([]);
});

test('author vs label IDs, insertion codes and model identity stay distinct in Molstar and CSV', async ({ page, request }) => {
  test.setTimeout(120_000);
  const files = await setup(page, request, ['identity.cif']);
  const report = await structure(page, request, files[0]);
  for (const model of report.models) {
    await page.getByLabel('结构模型', { exact: true }).selectOption(model.model_id);
    await ready(page, 9);
    for (const residue of report.residues.filter((r: { model_id: string }) => r.model_id === model.model_id)) {
      await page.getByLabel('残基选择', { exact: true }).selectOption(residue.key);
      await expect(page.getByTestId('selected-atom-count')).toHaveText(String(residue.atom_count));
      await expect(page.getByTestId('selection-summary')).toContainText(`label X:${residue.label_seq_id}`);
    }
  }
  await page.getByRole('button', { name: '导出编号映射', exact: true }).click();
  await expect(page.getByTestId('task-status')).toHaveText('已完成', { timeout: 30_000 });
  await expect(page.getByTestId('task-logs')).toContainText('SHA-256');
  const download = page.waitForEvent('download');
  await page.getByRole('link', { name: '下载结果 residue_mapping.csv', exact: true }).click();
  const csv = (await readFile((await (await download).path())!)).toString('utf-8');
  expect(csv).toContain('insertion_code');
  expect(csv).toContain('1,A,X,101,2,A,ALA,polymer,2');
  expect(csv).toContain('2,A,X,101,1,,GLY,polymer,1');
  await page.reload();
  await expect(page.getByTestId('task-status')).toHaveText('已完成');
  await page.screenshot({ path: '../../.runtime/science-workflow.png', fullPage: true, animations: 'disabled' });
});

test('sequence report and structure task downloads include verified provenance', async ({ page, request }) => {
  const files = await setup(page, request, ['1CRN.cif']);
  await page.goto('/#workflow');
  await page.getByLabel('任务工具', { exact: true }).selectOption('structure_summary');
  await page.getByLabel('任务输入文件', { exact: true }).selectOption(files[0].id);
  await page.getByRole('button', { name: '提交任务', exact: true }).click();
  await expect(page.getByTestId('task-status')).toHaveText('已完成', { timeout: 30_000 });
  const download = page.waitForEvent('download');
  await page.getByRole('link', { name: '下载结果 structure_summary.json', exact: true }).click();
  const data = JSON.parse((await readFile((await (await download).path())!)).toString());
  expect(data.summary.atom_count).toBe(327);
  expect(data.provenance.input.sha256).toBe(files[0].sha256);
  await page.goto('/#files');
  const fasta = '>synthetic_a\nACDEFGHIKLMNPQRSTVWY\n>synthetic_b\nGAS\n';
  await page.getByTestId('upload-input').setInputFiles({ name: 'science.fasta', mimeType: 'text/plain', buffer: Buffer.from(fasta) });
  await expect(page.locator('.upload-result.done')).toHaveCount(1);
  await page.goto('/#sequence');
  await expect(page.getByTestId('sequence-summary')).toContainText('23');
  await page.getByRole('button', { name: '保存序列报告', exact: true }).click();
  await expect(page.getByTestId('task-status')).toHaveText('已完成', { timeout: 30_000 });
  const pending = page.waitForEvent('download');
  await page.getByRole('link', { name: '下载结果 sequence_summary.json', exact: true }).click();
  const sequence = JSON.parse((await readFile((await (await pending).path())!)).toString());
  expect(sequence.summary).toEqual({ record_count: 2, residue_count: 23 });
  expect(sequence.provenance.input.sha256).toBe(createHash('sha256').update(fasta).digest('hex'));
});

test('nonconsecutive PDB models, TER repeated numbers and alternate atoms remain selectable', async ({ page, request }) => {
  const files = await setup(page, request, ['ter-altloc.pdb']);
  const report = await structure(page, request, files[0]);
  expect(report.models.map((m: { model_id: string }) => m.model_id)).toEqual(['7', '12']);
  await page.getByLabel('结构表示', { exact: true }).selectOption('ball-and-stick');
  for (const model of report.models) {
    await page.getByLabel('结构模型', { exact: true }).selectOption(model.model_id);
    await ready(page, 9);
    for (const residue of report.residues.filter((r: { model_id: string }) => r.model_id === model.model_id)) {
      await page.getByLabel('残基选择', { exact: true }).selectOption(residue.key);
      await expect(page.getByTestId('selected-atom-count')).toHaveText(String(residue.atom_count));
    }
  }
});

test('mmCIF label atom/component names and absent author IDs select source atoms', async ({ page, request }) => {
  const files = await setup(page, request, ['label-names.cif']);
  const report = await structure(page, request, files[0]);
  for (const model of report.models) {
    await page.getByLabel('结构模型', { exact: true }).selectOption(model.model_id);
    await ready(page, 9);
    const chain = report.chains.find((c: { model_id: string }) => c.model_id === model.model_id);
    await page.getByLabel('作者链', { exact: true }).selectOption(chain.key);
    await expect(page.getByTestId('selected-atom-count')).toHaveText('9');
    for (const residue of report.residues.filter((r: { model_id: string }) => r.model_id === model.model_id)) {
      expect(residue.comp_id).toBe('USR');
      expect(residue.atoms[0].name).toMatch(/^Q/);
      await page.getByLabel('残基选择', { exact: true }).selectOption(residue.key);
      await expect(page.getByTestId('selected-atom-count')).toHaveText(String(residue.atom_count));
    }
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByRole('heading', { name: '结构信息', exact: true })).toBeVisible();
  const width = await page.evaluate(() => ({ content: document.documentElement.scrollWidth, viewport: innerWidth }));
  expect(width.content).toBeLessThanOrEqual(width.viewport + 1);
  await page.screenshot({ path: '../../.runtime/science-mobile.png', fullPage: true, animations: 'disabled' });
});

test('delayed task responses cannot cross project boundaries', async ({ page, request }) => {
  const files = await setup(page, request, ['1CRN.pdb']);
  const firstId = await page.getByLabel('当前项目', { exact: true }).inputValue();
  const task = await (await request.post('/api/tasks', { data: { tool_id: 'structure_summary', file_id: files[0].id, parameters: {} } })).json();
  await expect.poll(async () => (await (await request.get(`/api/tasks/${task.id}`)).json()).status).toBe('completed');
  const second = await (await request.post('/api/projects', { data: { name: 'Empty task race target' } })).json();
  await page.reload();
  let release!: () => void, arrived!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  const hit = new Promise<void>(resolve => { arrived = resolve; });
  let delivered!: () => void; const delivery = new Promise<void>(resolve => { delivered = resolve; });
  await page.route(`**/api/task-summaries?project_id=${firstId}&limit=50`, async route => {
    const response = await route.fetch(); arrived(); await gate; await route.fulfill({ response }).catch(() => undefined); delivered();
  });
  await page.goto('/#workflow');
  await hit;
  await page.getByLabel('当前项目', { exact: true }).selectOption(second.id);
  await expect(page.getByText('还没有分析任务', { exact: true })).toBeVisible();
  release(); await delivery;
  await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  await expect(page.getByTestId('task-row')).toHaveCount(0);
  await expect(page.getByText('还没有分析任务', { exact: true })).toBeVisible();
});
