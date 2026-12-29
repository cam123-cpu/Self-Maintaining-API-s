// Raw HTTP calls: method, URL, headers and body, folded as far as the code shows them.
import { isAxiosClient, requestKind } from "./httplibs.mjs";
import { variableSymbol } from "./names.mjs";
import { ts } from "./project.mjs";
import { isFunction, isNothing } from "./values.mjs";

/** One unknown part of a folded string. Shown as `{}` in replies. */
export const UNKNOWN = "\0";
const MAX_FOLD = 12;
// A URL is never longer. Constants that are made of each other would grow without end.
const MAX_TEXT = 8000;
const MAX_STEPS = 5000;

const known = (text, certain = true) => ({ text, certain });
export const show = (url) => url.replaceAll(UNKNOWN, "{}");
const withoutQuery = (url) => url.split(/[?#]/, 1)[0];

export class HttpReader {
  constructor(tracker) {
    this.tracker = tracker;
    this.calls = new Map();
    this.bound = [];
    this.folded = new Map();
    this.cuts = 0; // results that depend on how deep the folding was, and are not kept
    this.steps = 0;
  }

  /** Describes a call whose value is a response. */
  call(node) {
    if (!this.calls.has(node)) this.calls.set(node, this.#describe(node));
    return this.calls.get(node);
  }

  #describe(node) {
    const target = this.tracker.value(node.expression);
    const kind = requestKind(target.path);
    // `fetch(new Request(url, init))` has its arguments one level deeper.
    const request = kind.isAxios ? null : this.#requestObject(node.arguments[0]);
    const given = [...(request?.arguments ?? node.arguments)];
    const hiddenFrom = given.findIndex((item) => ts.isSpreadElement(item));
    const isOpen = hiddenFrom >= 0;
    // Arguments before `...rest` have a known place.
    const [first, second, third] = isOpen ? given.slice(0, hiddenFrom) : given;
    let url = kind.urlFirst || !kind.isAxios ? first : undefined;
    let config = second;
    let body;
    if (kind.isAxios && !kind.urlFirst) {
      const isConfig = first && this.objects(first) !== null;
      [url, config] = isConfig ? [undefined, first] : [first, second];
    }
    if (kind.hasBody) [body, config] = [second, third];
    const options = this.#options(config);
    url ??= options.get("url");
    body ??= options.get(kind.isAxios ? "data" : "body");
    options.complete &&= !isOpen && (request === null || node.arguments.length === 1);
    let folded = url ? this.fold(url) : known(UNKNOWN, false);
    const headers = [options.get("headers")];
    const client = target.origin && ts.isCallExpression(target.origin) && isAxiosClient(target.path.replace(/\(\)\.\w+$/, "()"))
      ? this.#options(target.origin.arguments[0])
      : null;
    if (client) {
      headers.push(client.get("headers"));
      const base = client.get("baseURL");
      if (base && !/^https?:\/\//.test(folded.text)) {
        const prefix = this.fold(base);
        folded = known(`${prefix.text.replace(/\/+$/, "")}/${folded.text.replace(/^\/+/, "")}`, prefix.certain && folded.certain);
      }
    }
    return {
      node,
      request,
      isOpen,
      urlNode: url,
      isAxios: kind.isAxios,
      method: kind.method ?? this.#method(options),
      url: folded,
      headers: headers.filter(Boolean),
      headersKnown: !client && (options.complete || options.has("headers")),
      params: options.get("params"),
      paramsKnown: options.complete || options.has("params"),
      body,
      bodyKnown: Boolean(body) || options.complete,
    };
  }

  #requestObject(node) {
    const made = node && !ts.isSpreadElement(node) ? this.tracker.value(node) : null;
    return made?.path === "global:Request()" && made.origin ? made.origin : null;
  }

  #method(options) {
    const given = options.get("method");
    if (!given) return options.complete ? "GET" : null;
    const folded = this.fold(given);
    return folded.certain && !folded.text.includes(UNKNOWN) ? folded.text.toUpperCase() : null;
  }

  /** Literal keys of an options object. `complete` is false when a key may be hidden. */
  #options(node) {
    const found = new Map();
    found.complete = !node;
    const objects = node ? this.objects(node) : null;
    if (objects?.length === 1) {
      found.complete = true;
      for (const item of objects[0].properties) {
        const name = propertyName(item);
        if (name === null) {
          found.complete = false;
          continue;
        }
        found.set(name, ts.isShorthandPropertyAssignment(item) ? item.name : (item.initializer ?? item.name));
      }
    }
    return found;
  }

  // --- Folding strings ---

  fold(node, depth = 0) {
    if (depth === 0) this.steps = 0;
    const isFree = this.bound.length === 0;
    if (isFree && this.folded.has(node)) return this.folded.get(node);
    this.steps += 1;
    if (depth > MAX_FOLD || this.steps > MAX_STEPS) {
      this.cuts += 1;
      return known(UNKNOWN, this.steps <= MAX_STEPS);
    }
    const { cuts } = this;
    let result = this.#fold(node, depth);
    if (result.text.length > MAX_TEXT) result = known(UNKNOWN, false);
    if (isFree && cuts === this.cuts) this.folded.set(node, result);
    return result;
  }

  #fold(node, depth) {
    if (ts.isStringLiteralLike(node)) return known(node.text);
    const next = (item) => this.fold(item, depth + 1);
    if (ts.isParenthesizedExpression(node) || ts.isAsExpression(node) || ts.isNonNullExpression(node) || ts.isSatisfiesExpression(node)) {
      return next(node.expression);
    }
    if (ts.isTemplateExpression(node)) {
      const parts = [known(node.head.text)];
      for (const span of node.templateSpans) parts.push(next(span.expression), known(span.literal.text));
      return concat(parts);
    }
    if (ts.isBinaryExpression(node)) {
      const kind = node.operatorToken.kind;
      if (kind === ts.SyntaxKind.PlusToken) return concat([next(node.left), next(node.right)]);
      if (kind === ts.SyntaxKind.BarBarToken || kind === ts.SyntaxKind.QuestionQuestionToken) return known(next(node.right).text, false);
      return known(UNKNOWN);
    }
    if (ts.isIdentifier(node) || ts.isPropertyAccessExpression(node)) return this.#constant(node, depth);
    if (ts.isNewExpression(node) && ts.isIdentifier(node.expression) && node.expression.text === "URL") return this.#newUrl(node, depth);
    if (ts.isCallExpression(node)) return this.#foldCall(node, depth);
    return known(UNKNOWN);
  }

  #constant(node, depth) {
    if (ts.isPropertyAccessExpression(node) && node.name.text === "href") return this.fold(node.expression, depth + 1);
    const found = this.tracker.definitions(node);
    if (!found) return this.#extended(node, depth) ?? this.#boundParameter(node, depth);
    const values = found.filter((item) => !isNothing(item)).map((item) => this.fold(item, depth + 1));
    if (values.length > 0 && values.every((value) => value.text === values[0].text)) {
      return known(values[0].text, values.every((value) => value.certain));
    }
    // Of several values, those that lead to the API are the ones to report.
    const bases = this.tracker.workspace.baseUrls.map((item) => item.replace(/\/+$/, ""));
    const ours = [...new Set(values.map((value) => value.text))].filter((text) => bases.some((base) => text.startsWith(base)));
    return known(ours.length === 1 ? ours[0] : commonPrefix(ours) + UNKNOWN, false);
  }

  /** `let url = BASE` and later `url += "/payments"`. Not certain: the second line may not run. */
  #extended(node, depth) {
    const symbol = ts.isIdentifier(node) ? this.tracker.symbol(node) : undefined;
    const added = this.tracker.additions.get(symbol) ?? [];
    const [declaration] = symbol?.declarations ?? [];
    if (added.length === 0 || this.tracker.writes.get(symbol).length !== added.length || !declaration?.initializer) return null;
    if (added.some((item) => item.getSourceFile() !== node.getSourceFile() || item.getStart() > node.getStart())) return null;
    const parts = [declaration.initializer, ...added.map((item) => item.right)].map((item) => this.fold(item, depth + 1));
    return known(concat(parts).text, false);
  }

  /** The text of `node` inside a local function that is called like this, or null if an argument is hidden. */
  foldForCaller(node, owner, call) {
    if (call.arguments.some(ts.isSpreadElement)) return null;
    this.bound.push(new Map(owner.parameters.map((item, index) => [item, call.arguments[index]])));
    try {
      return { ...this.fold(node), certain: false };
    } finally {
      this.bound.pop();
    }
  }

  #newUrl(node, depth) {
    const [first, base] = node.arguments ?? [];
    if (!first) return known(UNKNOWN);
    const path = this.fold(first, depth + 1);
    if (!base) return path;
    const folded = this.fold(base, depth + 1);
    if (folded.text.includes(UNKNOWN) || !URL.canParse(folded.text)) return known(UNKNOWN);
    const marked = path.text.replaceAll(UNKNOWN, "sma-unknown-part");
    return known(new URL(marked, folded.text).href.replaceAll("sma-unknown-part", UNKNOWN), path.certain && folded.certain);
  }

  #foldCall(node, depth) {
    const callee = node.expression;
    if (ts.isIdentifier(callee) && callee.text === "String" && node.arguments.length === 1) return this.fold(node.arguments[0], depth + 1);
    if (ts.isPropertyAccessExpression(callee) && callee.name.text === "toString") return this.fold(callee.expression, depth + 1);
    const target = this.tracker.value(callee);
    if (target?.kind !== "function") return known(UNKNOWN);
    // A URL helper such as `url("/payments")`: one local function with one returned expression.
    const returned = this.tracker.returned(target.origin);
    if (returned?.length !== 1 || node.arguments.some((item) => ts.isSpreadElement(item))) return known(UNKNOWN);
    const values = new Map(target.origin.parameters.map((item, index) => [item, node.arguments[index]]));
    this.bound.push(values);
    try {
      return this.fold(returned[0], depth + 1);
    } finally {
      this.bound.pop();
    }
  }

  #boundParameter(node, depth) {
    const declaration = ts.isIdentifier(node) ? this.tracker.symbol(node)?.declarations?.[0] : undefined;
    const argument = this.bound.at(-1)?.get(declaration);
    if (!argument) return known(UNKNOWN);
    const values = this.bound.pop();
    try {
      return this.fold(argument, depth + 1);
    } finally {
      this.bound.push(values);
    }
  }

  // --- Object literals ---

  /** The object literals an expression can be, or null if one of them cannot be seen. */
  objects(node, depth = 0) {
    if (ts.isObjectLiteralExpression(node)) return [node];
    if (depth > MAX_FOLD) return null;
    if (ts.isParenthesizedExpression(node) || ts.isAsExpression(node) || ts.isSatisfiesExpression(node)) return this.objects(node.expression, depth + 1);
    let found = null;
    if (ts.isIdentifier(node) || ts.isPropertyAccessExpression(node)) found = this.tracker.definitions(node);
    else if (ts.isCallExpression(node)) {
      const target = this.tracker.value(node.expression);
      if (target?.kind === "function" && isFunction(target.origin)) found = this.tracker.returned(target.origin);
    }
    if (!found) return null;
    const result = found.map((item) => this.objects(item, depth + 1));
    return result.every(Boolean) ? result.flat() : null;
  }

  /** The body in `{ method: "POST", body: JSON.stringify(x) }`, or null when the object is no list of options. */
  bodyOfOptions(object) {
    const item = object.properties.find((entry) => ["body", "json", "data"].includes(propertyName(entry)));
    return item ? jsonArgument(item.initializer ?? item.name) : null;
  }

  keysOf(node) {
    const [object, ...more] = this.objects(node) ?? [];
    const keys = [];
    const complete = object !== undefined && more.length === 0 && this.#collect(object, [], keys);
    return { keys, complete };
  }

  /** Full paths to the literal keys of the request body. */
  bodyKeys(call) {
    if (!call.body) return { keys: [], complete: call.bodyKnown };
    const body = jsonArgument(call.body);
    const { keys, complete } = this.keysOf(body);
    return { keys, complete: complete && !this.#isChanged(body) };
  }

  /** A body in a variable may get more keys after it was made: `body.x = 1`. */
  #isChanged(body) {
    if (ts.isObjectLiteralExpression(body)) return false;
    if (!ts.isIdentifier(body)) return true;
    const symbol = this.tracker.symbol(body);
    return usesOf(this.tracker, body.getSourceFile(), symbol).some((use) => {
      if (use === body || ts.isVariableDeclaration(use.parent)) return false;
      return !isPlainRead(use);
    });
  }

  #collect(node, prefix, keys) {
    if (ts.isArrayLiteralExpression(node)) {
      const results = node.elements.map((item) => !ts.isSpreadElement(item) && this.#collect(item, [...prefix, "*"], keys));
      return results.every(Boolean);
    }
    if (!ts.isObjectLiteralExpression(node)) return true;
    let complete = true;
    for (const item of node.properties) {
      const name = propertyName(item);
      if (name === null) {
        complete = false;
        continue;
      }
      const path = [...prefix, name];
      if (!keys.some((key) => key.join("\0") === path.join("\0"))) keys.push(path);
      if (ts.isPropertyAssignment(item)) complete = this.#collect(item.initializer, path, keys) && complete;
    }
    return complete;
  }

  query(call) {
    const text = call.url.text.split("#", 1)[0].split("?").slice(1).join("?");
    const names = text.split("&").filter(Boolean).map((part) => part.split("=", 1)[0]);
    const keys = names.filter((name) => !name.includes(UNKNOWN));
    let complete = keys.length === names.length && call.paramsKnown && !hasOpenEnd(withoutQuery(call.url.text));
    if (call.params) {
      const object = ts.isObjectLiteralExpression(call.params) ? call.params : null;
      const found = object ? object.properties.map(propertyName) : [null];
      keys.push(...found.filter((name) => name !== null));
      complete = complete && !found.includes(null);
    }
    return { keys, complete };
  }

  /** Header names in lower case. An axios instance can hold headers that are set elsewhere. */
  headerNames(call) {
    const names = new Set();
    const collect = (node, depth = 0) => {
      const objects = depth > MAX_FOLD ? null : this.objects(node);
      if (!objects) return false;
      let complete = true;
      for (const item of objects.flatMap((object) => [...object.properties])) {
        const name = propertyName(item);
        if (name !== null) names.add(name.toLowerCase());
        else complete = ts.isSpreadAssignment(item) && collect(item.expression, depth + 1) && complete;
      }
      return complete;
    };
    const results = call.headers.map((node) => collect(node));
    return { names, complete: call.headersKnown && results.every(Boolean) };
  }

  // --- Matching ---

  /** The path below a base URL. `hostKnown` is false for a relative URL or an unknown host. */
  splitBase(text) {
    const url = withoutQuery(text);
    for (const item of this.tracker.workspace.baseUrls) {
      const base = item.replace(/\/+$/, "");
      const rest = url.slice(base.length);
      if (lowerHost(url.slice(0, base.length)) === lowerHost(base) && (rest === "" || rest[0] === "/")) return { path: rest || "/", hostKnown: true };
    }
    if (!url.startsWith("/") && !url.startsWith(`${UNKNOWN}/`)) return null;
    let path = url.startsWith(UNKNOWN) ? url.slice(1) : url;
    const prefixes = this.tracker.workspace.baseUrls.map((base) => base.replace(/^https?:\/\/[^/]*/i, "").replace(/\/+$/, ""));
    const prefix = prefixes.filter((item) => item && path.startsWith(`${item}/`)).sort((a, b) => b.length - a.length)[0];
    if (prefix) path = path.slice(prefix.length);
    return { path, hostKnown: false };
  }

  /** The URL starts at the API, also in `${API}${path}`, where nothing separates the two. */
  reaches(text) {
    return this.splitBase(text)?.hostKnown === true || this.#afterBase(text) !== null;
  }

  #afterBase(text) {
    const bases = this.tracker.workspace.baseUrls.map((item) => item.replace(/\/+$/, ""));
    const base = bases.find((item) => text.startsWith(`${item}${UNKNOWN}`));
    return base === undefined ? null : text.slice(base.length);
  }

  /** Can the unknown part of this URL lead to the operation? */
  mayMatch(change, text) {
    const split = this.splitBase(text);
    const path = split?.hostKnown ? split.path : this.#afterBase(text);
    if (!path?.includes(UNKNOWN)) return false;
    const pieces = withoutQuery(path).replace(/\/+$/, "").split(UNKNOWN);
    return inOrder(pieces, change.location.path.replace(/\{[^}]*\}/g, "x"), 0);
  }

  /** `exact`, `probable`, `possible` or null. Python checks the result against the whole old API. */
  match(change, method, url) {
    const { method: wanted, path } = change.location;
    if (!path || (method !== null && method !== wanted)) return null;
    const split = this.splitBase(url.text);
    if (split && hasOpenEnd(split.path) && !matchesPath(split.path, path)) {
      const found = this.match(change, method, known(withoutQuery(url.text).slice(0, -1), false));
      return found === "exact" ? "probable" : found;
    }
    if (!split || !matchesPath(split.path, path)) return null;
    if (!split.hostKnown) return split.path.split("/").some((part) => part && !part.includes(UNKNOWN)) ? "possible" : null;
    return url.certain && method !== null ? "exact" : "probable";
  }
}

