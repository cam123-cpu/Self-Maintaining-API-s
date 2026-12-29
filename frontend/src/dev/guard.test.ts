import { expect, test } from "vitest";
import { isRefused } from "./guard.ts";

test.each([
  "///127.0.0.1/share/x.svg?import",
  "/@fs///127.0.0.1/share/x?url",
  "/@fs/%2F%2F127.0.0.1/share/x",
  "/@fs/%5C%5C127.0.0.1%5Cshare",
  "/@fs/%255C%255C127.0.0.1%255Cshare",
  "/\\127.0.0.1\\share",
  "/__open-in-editor?file=%5C%5C127.0.0.1%5Cshare%5Cx",
  "/%E0%A4%A",
])("a request for %s is refused, whoever sends it", (url) => {
  expect(isRefused(url, {})).toBe(true);
});

test.each([
  "/",
  "/runs/run_1?tab=diff",
  "/src/app/main.tsx?t=1700000000000",
  "/@fs/C:/work/node_modules/vite/dist/client/env.mjs",
  "/@id/__x00__react/jsx-dev-runtime",
  "/__open-in-editor?file=C%3A%5Cwork%5Cmain.tsx%3A3%3A1",
  "/node_modules/.vite/deps/react.js?v=0a1b2c",
])("our own request for %s is served", (url) => {
  expect(isRefused(url, { "sec-fetch-site": "same-origin", "sec-fetch-mode": "cors" })).toBe(false);
  expect(isRefused(url, {})).toBe(false);
});

test("another site can link to the start page and nothing else", () => {
  const link = { "sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate" };
  expect(isRefused("/", link)).toBe(false);
  expect(isRefused("/src/app/main.tsx", link)).toBe(true);
  expect(isRefused("/", { ...link, "sec-fetch-mode": "no-cors" })).toBe(true);
});
