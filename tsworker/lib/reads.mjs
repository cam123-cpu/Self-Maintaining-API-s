// Where the data of a response goes: reads of one field, and places where it is no longer followed.
import { isWriteTarget, usesOf } from "./http.mjs";
import { holds, overlaps, weaker } from "./keys.mjs";
import { ts } from "./project.mjs";
import { ARRAY_CALLBACKS, COMPUTED, ELEMENT, fitsKeys, isExact, isFunction, SAME_VALUE } from "./values.mjs";

export const HTTP_REASON = "Method and URL resolve to one operation";
const MAX_FUNCTIONS = 2;
// These read the data and keep nothing of it.
const ONLY_READ = /^global:(console|JSON|Object\.(freeze|is)|Array\.(isArray|from)|String|Number|Boolean|structuredClone)\b/;
const KEYS_OF = /^global:(Object\.(keys|entries|hasOwn|getOwnPropertyNames)|Reflect\.(has|ownKeys))$/;
const CHANGING = new Set(["push", "unshift", "splice", "fill", "hasOwnProperty"]);
const PLAIN_METHODS = new Set(["includes", "indexOf", "join", "toString", "keys", "hasOwnProperty", ...CHANGING]);
const PROMISE_METHODS = new Set(["then", "catch", "finally"]);

export class ResponseReads {
  constructor({ workspace, tracker, nodes, graph, report }) {
    Object.assign(this, { workspace, tracker, nodes, graph, report });
  }

  run(change, keys, matches) {
    if (matches.size === 0) return;
    const disturbed = change.transform?.type === "move_response_field" ? this.#disturbed(change.transform, keys, matches) : new Set();
    for (const node of this.nodes) {
      const value = readValue(this.tracker, node);
      if (value?.kind !== "json" || !fitsKeys(value.keys.slice(0, -1), keys.slice(0, -1))) continue;
      if (value.origin === null) {
        if (fitsKeys(value.keys, keys)) this.report(change, node, "possible", "One of several responses", null);
        continue;
      }
      const match = matches.get(value.origin);
      if (!match) continue;
      if (fitsKeys(value.keys, keys)) {
        let [confidence, reason] = [match.confidence, HTTP_REASON];
        if (!isExact(value)) [confidence, reason] = [weaker(confidence, "probable"), "The value may come from another response"];
        else if (disturbed.has(value.origin)) [confidence, reason] = [weaker(confidence, "probable"), "The same response is changed or tested in another place"];
        this.report(change, node, confidence, reason, match.call);
      } else if (value.keys.at(-1) === COMPUTED) this.report(change, node, "probable", "The key is computed", match.call);
    }
    const escapes = this.#escapes(matches, keys);
    if (escapes.length === 0 || this.#unresolvedReads(change, keys)) return;
    for (const node of escapes) this.report(change, node, "possible", "The response is passed to code that is not followed", null);
  }

  // --- Writes and tests, which make a moved field mean something else ---

  /** The requests whose response is changed, or tested for the field, anywhere in the repository. */
  #disturbed(transform, keys, matches) {
    const places = [keys, [...transform.container, transform.to_path[0]]];
    const found = new Set();
    for (const node of this.nodes) {
      const read = readValue(this.tracker, node);
      if (read?.kind === "json" && matches.has(read.origin)) {
        const isTest = ts.isBinaryExpression(node);
        if ((isTest || isWriteTarget(node)) && places.some((place) => overlaps(read.keys, place))) found.add(read.origin);
      }
      if (!ts.isExpression(node)) continue;
      const value = this.tracker.value(node);
      if (value?.kind !== "json" || !matches.has(value.origin) || !holds(value.keys, keys)) continue;
      const rest = places.filter((place) => place.length > value.keys.length).map((place) => place.slice(value.keys.length));
      if (this.#changes(node, rest, 0)) found.add(value.origin);
    }
    return found;
  }

  /** May the expression around `node` change the object, or ask which fields it has? */
  #changes(node, places, depth) {
    const { parent } = node;
    const hasFields = places[0][0] !== ELEMENT;
    if (ts.isPropertyAccessExpression(parent) && parent.expression === node && ts.isCallExpression(parent.parent)) {
      return parent.parent.expression === parent && CHANGING.has(parent.name.text);
    }
    if (ts.isForInStatement(parent)) return parent.expression === node && hasFields;
    if (!ts.isCallExpression(parent) && !ts.isNewExpression(parent)) return false;
    const index = parent.arguments?.indexOf(node) ?? -1;
    if (index < 0) return false;
    const target = this.tracker.value(parent.expression);
    if (target?.kind === "path") {
      if (KEYS_OF.test(target.path)) return hasFields;
      if (target.path === "global:Object.assign") return index === 0;
      if (ONLY_READ.test(target.path) || target.path === "global:Object.values") return false;
    }
    const uses = this.#usesOfArgument(target, index);
    return uses === null || depth >= MAX_FUNCTIONS || uses.some((use) => this.#parameterChanges(use, places, depth + 1));
  }

  #parameterChanges(use, places, depth) {
    let node = use;
    const given = [];
    while ((ts.isPropertyAccessExpression(node.parent) || ts.isElementAccessExpression(node.parent)) && node.parent.expression === node) {
      if (ts.isCallExpression(node.parent.parent) && node.parent.parent.expression === node.parent) break;
      node = node.parent;
      given.push(accessName(node));
    }
    if (isWriteTarget(node)) return places.some((place) => overlaps(given, place));
    if (given.length > 0) return false;
    const { parent } = node;
    if (ts.isBinaryExpression(parent)) return parent.operatorToken.kind === ts.SyntaxKind.InKeyword || parent.operatorToken.kind === ts.SyntaxKind.EqualsToken;
    if (ts.isCallExpression(parent) || ts.isNewExpression(parent) || ts.isPropertyAccessExpression(parent) || ts.isForInStatement(parent)) return this.#changes(node, places, depth);
    return ts.isVariableDeclaration(parent) && ts.isIdentifier(parent.name);
  }

