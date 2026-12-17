import { defineConfig } from '@playwright/test';
if (process.env.STRUCTURALAB_E2E !== '1') throw new Error('Use scripts/verify_browser.py for isolated browser test data.');
export default defineConfig({
  testDir: './e2e', workers: 1, fullyParallel: false,
  timeout: 90_000, expect: { timeout: 15_000 },
  outputDir: '../../.runtime/browser-artifacts',
  reporter: [['list'], ['junit', { outputFile: '../../.runtime/browser-tests.xml' }]],
  use: { baseURL: 'http://localhost:3000', channel: 'msedge', headless: true,
    // Workspace regression cases simulate a returning user. First visit is covered separately.
    storageState: { cookies: [], origins: [{origin:"http://localhost:3000",localStorage:[{name:"structuralab.cover.seen",value:"1"}]}] },
    viewport: { width: 1500, height: 1000 }, screenshot: 'only-on-failure', trace: 'retain-on-failure' },
});
