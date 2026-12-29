// Requests that belong to a changed HTTP operation, sent directly or through a wrapper.
import { propertyName, show, UNKNOWN } from "./http.mjs";
import { requestKind } from "./httplibs.mjs";
import { requestKeys, responseKeys, weaker } from "./keys.mjs";
import { ts } from "./project.mjs";
import { CallGraph, HTTP_REASON, ResponseReads } from "./reads.mjs";
import { fitsKeys } from "./values.mjs";

const METHODS = new Set(["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]);
// These get a URL as text and send nothing, or belong to tests.
const NO_REQUEST = /^(global:(?!fetch|Request\b)|node:|(url|path|fs|assert|util|nock|msw|sinon|vitest|jest|@jest\/[^:]*|supertest|chai|express|fastify|hono)(\/[^:]*)?:)/;
const LOG_METHODS = new Set(["debug", "info", "warn", "error", "log", "trace"]);

export class Operations {
  constructor({ workspace, tracker, reader, nodes, requests, list }) {
    Object.assign(this, { tracker, reader, nodes, requests, list });
    this.graph = new CallGraph(tracker, nodes);
    this.reads = new ResponseReads({ workspace, tracker, nodes, graph: this.graph, report: (...site) => this.#site(...site) });
    // `fetch(new Request(url))` is one request, and its site is the call of `fetch`.
    this.sent = new Set(requests.map((call) => call.request).filter(Boolean));
  }

  run(change) {
    const matches = new Map();
    for (const call of this.requests) {
      const confidence = this.reader.match(change, call.method, call.url);
      if (confidence) matches.set(call.node, { call, confidence });
      else this.#unresolved(change, call);
    }
    const keys = responseKeys(change);
    if (change.location.direction === "response" && keys.length > 0) this.reads.run(change, keys, matches);
    else for (const { call, confidence } of matches.values()) this.#request(change, call, confidence);
    this.#wrappers(change);
  }

  #site(change, node, confidence, reason, call) {
    const { method, path } = change.location;
    const target = call ? `${call.method ?? method} ${show(call.url.text.split(/[?#]/, 1)[0])}` : `${method} ${path}`;
    this.list.add(change, node, confidence, reason, target);
  }

  #request(change, call, confidence) {
    let reason = confidence === "exact" ? HTTP_REASON : "The URL is not certain";
    const { place } = parameterOf(change);
    if (place === "cookie") {
      this.#site(change, call.node, "possible", "Cookies are not followed", call);
      return;
    }
    const sent = this.#sent(change, call);
    if (sent) {
      if (!isAffected(change, sent)) return;
      if (!sent.present && !sent.complete) {
        confidence = weaker(confidence, "probable");
        reason = "The operation matches, but not every request field is literal";
      }
    }
    this.#site(change, call.node, confidence, reason, call);
  }

  /** Does the call send the changed field, and is all it sends there visible? Null: the change is about the whole request. */
  #sent(change, call) {
    const { place, name } = parameterOf(change);
    const query = this.reader.query(call);
    if (place === "query") return { present: query.keys.includes(name) || query.keys.includes(`${name}[]`), complete: query.complete };
    if (place === "header") {
      const headers = this.reader.headerNames(call);
      return { present: headers.names.has(name.toLowerCase()), complete: headers.complete };
    }
    const wanted = requestKeys(change);
    if (!wanted) return null;
    const body = this.reader.bodyKeys(call);
    const present = body.keys.some((key) => fitsKeys(key, wanted)) || (wanted.length === 1 && query.keys.includes(wanted[0]));
    return { present, complete: body.complete && query.complete };
  }

  // --- Requests whose URL is not known where they are sent ---

  /** Look at the callers of the function that sends it. What stays unknown is `possible`. */
  #unresolved(change, call) {
    const { method } = change.location;
    const { text } = call.url;
    if (call.method !== null && call.method !== method) return;
    const mayMatch = this.reader.mayMatch(change, text);
    if (!text.startsWith(UNKNOWN) && !mayMatch) return;
    const sent = this.#sent(change, call);
    if (sent && !isAffected(change, sent)) return;
    if (this.#followCallers(change, call)) return;
    const isHidden = text === UNKNOWN && this.#hostIsMentioned() && (sent?.present || call.isOpen);
    if (mayMatch || isHidden) this.#site(change, call.node, "possible", "The URL cannot be read, and the request can go to this operation", null);
  }

  #hostIsMentioned() {
    this.isMentioned ??= this.nodes.some((node) => (ts.isStringLiteralLike(node) || ts.isTemplateHead(node)) && this.reader.splitBase(node.text)?.hostKnown);
    return this.isMentioned;
  }

  /** Reports the callers that give this operation's path. True if every caller could be read. */
  #followCallers(change, call) {
    let owner = call.node.parent;
    while (owner && !ts.isFunctionLike(owner)) owner = owner.parent;
    const callers = owner ? this.graph.callers(owner) : [];
    if (callers.length === 0 || !call.urlNode) return false;
    let every = true;
    for (const caller of callers) {
      const url = this.reader.foldForCaller(call.urlNode, owner, caller);
      if (url && this.reader.match(change, call.method, url)) {
        if (!this.#lacksField(change, caller)) this.#site(change, caller, "probable", "The path is given to a function that sends the request", null);
      } else if (!url || url.text.startsWith(UNKNOWN) || this.reader.mayMatch(change, url.text)) every = false;
    }
    return every;
  }

  // --- Wrappers and clients that are not followed ---

  /** A path or URL given to `api.send("POST", "/payments")`, `ky.post(url)` or `new Request(url)`. */
  #wrappers(change) {
    this.wrapped ??= this.nodes.flatMap((node) => this.#wrapped(node));
    const { method } = change.location;
    for (const { node, methods, urls } of this.wrapped) {
      if (methods.length > 0 && !methods.includes(method)) continue;
      const confidence = this.#wrapperMatch(change, urls, methods.length > 0);
      if (!confidence || this.#lacksField(change, node)) continue;
      this.#site(change, node, confidence, "The path is passed to a function that is not followed", null);
    }
  }

  /** The addresses given to a call that is not followed. */
  #wrapped(node) {
    if (!(ts.isCallExpression(node) || ts.isNewExpression(node)) || this.sent.has(node) || !this.#maySend(node)) return [];
    const methods = this.#methodsOf(node);
    const isPackage = this.tracker.value(node.expression)?.kind === "path";
    const urls = (node.arguments ?? []).map((item) => this.#address(item, isPackage, methods.length > 0)).filter(Boolean);
    // A URL helper that was followed is not a wrapper.
    if (urls.length === 0 || (ts.isCallExpression(node) && this.reader.splitBase(this.reader.fold(node).text)?.hostKnown)) return [];
    return [{ node, methods, urls }];
  }

  #address(item, isPackage, hasMethod) {
    if (ts.isSpreadElement(item)) return null;
    const url = this.reader.fold(item);
    if (this.reader.reaches(url.text)) return url;
    if (isPackage || !(ts.isStringLiteralLike(item) || ts.isTemplateExpression(item))) return null;
    // "payments" alone is only a path next to a method.
    const path = url.text.startsWith("/") || !hasMethod || url.text.includes("://") ? url.text : `/${url.text}`;
    return path.startsWith("/") ? { ...url, text: path } : null;
  }

  #wrapperMatch(change, urls, hasMethod) {
    for (const url of urls) {
      if (this.reader.match(change, change.location.method, url)) return hasMethod && this.reader.reaches(url.text) ? "probable" : "possible";
      if (this.reader.mayMatch(change, url.text)) return "possible";
    }
    return null;
  }

  #maySend(node) {
    const callee = node.expression;
    if (ts.isPropertyAccessExpression(callee) && LOG_METHODS.has(callee.name.text)) return false;
    const target = this.tracker.value(callee);
    if (ts.isNewExpression(node)) return target?.path === "global:Request";
    if (target === null || target.kind === "function") return true;
    return target.kind === "path" && !requestKind(target.path) && !NO_REQUEST.test(target.path);
  }

  /** HTTP methods in the arguments or their options, or in the name of the called method. */
  #methodsOf(node) {
    const given = (node.arguments ?? []).flatMap((item) => {
      if (!ts.isObjectLiteralExpression(item)) return [item];
      return item.properties.filter((entry) => propertyName(entry) === "method").map((entry) => entry.initializer ?? entry.name);
    });
    const found = given.map((item) => this.reader.fold(item).text.toUpperCase()).filter((text) => METHODS.has(text));
    if (found.length > 0 || !ts.isPropertyAccessExpression(node.expression)) return found;
    const name = node.expression.name.text.toUpperCase();
    return METHODS.has(name) ? [name] : [];
  }

  /** The call has one literal body, and the change does not concern it. */
  #lacksField(change, node) {
    const wanted = parameterOf(change).place ? null : requestKeys(change);
    const given = node.arguments ?? [];
    const [object, ...more] = given.filter(ts.isObjectLiteralExpression);
    // Any other argument could be the body.
    const isPlain = (item) => item === object || ts.isLiteralExpression(item) || ts.isTemplateExpression(item) || this.reader.reaches(this.reader.fold(item).text);
    if (!wanted || !object || more.length > 0 || object.properties.length === 0 || !given.every(isPlain)) return false;
    const body = this.reader.bodyOfOptions(object) ?? object;
    const { keys, complete } = this.reader.keysOf(body);
    return !isAffected(change, { present: keys.some((key) => fitsKeys(key, wanted)), complete });
  }
}

function parameterOf(change) {
  const [, place, name] = /^(query|header|cookie):(.*)$/.exec(change.location.pointer ?? "") ?? [];
  return { place, name };
}

function isAffected(change, { present, complete }) {
  return change.kind === "request.field_required" ? !present : present || !complete;
}
