import { expect, test } from "@playwright/test";
import { ADDRESSES, open, sidewaysScroll } from "./mock.ts";

test.skip(({ isMobile }) => !isMobile, "About the phone layout");

for (const width of [390, 320]) {
  test(`every screen fits a phone ${width} pixels wide`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    for (const address of ADDRESSES) {
      await open(page, address);
      expect(await sidewaysScroll(page), address).toBe(0);
    }
  });
}

// Linux and some phones use wider letters than Windows.
test("every screen fits a narrow phone with a wide font", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 800 });
  for (const address of ADDRESSES) {
    await open(page, address);
    await page.evaluate(() => document.documentElement.style.setProperty("--font", "Verdana, 'DejaVu Sans'"));
    expect(await sidewaysScroll(page), address).toBe(0);
  }
});

test("tables become lists that name each value", async ({ page }) => {
  await open(page, "/runs/run_e5rejected");
  const row = page.getByRole("row", { name: /New code matches the new API/ });
  await expect(row).toContainText("POST /payment-links has no request field expiresAt");
  const names = await row
    .getByRole("cell")
    .evaluateAll((cells) => cells.map((cell) => getComputedStyle(cell, "::before").content));
  expect(names).toEqual(['"Result"', '"What it found"']);
});

test("buttons are large enough for a finger", async ({ page }) => {
  await open(page, "/runs/run_g7running");
  const box = await page.getByRole("button", { name: "Stop this run" }).boundingBox();
  expect(box?.height).toBeGreaterThanOrEqual(44);
});
