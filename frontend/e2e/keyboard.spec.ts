import { expect, type Locator, type Page, test } from "@playwright/test";
import { open } from "./mock.ts";

test.skip(({ isMobile }) => isMobile, "A phone has no keyboard to move the focus with");

/** Press Tab until the target has the focus. Fails if it cannot be reached. */
async function tabTo(page: Page, target: Locator, limit = 40): Promise<void> {
  await expect(target).toBeVisible();
  for (let presses = 0; presses < limit; presses += 1) {
    await page.keyboard.press("Tab");
    if (await target.evaluate((element) => element === document.activeElement)) return;
  }
  throw new Error(`The focus did not reach the target within ${limit} presses of Tab`);
}

test("a run can be opened and read without a mouse", async ({ page }) => {
  await open(page, "/");
  await tabTo(page, page.getByRole("main").getByRole("link", { name: "snack-shop-ts" }).first());
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { level: 1, name: "Run for snack-shop-ts" })).toBeVisible();
  await expect(page.getByRole("main")).toBeFocused();

  await open(page, "/runs/run_b2draftai");
  const details = page.locator("details").first();
  await tabTo(page, details.locator("summary"));
  await page.keyboard.press("Enter");
  await expect(details.getByRole("region", { name: "After, line 5" })).toBeVisible();

  const diff = page.getByRole("region", { name: "Changes in src/checkout.ts" });
  await page.setViewportSize({ width: 600, height: 800 });
  await tabTo(page, diff);
  await page.keyboard.press("ArrowRight");
  await expect.poll(() => diff.evaluate((element) => element.scrollLeft)).toBeGreaterThan(0);
});

test("the skip link leads past the menu", async ({ page }) => {
  await open(page, "/runs/run_b2draftai/pull-request");
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to the content" })).toBeFocused();
  await page.keyboard.press("Enter");
  await tabTo(page, page.getByRole("main").getByRole("link", { name: "Run for snack-shop-ts" }), 2);
});

test("Escape leaves the run going and gives the focus back", async ({ page }) => {
  await open(page, "/runs/run_g7running");
  const stop = page.getByRole("main").getByRole("button", { name: "Stop this run" });
  await tabTo(page, stop);
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog", { name: "Stop this run?" });
  // The safe answer has the focus first.
  await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(stop).toBeFocused();
  await expect(page.getByText("This page updates by itself.")).toBeVisible();
});

test("a run can be stopped without a mouse", async ({ page }) => {
  await open(page, "/runs/run_g7running");
  await tabTo(page, page.getByRole("main").getByRole("button", { name: "Stop this run" }));
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog").getByRole("button", { name: "Cancel" })).toBeFocused();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(page.getByText("The run was stopped before it had a result.")).toBeVisible();
});

test("the focus is always visible on the way through a run", async ({ page }) => {
  await open(page, "/runs/run_d4reportonly");
  await expect(page.getByRole("heading", { name: "Files not searched" })).toBeVisible();
  for (let presses = 0; presses < 20; presses += 1) {
    await page.keyboard.press("Tab");
    const focus = await page.evaluate(() => {
      const element = document.activeElement;
      if (!element || element === document.body) return null;
      const { outlineStyle, outlineWidth } = getComputedStyle(element);
      return { tag: element.outerHTML.slice(0, 80), outline: `${outlineStyle} ${outlineWidth}` };
    });
    // After the last element the focus goes back to the browser.
    if (focus === null) return;
    expect(focus.outline, focus.tag).toBe("solid 2px");
  }
});
