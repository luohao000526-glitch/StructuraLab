import { test, expect } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import path from 'node:path';

// Independent integration review: source model numbers and atom serials are
// deliberately not suitable as Mol* frame/element indices.
for (const fixture of [
  { name: 'ter-altloc.pdb', model: '12', a: 11, b: 16, distance: 12 },
  { name: 'identity.cif', model: '1', a: 5, b: 6, distance: Math.hypot(.7, 1.2) },
  { name: 'label-names.cif', model: '1', a: 1, b: 2, distance: null },
]) {
  test(`distance uses exact source identities for ${fixture.name}`, async ({ page, request }) => {
    test.setTimeout(120000);
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    const project = await (await request.post('/api/projects', { data: { name: `Distance identity ${fixture.name}` } })).json();
    const response = await request.post('/api/files', { multipart: {
      project_id: project.id,
      file: { name: fixture.name, mimeType: 'text/plain', buffer: await readFile(path.resolve('../../tests/browser-fixtures', fixture.name)) },
    } });
    expect(response.status()).toBe(201);
    const file = await response.json();
    const submitted = await request.post('/api/tasks', { data: { tool_id: 'atom_distance', file_id: file.id,
      parameters: { model_id: fixture.model, atom_a_index: fixture.a, atom_b_index: fixture.b } } });
    expect(submitted.status()).toBe(202);
    const task = await submitted.json();
    await expect.poll(async () => (await (await request.get(`/api/tasks/${task.id}`)).json()).status).toBe('completed');
    await page.goto('/');
    await page.getByLabel('当前项目', { exact: true }).selectOption(project.id);
    await page.goto(`/#explorer?fileId=${file.id}&taskId=${task.id}`);
    const ready = page.getByTestId('distance-viewer-ready');
    await expect(ready).toHaveAttribute('data-ready', 'true', { timeout: 60000 });
    await expect(ready).toHaveAttribute('data-atom-count', '2');
    await expect(ready).toHaveAttribute('data-atom-a-index', String(fixture.a));
    await expect(ready).toHaveAttribute('data-atom-b-index', String(fixture.b));
    await expect(page.getByTestId('distance-viewer-host').locator('canvas')).toBeVisible();
    if (fixture.distance !== null) {
      expect(Number(await page.getByTestId('distance-value').getAttribute('data-distance'))).toBeCloseTo(fixture.distance, 12);
    }
    await expect(page.getByTestId('distance-result')).toContainText(`Model ${fixture.model}`);
    await page.getByRole('button', { name: '定位两个原子', exact: true }).click();
    await expect(ready).toHaveAttribute('data-ready', 'true');
    if (fixture.name === 'ter-altloc.pdb') await page.getByTestId('distance-result').screenshot({ path: '../../.runtime/distance-source-model.png', animations: 'disabled' });
    expect(errors).toEqual([]);
  });
}
