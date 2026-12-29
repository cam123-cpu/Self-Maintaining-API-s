// Binding tracker: what does an expression hold? The TypeScript twin of backend/sma/scan/values.py.
//
// A value is { kind, path, origin, keys, hops, certain, typed }. `null` means unknown, for example an
// untyped parameter; kind "other" means known to be unrelated. `path` starts with the module, as in
// "openai:OpenAI().files". `typed` is true when the code gave a JSON value a declared type.
import { ts } from "./project.mjs";
import { requestKind } from "./httplibs.mjs";

export const MAX_HOPS = 2;
export const ELEMENT = "*";
export const COMPUTED = "?";

/** `wanted` comes from a change, where "*" is any array element or map value. `list.length` is neither. */
export const fitsKeys = (given, wanted) =>
  given.length === wanted.length && given.every((key, index) => key === wanted[index] || (wanted[index] === ELEMENT && !(key in Array.prototype)));
const MAX_DEPTH = 40;
const MAX_CALLS = 2;
const OTHER = { kind: "other", path: "", origin: null, keys: [], hops: 0, certain: true, typed: false };
export const ITEM_CALLBACKS = new Set(["map", "forEach", "filter", "find", "some", "every", "flatMap", "findLast"]);
const SAME_ARRAY = new Set(["filter", "slice", "reverse", "toReversed", "sort", "toSorted"]);
const ONE_ITEM = new Set(["find", "findLast", "at", "pop", "shift"]);
const TWO_ITEMS = new Set(["sort", "toSorted"]);
const REDUCERS = new Set(["reduce", "reduceRight"]);
export const ARRAY_CALLBACKS = new Set([...ITEM_CALLBACKS, ...TWO_ITEMS, ...REDUCERS]);
/** Methods whose result is followed. */
export const SAME_VALUE = new Set([...SAME_ARRAY, ...ONE_ITEM]);
const COPIES = new Set(["global:structuredClone", "global:Array.from"]);

const pathValue = (path) => ({ ...OTHER, kind: "path", path });
export const isExact = (value) => value.certain && value.hops <= MAX_HOPS;
export const isFunction = (node) => ts.isFunctionLike(node) && node.body !== undefined;

export class Tracker {
  constructor(workspace) {
    this.workspace = workspace;
    this.checker = workspace.checker;
    this.cache = new Map();
    this.active = new Set();
    this.calls = 0;
    this.cuts = 0;
    this.writes = new Map();
    this.additions = new Map(); // `url += "/payments"`
    for (const file of workspace.files.values()) this.#collectWrites(file.source);
  }

  /** The symbol of a name, after following imports. */
  symbol(node) {
    const symbol = this.checker.getSymbolAtLocation(node);
    return symbol && symbol.flags & ts.SymbolFlags.Alias ? this.checker.getAliasedSymbol(symbol) : symbol;
  }

  value(node) {
    if (this.cache.has(node)) return this.cache.get(node);
    if (this.active.has(node) || this.active.size > MAX_DEPTH) {
      this.cuts += 1;
      return null;
    }
    const cuts = this.cuts;
    this.active.add(node);
    let result;
    try {
      result = this.#evaluate(node);
    } finally {
      this.active.delete(node);
    }
    // A result that was cut short depends on where the evaluation started.
    if (this.active.size === 0 || cuts === this.cuts) this.cache.set(node, result);
    return result;
  }

  /** The expressions a name or property can hold, or null if one of them cannot be seen. */
  definitions(node) {
    if (!ts.isIdentifier(node) && !ts.isPropertyAccessExpression(node)) return null;
    return this.#symbolDefinitions(this.symbol(ts.isIdentifier(node) ? node : node.name));
  }

