import { test, expect, type Page, type APIRequestContext } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import path from 'node:path';

type FileRecord = { id: string; name: string; sha256: string };
type MsaRecord = { row_id: string; record_index: number; source_header: string; source_id: string; source_sequence: string; aligned_sequence: string; source_length: number };
async function setup(page: Page, request: APIRequestContext, names: string[], custom?: { name: string; buffer: Buffer }) {
  const response = await request.post('/api/projects', { data: { name: `MSA browser QA ${names.join(',') || custom?.name}` } });
  expect(response.status()).toBe(201); const project = await response.json();
  await page.goto('/#files');
  await page.getByLabel('当前项目', { exact: true }).selectOption(project.id);
  await expect(page.getByText('为研究添加第一份数据')).toBeVisible();
  if (custom) await page.getByTestId('upload-input').setInputFiles({ ...custom, mimeType: 'text/plain' });
  else await page.getByTestId('upload-input').setInputFiles(names.map(name => path.resolve('../..', 'tests/msa-fixtures', name)));
  await expect(page.locator('.upload-result.done')).toHaveCount(custom ? 1 : names.length);
  await page.getByRole('button', { name: '关闭通知', exact: true }).click();
  const files = await (await request.get(`/api/files?project_id=${project.id}`)).json() as FileRecord[];
  await page.goto('/#sequence');
  await expect(page.getByTestId('msa-tool-availability')).toHaveText('本地工具可用');
  return { project, files };
}
async function run(page: Page, request: APIRequestContext, file: FileRecord, type: string) {
  await page.getByLabel('MAFFT 输入文件', { exact: true }).selectOption(file.id);
  await page.getByLabel('MAFFT 序列类型', { exact: true }).selectOption(type);
  const submitted = page.waitForResponse(response => response.url().endsWith('/api/tasks') && response.request().method() === 'POST');
  await page.getByRole('button', { name: '运行多序列比对', exact: true }).click();
  const response = await submitted; expect(response.status()).toBe(202);
  const created = await response.json();
  await expect(page.getByTestId('msa-results')).toHaveAttribute('data-task-id', created.id, { timeout: 90_000 });
  await expect(page.getByTestId('task-status')).toHaveText('已完成', { timeout: 90_000 });
  await expect(page.getByTestId('msa-browser')).toBeVisible();
  const taskId = created.id;
  await expect(page).toHaveURL(new RegExp(`taskId=${taskId}`));
  const task = await (await request.get(`/api/tasks/${taskId}`)).json();
  const artifact = task.results.find((item: { name: string }) => item.name === 'msa.json');
  const report = await (await request.get(`/api/results/${artifact.id}/raw`)).json();
  return { task, report: report as { records: MsaRecord[]; metrics: { column_count: number; sequence_count: number } } };
}
function sourcePosition(sequence: string, column: number) {
  return sequence[column-1] === '-' ? null : sequence.slice(0, column).replaceAll('-', '').length;
}

