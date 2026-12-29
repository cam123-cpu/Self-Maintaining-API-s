import { matchCall } from "./args.mjs";
import { HttpReader, isWriteTarget, jsonArgument, propertyName, usesOf } from "./http.mjs";
import { carriesName, isDeclaredMember, isMemberName, isNamedHere, isPatternKey, isShorthandName, isUse, localSymbol } from "./names.mjs";
import { BadRequest } from "./protocol.mjs";
import { allNodes, isTypeScript, Workspace, ts } from "./project.mjs";
import { readValue } from "./reads.mjs";
import { windowOf } from "./sites.mjs";
import { fitsKeys, isExact, isNothing, Tracker } from "./values.mjs";

const RULES = {
  rename_symbol: renameSymbol,
  rewrite_args: rewriteArgs,
  rename_request_field: renameRequestField,
  move_response_field: moveResponseField,
  set_version_pin: setVersionPin,
};
const IDENTIFIER = /^[A-Za-z_$][\w$]*$/;

/** A site that must stay as it is. The rules throw it; the text never quotes customer code. */
class Abstain extends Error {
  constructor(code, detail) {
    super(detail);
    this.code = code;
  }
}

export function codemod(request) {
  for (const [index, site] of request.sites.entries()) {
    const transform = request.changes.get(site.change_id).transform;
    if (site.confidence !== "exact" || !transform || !RULES[transform.type]) {
      throw new BadRequest(`sites[${index}]: a codemod needs an exact site and a transform`);
    }
    if (!request.files.some((file) => file.path === site.path)) throw new BadRequest(`sites[${index}]: unknown file`);
  }
  const workspace = new Workspace(request);
  const context = { workspace, tracker: new Tracker(workspace) };
  context.reader = new HttpReader(context.tracker);
  const results = request.sites.map((site) => fixSite(context, site, request.changes.get(site.change_id)));
  dropOverlaps(results);
  return { results };
}

const abstention = (site, code, detail) => ({ site_id: site.id, edits: [], abstention: { site_id: site.id, code, detail } });

function fixSite(context, site, change) {
  const { workspace } = context;
  const file = workspace.files.get(site.path);
  if (!file || file.broken) return abstention(site, "unsupported_syntax", "The file cannot be parsed");
  try {
    const edits = RULES[change.transform.type]({ ...context, file, site, change, transform: change.transform });
    const inside = edits.every((edit) => isAllowed(file, site, edit));
    if (!inside) return abstention(site, "conditions_not_met", "The edit would be outside the site's window");
    return {
      site_id: site.id,
      edits: edits.map((edit) => ({
        path: file.path,
        file_sha256: file.sha256,
        start_byte: file.text.toByte(edit.start),
        end_byte: file.text.toByte(edit.end),
        replacement_b64: Buffer.from(edit.text, "utf8").toString("base64"),
        site_id: site.id,
        author: "codemod",
      })),
      abstention: null,
    };
  } catch (error) {
    if (error instanceof Abstain) return abstention(site, error.code, error.message);
    throw error;
  }
}

function isAllowed(file, site, edit) {
  const [start, end] = [file.text.toByte(edit.start), file.text.toByte(edit.end)];
  return [site.window, ...site.import_spans].some((span) => span.start_byte <= start && end <= span.end_byte);
}

/** Edits of two sites that touch the same bytes: neither is made. */
function dropOverlaps(results) {
  const clash = (a, b) => a.path === b.path && ((a.start_byte < b.end_byte && b.start_byte < a.end_byte) || a.start_byte === b.start_byte);
  const bad = new Set();
  for (const [index, first] of results.entries()) {
    for (const second of results.slice(index + 1)) {
      if (first.edits.some((a) => second.edits.some((b) => clash(a, b)))) bad.add(first).add(second);
    }
  }
  for (const result of bad) {
    Object.assign(result, abstention({ id: result.site_id }, "conditions_not_met", "Another site changes the same text"));
  }
}

function siteNode({ workspace, file, site }, test) {
  const node = workspace.find(file, site, test);
  if (!node) throw new Abstain("conditions_not_met", "The code at the site is not what the scan saw");
  return node;
}

const replaceNode = (node, text) => ({ start: node.getStart(), end: node.getEnd(), text });

