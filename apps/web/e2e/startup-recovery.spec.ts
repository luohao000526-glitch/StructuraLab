import { expect, test } from "@playwright/test";

test("a transient startup health error retries that GET only and connects without a click", async ({page}) => {
  let checks = 0, projectReads = 0;
  const writes: string[] = [];
  page.on("request", req => {
    const url = new URL(req.url());
    if (url.pathname === "/api/projects" && req.method() === "GET") projectReads++;
    if (url.pathname.startsWith("/api/") && !["HEAD","GET"].includes(req.method())) writes.push(req.method()+" "+url.pathname);
  });
  await page.route("**/api/health", route => ++checks === 1
    ? route.fulfill({status:500, contentType:"text/plain",body:"brief proxy disconnect"})
    : route.continue());
  // The dashboard independently reads /health for its worker status. Use a page
  // which only performs shell hydration so this measures startup, not polling.
  await page.goto("/#files");
  await expect(page.getByText("本地服务已连接", {exact:true})).toBeVisible();
  expect(checks).toBe(2);
  expect(projectReads).toBe(1);
  expect(writes).toEqual([]);
  await expect(page.locator('.error-banner[role="alert"]')).toHaveCount(0);
});

test("a persistent startup gateway error stops after one retry; manual reconnect remains usable", async ({page}) => {
  let checks = 0;
  await page.route("**/api/health", route => {
    checks++;
    return route.fulfill({status:503,contentType:"text/plain",body:"temporarily unavailable"});
  });
  await page.goto("/#files");
  const retry = page.getByRole("button", {name:"重新连接",exact:true});
  await expect(retry).toBeVisible();
  expect(checks).toBe(2);
  await page.unroute("**/api/health");
  await retry.click();
  await expect(page.getByText("本地服务已连接",{exact:true})).toBeVisible();
});