  #symbolDefinitions(symbol) {
    const found = [];
    for (const declaration of symbol?.declarations ?? []) {
      if (!this.workspace.fileOf(declaration)) return null;
      if (ts.isShorthandPropertyAssignment(declaration)) {
        const inner = this.#symbolDefinitions(this.checker.getShorthandAssignmentValueSymbol(declaration));
        if (inner === null) return null;
        found.push(...inner);
      } else if (ts.isBindingElement(declaration)) {
        const inner = this.#symbolDefinitions(this.#boundProperty(declaration));
        if (inner === null) return null;
        found.push(...inner);
      } else if (
        ts.isVariableDeclaration(declaration) || ts.isPropertyDeclaration(declaration) ||
        ts.isPropertyAssignment(declaration) || ts.isEnumMember(declaration)
      ) {
        if (declaration.initializer) found.push(declaration.initializer);
      } else if (!ts.isBinaryExpression(declaration) && !ts.isPropertyAccessExpression(declaration)) return null;
    }
    for (const write of this.writes.get(symbol) ?? []) {
      if (write === null) return null;
      if (!found.includes(write)) found.push(write);
    }
    return found.length > 0 ? found : null;
  }

  /** For `const { a } = require("./config")`: the property `a` of the exported object. */
  #boundProperty(element) {
    if (!ts.isObjectBindingPattern(element.parent) || element.initializer || element.dotDotDotToken) return undefined;
    const owner = element.parent.parent;
    if (!ts.isVariableDeclaration(owner) || !owner.initializer) return undefined;
    const name = element.propertyName ?? element.name;
    return ts.isIdentifier(name) ? this.checker.getTypeAtLocation(owner.initializer).getProperty(name.text) : undefined;
  }

  /** What a function returns: expressions, or null if there are none or they cannot be seen. */
  returned(node) {
    if (node.asteriskToken) return null;
    if (!ts.isBlock(node.body)) return [node.body];
    const found = [];
    const visit = (child) => {
      if (ts.isReturnStatement(child) && child.expression) found.push(child.expression);
      if (!ts.isFunctionLike(child) && !ts.isClassLike(child)) ts.forEachChild(child, visit);
    };
    ts.forEachChild(node.body, visit);
    const useful = found.filter((item) => !isNothing(item));
    return useful.length > 0 ? useful : null;
  }

  child(owner, key) {
    let name = COMPUTED;
    if (ts.isStringLiteralLike(key)) name = key.text;
    else if (ts.isNumericLiteral(key)) name = ELEMENT;
    return { ...owner, own: undefined, keys: [...owner.keys, name] };
  }

  /** All agree: that value. Some differ: the one from a changed package, or else the first; no longer certain. */
  #merge(values) {
    const known = values.filter((value) => value && value.kind !== "other");
    if (known.length === 0) return values.length > 0 && values.every(Boolean) ? OTHER : null;
    const first = known.find((value) => this.workspace.changedModules.has(value.path.split(":", 1)[0])) ?? known[0];
    const same = known.length === values.length && known.every((value) => agree(value, first));
    return {
      ...first,
      origin: known.every((value) => value.origin === first.origin) ? first.origin : null,
      hops: Math.max(...known.map((value) => value.hops)),
      certain: same && known.every((value) => value.certain),
      typed: known.some((value) => value.typed),
    };
  }

  // --- Expressions ---

  #evaluate(node) {
    if (ts.isIdentifier(node)) return this.#identifier(node);
    if (node.kind === ts.SyntaxKind.ThisKeyword) return null;
    if (ts.isPropertyAccessExpression(node)) return this.#property(node);
    if (ts.isElementAccessExpression(node)) return this.#element(node);
    if (ts.isCallExpression(node)) return this.#call(node);
    if (ts.isNewExpression(node)) return called(this.value(node.expression), node);
    if (ts.isAwaitExpression(node) || ts.isParenthesizedExpression(node) || ts.isNonNullExpression(node)) {
      return this.value(node.expression);
    }
    if (ts.isAsExpression(node) || ts.isSatisfiesExpression(node) || ts.isTypeAssertionExpression(node)) {
      return withType(this.value(node.expression), node.type);
    }
    if (ts.isConditionalExpression(node)) return this.#merge([this.value(node.whenTrue), this.value(node.whenFalse)]);
    if (ts.isBinaryExpression(node)) {
      const kind = node.operatorToken.kind;
      if (kind === ts.SyntaxKind.EqualsToken || kind === ts.SyntaxKind.CommaToken) return this.value(node.right);
      if (kind === ts.SyntaxKind.BarBarToken || kind === ts.SyntaxKind.QuestionQuestionToken) {
        return isEmptyObject(node.right) ? this.value(node.left) : this.#merge([this.value(node.left), this.value(node.right)]);
      }
      return OTHER;
    }
    if (isFunction(node)) return { ...OTHER, kind: "function", origin: node };
    if (ts.isObjectLiteralExpression(node)) return this.#object(node);
    if (ts.isArrayLiteralExpression(node)) return this.#array(node);
    if (ts.isLiteralExpression(node) || ts.isTemplateExpression(node)) {
      return OTHER;
    }
    return null;
  }

  /** `{ ...data, seen: true }` has the fields of `data`, except for the ones that are written after it. */
  #object(node) {
    const spreads = node.properties.filter(ts.isSpreadAssignment).map((item) => this.value(item.expression));
    if (spreads.every((value) => value?.kind === "other")) return OTHER;
    if (spreads.length !== 1 || spreads[0]?.kind !== "json") return null;
    const own = new Set(node.properties.filter((item) => item.name).map((item) => item.name.text ?? COMPUTED));
    return { ...spreads[0], certain: false, own };
  }

  #array(node) {
    const values = node.elements.map((item) => this.value(ts.isSpreadElement(item) ? item.expression : item));
    if (node.elements.length === 1 && ts.isSpreadElement(node.elements[0])) return values[0];
    return values.every((value) => value?.kind === "other") ? OTHER : null;
  }

  #identifier(node) {
    if (node.text === "undefined") return OTHER;
    const symbol = this.checker.getSymbolAtLocation(node);
    if (!symbol?.declarations?.length) return node.text === "require" ? null : pathValue(`global:${node.text}`);
    return this.symbolValue(symbol);
  }

  symbolValue(symbol) {
    const values = [];
    for (const declaration of symbol.declarations ?? []) {
      if (!this.workspace.fileOf(declaration)) {
        const isGlobal = this.workspace.program.isSourceFileDefaultLibrary(declaration.getSourceFile());
        return isGlobal ? pathValue(`global:${symbol.name}`) : null;
      }
      const value = this.#declared(declaration, symbol);
      if (value !== undefined) values.push(value);
    }
    for (const write of this.writes.get(symbol) ?? []) {
      if (write === null) values.push(null);
      else if (!isNothing(write)) values.push(hop(this.value(write)));
    }
    return this.#merge(values);
  }

  /** `undefined` means that this declaration holds no value yet. */
  #declared(node, symbol) {
    const imported = this.#imported(node, symbol);
    if (imported !== undefined) return imported;
    if (ts.isVariableDeclaration(node)) {
      const parent = node.parent.parent;
      if (ts.isForOfStatement(parent)) return hop(this.#items(this.value(parent.expression)));
      if (!node.initializer || isNothing(node.initializer)) return node.type ? (this.#annotated(node.type) ?? undefined) : undefined;
      const value = hop(this.value(node.initializer));
      return value ? withType(value, node.type) : this.#annotated(node.type);
    }
    if (ts.isBindingElement(node)) return this.binding(node);
    if (ts.isParameter(node)) return this.#parameter(node);
    if (ts.isPropertyDeclaration(node)) {
      if (node.initializer && !isNothing(node.initializer)) return hop(this.value(node.initializer));
      return node.type ? (this.#annotated(node.type) ?? undefined) : undefined;
    }
    if (ts.isPropertyAssignment(node)) return hop(this.value(node.initializer));
    if (ts.isShorthandPropertyAssignment(node)) {
      const value = this.checker.getShorthandAssignmentValueSymbol(node);
      return value ? this.symbolValue(value) : null;
    }
    if (isFunction(node)) return ts.isGetAccessor(node) ? this.#result(node, true) : { ...OTHER, kind: "function", origin: node };
    if (ts.isClassLike(node)) return this.#inherited(node);
    if (ts.isBinaryExpression(node) || ts.isPropertyAccessExpression(node)) return undefined;
    return null;
  }

  #imported(node, symbol) {
    let module;
    let name;
    if (ts.isImportClause(node)) [module, name] = [node.parent.moduleSpecifier.text, "default"];
    else if (ts.isNamespaceImport(node)) [module, name] = [node.parent.parent.moduleSpecifier.text, "*"];
    else if (ts.isImportSpecifier(node)) {
      [module, name] = [node.parent.parent.parent.moduleSpecifier.text, (node.propertyName ?? node.name).text];
    } else if (ts.isImportEqualsDeclaration(node) && ts.isExternalModuleReference(node.moduleReference)) {
      [module, name] = [node.moduleReference.expression.text, "default"];
    } else return undefined;
    const target = this.checker.getAliasedSymbol(symbol);
    const local = target.declarations?.some((item) => this.workspace.fileOf(item));
    if (local) return name === "*" ? { ...OTHER, kind: "namespace" } : this.symbolValue(target);
    return isLocalModule(module) ? null : pathValue(`${module}:${name}`);
  }

  /** The value of `{ name }` in a destructuring pattern. */
  binding(element) {
    const owner = element.parent.parent;
    const base = ts.isBindingElement(owner) ? this.binding(owner) : this.#patternSource(owner);
    if (!base) return null;
    // `const { id, ...rest } = data`: `rest` has the other fields.
    if (element.dotDotDotToken) return base.kind === "json" ? hop({ ...base, certain: false }) : null;
    if (!ts.isObjectBindingPattern(element.parent)) return hop(this.#items(base));
    const name = element.propertyName ?? element.name;
    if (!ts.isIdentifier(name) && !ts.isStringLiteral(name)) return null;
    return hop(this.#member(base, name.text));
  }

  #patternSource(owner) {
    if (ts.isParameter(owner)) return this.#parameter(owner);
    if (!ts.isVariableDeclaration(owner)) return null;
    if (ts.isForOfStatement(owner.parent.parent)) return this.#items(this.value(owner.parent.parent.expression));
    return owner.initializer ? withType(this.value(owner.initializer), owner.type) : null;
  }

  #parameter(node) {
    const owner = node.parent;
    const call = owner.parent;
    const place = owner.parameters.indexOf(node);
    if (ts.isCallExpression(call) && call.arguments[0] === owner && ts.isPropertyAccessExpression(call.expression)) {
      const name = call.expression.name.text;
      if ((REDUCERS.has(name) && place === 1) || (TWO_ITEMS.has(name) && place < 2)) {
        const items = this.#items(this.value(call.expression.expression));
        if (items) return hop(withType(items, node.type));
      }
    }
    if (place === 0 && ts.isCallExpression(call) && call.arguments[0] === owner) {
      if (ts.isPropertyAccessExpression(call.expression)) {
        const receiver = this.value(call.expression.expression);
        const name = call.expression.name.text;
        const isData = receiver && ["json", "response"].includes(receiver.kind);
        if (isData && name === "then") return hop(withType(receiver, node.type));
        if (receiver?.kind === "json" && ITEM_CALLBACKS.has(name)) return hop(withType(this.#items(receiver), node.type));
      }
    }
    return node.type ? this.#annotated(node.type) : null;
  }

  /** An instance of the class that a type annotation names. */
  #annotated(type) {
    if (!type) return null;
    if (ts.isUnionTypeNode(type)) {
      const parts = type.types.filter((item) => !["null", "undefined"].includes(item.getText()));
      return parts.length === 1 ? this.#annotated(parts[0]) : null;
    }
    if (!ts.isTypeReferenceNode(type)) return null;
    const owner = this.entity(type.typeName);
    return owner?.kind === "path" ? { ...owner, path: `${owner.path}()` } : null;
  }

  /** A name in a type position, such as `Stripe.ErrorType`. */
  entity(name) {
    if (ts.isIdentifier(name)) {
      const symbol = this.checker.getSymbolAtLocation(name);
      return symbol ? this.symbolValue(symbol) : null;
    }
    const base = this.entity(name.left);
    return base && this.#member(base, name.right.text);
  }

  #property(node) {
    const base = this.value(node.expression);
    if (base && ["path", "json", "response", "raw"].includes(base.kind)) return this.#member(base, node.name.text);
    const symbol = this.symbol(node.name);
    if (symbol?.declarations?.some((item) => this.workspace.fileOf(item))) return this.symbolValue(symbol);
    return base && base.kind !== "function" ? base.kind === "namespace" ? null : OTHER : null;
  }

  #member(base, name) {
    if (base.kind === "path") {
      if (base.path.endsWith(":*")) return { ...base, path: `${base.path.slice(0, -1)}${name}` };
      return { ...base, path: `${base.path}.${name}` };
    }
    if (base.kind === "json") return base.own?.has(name) ? OTHER : { ...base, own: undefined, keys: [...base.keys, name] };
    if (base.kind === "response") return name === "data" && base.isAxios ? { ...base, kind: "json" } : { ...OTHER };
    return null;
  }

  #element(node) {
    const base = this.value(node.expression);
    if (!base) return null;
    if (base.kind === "json") return this.child(base, node.argumentExpression);
    if (!ts.isStringLiteralLike(node.argumentExpression)) return null;
    return this.#member(base, node.argumentExpression.text);
  }

  #items(value) {
    return value?.kind === "json" ? { ...value, own: undefined, keys: [...value.keys, ELEMENT] } : null;
  }

  #call(node) {
    const callee = node.expression;
    if (ts.isIdentifier(callee) && callee.text === "require" && node.arguments.length === 1 && ts.isStringLiteralLike(node.arguments[0])) {
      const module = node.arguments[0].text;
      return isLocalModule(module) ? null : pathValue(`${module}:default`);
    }
    if (ts.isPropertyAccessExpression(callee)) {
      const special = this.#methodCall(node, callee);
      if (special !== undefined) return special;
    }
    const target = this.value(callee);
    if (!target) return null;
    if (target.kind === "function") {
      const result = this.#result(target.origin);
      return result && { ...result, certain: result.certain && target.certain };
    }
    if (target.kind !== "path") return target.kind === "other" ? OTHER : null;
    if (target.path === "global:JSON.parse" && node.arguments.length === 1) {
      const body = this.value(node.arguments[0]);
      return body?.kind === "raw" ? { ...body, kind: "json" } : body && OTHER;
    }
    if (COPIES.has(target.path) && node.arguments.length === 1) return this.value(node.arguments[0]);
    const request = requestKind(target.path);
    if (!request) return called(target, node);
    const typed = (node.typeArguments ?? []).some(isDeclaredType);
    return { ...OTHER, kind: "response", path: target.path, origin: node, certain: isExact(target), typed, isAxios: request.isAxios };
  }

  #methodCall(node, callee) {
    const owner = this.value(callee.expression);
    const name = callee.name.text;
    if (!owner || !["response", "json", "raw"].includes(owner.kind)) return undefined;
    if (name === "then") return node.arguments[0] ? this.#callback(node.arguments[0], owner) : owner;
    if (name === "catch" || name === "finally") return owner;
    if (owner.kind === "response") {
      if (name === "json" && !owner.isAxios) return { ...owner, kind: "json", typed: owner.typed || (node.typeArguments ?? []).some(isDeclaredType) };
      if (name === "clone") return owner;
      return name === "text" ? { ...owner, kind: "raw" } : OTHER;
    }
    if (owner.kind === "json") {
      if (SAME_ARRAY.has(name)) return owner;
      if (ONE_ITEM.has(name)) return this.#items(owner);
    }
    return null;
  }

  #callback(node) {
    const target = isFunction(node) ? { origin: node } : this.value(node);
    return target?.origin && isFunction(target.origin) ? this.#result(target.origin, true) : null;
  }

  /** What a local function returns, at most MAX_CALLS functions deep. */
  #result(node, sameHop = false) {
    if (this.calls >= MAX_CALLS) {
      this.cuts += 1;
      return null;
    }
    const expressions = this.returned(node);
    if (expressions === null) return null;
    this.calls += 1;
    try {
      const value = this.#merge(expressions.map((item) => this.value(item)));
      return declared(sameHop ? value : hop(value), node.type);
    } finally {
      this.calls -= 1;
    }
  }

  /** A local class that extends an SDK class counts as that class. */
  #inherited(node) {
    const heritage = node.heritageClauses?.find((clause) => clause.token === ts.SyntaxKind.ExtendsKeyword);
    return heritage ? this.value(heritage.types[0].expression) : { ...OTHER };
  }

  // --- Writes ---

  #collectWrites(source) {
    const add = (target, value) => {
      const name = ts.isPropertyAccessExpression(target) ? target.name : target;
      if (!ts.isIdentifier(name)) return;
      const symbol = this.symbol(name);
      if (!symbol) return;
      if (!this.writes.has(symbol)) this.writes.set(symbol, []);
      this.writes.get(symbol).push(value);
    };
    const visit = (node) => {
      if (ts.isBinaryExpression(node)) {
        const kind = node.operatorToken.kind;
        if (kind === ts.SyntaxKind.EqualsToken) {
          if (ts.isObjectLiteralExpression(node.left) || ts.isArrayLiteralExpression(node.left)) {
            for (const name of identifiersIn(node.left)) add(name, null);
          } else add(node.left, node.right);
        } else if (kind > ts.SyntaxKind.EqualsToken && kind <= ts.SyntaxKind.LastAssignment) {
          add(node.left, null);
          if (kind === ts.SyntaxKind.PlusEqualsToken && ts.isIdentifier(node.left)) {
            const symbol = this.symbol(node.left);
            this.additions.set(symbol, [...(this.additions.get(symbol) ?? []), node]);
          }
        }
      } else if (ts.isPrefixUnaryExpression(node) || ts.isPostfixUnaryExpression(node)) {
        if (node.operator === ts.SyntaxKind.PlusPlusToken || node.operator === ts.SyntaxKind.MinusMinusToken) add(node.operand, null);
      } else if ((ts.isForOfStatement(node) || ts.isForInStatement(node)) && !ts.isVariableDeclarationList(node.initializer)) {
        add(node.initializer, null);
      }
      ts.forEachChild(node, visit);
    };
    visit(source);
  }
}

