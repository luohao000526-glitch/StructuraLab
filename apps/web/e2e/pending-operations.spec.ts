import { test, expect, type APIRequestContext, type Page } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { pendingKey, type PendingScope } from '../app/pending-operation';
import type { AtomOptions, ReuseDraft } from '../app/iteration-types';
import type { TaskRecord } from '../app/science-types';

async function project(request: APIRequestContext, label: string) {
  const response = await request.post('/api/projects', { data: { name: `Pending recovery ${label}` } });
  expect(response.status()).toBe(201); return response.json() as Promise<{ id: string }>;
}
async function enter(page: Page, id: string, view = 'files') { await page.goto(`/#${view}`); await page.getByLabel('当前项目', { exact: true }).selectOption(id); }
async function saved(page: Page, scope: PendingScope) { return page.evaluate(key => { const value = sessionStorage.getItem(key); return value ? JSON.parse(value) : null; }, pendingKey(scope)); }
async function finished(request: APIRequestContext, id: string) {
  let task!: TaskRecord;
  await expect.poll(async () => { task = await (await request.get(`/api/tasks/${id}`)).json(); return task.status; }, { timeout: 60000 }).toBe('completed'); return task;
}
async function source(request: APIRequestContext, projectId: string, tool = 'structure_summary') {
  const upload = await request.post('/api/files', { multipart: { project_id: projectId, source_type: 'unknown', file: { name: '1CRN.pdb', mimeType: 'text/plain', buffer: await readFile(path.resolve('../..', 'tests/fixtures/1CRN.pdb')) } } });
  expect(upload.status()).toBe(201); const file = await upload.json();
  const response = await request.post('/api/tasks', { data: { file_id: file.id, tool_id: tool, parameters: tool === 'atom_distance' ? { model_id: '1', atom_a_index: 1, atom_b_index: 2 } : {} } });
  expect(response.status()).toBe(202); return { file, task: await finished(request, (await response.json()).id) };
}
async function openReuse(page: Page, taskId: string) {
  await page.evaluate(id => { location.hash = `workflow?draftTaskId=${id}`; }, taskId);
  const dialog = page.getByRole('dialog', { name: '复用历史参数', exact: true }); await expect(dialog).toBeVisible(); return dialog;
}

test('import lost confirmation survives close, project switching and refresh with the original UUID', async ({ page, request }) => {
  test.setTimeout(180000); const p = await project(request, 'import'); const other = await project(request, 'import isolation');
  const scope: PendingScope = { kind: 'pdb-import', projectId: p.id }; const bodies: unknown[] = [];
  await page.route('**/api/files/import-pdb', async route => {
    bodies.push(route.request().postDataJSON());
    if (bodies.length === 1) { const response = await route.fetch({ timeout: 90000 }); expect(response.status(), await response.text()).toBe(201); await route.fulfill({ status: 502, body: 'Gateway lost the already-committed response' }); }
    else if (bodies.length === 2 || bodies.length === 3) await route.fulfill({ status: bodies.length === 2 ? 429 : 504, body: 'This confirmation attempt failed; the original operation remains committed' });
    else await route.continue();
  });
  await enter(page, p.id); await page.getByRole('button', { name: '从 PDB 导入', exact: true }).click();
  await page.getByLabel('PDB ID', { exact: true }).fill('1CRN'); await page.getByRole('button', { name: '导入到当前项目', exact: true }).click();
  await expect(page.getByRole('dialog').getByRole('alert')).toContainText('502', { timeout: 95000 });
  const original = await saved(page, scope); expect(original.payload).toEqual(bodies[0]);
  await page.getByRole('button', { name: '关闭从 PDB 导入', exact: true }).click();
  await page.getByLabel('当前项目', { exact: true }).selectOption(other.id); await page.getByRole('button', { name: '从 PDB 导入', exact: true }).click();
  await expect(page.getByTestId('pending-operation')).toHaveCount(0); await expect(page.getByLabel('PDB ID', { exact: true })).toBeEditable();
  await page.keyboard.press('Escape'); await page.getByLabel('当前项目', { exact: true }).selectOption(p.id);
  await page.reload(); await page.getByRole('button', { name: '从 PDB 导入', exact: true }).click();
  await expect(page.getByTestId('pending-operation')).toContainText('尚未确认'); await expect(page.getByLabel('PDB ID', { exact: true })).toHaveValue('1CRN'); await expect(page.getByLabel('PDB ID', { exact: true })).toBeDisabled();
  expect(bodies).toHaveLength(1); expect(await saved(page, scope)).toEqual(original);
  for (const status of ['429', '504']) {
    await page.getByRole('button', { name: '重试本次导入', exact: true }).click(); await expect(page.getByRole('dialog').getByRole('alert')).toContainText(status);
    expect(await saved(page, scope)).toEqual(original); await page.keyboard.press('Escape'); await page.getByRole('button', { name: '从 PDB 导入', exact: true }).click(); await expect(page.getByTestId('pending-operation')).toBeVisible();
  }
  await page.getByRole('button', { name: '重试本次导入', exact: true }).click(); await expect(page.getByTestId('pdb-import-result')).toBeVisible();
  expect(bodies).toHaveLength(4); bodies.forEach(body => expect(body).toEqual(bodies[0])); expect(await saved(page, scope)).toBeNull();
  expect(await (await request.get(`/api/files?project_id=${p.id}`)).json()).toHaveLength(1); expect(await (await request.get(`/api/files?project_id=${other.id}`)).json()).toHaveLength(0);
});

