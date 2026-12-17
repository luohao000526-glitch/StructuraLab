// Verify the cover frontispiece and the editorial restyle on the running r6 release.
import { chromium } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import path from 'node:path';

// Archived checks write fixtures; never default to an existing installation.
const base = process.env.STRUCTURALAB_LEGACY_QA_URL || '';
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(base)) throw new Error('Use a dedicated disposable localhost test instance only.');
const out = path.resolve(import.meta.dirname, '../../../.runtime/legacy-visual');
await mkdir(out, { recursive: true });

const browser = await chromium.launch({ channel: 'msedge', headless: true, chromiumSandbox: true });
const report = { errors: [], cover: {}, overflow: {}, contrast: {} };

async function statContrast(page) {
  return page.evaluate(() => {
    const panel = document.querySelector('.stat-card');
    const label = panel.querySelector('.stat-label');
    function lum(v) {
      const ch = v.match(/[\d.]+/g).slice(0, 3).map(Number).map(x => {
        const c = x / 255;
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
  page.on('pageerror', e => report.errors.push('pageerror: ' + e.message));
  page.on('response', r => { if (r.status() >= 400) report.errors.push(`${r.status()} ${r.url()}`); });

  // Fresh profile: the cover must appear on a first launch.
  await page.goto(base + '/', { waitUntil: 'networkidle' });
  await page.waitForSelector('[data-testid="cover"]', { timeout: 15000 });
  await page.waitForTimeout(900);
  report.cover.visible = await page.getByTestId('cover').isVisible();
  report.cover.title = await page.locator('.cover-title').innerText();
  report.cover.facts = await page.locator('.cover-facts dd').allInnerTexts();
  report.cover.residueDots = await page.locator('.cover-residue').count();
  report.overflow.coverDesktop = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  await page.screenshot({ path: path.join(out, 'r6-cover-light.png') });

  // Drag rotates the plate and must NOT enter the workbench
  const plate = page.locator('.cover-plate');
  const box = await plate.boundingBox();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 + 140, box.y + box.height / 2 + 40, { steps: 8 });
  await page.mouse.up();
  await page.waitForTimeout(300);
  report.cover.stillOpenAfterDrag = await page.getByTestId('cover').isVisible();
  await page.screenshot({ path: path.join(out, 'r6-cover-rotated.png') });

  // Dark cover
  await page.emulateMedia({ colorScheme: 'dark' });
  await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; });
  await page.waitForTimeout(300);
  await page.screenshot({ path: path.join(out, 'r6-cover-dark.png') });
  await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; });

  // Enter via the button
  await page.getByTestId('cover-enter').click();
  await page.waitForSelector('[data-testid="cover"]', { state: 'detached', timeout: 5000 });
  report.cover.entered = true;
  report.cover.persisted = await page.evaluate(() => localStorage.getItem('structuralab.cover.seen'));
  await page.waitForTimeout(500);

  // Workbench in the editorial style
  await page.goto(base + '/#dashboard', { waitUntil: 'networkidle' });
  await page.waitForTimeout(900);
  report.cover.coverSuppressedOnReturn = (await page.getByTestId('cover').count()) === 0;
  report.contrast.light = await statContrast(page);
  report.overflow.dashboard = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  report.checks = {
    fontFamily: await page.locator('body').evaluate(e => getComputedStyle(e).fontFamily),
    headingP: await page.locator('.page-heading p').evaluate(e => getComputedStyle(e).fontSize),
    statLabel: await page.locator('.stat-label').first().evaluate(e => getComputedStyle(e).fontSize),
    statNumber: await page.locator('.stat-number').first().evaluate(e => getComputedStyle(e).fontVariantNumeric),
    uploadH: (await page.getByRole('button', { name: '上传自己的结构', exact: true }).boundingBox()).height,
    replayButton: await page.locator('.cover-replay').innerText(),
  };
  await page.screenshot({ path: path.join(out, 'r6-dashboard-light.png'), fullPage: true });

  await page.getByRole('button', { name: '切换深色主题', exact: true }).click();
  await page.waitForTimeout(500);
  report.contrast.dark = await statContrast(page);
  await page.screenshot({ path: path.join(out, 'r6-dashboard-dark.png'), fullPage: true });
  await page.getByRole('button', { name: '切换浅色主题', exact: true }).click();

  // Replay entry reopens the cover
  await page.locator('.cover-replay').click();
  await page.waitForSelector('[data-testid="cover"]', { timeout: 5000 });
  report.cover.replayWorks = true;
  await page.keyboard.press('Enter');
  await page.waitForSelector('[data-testid="cover"]', { state: 'detached', timeout: 5000 });
  report.cover.keyboardEnterWorks = true;

  // Mobile cover + dashboard
  await page.setViewportSize({ width: 390, height: 844 });
  await page.evaluate(() => localStorage.removeItem('structuralab.cover.seen'));
  await page.goto(base + '/', { waitUntil: 'networkidle' });
  await page.waitForSelector('[data-testid="cover"]', { timeout: 10000 });
  await page.waitForTimeout(600);
  report.overflow.coverMobile = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  await page.screenshot({ path: path.join(out, 'r6-cover-390.png'), fullPage: true });
  await page.getByTestId('cover-enter').click();
  await page.waitForSelector('[data-testid="cover"]', { state: 'detached', timeout: 5000 });
  await page.goto(base + '/#dashboard', { waitUntil: 'networkidle' });
  await page.waitForTimeout(700);
  report.overflow.dashboardMobile = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  await page.screenshot({ path: path.join(out, 'r6-dashboard-390.png'), fullPage: true });
} finally {
  await browser.close();
}
console.log(JSON.stringify(report, null, 2));
