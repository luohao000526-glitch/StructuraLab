// Verify the science workspaces and the Mol* measurement frame on the running r5 release.
import { chromium } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import path from 'node:path';

// Archived checks write fixtures; never default to an existing installation.
const base = process.env.STRUCTURALAB_LEGACY_QA_URL || '';
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(base)) throw new Error('Use a dedicated disposable localhost test instance only.');
const out = path.resolve(import.meta.dirname, '../../../.runtime/legacy-visual');
await mkdir(out, { recursive: true });

const browser = await chromium.launch({ channel: 'msedge', headless: true, chromiumSandbox: true });
const report = { errors: [], overflow: {}, ready: {}, fallback: null };

try {
  const page = await browser.newPage({ viewport: { width: 1500, height: 1000 } });
  page.on('pageerror', e => report.errors.push('pageerror: ' + e.message));
  page.on('response', r => { if (r.status() >= 400) report.errors.push(`${r.status()} ${r.url()}`); });

  // Seed a project through the real API.
  const created = await page.request.post(base + '/api/projects', { data: { name: 'R5 视觉验收 · 1CRN' } });
  const project = await created.json();
  report.seededProject = project.id;

  await page.goto(base + '/#dashboard', { waitUntil: 'networkidle' });
  await page.getByLabel('当前项目', { exact: true }).selectOption(project.id);
  await page.waitForTimeout(800);
  report.ready.dashboard = await page.getByRole('heading', { name: '从第一份数据开始。' }).isVisible();

  // Structure explorer without a file: empty state styling
  await page.getByRole('navigation').getByRole('button', { name: '结构浏览器', exact: true }).click();
  await page.waitForTimeout(600);
  report.overflow.explorerEmpty = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  await page.screenshot({ path: path.join(out, 'r5-explorer-empty.png'), fullPage: true });

  // Tool center dark
  await page.getByRole('button', { name: '切换深色主题', exact: true }).click();
  await page.getByRole('navigation').getByRole('button', { name: '工具中心', exact: true }).click();
  await page.waitForTimeout(600);
  await page.screenshot({ path: path.join(out, 'r5-tools-dark.png'), fullPage: true });

  // Settings + dark
  await page.getByRole('navigation').getByRole('button', { name: '设置', exact: true }).click();
  await page.waitForTimeout(500);
  await page.screenshot({ path: path.join(out, 'r5-settings-dark.png'), fullPage: true });

  // Files workspace dark
  await page.getByRole('navigation').getByRole('button', { name: '项目文件', exact: true }).click();
  await page.waitForTimeout(600);
  report.overflow.filesDark = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  await page.screenshot({ path: path.join(out, 'r5-files-dark.png'), fullPage: true });

  // Reduced motion must disable the ambient drift and pulse
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto(base + '/#dashboard', { waitUntil: 'networkidle' });
  await page.waitForTimeout(500);
  report.ready.reducedMotionShell = await page.locator('.app-shell').evaluate(e => getComputedStyle(e, '::before').animationName);
  report.ready.reducedMotionPageHeading = await page.locator('.page-heading').evaluate(e => getComputedStyle(e).animationName);
} finally {
  await browser.close();
}
console.log(JSON.stringify(report, null, 2));