test('edited reuse resumes the locked original snapshot after close and reload without fetching a replacement draft', async ({ page, request }) => {
  test.setTimeout(150000); const p = await project(request, 'edited reuse'); const { file, task } = await source(request, p.id, 'atom_distance');
  const scope: PendingScope = { kind: 'task-reuse', projectId: p.id, sourceTaskId: task.id };
  const options = await (await request.get(`/api/files/${file.id}/atom-options?project_id=${p.id}`)).json() as AtomOptions;
  const atom = options.atoms.find(value => value.source_atom_index === 3)!;
  await enter(page, p.id, 'workflow'); let dialog = await openReuse(page, task.id);
  await expect(dialog.getByLabel('原子 B 记录', { exact: true })).toHaveValue('2');
  await dialog.getByLabel('原子 B 完整链', { exact: true }).selectOption(atom.chain_key); await dialog.getByLabel('原子 B 残基', { exact: true }).selectOption(atom.residue_key); await dialog.getByLabel('原子 B 记录', { exact: true }).selectOption('3');
  const bodies: Record<string, unknown>[] = [];
  await page.route(`**/api/tasks/${task.id}/reuse`, async route => {
    bodies.push(route.request().postDataJSON());
    if (bodies.length === 1) { const response = await route.fetch(); expect(response.status()).toBe(202); await route.fulfill({ status: 503, body: 'Gateway lost the already-created task response' }); }
    else if (bodies.length === 2) await route.fulfill({ status: 429, json: { detail: 'Confirmation is temporarily rate limited' } });
    else await route.continue();
  });
  await dialog.getByTestId('reuse-confirm').click(); await expect(dialog.getByRole('alert')).toContainText('503');
  const original = await saved(page, scope); expect(original.payload.parameters.atom_b_index).toBe(3); expect(original.snapshot.parameters.atom_b_index).toBe(2);
  await page.keyboard.press('Escape'); let freshDrafts = 0;
  await page.route(`**/api/tasks/${task.id}/reuse-draft?*`, async route => { freshDrafts++; await route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ detail: 'No replacement draft is permitted during recovery' }) }); });
  dialog = await openReuse(page, task.id); await expect(dialog.getByTestId('pending-operation')).toBeVisible();
  await page.reload(); dialog = page.getByRole('dialog', { name: '复用历史参数', exact: true }); await expect(dialog.getByTestId('pending-operation')).toBeVisible();
  await dialog.getByText('查看原确认参数', { exact: true }).click(); await expect(dialog.getByTestId('pending-parameters')).toContainText('"atom_b_index": 3');
  expect(freshDrafts).toBe(0); expect(bodies).toHaveLength(1); expect(await saved(page, scope)).toEqual(original);
  await dialog.getByRole('button', { name: '重试确认同一次提交', exact: true }).click();
  await expect(dialog.getByRole('alert')).toContainText('429'); expect(await saved(page, scope)).toEqual(original); await page.keyboard.press('Escape'); dialog = await openReuse(page, task.id); await expect(dialog.getByTestId('pending-operation')).toBeVisible();
  await dialog.getByRole('button', { name: '重试确认同一次提交', exact: true }).click();
  // The background can already show the task whose original response was lost.
  // Closing this dialog proves the current confirmation has actually completed.
  await expect(dialog).toHaveCount(0); await expect.poll(() => saved(page, scope)).toBeNull();
  await expect(page.getByTestId('task-reuse-origin')).toContainText(task.id); expect(bodies).toHaveLength(3); bodies.forEach(body => expect(body).toEqual(bodies[0])); expect(freshDrafts).toBe(0);
  const tasks = await (await request.get(`/api/tasks?project_id=${p.id}`)).json() as TaskRecord[]; expect(tasks).toHaveLength(2); expect(tasks.find(value => value.id !== task.id)?.parameters.atom_b_index).toBe(3);
  expect(await (await request.get(`/api/tasks/${task.id}`)).json()).toEqual(task);
});