test('public MAFFT grid, bidirectional mapping, exports and historical routes', async ({ page, request }) => {
  test.setTimeout(180_000);
  const errors: string[] = [], external: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', req => { const url = new URL(req.url()); if (url.protocol.startsWith('http') && !['localhost', '127.0.0.1'].includes(url.hostname)) external.push(req.url()); });
  const { files } = await setup(page, request, ['cytochrome-c-public.fasta']);
  await expect(page.getByLabel('MAFFT 序列类型', { exact: true })).toHaveValue('');
  await expect(page.getByRole('button', { name: '运行多序列比对', exact: true })).toBeDisabled();
  const { task, report } = await run(page, request, files[0], 'protein');
  await expect(page.getByTestId('msa-sequence-count')).toHaveText('3');
  await expect(page.getByTestId('msa-actual-strategy')).toContainText('实际策略：FFT-NS-2');
  const labelBox = await page.locator('.msa-grid .msa-row-heading').first().boundingBox();
  const firstCellBox = await page.getByTestId('msa-cell').first().boundingBox();
  expect(labelBox!.width).toBeGreaterThanOrEqual(140);
  expect(firstCellBox!.x).toBeGreaterThanOrEqual(labelBox!.x + labelBox!.width - 1);
  const cells = await page.getByTestId('msa-cell').evaluateAll(elements => elements.map(element => ({ row: Number(element.getAttribute('data-record-index')), column: Number(element.getAttribute('data-alignment-column')), source: element.getAttribute('data-source-position'), symbol: element.textContent })));
  expect(cells.length).toBeGreaterThan(0); expect(cells.length).toBeLessThanOrEqual(800);
  for (const cell of cells) {
    const row = report.records[cell.row-1];
    expect(cell.symbol).toBe(row.aligned_sequence[cell.column-1]);
    expect(cell.source).toBe(String(sourcePosition(row.aligned_sequence, cell.column)));
  }
  const row = report.records.find(record => record.aligned_sequence.includes('-'))!;
  expect(row).toBeTruthy(); const gap = row.aligned_sequence.indexOf('-')+1;
  await page.getByLabel('MSA 定位序列', { exact: true }).selectOption(row.row_id);
  await page.getByLabel('MSA 比对列', { exact: true }).fill(String(gap));
  await page.getByRole('button', { name: '定位比对列', exact: true }).click();
  await expect(page.getByTestId('msa-selection')).toHaveAttribute('data-record-index', String(row.record_index));
  await expect(page.getByTestId('msa-selection')).toHaveAttribute('data-alignment-column', String(gap));
  await expect(page.getByTestId('msa-selection')).toHaveAttribute('data-source-position', 'null');
  const gapCell = page.locator(`[data-testid="msa-cell"][data-record-index="${row.record_index}"][data-alignment-column="${gap}"]`);
  await expect(gapCell).toHaveText('-'); await expect(gapCell).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByLabel('MSA 原始序列位置', { exact: true })).toHaveValue('');
  const nongap = row.aligned_sequence.lastIndexOf(row.aligned_sequence.replaceAll('-', '').slice(-1))+1;
  await page.getByLabel('MSA 比对列', { exact: true }).fill(String(nongap));
  await page.getByRole('button', { name: '定位比对列', exact: true }).click();
  await expect(page.getByTestId('msa-selection')).toHaveAttribute('data-alignment-column', String(nongap));
  await expect(page.getByTestId('msa-selection')).toHaveAttribute('data-source-position', String(sourcePosition(row.aligned_sequence, nongap)));
  const wanted = row.source_length-1;
  let count = 0; const column = [...row.aligned_sequence].findIndex(symbol => symbol !== '-' && ++count === wanted)+1;
  await page.getByLabel('MSA 原始序列位置', { exact: true }).fill(String(wanted));
  await page.getByRole('button', { name: '定位原始位置', exact: true }).click();
  await expect(page.getByTestId('msa-selection')).toHaveAttribute('data-alignment-column', String(column));
  await expect(page.getByTestId('msa-selection')).toHaveAttribute('data-source-position', String(wanted));
  await expect(page.locator(`[data-testid="msa-cell"][data-record-index="${row.record_index}"][data-alignment-column="${column}"]`)).toHaveAttribute('aria-pressed', 'true');
  expect(task.results).toHaveLength(6);
  for (const result of task.results) {
    const pending = page.waitForEvent('download');
    await page.getByRole('link', { name: `下载结果 ${result.name}`, exact: true }).click();
    const bytes = await readFile((await (await pending).path())!);
    expect(createHash('sha256').update(bytes).digest('hex')).toBe(result.sha256);
  }
  await page.getByLabel('MSA 比对列', { exact: true }).fill('1');
  await page.getByRole('button', { name: '定位比对列', exact: true }).click();
  await page.getByTestId('msa-browser').screenshot({ path: '../../.runtime/msa-public-browser.png', animations: 'disabled' });
  await page.getByRole('button', { name: '切换深色主题', exact: true }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await page.getByTestId('msa-browser').screenshot({ path: '../../.runtime/msa-dark.png', animations: 'disabled' });
  await page.getByRole('button', { name: '切换浅色主题', exact: true }).click();
  await page.reload();
  await expect(page.getByLabel('历史 MSA 任务', { exact: true })).toHaveValue(task.id);
  await expect(page.getByTestId('msa-browser')).toBeVisible();
  await page.goto(`/#workflow?taskId=${task.id}`);
  await expect(page.getByTestId('task-status')).toHaveText('已完成');
  await page.getByRole('button', { name: '打开多序列比对结果', exact: true }).click();
  await expect(page.getByLabel('历史 MSA 任务', { exact: true })).toHaveValue(task.id);
  await page.getByRole('navigation').getByRole('button', { name: '工作台概览', exact: true }).click();
  await page.locator(`[data-testid="dashboard-task-row"][data-task-id="${task.id}"]`).click();
  await expect(page.getByTestId('msa-results')).toHaveAttribute('data-task-id', task.id);
  expect(errors).toEqual([]); expect(external).toEqual([]);
});

