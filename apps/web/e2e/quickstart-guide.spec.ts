import { test, expect } from "@playwright/test";
import { readFile } from "node:fs/promises";
import path from "node:path";

test("first import, sequence and residue guides act on the selected project's files", async ({ page, request }) => {
  const project = await request.post("/api/projects", { data: { name: "工作台使用指南" } });
  expect(project.status()).toBe(201);
  const { id } = await project.json();
  await page.goto("/#dashboard");
  await page.getByLabel("当前项目", { exact: true }).selectOption(id);
  const guide = page.locator("details.quickstart-guide");
  const summary = guide.locator("summary");
  await expect(guide).not.toHaveAttribute("open");
  await summary.press("Enter");
  await expect(guide).toContainText("1CRN");
  await guide.getByRole("button", { name: "输入 PDB 编号" }).click();
  const pdbId = page.getByLabel("PDB ID");
  await expect(pdbId).toBeEditable();
  await expect.poll(() => page.getByRole("dialog").evaluate(dialog => dialog.contains(document.activeElement))).toBe(true);
  if (!(await pdbId.evaluate(input => input === document.activeElement))) await page.keyboard.press("Tab");
  await expect(pdbId).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(guide.getByRole("button", { name: "输入 PDB 编号" })).toBeFocused();
  const chooser = page.waitForEvent("filechooser");
  await guide.getByRole("button", { name: "选择要导入的文件" }).click();
  await (await chooser).setFiles({ name: "guide.fasta", mimeType: "text/plain", buffer: Buffer.from(">guide\nACGT\n") });
  await expect(page.getByLabel("文件详情", { exact: true })).toContainText("guide.fasta");
  await expect(guide).not.toHaveAttribute("open");
  await summary.click();
  await guide.getByRole("button", { name: "查看这份序列" }).click();
  await expect(page.getByLabel("序列文件").locator("option:checked")).toContainText("guide.fasta");
  await page.getByRole("navigation").getByRole("button", { name: "结构浏览器", exact: true }).click();
  await page.getByRole("button", { name: "查看项目中的 FASTA 序列" }).click();
  await expect(page.getByLabel("序列文件").locator("option:checked")).toContainText("guide.fasta");

  const upload = await request.post("/api/files", { multipart: { project_id: id, file: {
    name: "guide.pdb", mimeType: "text/plain", buffer: await readFile(path.resolve("../../tests/fixtures/1CRN.pdb")),
  } } });
  expect(upload.status()).toBe(201);
  const structure = await upload.json();
  await page.goto("/#dashboard");
  await page.reload();
  await summary.click();
  await expect(guide).toContainText("guide.pdb");
  await guide.getByRole("button", { name: "浏览这份结构" }).click();
  await expect(page.getByLabel("结构文件", { exact: true })).toHaveValue(structure.id);
  await expect(page.getByTestId("molstar-ready")).toHaveAttribute("data-ready", "true", { timeout: 60000 });
  await summary.click();
  await guide.getByRole("button", { name: "定位当前范围的首个残基" }).click();
  await expect(page.getByLabel("残基选择")).toBeFocused();
  await expect(page.getByTestId("selection-summary")).toContainText("THR");
  await expect(page.getByTestId("selected-atom-count")).toHaveText("7");
});