// --- rename_symbol ---

function renameSymbol(context) {
  const { change, transform, tracker, workspace } = context;
  const token = siteNode(context, (node) => ts.isIdentifier(node) || ts.isStringLiteralLike(node));
  if (ts.isStringLiteralLike(token)) throw new Abstain("dynamic_code", "The name is in a string");
  if (token.text !== change.location.symbol.name.split(".").at(-1)) throw new Abstain("conditions_not_met", "The site is not the old name");
  if (isNamedHere(workspace, tracker.checker, token)) throw new Abstain("public_reexport", "A module of this repository gives the name, and it keeps the old one");
  const binding = directImport(token, tracker);
  if (binding) checkBinding(context, token, binding);
  return [renameToken(token, transform.new_name)];
}

/** The import specifier without an alias that this token belongs to. */
function directImport(token, tracker) {
  if (ts.isImportSpecifier(token.parent)) return token.parent.propertyName ? null : token.parent;
  if (isMemberName(token) || isPatternKey(token)) return null;
  return localSymbol(tracker.checker, token)?.declarations?.find((item) => ts.isImportSpecifier(item) && !item.propertyName) ?? null;
}

/** A name that is imported directly changes everywhere in the file, or nowhere. */
function checkBinding({ change, transform, tracker, workspace }, token, binding) {
  const source = token.getSourceFile();
  const module = binding.parent.parent.parent.moduleSpecifier.text;
  if (!change.location.symbol.access.some((path) => path.startsWith(`${module}:`))) {
    throw new Abstain("public_reexport", "The name comes from another local module, which keeps the old name");
  }
  const taken = allNodes(source).some((node) => ts.isIdentifier(node) && node.text === transform.new_name && definesOrUses(node));
  if (taken) throw new Abstain("name_conflict", "The new name is already used in this file");
  const symbol = tracker.checker.getSymbolAtLocation(binding.name);
  for (const use of usesOf(tracker, source, symbol)) {
    // The scan reports exactly these uses. Any other one would keep the old name.
    if (!isUse(use) || !carriesName(workspace, tracker.checker, use)) throw new Abstain("linked_site_abstained", "Another use of this import cannot be renamed");
    try {
      renameToken(use, transform.new_name);
    } catch (error) {
      if (!(error instanceof Abstain) || use === token) throw error;
      throw new Abstain("linked_site_abstained", "Another use of this import cannot be renamed");
    }
  }
}

/** A bare name in the file's own scopes, not a property or an object key. */
function definesOrUses(node) {
  const { parent } = node;
  if (ts.isPropertyAccessExpression(parent)) return parent.name !== node;
  if (ts.isQualifiedName(parent)) return parent.right !== node;
  if (ts.isPropertyAssignment(parent) || ts.isMethodDeclaration(parent) || ts.isPropertyDeclaration(parent) || ts.isPropertySignature(parent) || ts.isMethodSignature(parent)) return parent.name !== node;
  if (ts.isImportSpecifier(parent) || ts.isBindingElement(parent)) return parent.propertyName !== node;
  return true;
}

function renameToken(token, name) {
  const { parent } = token;
  if (ts.isExportSpecifier(parent)) throw new Abstain("public_reexport", "The name is exported again from this file");
  if (isDeclaredMember(token)) {
    throw new Abstain("unsupported_syntax", "The code declares this member itself");
  }
  for (let node = parent; node; node = node.parent) {
    if (ts.isModuleDeclaration(node) && ts.isStringLiteral(node.name)) throw new Abstain("unsupported_syntax", "The name is in a declare module block");
  }
  if (isShorthandName(token)) return replaceNode(token, `${token.text}: ${name}`);
  if (isPatternKey(token) && !parent.propertyName) return replaceNode(token, `${name}: ${token.text}`);
  return replaceNode(token, name);
}

// --- rewrite_args ---

