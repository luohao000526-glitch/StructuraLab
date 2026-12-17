// Visual verification against the running r5 release. Read-only: no project or file mutation.
import { chromium } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import path from 'node:path';

// Archived checks write fixtures; never default to an existing installation.
const base = process.env.STRUCTURALAB_LEGACY_QA_URL || '';
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(base)) throw new Error('Use a dedicated disposable localhost test instance only.');
const out = path.resolve(import.meta.dirname, '../../../.runtime/legacy-visual');
await mkdir(out, { recursive: true });

const browser = await chromium.launch({ channel: 'msedge', headless: true, chromiumSandbox: true });
const report = { errors: [], overflow: {}, contrast: {}, checks: {} };

async function luminance(value) {
  const channels = value.match(/[\d.]+/g).slice(0, 3).map(Number).map(v => {
    const c = v / 255;
    return c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4;
  });
  return channels[0] * .2126 + channels[1] * .7152 + channels[2] * .0722;
}
async function statContrast(page) {
  return page.evaluate(() => {
    const panel = document.querySelector('.stat-card');
    const label = panel.querySelector('.stat-label');
    function lum(value) {
      const ch = value.match(/[\d.]+/g).slice(0, 3).map(Number).map(v => {
        const c = v / 255;
        return c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4;
      });
      return ch[0] * .2126 + ch[1] * .7152 + ch[2] * .0722;
    }
    const f = lum(getComputedStyle(label).color);
    const b = lum(getComputedStyle(panel).backgroundColor);
    return (Math.max(f, b) + .05) / (Math.min(f, b) + .05);
  });
}

try {
  const page = await browser.newPage({ viewport: { width: 1500, height: 1000 } });
  page.on('pageerror', e => report.errors.push(e.message));
  page.on('response', r => { if (r.status() >= 400) report.errors.push(`${r.status()} ${r.url()}`); });

  await page.goto(base + '/#dashboard', { waitUntil: 'networkidle' });
  await page.waitForTimeout(1200);

  report.checks.build = await page.locator('.version').innerText();
  report.checks.fontFamily = await page.locator('body').evaluate(e => getComputedStyle(e).fontFamily);
  report.checks.headingP = await page.locator('.page-heading p').evaluate(e => getComputedStyle(e).fontSize);
  report.checks.statLabel = await page.locator('.stat-label').first().evaluate(e => getComputedStyle(e).fontSize);
  report.checks.statNumber = await page.locator('.stat-number').first().evaluate(e => getComputedStyle(e).fontVariantNumeric);
  report.checks.uploadHeight = (await page.getByRole('button', { name: '上传自己的结构', exact: true }).boundingBox()).height;
  report.overflow.desktop = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  report.contrast.light = await statContrast(page);
  await page.screenshot({ path: path.join(out, 'r5-dashboard-light.png'), fullPage: true });

  // Dark theme
  await page.getByRole('button', { name: '切换深色主题', exact: true }).click();
  await page.waitForTimeout(500);
  report.contrast.dark = await statContrast(page);
  await page.screenshot({ path: path.join(out, 'r5-dashboard-dark.png'), fullPage: true });

  // Hero close-up in dark
  await page.locator('.atlas-opening').screenshot({ path: path.join(out, 'r5-hero-dark.png') });
  await page.getByRole('button', { name: '切换浅色主题', exact: true }).click();
  await page.waitForTimeout(400);
  await page.locator('.atlas-opening').screenshot({ path: path.join(out, 'r5-hero-light.png') });

  // Nodes mode
  await page.getByRole('button', { name: '残基定位', exact: true }).click();
  await page.waitForTimeout(400);
  await page.locator('.atlas-plate').screenshot({ path: path.join(out, 'r5-plate-nodes.png') });
  await page.getByRole('button', { name: '主链轨迹', exact: true }).click();

  // Tools atlas
  await page.getByRole('navigation').getByRole('button', { name: '工具中心', exact: true }).click();
  await page.waitForTimeout(600);
  await page.screenshot({ path: path.join(out, 'r5-tools-light.png'), fullPage: true });

  // Command palette
  await page.keyboard.press('Control+k');
  await page.waitForTimeout(500);
  await page.screenshot({ path: path.join(out, 'r5-command.png') });
  await page.keyboard.press('Escape');

  // Mobile
  for (const width of [390, 768]) {
    await page.setViewportSize({ width, height: 844 });
    await page.goto(base + '/#dashboard', { waitUntil: 'networkidle' });
    await page.waitForTimeout(700);
    report.overflow[`w${width}`] = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    await page.screenshot({ path: path.join(out, `r5-dashboard-${width}.png`), fullPage: true });
  }
} finally {
  await browser.close();
}
console.log(JSON.stringify(report, null, 2));
