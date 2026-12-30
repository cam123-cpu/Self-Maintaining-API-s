import { expect, test } from "@playwright/test";
import { makeHostile, REVEALED, serveHostile } from "./hostile.ts";
import { ADDRESSES, open, sidewaysScroll, visit } from "./mock.ts";

test("hostile text in every field stays text on every screen", async ({ page, baseURL }) => {
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(`error: ${error.message}`));
  page.on("dialog", (dialog) => {
    problems.push(`dialog: ${dialog.message()}`);
    void dialog.dismiss();
  });
  page.on("request", (request) => {
    if (!request.url().startsWith(`${baseURL}/`)) problems.push(`request: ${request.url()}`);
  });
  await serveHostile(page);

  await open(page, "/");
  for (const address of ADDRESSES) {
    await visit(page, address);
    await test.step(address, async () => {
      await page.locator("details").evaluateAll((all) => {
        for (const details of all) details.setAttribute("open", "");
      });
      const main = page.getByRole("main");
      await expect(main).toContainText(REVEALED);
      const found = await page.evaluate(() => ({
        ran: "hit" in window,
        // A raw override would let outside text rearrange what the reader sees.
        hidden: [document.title, ...[...document.querySelectorAll("body *")].map((item) => item.innerHTML)]
          .filter((html) => !html.includes("<") && html.includes("\u202E"))
          .map((html) => html.slice(0, 60)),
        markup: document.querySelectorAll("main img, main script, main iframe, main [onerror]").length,
        links: [...document.querySelectorAll("a")]
          .map((link) => link.protocol)
          .filter((protocol) => protocol !== "http:" && protocol !== "https:"),
      }));
      expect.soft(found, address).toEqual({ ran: false, hidden: [], markup: 0, links: [] });
      expect.soft(await sidewaysScroll(page), address).toBe(0);
    });
  }
  expect(problems).toEqual([]);
});

test("a hostile error message stays text", async ({ page }) => {
  await serveHostile(page);
  await open(page, "/benchmark", "error");
  await expect(page.getByRole("main").getByRole("alert")).toContainText(REVEALED);
  expect(await page.evaluate(() => "hit" in window)).toBe(false);
});

test("hostile text stays text in releases to compare again", async ({ page }) => {
  await serveHostile(page);
  await open(page, "/changes", "outdated");
  for (const name of ["Releases to compare again", "Comparisons in progress or failed"]) {
    await expect(page.getByRole("table", { name })).toContainText(REVEALED);
  }
  await expect(page.locator("main img, main script, main [onerror]")).toHaveCount(0);
  expect(await page.evaluate(() => "hit" in window)).toBe(false);
  expect(await sidewaysScroll(page)).toBe(0);
});

test("a link to an unsafe address cannot be opened", async ({ page }) => {
  await page.route("**/pull-request", async (route) => {
    if (route.request().resourceType() === "document") return route.continue();
    const response = await route.fetch();
    const view = await response.json();
    const delivery = { ...view.delivery, mode: "github", state: "open", url: "javascript:window.hit=1" };
    return route.fulfill({ response, json: { ...view, dry_run: false, delivery } });
  });
  await open(page, "/runs/run_b2draftai/pull-request");
  await expect(page.getByText("(link not opened: javascript:window.hit=1)")).toBeVisible();
  await expect(page.getByRole("link", { name: /See it on GitHub/ })).toHaveCount(0);
});

test("the hostile data keeps our own values and replaces the rest", () => {
  const made = makeHostile({
    id: "run_1",
    checks: [{ name: "secrets", status: "passed", detail: "fine" }],
    repo: { name: "shop", root: null, allow_model: true },
    url: "https://example.test",
  });
  expect(made).toMatchObject({ id: "run_1", checks: [{ name: "secrets", status: "passed" }] });
  expect(made).toMatchObject({ repo: { root: null, allow_model: true }, url: "javascript:window.hit=1" });
  expect(JSON.stringify(made)).not.toMatch(/fine|shop|example/);
});