function rewriteArgs(context) {
  const { file, transform, tracker } = context;
  const call = siteNode(context, ts.isCallExpression);
  if (call.typeArguments) throw new Abstain("unsupported_syntax", "The call has explicit type arguments");
  const match = matchCall(tracker.checker, call, transform);
  if (match.status === "unsure") throw new Abstain(match.code, match.detail);
  if (match.status === "other") throw new Abstain("conditions_not_met", "The call does not have the old form");
  const given = [...call.arguments];
  const { text } = file.text;
  const all = transform.new_args.map((item) => newArgument(item, match.args));
  const parts = all.filter(Boolean);
  if (all.slice(0, parts.length).includes(null)) throw new Abstain("conditions_not_met", "An argument before the last one is missing");
  const order = parts.flat().filter((part) => typeof part !== "string");
  const moved = order.some((node, index) => node !== given[index]);
  const complex = given.filter((node) => !isSimple(node));
  if (moved && complex.length > 1) throw new Abstain("side_effects", "More than one moved argument could have side effects");
  const name = calleeName(call);
  if (complex.some((node) => allNodes(node).some((item) => ts.isCallExpression(item) && calleeName(item) === name))) {
    throw new Abstain("conditions_not_met", "A call of the same name is inside the arguments");
  }
  if (hasComment(call, given, text)) throw new Abstain("comment_would_be_lost", "There is a comment between the arguments");

  // One argument stays where it is, preferably the complex one; only text around it changes.
  const anchor = complex[0] ?? order[0];
  const [before, after] = [[], []];
  let side = before;
  for (const [index, part] of parts.entries()) {
    if (index > 0) side.push(separator(given, index, text));
    for (const piece of part) {
      if (piece === anchor) side = after;
      else side.push(typeof piece === "string" ? piece : piece.getText());
    }
  }
  const edits = [
    trimmed(text, given[0].getStart(), anchor.getStart(), before.join("")),
    trimmed(text, anchor.getEnd(), given.at(-1).getEnd(), after.join("")),
  ].filter(Boolean);
  if (edits.length === 0) throw new Abstain("conditions_not_met", "The call already has the new form");
  return edits;
}

/** Pieces of one new argument: text, and nodes copied from the old call. Null if it is absent. */
function newArgument(item, args) {
  if (item.type === "undefined") return ["undefined"];
  if (item.type === "pass") return args.has(item.ref) ? [args.get(item.ref)] : null;
  const pieces = [];
  for (const entry of item.entries) {
    if (!args.has(entry.ref)) continue;
    pieces.push(`${pieces.length > 0 ? ", " : "{ "}${IDENTIFIER.test(entry.key) ? entry.key : JSON.stringify(entry.key)}: `, args.get(entry.ref));
  }
  return pieces.length > 0 ? [...pieces, " }"] : null;
}

function separator(given, index, text) {
  return given[index] ? text.slice(given[index - 1].getEnd(), given[index].getStart()) : ", ";
}

function trimmed(text, start, end, replacement) {
  return text.slice(start, end) === replacement ? null : { start, end, text: replacement };
}

const calleeName = (call) => (ts.isPropertyAccessExpression(call.expression) ? call.expression.name.text : call.expression.getText());

function isSimple(node) {
  if (ts.isPropertyAccessExpression(node)) return isSimple(node.expression);
  if (ts.isObjectLiteralExpression(node)) return node.properties.every((item) => ts.isShorthandPropertyAssignment(item) || (ts.isPropertyAssignment(item) && isSimple(item.initializer)));
  return ts.isIdentifier(node) || ts.isLiteralExpression(node) || [ts.SyntaxKind.ThisKeyword, ts.SyntaxKind.TrueKeyword, ts.SyntaxKind.FalseKeyword, ts.SyntaxKind.NullKeyword].includes(node.kind);
}

function hasComment(call, given, text) {
  let position = call.arguments.pos;
  const gaps = [];
  for (const node of given) {
    gaps.push(text.slice(position, node.getStart()));
    position = node.getEnd();
  }
  gaps.push(text.slice(position, call.getEnd()));
  return gaps.some((gap) => gap.includes("//") || gap.includes("/*"));
}

// --- rename_request_field ---

