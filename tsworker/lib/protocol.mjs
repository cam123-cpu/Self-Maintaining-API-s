import { createHash } from "node:crypto";

export const PROTOCOL = 1;
const SOURCE = /\.([cm]?[jt]s|[jt]sx)$/;
const TYPES = /(\.d\.[cm]?ts|(^|\/)package\.json)$/;
const COMMON = ["protocol", "op", "files", "tsconfig_path", "sdk", "base_urls", "changes"];
const EXTRA = { scan: [], codemod: ["sites"], contract: ["sites"], types: ["files_before"] };

export class BadRequest extends Error {
  constructor(message, code = "bad_request") {
    super(message);
    this.code = code;
  }
}

function check(condition, message) {
  if (!condition) throw new BadRequest(message);
}

function checkFields(value, names, where) {
  check(value !== null && typeof value === "object" && !Array.isArray(value), `${where}: must be an object`);
  for (const name of names) check(Object.hasOwn(value, name), `${where}: missing field ${name}`);
  for (const name of Object.keys(value)) check(names.includes(name), `${where}: unknown field`);
}

function readFiles(entries, where, allowed) {
  check(Array.isArray(entries), `${where}: must be a list`);
  const seen = new Set();
  return entries.map((entry, index) => {
    const at = `${where}[${index}]`;
    checkFields(entry, ["path", "sha256", "content_b64"], at);
    const { path, sha256, content_b64: content } = entry;
    check(typeof path === "string" && typeof content === "string", `${at}: path and content_b64 must be text`);
    const safe = path.split("/").every((part) => part !== "" && part !== "." && part !== "..") && !/[\\:\0]/.test(path);
    check(safe && allowed(path), `${at}: path is not allowed`);
    check(!seen.has(path), `${at}: duplicate path`);
    seen.add(path);
    const bytes = Buffer.from(content, "base64");
    check(createHash("sha256").update(bytes).digest("hex") === sha256, `${at}: hash mismatch`);
    return { path, sha256, bytes };
  });
}

function checkSite(site, index, changes) {
  const at = `sites[${index}]`;
  check(site !== null && typeof site === "object", `${at}: must be an object`);
  check(typeof site.id === "string" && typeof site.path === "string", `${at}: needs id and path`);
  check(Number.isInteger(site.start_byte) && Number.isInteger(site.end_byte), `${at}: needs a span`);
  check(changes.has(site.change_id), `${at}: unknown change`);
}

/** `onOp` receives the operation as soon as it is known, so that an error reply can name it. */
export function parseRequest(bytes, onOp) {
  let raw;
  try {
    raw = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
  } catch {
    throw new BadRequest("The request is not one UTF-8 JSON object");
  }
  check(raw !== null && typeof raw === "object" && !Array.isArray(raw), "The request is not an object");
  if (raw.protocol !== PROTOCOL) throw new BadRequest("Only protocol 1 is supported", "unsupported_protocol");
  check(typeof raw.op === "string" && Object.hasOwn(EXTRA, raw.op), "Unknown op");
  onOp(raw.op);
  checkFields(raw, [...COMMON, ...EXTRA[raw.op]], "request");

  const { tsconfig_path: tsconfigPath, sdk } = raw;
  check(tsconfigPath === null || typeof tsconfigPath === "string", "tsconfig_path: must be text or null");
  const allowed = (path) => SOURCE.test(path) || path === tsconfigPath;
  const files = readFiles(raw.files, "files", allowed);
  check(Array.isArray(raw.base_urls) && raw.base_urls.every((url) => typeof url === "string"), "base_urls: must be a list of text");
  check(Array.isArray(raw.changes), "changes: must be a list");
  const changes = new Map();
  for (const [index, change] of raw.changes.entries()) {
    check(typeof change?.id === "string" && typeof change.location === "object", `changes[${index}]: not a ChangeSpec`);
    changes.set(change.id, change);
  }
  const request = { op: raw.op, files, tsconfigPath, sdk: null, baseUrls: raw.base_urls, changes };
  if (sdk !== null) {
    checkFields(sdk, ["package", "version", "files"], "sdk");
    check(/^(@[\w.-]+\/)?[\w.-]+$/.test(sdk.package) && !sdk.package.includes(".."), "sdk: bad package name");
    request.sdk = { package: sdk.package, files: readFiles(sdk.files, "sdk.files", (path) => TYPES.test(path)) };
  }
  if ("sites" in raw) {
    check(Array.isArray(raw.sites), "sites: must be a list");
    raw.sites.forEach((site, index) => checkSite(site, index, changes));
    request.sites = raw.sites;
  }
  if ("files_before" in raw) request.filesBefore = readFiles(raw.files_before, "files_before", allowed);
  return request;
}