test('mismatched reuse confirmation remains pending and another source task cannot consume it', async ({ page, request }) => {
  const p = await project(request, 'response identity'); const first = await source(request, p.id); const second = await source(request, p.id);
  const scope: PendingScope = { kind: 'task-reuse', projectId: p.id, sourceTaskId: first.task.id }; const bodies: unknown[] = []; let forge = true;
  await page.route(`**/api/tasks/${first.task.id}/reuse`, async route => {
    bodies.push(route.request().postDataJSON()); const response = await route.fetch();
    if (forge) { forge = false; const task = await response.json(); task.reuse.source_task_id = second.task.id; await route.fulfill({ response, json: task }); } else await route.fulfill({ response });
  });
  await enter(page, p.id, 'workflow'); let dialog = await openReuse(page, first.task.id); await expect(dialog.getByTestId('reuse-confirm')).toBeEnabled(); await dialog.getByTestId('reuse-confirm').click();
  await expect(dialog.getByRole('alert')).toContainText('来源不一致'); const original = await saved(page, scope); expect(original).not.toBeNull();
  await page.keyboard.press('Escape'); dialog = await openReuse(page, second.task.id); await expect(dialog.getByTestId('reuse-confirm')).toHaveText('确认创建新任务'); await expect(dialog.getByTestId('pending-operation')).toHaveCount(0);
  await page.keyboard.press('Escape'); dialog = await openReuse(page, first.task.id); await expect(dialog.getByTestId('pending-operation')).toBeVisible();
  await dialog.getByTestId('reuse-confirm').click(); await expect(dialog).toHaveCount(0); await expect.poll(() => saved(page, scope)).toBeNull(); await expect(page.getByTestId('task-reuse-origin')).toContainText(first.task.id);
  expect(bodies).toHaveLength(2); expect(bodies[1]).toEqual(bodies[0]);
  expect(await (await request.get(`/api/tasks?project_id=${p.id}`)).json()).toHaveLength(3);
});