test('duplicate headers and case survive, markup stays text, and mapping crosses windows', async ({ page, request }) => {
  test.setTimeout(150_000);
  const dialogs: string[] = [];
  page.on('dialog', async dialog => { dialogs.push(dialog.message()); await dialog.dismiss(); });
  const { files } = await setup(page, request, ['protein-positions.fasta']);
  const { report } = await run(page, request, files[0], 'protein');
  expect(report.records[0].source_id).toBe(report.records[1].source_id);
  expect(report.records[0].row_id).not.toBe(report.records[1].row_id);
  const mixed = report.records[1]; expect(mixed.source_sequence).toMatch(/[a-z]/);
  await page.getByLabel('MSA 定位序列', { exact: true }).selectOption(mixed.row_id);
  await page.getByLabel('MSA 原始序列位置', { exact: true }).fill(String(mixed.source_length));
  await page.getByRole('button', { name: '定位原始位置', exact: true }).click();
  await expect(page.getByTestId('msa-selection')).toHaveAttribute('data-source-position', String(mixed.source_length));
  await expect(page.getByTestId('msa-column-range')).not.toContainText('列 1–');
  await page.getByLabel('MSA 定位序列', { exact: true }).selectOption(report.records[2].row_id);
  await expect(page.getByTestId('msa-source-header')).toContainText('<script>alert(1)</script>');
  expect(dialogs).toEqual([]);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(async () => page.evaluate(() => document.documentElement.scrollWidth-innerWidth)).toBeLessThanOrEqual(1);
  await expect.poll(async () => {
    const grid = await page.locator('.msa-grid-scroll').boundingBox();
    const label = await page.locator('.msa-grid .msa-row-heading').first().boundingBox();
    const selected = await page.locator('[data-testid="msa-cell"][aria-pressed="true"]').boundingBox();
    if (!grid || !label || !selected) return Infinity;
    return Math.max(grid.x+label.width-selected.x, selected.x+selected.width-grid.x-grid.width);
  }).toBeLessThanOrEqual(2);
  await page.evaluate(() => scrollTo(0, 0));
  await page.screenshot({ path: '../../.runtime/msa-mobile.png', fullPage: true, animations: 'disabled' });
});

test('explicit DNA/RNA policy, type reset and RNA U/case preservation', async ({ page, request }) => {
  test.setTimeout(180_000);
  const { project, files } = await setup(page, request, ['dna-iupac.fasta', 'rna-iupac.fasta', 'protein-ambiguity.fasta']);
  const rna = files.find(file => file.name === 'rna-iupac.fasta')!;
  const dna = files.find(file => file.name === 'dna-iupac.fasta')!;
  await page.getByLabel('MAFFT 输入文件', { exact: true }).selectOption(rna.id);
  await page.getByLabel('MAFFT 序列类型', { exact: true }).selectOption('dna');
  const rejected = page.waitForResponse(response => response.url().endsWith('/api/tasks') && response.request().method() === 'POST');
  await page.getByRole('button', { name: '运行多序列比对', exact: true }).click();
  expect((await rejected).status()).toBe(422);
  await expect(page.locator('.inline-error[role="alert"]')).toBeVisible();
  expect(await (await request.get(`/api/tasks?project_id=${project.id}`)).json()).toHaveLength(0);
  const { report } = await run(page, request, rna, 'rna');
  for (const row of report.records) {
    expect(row.aligned_sequence.replaceAll('-', '')).toBe(row.source_sequence);
    expect(row.source_sequence).toMatch(/[Uu]/); expect(row.source_sequence).not.toMatch(/[Tt]/);
  }
  await page.getByLabel('MAFFT 输入文件', { exact: true }).selectOption(dna.id);
  await expect(page.getByLabel('MAFFT 序列类型', { exact: true })).toHaveValue('');
  await expect(page.getByRole('button', { name: '运行多序列比对', exact: true })).toBeDisabled();
  const result = await run(page, request, dna, 'dna');
  expect(result.report.records[0].source_sequence).toContain('Tagct');
  await run(page, request, files.find(file => file.name === 'protein-ambiguity.fasta')!, 'protein');
  await expect(page.getByTestId('msa-actual-strategy')).toContainText('实际策略：FFT-NS-1');
});

