import { test, expect, type APIRequestContext } from '@playwright/test';

async function project(request: APIRequestContext, name: string) {
  const response = await request.post('/api/projects', { data: { name } });
  expect(response.status()).toBe(201);
  return await response.json() as { id: string; name: string };
}

async function sequenceFile(request: APIRequestContext, projectId: string, name: string) {
  const response = await request.post('/api/files', { multipart: {
    project_id: projectId, source_type: 'unknown',
    file: { name, mimeType: 'text/plain', buffer: Buffer.from('>synthetic_ui_navigation\nACDEFGHIKLMNPQRSTVWY\n') },
  } });
  expect(response.status()).toBe(201);
  return await response.json() as { id: string; name: string };
}

test('command search traps/restores focus, supports keyboard selection and respects IME composition', async ({ page }) => {
  await page.goto('/#dashboard');
  await expect(page.getByText('本地服务已连接')).toBeVisible();
  const trigger = page.getByRole('button', { name: '打开全局搜索', exact: true });
  await trigger.click();
  const dialog = page.getByRole('dialog', { name: '搜索与跳转', exact: true });
  const input = dialog.getByRole('combobox', { name: '搜索模块、当前项目文件或项目' });
  await expect(input).toBeFocused();
  await page.keyboard.press('Tab');
  const scope = dialog.getByRole('combobox', { name: '搜索范围' });
  await expect(scope).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(dialog.getByRole('button', { name: '关闭全局搜索' })).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(scope).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(input).toBeFocused();
  const originalOption = await input.getAttribute('aria-activedescendant');
  await page.keyboard.press('ArrowDown');
  await expect(input).not.toHaveAttribute('aria-activedescendant', originalOption!);
  await page.keyboard.press('ArrowUp');
  await expect(input).toHaveAttribute('aria-activedescendant', originalOption!);
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(trigger).toBeFocused();
  await page.keyboard.press('Control+k');
  await expect(input).toBeFocused();
  await input.fill('Structure Explorer');
  await expect(dialog.getByRole('listbox').getByRole('option')).toHaveCount(1);
  await input.dispatchEvent('compositionstart', { data: '结' });
  await page.keyboard.press('Enter');
  await expect(dialog).toBeVisible();
  await expect(page).toHaveURL(/#dashboard$/);
  await input.dispatchEvent('compositionend', { data: '结构' });
  await page.keyboard.press('Enter');
  await expect(dialog).toHaveCount(0);
  await expect(page).toHaveURL(/#explorer$/);
  await expect(page.getByRole('heading', { name: '结构浏览器', exact: true })).toBeVisible();
});

test('command file results and project switching preserve exact routes and isolate project files', async ({ page, request }) => {
  const first = await project(request, '快捷搜索 Alpha 项目');
  const second = await project(request, '快捷搜索 Beta 项目');
  const alpha = await sequenceFile(request, first.id, 'command-alpha.fasta');
  await sequenceFile(request, second.id, 'command-beta.fasta');
  await page.goto('/#files');
  await page.getByLabel('当前项目', { exact: true }).selectOption(first.id);
  await expect(page.getByTestId('file-list').locator('tbody tr')).toHaveCount(1);
  await page.getByLabel('搜索项目文件').fill('no-match');
  await page.keyboard.press('Control+k');
  const dialog = page.getByTestId('command-palette');
  const input = dialog.getByRole('combobox', { name: '搜索模块、当前项目文件或项目' });
  await input.fill('command-alpha');
  await expect(dialog.getByTestId('command-result')).toHaveCount(1);
  const scope = dialog.getByRole('combobox', { name: '搜索范围' });
  await scope.selectOption('module');
  await expect(dialog.getByTestId('command-result')).toHaveCount(0);
  await scope.selectOption('file');
  await expect(dialog.getByTestId('command-result')).toHaveCount(1);
  await expect(input).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(new RegExp(`#files\\?fileId=${alpha.id}$`));
  await expect(page.getByLabel('文件详情', { exact: true })).toContainText('command-alpha.fasta');
  await expect(page.getByLabel('搜索项目文件')).toHaveValue('');
  await page.getByRole('button', { name: '打开全局搜索' }).click();
  await input.fill('快捷搜索 Beta 项目');
  await dialog.locator('[data-command-kind="project"]').click();
  await expect(page.getByLabel('当前项目', { exact: true })).toHaveValue(second.id);
  await expect(page).toHaveURL(/#files$/);
  await expect(page.getByLabel('文件详情', { exact: true })).toHaveCount(0);
  await page.keyboard.press('Control+k');
  await input.fill('command-alpha');
  await expect(dialog.getByTestId('command-result')).toHaveCount(0);
  await expect(dialog.getByText('没有找到匹配项')).toBeVisible();
  await input.fill('command-beta');
  await expect(dialog.getByTestId('command-result')).toHaveCount(1);
  await page.keyboard.press('Escape');
  await page.getByLabel('搜索项目文件').fill('no-match');
  await page.getByRole('navigation').getByRole('button', { name: '工作台概览', exact: true }).click();
  await expect(page.getByTestId('file-list')).toContainText('command-beta.fasta');
});

test('tool search combines method and actual runtime filters, with honest planned and empty states', async ({ page }) => {
  await page.route('**/api/capabilities', async route => {
    const response = await route.fetch();
    const capabilities = await response.json();
    await route.fulfill({ response, json: capabilities.map((item: { id: string; status: string }) => item.id === 'msa' ? { ...item, status: 'planned', available: false } : item) });
  });
  await page.goto('/#tools');
  const sequence = page.locator('[data-tool-id="sequence"]');
  await expect(sequence).toHaveAttribute('data-tool-status', 'limited');
  await expect(sequence).toContainText('基础可用 · MAFFT 待就绪');
  await page.getByLabel('搜索工具').fill('MAFFT');
  await expect(page.getByTestId('tool-card')).toHaveCount(1);
  await page.locator('.tool-filters').getByRole('button', { name: /^已就绪/ }).click();
  await expect(page.getByTestId('tool-empty')).toBeVisible();
  await page.getByRole('button', { name: '重置工具筛选', exact: true }).click();
  await page.locator('.tool-filters').getByRole('button', { name: /^规划中/ }).click();
  await expect(page.getByTestId('tool-card')).toHaveCount(2);
  await expect(page.locator('[data-tool-id="analysis"]')).toHaveAttribute('data-tool-status', 'planned');
  await page.locator('[data-tool-id="literature"]').click();
  await expect(page.getByRole('heading', { name: '文献研究将在后续阶段接入' })).toBeVisible();
});

test('research steps navigate real workspaces and narrow layouts respect reduced motion', async ({ page, request }) => {
  const empty = await project(request, '界面窄屏与流程 QA');
  await page.goto('/#dashboard');
  await page.getByLabel('当前项目', { exact: true }).selectOption(empty.id);
  await expect(page.getByRole('heading', { name: '从第一份数据开始。' })).toBeVisible();
  for (const [step, route] of [['files', 'files'], ['explorer', 'explorer'], ['preparation', 'preparation'], ['alignment', 'alignment'], ['figures', 'figures']]) {
    await page.getByTestId(`research-step-${step}`).click();
    await expect(page).toHaveURL(new RegExp(`#${route}$`));
    await page.getByRole('navigation').getByRole('button', { name: '工作台概览', exact: true }).click();
  }
  await page.screenshot({ path: '../../.runtime/ui-dashboard-light.png', fullPage: true, animations: 'disabled' });
  await page.getByRole('button', { name: '切换深色主题', exact: true }).click();
  await page.screenshot({ path: '../../.runtime/ui-dashboard-dark.png', fullPage: true, animations: 'disabled' });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  for (const width of [768, 390]) {
    await page.setViewportSize({ width, height: 844 });
    await page.getByRole('button', { name: '打开全局搜索' }).click();
    await expect(page.getByTestId('command-palette')).toHaveCSS('animation-name', 'none');
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    expect(overflow).toBeLessThanOrEqual(1);
    await page.screenshot({ path: `../../.runtime/ui-search-${width}.png`, fullPage: true, animations: 'disabled' });
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: '打开导航', exact: true }).click();
    await expect(page.locator('.sidebar')).toHaveCSS('transition-duration', '0s');
    await page.getByRole('navigation').getByRole('button', { name: '工具中心', exact: true }).click();
    await expect(page.getByLabel('搜索工具')).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1);
    await page.screenshot({ path: `../../.runtime/ui-tools-${width}.png`, fullPage: true, animations: 'disabled' });
  }
});
