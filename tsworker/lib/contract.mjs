import { HttpReader, jsonArgument, propertyName, show, UNKNOWN } from "./http.mjs";
import { allNodes, Workspace, ts } from "./project.mjs";
import { readValue } from "./reads.mjs";
import { compareDeclaration, accessPaths } from "./sdk.mjs";
import { Tracker } from "./values.mjs";

// Compiler errors which say that a name or an argument does not fit the SDK.
const MISMATCH = new Set([2322, 2339, 2345, 2353, 2551, 2554, 2555, 2559, 2561, 2694, 2724, 2739, 2740, 2741, 2769]);
const EMPTY = { method: null, url: null, headers: [], query: { keys: [], complete: false }, body: { keys: [], complete: false }, response_reads: [], response_reads_complete: false };

/** Runs on the edited files, with the new SDK. */
export function contract(request) {
  const workspace = new Workspace(request);
  const tracker = new Tracker(workspace);
  const context = { workspace, tracker, reader: new HttpReader(tracker) };
  return {
    results: request.sites.map((site) => {
      const change = request.changes.get(site.change_id);
      const file = workspace.files.get(site.path);
      const usable = file && !file.broken ? file : null;
      if (change.surface === "openapi") return { site_id: site.id, sdk: null, http: usable ? httpFacts(context, usable, site, change) : EMPTY };
      const [status, detail] = usable ? checkSdk(context, usable, site, change) : ["inconclusive", "The file cannot be parsed"];
      return { site_id: site.id, sdk: { status, detail }, http: null };
    }),
  };
}

// --- SDK ---

function checkSdk(context, file, site, change) {
  const { workspace, tracker } = context;
  const { transform } = change;
  if (transform?.type === "set_version_pin") return checkPin(workspace, file, site, transform);
  if (!workspace.packageRoot) return ["inconclusive", "The new package has no type files"];
  const node = workspace.find(file, site);
  if (!node) return ["inconclusive", "The code at the site was not found"];
  const ref = change.location.symbol;
  const parts = ref.name.split(".");
  const oldName = parts.at(-1);
  const newName = transform?.type === "rename_symbol" ? transform.new_name : oldName;
  const names = allNodes(node).filter((item) => ts.isIdentifier(item));
  const token = transform?.type === "rename_symbol" ? names.find((item) => item.text === newName) : calleeToken(node);
  if (!token) return names.some((item) => item.text === oldName) ? ["failed", `${oldName} is still used`] : ["inconclusive", "The changed name was not found at the site"];

  const wanted = [...parts.slice(0, -1), newName].join(".");
  const verdict = compareDeclaration(workspace, tracker, token, ref, accessPaths(ref), null, wanted);
  const call = enclosingCall(token);
  const errors = mismatches(workspace, file, call ?? token.parent);
  if (errors.length > 0) return ["failed", `The new types reject this code (TS${errors[0].code})`];
  if (verdict === "unknown") return ["inconclusive", `${wanted} could not be resolved to a declaration`];
  if (verdict === "other" && !isDeclaredInPackage(workspace, tracker, token)) return ["inconclusive", `${wanted} is not declared by the package here`];
  if (!call) return ["passed", `${wanted} exists`];
  if (call.arguments?.some((item) => ts.isSpreadElement(item))) return ["inconclusive", "The call uses a spread argument"];
  const untyped = call.arguments?.some((item) => tracker.checker.getTypeAtLocation(item).flags & ts.TypeFlags.Any);
  if (untyped) return ["inconclusive", "An argument has type any"];
  const count = call.arguments?.length ?? 0;
  return ["passed", `${wanted} exists and ${count} argument${count === 1 ? "" : "s"} bind to its signature`];
}

function checkPin(workspace, file, site, transform) {
  const node = workspace.find(file, site, ts.isStringLiteralLike);
  if (!node) return ["inconclusive", "The version is not a literal"];
  return node.text === transform.to_value ? ["passed", `The version is ${transform.to_value}`] : ["failed", "The version was not moved"];
}

function isDeclaredInPackage(workspace, tracker, token) {
  return tracker.symbol(token)?.declarations?.some((item) => workspace.isInPackage(item)) ?? false;
}

function calleeToken(node) {
  if (!ts.isCallExpression(node) && !ts.isNewExpression(node)) return undefined;
  if (ts.isPropertyAccessExpression(node.expression)) return node.expression.name;
  return ts.isIdentifier(node.expression) ? node.expression : undefined;
}

function enclosingCall(token) {
  const callee = ts.isPropertyAccessExpression(token.parent) && token.parent.name === token ? token.parent : token;
  const call = callee.parent;
  return (ts.isCallExpression(call) || ts.isNewExpression(call)) && call.expression === callee ? call : null;
}

function mismatches(workspace, file, node) {
  const [start, end] = [node.getStart(), node.getEnd()];
  const options = workspace.program.getCompilerOptions();
  // TypeScript checks JavaScript files only when asked to.
  options.checkJs = true;
  return workspace.program.getSemanticDiagnostics(file.source).filter((item) => item.start >= start && item.start < end && MISMATCH.has(item.code));
}

// --- HTTP facts ---

function httpFacts({ workspace, tracker, reader }, file, site, change) {
  if (change.transform?.type === "set_version_pin") {
    const literal = workspace.find(file, site, ts.isStringLiteralLike);
    return { ...EMPTY, headers: [{ name: change.transform.name, value: literal?.text ?? null }] };
  }
  const read = workspace.find(file, site, (node) => readValue(tracker, node)?.kind === "json");
  const value = read ? readValue(tracker, read) : null;
  const node = value?.origin ?? workspace.find(file, site, ts.isCallExpression);
  if (!node || tracker.value(node)?.origin !== node) return EMPTY;
  const call = reader.call(node);
  const unread = call.body ? reader.objects(jsonArgument(call.body)) === null : !call.bodyKnown;
  return {
    method: call.method,
    url: call.url.certain ? show(call.url.text) : null,
    headers: headersOf(reader, call),
    query: reader.query(call),
    body: unread ? null : reader.bodyKeys(call),
    response_reads: value && !value.keys.includes("?") ? [value.keys] : [],
    response_reads_complete: false,
  };
}

function headersOf(reader, call) {
  const found = [];
  for (const node of call.headers) {
    for (const object of reader.objects(node) ?? []) {
      for (const item of object.properties) {
        const name = propertyName(item);
        const value = ts.isShorthandPropertyAssignment(item) ? item.name : item.initializer;
        if (name === null || !value) continue;
        const folded = reader.fold(value);
        found.push({ name, value: folded.certain && !folded.text.includes(UNKNOWN) ? folded.text : null });
      }
    }
  }
  return found;
}
