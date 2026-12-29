import { matchCall } from "./args.mjs";
import { HttpReader } from "./http.mjs";
import { carriesName, isDeclaredMember, isPatternKey, isShorthandName, isUse } from "./names.mjs";
import { Operations } from "./operations.mjs";
import { Pins } from "./pins.mjs";
import { allNodes, Workspace, ts } from "./project.mjs";
import { accessPaths, compareDeclaration, computedMember, hasSameTail, isAccess, lastName, writtenTail } from "./sdk.mjs";
import { SiteList } from "./sites.mjs";
import { Tracker } from "./values.mjs";

const TOKEN_KINDS = new Set(["class", "type", "namespace", "attribute"]);

export function scan(request) {
  const workspace = new Workspace(request, { mustLoad: true });
  const scanner = new Scanner(workspace);
  for (const change of request.changes.values()) scanner.run(change);
  return { sites: scanner.list.sorted(), skipped: workspace.skipped, pins: scanner.pins.sorted() };
}

class Scanner {
  constructor(workspace) {
    this.workspace = workspace;
    this.tracker = new Tracker(workspace);
    this.reader = new HttpReader(this.tracker);
    this.list = new SiteList(workspace);
    this.nodes = workspace.readable().flatMap((file) => allNodes(file.source));
    this.requests = [];
    for (const node of this.nodes) {
      if (!ts.isCallExpression(node)) continue;
      const value = this.tracker.value(node);
      if (value?.kind === "response" && value.origin === node) this.requests.push(this.reader.call(node));
    }
    this.pins = new Pins(this);
    this.operations = new Operations(this);
  }

  run(change) {
    if (change.transform?.type === "set_version_pin") this.pins.run(change);
    else if (change.location.symbol) this.#symbol(change);
    else if (change.location.path) this.operations.run(change);
  }

  // --- SDK symbols ---

