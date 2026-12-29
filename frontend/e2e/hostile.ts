import type { Page } from "@playwright/test";
import { CHECK_NAMES, EVAL_METRICS, STAGE_NAMES } from "../src/api/types.ts";

const OVERRIDE = "\u202E";
const LONG = "W".repeat(200);

/** Script, markup, a hidden direction change, and one word that is wider than a phone. */
export const HOSTILE =
  `<img src=x onerror="window.hit=1"><script>window.hit=1</script></title>` +
  `<a href="javascript:window.hit=1">click</a>${OVERRIDE}{{7*7}}${LONG}`;

/** What a reader must see instead of the hidden character. */
export const REVEALED = `click</a>[U+202E]{{7*7}}WWW`;

const HOSTILE_URL = "javascript:window.hit=1";
const HOSTILE_PATCH = [
  `--- a/${HOSTILE}`,
  `+++ b/${HOSTILE}`,
  `@@ -1 +1 @@ ${HOSTILE}`,
  `-${HOSTILE}`,
  `+${HOSTILE}`,
  "",
].join("\n");

// Values that we choose ourselves. Everything else is treated as outside text, so a new field is hostile too.
const OURS = new Set([
  ..."status outcome label group author confidence language languages source mode state kind code system".split(" "),
  ..."contract split surface basis type works_on contract_effect effect fixability decision direction method".split(" "),
  ..."delivery_mode test_execution fingerprint gate change_key sha256 wrap pin access".split(" "),
]);
const OUR_KEY = /(^|_)(id|at|sha256)$/;
const OUR_NAMES: ReadonlySet<string> = new Set([...CHECK_NAMES, ...EVAL_METRICS, ...STAGE_NAMES]);

export function makeHostile(value: unknown, key = ""): unknown {
  if (Array.isArray(value)) return value.map((item) => makeHostile(item, key));
  if (typeof value === "object" && value !== null) {
    return Object.fromEntries(Object.entries(value).map(([name, item]) => [name, makeHostile(item, key === "tools" && name === "name" ? "tools.name" : name)]));
  }
  // The server names its own tools, such as "oasdiff".
  if (key === "tools.name") return value;
  if (key === "model_id") return typeof value === "string" ? HOSTILE : value;
  if (typeof value !== "string" || OURS.has(key) || OUR_KEY.test(key)) return value;
  if (key === "name" && OUR_NAMES.has(value)) return value;
  if (key === "patch") return HOSTILE_PATCH;
  return /(^|_)url$/.test(key) ? HOSTILE_URL : HOSTILE;
}

/** Replace all outside text in every answer of the mock server. */
export async function serveHostile(page: Page): Promise<void> {
  // Not "**/api/**": the dev server also serves our own files, from /src/api/.
  await page.route(({ pathname }) => pathname.startsWith("/api/"), async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: makeHostile(await response.json()) });
  });
}
