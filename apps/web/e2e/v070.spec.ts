import { test, expect, type APIRequestContext, type Page, type Locator } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import type { AtomOptions, SourceAtom } from '../app/iteration-types';
import type { TaskRecord } from '../app/science-types';

async function project(request: APIRequestContext, name: string) {
  const response = await request.post('/api/projects', { data: { name: `v070 browser ${name}` } });
  expect(response.status()).toBe(201); return response.json() as Promise<{ id: string }>;
}
async function upload(request: APIRequestContext, id: string, name: string, buffer: Buffer) {
  const response = await request.post('/api/files', { multipart: { project_id: id, source_type: 'unknown', file: { name, mimeType: 'text/plain', buffer } } });
  expect(response.status(), await response.text()).toBe(201); return response.json() as Promise<{ id: string; sha256: string }>;
}
async function enter(page: Page, id: string, hash = 'files') { await page.goto(`/#${hash}`); await page.getByLabel('当前项目', { exact: true }).selectOption(id); }
async function finished(request: APIRequestContext, id: string) {
  let task: TaskRecord;
  await expect.poll(async () => { task = await (await request.get(`/api/tasks/${id}`)).json(); return task.status; }, { timeout: 90000 }).toBe('completed');
  return task!;
}
async function createTask(request: APIRequestContext, fileId: string, tool: string, parameters: object, referenceFileId?: string) {
  const response = await request.post('/api/tasks', { data: { file_id: fileId, tool_id: tool, parameters, ...(referenceFileId ? { reference_file_id: referenceFileId } : {}) } });
  expect(response.status(), await response.text()).toBe(202); return finished(request, (await response.json()).id);
}
async function selectAtom(root: Page | Locator, label: 'A' | 'B', atom: SourceAtom) {
  await root.getByLabel(`原子 ${label} 完整链`, { exact: true }).selectOption(atom.chain_key);
  await root.getByLabel(`原子 ${label} 残基`, { exact: true }).selectOption(atom.residue_key);
  await root.getByLabel(`原子 ${label} 记录`, { exact: true }).selectOption(String(atom.source_atom_index));
}
async function distanceReady(page: Page, a: number, b: number) {
  await expect(page.getByTestId('distance-viewer-ready')).toHaveAttribute('data-ready', 'true', { timeout: 45000 });
  await expect(page.getByTestId('distance-viewer-ready')).toHaveAttribute('data-atom-count', '2');
  await expect(page.getByTestId('distance-viewer-ready')).toHaveAttribute('data-atom-a-index', String(a));
  await expect(page.getByTestId('distance-viewer-ready')).toHaveAttribute('data-atom-b-index', String(b));
  await expect(page.getByTestId('distance-viewer-host').locator('canvas')).toBeVisible();
  const png = await page.getByTestId('distance-viewer-host').locator('canvas').screenshot();
  const colors = await page.evaluate(async encoded => {
    const bitmap = await createImageBitmap(new Blob([Uint8Array.from(atob(encoded), c => c.charCodeAt(0))], { type: 'image/png' }));
    const canvas = new OffscreenCanvas(bitmap.width, bitmap.height); const context = canvas.getContext('2d')!; context.drawImage(bitmap, 0, 0);
    const pixels = context.getImageData(0, 0, bitmap.width, bitmap.height).data; const colors = new Set<number>();
    for (let i = 0; i < pixels.length; i += 4) colors.add((pixels[i] << 16) | (pixels[i + 1] << 8) | pixels[i + 2]);
    bitmap.close(); return colors.size;
  }, png.toString('base64'));
  expect(colors).toBeGreaterThan(32);
}