const lowerHost = (url) => url.replace(/^https?:\/\/[^/?#]*/i, (host) => host.toLowerCase());
const segments = (path) => path.replace(/^\/+|\/+$/g, "").split("/");
/**
 * Is `text` made of these pieces, with at least `gap` characters between them? A regular expression with many
 * wildcards can take exponential time. The first place where a piece fits never leaves less room for the rest.
 */
function inOrder(pieces, text, gap) {
  if (pieces.length === 1) return text === pieces[0];
  const last = pieces.at(-1);
  let at = pieces[0].length;
  for (const piece of pieces.slice(1, -1)) {
    const found = text.indexOf(piece, at + gap);
    if (found < 0) return false;
    at = found + piece.length;
  }
  return text.startsWith(pieces[0]) && text.endsWith(last) && at + gap <= text.length - last.length;
}

function commonPrefix(texts) {
  let length = texts.length > 0 ? texts[0].length : 0;
  while (!texts.every((text) => text.startsWith(texts[0].slice(0, length)))) length -= 1;
  return length > 0 ? texts[0].slice(0, length) : "";
}
/** The last segment is a text with something unknown right after it, such as a query string. */
const hasOpenEnd = (path) => /[^/]\0$/.test(path);
const isParameter = (segment) => /^\{[^}]*\}$/.test(segment);

const fits = (given, wanted) => given !== "" && inOrder(wanted.split(/\{[^}]*\}/), given, 1);

