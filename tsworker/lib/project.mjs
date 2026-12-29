import { posix } from "node:path";
import { Project, ts } from "ts-morph";
import { cannotLoad } from "./loads.mjs";
import { FileText } from "./text.mjs";

export { ts };
export const REPO = "/repo/";
// Deeper code overflows the stack of the compiler and of the walks in this worker.
const MAX_DEPTH = 500;
const TS_FILE = /\.([cm]?ts|tsx)$/;

export const isTypeScript = (path) => TS_FILE.test(path);

/** Mounts the request in memory. Nothing is read from disk and nothing outside the request is resolved. */
export class Workspace {
  constructor(request, { replace = [], mustLoad = false } = {}) {
    this.packageRoot = request.sdk ? `/node_modules/${request.sdk.package}/` : null;
    this.package = request.sdk?.package ?? null;
    this.baseUrls = request.baseUrls;
    /** The modules through which code reaches the changed symbols. */
    this.changedModules = new Set([...(request.changes?.values() ?? [])].flatMap((change) => (change.location.symbol?.access ?? []).map((path) => path.split(":", 1)[0])));
    this.skipped = [];
    this.files = new Map();
    const replaced = new Map(replace.map((file) => [file.path, file]));
    let config = null;
    for (const original of request.files) {
      const file = replaced.get(original.path) ?? original;
      let text;
      try {
        text = new FileText(file.bytes);
      } catch {
        this.skipped.push({ path: file.path, code: "not_utf8", detail: "The file is not valid UTF-8" });
        continue;
      }
      if (file.path === request.tsconfigPath) config = text.text;
      else this.files.set(file.path, { path: file.path, sha256: file.sha256, text });
    }
    const project = new Project({
      useInMemoryFileSystem: true,
      skipFileDependencyResolution: true,
      compilerOptions: compilerOptions(config, request.tsconfigPath),
    });
    const disk = project.getFileSystem();
    for (const file of request.sdk?.files ?? []) disk.writeFileSync(this.packageRoot + file.path, decode(file.bytes));
    for (const file of [...this.files.values()]) {
      if (addFile(project, file)) continue;
      this.files.delete(file.path);
      this.skipped.push({ path: file.path, code: "parse_error", detail: "The code is nested too deeply" });
    }
    this.program = project.getProgram().compilerObject;
    this.checker = this.program.getTypeChecker();
    for (const file of this.files.values()) file.source = this.program.getSourceFile(REPO + file.path);
    this.#dropBroken();
    if (mustLoad) this.#dropUnloadable();
  }

  #dropBroken() {
    for (const file of [...this.files.values()]) {
      const errors = this.program.getSyntacticDiagnostics(file.source);
      if (errors.length === 0) continue;
      const line = file.text.line(errors[0].start ?? 0);
      const count = `${errors.length} syntax error${errors.length === 1 ? "" : "s"}`;
      this.skipped.push({ path: file.path, code: "parse_error", detail: `${count}, first at line ${line}` });
      file.broken = true;
    }
  }

  #dropUnloadable() {
    for (const file of this.readable()) {
      let detail = "JavaScript would refuse to load this code";
      try {
        if (!cannotLoad(file.path, file.text.text, file.source)) continue;
      } catch (error) {
        if (!(error instanceof RangeError)) throw error;
        detail = "The code is nested too deeply";
      }
      this.skipped.push({ path: file.path, code: "parse_error", detail });
      file.broken = true;
    }
  }

  /** Files that parsed. */
  readable() {
    return [...this.files.values()].filter((file) => !file.broken);
  }

  fileOf(node) {
    const name = node.getSourceFile().fileName;
    return name.startsWith(REPO) ? this.files.get(name.slice(REPO.length)) : undefined;
  }

  isInPackage(node) {
    return this.packageRoot !== null && node.getSourceFile().fileName.startsWith(this.packageRoot);
  }

  span(node) {
    const { text } = this.fileOf(node);
    return { start_byte: text.toByte(node.getStart()), end_byte: text.toByte(node.getEnd()) };
  }

  /** The outermost node with exactly this byte span that passes `test`. */
  find(file, span, test = () => true) {
    const start = file.text.toOffset(span.start_byte);
    const end = file.text.toOffset(span.end_byte);
    let found;
    const visit = (node) => {
      if (found || node.getStart() > start || node.getEnd() < end) return;
      if (node.getStart() === start && node.getEnd() === end && test(node)) found = node;
      else ts.forEachChild(node, visit);
    };
    ts.forEachChild(file.source, visit);
    return found;
  }
}

function addFile(project, file) {
  try {
    const source = project.createSourceFile(REPO + file.path, file.text.text);
    if (depthOf(source.compilerNode) <= MAX_DEPTH) return true;
    source.forget();
  } catch (error) {
    if (!(error instanceof RangeError)) throw error;
  }
  return false;
}

function depthOf(source) {
  let level = [source];
  let depth = 0;
  while (level.length > 0 && depth <= MAX_DEPTH) {
    const next = [];
    for (const node of level) {
      ts.forEachChild(node, (child) => {
        next.push(child);
      });
    }
    level = next;
    depth += 1;
  }
  return depth;
}

function decode(bytes) {
  return new TextDecoder("utf-8").decode(bytes);
}

function compilerOptions(config, path) {
  const options = {
    strict: true,
    noEmit: true,
    skipLibCheck: true,
    types: [],
    // Kept on even if the tsconfig says no: every file in the request must be analysed.
    allowJs: true,
    esModuleInterop: true,
    target: ts.ScriptTarget.ESNext,
    module: ts.ModuleKind.Preserve,
    moduleResolution: ts.ModuleResolutionKind.Bundler,
    jsx: ts.JsxEmit.Preserve,
  };
  const parsed = config === null ? {} : (ts.parseConfigFileTextToJson(path, config).config?.compilerOptions ?? {});
  if (typeof parsed.jsx === "string" && parsed.jsx.startsWith("react")) options.jsx = ts.JsxEmit.ReactJSX;
  const folder = posix.join(REPO, posix.dirname(path ?? "tsconfig.json"));
  const base = typeof parsed.baseUrl === "string" ? posix.join(folder, parsed.baseUrl) : folder;
  const paths = {};
  for (const [name, targets] of Object.entries(parsed.paths ?? {})) {
    if (Array.isArray(targets)) paths[name] = targets.filter((item) => typeof item === "string").map((item) => posix.join(base, item));
  }
  // A plain `baseUrl` also resolves "lib/x"; TypeScript 6 deprecates the option, so it is written as a path.
  if (typeof parsed.baseUrl === "string") paths["*"] ??= [posix.join(base, "*"), "/node_modules/*"];
  if (Object.keys(paths).length > 0) options.paths = paths;
  return options;
}

export function allNodes(root) {
  const found = [];
  const visit = (node) => {
    found.push(node);
    ts.forEachChild(node, visit);
  };
  visit(root);
  return found;
}
