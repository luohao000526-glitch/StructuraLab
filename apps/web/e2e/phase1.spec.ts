import { test, expect } from '@playwright/test';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
const pdb = 'HEADER    SYNTHETIC UPLOAD UI TEST\nATOM      1  CA  ALA A   1      10.000  11.000  12.000  1.00 20.00           C  \nEND\n';
const cif = 'data_synthetic\nloop_\n_atom_site.Cartn_x\n_atom_site.Cartn_y\n_atom_site.Cartn_z\n10.0 11.0 12.0\n#\n';
const fasta = '>synthetic_ui_fixture <script>alert(1)</script>\nACDEFGHIKLMNPQRSTVWY\n';

test('theme persistence and honest module navigation', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByText('本地服务已连接')).toBeVisible();
  await page.getByRole('button', { name: '切换深色主题', exact: true }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  for (const title of ['结构分析', '文献研究']) {
    await page.getByRole('navigation').getByRole('button', { name: `${title} 后续开发`, exact: true }).click();
    await expect(page.getByRole('heading', { name: `${title}将在后续阶段接入`, exact: true })).toBeVisible();
    await expect(page.getByText('此页面展示模块规划；当前版本尚未执行该模块的科学计算。')).toBeVisible();
  }
  await page.getByRole('navigation').getByRole('button', { name: '工具中心', exact: true }).click();
  await expect.poll(() => page.locator('.tool-card.enabled').count()).toBeGreaterThan(1);
  await page.getByRole('navigation').getByRole('button', { name: '设置', exact: true }).click();
  await expect(page.getByRole('heading', { name: '本地存储', exact: true })).toBeVisible();
  await page.getByRole('navigation').getByRole('button', { name: '工作台概览', exact: true }).click();
  await page.screenshot({ path: '../../.runtime/dashboard-dark.png', fullPage: true, animations: 'disabled' });
});

test('project separation and narrow-screen navigation', async ({ page, request }) => {
  const p = await request.post('/api/projects', { data: { name: '空项目 QA' } });
  expect(p.status()).toBe(201);
  const project = await p.json();
  await page.goto('/#files');
  await page.getByLabel('当前项目', { exact: true }).selectOption(project.id);
  await expect(page.getByText('为研究添加第一份数据')).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: '打开导航', exact: true }).click();
  await page.getByRole('navigation').getByRole('button', { name: '工作台概览', exact: true }).click();
  await expect(page.getByRole('heading', { name: '工作台概览', exact: true })).toBeVisible();
  await expect.poll(async () => { const box = await page.locator('.sidebar').boundingBox(); return box ? box.x + box.width : 0; }).toBeLessThanOrEqual(0);
  const width = await page.evaluate(() => ({ content: document.documentElement.scrollWidth, viewport: innerWidth }));
  expect(width.content).toBeLessThanOrEqual(width.viewport + 1);
  await page.screenshot({ path: '../../.runtime/mobile.png', fullPage: true, animations: 'disabled' });
});

test('API disconnection is visible and reconnect works', async ({ page }) => {
  await page.route('**/api/**', route => route.abort());
  await page.goto('/');
  await expect(page.locator('.error-banner[role="alert"]')).toContainText('本地服务连接异常');
  await page.unroute('**/api/**');
  await page.getByRole('button', { name: '重新连接', exact: true }).click();
  await expect(page.getByText('本地服务已连接')).toBeVisible();
  await expect(page.locator('.error-banner[role="alert"]')).toHaveCount(0);
});

test('create/edit project, upload3 formats, download, versions and rejection', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/');
  await expect(page.getByText('本地服务已连接')).toBeVisible();
  await page.getByRole('button', { name: '新建项目', exact: true }).click();
  await page.getByLabel('项目名称', { exact: true }).fill('浏览器文件流程 QA');
  await page.getByLabel('项目说明').fill('仅测试格式和文件管理，无科学分析');
  await page.getByRole('button', { name: '保存项目', exact: true }).click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.getByRole('heading', { name: '浏览器文件流程 QA', exact: true })).toBeVisible();
  await page.getByRole('button', { name: '编辑', exact: true }).click();
  await page.getByLabel('项目名称', { exact: true }).fill('浏览器文件流程 QA edited');
  await page.getByRole('button', { name: '保存项目', exact: true }).click();
  await expect(page.getByRole('heading', { name: '浏览器文件流程 QA edited', exact: true })).toBeVisible();
  await page.getByTestId('upload-input').setInputFiles([
    { name: 'ui.pdb', mimeType: 'text/plain', buffer: Buffer.from(pdb) },
    { name: 'ui.cif', mimeType: 'text/plain', buffer: Buffer.from(cif) },
    { name: 'ui.fasta', mimeType: 'text/plain', buffer: Buffer.from(fasta) },
  ]);
  await expect(page.locator('.upload-result.done')).toHaveCount(3);
  await expect(page.getByTestId('file-list').locator('tbody tr')).toHaveCount(3);
  await expect(page.getByLabel('原始文件文本预览')).toContainText('<script>alert(1)</script>');
  const pending = page.waitForEvent('download');
  await page.getByRole('link', { name: '下载原始文件', exact: true }).click();
  const result = await pending;
  const path = await result.path();
  expect(path).toBeTruthy();
  expect((await readFile(path!)).toString()).toBe(fasta);
  await expect(page.locator('.hash-block code')).toHaveText(createHash('sha256').update(fasta).digest('hex'));
  await page.getByTestId('upload-input').setInputFiles({ name: 'ui.pdb', mimeType: 'text/plain', buffer: Buffer.from(pdb.replace('10.000', '10.001')) });
  await expect(page.locator('.version-tag')).toHaveText('版本 2');
  await expect(page.getByTestId('file-list').locator('tbody tr')).toHaveCount(4);
  await page.screenshot({ path: '../../.runtime/file-details-light.png', fullPage: true, animations: 'disabled' });
  await page.getByTestId('upload-input').setInputFiles({ name: 'bad.pdb', mimeType: 'text/plain', buffer: Buffer.from('not a coordinate file') });
  await expect(page.locator('.upload-result.error')).toContainText('ATOM');
  await expect(page.getByTestId('file-list').locator('tbody tr')).toHaveCount(4);
  await page.getByLabel('搜索项目文件').fill('ui.fasta');
  await expect(page.getByTestId('file-list').locator('tbody tr')).toHaveCount(1);
  await page.getByLabel('搜索项目文件').fill('');
  await page.getByRole('button', { name: 'mmCIF', exact: true }).click();
  await expect(page.getByTestId('file-list').locator('tbody tr')).toHaveCount(1);
  await page.getByRole('button', { name: '全部', exact: true }).click();
  await page.reload();
  await expect(page.getByTestId('file-list').locator('tbody tr')).toHaveCount(4);
  await page.screenshot({ path: '../../.runtime/files-light.png', fullPage: true, animations: 'disabled' });
  expect(errors).toEqual([]);
});