/**
 * One unknown part may also stand for several path parameters, as in `/repos/${fullName}/issues`. `ends` are the
 * places in the template that the parts so far can reach, so the work stays small.
 */
function matchesPath(path, template) {
  const wanted = segments(template);
  let ends = new Set([0]);
  for (const part of segments(path)) {
    const reached = new Set();
    for (const start of ends) {
      if (start < wanted.length && fits(part, wanted[start])) reached.add(start + 1);
      for (let end = start; part === UNKNOWN && end < wanted.length && isParameter(wanted[end]); end += 1) reached.add(end + 1);
    }
    ends = reached;
  }
  return ends.has(wanted.length);
}

/** The literal name of a property, or null for a spread or a computed key. */
export function propertyName(node) {
  if (!node.name) return null;
  const name = ts.isComputedPropertyName(node.name) ? node.name.expression : node.name;
  if (ts.isStringLiteralLike(name)) return name.text;
  return ts.isIdentifier(name) && name === node.name ? name.text : null;
}

/** Looks inside `JSON.stringify(x)`. */
export function jsonArgument(node) {
  const isStringify = ts.isCallExpression(node) && node.expression.getText() === "JSON.stringify" && node.arguments.length > 0;
  // A replacer can rename or drop fields.
  if (isStringify && node.arguments[1] && !["null", "undefined"].includes(node.arguments[1].getText())) return node;
  return isStringify ? node.arguments[0] : node;
}