  #symbol(change) {
    const ref = change.location.symbol;
    const context = { change, ref, last: lastName(ref), accesses: accessPaths(ref), package: packageOf(ref.module) };
    const removed = change.kind === "sdk.symbol_removed_or_renamed" || TOKEN_KINDS.has(ref.kind);
    const onTokens = change.transform ? change.transform.type === "rename_symbol" : removed;
    const names = this.nodes.filter((node) => isNameToken(node) && node.text === context.last && isUse(node));
    if (onTokens) for (const node of names) this.#token(context, node);
    else this.#calls(context, names);
    const dotted = new Set([...context.accesses].filter((path) => !path.includes("()")).map((path) => path.replace(/:(default\.?)?/, ".")));
    for (const node of this.nodes) {
      if (ts.isElementAccessExpression(node) && !ts.isStringLiteralLike(node.argumentExpression)) {
        const confidence = computedMember(this.workspace, this.tracker, node, ref, context.accesses);
        if (confidence) this.#sdkSite(context, node, confidence, "The name of the member is computed");
      }
      if (ts.isStringLiteralLike(node) && dotted.has(node.text)) this.#sdkSite(context, node, "possible", "The full name is in a string");
    }
  }

  #token(context, node) {
    const parent = node.parent;
    if (isDeclaredMember(node)) {
      if (this.#overrides(context, parent) || isAugmentation(parent, context.package)) {
        this.#sdkSite(context, node, "exact", "The code declares the changed member again");
      }
      return;
    }
    // For a rename, a variable that only holds the symbol is not a place to change.
    if (context.change.transform && !carriesName(this.workspace, this.tracker.checker, node)) return;
    const { verdict, value } = this.#compare(context, node);
    this.#judge(context, node, node, verdict, value);
  }

  #compare(context, node) {
    const value = this.#valueOfName(node);
    return { value, verdict: compareDeclaration(this.workspace, this.tracker, node, context.ref, context.accesses, value) };
  }

  #valueOfName(node) {
    const parent = node.parent;
    if (ts.isPropertyAccessExpression(parent) && parent.name === node) return this.tracker.value(parent);
    if (ts.isElementAccessExpression(parent) && parent.argumentExpression === node) return this.tracker.value(parent);
    if (ts.isQualifiedName(parent) && parent.right === node) return this.tracker.entity(parent);
    if (isPatternKey(node)) return this.tracker.binding(parent);
    const symbol = isShorthandName(node)
      ? this.tracker.checker.getShorthandAssignmentValueSymbol(parent)
      : this.tracker.checker.getSymbolAtLocation(node);
    return symbol ? this.tracker.symbolValue(symbol) : null;
  }

  #judge(context, site, name, verdict, value) {
    if (verdict === "other") return;
    if (verdict === "match") {
      this.#sdkSite(context, site, "exact", `Declared by the ${context.package} package`);
      return;
    }
    if (isAccess(context.accesses, value)) {
      this.#sdkSite(context, site, "probable", "Import evidence, but no type for it");
      return;
    }
    const parent = name.parent;
    if (value !== null || !ts.isPropertyAccessExpression(parent)) return;
    const written = writtenTail(parent);
    if (![...context.accesses].some((path) => hasSameTail(written, path))) return;
    if (this.#importsOf(site.getSourceFile(), context.package).length > 0) {
      this.#sdkSite(context, site, "probable", "The file imports the package, but the receiver is unknown");
    } else if (written.length > 1 && [...context.accesses].some((path) => path.split("()").at(-1).split(".").length > 2)) {
      this.#sdkSite(context, site, "possible", "Only the names match; the receiver is unknown");
    }
  }

  #calls(context, names) {
    const transform = context.change.transform;
    for (const name of names) {
      const callee = ts.isPropertyAccessExpression(name.parent) || ts.isElementAccessExpression(name.parent) ? name.parent : name;
      const call = callee.parent;
      const { verdict, value } = this.#compare(context, name);
      if ((ts.isCallExpression(call) || ts.isNewExpression(call)) && call.expression === callee) {
        if (transform && ts.isCallExpression(call) && matchCall(this.tracker.checker, call, transform).status === "other") continue;
        this.#judge(context, call, name, verdict, value);
      } else if (verdict === "match" && ts.isPropertyAccessExpression(callee)) {
        this.#sdkSite(context, callee, "probable", "The changed function is passed on without a call here");
      }
    }
  }

  #overrides(context, member) {
    if (!ts.isClassLike(member.parent) || !this.workspace.packageRoot) return false;
    const base = this.tracker.checker.getTypeAtLocation(member.parent).getBaseTypes?.() ?? [];
    return base.some((type) => type.getProperty(context.last)?.declarations?.some((item) => this.workspace.isInPackage(item) && !this.workspace.fileOf(item)) &&
      `${type.symbol?.name}.${context.last}` === context.ref.name);
  }

  #importsOf(source, name) {
    this.imports ??= new Map();
    const key = `${name} ${source.fileName}`;
    if (!this.imports.has(key)) {
      const matches = (text) => text === name || text.startsWith(`${name}/`);
      const found = allNodes(source).filter((node) => {
        if (ts.isImportDeclaration(node)) return matches(node.moduleSpecifier.text);
        if (ts.isImportEqualsDeclaration(node)) return ts.isExternalModuleReference(node.moduleReference) && matches(node.moduleReference.expression.text);
        return ts.isVariableStatement(node) && /\brequire\s*\(\s*['"]([^'"]+)['"]/.exec(node.getText())?.slice(1).some(matches);
      });
      this.imports.set(key, found.map((node) => this.workspace.span(node)));
    }
    return this.imports.get(key);
  }

  #sdkSite(context, node, confidence, reason) {
    const spans = this.#importsOf(node.getSourceFile(), context.package);
    this.list.add(context.change, node, confidence, reason, `${context.ref.module}:${context.ref.name}`, spans);
  }
}

const isNameToken = (node) => ts.isIdentifier(node) || (ts.isStringLiteralLike(node) && ts.isElementAccessExpression(node.parent) && node.parent.argumentExpression === node);

function isAugmentation(node, name) {
  for (let current = node.parent; current; current = current.parent) {
    if (ts.isModuleDeclaration(current) && ts.isStringLiteral(current.name)) return current.name.text === name || current.name.text.startsWith(`${name}/`);
  }
  return false;
}

const packageOf = (module) => module.split("/").slice(0, module.startsWith("@") ? 2 : 1).join("/");
