import { compileFunction, Script } from "node:vm";
import { ts } from "ts-morph";

const DECLARATIONS = /\.d\.[cm]?ts$/;
const OPTIONS = {
  target: ts.ScriptTarget.ES2022,
  module: ts.ModuleKind.CommonJS,
  jsx: ts.JsxEmit.React,
  allowJs: true,
  experimentalDecorators: true,
  // Only code that is a module, or says so itself, is strict.
  alwaysStrict: false,
  removeComments: true,
};
// The names that Node gives to a CommonJS file. The code is the body of a function with these parameters.
const COMMON_JS = ["exports", "require", "module", "__filename", "__dirname"];

/**
 * Would JavaScript refuse to load this file? The TypeScript parser accepts some code that no engine does, such
 * as `await` in a normal function or two `const` of one name. V8 compiles the code here and never runs it.
 *
 * Node compiles a module only when it is started with a special flag, so `import` and `export` are taken out
 * and the rest is compiled as a strict block. What V8 can then not see is checked in `Shape`.
 */
export function cannotLoad(path, text, source) {
  if (DECLARATIONS.test(path)) return false;
  const shape = new Shape(source);
  const { outputText: code } = ts.transpileModule(text.replace(/^#!/, "//"), {
    fileName: path.replace(/\.[cm]([jt]s)$/, ".$1"), // TypeScript treats an .mjs file in a way of its own
    compilerOptions: OPTIONS,
    transformers: { before: [withoutModuleSyntax] },
  });
  const asModule = () => !shape.returns && !shape.exportsClash() && compiles(() => new Script(`async () => { "use strict"; {\n${code}\n} }`));
  const asCommonJs = () => compiles(() => compileFunction(code, COMMON_JS));
  if (path.endsWith(".cjs")) return shape.isModule || !asCommonJs();
  if (path.endsWith(".cts")) return shape.hasImportMeta || shape.exportsClash() || !asCommonJs();
  if (shape.isModule || /\.m[jt]s$/.test(path)) return !asModule();
  if (shape.usesRequire && /\.jsx?$/.test(path)) return !asCommonJs();
  // Nothing says which of the two this file is.
  return !asCommonJs() && !asModule();
}

function compiles(compile) {
  try {
    compile();
    return true;
  } catch (error) {
    if (error?.name === "SyntaxError") return false;
    throw error;
  }
}

/** What a file declares, exports and uses outside of every function. */
class Shape {
  isModule = false;
  hasImportMeta = false;
  usesRequire = false;
  returns = false;
  #declared = new Set();
  #inline = new Set(); // `export const a`. V8 finds a second declaration of the same name.
  #listed = []; // `export { a }` and `export default`
  #local = []; // the names in front of `as`, which this file has to declare

  constructor(source) {
    for (const statement of source.statements) this.#statement(statement);
    this.#visit(source, true);
  }

  /** A name that is exported twice, or that is exported and does not exist. */
  exportsClash() {
    const twice = new Set(this.#listed).size < this.#listed.length || this.#listed.some((name) => this.#inline.has(name));
    return twice || this.#local.some((name) => !this.#declared.has(name));
  }

  #statement(node) {
    if (ts.isImportDeclaration(node)) {
      this.isModule = true;
      for (const name of importedNames(node.importClause, true)) this.#declared.add(name.text);
    } else if (ts.isExportAssignment(node)) {
      this.isModule = true;
      if (!node.isExportEquals) this.#listed.push("default");
    } else if (ts.isExportDeclaration(node)) {
      this.isModule = true;
      if (!node.isTypeOnly && node.exportClause) this.#exportClause(node);
    } else {
      if (node.name && ts.isIdentifier(node.name)) this.#declared.add(node.name.text);
      if (ts.isImportEqualsDeclaration(node) && ts.isExternalModuleReference(node.moduleReference)) this.isModule = true;
      if (has(node, ts.SyntaxKind.ExportKeyword)) this.#exported(node);
    }
  }