/** Every identifier in a file that stands for this symbol. */
export function usesOf(tracker, source, symbol) {
  const found = [];
  const visit = (node) => {
    if (ts.isIdentifier(node) && node.text === symbol?.name) {
      if (variableSymbol(tracker.checker, node) === symbol) found.push(node);
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  return found;
}

/** `x.name` that is only read. */
function isPlainRead(use) {
  const access = use.parent;
  if (!ts.isPropertyAccessExpression(access) || access.expression !== use) return false;
  const outer = access.parent;
  if (ts.isCallExpression(outer) && outer.expression === access) return false;
  return !isWriteTarget(access);
}

export function isWriteTarget(node) {
  const parent = node.parent;
  if (ts.isBinaryExpression(parent) && parent.left === node) {
    const kind = parent.operatorToken.kind;
    return kind >= ts.SyntaxKind.FirstAssignment && kind <= ts.SyntaxKind.LastAssignment;
  }
  return ts.isDeleteExpression(parent) || ts.isPrefixUnaryExpression(parent) && parent.operator !== ts.SyntaxKind.ExclamationToken && parent.operator !== ts.SyntaxKind.MinusToken && parent.operator !== ts.SyntaxKind.PlusToken && parent.operator !== ts.SyntaxKind.TildeToken || ts.isPostfixUnaryExpression(parent);
}

function concat(parts) {
  return known(parts.map((part) => part.text).join(""), parts.every((part) => part.certain));
}
