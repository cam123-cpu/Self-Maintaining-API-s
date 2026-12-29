// What does a name in the code stand for: a member, a key of a pattern, or a variable?
import { ts } from "./project.mjs";

/** `kind` in `class A { kind = Old }`, not `Old`. */
export function isDeclaredMember(node) {
  const { parent } = node;
  const isMember = ts.isMethodDeclaration(parent) || ts.isPropertyDeclaration(parent) || ts.isMethodSignature(parent) || ts.isPropertySignature(parent);
  return isMember && parent.name === node;
}

/** The part of `{ key: name = initializer }` that names the property. */
export function isPatternKey(node) {
  const { parent } = node;
  if (!ts.isBindingElement(parent) || !ts.isObjectBindingPattern(parent.parent)) return false;
  return parent.propertyName ? parent.propertyName === node : parent.name === node && !parent.dotDotDotToken;
}

/** `Old` in `{ Old }`, which is a key and a variable at once. */
export const isShorthandName = (node) => ts.isShorthandPropertyAssignment(node.parent) && node.parent.name === node;

export function isMemberName(node) {
  const { parent } = node;
  if (ts.isPropertyAccessExpression(parent)) return parent.name === node;
  if (ts.isQualifiedName(parent)) return parent.right === node;
  return ts.isElementAccessExpression(parent) && parent.argumentExpression === node;
}

/** The symbol a name has in its own file, before any import or re-export is followed. */
export function localSymbol(checker, node) {
  if (isPatternKey(node)) return checker.getTypeAtLocation(node.parent.parent).getProperty(node.text);
  return variableSymbol(checker, node);
}

/** Like `localSymbol`, but `{ Old }` in a pattern gives the new variable. */
export function variableSymbol(checker, node) {
  if (isShorthandName(node)) return checker.getShorthandAssignmentValueSymbol(node.parent);
  if (ts.isExportSpecifier(node.parent)) return checker.getExportSpecifierLocalTargetSymbol(node.parent);
  return checker.getSymbolAtLocation(node);
}

/** Leaves out names that define something new: variables, parameters, object keys, `x as Old`. */
export function isUse(node) {
  const { parent } = node;
  if (ts.isImportSpecifier(parent) || ts.isExportSpecifier(parent)) return !parent.propertyName || parent.propertyName === node;
  if (ts.isBindingElement(parent)) return parent.initializer === node || isPatternKey(node);
  if (ts.isPropertyAssignment(parent)) return parent.name !== node;
  if (isDeclaredMember(node)) return true;
  if (ts.isImportClause(parent) || ts.isNamespaceImport(parent)) return false;
  return !(ts.isDeclaration(parent) && parent.name === node && !ts.isShorthandPropertyAssignment(parent) && !ts.isPropertyAccessExpression(parent));
}

/**
 * Does the text of this name change when the SDK renames the symbol? A variable that was made from it
 * (`const { Old } = require("acme")`, `import Old from "acme"`) keeps its own name.
 */
export function carriesName(workspace, checker, node) {
  const { parent } = node;
  if (ts.isImportSpecifier(parent) || isMemberName(node) || isPatternKey(node) || isDeclaredMember(node)) return true;
  if (ts.isExportSpecifier(parent) && parent.parent.parent.moduleSpecifier) return true;
  const declarations = localSymbol(checker, node)?.declarations ?? [];
  return declarations.every((item) => !workspace.fileOf(item)) || declarations.some((item) => ts.isImportSpecifier(item) && !item.propertyName);
}

/** `compat.Old`, where a module of the repository gives the name. */
export function isNamedHere(workspace, checker, node) {
  if (!isMemberName(node) && !isPatternKey(node)) return false;
  const declarations = localSymbol(checker, node)?.declarations ?? [];
  return declarations.length > 0 && declarations.every((item) => workspace.fileOf(item));
}
