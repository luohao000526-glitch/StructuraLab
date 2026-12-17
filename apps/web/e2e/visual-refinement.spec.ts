import { test, expect, type Page } from '@playwright/test';

async function noHorizontalOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1);
}

async function dashboardReady(page: Page) {
  await expect(page.getByLabel('当前项目', { exact: true })).not.toHaveValue('');
  await expect(page.locator('.stat-number').first()).not.toContainText('—');
  await expect(page.getByRole('button', { name: '上传自己的结构', exact: true })).toBeEnabled();
  await expect(page.getByText('正在读取项目文件…', { exact: true })).toHaveCount(0);
}

async function panelTextContrast(page: Page) {
  return page.evaluate(() => {
    const panel = document.querySelector<HTMLElement>('.stat-card')!;
    const label = panel.querySelector<HTMLElement>('.stat-label')!;
    function luminance(value: string) {
      const channels = value.match(/[\d.]+/g)!.slice(0, 3).map(Number).map(v => {
        const c = v / 255;
        return c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4;
      });
      return channels[0] * .2126 + channels[1] * .7152 + channels[2] * .0722;
    }
    const foreground = luminance(getComputedStyle(label).color);
    const background = luminance(getComputedStyle(panel).backgroundColor);
    return (Math.max(foreground, background) + .05) / (Math.min(foreground, background) + .05);
  });
}

test('visual system keeps readable type and contrast in both themes', async ({ page, request }) => {
  const created = await request.post('/api/projects', { data: { name: '视觉验收 · 结构与序列工作台' } });
  expect(created.status()).toBe(201);
  const project = await created.json() as { id: string };
  await page.goto('/#dashboard');
  await page.getByLabel('当前项目', { exact: true }).selectOption(project.id);
  await expect(page.getByRole('heading', { name: '从第一份数据开始。', exact: true })).toBeVisible();
  await dashboardReady(page);
  await expect(page.locator('body')).toHaveCSS('font-family', /Microsoft YaHei UI/);
  await expect(page.locator('.page-heading p')).toHaveCSS('font-size', '13px');
  await expect(page.locator('.stat-label').first()).toHaveCSS('font-size', '12px');
  await expect(page.locator('.stat-number').first()).toHaveCSS('font-variant-numeric', 'tabular-nums');
  for (const theme of ['light', 'dark']) {
    if (theme === 'dark') await page.getByRole('button', { name: '切换深色主题', exact: true }).click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
    expect(await panelTextContrast(page)).toBeGreaterThanOrEqual(4.5);
    await noHorizontalOverflow(page);
    await page.screenshot({ path: `../../.runtime/ui-refined-desktop-${theme}.png`, fullPage: true, animations: 'disabled' });
  }
  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
});

test('mobile controls and descriptions remain readable at 320, 390 and 768 pixels', async ({ page }) => {
  await page.goto('/#dashboard');
  await expect(page.getByRole('heading', { name: '工作台概览', exact: true })).toBeVisible();
  for (const width of [320, 390, 768]) {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/#dashboard');
    await dashboardReady(page);
    await noHorizontalOverflow(page);
    const upload = page.getByRole('button', { name: '上传自己的结构', exact: true });
    const bounds = await upload.boundingBox();
    // DOMRect under the short entry transform can return 41.999992 for a 42 CSS-px target.
    expect(bounds!.height + 0.001).toBeGreaterThanOrEqual(width <= 600 ? 44 : 42);
    if (width <= 600) {
      await expect(page.locator('.page-heading p')).toHaveCSS('font-size', '13px');
      await expect(page.getByRole('button', { name: '打开全局搜索', exact: true })).toHaveCSS('min-height', '44px');
    }
    await page.screenshot({ path: `../../.runtime/ui-refined-dashboard-${width}.png`, fullPage: true, animations: 'disabled' });
    await page.getByRole('button', { name: '打开导航', exact: true }).click();
    await page.getByRole('navigation').getByRole('button', { name: '工具中心', exact: true }).click();
    await expect(page.getByLabel('搜索工具', { exact: true })).toBeVisible();
    await noHorizontalOverflow(page);
    if (width <= 600) await expect(page.getByLabel('搜索工具', { exact: true })).toHaveCSS('font-size', '16px');
    await page.screenshot({ path: `../../.runtime/ui-refined-tools-${width}.png`, fullPage: true, animations: 'disabled' });
  }
});

test('control feedback respects reduced motion and keeps keyboard focus visible', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.goto('/#dashboard');
  const step = page.getByTestId('research-step-files');
  const arrow = step.locator('.research-step-link>svg');
  await step.hover();
  await expect(arrow).not.toHaveCSS('transform', 'none');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await expect(arrow).toHaveCSS('transform', 'none');
  await expect(step).toHaveCSS('transition-duration', '0s');
  for (const mode of ['full', 'quiet', 'system']) {
    await page.getByRole('navigation').getByRole('button', { name: '设置', exact: true }).click();
    await page.getByRole('combobox', { name: '界面动效' }).selectOption(mode);
    await page.goto('/#dashboard');
    await step.hover();
    if (mode === 'full') await expect(arrow).not.toHaveCSS('transform', 'none');
    else await expect(arrow).toHaveCSS('transform', 'none');
  }
  await page.keyboard.press('Control+k');
  const dialog = page.getByRole('dialog', { name: '搜索与跳转', exact: true });
  await expect(dialog.getByRole('combobox', { name: '搜索模块、当前项目文件或项目' })).toBeFocused();
  await expect(dialog).toHaveCSS('animation-name', 'none');
  await expect(dialog.locator('.command-input')).not.toHaveCSS('box-shadow', 'none');
  await page.keyboard.press('Tab');
  await expect(dialog.getByLabel('搜索范围')).toBeFocused();
  await page.keyboard.press('Tab');
  const close = dialog.getByRole('button', { name: '关闭全局搜索', exact: true });
  await expect(close).toBeFocused();
  await expect(close).toHaveCSS('outline-style', 'solid');
  await expect(close).toHaveCSS('outline-width', '2px');
  await page.screenshot({ path: '../../.runtime/ui-refined-keyboard-reduced-motion.png', animations: 'disabled' });
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: '打开导航', exact: true }).click();
  await expect(page.locator('.sidebar')).toHaveCSS('transition-duration', '0s');
  await noHorizontalOverflow(page);
});
