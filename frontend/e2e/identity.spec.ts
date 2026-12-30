import { expect, type Page, test } from "@playwright/test";
import type { ArtifactIdentity, ReleaseDetail } from "../src/api/types.ts";
import { ADDRESSES, open, sidewaysScroll, visit } from "./mock.ts";

const RELEASE = ADDRESSES[2];
const OUTDATED = "/changes/rel_0000000000000000";
const WIDTHS = [1280, 320];

/** Answer as for GitHub, whose files are matched to a hash in our catalog. */
async function servePinned(page: Page): Promise<void> {
  await page.route(`**/api/releases/rel_*`, async (route) => {
    const response = await route.fetch();
    const body = (await response.json()) as ReleaseDetail;
    const pinned = (item: ArtifactIdentity) => ({ ...item, method: "catalog_hash", name: "github-rest-api" });
    const json = { ...body, from_identity: pinned(body.from_identity), to_identity: pinned(body.to_identity) };
    await route.fulfill({ response, json });
  });
}

for (const width of WIDTHS) {
  test(`the proof of both files can be read at ${width} pixels`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await open(page, RELEASE);
    const section = page.getByRole("region", { name: "The two files we compared" });
    await expect(section).toContainText("we did not check who published them");
    // The roles must survive the phone layout, or a screen reader hears loose words.
    const old = section.getByRole("row", { name: /^Old file/ });
    await expect(old.getByRole("rowheader")).toHaveText("Old file");
    await expect(old.getByRole("cell", { name: "Stated by the file, in info" })).toBeVisible();
    await expect(old.getByRole("cell", { name: "2026-01-15" })).toBeVisible();
    await expect(section.getByRole("row", { name: /^New file/ }).getByRole("cell", { name: "2026-10-01" })).toBeVisible();
    for (const hash of await section.locator("code").all()) {
      await expect(hash).toHaveText(/^[0-9a-f]{64}$/);
      const box = await hash.boundingBox();
      expect((box?.x ?? 0) + (box?.width ?? Infinity)).toBeLessThanOrEqual(width);
    }
    expect(await sidewaysScroll(page)).toBe(0);
  });

  test(`a match with our catalog is not called a statement of the file at ${width} pixels`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await servePinned(page);
    await open(page, RELEASE);
    const section = page.getByRole("region", { name: "The two files we compared" });
    await expect(section.getByRole("cell", { name: "SHA-256 matches our catalog" })).toHaveCount(2);
    await expect(section).toContainText("These files do not state their version");
    await expect(section).not.toContainText("Stated by the file");
    await expect(section).toContainText("We did not check who published them");
    expect(await sidewaysScroll(page)).toBe(0);
  });

  test(`a wrong file and an earlier release are explained at ${width} pixels`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await open(page, "/changes", "outdated");
    const failed = page.getByRole("row", { name: /^acmepay 4\.2\.0 to 5\.0\.1/ });
    await expect(failed).toContainText("Failed: file not identified");
    await expect(failed).toContainText("it states the version '5.0.0', not '5.0.1'");
    await expect(failed).toContainText("Nothing was compared and no release was saved.");
    const again = page.getByRole("region", { name: "To compare again" });
    await expect(again.getByRole("rowheader")).toHaveText("acmepay-api 2026-01-15 to 2026-10-01");
    await expect(again.getByRole("link")).toHaveCount(0);
    expect(await sidewaysScroll(page)).toBe(0);

    for (const address of [OUTDATED, "/runs/run_a1verified", "/runs/run_a1verified/pull-request"]) {
      await visit(page, address);
      const alert = page.getByRole("main").getByRole("alert");
      await expect(alert, address).toContainText("Compare the two versions again");
      await expect(alert.getByRole("button"), address).toHaveCount(0);
      expect(await sidewaysScroll(page), address).toBe(0);
    }
    await page.getByRole("link", { name: "Go to Changes to compare again" }).click();
    await expect(page.getByRole("button", { name: "Compare" })).toBeVisible();
  });
}
