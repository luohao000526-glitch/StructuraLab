import { test, expect, type Page, type APIRequestContext } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import path from 'node:path';

type FileRecord = { id: string; name: string; sha256: string };
async function setup(page: Page, request: APIRequestContext, names: string[]) {
  const response = await request.post('/api/projects', { data: { name: `Alignment browser QA ${names.join(',')}` } });
  expect(response.status()).toBe(201);
  const project = await response.json();
  await page.goto('/#files');
  await page.getByLabel('当前项目', { exact: true }).selectOption(project.id);
  await expect(page.getByText('为研究添加第一份数据')).toBeVisible();
  await page.getByTestId('upload-input').setInputFiles(names.map(name => path.resolve('../..', 'tests/fixtures', name)));
  await expect(page.locator('.upload-result.done')).toHaveCount(names.length);
  await page.getByRole('button', { name: '关闭通知', exact: true }).click();
  return { project, files: (await (await request.get(`/api/files?project_id=${project.id}`)).json()) as FileRecord[] };
}
async function choose(page: Page, request: APIRequestContext, label: string, file: FileRecord, model = '1') {
  await page.getByLabel(`${label}文件`, { exact: true }).selectOption(file.id);
  await expect(page.getByLabel(`${label}模型`, { exact: true })).toBeEnabled();
  await page.getByLabel(`${label}模型`, { exact: true }).selectOption(model);
  const report = await (await request.get(`/api/files/${file.id}/structure`)).json();
  const chain = report.chains.find((item: { model_id: string; auth_asym_id: string }) => item.model_id === model && item.auth_asym_id === 'A');
  await page.getByLabel(`${label}作者链`, { exact: true }).selectOption(chain.key);
}
async function overlayReady(page: Page, atoms: number) {
  await expect(page.getByTestId('alignment-overlay-ready')).toHaveAttribute('data-ready', 'true', { timeout: 45_000 });
  await expect(page.getByTestId('alignment-overlay-ready')).toHaveAttribute('data-atom-count', String(atoms));
  await expect.poll(async () => Number(await page.getByTestId('alignment-overlay-ready').getAttribute('data-representation-count'))).toBeGreaterThan(0);
  await expect(page.getByTestId('alignment-overlay-host').locator('canvas')).toBeVisible();
}

test('actual US-align, two inputs, WebGL pair selection, exports and history navigation', async ({ page, request }) => {
  test.setTimeout(180_000);
  const errors: string[] = [], external: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', req => { const url = new URL(req.url()); if (url.protocol.startsWith('http') && !['localhost', '127.0.0.1'].includes(url.hostname)) external.push(req.url()); });
  const { files } = await setup(page, request, ['1CRN.pdb', '1CRN.cif']);
  await page.goto('/#alignment');
  await expect(page.getByTestId('alignment-tool-availability')).toHaveText('本地工具可用');
  await expect(page.getByRole('button', { name: '运行结构比对', exact: true })).toBeDisabled();
  const mobile = files.find(f => f.name === '1CRN.pdb')!, reference = files.find(f => f.name === '1CRN.cif')!;
  await choose(page, request, '参考', reference);
  await choose(page, request, '移动', mobile);
  await page.getByRole('button', { name: '运行结构比对', exact: true }).click();
  await expect(page.getByTestId('task-status')).toHaveText('已完成', { timeout: 45_000 });
  await expect(page.getByTestId('tm-score-reference')).toHaveText('1.0000');
  await expect(page.getByTestId('tm-score-mobile')).toHaveText('1.0000');
  await expect(page.getByTestId('alignment-rmsd')).toHaveText('0.000');
  await expect(page.getByTestId('alignment-pair-count')).toHaveText('46');
  await expect(page.getByTestId('task-inputs')).toContainText(mobile.sha256);
  await expect(page.getByTestId('task-inputs')).toContainText(reference.sha256);
  await overlayReady(page, 92);
  await page.getByRole('button', { name: '聚焦配对 1', exact: true }).click();
  await expect(page.getByTestId('alignment-selected-atom-count')).toHaveText('2');
  await expect(page.getByTestId('alignment-pair-details')).toContainText('A:1 THR');
  await page.getByLabel('显示移动结构', { exact: true }).uncheck();
  await page.getByLabel('显示移动结构', { exact: true }).check();
  await page.getByRole('button', { name: '清除配对选择', exact: true }).click();
  await expect(page.getByTestId('alignment-selected-atom-count')).toHaveText('0');
  await page.getByRole('button', { name: '重置叠合视角', exact: true }).click();
  await page.waitForTimeout(400); // Let the Mol* camera reset transition finish for the visual artifact.
  await page.locator('.alignment-overlay-layout').screenshot({ path: '../../.runtime/alignment-overlay.png', animations: 'disabled' });
  await page.evaluate(() => scrollTo(0, 0));
  await page.screenshot({ path: '../../.runtime/alignment-desktop.png', fullPage: true, animations: 'disabled' });
  const taskId = new URLSearchParams(new URL(page.url()).hash.split('?')[1]).get('taskId')!;
  const task = await (await request.get(`/api/tasks/${taskId}`)).json();
  expect(task.results).toHaveLength(6);
  for (const result of task.results) {
    const pending = page.waitForEvent('download');
    await page.getByRole('link', { name: `下载结果 ${result.name}`, exact: true }).click();
    const bytes = await readFile((await (await pending).path())!);
    expect(createHash('sha256').update(bytes).digest('hex')).toBe(result.sha256);
  }
  await page.reload();
  await expect(page.getByLabel('历史比对任务', { exact: true })).toHaveValue(taskId);
  await overlayReady(page, 92);
  await page.goto(`/#workflow?taskId=${taskId}`);
  await expect(page.getByTestId('task-status')).toHaveText('已完成');
  await page.getByRole('button', { name: '打开比对与叠合结果', exact: true }).click();
  await expect(page.getByLabel('历史比对任务', { exact: true })).toHaveValue(taskId);
  await page.getByRole('navigation').getByRole('button', { name: '工作台概览', exact: true }).click();
  await expect(page.getByTestId('worker-health')).toContainText('运行正常');
  const row = page.getByTestId('dashboard-task-row').filter({ hasText: 'US-align' });
  await expect(row).toHaveAttribute('data-task-id', taskId);
  await page.screenshot({ path: '../../.runtime/dashboard-v030.png', fullPage: true, animations: 'disabled' });
  await row.click();
  await expect(page.getByLabel('历史比对任务', { exact: true })).toHaveValue(taskId);
  expect(errors).toEqual([]);
  expect(external).toEqual([]);
});