test('real RCSB import retries a lost confirmation without duplicate files and creates an unchanged-input historical reuse', async ({ page, request }) => {
  test.setTimeout(240000); const p = await project(request, 'PDB import retry'); await enter(page, p.id);
  const bodies: unknown[] = []; let lost = false;
  await page.route('**/api/files/import-pdb', async route => {
    bodies.push(route.request().postDataJSON());
    if (!lost) { lost = true; const response = await route.fetch({ timeout: 90000 }); expect(response.status(), await response.text()).toBe(201); await route.abort('failed'); }
    else await route.continue();
  });
  await page.getByRole('button', { name: '从 PDB 导入', exact: true }).click();
  await page.getByLabel('PDB ID', { exact: true }).fill('1CRN');
  await page.getByRole('button', { name: '导入到当前项目', exact: true }).click();
  await expect(page.getByRole('dialog').getByRole('alert')).toContainText('可使用同一请求重试', { timeout: 95000 });
  await page.getByRole('button', { name: '重试本次导入', exact: true }).click();
  await expect(page.getByTestId('pdb-import-result')).toBeVisible(); expect(bodies).toHaveLength(2); expect(bodies[1]).toEqual(bodies[0]);
  const files = await (await request.get(`/api/files?project_id=${p.id}`)).json(); expect(files).toHaveLength(1); expect(files[0].import_source.entry_id).toBe('1CRN');
  await page.getByRole('button', { name: '查看导入文件', exact: true }).click(); await expect(page.getByTestId('file-import-source')).toContainText('pdb_00001crn');
  await page.getByRole('button', { name: '打开结构浏览器', exact: true }).click();
  await expect(page.getByTestId('molstar-ready')).toHaveAttribute('data-ready', 'true', { timeout: 45000 });
  const responsePromise = page.waitForResponse(response => response.url().endsWith('/api/tasks') && response.request().method() === 'POST');
  await page.getByRole('button', { name: '保存结构报告', exact: true }).click(); const original = await finished(request, (await (await responsePromise).json()).id);
  await expect(page.getByTestId('task-status')).toHaveText('已完成');
  await page.getByRole('button', { name: '复用参数为新任务', exact: true }).click(); await expect(page.getByTestId('reuse-no-parameters')).toBeVisible();
  const before = await (await request.get(`/api/tasks?project_id=${p.id}`)).json(); expect(before).toHaveLength(1);
  const confirmed = page.waitForResponse(response => response.url().endsWith(`/api/tasks/${original.id}/reuse`) && response.request().method() === 'POST');
  await page.getByRole('button', { name: '确认创建新任务', exact: true }).click(); const created = await (await confirmed).json(); expect(created.id).not.toBe(original.id);
  await expect(page.getByTestId('task-reuse-origin')).toContainText(original.id);
  const unchanged = await (await request.get(`/api/tasks/${original.id}`)).json(); expect(unchanged).toEqual(original);
  await page.reload(); await expect(page.getByTestId('task-reuse-origin')).toContainText(original.id);
});