function renameRequestField(context) {
  const { transform, tracker, reader, file, site } = context;
  const node = siteNode(context, ts.isCallExpression);
  if (tracker.value(node)?.origin !== node) throw new Abstain("conditions_not_met", "The site is not a request that can be read");
  const { body, isAxios } = reader.call(node);
  if (!body) throw new Abstain("conditions_not_met", "The call has no body that can be read");
  const object = bodyLiteral(tracker, body, isAxios, node, transform);
  const targets = descend(object, transform.container);
  const edits = [];
  for (const target of targets) {
    if (target.properties.some((item) => propertyName(item) === null)) throw new Abstain("dynamic_arguments", "The body has a spread or a computed key");
    const old = target.properties.filter((item) => propertyName(item) === transform.old_name);
    if (old.length === 0) continue;
    if (old.length > 1) throw new Abstain("conditions_not_met", "The field is written twice");
    if (target.properties.some((item) => propertyName(item) === transform.new_name)) throw new Abstain("name_conflict", "The new field is already in the body");
    edits.push(...renameKey(old[0], transform));
  }
  if (edits.length === 0) throw new Abstain("conditions_not_met", "The field is not in the body");
  if (!edits.every((edit) => isAllowed(file, site, edit))) throw new Abstain("conditions_not_met", "The body is made outside the function that sends it");
  return edits;
}

function bodyLiteral(tracker, body, isAxios, call, transform) {
  const inner = jsonArgument(body);
  if (inner === body && !isAxios) throw new Abstain("conditions_not_met", "The body is not made with JSON.stringify");
  if (inner !== body && tracker.value(body.expression.expression)?.path !== "global:JSON") {
    throw new Abstain("conditions_not_met", "JSON is not the built-in object here");
  }
  if (ts.isAsExpression(inner) || ts.isSatisfiesExpression(inner)) throw new Abstain("unsupported_syntax", "The body has a declared type");
  if (ts.isObjectLiteralExpression(inner)) return inner;
  const symbol = ts.isIdentifier(inner) ? tracker.symbol(inner) : undefined;
  const declaration = symbol?.declarations?.length === 1 ? symbol.declarations[0] : undefined;
  if (!declaration || !ts.isVariableDeclaration(declaration) || !declaration.initializer || tracker.writes.has(symbol)) {
    throw new Abstain("conditions_not_met", "The body is not one literal in this function");
  }
  const { initializer } = declaration;
  if (declaration.type || ts.isAsExpression(initializer) || ts.isSatisfiesExpression(initializer)) throw new Abstain("unsupported_syntax", "The body has a declared type");
  if (!ts.isObjectLiteralExpression(initializer) || windowOf(declaration) !== windowOf(call)) {
    throw new Abstain("conditions_not_met", "The body is not one literal in this function");
  }
  for (const use of usesOf(tracker, inner.getSourceFile(), symbol)) {
    if (use === inner || use === declaration.name) continue;
    const access = use.parent;
    const reads = ts.isPropertyAccessExpression(access) && access.expression === use && access.name.text !== transform.old_name;
    const isCall = reads && ts.isCallExpression(access.parent) && access.parent.expression === access;
    if (!reads || isCall || isWriteTarget(access) || transform.container.length > 0) {
      throw new Abstain("conditions_not_met", "The body is also used in another place");
    }
  }
  return initializer;
}

function descend(object, container) {
  let current = [object];
  for (const key of container) {
    current = current.flatMap((node) => {
      if (key === "*") {
        if (!ts.isArrayLiteralExpression(node)) throw new Abstain("conditions_not_met", "A part of the body is not a literal");
        if (node.elements.some((item) => ts.isSpreadElement(item))) throw new Abstain("dynamic_arguments", "The body has a spread");
        return [...node.elements];
      }
      if (!ts.isObjectLiteralExpression(node)) throw new Abstain("conditions_not_met", "A part of the body is not a literal");
      if (node.properties.some((item) => propertyName(item) === null)) throw new Abstain("dynamic_arguments", "The body has a spread or a computed key");
      return node.properties.filter((item) => propertyName(item) === key).map((item) => item.initializer ?? item.name);
    });
  }
  if (!current.every((node) => ts.isObjectLiteralExpression(node))) throw new Abstain("conditions_not_met", "A part of the body is not a literal");
  return current;
}

