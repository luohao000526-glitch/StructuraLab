import { expect, test } from '@playwright/test';

test('workspace connects and theme changes when preference storage is unavailable', async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(window, 'localStorage', {
    configurable: true, get() { throw new DOMException('Preferences blocked', 'SecurityError'); },
  }));
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('/#settings');
  await expect(page.getByText('本地 API 已连接', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '深色主题', exact: true }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  expect(errors).toEqual([]);
});
