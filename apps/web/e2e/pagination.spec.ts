import { test, expect, type Page, type APIRequestContext } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import type { TaskSummaryPage } from '../app/science-types';

async function project(request: APIRequestContext, name: string) { const response = await request.post('/api/projects', { data: { name: `Pagination QA ${name}` } }); expect(response.status()).toBe(201); return (await response.json()).id as string; }
async function file(request: APIRequestContext, projectId: string, fasta = false) {
  const buffer = fasta ? Buffer.from('>SYNTHETIC_PAGINATION_TEST\nACGTACGT\n') : await readFile(path.resolve('../..', 'tests/fixtures/1CRN.pdb'));
  const response = await request.post('/api/files', { multipart: { project_id: projectId, file: { name: fasta ? 'SYNTHETIC_PAGES.fasta' : '1CRN.pdb', mimeType: 'text/plain', buffer } } }); expect(response.status()).toBe(201); return (await response.json()).id as string;
}
async function task(request: APIRequestContext, fileId: string, distance = false) { const response = await request.post('/api/tasks', { data: { file_id: fileId, tool_id: distance ? 'atom_distance' : 'sequence_summary', parameters: distance ? { model_id: '1', atom_a_index: 1, atom_b_index: 2 } : {} } }); expect(response.status(), await response.text()).toBe(202); return (await response.json()).id as string; }
async function enter(page: Page, projectId: string, view = 'workflow') { await page.goto(`/#${view}`); await page.getByLabel('当前项目', { exact: true }).selectOption(projectId); }
async function allDone(request: APIRequestContext, projectId: string, total: number) { await expect.poll(async () => (await (await request.get(`/api/task-summaries?project_id=${projectId}&limit=1`)).json()).status_counts.completed, { timeout: 120000 }).toBe(total); }

test('summary pages, full project counts, historical deep links and tool filtering preserve exact membership', async ({ page, request }) => {
  test.setTimeout(300000); const id = await project(request, '55 tasks'); const pdb = await file(request, id); const fasta = await file(request, id, true);
  for (let i = 0; i < 52; i++) await task(request, pdb, true);
  for (let i = 0; i < 3; i++) await task(request, fasta);
  await allDone(request, id, 55);
  const ordered = await (await request.get(`/api/task-summaries?project_id=${id}&limit=100`)).json() as TaskSummaryPage;
  const old = ordered.items.at(-1)!; const observed: string[] = [];
  page.on('request', value => { if (value.method() === 'GET' && new URL(value.url()).pathname === '/api/tasks') observed.push(value.url()); });
  await enter(page, id, 'dashboard'); await expect(page.getByTestId('dashboard-task-total')).toHaveText('55'); await expect(page.getByTestId('dashboard-task-completed')).toHaveText('55'); await expect(page.getByTestId('dashboard-task-row')).toHaveCount(5);
  await page.evaluate(taskId => { location.hash = `workflow?taskId=${taskId}`; }, old.id);
  await expect(page.getByTestId('task-pagination')).toHaveAttribute('data-loaded', '50'); await expect(page.getByTestId('task-pagination')).toHaveAttribute('data-total', '55');
  await expect(page.locator('.task-detail .task-id')).toHaveText(old.id); await expect(page.getByTestId('task-pinned-note')).toBeVisible();
  const firstIds = await page.locator('[data-testid="task-row"]:not([data-pinned="true"])').evaluateAll(rows => rows.map(row => row.getAttribute('data-task-id'))); expect(firstIds).toEqual(ordered.items.slice(0, 50).map(item => item.id));
  await page.getByRole('button', { name: '加载更多任务', exact: true }).click(); await expect(page.getByTestId('task-pagination')).toHaveAttribute('data-loaded', '55');
  expect(await page.getByTestId('task-row').evaluateAll(rows => rows.map(row => row.getAttribute('data-task-id')))).toEqual(ordered.items.map(item => item.id)); await expect(page.getByTestId('task-pinned-note')).toHaveCount(0);
  await page.screenshot({ path: '../../.runtime/pagination-desktop.png', fullPage: true, animations: 'disabled' });
  await page.evaluate(({ fileId, taskId }) => { location.hash = `explorer?fileId=${fileId}&taskId=${taskId}`; }, { fileId: pdb, taskId: old.id });
  await expect(page.getByTestId('task-pagination')).toHaveAttribute('data-total', '52'); await expect(page.getByTestId('task-pagination')).toHaveAttribute('data-loaded', '50');
  await expect(page.getByLabel('历史测距任务', { exact: true })).toHaveValue(old.id);
  await page.getByRole('button', { name: '加载更多任务', exact: true }).click(); await expect(page.getByTestId('task-pagination')).toHaveAttribute('data-loaded', '52');
  await page.setViewportSize({ width: 390, height: 844 }); await page.getByTestId('task-pagination').scrollIntoViewIfNeeded();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
  await page.screenshot({ path: '../../.runtime/pagination-mobile.png', fullPage: true, animations: 'disabled' }); expect(observed).toEqual([]);
});

