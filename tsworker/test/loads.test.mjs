// Code that TypeScript parses, and that a JavaScript engine does or does not accept.
import assert from "node:assert/strict";
import { test } from "node:test";
import { request, run } from "./helpers.mjs";

const skipped = (path, text) => run(request("scan", { [path]: text }, [])).skipped.map((item) => item.code);

const REFUSED = {
  "await in a normal function": "export function f(a) { const b = await a; return b; }",
  "await in a normal function inside an async one": "async function f(a) { a.map((x) => await x); }",
  "for await in a normal function": "function f(a) { for await (const x of a) x(); }",
  "await in a parameter": "async function f(a = await 1) { return a; }",
  "a constant declared twice": "function f() { const a = 1; const a = 2; return a; }",
  "a parameter declared again": "const f = (a) => { let a = 1; return a; };",
  "a function and a constant of one name": "const f = 1; function f() {}",
  "a name imported twice": 'import { a } from "x"; import { a } from "y"; a();',
  "an imported name declared again": 'import a from "x"; const { b: a } = {}; export { a };',
  "break outside a loop": "function f() { break; }",
  "a private name that does not exist": "class A { f() { return this.#b; } }",
  "a wrong pattern": "const a = /(/;",
};
const ACCEPTED = {
  "await at the top of a module": 'import { a } from "x"; const b = await a(); for await (const c of b) c();',
  "import.meta": "export const here = import.meta.url; import.meta.hot?.accept();",
  "a first line for the shell": "#!/usr/bin/env node\nconst a = 1;",
  "a class with everything": "class A { static #n = 1; static { A.#n++; } get x() { return this.#p; } #p = async () => { await 1; }; }",
  "the same name in other blocks": "let a = 1; { let a = 2; for (const a of []) a(); } try {} catch (a) { a(); }",
  "using and generators": "function* g() { using a = yield 1; } async function h() { await using b = g(); }",
  "dynamic import and options": 'import x from "./x.json" with { type: "json" }; const y = await import("y"); export default { x, y };',
};
// Node refuses both in an .mjs file, which is always a module.
const COMMON_JS = {
  "return at the top of a CommonJS file": 'const a = require("a"); if (!a) return; module.exports = a;',
  "old, not strict code": "function f(a, a) { with (a) { return a; } } var f = 1; var f = 2; delete f;",
};
const REFUSED_AS_COMMON_JS = {
  "a name that Node declares": "const module = 1;",
  "require declared again": 'let require = 1; require("a");',
  "await at the top": 'const a = require("a"); await a();',
  "import.meta": "const here = import.meta.url;",
  "module syntax": 'import a from "a"; a();',
};
const REFUSED_AS_MODULE = {
  "a function declared twice": "export function a() {} function a() {}",
  "one name exported twice": "export const a = 1; const b = 2; export { b as a };",
  "two default exports": "export default 1; export default function f() {}",
  "an export that does not exist": "export { missing };",
  "an export that exists in a function only": "function f() { var a; } export { a, f };",
  "return at the top": "export const a = 1; if (a) return;",
  "an imported name declared in a block": 'import { a } from "./a.mjs"; { var a = 1; }',
  "a constant declared again as a function": "export const a = 1; function a() {}",
  "new.target at the top": "export const a = new.target;",
};
const MODULES = {
  "names that only CommonJS declares": "const require = 1; const module = 2; export const exports = 3; export { require, module };",
  "every kind of export": 'export * from "a"; export * as b from "b"; export { c as d, default as "e f" } from "c"; export default class {} export const { g, h: [i] } = {}; export async function* j() {}',
  "an exported name from a block": "{ var a = 1; } for (var b of []); export { a, b };",
  "an exported import": 'import a, { b as c } from "a"; import * as d from "d"; export { a, c, d };',
};
const TYPES = {
  "overloads and merged types": "export function f(a: string): void; export function f(a: any) {} interface f { x: 1 } namespace f { export const y = 1; }",
  "a type of an imported name": 'import type { A } from "a"; import { type B, c } from "b"; const A = 1; const B = c as unknown as number; export { A, B };',
  "enums, decorators and parameter properties": "enum E { A } enum E { B = 1 } @dec() class C { constructor(@inject() private readonly a: string, public b = E.A) {} @dec x!: string; }",
  "ambient declarations": "declare const a: string; declare function b(): void; declare global { var c: number } export const d = a satisfies string;",
  "assignment import and export": 'import fs = require("fs"); export = fs;',
  "overloaded default export and merged exports": "export default function f(): void; export default function f(a?: 1) {} export class A {} export namespace A { export const x = 1; } export interface A { y: 1 } export enum B { a } export enum B { b = 2 }",
  "exported types": 'import { A, type B } from "a"; interface C { x: A } type D = B; export { C, D, A }; export type { B }; export default interface E { x: 1 }',
  "abstract classes and accessors": "export abstract class A<const T> { abstract f(): T; accessor x = 1; declare y: string; override toString() { return `${this.x}`; } }",
};

test("code that no engine loads is listed as a syntax error", () => {
  for (const [name, text] of Object.entries(REFUSED)) {
    for (const path of ["a.js", "a.ts", "a.mjs"]) assert.deepEqual(skipped(path, text), ["parse_error"], `${name} in ${path}`);
  }
});

test("each of the two kinds of file has its own rules", () => {
  for (const [name, text] of Object.entries(REFUSED_AS_COMMON_JS)) assert.deepEqual(skipped("a.cjs", text), ["parse_error"], name);
  for (const [name, text] of Object.entries(REFUSED_AS_MODULE)) for (const path of ["a.js", "a.ts", "a.mjs"]) assert.deepEqual(skipped(path, text), ["parse_error"], `${name} in ${path}`);
  for (const [name, text] of Object.entries(COMMON_JS)) assert.deepEqual(skipped("a.mjs", text), ["parse_error"], name);
  // Nothing says which kind this is.
  for (const text of ["const module = 1;", "return;", "await load();"]) assert.deepEqual(skipped("a.js", text), [], text);
  assert.deepEqual(skipped("a.js", "await load(); return;"), ["parse_error"]);
  assert.deepEqual(skipped("a.cts", 'import { a } from "a"; export const b = a;'), []);
  assert.deepEqual(skipped("a.cts", 'import { a } from "a"; const a = 1; export { a };'), ["parse_error"]);
});

test("code that loads is not", () => {
  for (const [name, text] of Object.entries(ACCEPTED)) {
    for (const path of ["a.js", "a.mjs"]) assert.deepEqual(skipped(path, text), [], `${name} in ${path}`);
  }
  for (const [name, text] of Object.entries(COMMON_JS)) for (const path of ["a.js", "a.cjs"]) assert.deepEqual(skipped(path, text), [], `${name} in ${path}`);
  for (const [name, text] of Object.entries(MODULES)) for (const path of ["a.js", "a.mjs", "a.ts"]) assert.deepEqual(skipped(path, text), [], `${name} in ${path}`);
  for (const [name, text] of Object.entries(TYPES)) for (const path of ["a.ts", "a.mts"]) assert.deepEqual(skipped(path, text), [], `${name} in ${path}`);
  assert.deepEqual(skipped("a.tsx", 'export const A = <T,>(p: T) => <><b x={1} {...p}>{"a"}</b></>;'), []);
  assert.deepEqual(skipped("a.d.ts", "export const a: string; export function f(): void; export function f(a: 1): void;"), []);
});