test('source ordinal atom selection preserves PDB TER, altloc, nonconsecutive models and editable distance reuse', async ({ page, request }) => {
  test.setTimeout(240000); const p = await project(request, 'TER exact distance'); const file = await upload(request, p.id, 'ter-altloc.pdb', await readFile(path.resolve('../..', 'tests/browser-fixtures/ter-altloc.pdb')));
  const options = await (await request.get(`/api/files/${file.id}/atom-options?project_id=${p.id}`)).json() as AtomOptions;
  const a = options.atoms.find(atom => atom.source_atom_index === 11)!; const b = options.atoms.find(atom => atom.source_atom_index === 16)!;
  expect(a.model_id).toBe('12'); expect(a.chain_key).not.toBe(b.chain_key);
  await enter(page, p.id, 'explorer'); await page.getByLabel('结构文件', { exact: true }).selectOption(file.id);
  await page.locator('.distance-workspace>summary').click(); await page.getByLabel('测距模型', { exact: true }).selectOption('12');
  await selectAtom(page, 'A', a);
  await expect(page.getByLabel('原子 A 记录', { exact: true }).locator('option[value="11"]')).toHaveText(/alt A · 占有率 0[.]5/);
  await expect(page.getByTestId('distance-atom-a')).toContainText('占有率 0.5');
  await selectAtom(page, 'B', a); await expect(page.getByRole('button', { name: '创建测距任务', exact: true })).toBeDisabled();
  await selectAtom(page, 'B', b); const responsePromise = page.waitForResponse(response => response.url().endsWith('/api/tasks') && response.request().method() === 'POST');
  await page.getByRole('button', { name: '创建测距任务', exact: true }).click(); const original = await finished(request, (await (await responsePromise).json()).id);
  await expect(page.getByTestId('distance-value')).toHaveAttribute('data-distance', '12'); await distanceReady(page, 11, 16);
  await page.getByRole('button', { name: '定位两个原子', exact: true }).click();
  await page.getByRole('button', { name: '复用参数为新任务', exact: true }).click(); const dialog = page.getByRole('dialog', { name: '复用历史参数', exact: true });
  await expect(dialog.getByLabel('测距模型', { exact: true })).toHaveValue('12'); await expect(dialog.getByLabel('原子 B 记录', { exact: true })).toHaveValue('16');
  const alternative = options.atoms.find(atom => atom.source_atom_index === 14)!; await selectAtom(dialog, 'B', alternative);
  let first = true; const bodies: unknown[] = [];
  await page.route(`**/api/tasks/${original.id}/reuse`, async route => { bodies.push(route.request().postDataJSON()); if (first) { first = false; const response = await route.fetch(); expect(response.status()).toBe(202); await route.abort('failed'); } else await route.continue(); });
  await dialog.getByRole('button', { name: '确认创建新任务', exact: true }).click(); await expect(dialog.getByRole('alert')).toContainText('暂未收到新任务确认');
  await expect(dialog.getByLabel('原子 B 记录', { exact: true })).toBeDisabled();
  await dialog.getByRole('button', { name: '重试确认同一次提交', exact: true }).click();
  await expect(page.getByTestId('task-reuse-origin')).toContainText('参数已修改'); expect(bodies).toHaveLength(2); expect(bodies[1]).toEqual(bodies[0]);
  await distanceReady(page, 11, 14); const all = await (await request.get(`/api/tasks?project_id=${p.id}`)).json(); expect(all).toHaveLength(2);
  expect(await (await request.get(`/api/tasks/${original.id}`)).json()).toEqual(original);
  await page.reload(); await distanceReady(page, 11, 14);
  const endpoints = page.getByTestId('distance-result').locator('.distance-endpoints > div');
  await expect(endpoints.nth(0)).toContainText('alt A');
  await expect(endpoints.nth(1)).toContainText('alt B');
  await expect(endpoints.nth(0)).toContainText('占有率 0.5');
  await expect(endpoints.nth(1)).toContainText('占有率 0.5');
});