  /** Every use of the parameter that gets this argument, or null if the function is not followed. */
  #usesOfArgument(target, index) {
    const parameter = target?.kind === "function" ? target.origin.parameters[index] : undefined;
    if (!parameter || parameter.dotDotDotToken) return null;
    // A pattern takes the fields out and leaves the object alone.
    if (!ts.isIdentifier(parameter.name)) return [];
    const symbol = this.tracker.checker.getSymbolAtLocation(parameter.name);
    return usesOf(this.tracker, parameter.getSourceFile(), symbol).filter((use) => use !== parameter.name);
  }

  // --- Escapes ---

  /** Expressions that take a part of a response with `keys` to a place the tracker cannot follow. */
  #escapes(matches, keys) {
    return this.nodes.filter((node) => {
      if (!ts.isExpression(node) || !isValuePosition(node)) return false;
      const value = this.tracker.value(node);
      if (!["response", "json"].includes(value?.kind) || !matches.has(value.origin)) return false;
      return (value.kind === "response" || holds(value.keys, keys)) && this.#leaves(node, value);
    });
  }

  #leaves(node, value) {
    const { parent } = node;
    if (ts.isAwaitExpression(parent) || ts.isParenthesizedExpression(parent)) return false; // judged as a whole
    if (ts.isCallExpression(parent) || ts.isNewExpression(parent)) return parent.arguments?.includes(node) === true && !this.#stays(parent, node);
    if (ts.isReturnStatement(parent) || (ts.isArrowFunction(parent) && parent.body === node)) return !this.#isFollowed(parent, value);
    if (ts.isBinaryExpression(parent)) {
      return parent.right === node && parent.operatorToken.kind === ts.SyntaxKind.EqualsToken && !ts.isIdentifier(parent.left);
    }
    if (ts.isPropertyAccessExpression(parent) && value.kind === "json" && parent.expression === node) return this.#isUnknownMethod(parent);
    if (ts.isSpreadAssignment(parent) || ts.isSpreadElement(parent)) return this.tracker.value(parent.parent)?.origin !== value.origin;
    return ts.isPropertyAssignment(parent) || ts.isArrayLiteralExpression(parent) || ts.isYieldExpression(parent) || ts.isJsxExpression(parent);
  }

  /** `rows.map(format)`, where the callback is not written here, or a method that is not followed. */
  #isUnknownMethod(access) {
    const call = access.parent;
    if (!ts.isCallExpression(call) || call.expression !== access) return false;
    const name = access.name.text;
    if (PROMISE_METHODS.has(name)) return name === "then" && call.arguments.length > 0 && !isFunction(call.arguments[0]);
    if (ARRAY_CALLBACKS.has(name)) return call.arguments.length > 0 && !isFunction(call.arguments[0]);
    return !SAME_VALUE.has(name) && !PLAIN_METHODS.has(name);
  }

  #stays(call, node) {
    const target = this.tracker.value(call.expression);
    if (target?.kind === "path") return target.path !== "global:Object.values" && (ONLY_READ.test(target.path) || KEYS_OF.test(target.path) && target.path !== "global:Object.entries" || target.path === "global:Object.assign" && call.arguments[0] === node);
    return false;
  }

  /** Every caller of the function that returns the data was found and holds this response. */
  #isFollowed(place, value) {
    let owner = place;
    while (owner && !ts.isFunctionLike(owner)) owner = owner.parent;
    if (!owner) return false;
    const call = owner.parent;
    if (ts.isCallExpression(call) && call.arguments.includes(owner) && ts.isPropertyAccessExpression(call.expression) && PROMISE_METHODS.has(call.expression.name.text)) return true;
    const callers = this.graph.callers(owner);
    return callers.length > 0 && callers.every((caller) => this.tracker.value(caller)?.origin === value.origin);
  }

  /** Reads of the same key from values nobody knows. True if there is one. */
  #unresolvedReads(change, keys) {
    let found = false;
    for (const node of this.nodes) {
      const isRead = ts.isPropertyAccessExpression(node) || ts.isElementAccessExpression(node);
      if (!isRead || accessName(node) !== keys.at(-1)) continue;
      if (this.tracker.value(node.expression) !== null || this.#hasOwnValue(node)) continue;
      const outer = accessName(node.expression);
      if (outer !== null && outer !== keys.at(-2)) continue;
      this.report(change, node, "possible", "The key matches, and the response is passed to code that is not followed", null);
      found = true;
    }
    return found;
  }

  /** A property of `this`, a local class or an SDK type is not a response field. */
  #hasOwnValue(node) {
    if (node.expression.kind === ts.SyntaxKind.ThisKeyword) return true;
    const symbol = ts.isPropertyAccessExpression(node) ? this.tracker.symbol(node.name) : undefined;
    return (symbol?.declarations ?? []).some((item) => !this.workspace.fileOf(item) || ts.isClassLike(item.parent));
  }
}