test('cursor expiration resets pages while retaining an old explicit detail, and a new submission starts a fresh snapshot', async ({ page, request }) => {
  test.setTimeout(240000); const id = await project(request, 'cursor reset'); const input = await file(request, id, true); const ids: string[] = [];
  for (let i = 0; i < 53; i++) ids.push(await task(request, input)); await allDone(request, id, 53);
  const ordered = await (await request.get(`/api/task-summaries?project_id=${id}&limit=100`)).json() as TaskSummaryPage; const old = ordered.items.at(-1)!;
  await enter(page, id); await page.evaluate(taskId => { location.hash = `workflow?taskId=${taskId}`; }, old.id); await expect(page.locator('.task-detail .task-id')).toHaveText(old.id);
  let rejected = false;
  await page.route('**/api/task-summaries?*', async route => { const url = new URL(route.request().url()); if (url.searchParams.get('project_id') === id && url.searchParams.has('cursor') && !rejected) { rejected = true; return route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ detail: 'TEST: cursor epoch expired' }) }); } await route.continue(); });
  await page.getByRole('button', { name: '加载更多任务', exact: true }).click(); await expect(page.getByTestId('task-pagination-notice')).toContainText('已重新加载最新首页');
  await expect(page.getByTestId('task-pagination')).toHaveAttribute('data-loaded', '50'); await expect(page.locator('.task-detail .task-id')).toHaveText(old.id);
  const external = await task(request, input); await allDone(request, id, 54);
  await page.getByRole('button', { name: '加载更多任务', exact: true }).click(); await expect(page.getByTestId('task-pagination')).toHaveAttribute('data-loaded', '53'); await expect(page.getByTestId('task-pagination')).toHaveAttribute('data-total', '53');
  await expect(page.locator(`[data-testid="task-row"][data-task-id="${external}"]`)).toHaveCount(0);
  await page.getByRole('button', { name: '刷新任务', exact: true }).click(); await expect(page.getByTestId('task-pagination')).toHaveAttribute('data-total', '54');
  await expect(page.locator(`[data-testid="task-row"][data-task-id="${external}"]`)).toBeVisible();
  await page.getByLabel('任务工具', { exact: true }).selectOption('sequence_summary'); await page.getByLabel('任务输入文件', { exact: true }).selectOption(input);
  const createdResponse = page.waitForResponse(response => response.url().endsWith('/api/tasks') && response.request().method() === 'POST'); await page.getByRole('button', { name: '提交任务', exact: true }).click(); const created = await (await createdResponse).json();
  await expect(page.getByTestId('task-pagination')).toHaveAttribute('data-loaded', '50'); await expect(page.getByTestId('task-pagination')).toHaveAttribute('data-total', '55'); await expect(page.locator('.task-detail .task-id')).toHaveText(created.id);
});

test('visible running summaries poll the same cursor and stale page replies cannot cross projects', async ({ page, request }) => {
  test.setTimeout(150000); const id = await project(request, 'stable poll'); const other = await project(request, 'empty poll target'); const input = await file(request, id, true); await task(request, input); await allDone(request, id, 1);
  let simulateRunning = true; const cursors: (string | null)[] = [];
  let release!: () => void; let arrived!: () => void; let delivered!: () => void; const hold = new Promise<void>(resolve => { release = resolve; }); const hit = new Promise<void>(resolve => { arrived = resolve; }); const delivery = new Promise<void>(resolve => { delivered = resolve; }); let delay = false;
  await page.route('**/api/task-summaries?*', async route => { const url = new URL(route.request().url()); if (url.searchParams.get('project_id') !== id || url.searchParams.get('limit') !== '50') return route.continue(); const response = await route.fetch(); const value = await response.json(); cursors.push(url.searchParams.get('cursor')); if (simulateRunning) { value.items[0].status = 'running'; value.status_counts.running = 1; value.status_counts.completed = 0; } if (delay && url.searchParams.has('cursor')) { arrived(); await hold; await route.fulfill({ response, json: value }).catch(() => undefined); delivered(); } else await route.fulfill({ response, json: value }); });
  await enter(page, id); await expect.poll(() => cursors.length).toBeGreaterThanOrEqual(3); expect(cursors[0]).toBeNull(); expect(cursors[1]).toBeTruthy(); expect(cursors[2]).toBe(cursors[1]);
  delay = true; await hit; await page.getByLabel('当前项目', { exact: true }).selectOption(other); await expect(page.getByText('还没有分析任务', { exact: true })).toBeVisible(); simulateRunning = false; release(); await delivery;
  await expect(page.getByTestId('task-row')).toHaveCount(0); await expect(page.getByTestId('task-pagination')).toHaveAttribute('data-total', '0');
});

