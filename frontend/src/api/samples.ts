import { readFileSync } from "node:fs";
import { resolve } from "node:path";

/** Node only: used by tests and by the mock server, never by the app. Run from the frontend folder. */
export const SAMPLES_DIR = resolve(process.cwd(), "../fixtures/samples");

/** Read fixtures/samples/<name>.json. types.test.ts checks that the samples have the shape of our types. */
export function loadSample<T>(name: string): T {
  return JSON.parse(readFileSync(resolve(SAMPLES_DIR, `${name}.json`), "utf8")) as T;
}
