import { isTypeScript, ts, Workspace } from "./project.mjs";

/** Compares compiler errors in the edited TypeScript files before and after the edits. */
export function types(request) {
  const edited = request.filesBefore.map((file) => file.path).filter(isTypeScript);
  const known = new Set(request.files.map((file) => file.path));
  if (!edited.every((path) => known.has(path))) return reply("inconclusive", "An edited file is missing from the request");
  if (edited.length === 0) return reply("compared", "No TypeScript file was edited");
  const before = readErrors(new Workspace(request, { replace: request.filesBefore }), edited);
  const workspace = new Workspace(request);
  const after = readErrors(workspace, edited);
  if (before === null || after === null) return reply("inconclusive", "An edited file is not valid UTF-8");

  const left = new Map();
  for (const error of before) left.set(keyOf(error), (left.get(keyOf(error)) ?? 0) + 1);
  const added = after.filter((error) => {
    const count = left.get(keyOf(error)) ?? 0;
    left.set(keyOf(error), count - 1);
    return count <= 0;
  });
  const unresolved = unresolvedImports(workspace, edited);
  const counts = { errors_before: before.length, errors_after: after.length, new_errors: added, unresolved_imports: unresolved };
  const lost = workspace.package !== null && unresolved.some((name) => name === workspace.package || name.startsWith(`${workspace.package}/`));
  if (lost) return { ...reply("inconclusive", "The changed package could not be resolved"), ...counts };
  return { ...reply("compared", `Compared ${edited.length} edited file${edited.length === 1 ? "" : "s"}`), ...counts };
}

function reply(status, detail) {
  return { status, detail, errors_before: 0, errors_after: 0, new_errors: [], unresolved_imports: [] };
}

const keyOf = (error) => JSON.stringify([error.path, error.code, error.message]);

function readErrors(workspace, paths) {
  const found = [];
  for (const path of paths) {
    const file = workspace.files.get(path);
    if (!file) return null;
    const { program } = workspace;
    for (const item of [...program.getSyntacticDiagnostics(file.source), ...program.getSemanticDiagnostics(file.source)]) {
      if (item.category !== ts.DiagnosticCategory.Error) continue;
      found.push({ path, line: file.text.line(item.start ?? 0), code: item.code, message: ts.flattenDiagnosticMessageText(item.messageText, "\n") });
    }
  }
  return found;
}

function unresolvedImports(workspace, paths) {
  const names = new Set();
  const visit = (node) => {
    const isImport = (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) && node.moduleSpecifier;
    if (isImport && !workspace.checker.getSymbolAtLocation(node.moduleSpecifier)) names.add(node.moduleSpecifier.text);
    ts.forEachChild(node, visit);
  };
  for (const path of paths) visit(workspace.files.get(path).source);
  return [...names].sort();
}
