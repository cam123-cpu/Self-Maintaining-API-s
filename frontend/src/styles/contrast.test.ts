import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(resolve(process.cwd(), "src/styles/tokens.css"), "utf8");
const [light = "", dark = ""] = css.split("@media (prefers-color-scheme: dark)");

function colours(block: string): Record<string, string> {
  return Object.fromEntries([...block.matchAll(/--([\w-]+): (#[0-9a-f]{6});/g)].map((m) => [m[1], m[2]]));
}

function luminance(hex: string): number {
  const [r = 0, g = 0, b = 0] = [1, 3, 5].map((start) => {
    const value = Number.parseInt(hex.slice(start, start + 2), 16) / 255;
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [high = 0, low = 0] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (high + 0.05) / (low + 0.05);
}

const PLAIN = ["bg", "surface", "sunken"];
/** WCAG AA: 4.5 for text, 3 for the edges of controls. */
const PAIRS: [front: string, backs: string[], minimum: number][] = [
  ["text", [...PLAIN, "good-tint", "warn-tint", "bad-tint"], 4.5],
  ["muted", [...PLAIN, "good-tint", "bad-tint"], 4.5],
  ["accent", PLAIN, 4.5],
  ["accent-hover", PLAIN, 4.5],
  ["good", [...PLAIN, "good-tint"], 4.5],
  ["warn", [...PLAIN, "warn-tint"], 4.5],
  ["bad", [...PLAIN, "bad-tint"], 4.5],
  ["bad-hover", [...PLAIN, "bad-tint"], 4.5],
  ["on-accent", ["accent", "accent-hover"], 4.5],
  ["line-strong", PLAIN, 3],
];

describe.each([
  ["light", colours(light)],
  ["dark", colours(dark)],
])("%s theme", (_name, theme) => {
  it("defines every colour of the other theme", () => {
    expect(Object.keys(theme).sort()).toEqual(Object.keys(colours(light)).sort());
  });

  it.each(PAIRS.flatMap(([front, backs, minimum]) => backs.map((back) => [front, back, minimum] as const)))(
    "%s on %s has a contrast of at least %d",
    (front, back, minimum) => {
      expect(contrast(theme[front] ?? "", theme[back] ?? "")).toBeGreaterThanOrEqual(minimum);
    },
  );
});
