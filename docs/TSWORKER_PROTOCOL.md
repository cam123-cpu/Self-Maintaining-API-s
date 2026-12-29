# TypeScript worker protocol, version 1

Between `backend/sma/scan` (caller) and `tsworker/` (Node). Contract objects such as `CallSite`, `ChangeSpec`, `Edit` and `Abstention` are defined in `backend/sma/contracts.py`; this file only says where they appear.

## Process

- One process handles one request. It reads one UTF-8 JSON object from stdin until end of file, writes one UTF-8 JSON object and a newline to stdout, and exits.
- Start: `node --max-old-space-size=1536 tsworker/worker.mjs`, with a nearly empty environment and an empty working directory. One worker at a time.
- **The worker does no other input or output.** No file system, network or child process. Every file it needs is in the request, and it uses ts-morph with `useInMemoryFileSystem: true`. It never runs, imports or resolves customer code outside the request.
- Exit code 0 means stdout holds a valid reply, even when `ok` is false. Any other exit code, a timeout, invalid JSON or a second JSON value is a **crash**, and the caller raises `WorkerError`. The caller sets the timeout and kills the process tree.
- stderr is a debug log. The caller keeps at most 64 KB and never uses it as a result. It must not hold source code.
- Limits: request 128 MB, reply 32 MB. The caller checks the request before starting.
- Unknown fields are an error on both sides. Fields shown as `null` must be present.

## Byte offsets

All `*_byte` values count **UTF-8 bytes in the raw file, including a BOM**. Spans are half-open. TypeScript uses UTF-16 code units, so the worker converts at its edges:

1. Decode `content_b64` to raw bytes. Check `sha256`; a mismatch is `bad_request`.
2. If the bytes start with `EF BB BF`, set `bom = 3` and drop them before parsing; otherwise `bom = 0`.
3. Decode with `new TextDecoder("utf-8", { fatal: true, ignoreBOM: true })`. If it throws, skip the file with code `not_utf8`.
4. Give the text to ts-morph unchanged. Never normalize line endings.
5. `byte = bom + Buffer.byteLength(text.slice(0, offset), "utf8")`. For many offsets, build the table once.
6. Use `node.getStart()` and `node.getEnd()`, so leading comments and spaces are not in a span.
7. An offset inside a surrogate pair is a bug: reply with `internal`.

`line` and `end_line` start at 1 and count `\n`. A `\r\n` is one line end.

Example: in `"é = a.del()"`, `del` starts at UTF-16 offset 6 and byte 7. With a BOM it is byte 10. CRLF adds one byte per earlier line in both systems.

Edits always refer to the original file, never to a partly edited one. `replacement_b64` holds UTF-8 without a BOM. New text that spans lines uses the file's own line ending.

## Request

Common fields:

```json request
{
  "protocol": 1,
  "op": "scan",
  "files": [
    { "path": "src/pay.ts", "sha256": "<sha256>", "content_b64": "<base64>" }
  ],
  "tsconfig_path": "tsconfig.json",
  "sdk": {
    "package": "acmepay",
    "version": "5.0.0",
    "files": [{ "path": "index.d.ts", "sha256": "<sha256>", "content_b64": "<base64>" }]
  },
  "base_urls": ["https://api.acmepay.example/v1"],
  "changes": ["<ChangeSpec>"]
}
```

| Field | Meaning |
|---|---|
| `op` | `scan`, `codemod`, `contract` or `types` |
| `files` | Prefiltered repository files, with `RelPath` names. Source files end in `.ts .tsx .mts .cts .js .jsx .mjs .cjs`; the only other file allowed is the one named by `tsconfig_path` |
| `tsconfig_path` | Or `null`. The worker reads only `paths`, `baseUrl`, `jsx` and `allowJs`, and never follows `extends`, `references` or `plugins`. With `null` it uses `allowJs: true` |
| `sdk` | Or `null`. `.d.ts`, `.d.mts`, `.d.cts` and `package.json` files from the npm tarball, already unpacked by Python, with paths relative to the package root. The worker mounts them at `node_modules/<package>/`. **Old** version for `scan` and `codemod`, **new** version for `contract` and `types` |
| `base_urls` | `Release.base_urls` |
| `changes` | Full `ChangeSpec` objects, not only approved ones for `scan` |

Files are mounted under `/repo/`. Paths in replies are the request's paths, without that prefix.

Language: `.js .jsx .mjs .cjs` are `javascript`; everything else is `typescript`.

## Reply envelope

```json reply
{ "protocol": 1, "ok": true, "op": "scan", "result": { "sites": [], "skipped": [], "pins": [] } }
```

```json reply
{ "protocol": 1, "ok": false, "op": "scan", "error": { "code": "bad_request", "message": "files[0]: hash mismatch" } }
```

Error codes: `bad_request`, `unsupported_protocol`, `internal`. `op` is `null` when the request could not be read. A problem with one file or site is never an envelope error; it is reported in the result.

## `scan`

```json scan-result
{
  "sites": [
    {
      "change_id": "chg_0123456789abcdef",
      "language": "typescript",
      "path": "src/files.ts",
      "start_byte": 110,
      "end_byte": 113,
      "line": 5,
      "end_line": 5,
      "target": "openai/resources/files:Files.del",
      "confidence": "exact",
      "reason": "Receiver type is declared by the openai package",
      "window": { "start_byte": 60, "end_byte": 130 },
      "import_spans": [{ "start_byte": 0, "end_byte": 28 }]
    }
  ],
  "skipped": [{ "path": "src/broken.ts", "code": "parse_error", "detail": "3 syntax errors, first at line 9" }],
  "pins": []
}
```

