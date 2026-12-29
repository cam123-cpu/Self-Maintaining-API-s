// Version pins: a header, or an option of the client.
import { propertyName, UNKNOWN } from "./http.mjs";
import { ts } from "./project.mjs";
import { accessPaths, compareDeclaration, isAccess } from "./sdk.mjs";

const REACHES = "The version literal reaches the API";
const UNSENT = "No typed use of it was found that reaches the API";
const SHARED = "The same value is also sent to another host";
const READS = /^(get|has|delete|getHeader|log|debug|info|warn|error)$/;

export class Pins {
  constructor({ workspace, tracker, reader, nodes, requests, list }) {
    Object.assign(this, { workspace, tracker, reader, nodes, requests, list });
    this.found = new Map();
  }

  sorted() {
    return [...this.found.values()].sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : a.line - b.line));
  }

  run(change) {
    if (change.transform.pin === "http_header") this.#headers(change);
    else if (change.transform.pin === "client_option") this.#options(change);
  }

  #headers(change) {
    const ours = this.#sentHeaders(true);
    const others = this.#sentHeaders(false);
    const uses = [];
    for (const node of this.nodes) {
      if (!ts.isObjectLiteralElement(node) || !this.#isHeader(change, node)) continue;
      const value = ts.isShorthandPropertyAssignment(node) ? node.name : node.initializer;
      if (value) uses.push({ value, object: node.parent });
    }
    const shared = new Set(uses.filter(({ object }) => others.has(object)).map(({ value }) => this.#literal(value)));
    for (const { value, object } of uses) {
      if (shared.has(this.#literal(value))) this.#pin(change, value, "probable", SHARED);
      else if (ours.has(object)) this.#pin(change, value, "exact", REACHES);
      else this.#pin(change, value, "probable", UNSENT);
    }
    for (const node of this.nodes) {
      const value = this.#setElsewhere(change, node);
      if (value) this.#pin(change, value, "probable", "The header is set in a way that is not followed");
    }
  }

  #isHeader(change, node) {
    const name = node.name && ts.isComputedPropertyName(node.name) ? this.reader.fold(node.name.expression).text : propertyName(node);
    return name?.toLowerCase() === change.transform.name.toLowerCase();
  }

  /** The value in `headers["X"] = value`, `headers.set("X", value)` or `["X", value]`. */
  #setElsewhere(change, node) {
    const isName = (item) => item && !ts.isSpreadElement(item) && this.reader.fold(item).text.toLowerCase() === change.transform.name.toLowerCase();
    if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.EqualsToken && ts.isElementAccessExpression(node.left)) {
      return isName(node.left.argumentExpression) ? node.right : null;
    }
    let items = null;
    if (ts.isCallExpression(node)) {
      const name = ts.isPropertyAccessExpression(node.expression) ? node.expression.name.text : node.expression.getText();
      items = READS.test(name) ? null : node.arguments;
    } else if (ts.isArrayLiteralExpression(node) && node.elements.length === 2) items = node.elements;
    const index = items ? items.findIndex(isName) : -1;
    return index >= 0 ? (items[index + 1] ?? null) : null;
  }

  #options(change) {
    const { transform } = change;
    const accesses = accessPaths(change.location.symbol);
    for (const node of this.nodes) {
      if (!ts.isNewExpression(node) && !ts.isCallExpression(node)) continue;
      const value = this.tracker.value(node.expression);
      const name = ts.isPropertyAccessExpression(node.expression) ? node.expression.name : node.expression;
      if (!isAccess(accesses, value)) continue;
      const typed = compareDeclaration(this.workspace, this.tracker, name, change.location.symbol, accesses, value) === "match";
      for (const object of (node.arguments ?? []).flatMap((argument) => this.reader.objects(argument) ?? [])) {
        for (const item of object.properties) {
          if (propertyName(item) !== transform.name) continue;
          const option = ts.isShorthandPropertyAssignment(item) ? item.name : item.initializer;
          if (option) this.#pin(change, option, typed ? "exact" : "probable", typed ? REACHES : UNSENT);
        }
      }
    }
  }

  /** Object literals that are sent as headers to one of the base URLs, or to any other host. */
  #sentHeaders(ours) {
    const reached = new Set();
    const reach = (node) => {
      for (const object of this.reader.objects(node) ?? []) {
        if (reached.has(object)) continue;
        reached.add(object);
        for (const item of object.properties) if (ts.isSpreadAssignment(item)) reach(item.expression);
      }
    };
    for (const call of this.requests) if (this.reader.reaches(call.url.text) === ours) call.headers.forEach(reach);
    return reached;
  }

  /** The string that gives the version, also when it is a constant of this file. */
  #literal(node) {
    if (ts.isStringLiteralLike(node)) return node;
    const found = this.tracker.definitions(node);
    const isLocal = found?.length === 1 && ts.isStringLiteralLike(found[0]) && found[0].getSourceFile() === node.getSourceFile();
    return isLocal ? found[0] : node;
  }

  #pin(change, expression, confidence, reason) {
    const { transform } = change;
    const node = this.#literal(expression);
    const folded = this.reader.fold(node);
    const target = transform.pin === "http_header" ? `Header ${transform.name}` : transform.name;
    if (folded.text.includes(UNKNOWN) || !folded.certain) {
      this.list.add(change, node, "probable", "The version is not a literal", target);
      return;
    }
    const file = this.workspace.fileOf(node);
    const pin = { path: file.path, line: file.text.line(node.getStart()), source: transform.pin, value: folded.text };
    if (folded.text) this.found.set(JSON.stringify(pin), pin);
    if (transform.from_values.includes(folded.text)) this.list.add(change, node, confidence, reason, target);
  }
}