test('row pagination and direct position jumps keep the rendered cell count bounded', async ({ page, request }) => {
  test.setTimeout(150_000);
  const sequence = 'MKTAYIAKQRQISFVKSHFSRQDILDLWQGQKVEGDKVTYTKEGIPNPNRLEVKLGGKKVTSLQEQGQGQVVEVKPANDKQKVLNQATKDAQAAK';
  const content = Array.from({ length: 25 }, (_, i) => `>synthetic_${i+1} pagination QA\n${sequence}\n`).join('');
  const { files } = await setup(page, request, [], { name: 'many-records.fasta', buffer: Buffer.from(content) });
  await run(page, request, files[0], 'protein');
  await expect(page.getByTestId('msa-row')).toHaveCount(10);
  await page.getByLabel('MSA 列窗口大小', { exact: true }).selectOption('80');
  await expect(page.getByTestId('msa-cell')).toHaveCount(800);
  await page.getByRole('button', { name: 'MSA 下一页序列', exact: true }).click();
  await expect(page.getByTestId('msa-row').first()).toHaveAttribute('data-record-index', '11');
  await page.getByLabel('MSA 定位序列', { exact: true }).selectOption('seq_000025');
  await page.getByLabel('MSA 原始序列位置', { exact: true }).fill(String(sequence.length));
  await page.getByRole('button', { name: '定位原始位置', exact: true }).click();
  await expect(page.getByTestId('msa-row')).toHaveCount(5);
  await expect(page.getByTestId('msa-selection')).toHaveAttribute('data-record-index', '25');
  await expect(page.getByTestId('msa-selection')).toHaveAttribute('data-alignment-column', String(sequence.length));
  await expect(page.getByTestId('msa-cell')).toHaveCount(5*(sequence.length-80));
});

test('MSA report read failure can be retried and project switch clears historical result', async ({ page, request }) => {
  test.setTimeout(150_000);
  const { files } = await setup(page, request, ['cytochrome-c-public.fasta']);
  const { task } = await run(page, request, files[0], 'protein');
  const artifact = task.results.find((result: { name: string }) => result.name === 'msa.json');
  await page.goto('/#sequence?taskId=00000000-0000-0000-0000-000000000000');
  await expect(page.getByRole('alert').filter({ hasText: '当前项目中找不到指定任务。可选择下方已有任务。' })).toBeVisible();
  await expect(page.getByTestId('msa-results')).toHaveCount(0);
  await page.goto(`/#sequence?taskId=${task.id}&fileId=${files[0].id}`);
  await expect(page.getByTestId('msa-results')).toHaveAttribute('data-task-id', task.id);
  const empty = await (await request.post('/api/projects', { data: { name: 'Empty MSA project' } })).json();
  await page.route(`**/api/results/${artifact.id}/raw`, route => route.abort());
  await page.reload();
  await expect(page.getByRole('button', { name: '重新读取 MSA 报告', exact: true })).toBeVisible();
  await expect(page.getByTestId('msa-browser')).toHaveCount(0);
  await page.unroute(`**/api/results/${artifact.id}/raw`);
  await page.getByRole('button', { name: '重新读取 MSA 报告', exact: true }).click();
  await expect(page.getByTestId('msa-results')).toHaveAttribute('data-task-id', task.id);
  await page.getByLabel('当前项目', { exact: true }).selectOption(empty.id);
  await expect(page).toHaveURL(/#sequence$/);
  await expect(page.getByTestId('msa-results')).toHaveCount(0);
  await page.reload();
  await expect(page.getByTestId('msa-results')).toHaveCount(0);
});