function renameKey(item, transform) {
  const { new_name: name, wrap } = transform;
  if (ts.isShorthandPropertyAssignment(item)) {
    const key = IDENTIFIER.test(name) ? name : JSON.stringify(name);
    const value = wrap === "list" ? `[${item.name.text}]` : item.name.text;
    return [replaceNode(item.name, `${key}: ${value}`)];
  }
  if (!ts.isPropertyAssignment(item)) throw new Abstain("unsupported_syntax", "The field is a method or an accessor");
  const edits = [replaceNode(item.name, keyLike(item.name, name))];
  if (wrap === "list") {
    const value = item.initializer;
    if (showsNothingOrList(value)) throw new Abstain("ambiguous_value", "The value may be empty or already a list");
    edits.push({ start: value.getStart(), end: value.getStart(), text: "[" }, { start: value.getEnd(), end: value.getEnd(), text: "]" });
  }
  return edits;
}

function keyLike(node, name) {
  if (ts.isIdentifier(node) && IDENTIFIER.test(name)) return name;
  const quote = ts.isStringLiteral(node) ? node.getText()[0] : '"';
  return quoted(name, quote);
}

const quoted = (text, quote) => `${quote}${text.replaceAll("\\", "\\\\").replaceAll(quote, `\\${quote}`)}${quote}`;

function showsNothingOrList(value) {
  return allNodes(value).some((node) => isNothing(node) || ts.isArrayLiteralExpression(node) || (ts.isPropertyAccessExpression(node) && node.questionDotToken) || (ts.isNewExpression(node) && node.expression.getText() === "Array"));
}

// --- move_response_field ---

