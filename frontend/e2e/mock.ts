import { expect, type Page } from "@playwright/test";

export type Scenario = "default" | "empty" | "stopped" | "error";

/** Start with fresh mock state, then open an address and wait until its data is there. */
export async function open(page: Page, address: string, scenario: Scenario = "default"): Promise<void> {
  // The request context shares its cookies with the page. The cookie names the state on the mock server.
  await page.request.get(`/__mock/${scenario}`, { maxRedirects: 0 });
  await visit(page, address);
}

/** Open an address in the current mock state. */
export async function visit(page: Page, address: string): Promise<void> {
  await page.goto(address);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.locator(".loading")).toHaveCount(0);
}

/** Every screen, with each kind of run result. */
export const ADDRESSES = [
  "/",
  "/changes",
  "/changes/rel_e69584b03bb9f04c",
  "/changes/rel_e69584b03bb9f04c/chg_01c7d867b07a962a",
  "/repos",
  "/runs/run_a1verified",
  "/runs/run_b2draftai",
  "/runs/run_c3patchonly",
  "/runs/run_d4reportonly",
  "/runs/run_e5rejected",
  "/runs/run_f6toolerror",
  "/runs/run_g7running",
  "/runs/run_b2draftai/pull-request",
  "/runs/run_e5rejected/pull-request",
  "/benchmark",
] as const;

/** How far the page can be moved sideways, in pixels. Must be 0. */
export function sidewaysScroll(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
}
