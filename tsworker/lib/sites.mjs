// Shared shape of a reported site.
import { isTypeScript, ts } from "./project.mjs";
import { isFunction } from "./values.mjs";

const RANK = { exact: 0, probable: 1, possible: 2 };

export class SiteList {
  constructor(workspace) {
    this.workspace = workspace;
    this.sites = new Map();
  }

  add(change, node, confidence, reason, target, importSpans = []) {
    const file = this.workspace.fileOf(node);
    const span = this.workspace.span(node);
    const key = `${change.id} ${file.path} ${span.start_byte} ${span.end_byte}`;
    const known = this.sites.get(key);
    if (known && RANK[known.confidence] <= RANK[confidence]) return;
    this.sites.set(key, {
      change_id: change.id,
      language: isTypeScript(file.path) ? "typescript" : "javascript",
      path: file.path,
      ...span,
      line: file.text.line(node.getStart()),
      end_line: file.text.line(node.getEnd()),
      target: target.slice(0, 300),
      confidence,
      reason,
      window: this.workspace.span(windowOf(node)),
      import_spans: importSpans,
    });
  }

  sorted() {
    const text = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
    return [...this.sites.values()].sort((a, b) => text(a.path, b.path) || a.start_byte - b.start_byte || text(a.change_id, b.change_id));
  }
}

/** The innermost function, or else the outermost statement that is not a class or a namespace. */
export function windowOf(node) {
  let outer = node;
  for (let current = node.parent; current && !ts.isSourceFile(current); current = current.parent) {
    if (isFunction(current)) return current;
    if (ts.isStatement(current) && !ts.isClassLike(current) && !ts.isModuleDeclaration(current) && !ts.isModuleBlock(current)) outer = current;
  }
  return outer;
}
