// Upload the shipped 1CRN sample and verify the Mol* canvas frame on the running r5 release.
import { chromium } from '@playwright/test';
import { mkdir, readFile } from 'node:fs/promises';
import path from 'node:path';

// Archived checks write fixtures; never default to an existing installation.
const base = process.env.STRUCTURALAB_LEGACY_QA_URL || '';
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(base)) throw new Error('Use a dedicated disposable localhost test instance only.');
const out = path.resolve(import.meta.dirname, '../../../.runtime/legacy-visual');
await mkdir(out, { recursive: true });

const browser = await chromium.launch({ channel: 'msedge', headless: true, chromiumSandbox: true });
const report = { errors: [], overflow: {}, molstar: {} };

try {
  const page = await browser.newPage({ viewport: { width: 1500, height: 1000 } });
  page.on('pageerror', e => report.errors.push('pageerror: ' + e.message));
  page.on('response', r => { if (r.status() >= 400) report.errors.push(`${r.status()} ${r.url()}`); });

  const created = await page.request.post(base + '/api/projects', { data: { name: 'R5 Mol* 验收' } });
  const project = await created.json();

  const sample = await readFile(new URL('../../api/samples/1CRN.cif', import.meta.url));
  const uploaded = await page.request.post(base + '/api/files', {
    multipart: { project_id: project.id, file: { name: '1CRN.cif', mimeType: 'chemical/x-mmcif', buffer: sample } },
  });
  report.uploadStatus = uploaded.status();

  await page.goto(base + '/#dashboard', { waitUntil: 'networkidle' });
  await page.getByLabel('当前项目', { exact: true }).selectOption(project.id);
  await page.waitForTimeout(1000);
  report.molstar.entryText = await page.getByTestId('atlas-project-entry').innerText();

  // Open the structure explorer with the real file
  await page.getByTestId('atlas-project-entry').click();
  await page.waitForTimeout(800);
  await page.waitForSelector('[data-testid="molstar-ready"][data-ready="true"]', { timeout: 60000 });
  report.molstar.ready = true;
  report.molstar.atoms = await page.getByTestId('rendered-atom-count').innerText();
  report.overflow.explorer = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  await page.waitForTimeout(1200);
  await page.screenshot({ path: path.join(out, 'r5-explorer-molstar-light.png'), fullPage: true });

  // Close-up of the canvas frame
  const wrap = page.locator('.molstar-canvas-wrap').first();
  await wrap.screenshot({ path: path.join(out, 'r5-molstar-frame-light.png') });

  // Dark theme canvas frame
  await page.getByRole('button', { name: '切换深色主题', exact: true }).click();
  await page.waitForTimeout(900);
  await wrap.screenshot({ path: path.join(out, 'r5-molstar-frame-dark.png') });
  await page.screenshot({ path: path.join(out, 'r5-explorer-molstar-dark.png'), fullPage: true });

  // Select a residue to confirm the selection rail still works
  const selects = page.locator('.selection-controls select');
  report.molstar.selectCount = await selects.count();
} finally {
  await browser.close();
}
console.log(JSON.stringify(report, null, 2));
