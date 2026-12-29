const DATE_TIME = new Intl.DateTimeFormat("en-GB", {
  year: "numeric",
  month: "short",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});
const DATE = new Intl.DateTimeFormat("en-GB", { year: "numeric", month: "short", day: "numeric" });
const DAY = new Intl.DateTimeFormat("en-GB", { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" });

/** Local time, such as "28 Dec 2026, 15:00". */
export function formatTime(iso: string): string {
  return DATE_TIME.format(new Date(iso));
}

export function formatDate(iso: string): string {
  return DATE.format(new Date(iso));
}

/** A calendar day that a provider named, stored as midnight UTC. Local time could show the day before. */
export function formatDay(iso: string): string {
  return DAY.format(new Date(iso));
}

export function formatDuration(ms: number): string {
  if (ms < 1000) return `${ms} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  const seconds = Math.round(ms / 1000);
  return `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
}

/** Micro-dollars. Small costs keep four decimals, so a real cost never reads as $0.00. */
export function formatCost(microUsd: number): string {
  if (microUsd === 0) return "$0.00";
  if (microUsd < 100) return "under $0.0001";
  const usd = microUsd / 1_000_000;
  return `$${usd.toFixed(usd < 1 ? 4 : 2)}`;
}

/** `count(1, "site")` is "1 site"; `count(0, "site")` is "0 sites". */
export function count(amount: number, one: string, many = `${one}s`): string {
  return `${amount} ${amount === 1 ? one : many}`;
}

// Controls, direction overrides, and characters without width. A reader cannot see them, and they can make
// code or text look different from what it is.
const HIDDEN =
  /[\u0000-\u0008\u000B-\u001F\u007F-\u009F\u00AD\u061C\u180E\u200B-\u200F\u2028-\u202E\u2060-\u206F\uFEFF\u{E0000}-\u{E007F}]/gu;

/** Outside text with every hidden character spelled out, such as [U+202E]. Tabs and newlines stay. */
export function visibleText(text: string): string {
  return text.replaceAll("\r\n", "\n").replace(HIDDEN, (char) => {
    const code = char.codePointAt(0) ?? 0;
    return `[U+${code.toString(16).toUpperCase().padStart(4, "0")}]`;
  });
}