test('explicitly abandoning an unconfirmed reuse is the only path to a new request UUID', async ({ page, request }) => {
  const p = await project(request, 'explicit new request'); const { task } = await source(request, p.id); const bodies: { request_id: string }[] = []; let lose = true;
  await page.route(`**/api/tasks/${task.id}/reuse`, async route => { bodies.push(route.request().postDataJSON()); if (lose) { lose = false; await route.abort('failed'); } else await route.continue(); });
  await enter(page, p.id, 'workflow'); const dialog = await openReuse(page, task.id); await expect(dialog.getByTestId('reuse-confirm')).toBeEnabled(); await dialog.getByTestId('reuse-confirm').click();
  await expect(dialog.getByRole('alert')).toContainText('暂未收到新任务确认'); await dialog.getByRole('button', { name: '放弃未确认请求并发起新操作', exact: true }).click();
  await expect(dialog.getByTestId('pending-operation')).toHaveCount(0); await expect(dialog.getByTestId('reuse-confirm')).toHaveText('确认创建新任务'); await expect(dialog.getByTestId('reuse-confirm')).toBeEnabled();
  await dialog.getByTestId('reuse-confirm').click(); await expect(page.getByTestId('task-reuse-origin')).toContainText(task.id); expect(bodies).toHaveLength(2); expect(bodies[1].request_id).not.toBe(bodies[0].request_id);
  expect(await (await request.get(`/api/tasks?project_id=${p.id}`)).json()).toHaveLength(2);
});

test('invalid stored versions and foreign snapshots block submission until explicitly discarded', async ({ page, request }) => {
  const p = await project(request, 'invalid local records'); const { task } = await source(request, p.id); await enter(page, p.id);
  const importScope: PendingScope = { kind: 'pdb-import', projectId: p.id };
  await page.evaluate(key => sessionStorage.setItem(key, JSON.stringify({ schema_version: 99, kind: 'pdb-import', created_at: new Date().toISOString(), payload: { project_id: 'foreign', pdb_id: '1CRN', request_id: crypto.randomUUID() } })), pendingKey(importScope));
  let posts = 0; await page.route('**/api/files/import-pdb', async route => { posts++; await route.abort(); });
  await page.getByRole('button', { name: '从 PDB 导入', exact: true }).click(); await expect(page.getByTestId('pending-storage-error')).toContainText('版本不兼容'); await expect(page.getByRole('button', { name: '导入到当前项目', exact: true })).toBeDisabled();
  await page.getByRole('button', { name: '放弃未确认请求并发起新操作', exact: true }).click(); await expect(page.getByLabel('PDB ID', { exact: true })).toBeEditable(); expect(await saved(page, importScope)).toBeNull(); await page.keyboard.press('Escape');
  const draft = await (await request.get(`/api/tasks/${task.id}/reuse-draft?project_id=${p.id}`)).json() as ReuseDraft;
  const reuseScope: PendingScope = { kind: 'task-reuse', projectId: p.id, sourceTaskId: task.id };
  await page.evaluate(({ key, draft }) => sessionStorage.setItem(key, JSON.stringify({ schema_version: 1, kind: 'task-reuse', created_at: new Date().toISOString(), source_task_id: draft.source_task_id, payload: { project_id: draft.project_id, draft_fingerprint: draft.draft_fingerprint, request_id: crypto.randomUUID(), parameters: draft.parameters }, snapshot: { ...draft, project_id: 'foreign-project' } })), { key: pendingKey(reuseScope), draft });
  const dialog = await openReuse(page, task.id); await expect(dialog.getByTestId('pending-storage-error')).toContainText('不属于当前项目'); await expect(dialog.getByTestId('reuse-confirm')).toHaveCount(0); expect(posts).toBe(0);
  await dialog.getByRole('button', { name: '放弃未确认请求并发起新操作', exact: true }).click(); await expect(dialog.getByTestId('reuse-confirm')).toBeEnabled(); expect(await saved(page, reuseScope)).toBeNull();
});

