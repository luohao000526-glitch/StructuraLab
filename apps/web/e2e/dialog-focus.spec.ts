import { test, expect, type APIRequestContext, type Page } from '@playwright/test';
import { pendingKey } from '../app/pending-operation';

async function project(request: APIRequestContext, label: string) {
  const response = await request.post('/api/projects', { data: { name: `Dialog keyboard QA ${label}` } }); expect(response.status()).toBe(201); return (await response.json()).id as string;
}
async function enter(page: Page, id: string) { await page.goto('/#files'); await page.getByLabel('当前项目', { exact: true }).selectOption(id); }
async function focusInside(page: Page) {
  await expect.poll(() => page.getByRole('dialog', { name: '从 PDB 导入', exact: true }).evaluate(dialog => {
    const active = document.activeElement; return !!active && dialog.contains(active) && !active.matches(':disabled');
  })).toBe(true);
}

test('fresh import dialogs receive valid initial focus and Escape releases the background across projects', async ({ page, request }) => {
  const first = await project(request, 'first project'); const second = await project(request, 'second project'); await enter(page, first);
  for (const id of [first, second, first]) {
    await page.getByLabel('当前项目', { exact: true }).selectOption(id);
    const trigger = page.getByRole('button', { name: '从 PDB 导入', exact: true }); await trigger.click();
    await expect(page.getByLabel('PDB ID', { exact: true })).toBeEditable(); await focusInside(page);
    await page.keyboard.press('Escape'); await expect(page.getByRole('dialog')).toHaveCount(0); await expect(trigger).toBeFocused();
    await expect(page.locator('.sidebar')).not.toHaveAttribute('inert', ''); await expect(page.locator('.main-shell')).not.toHaveAttribute('inert', '');
  }
});

test('restored disabled initial input falls back to an enabled control and Tab stays in the dialog', async ({ page, request }) => {
  const id = await project(request, 'restored input'); await enter(page, id);
  const key = pendingKey({ kind: 'pdb-import', projectId: id });
  const operation = { schema_version: 1, kind: 'pdb-import', created_at: new Date().toISOString(), payload: { project_id: id, pdb_id: '1CRN', request_id: crypto.randomUUID() } };
  await page.evaluate(({ key, operation }) => sessionStorage.setItem(key, JSON.stringify(operation)), { key, operation });
  let posts = 0; await page.route('**/api/files/import-pdb', async route => { posts++; await route.abort(); });
  await page.getByRole('button', { name: '从 PDB 导入', exact: true }).click();
  await expect(page.getByLabel('PDB ID', { exact: true })).toBeDisabled(); await focusInside(page);
  const close = page.getByRole('button', { name: '关闭从 PDB 导入', exact: true }); await expect(close).toBeFocused();
  await page.keyboard.press('Tab'); await expect(page.getByRole('button', { name: '重试本次导入', exact: true })).toBeFocused();
  await page.keyboard.press('Shift+Tab'); await expect(close).toBeFocused();
  await page.keyboard.press('Shift+Tab'); await expect(page.getByRole('button', { name: '放弃未确认请求并发起新操作', exact: true })).toBeFocused();
  await page.keyboard.press('Tab'); await expect(close).toBeFocused();
  await page.keyboard.press('Escape'); await expect(page.getByRole('dialog')).toHaveCount(0); expect(posts).toBe(0);
  expect(await page.evaluate(key => JSON.parse(sessionStorage.getItem(key)!), key)).toEqual(operation);
});

test('busy transitions move focus off disabled submit and keep stop waiting keyboard reachable', async ({ page, request }) => {
  const id = await project(request, 'busy stop'); await enter(page, id);
  let arrived!: () => void; let release!: () => void; let delivered!: () => void;
  const hit = new Promise<void>(resolve => { arrived = resolve; }); const hold = new Promise<void>(resolve => { release = resolve; }); const done = new Promise<void>(resolve => { delivered = resolve; });
  await page.route('**/api/files/import-pdb', async route => { arrived(); await hold; await route.fulfill({ status: 504, body: 'Controlled delayed import response' }).catch(() => undefined); delivered(); });
  await page.getByRole('button', { name: '从 PDB 导入', exact: true }).click(); await page.getByLabel('PDB ID', { exact: true }).fill('1CRN');
  await page.getByRole('button', { name: '导入到当前项目', exact: true }).focus(); await page.keyboard.press('Enter'); await hit;
  const stop = page.getByRole('button', { name: '停止等待', exact: true }); await expect(stop).toBeFocused(); await focusInside(page);
  await page.keyboard.press('Escape'); await expect(page.getByRole('dialog')).toBeVisible(); await expect(stop).toBeFocused();
  await page.keyboard.press('Tab'); await expect(stop).toBeFocused(); await page.keyboard.press('Shift+Tab'); await expect(stop).toBeFocused();
  await page.keyboard.press('Enter'); await expect(page.getByRole('dialog').getByRole('alert')).toContainText('等待已停止');
  release(); await done; await focusInside(page); await page.keyboard.press('Escape'); await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '从 PDB 导入', exact: true })).toBeFocused();
  const key = pendingKey({ kind: 'pdb-import', projectId: id }); expect(await page.evaluate(key => sessionStorage.getItem(key), key)).not.toBeNull();
});