/** Who calls which local function. */
export class CallGraph {
  constructor(tracker, nodes) {
    this.tracker = tracker;
    this.nodes = nodes;
    this.found = null;
  }

  callers(node) {
    if (this.found === null) {
      this.found = new Map();
      for (const call of this.nodes.filter(ts.isCallExpression)) {
        const target = this.tracker.value(call.expression);
        if (target?.kind !== "function") continue;
        if (!this.found.has(target.origin)) this.found.set(target.origin, []);
        this.found.get(target.origin).push(call);
      }
    }
    return this.found.get(node) ?? [];
  }
}

/** The value of a node that reads one field: `x.a`, `x["a"]`, `{ a } = x` or `"a" in x`. */
export function readValue(tracker, node) {
  if (ts.isPropertyAccessExpression(node) || ts.isElementAccessExpression(node)) return tracker.value(node);
  if (ts.isBindingElement(node) && ts.isObjectBindingPattern(node.parent)) return node.dotDotDotToken ? null : tracker.binding(node);
  if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.InKeyword) {
    const owner = tracker.value(node.right);
    return owner?.kind === "json" ? tracker.child(owner, node.left) : null;
  }
  return null;
}

/** Names of properties and declarations are identifiers too, but they hold no value. */
function isValuePosition(node) {
  const { parent } = node;
  if (ts.isPropertyAccessExpression(parent)) return parent.expression === node;
  return !(parent.name === node || parent.propertyName === node) || ts.isShorthandPropertyAssignment(parent);
}

function accessName(node) {
  if (ts.isPropertyAccessExpression(node)) return node.name.text;
  if (ts.isElementAccessExpression(node)) return ts.isStringLiteralLike(node.argumentExpression) ? node.argumentExpression.text : COMPUTED;
  return null;
}