  #exportClause({ exportClause: clause, moduleSpecifier }) {
    if (ts.isNamespaceExport(clause)) return this.#listed.push(clause.name.text);
    for (const item of clause.elements) {
      if (item.isTypeOnly) continue;
      this.#listed.push(item.name.text);
      if (!moduleSpecifier) this.#local.push((item.propertyName ?? item.name).text);
    }
  }

  #exported(node) {
    this.isModule = true;
    if (ts.isVariableStatement(node)) for (const name of node.declarationList.declarations.flatMap((item) => boundNames(item.name))) this.#inline.add(name);
    else if (!has(node, ts.SyntaxKind.DefaultKeyword)) this.#inline.add(node.name?.text);
    // The other forms of an overloaded function have no body, and an interface has no value.
    else if (ts.isClassDeclaration(node) || node.body) this.#listed.push("default");
  }

  #visit(node, outside) {
    if (isImportMeta(node)) this.isModule = this.hasImportMeta = true;
    else if (ts.isReturnStatement(node)) this.returns ||= outside;
    else if (ts.isCallExpression(node)) this.usesRequire ||= isName(node.expression, "require");
    else if (ts.isPropertyAccessExpression(node)) this.usesRequire ||= isName(node.expression, "exports") || (isName(node.expression, "module") && node.name.text === "exports");
    else if (outside && ts.isVariableDeclarationList(node)) {
      const isTop = node.parent.parent.kind === ts.SyntaxKind.SourceFile && ts.isVariableStatement(node.parent);
      // `var` in a block belongs to the whole file.
      if (isTop || !(node.flags & ts.NodeFlags.BlockScoped)) for (const item of node.declarations) for (const name of boundNames(item.name)) this.#declared.add(name);
    }
    const inside = outside && !ts.isFunctionLike(node) && !ts.isClassStaticBlockDeclaration(node) && !ts.isModuleBlock(node) && !ts.isPropertyDeclaration(node);
    ts.forEachChild(node, (child) => this.#visit(child, inside));
  }
}

const has = (node, kind) => node.modifiers?.some((modifier) => modifier.kind === kind) ?? false;
const isName = (node, text) => ts.isIdentifier(node) && node.text === text;
const isImportMeta = (node) => ts.isMetaProperty(node) && node.keywordToken === ts.SyntaxKind.ImportKeyword;

function boundNames(name) {
  if (ts.isIdentifier(name)) return [name.text];
  return name.elements.flatMap((element) => (element.name ? boundNames(element.name) : []));
}

function importedNames(clause, withTypes = false) {
  if (!clause || (clause.isTypeOnly && !withTypes)) return [];
  const { name, namedBindings: bindings } = clause;
  const names = name ? [name] : [];
  if (bindings && ts.isNamespaceImport(bindings)) names.push(bindings.name);
  else if (bindings) names.push(...bindings.elements.filter((element) => withTypes || !element.isTypeOnly).map((element) => element.name));
  return names;
}

/** Imports become constants, so that V8 finds a second declaration. Exported code stays, without `export`. */
function withoutModuleSyntax(context) {
  const { factory } = context;
  const constants = (names) => {
    const items = names.map((name) => factory.createVariableDeclaration(factory.createIdentifier(name.text), undefined, undefined, factory.createNull()));
    return names.length ? factory.createVariableStatement(undefined, factory.createVariableDeclarationList(items, ts.NodeFlags.Const)) : undefined;
  };
  const visit = (node) => (isImportMeta(node) ? factory.createObjectLiteralExpression() : ts.visitEachChild(node, visit, context));
  const statement = (node) => {
    if (ts.isImportDeclaration(node)) return constants(importedNames(node.importClause));
    if (ts.isImportEqualsDeclaration(node) && ts.isExternalModuleReference(node.moduleReference)) return node.isTypeOnly ? undefined : constants([node.name]);
    if (ts.isExportDeclaration(node) || ts.isNamespaceExportDeclaration(node)) return undefined;
    if (ts.isExportAssignment(node)) return factory.createExpressionStatement(factory.createParenthesizedExpression(ts.visitNode(node.expression, visit)));
    return withoutExport(ts.visitNode(node, visit), factory);
  };
  return (file) => factory.updateSourceFile(file, ts.visitNodes(file.statements, statement));
}

function withoutExport(node, factory) {
  if (!has(node, ts.SyntaxKind.ExportKeyword)) return node;
  const modifiers = node.modifiers.filter(({ kind }) => kind !== ts.SyntaxKind.ExportKeyword && kind !== ts.SyntaxKind.DefaultKeyword);
  if (ts.isFunctionDeclaration(node)) {
    const name = node.name ?? factory.createUniqueName("unnamed");
    return factory.updateFunctionDeclaration(node, modifiers, node.asteriskToken, name, node.typeParameters, node.parameters, node.type, node.body);
  }
  if (ts.isClassDeclaration(node)) {
    const name = node.name ?? factory.createUniqueName("unnamed");
    return factory.updateClassDeclaration(node, modifiers, name, node.typeParameters, node.heritageClauses, node.members);
  }
  return factory.replaceModifiers(node, modifiers);
}