test('all seven tools expose readable locked-input drafts and cancel never queues a task', async ({ page, request }) => {
  test.setTimeout(300000); const p = await project(request, 'seven tool drafts');
  const structure = await upload(request, p.id, '1CRN.pdb', await readFile(path.resolve('../..', 'tests/fixtures/1CRN.pdb')));
  const fasta = await upload(request, p.id, 'SYNTHETIC_DRAFT.fasta', Buffer.from('>duplicate\nACGTAC\n>duplicate\nACGTC\n>third\nACGTTAC\n'));
  const tasks: TaskRecord[] = [];
  for (const tool of ['structure_summary', 'residue_mapping', 'sequence_summary']) tasks.push(await createTask(request, tool === 'sequence_summary' ? fasta.id : structure.id, tool, {}));
  tasks.push(await createTask(request, fasta.id, 'mafft_msa', { sequence_type: 'dna', strategy: 'fft-ns-2', threads: 1, preserve_case: true }));
  tasks.push(await createTask(request, structure.id, 'structure_prepare', {}));
  tasks.push(await createTask(request, structure.id, 'usalign_pairwise', { mobile_model_id: '1', mobile_auth_asym_id: 'A', reference_model_id: '1', reference_auth_asym_id: 'A', atom_selection: 'CA', alignment_mode: 'rigid', altloc_policy: 'highest_occupancy' }, structure.id));
  tasks.push(await createTask(request, structure.id, 'atom_distance', { model_id: '1', atom_a_index: 1, atom_b_index: 2 }));
  await enter(page, p.id, 'workflow');
  for (const task of tasks) {
    await page.evaluate(id => { location.hash = `workflow?taskId=${id}`; }, task.id);
    await expect(page.locator('.task-detail .task-id')).toHaveText(task.id);
    await page.getByRole('button', { name: '复用参数为新任务', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: '复用历史参数', exact: true }); await expect(dialog.getByTestId('reuse-confirm')).toBeEnabled();
    await expect(dialog.getByTestId('reuse-locked-input')).toHaveCount(task.tool_id === 'usalign_pairwise' ? 2 : 1);
    if (task.tool_id === 'mafft_msa') { await expect(dialog.getByLabel('复用序列类型')).toHaveValue('dna'); await dialog.getByLabel('复用序列类型').selectOption('protein'); }
    else if (task.tool_id === 'structure_prepare') { await expect(dialog.getByLabel('保留全部模型', { exact: true })).toBeChecked(); await dialog.getByLabel('保留类别 水', { exact: true }).uncheck(); }
    else if (task.tool_id === 'usalign_pairwise') { await expect(dialog.getByLabel('复用移动模型')).toHaveValue('1'); await expect(dialog.getByLabel('复用参考作者链')).toHaveValue('"A"'); }
    else if (task.tool_id === 'atom_distance') await expect(dialog.getByLabel('原子 A 记录', { exact: true })).toHaveValue('1');
    else await expect(dialog.getByTestId('reuse-no-parameters')).toBeVisible();
    await page.keyboard.press('Escape'); await expect(dialog).toHaveCount(0);
    expect(await (await request.get(`/api/tasks/${task.id}`)).json()).toEqual(task);
  }
  const all = await (await request.get(`/api/tasks?project_id=${p.id}`)).json(); expect(all).toHaveLength(7);
});

test('late reuse drafts never cross project boundaries and an explicit foreign draft is rejected', async ({ page, request }) => {
  test.setTimeout(150000); const p = await project(request, 'reuse isolation source'); const other = await project(request, 'reuse isolation empty');
  const file = await upload(request, p.id, '1CRN.pdb', await readFile(path.resolve('../..', 'tests/fixtures/1CRN.pdb'))); const task = await createTask(request, file.id, 'structure_summary', {});
  await enter(page, p.id, 'workflow'); await page.evaluate(id => { location.hash = `workflow?taskId=${id}`; }, task.id); await expect(page.locator('.task-detail .task-id')).toHaveText(task.id);
  let release!: () => void; let fetched!: () => void; const held = new Promise<void>(resolve => { release = resolve; }); const started = new Promise<void>(resolve => { fetched = resolve; });
  await page.route(`**/api/tasks/${task.id}/reuse-draft?*`, async route => { const response = await route.fetch(); fetched(); await held; await route.fulfill({ response }).catch(() => undefined); });
  await page.getByRole('button', { name: '复用参数为新任务', exact: true }).click(); await started;
  await page.keyboard.press('Escape'); await page.getByLabel('当前项目', { exact: true }).selectOption(other.id); release(); await page.unrouteAll({ behavior: 'wait' });
  await expect(page.getByTestId('reuse-draft')).toHaveCount(0); await expect(page.getByTestId('task-row')).toHaveCount(0);
  await page.evaluate(id => { location.hash = `workflow?draftTaskId=${id}`; }, task.id);
  await expect(page.getByRole('dialog').getByRole('alert')).toContainText('此项目中没有该历史任务'); await expect(page.getByTestId('reuse-confirm')).toHaveCount(0);
  expect(await (await request.get(`/api/tasks?project_id=${other.id}`)).json()).toHaveLength(0);
});

