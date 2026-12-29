// Does a call have the old form described by a `rewrite_args` transform?
import { propertyName } from "./http.mjs";
import { ts } from "./project.mjs";

const unsure = (detail, code = "conditions_not_met") => ({ status: "unsure", code, detail });
const OTHER = { status: "other" };

/**
 * `old`: every argument was matched. `unsure`: affected, but the codemod must abstain.
 * `other`: the call already has the new form, or does not use what changed.
 */
export function matchCall(checker, call, transform) {
  const given = [...call.arguments];
  if (given.some((item) => ts.isSpreadElement(item))) return unsure("The call uses a spread argument", "dynamic_arguments");
  const old = new Map();
  let doubt = null;
  for (const item of transform.old_args) {
    const argument = given[item.position];
    if (!argument) {
      if (item.required) return OTHER;
      continue;
    }
    const verdict = testValue(checker, argument, item);
    if (verdict.status === "no") return OTHER;
    if (verdict.status === "unsure") doubt ??= verdict;
    old.set(item.ref, argument);
  }
  if (old.size === 0) return OTHER;
  const current = matchNewForm(given, transform);
  if (current) {
    const same = [...old].every(([ref, node]) => current.get(ref) === node);
    if (same || hasNewShape(transform)) return OTHER;
    return unsure("The old and the new form look the same here");
  }
  if (old.size < given.length) return unsure(`Cannot match argument ${old.size + 1}`);
  return doubt ?? { status: "old", args: old };
}

const hasNewShape = (transform) => transform.new_args.some((item) => item.type !== "pass");

/** Reads the arguments as the new form. Returns null if they cannot be that. */
function matchNewForm(given, transform) {
  if (given.length !== transform.new_args.length) return null;
  const found = new Map();
  for (const [index, item] of transform.new_args.entries()) {
    const argument = given[index];
    if (item.type === "undefined") {
      if (argument.getText() !== "undefined") return null;
    } else if (item.type === "pass") found.set(item.ref, argument);
    else {
      if (!ts.isObjectLiteralExpression(argument)) return null;
      const names = argument.properties.map(propertyName);
      if (!item.entries.every((entry) => names.includes(entry.key))) return null;
    }
  }
  return found;
}

function testValue(checker, node, item) {
  if (item.value === "any") return { status: "yes" };
  if (item.value === "string") {
    if (ts.isStringLiteralLike(node) || ts.isTemplateExpression(node)) return { status: "yes" };
    const kind = stringKind(checker.getTypeAtLocation(node));
    if (kind === "yes" || kind === "no") return { status: kind };
    return unsure(`${item.ref} is not proven to be a string`);
  }
  if (!ts.isObjectLiteralExpression(node)) {
    const isPlain = ts.isStringLiteralLike(node) || ts.isTemplateExpression(node) || node.getText() === "undefined";
    if (isPlain || stringKind(checker.getTypeAtLocation(node)) === "yes") return { status: "no" };
    return unsure(`${item.ref} is not an object literal`);
  }
  const names = node.properties.map(propertyName);
  if (names.includes(null)) return unsure("The object has a spread or a computed key", "dynamic_arguments");
  const count = names.filter((name) => item.object_keys.includes(name)).length;
  if (count === 0) return { status: "no" };
  return count === names.length ? { status: "yes" } : unsure(`${item.ref} has keys that are not in the rule`);
}

/** `yes` when every possible value is a string, `no` when none is. */
function stringKind(type) {
  if (type.flags & (ts.TypeFlags.Any | ts.TypeFlags.Unknown | ts.TypeFlags.TypeParameter)) return "unsure";
  const parts = type.isUnion() ? type.types : [type];
  const strings = parts.filter((part) => part.flags & ts.TypeFlags.StringLike || (part.isIntersection() && part.types.some((item) => item.flags & ts.TypeFlags.StringLike)));
  if (strings.length === parts.length) return "yes";
  return strings.length === 0 ? "no" : "unsure";
}
