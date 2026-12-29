import { createHash } from "node:crypto";
import { codemod } from "../lib/codemod.mjs";
import { contract } from "../lib/contract.mjs";
import { parseRequest } from "../lib/protocol.mjs";
import { scan } from "../lib/scan.mjs";
import { types } from "../lib/types.mjs";

const OPERATIONS = { scan, codemod, contract, types };
export const API = "https://api.acmepay.example/v1";
export const sha = (bytes) => createHash("sha256").update(bytes).digest("hex");

export function entry(path, content) {
  const bytes = Buffer.isBuffer(content) ? content : Buffer.from(content, "utf8");
  return { path, sha256: sha(bytes), content_b64: bytes.toString("base64") };
}

export const entries = (files) => Object.entries(files).map(([path, content]) => entry(path, content));

export function request(op, files, changes, extra = {}) {
  return { protocol: 1, op, files: entries(files), tsconfig_path: null, sdk: null, base_urls: [API], changes, ...extra };
}

export function run(value) {
  const parsed = parseRequest(Buffer.from(JSON.stringify(value)), () => {});
  return OPERATIONS[parsed.op](parsed);
}

export const sdk = (name, files) => ({
  package: name,
  version: "1.0.0",
  files: entries({ "package.json": JSON.stringify({ name, types: "index.d.ts" }), ...files }),
});

let count = 0;
function change(surface, kind, location, transform) {
  count += 1;
  const id = `chg_${String(count).padStart(16, "0")}`;
  return { id, surface, kind, location: { method: null, path: null, pointer: null, symbol: null, direction: null, ...location }, transform };
}

export function symbolChange(module, name, access, transform, kind = "method") {
  const type = transform?.type === "rewrite_args" ? "sdk.signature_changed" : "sdk.symbol_removed_or_renamed";
  return change("ts_sdk", type, { symbol: { module, name, kind, access } }, transform);
}

export const httpChange = (kind, method, path, pointer, transform = null) =>
  change("openapi", kind, { method, path, pointer, direction: kind.split(".")[0] }, transform);

export const headerPin = (name, from, to) =>
  change("openapi", "server.changed", {}, { type: "set_version_pin", pin: "http_header", name, from_values: [from], to_value: to });

export const optionPin = (access, name, from, to) =>
  change("ts_sdk", "server.changed", { symbol: { module: access[0].split(":")[0], name: "Client", kind: "class", access } }, { type: "set_version_pin", pin: "client_option", name, from_values: [from], to_value: to });

export const rename = (newName) => ({ type: "rename_symbol", new_name: newName });
export const renameField = (oldName, newName, wrap = "none", container = []) => ({ type: "rename_request_field", container, old_name: oldName, new_name: newName, wrap });
export const moveField = (from, to, container = []) => ({ type: "move_response_field", container, from_path: from, to_path: to });

export const siteId = (index) => `site_${String(index).padStart(16, "0")}`;

/** The source text at each site. */
export function textsAt(files, sites) {
  return sites.map((site) => Buffer.from(files[site.path]).subarray(site.start_byte, site.end_byte).toString("utf8"));
}

/** Fix many small files in one run. Returns the abstention codes (or "edited") and the new text per file. */
export function fixEach(contents, changes, extra = {}, isSure = isExact) {
  const files = Object.fromEntries(contents.map((content, index) => [`case_${String(index).padStart(3, "0")}.ts`, content]));
  const { sites, results, text } = fix(files, changes, extra, isSure);
  const exact = sites.filter(isSure);
  return Object.keys(files).map((path) => ({
    codes: results.filter((_, index) => exact[index].path === path).map((result) => result.abstention?.code ?? "edited"),
    confidence: sites.filter((site) => site.path === path).map((site) => site.confidence),
    before: files[path],
    text: text[path],
  }));
}

const isExact = (site) => site.confidence === "exact";
/** For the codemod's own checks: also sites that the scan calls less sure because of another use. */
export const isExactOrDisturbed = (site) => isExact(site) || site.reason === "The same response is changed or tested in another place";

/** Scan, run the codemod on every exact site, and return the edited files. */
export function fix(files, changes, extra = {}, isSure = isExact) {
  const { sites } = run(request("scan", files, changes, extra));
  const exact = sites.filter(isSure).map((site, index) => ({ ...site, confidence: "exact", id: siteId(index) }));
  const { results } = run(request("codemod", files, changes, { ...extra, sites: exact }));
  const edits = results.flatMap((result) => result.edits).sort((a, b) => b.start_byte - a.start_byte);
  const after = Object.fromEntries(Object.entries(files).map(([path, content]) => [path, Buffer.from(content)]));
  for (const edit of edits) {
    const bytes = after[edit.path];
    after[edit.path] = Buffer.concat([bytes.subarray(0, edit.start_byte), Buffer.from(edit.replacement_b64, "base64"), bytes.subarray(edit.end_byte)]);
  }
  const text = Object.fromEntries(Object.entries(after).map(([path, bytes]) => [path, bytes.toString("utf8")]));
  const codes = results.map((result) => result.abstention?.code ?? "edited");
  return { sites, results, edits, codes, text };
}