function moveResponseField(context) {
  const { transform, tracker } = context;
  const node = siteNode(context, (item) => readValue(tracker, item)?.kind === "json");
  const value = readValue(tracker, node);
  const wanted = [...transform.container, ...transform.from_path];
  if (value.keys.at(-1) === "?") throw new Abstain("dynamic_code", "The key is computed");
  if (!fitsKeys(value.keys, wanted) || !isExact(value)) throw new Abstain("conditions_not_met", "The value may come from somewhere else");
  if (value.typed) throw new Abstain("unsupported_syntax", "The response has a declared type, which would also need to change");
  if (ts.isBinaryExpression(node) || isWriteTarget(node)) throw new Abstain("conditions_not_met", "The field is written, deleted or tested here");
  checkOtherAccesses(context, node, value, wanted);
  checkNames(node, transform.from_path[0]);
  if (ts.isBindingElement(node)) return moveBinding(node, transform);

  const steps = [];
  let current = node;
  while (steps.length < transform.from_path.length) {
    if (!ts.isPropertyAccessExpression(current) && !ts.isElementAccessExpression(current)) throw new Abstain("unsupported_syntax", "The path is not written in one expression");
    steps.unshift(current);
    current = current.expression;
  }
  const root = current;
  checkDeclaredType(context, root);
  const isOptional = steps.some((step) => step.questionDotToken) || node.parent.questionDotToken;
  if (isOptional && transform.to_path.length > 1) throw new Abstain("ambiguous_value", "Optional access would behave differently on the longer path");
  const first = steps[0];
  const useBrackets = ts.isElementAccessExpression(first);
  const quote = useBrackets && first.argumentExpression.getText().startsWith("'") ? "'" : '"';
  const optional = steps.some((step) => step.questionDotToken);
  const text = transform.to_path
    .map((key) => {
      if (!useBrackets && IDENTIFIER.test(key)) return `${optional ? "?." : "."}${key}`;
      return `${optional ? "?." : ""}[${quoted(key, quote)}]`;
    })
    .join("");
  if (/\/[/*]/.test(context.file.text.text.slice(root.getEnd(), node.getEnd()).replace(/(["'`]).*?\1/g, ""))) {
    throw new Abstain("comment_would_be_lost", "There is a comment inside the access");
  }
  // White space before the first dot stays, so chained lines keep their layout.
  const start = root.getEnd() + /^\s*/.exec(context.file.text.text.slice(root.getEnd()))[0].length;
  return [{ start, end: node.getEnd(), text }];
}

/** The compiler knows more than the tracker: a typed value has no field with the new name yet. */
function checkDeclaredType({ tracker, file }, node) {
  if (isTypeScript(file.path) && !(tracker.checker.getTypeAtLocation(node).flags & ts.TypeFlags.Any)) {
    throw new Abstain("unsupported_syntax", "The response has a declared type, which would also need to change");
  }
}

/** The old name as a plain string near the read, as in `Object.hasOwn(p, "old")`, may be a test for it. */
function checkNames(node, old) {
  let outer = node.getSourceFile();
  for (let current = node.parent; current; current = current.parent) if (ts.isFunctionLike(current)) outer = current;
  for (const text of allNodes(outer)) {
    if (!ts.isStringLiteralLike(text) || text.text !== old) continue;
    const { parent } = text;
    const isKey = (ts.isElementAccessExpression(parent) && parent.argumentExpression === text) || parent.name === text || parent.propertyName === text;
    if (!isKey) throw new Abstain("conditions_not_met", "The old field name is also used as a string here");
  }
}

function moveBinding(node, transform) {
  if (transform.to_path.length > 1) throw new Abstain("ambiguous_value", "Destructuring a longer path would fail when its parent is missing");
  if (transform.from_path.length > 1) throw new Abstain("unsupported_syntax", "The path is not written in one expression");
  const [key] = transform.to_path;
  const name = IDENTIFIER.test(key) ? key : JSON.stringify(key);
  if (node.propertyName) return [replaceNode(node.propertyName, keyLike(node.propertyName, key))];
  return [replaceNode(node.name, `${name}: ${node.name.text}`)];
}

/** After a write or a test of the field, reading its new place would mean something else. */
function checkOtherAccesses({ transform, tracker, file }, node, value, wanted) {
  const depth = transform.container.length;
  const replaced = [...transform.container, transform.to_path[0]];
  for (const other of allNodes(file.source)) {
    if (other === node) continue;
    if (ts.isCallExpression(other) && other.expression.getText() === "Object.assign" && other.arguments.length > 0) {
      const target = tracker.value(other.arguments[0]);
      if (target?.origin === value.origin) throw new Abstain("conditions_not_met", "The same object is changed in this file");
    }
    const isTest = ts.isBinaryExpression(other);
    const found = readValue(tracker, other);
    if (found?.kind !== "json" || found.origin !== value.origin || found.keys.length <= depth) continue;
    const isOld = found.keys.every((key, index) => fitsKeys([key], wanted.slice(index, index + 1)) || key === "?");
    if (!isOld && !fitsKeys(found.keys, replaced)) continue;
    if (isTest || isWriteTarget(other)) throw new Abstain("conditions_not_met", "The same field is written, deleted or tested in this file");
  }
}

// --- set_version_pin ---

function setVersionPin(context) {
  const { transform, tracker } = context;
  const node = siteNode(context, (item) => ts.isExpression(item));
  if (!ts.isStringLiteral(node)) throw new Abstain("ambiguous_value", "The version is not a string literal");
  if (!transform.from_values.includes(node.text)) throw new Abstain("conditions_not_met", "The version is not one of the expected ones");
  const { parent } = node;
  if (ts.isVariableDeclaration(parent)) checkConstant(tracker, parent, transform);
  else if (!ts.isPropertyAssignment(parent)) throw new Abstain("ambiguous_value", "The version is part of a larger expression");
  return [replaceNode(node, quoted(transform.to_value, node.getText()[0]))];
}

function checkConstant(tracker, declaration, transform) {
  const symbol = tracker.symbol(declaration.name);
  const statement = declaration.parent.parent;
  const isExported = ts.canHaveModifiers(statement) && ts.getModifiers(statement)?.some((item) => item.kind === ts.SyntaxKind.ExportKeyword);
  const uses = usesOf(tracker, declaration.getSourceFile(), symbol).filter((use) => use !== declaration.name);
  const isPinUse = (use) => {
    const item = use.parent;
    if (ts.isShorthandPropertyAssignment(item)) return item.name.text.toLowerCase() === transform.name.toLowerCase();
    return ts.isPropertyAssignment(item) && item.initializer === use && propertyName(item)?.toLowerCase() === transform.name.toLowerCase();
  };
  if (isExported || tracker.writes.has(symbol) || uses.length === 0 || !uses.every(isPinUse)) {
    throw new Abstain("ambiguous_value", "The constant with the version is also used for something else");
  }
}
