import { expect, test } from "@playwright/test";
import { open } from "./mock.ts";

test("from a waiting change to the pull request that would be sent", async ({ page }) => {
  // The page asks for news each second. Moving its clock makes the run finish without waiting for real.
  await page.clock.install();
  await open(page, "/");

  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Changes" }).click();
  await page.getByRole("main").getByRole("link", { name: /acmepay-api/ }).first().click();
  await page.getByRole("link", { name: "source is now payment_method when creating a payment" }).click();
  await page.getByRole("button", { name: "Reject" }).click();
  await expect(page.getByRole("button", { name: "Reject" })).toHaveCount(0);
  await page.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByRole("button", { name: "Approve" })).toHaveCount(0);

  await page.getByRole("navigation", { name: "Parent pages" }).getByRole("link", { name: /acmepay-api/ }).click();
  await page.getByRole("combobox", { name: "Repository" }).selectOption({ label: "snack-shop-ts" });
  await page.getByRole("button", { name: "Start run" }).click();

  await expect(page.getByRole("heading", { level: 1, name: "Run for snack-shop-ts" })).toBeVisible();
  await expect(page.getByText("This page updates by itself.")).toBeVisible();
  const link = page.getByRole("link", { name: "See the pull request" });
  await expect(async () => {
    await page.clock.runFor(1000);
    await expect(link).toBeVisible({ timeout: 50 });
  }).toPass({ intervals: [50] });

  const code = page.getByRole("region", { name: "Affected code" });
  await expect(code.getByRole("heading", { name: "Fixed: 2" })).toBeVisible();
  await expect(code.getByRole("heading", { name: "Left alone: 2" })).toBeVisible();
  await expect(page.getByRole("table", { name: "Checks of the patch" }).getByRole("rowheader")).toHaveCount(14);
  await expect(page.getByRole("button", { name: "Stop this run" })).toHaveCount(0);

  await link.click();
  await expect(page.getByText("Nothing was sent to GitHub. This is exactly what would be sent.")).toBeVisible();
  await expect(page.getByRole("region", { name: "Pull request description" })).toContainText("## Not checked");
  await expect(page.getByRole("region", { name: "Changes in src/checkout.ts" })).toBeVisible();
});

test("the kill switch ends the run on the screen", async ({ page }) => {
  await open(page, "/runs/run_g7running");
  await page.getByRole("button", { name: "Stop everything" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Stop everything" }).click();
  await expect(page.getByText("Everything is stopped")).toBeVisible();
  await expect(page.getByText("The run was stopped before it had a result.")).toBeVisible();
});

test("the benchmark starts with wrong edits", async ({ page }) => {
  await open(page, "/");
  await page.getByRole("link", { name: "Benchmark" }).click();
  await expect(page.getByRole("heading", { level: 2 }).first()).toHaveText("Wrong edits");
  const row = page.getByRole("row", { name: /Edits by rules where none belonged/ });
  await expect(row).toContainText("0 of 60");
  await expect(row).toContainText("0% to 5%");
});

test("a new installation and a broken server both explain themselves", async ({ page }) => {
  await open(page, "/benchmark", "empty");
  await expect(page.getByText("The benchmark has not been run")).toBeVisible();
  await open(page, "/runs/run_b2draftai", "error");
  await expect(page.getByText("Could not load this run")).toBeVisible();
  await expect(page.getByRole("main").getByRole("button", { name: "Try again" })).toBeVisible();
});
