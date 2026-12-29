// Does a name in customer code mean the SDK symbol of a change?
import { isPatternKey, isShorthandName, localSymbol } from "./names.mjs";
import { ts } from "./project.mjs";

const LAYOUT_FOLDERS = new Set(["dist", "lib", "esm", "cjs", "types", "src", "build"]);

export const lastName = (symbol) => symbol.name.split(".").at(-1);

/** `require("x").Y` and `import { Y } from "x"` name the same export. */
const plainPath = (path) => path.replace(/:default\.(?=[A-Za-z_$])/, ":");

export function accessPaths(symbol) {
  return new Set(symbol.access.map(plainPath));
}

export const isAccess = (accesses, value) => value?.kind === "path" && accesses.has(plainPath(value.path));

/**
 * `match`, `other`, or `unknown` when the checker has no declaration. `node` is the name token.
 * `name` is the dotted name to look for, normally `ref.name`.
 */
export function compareDeclaration(workspace, tracker, node, ref, accesses, value, name = ref.name) {
  const symbol = nameSymbol(tracker, node);
  const declarations = symbol?.declarations ?? [];
  if (declarations.length === 0) return "unknown";
  const inside = declarations.filter((item) => workspace.isInPackage(item));
  if (inside.length === 0) return "other";
  if (isDeclaredAs(workspace, inside, ref, name)) return "match";
  return isAccess(accesses, value) ? "match" : "other";
}

const isDeclaredAs = (workspace, declarations, ref, name) =>
  declarations.some((item) => workspace.isInPackage(item) && hasName(item, name) && isDeclaredIn(item, ref.module, workspace));

/**
 * For `client.files[name]`: `probable` when the type of `name` allows the changed member, `possible` when
 * it can be any string, and null when it is something else.
 */
export function computedMember(workspace, tracker, node, ref, accesses) {
  const { checker } = tracker;
  const owner = tracker.value(node.expression);
  const member = checker.getTypeAtLocation(node.expression).getProperty(lastName(ref));
  const isOwner = isAccess(accesses, owner && { ...owner, path: `${owner.path}.${lastName(ref)}` });
  if (!isOwner && !isDeclaredAs(workspace, member?.declarations ?? [], ref, ref.name)) return null;
  const type = checker.getTypeAtLocation(node.argumentExpression);
  const parts = type.isUnion() ? type.types : [type];
  if (parts.some((part) => part.isStringLiteral() && part.value === lastName(ref))) return "probable";
  return parts.some((part) => part.flags & (ts.TypeFlags.String | ts.TypeFlags.Any | ts.TypeFlags.Unknown | ts.TypeFlags.TypeParameter)) ? "possible" : null;
}

/** For `{ del }` in `const { del } = client.files` this is the member, not the new variable. */
export function nameSymbol(tracker, node) {
  const symbol = isPatternKey(node) || isShorthandName(node) ? localSymbol(tracker.checker, node) : tracker.checker.getSymbolAtLocation(node);
  return symbol && symbol.flags & ts.SymbolFlags.Alias ? tracker.checker.getAliasedSymbol(symbol) : symbol;
}

/** Dotted name inside the module, such as "Files.del". */
function declaredName(node) {
  const names = [];
  for (let current = node; current && !ts.isSourceFile(current); current = current.parent) {
    if (current.name && ts.isIdentifier(current.name)) names.unshift(current.name.text);
  }
  return names.join(".");
}

/** With `export = Voice`, the members of the namespace `Voice` are the members of the module. */
function hasName(node, name) {
  const declared = declaredName(node);
  if (declared === name) return true;
  const root = node.getSourceFile().statements.find((item) => ts.isExportAssignment(item) && item.isExportEquals)?.expression.getText();
  return root !== undefined && declared === `${root}.${name}`;
}

function isDeclaredIn(node, module, workspace) {
  for (let current = node; current; current = current.parent) {
    if (ts.isModuleDeclaration(current) && ts.isStringLiteral(current.name)) return current.name.text === module;
  }
  const file = node.getSourceFile().fileName.slice(workspace.packageRoot.length).replace(/\.d\.[cm]?ts$/, "");
  return normal(file) === normal(module.slice(workspace.package.length));
}

function normal(path) {
  const parts = path.split("/").filter(Boolean);
  while (parts.length > 0 && LAYOUT_FOLDERS.has(parts[0])) parts.shift();
  if (parts.at(-1) === "index") parts.pop();
  return parts.join("/");
}

/** The names after the last call: `make().files.del` gives files, del. */
export function writtenTail(node) {
  const names = [];
  let current = node;
  while (ts.isPropertyAccessExpression(current)) {
    names.unshift(current.name.text);
    current = current.expression;
  }
  if (ts.isIdentifier(current)) names.unshift(current.text);
  return names;
}

export function hasSameTail(written, access) {
  const wanted = access.split(/\(\)/).at(-1).split(/[.:]/).filter(Boolean).slice(-2);
  const count = Math.min(wanted.length, written.length);
  return count > 0 && written.slice(-count).join(".") === wanted.slice(-count).join(".");
}