- A site is a `CallSite` **without `id`**. Python adds it with `compute_site_id`.
- The span is the node named in the transform's docstring, and `import_spans` is empty for raw HTTP.
- Sites are sorted by `path`, `start_byte`, `change_id`.
- `exact` needs a declaration inside the SDK package, or a method and URL that fold completely to one operation. Import evidence without a type is `probable`. A name or path in text is `possible`.
- `skipped` codes: `not_utf8`, `parse_error`, `limit_reached`. A file with a syntax error has no sites. Every file is either analysed or listed here.
- A version pin is a site only when its literal is in `from_values`, or when its value cannot be read (`probable`). A pin that already has the new value is not a site.

`pins` lists every readable pin, whatever its value, for version detection:

```json scan-result
{
  "sites": [],
  "skipped": [],
  "pins": [{ "path": "src/pay.ts", "line": 7, "source": "http_header", "value": "2026-01-15" }]
}
```

`source` is `http_header` or `client_option`. `value` is a string literal; unreadable values are not listed.

## `codemod`

Extra request field: `sites`, full `CallSite` objects from the scan, with `id`. `changes` holds the changes they point to. Files must have the same hashes as in the scan.

```json codemod-result
{
  "results": [
    {
      "site_id": "site_0123456789abcdef",
      "edits": [
        {
          "path": "src/files.ts",
          "file_sha256": "<sha256>",
          "start_byte": 110,
          "end_byte": 113,
          "replacement_b64": "ZGVsZXRl",
          "site_id": "site_0123456789abcdef",
          "author": "codemod"
        }
      ],
      "abstention": null
    },
    {
      "site_id": "site_fedcba9876543210",
      "edits": [],
      "abstention": {
        "site_id": "site_fedcba9876543210",
        "code": "dynamic_arguments",
        "detail": "The call uses a spread argument"
      }
    }
  ]
}
```

- One result per requested site, in request order. Exactly one of `edits` (not empty) and `abstention` is set.
- A site that is not `exact`, or whose change has no transform, is `bad_request`: the planner made a mistake.
- Conditions for each transform are in its docstring in `contracts.py`. If a condition cannot be decided, abstain.
- Each edit is minimal: only the bytes that change. Edits of different sites must not overlap; if they would, both sites abstain with `conditions_not_met`.
- `linked_site_abstained` looks at all sites in the request, so send every site of a file together.

## `contract`

Runs on the files **after** the edits. Extra request field: `sites`, with spans already shifted to the edited files and the original `id`.

For an SDK change the worker decides, using the new SDK's types. For raw HTTP it only extracts facts; Python compares them with the new OpenAPI file, so both languages share one comparison.

```json contract-result
{
  "results": [
    {
      "site_id": "site_0123456789abcdef",
      "sdk": { "status": "passed", "detail": "Files.delete exists and 1 argument binds to its signature" },
      "http": null
    },
    {
      "site_id": "site_fedcba9876543210",
      "sdk": null,
      "http": {
        "method": "POST",
        "url": "https://api.acmepay.example/v1/payments",
        "headers": [{ "name": "AcmePay-Version", "value": "2026-10-01" }],
        "query": { "keys": [], "complete": true },
        "body": { "keys": [["amount"], ["payment_method"]], "complete": true },
        "response_reads": [["charges", "fee"]],
        "response_reads_complete": false
      }
    }
  ]
}
```

- `sdk.status` is `passed`, `failed` or `inconclusive`. `any`, a missing declaration or a spread is `inconclusive`. Exactly one of `sdk` and `http` is set.
- `method`, `url`, a header `value` or `body` is `null` when it is not literal. In `url`, each unknown path segment is `{}`.
- `keys` lists full paths to literal object keys, with `"*"` for array elements. `complete` is false after a spread, a computed key or a value that is not a literal object where one is expected.
- `response_reads` lists the paths read from the response **at this site only**. `response_reads_complete` is false when the response also goes somewhere the worker does not follow.

## `types`

Compares compiler errors. `files` is the edited version. Extra request field: `files_before`, same shape, holding the original content of only the files that changed.

```json types-result
{
  "status": "compared",
  "detail": "Compared 1 edited file",
  "errors_before": 1,
  "errors_after": 2,
  "new_errors": [
    { "path": "src/pay.ts", "line": 14, "code": 2353, "message": "Object literal may only specify known properties" }
  ],
  "unresolved_imports": ["react"]
}
```

- Only edited TypeScript files are reported. Syntactic and semantic errors count; warnings do not.
- An error is new when its `(path, code, message)` occurs more often after than before. Lines are not compared, because they shift.
- `status` is `inconclusive` when the changed package itself cannot be resolved. Other unresolved imports are listed; they become `any`, so Python mentions them in the check's detail.
- Settings are fixed, whatever the tsconfig says: `strict: true`, `noEmit: true`, `skipLibCheck: true`, `types: []`.

## Tests both sides must have

BOM, CRLF, `é`, an emoji before the site, an invalid UTF-8 file, a hash mismatch, an empty `files` list, unknown `op`, and a request cut off in the middle.