test('unavailable session storage explains the problem and never sends a submission', async ({ page, request }) => {
  const p = await project(request, 'storage unavailable'); const { task } = await source(request, p.id);
  await page.addInitScript(() => { Object.defineProperty(window, 'sessionStorage', { get() { throw new DOMException('Storage disabled', 'SecurityError'); } }); });
  let posts = 0; await page.route('**/api/files/import-pdb', async route => { posts++; await route.abort(); }); await page.route(`**/api/tasks/${task.id}/reuse`, async route => { posts++; await route.abort(); });
  await enter(page, p.id); await page.getByRole('button', { name: '从 PDB 导入', exact: true }).click(); await expect(page.getByTestId('pending-storage-error')).toContainText('会话存储不可用'); await expect(page.getByRole('button', { name: '导入到当前项目', exact: true })).toBeDisabled();
  await page.keyboard.press('Escape'); const dialog = await openReuse(page, task.id); await expect(dialog.getByTestId('pending-storage-error')).toContainText('会话存储不可用'); await expect(dialog.getByTestId('reuse-confirm')).toHaveCount(0); expect(posts).toBe(0);
});

test('storage quota failure happens before either import or reuse submission', async ({ page, request }) => {
  const p = await project(request, 'storage full'); const { task } = await source(request, p.id);
  await page.addInitScript(() => { const set = Storage.prototype.setItem; Storage.prototype.setItem = function(key, value) { if (key.startsWith('structuralab.pending.')) throw new DOMException('Full', 'QuotaExceededError'); return set.call(this, key, value); }; });
  let posts = 0; await page.route('**/api/files/import-pdb', async route => { posts++; await route.abort(); }); await page.route(`**/api/tasks/${task.id}/reuse`, async route => { posts++; await route.abort(); });
  await enter(page, p.id); await page.getByRole('button', { name: '从 PDB 导入', exact: true }).click(); await page.getByLabel('PDB ID', { exact: true }).fill('1CRN'); await page.getByRole('button', { name: '导入到当前项目', exact: true }).click();
  await expect(page.getByTestId('pending-storage-error')).toContainText('空间不足'); await page.keyboard.press('Escape'); const dialog = await openReuse(page, task.id); await expect(dialog.getByTestId('reuse-confirm')).toBeEnabled(); await dialog.getByTestId('reuse-confirm').click();
  await expect(dialog.getByTestId('pending-storage-error')).toContainText('空间不足'); expect(posts).toBe(0);
});

test('definite server rejection clears pending import and reuse records without automatic resubmission', async ({ page, request }) => {
  const p = await project(request, 'definite rejection'); const { task } = await source(request, p.id); await enter(page, p.id);
  const importScope: PendingScope = { kind: 'pdb-import', projectId: p.id }; const reuseScope: PendingScope = { kind: 'task-reuse', projectId: p.id, sourceTaskId: task.id }; let posts = 0;
  await page.route('**/api/files/import-pdb', async route => { posts++; await route.fulfill({ status: 422, json: { detail: 'Intentional rejected import' } }); });
  await page.route(`**/api/tasks/${task.id}/reuse`, async route => { posts++; await route.fulfill({ status: 409, json: { detail: 'Intentional version mismatch' } }); });
  await page.getByRole('button', { name: '从 PDB 导入', exact: true }).click(); await page.getByLabel('PDB ID', { exact: true }).fill('1CRN'); await page.getByRole('button', { name: '导入到当前项目', exact: true }).click();
  await expect(page.getByRole('dialog').getByRole('alert')).toContainText('明确拒绝'); expect(await saved(page, importScope)).toBeNull(); await expect(page.getByLabel('PDB ID', { exact: true })).toBeEditable();
  await page.keyboard.press('Escape'); const dialog = await openReuse(page, task.id); await expect(dialog.getByTestId('reuse-confirm')).toBeEnabled(); await dialog.getByTestId('reuse-confirm').click();
  await expect(dialog.getByRole('alert')).toContainText('Intentional version mismatch'); expect(await saved(page, reuseScope)).toBeNull(); await expect(dialog.getByTestId('reuse-confirm')).toBeDisabled(); expect(posts).toBe(2);
  expect(await (await request.get(`/api/tasks?project_id=${p.id}`)).json()).toHaveLength(1);
});