test('same-file NMR models preserve source IDs, mapping pagination and narrow layout', async ({ page, request }) => {
  test.setTimeout(180_000);
  const { files } = await setup(page, request, ['1D3Z.cif']);
  await page.goto('/#alignment');
  await choose(page, request, '参考', files[0], '1');
  await choose(page, request, '移动', files[0], '2');
  await page.getByRole('button', { name: '运行结构比对', exact: true }).click();
  await expect(page.getByTestId('task-status')).toHaveText('已完成', { timeout: 45_000 });
  await overlayReady(page, 152);
  await page.getByRole('button', { name: '映射下一页', exact: true }).click();
  await page.getByTestId('alignment-pair-select').last().click();
  await expect(page.getByTestId('alignment-selected-atom-count')).toHaveText('2');
  await expect(page.getByTestId('alignment-pair-details')).toContainText('Model 1');
  await expect(page.getByTestId('alignment-pair-details')).toContainText('Model 2');
  await page.getByLabel('搜索比对残基', { exact: true }).fill('A:1 MET');
  await expect(page.getByTestId('alignment-pair-select')).toHaveCount(1);
  await page.getByTestId('alignment-pair-select').click();
  await expect(page.getByTestId('alignment-pair-details')).toContainText('A:1 MET');
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(async () => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1);
  await page.getByRole('button', { name: '重置叠合视角', exact: true }).click();
  await page.waitForTimeout(400); // Camera transition, not a readiness assertion.
  await page.evaluate(() => scrollTo(0, 0));
  await page.screenshot({ path: '../../.runtime/alignment-mobile.png', fullPage: true, animations: 'disabled' });
});

test('task detail retries after network failure and project switch clears route context', async ({ page, request }) => {
  const { project, files } = await setup(page, request, ['1CRN.pdb']);
  const create = await request.post('/api/tasks', { data: { tool_id: 'structure_summary', file_id: files[0].id, parameters: {} } });
  expect(create.status()).toBe(202);
  const task = await create.json();
  await expect.poll(async () => (await (await request.get(`/api/tasks/${task.id}`)).json()).status).toBe('completed');
  await page.route(`**/api/tasks/${task.id}`, route => route.abort());
  await page.goto(`/#workflow?taskId=${task.id}`);
  await expect(page.locator('.inline-error[role="alert"]')).toBeVisible();
  await page.unroute(`**/api/tasks/${task.id}`);
  await expect(page.getByTestId('task-status')).toHaveText('已完成', { timeout: 10_000 });
  const second = await (await request.post('/api/projects', { data: { name: 'Isolated empty project' } })).json();
  await page.reload();
  await expect(page.getByLabel('当前项目', { exact: true })).toHaveValue(project.id);
  await page.getByLabel('当前项目', { exact: true }).selectOption(second.id);
  await expect(page).toHaveURL(/#workflow$/);
  await expect(page.getByTestId('task-status')).toHaveCount(0);
  await expect(page.locator('.task-id')).toHaveCount(0);
  await page.reload();
  await expect(page.getByTestId('task-status')).toHaveCount(0);
});

test('late task submission cannot navigate back into a previous project', async ({ page, request }) => {
  const { files } = await setup(page, request, ['1CRN.pdb']);
  const second = await (await request.post('/api/projects', { data: { name: 'Late response destination' } })).json();
  await page.reload();
  await page.goto('/#workflow');
  await page.getByLabel('任务输入文件', { exact: true }).selectOption(files[0].id);
  let release!: () => void, intercepted!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  const reached = new Promise<void>(resolve => { intercepted = resolve; });
  await page.route('**/api/tasks', async route => {
    if (route.request().method() !== 'POST') { await route.continue(); return; }
    const response = await route.fetch(); intercepted(); await held; await route.fulfill({ response });
  });
  await page.getByRole('button', { name: '提交任务', exact: true }).click();
  await reached;
  await page.getByLabel('当前项目', { exact: true }).selectOption(second.id);
  const returned = page.waitForResponse(response => response.url().endsWith('/api/tasks') && response.request().method() === 'POST');
  release();
  await (await returned).finished();
  await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  await expect(page.getByLabel('当前项目', { exact: true })).toHaveValue(second.id);
  await expect(page).toHaveURL(/#workflow$/);
  await expect(page.getByRole('heading', { name: '还没有分析任务', exact: true })).toBeVisible();
  await expect(page.getByTestId('task-status')).toHaveCount(0);
});