test('late old file errors and completion cannot overwrite a new project loading state', async ({ page, request }) => {
  const first = await project(request, 'old failed file read'); const second = await project(request, 'new pending file read'); await file(request, first, true); await file(request, second, true);
  await enter(page, first, 'files'); await expect(page.getByRole('button', { name: /SYNTHETIC_PAGES.fasta/ })).toBeVisible();
  let oldRelease!: () => void, newRelease!: () => void, oldArrived!: () => void, newArrived!: () => void;
  const oldGate = new Promise<void>(resolve => { oldRelease = resolve; }); const newGate = new Promise<void>(resolve => { newRelease = resolve; }); const oldHit = new Promise<void>(resolve => { oldArrived = resolve; }); const newHit = new Promise<void>(resolve => { newArrived = resolve; });
  await page.route(`**/api/files?project_id=${first}`, async route => { oldArrived(); await oldGate; await route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ detail: 'OLD_PROJECT_FAILURE' }) }).catch(() => undefined); });
  await page.route(`**/api/files?project_id=${second}`, async route => { const response = await route.fetch(); newArrived(); await newGate; await route.fulfill({ response }); });
  await page.getByRole('button', { name: '刷新文件列表', exact: true }).click(); await oldHit;
  await page.getByLabel('当前项目', { exact: true }).selectOption(second); await newHit; oldRelease();
  await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  await expect(page.getByText('OLD_PROJECT_FAILURE')).toHaveCount(0); await expect(page.getByText('正在读取项目文件…', { exact: true })).toBeVisible();
  newRelease(); await expect(page.getByRole('button', { name: /SYNTHETIC_PAGES.fasta/ })).toBeVisible(); await expect(page.locator('.error-banner')).toHaveCount(0);
});

test('an active task beyond the first page keeps aggregate polling alive without adding it to loaded membership', async ({ page, request }) => {
  test.setTimeout(240000); const id = await project(request, 'off-page active counts'); const input = await file(request, id, true);
  for (let index = 0; index < 51; index++) await task(request, input); await allDone(request, id, 51);
  const ordered = await (await request.get(`/api/task-summaries?project_id=${id}&limit=100`)).json() as TaskSummaryPage; const old = ordered.items.at(-1)!;
  // Replay the supported server situation: page one is entirely terminal,
  // while one older member is running. Requests and opaque cursors stay real.
  const cursors: (string | null)[] = []; let active = true;
  await page.route('**/api/task-summaries?*', async route => {
    const url = new URL(route.request().url()); if (url.searchParams.get('project_id') !== id || url.searchParams.get('limit') !== '50') return route.continue();
    const response = await route.fetch(); const body = await response.json() as TaskSummaryPage;
    expect(body.items).toHaveLength(50); expect(body.items.every(item => item.status === 'completed')).toBe(true);
    cursors.push(url.searchParams.get('cursor')); if (active) { body.status_counts.completed = 50; body.status_counts.running = 1; }
    await route.fulfill({ response, json: body });
  });
  await enter(page, id); await expect(page.getByTestId('task-pagination')).toHaveAttribute('data-loaded', '50');
  await expect.poll(() => cursors.length).toBeGreaterThanOrEqual(3); expect(cursors[0]).toBeNull(); expect(cursors[1]).toBeTruthy(); expect(cursors[2]).toBe(cursors[1]);
  await expect(page.locator('[data-testid="task-row"][data-status="completed"]')).toHaveCount(50);
  await page.evaluate(taskId => { location.hash = `workflow?taskId=${taskId}`; }, old.id); await expect(page.locator('.task-detail .task-id')).toHaveText(old.id);
  await expect(page.getByTestId('task-pinned-note')).toBeVisible(); await expect(page.getByTestId('task-pagination')).toHaveAttribute('data-loaded', '50');
  active = false; const previous = cursors.length; await expect.poll(() => cursors.length).toBeGreaterThan(previous);
  await expect(page.getByTestId('task-pagination')).toHaveAttribute('data-total', '51');
});
