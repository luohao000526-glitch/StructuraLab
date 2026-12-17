import { expect, test } from "@playwright/test";

test("research step, status and search intersect; empty reset restores tools and focus", async ({ page }) => {
  await page.goto("/#tools");
  const steps = page.getByRole("group", { name: "选择研究步骤" });
  await steps.getByRole("button", { name: /^准备与计算/ }).click();
  const cards = page.getByTestId("tool-card");
  await expect(cards).toHaveCount(3);
  await expect(cards.first()).toHaveAttribute("href", "#preparation");
  await expect(page.locator('[data-tool-id="preparation"]')).toHaveAttribute("data-tool-status", "available");
  await expect(page.getByRole("img", {name:"当前结果：已就绪 3，环境待就绪 0，规划中 0"})).toBeVisible();
  await page.screenshot({ path: "../../.runtime/ui-method-atlas-compute-desktop.png", animations: "disabled" });
  const input = page.getByRole("searchbox", { name: "搜索工具" });
  await input.fill("mafft");
  await expect(cards).toHaveCount(1);
  await expect(cards).toHaveAttribute("href", "#sequence");
  await page.getByRole("group", { name: "工具状态" }).getByRole("button", { name: "规划中" }).click();
  await expect(page.getByTestId("tool-empty")).toBeVisible();
  await page.getByRole("button", { name: "重置工具筛选" }).click();
  await expect(input).toBeFocused();
  await expect(input).toHaveValue("");
  await expect(page.locator('[data-tool-id="literature"]')).toBeVisible();
  await expect(steps.getByRole("button", { name: /^全部方法/ })).toHaveAttribute("aria-pressed", "true");
});

test("320px method index uses a labeled select and opens an existing workspace", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 844 });
  await page.goto("/#tools");
  await page.getByRole("combobox", { name: "研究步骤" }).selectOption("record");
  const cards = page.getByTestId("tool-card");
  await expect(cards).toHaveCount(2);
  await expect(page.locator('[data-tool-id="figures"]')).toHaveAttribute("data-tool-status","available");
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({ path: "../../.runtime/ui-method-atlas-record-320.png", fullPage: true, animations: "disabled" });
  await page.locator('[data-tool-id="figures"]').click();
  await expect(page).toHaveURL(/#figures$/);
});