function identifiersIn(node) {
  const found = [];
  const visit = (child) => {
    if (ts.isIdentifier(child)) found.push(child);
    ts.forEachChild(child, visit);
  };
  visit(node);
  return found;
}

function called(target, node) {
  if (!target || target.kind !== "path") return target?.kind === "other" ? OTHER : null;
  return { ...target, path: `${target.path}()`, origin: node };
}

const hop = (value) => (value ? { ...value, hops: value.hops + 1 } : null);
const isLocalModule = (name) => name.startsWith(".") || name.startsWith("/");
const isEmptyObject = (node) => ts.isObjectLiteralExpression(node) && node.properties.length === 0;
export const isNothing = (node) =>
  node.kind === ts.SyntaxKind.NullKeyword || (ts.isIdentifier(node) && node.text === "undefined");

function isDeclaredType(type) {
  if (type.kind === ts.SyntaxKind.AnyKeyword || type.kind === ts.SyntaxKind.UnknownKeyword) return false;
  return type.getText() !== "const";
}

function withType(value, type) {
  return value && type && isDeclaredType(type) ? { ...value, typed: true } : value;
}

/** A function that says it returns `Promise<Payment>` gives its JSON a type, as a cast would. */
function declared(value, type) {
  if (value?.kind !== "json" || !type) return value;
  const isPromise = ts.isTypeReferenceNode(type) && type.typeName.getText() === "Promise" && type.typeArguments?.length === 1;
  return withType(value, isPromise ? type.typeArguments[0] : type);
}

/** Two clients made by different calls have the same type; two responses are not the same data. */
function agree(value, other) {
  if (value.kind !== other.kind || value.path !== other.path) return false;
  return value.kind === "path" || (value.origin === other.origin && value.keys.join("\0") === other.keys.join("\0"));
}