test('mmCIF source names, insertion codes, reordered model atoms and zero distance remain exact', async ({ page, request }) => {
  test.setTimeout(180000); const p = await project(request, 'CIF source mapping');
  const tags = ['group_PDB','id','type_symbol','label_atom_id','label_alt_id','label_comp_id','label_asym_id','label_entity_id','label_seq_id','pdbx_PDB_ins_code','Cartn_x','Cartn_y','Cartn_z','occupancy','B_iso_or_equiv','auth_seq_id','auth_comp_id','auth_asym_id','auth_atom_id','pdbx_PDB_model_num'];
  const rows = [
    'ATOM 1 C CA A ALA L 1 1 A 0 0 0 0.5 20 101 GLY AUTHOR XX 7',
    'ATOM 1 N N B ALA L 1 2 A 3 4 0 0.5 20 102 GLY AUTHOR YY 7',
    'ATOM 1 N N B ALA L 1 2 A 3 4 10 0.5 20 102 GLY AUTHOR YY 19',
    'ATOM 1 C CA A ALA L 1 1 A 0 0 10 0.5 20 101 GLY AUTHOR XX 19',
    'ATOM 1 O O . ALA L 1 3 A 0 0 10 1 20 103 GLY AUTHOR ZZ 19',
  ];
  const cif = `data_SYNTHETIC_GEOMETRY_SOFTWARE_FIXTURE\nloop_\n${tags.map(tag => `_atom_site.${tag}`).join('\n')}\n${rows.join('\n')}\n#\n`;
  const file = await upload(request, p.id, 'SYNTHETIC_GEOMETRY.cif', Buffer.from(cif));
  const task = await createTask(request, file.id, 'atom_distance', { model_id: '19', atom_a_index: 4, atom_b_index: 3 });
  await enter(page, p.id, 'explorer'); await page.evaluate(({ file, task }) => { location.hash = `explorer?fileId=${file}&taskId=${task}`; }, { file: file.id, task: task.id });
  await expect(page.getByTestId('distance-value')).toHaveAttribute('data-distance', '5'); await distanceReady(page, 4, 3);
  const zero = await createTask(request, file.id, 'atom_distance', { model_id: '19', atom_a_index: 4, atom_b_index: 5 });
  await page.evaluate(({ file, task }) => { location.hash = `explorer?fileId=${file}&taskId=${task}`; }, { file: file.id, task: zero.id });
  await expect(page.getByTestId('distance-value')).toHaveAttribute('data-distance', '0'); await distanceReady(page, 4, 5);
});

test('older file refresh responses cannot replace the newest current project list', async ({ page, request }) => {
  const p = await project(request, 'file list generations'); const bytes = await readFile(path.resolve('../..', 'tests/fixtures/1CRN.pdb'));
  await upload(request, p.id, 'A.pdb', bytes); await enter(page, p.id); await expect(page.getByRole('button', { name: /A.pdb/ })).toBeVisible();
  let held = false; let release!: () => void; let fetched!: () => void; const hold = new Promise<void>(resolve => { release = resolve; }); const started = new Promise<void>(resolve => { fetched = resolve; });
  await page.route(`**/api/files?project_id=${p.id}`, async route => { if (held) return route.continue(); held = true; const response = await route.fetch(); fetched(); await hold; await route.fulfill({ response }).catch(() => undefined); });
  await page.getByRole('button', { name: '刷新文件列表', exact: true }).click(); await started;
  const b = await upload(request, p.id, 'B.pdb', bytes); await page.getByRole('button', { name: '刷新文件列表', exact: true }).click();
  await expect(page.getByRole('button', { name: /B.pdb/ })).toBeVisible();
  await page.getByRole('button', { name: /B.pdb/ }).click(); await page.getByRole('button', { name: '打开结构浏览器', exact: true }).click();
  release(); await page.unrouteAll({ behavior: 'wait' }); await expect(page.getByLabel('结构文件', { exact: true })).toHaveValue(b.id);
  await expect(page.getByTestId('molstar-ready')).toHaveAttribute('data-ready', 'true', { timeout: 45000 });
  await expect(page.getByLabel('结构文件', { exact: true })).toHaveValue(b.id);
});
