# Codebase analysis: finding affected call sites and rewriting them

Checked 2026-12-28. Facts come from the linked primary sources. Lines marked **Design** are my judgement. No third-party code was installed or run, so there are no benchmarks of our own here.

## Decision

| | Python customer code | TS/JS customer code |
|---|---|---|
| Prefilter | Byte scan for package name, API host, known paths | Same |
| Find | LibCST scopes and qualified names, plus our own small binding tracker | ts-morph symbols and types |
| Confirm | Jedi `goto` / `infer` on uncertain sites only | TypeScript checker, through ts-morph |
| Rewrite | LibCST transformer, changed nodes only | Minimal text-span edits at AST positions |
| Process | In the FastAPI worker | Separate short-lived Node process, JSON in and out |

Start with three libraries: `libcst`, `jedi`, `ts-morph`. Add ast-grep only when a third language is needed. Do not ship Semgrep's rules. The stack in the brief holds; the one addition is a Node worker for TS/JS.

## Tools

Versions are from PyPI and npm on the check date; stars and licenses from the GitHub API.

| Tool | Version | License | Python 3.13 / Windows | Verdict |
|---|---|---|---|---|
| [LibCST](https://github.com/Instagram/LibCST) (2.0k stars) | 1.10.0, 2026-12-18 | MIT, some files PSF / Apache-2.0 | [cp313 win_amd64 wheel, 2.1 MB](https://pypi.org/project/libcst/1.10.0/#files) | Use |
| [Jedi](https://github.com/davidhalter/jedi) (6.2k) | 0.20.2, 2026-12-08 | MIT | [Pure Python wheel](https://pypi.org/project/jedi/0.20.2/#files) | Use |
| [ts-morph](https://github.com/dsherret/ts-morph) (6.2k) | 29.1.1, 2026-12-25 | MIT | npm, JavaScript | Use, pin it |
| [magic-string](https://github.com/made-in-common/magic-string) (2.8k) | 1.5.4 | MIT | npm, ESM only | Optional |
| [ast-grep](https://github.com/ast-grep/ast-grep) (17.3k) | 0.51.4, 2026-12-12 | MIT | [cp313 win_amd64 wheel](https://pypi.org/project/ast-grep-py/0.51.4/#files); win32-x64 npm binary | Later, other languages |
| [py-tree-sitter](https://github.com/tree-sitter/py-tree-sitter) (1.5k) | 0.27.0 | MIT | cp313 win_amd64 wheel; Python and JS/TS grammars have abi3 wheels | Only if ast-grep falls short |
| [Pyright](https://github.com/microsoft/pyright) (15.8k) | 1.1.414 | MIT | Python wrapper wheel; the tool needs Node | Optional checker |
| [ty](https://github.com/astral-sh/ty) (20.8k) | 1.5.0 | MIT | win_amd64 wheel, 15.9 MB | Optional checker, worth a trial |
| [jscodeshift](https://github.com/facebook/jscodeshift) (10.1k) / [recast](https://github.com/benjamn/recast) (5.3k) | 17.4.1 / 0.25.3 | MIT | npm | Not needed beside ts-morph |
| [Semgrep](https://github.com/semgrep/semgrep) (18.6k) | 1.190.0 | Engine LGPL-2.1; rules restricted | win_amd64 wheel, 61.6 MB | Skip |
| [Comby](https://github.com/comby-tools/comby) (2.7k) | 1.9.1 | Apache-2.0 | [README sends Windows users to WSL](https://github.com/comby-tools/comby#windows) | Skip |
| [SCIP](https://github.com/scip-code/scip) (969) | - | Apache-2.0 | See below | Ideas only |
| [Aider repo map](https://github.com/Aider-AI/aider/blob/main/aider/repomap.py) (50.6k) | last push 2026-05-22 | Apache-2.0 | - | Ideas only |
| [GritQL](https://github.com/biomejs/gritql) (4.6k) | - | MIT | Windows not checked | Skip |

## What the evidence says

### Pattern matchers cannot prove which SDK an object belongs to

- ast-grep says it has [no type information, control flow, data flow, taint analysis or constant propagation](https://ast-grep.github.io/advanced/tool-comparison.html). `$C.charges.create($$$)` matches any object with that shape.
- Its Python `replace` [does not substitute metavariables](https://ast-grep.github.io/guide/api-usage/py-api.html), and [`commit_edits` silently skips overlapping edits](https://github.com/ast-grep/ast-grep/blob/main/crates/pyo3/src/py_node.rs). If we adopt it, reject overlaps ourselves.
- Semgrep Community Edition analyses [within a single function only](https://docs.semgrep.dev/semgrep-code/semgrep-pro-engine-intro). Cross-file analysis is in the paid product.

### Semgrep licensing

The engine is LGPL-2.1. The maintained rules are under the [Semgrep Rules License v1.0](https://semgrep.dev/legal/rules-license): internal business use only, no distribution, no offering them as a service. Semgrep's docs say vendors [cannot use them in competing products or SaaS offerings](https://docs.semgrep.dev/licensing). Rules we write ourselves are a separate matter, but we do not need the engine.

### LibCST handles imports, not values

- [`QualifiedNameProvider`](https://github.com/Instagram/LibCST/blob/main/libcst/metadata/name_provider.py) resolves import aliases and returns several candidates for conditional imports. `FullyQualifiedNameProvider` also resolves relative imports.
- An ordinary assignment resolves to a [`LOCAL` name](https://github.com/Instagram/LibCST/blob/main/libcst/metadata/scope_provider.py). So for `client = Stripe(...)`, `client.x.y()` is not tied to the SDK. We must add that link.
- In the same source, star imports yield no qualified name, and names inside string annotations are not resolved.
- `TypeInferenceProvider` [needs Pyre and watchman](https://github.com/Instagram/LibCST/blob/main/docs/source/metadata.rst). Do not build on it.
- Output [keeps the file's encoding, indentation and newline style](https://github.com/Instagram/LibCST/blob/main/libcst/_nodes/module.py). Read and write bytes, never text mode, so Windows does not change line endings.

### Jedi is a good confirmer and an unsafe repo-wide search

- `get_references` stops after [30 parsed or 2,000 opened files](https://github.com/davidhalter/jedi/blob/master/jedi/inference/references.py), and only logs a debug message. On a large repo it misses sites silently. Do our own file scan and call `goto` / `infer` at exact positions.
- Jedi [stops inference early](https://github.com/davidhalter/jedi/blob/master/docs/docs/features.rst) on very large or complex code, and does not support `setattr()` or `__import__()`.
- Jedi [executes the Python binary of the selected environment](https://github.com/davidhalter/jedi/blob/master/jedi/api/environment.py). Never point it at a virtualenv in the customer repo. Pyright also [may run the configured interpreter, or `python`](https://github.com/microsoft/pyright/blob/main/docs/import-resolution.md), to find search paths.

### TypeScript 7 changes the TS/JS choice

- TypeScript 7.0 (July 2026) [shipped without an API](https://devblogs.microsoft.com/typescript/announcing-typescript-7-0/). 7.1 adds a [new, different API](https://devblogs.microsoft.com/typescript/announcing-typescript-7-1-beta/); npm `latest` is 7.1.2.
- ts-morph 29.1.1 still [bundles TypeScript 6.0.3](https://github.com/dsherret/ts-morph/blob/latest/packages/common/package.json). TS 7 support is [in progress](https://github.com/dsherret/ts-morph/issues/1621). A user's port to TS 7 was [slower, 199 s against 158 s](https://github.com/dsherret/ts-morph/issues/1685), because of many small compiler calls. The maintainer's own port, still being worked on when he wrote, has a native backend that he says is faster than ts-morph on TS 6 ([comment, edited 2026-09-06](https://github.com/dsherret/ts-morph/issues/1621)), so do not treat the slowdown as settled (corrected).
- **Design:** use ts-morph now, behind our own `Analyzer` interface. It carries its own compiler, so the customer's TypeScript version does not matter unless they use TS 7-only syntax or options.
- ts-morph [re-parses the file after each manipulation](https://github.com/dsherret/ts-morph/blob/latest/docs/manipulation/performance.md) and advises analysing first. Collect all spans, then edit once from the end of the file to the start.
- Recast [reprints only modified nodes](https://github.com/benjamn/recast#readme) but falls back to a generic printer. Span edits avoid that.

### SCIP indexers are a poor fit here

[scip-python](https://github.com/sourcegraph/scip-python) is a Pyright fork whose README suggests an 8 GB heap on out-of-memory errors. An [open issue reports a crash on Windows startup](https://github.com/sourcegraph/scip-python/issues/210) (reported against 0.6.6; I did not test 0.6.8). An index also does not make edits.

### Aider's repo map is for context, not detection

It ranks tree-sitter tags with [PageRank](https://github.com/Aider-AI/aider/blob/main/aider/repomap.py). That suits choosing context for the model. A ranked, truncated list must never decide which sites are affected.

## Precision and recall limits

- PyCG, a static Python call-graph tool, reported [about 99.2% precision and 69.9% recall](https://arxiv.org/abs/2103.00587). It measures call edges in general, not SDK calls, so it is a warning and not a forecast: static analysis of Python can be right about what it finds and still miss a lot.
- In an LLM library-migration study, GPT-4o got [94% of code changes right but only 64% of migrations passed the unit tests](https://arxiv.org/abs/2504.13272). Judge whole migrations with tests, not single edits.
- I found no published precision or recall for our exact task. We need our own labelled fixtures.

| Pattern | Expected result |
|---|---|
| Direct import, alias, `from x import y as z` | Exact |
| Client in a local or module variable | Exact with the tracker |
| Client on `self`, or returned by a factory | Usually found; confirm by type |
| Client passed as an unannotated parameter | Python: uncertain. TS: found if typed |
| Wrapper function around the SDK | Found inside the wrapper; callers need one more step |
| `getattr`, `client[name]`, dependency injection, `any` | Report only |
| `**kwargs` or object spread into the call | Site found; affected field may be unknown |
| Raw HTTP with a literal or constant URL | Found |
| Raw HTTP with a URL from config or environment | Report only |
| Response fields read far from the call | Partial; types help in TS |

## Exact approach: Python

1. **Scope.** Read manifests and lockfiles for the SDK and its version. List tracked files; skip vendored, generated and minified code. Count every skipped or unparseable file.
2. **Prefilter.** Scan bytes for the package name, API host and distinctive paths. Then add files that import a matching module, repeating until nothing new appears, or wrappers will be missed.
3. **SDK source without running it.** Download the old and new SDK as wheels, unpack them as zip files, and give Jedi an explicit [`sys_path`](https://github.com/davidhalter/jedi/blob/master/jedi/api/project.py) holding that folder. The default uses our own backend's packages, which may contain a different version of the same SDK. Keep `load_unsafe_extensions` off. Do not install or import them. Refuse source distributions, since building one runs code.
4. **Track bindings** with LibCST: constructor calls, assignments, `self.x`, `with ... as`, annotated parameters, return values of local factories. Two call levels are enough to start.
5. **Match** the resolved symbol (for example `stripe.PaymentIntent.create`) against the change record, then check that the changed argument or field is used.
6. **Confirm** uncertain sites with Jedi, running under our own interpreter and with a time limit per site.
7. **Raw HTTP.** Match `requests`, `httpx`, `aiohttp` and `urllib` calls. Fold constants, f-strings, `+` and `base_url` into a template such as `https://host/v1/users/{}`, then compare method, host and path with the OpenAPI path.
8. **Rewrite** with a LibCST transformer that changes only the target nodes. Parse again, run the transform a second time and require no change.

## Exact approach: TS/JS

1. Same scope and prefilter, over `.ts .tsx .js .jsx .mts .cts .mjs .cjs`, `import`, `require` and dynamic `import()`.
2. Get SDK types with `npm pack` of the exact version and unpack the tarball. If a full dependency tree is needed, install with scripts disabled, inside the sandbox.
3. Open one project per `tsconfig.json`. With no config, use `allowJs`. In a monorepo, run one package at a time and exit the process between packages.
4. Resolve the callee's symbol through aliases and re-exports. Accept it when its declaration is inside the SDK package. If types are missing, fall back to import tracking and lower the confidence.
5. Match `fetch`, `axios` (including `axios.create({ baseURL })`), `got` and `ky` for raw HTTP, with the same URL templates.
6. Save `{file, start, end, replacement, sha256}`. Check the hash, reject overlaps, apply from the end backwards. ts-morph offsets are JavaScript string offsets, so apply the edits in Node and not in Python.
7. Parse again and compare type errors before and after. Fail on new ones.

## Shared rules

- **Confidence.** `exact` (symbol resolved to the SDK): codemod allowed. `probable` (import evidence, type unknown): model proposes, and the PR marks it. `possible` (text match only): list in the PR, never edit.
- **No silent gaps.** The PR lists files skipped, parse failures, timeouts and unresolved sites. Never say "all usages fixed".
- **Version pins are call sites.** Stripe lets code pin the API version in [`stripe.api_version`, `apiVersion`, per request or in a header](https://docs.stripe.com/sdks/set-version), and an SDK otherwise uses the version current at its release. Find the pin before deciding that a customer is affected.
- **Codemod first, model second.** Renames, moved methods, renamed arguments and simple defaults are deterministic. Give the model only the enclosing function, the change record and the types. Pass its output through the same parse, span and type checks.
- **Diff guard.** Reject a patch that touches lines outside the planned spans, apart from imports and the manifest.
- **Type-check diff as a second detector.** Checking the same code against the old and new SDK types can reveal sites the matcher missed. It only helps where types reach, and not for behaviour changes.

## Performance and the 2.6 GB machine

- TypeScript's own figures for full builds on TS 6: [0.6 GB for tldraw, 1.0 GB for Playwright, 5.2 GB for VS Code](https://devblogs.microsoft.com/typescript/announcing-typescript-7-0/). They are build figures, not ts-morph figures, but large repos will clearly not fit in one process here.
- **Design:** one Node worker at a time, with a heap cap of about 1.5 GB. On failure, retry on prefiltered files only and lower the confidence.
- LibCST work is per file. Use two or three processes, not eight, and cache by content hash plus change ID.
- Measure on real repos before promising a size limit.

## First tests to write

1. Fixture repos for every row of the limits table, plus decoys such as an unrelated `client.charges.create`.
2. Report precision and recall per confidence level. Suggested gate: no wrong edits at `exact`.
3. Untouched files stay byte-identical, including CRLF, BOM, tabs and non-ASCII text.
4. Second run produces no diff.
5. A repo with over 30 matching files, to guard against Jedi's limit.
6. A repo containing a fake `.venv/Scripts/python.exe`, proving that we never run it.

## Not verified

- Speed and memory of LibCST, Jedi and ts-morph on real customer repos.
- Whether TypeScript 7.1's API offers find-references. The beta post does not mention it.
- `ty` as a call-site confirmer. Its docs list [definition and references support](https://github.com/astral-sh/ty/blob/main/docs/features/language-server.md); accuracy is untested.
- How well URL template matching works on real raw HTTP code.
