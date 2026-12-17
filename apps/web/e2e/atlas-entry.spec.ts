import { test, expect } from "@playwright/test";
import { readFile } from "node:fs/promises";
import path from "node:path";

test("crambin reference inspection maps the real terminal residues and respects reduced motion", async ({ page }) => {
  await page.goto("/#dashboard");
  const plate = page.getByRole("figure", { name: /参考图：1CRN/ });
  const trace = plate.getByRole("button", { name: "主链轨迹" });
  const nodes = plate.getByRole("button", { name: "残基定位" });
  await expect(trace).toHaveAttribute("aria-pressed", "true");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await nodes.click();
  const slider = plate.getByRole("slider", { name: "参考图残基" });
  await expect(nodes).toHaveAttribute("aria-pressed", "true");
  await expect(slider).toHaveAttribute("aria-valuetext", "THR 1");
  const point = plate.getByTestId("atlas-selected-node");
  await expect(point).toHaveAttribute("data-residue", "1");
  await expect(plate.getByRole("button", { name: "上一个参考残基" })).toBeDisabled();
  await expect(plate.locator(".plate-sweep")).toHaveCSS("animation-name", "none");
  await slider.focus(); await page.keyboard.press("End");
  await expect(slider).toHaveAttribute("aria-valuetext", "ASN 46");
  await expect(point).toHaveAttribute("data-residue", "46");
  await expect(plate.getByRole("button", { name: "下一个参考残基" })).toBeDisabled();
  await plate.getByRole("button", { name: "上一个参考残基" }).click();
  await expect(slider).toHaveAttribute("aria-valuetext", "ALA 45");
  await trace.click();
  await expect(slider).toHaveCount(0);
  await expect(plate.locator("figcaption")).toContainText("1CRN");
  await page.evaluate(() => window.scrollTo({ top: 580, behavior: "instant" }));
  expect(await page.evaluate(() => scrollY)).toBeGreaterThan(100);
  await page.getByRole("navigation").getByRole("button", { name: "设置", exact: true }).click();
  const heading = page.getByRole("heading", { name: "设置", exact: true });
  await expect(heading).toBeFocused();
  await expect.poll(() => page.evaluate(() => scrollY)).toBe(0);
  const header = await page.locator(".topbar").boundingBox();
  expect((await heading.boundingBox())!.y).toBeGreaterThanOrEqual(header!.y + header!.height);
});

test("atlas entry reflects the selected project's inputs and stays inactive while loading", async ({ page, request }) => {
  const make = async (name: string) => {
    const response = await request.post("/api/projects", { data: { name } });
    expect(response.status()).toBe(201);
    return (await response.json()).id as string;
  };
  const empty = await make("Atlas / empty");
  const sequence = await make("Atlas / FASTA");
  const mixed = await make("Atlas / mixed");
  const upload = async (pid: string, name: string, buffer: Buffer) => {
    const response = await request.post("/api/files", { multipart: { project_id: pid, file: { name, mimeType: "text/plain", buffer } } });
    expect(response.status()).toBe(201);
  };
  for (const pid of [sequence, mixed]) await upload(pid, "atlas.fasta", Buffer.from(">atlas_synthetic\nACGTACGT\n"));
  await upload(mixed, "1CRN.pdb", await readFile(path.resolve("../../tests/fixtures/1CRN.pdb")));
  await page.goto("/#dashboard");
  const projects = page.getByLabel("当前项目", { exact: true });
  const entry = page.getByTestId("atlas-project-entry");
  await projects.selectOption(empty);
  await expect(entry).toHaveText("打开项目文件");
  await entry.click(); await expect(page).toHaveURL(/#files$/);
  await page.goto("/#dashboard");
  let resume!: () => void;
  const wait = new Promise<void>(resolve => { resume = resolve; });
  await page.route(`**/api/files?project_id=${sequence}`, async route => { await wait; await route.continue(); });
  await projects.selectOption(sequence);
  try {
    await expect(entry).toBeDisabled();
    await expect(entry).toHaveText("读取中…");
  } finally { resume(); }
  await expect(entry).toHaveText("查看项目序列");
  await entry.click(); await expect(page).toHaveURL(/#sequence$/);
  await page.goto("/#dashboard");
  await projects.selectOption(mixed);
  await expect(entry).toHaveText("浏览项目结构");
  await entry.click(); await expect(page).toHaveURL(/#explorer$/);
});
