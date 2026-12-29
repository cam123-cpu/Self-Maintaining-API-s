# Change detection research

Checked 2026-12-28. Facts come from primary sources read that day. Nothing third-party was installed or run, so tool behaviour below is read from docs and source, not tested. GitHub stars and dates came from `gh api`.

## Decision

1. Use **oasdiff** (Apache-2.0) for OpenAPI, as a pinned native Windows binary called by subprocess.
2. Run `oasdiff changelog`, **not** `oasdiff breaking`, and apply our own severity. This matters most; see the next section.
3. Use **griffelib** (ISC) for Python SDKs, statically, on wheels we unpack ourselves.
4. Trial **semver-checks** (MIT) for TypeScript behind an adapter. It is young and has false alarms. Keep a small compiler-based fallback in mind.
5. Treat changelogs and headers as **hints that explain or trigger** a change, not proof of one.
6. Leave GraphQL and protobuf for later, but keep the event model neutral so they fit.

## Main finding: provider-safe is not customer-safe

Diff tools ask "did the provider follow the rules?". We ask "will this customer's code stop working?". oasdiff's defaults differ from our need in these cases:

| Change | oasdiff default | What we need |
|---|---|---|
| Endpoint removed after being deprecated | INFO if it had no sunset date; ERR if removed before its sunset date; not reported at all on or after that date (corrected) | Breaking for anyone still calling it |
| Deprecated required response property removed | Same three outcomes as above (corrected: row added) | Breaking if the customer reads it |
| Request parameter or property removed, never deprecated | WARN | Breaking or silently ignored; check usage |
| Optional response property removed | INFO | Breaking if the customer reads it |
| Request default changed | INFO | Silent behaviour change if the customer omits the field |
| Response enum value added | ERR | Risky only for exhaustive matches |

Sources: [deprecation table](https://github.com/oasdiff/oasdiff/blob/main/docs/DEPRECATION.md), [rules.go](https://github.com/oasdiff/oasdiff/blob/main/checker/rules.go). `breaking` prints only ERR and WARN; `changelog` prints all three ([docs](https://github.com/oasdiff/oasdiff/blob/main/docs/BREAKING-CHANGES.md)).

The "not reported once sunset passes" case loses data. Options: remove `x-sunset` and `deprecated` from in-memory copies before diffing (keep the originals as evidence), or compute removed operations and fields ourselves as a cross-check. Also pass `--stability-level draft`, since draft and alpha endpoints are skipped by default ([docs](https://github.com/oasdiff/oasdiff/blob/main/docs/STABILITY.md)).

**Real example.** We compared GitHub's published [2022-11-28 and 2026-03-10 specs](https://github.com/github/rest-api-description/tree/main/descriptions/api.github.com) with a small script of our own. It only compared direct properties of named component schemas.

- Both have 1,307 operations. None was added or removed, but 21 of them changed in place: responses, request bodies or a description. For example, `POST /repos/{owner}/{repo}/issues` lost the request property `assignee`. (corrected: a claim that "no operations changed" is wrong)
- One whole component schema, `gist-history`, is gone too. It is not in the count of 36 below. (corrected)
- 36 component properties are gone. 18 were optional in the old spec, so oasdiff's documented default for those in responses is INFO.
- Only 9 of the 36 carried `deprecated: true`.
- Both files say `info.version: 1.1.4`. **Never use `info.version` to detect change.** Hash the content.
- Parsing both 14.6 MB JSON files took about 139 MB of Node memory. oasdiff's memory use on them is untested.

This pair is a good public demo fixture (repo is MIT). GitHub also publishes [migration notes](https://docs.github.com/en/rest/about-the-rest-api/breaking-changes) such as "read `resources.core` instead of `rate`", which can act as an answer key.

## OpenAPI tools

| Tool | License | State | Windows, no Docker | Coverage | Use |
|---|---|---|---|---|---|
| [oasdiff](https://github.com/oasdiff/oasdiff) | Apache-2.0 | v1.46.0, 2026-12-16; 1,531 stars | Yes: 7.3 MB amd64 archive, or npm with no install script | OpenAPI 3.0, 3.1, reads 3.2. About 835 message ids by our count (approximate; includes non-breaking ones) | **Dependency** |
| [openapi-changes](https://github.com/pb33f/openapi-changes) | Apache-2.0 | v0.6.0, 2026-12-21; 366 stars | Yes: native binary; the npm package runs a postinstall script | OpenAPI, AsyncAPI 3, JSON Schema; JSON report; configurable rules | Backup, or for AsyncAPI |
| [OpenAPITools/openapi-diff](https://github.com/OpenAPITools/openapi-diff) | Apache-2.0 | 2.1.8, 2026-12-21; 1,105 stars | Needs Java | README claims OpenAPI 3.0 | Skip: JVM memory, less coverage |
| [Optic](https://github.com/opticdev/optic) | MIT | **Archived**; last release 2025-08 | npm | OpenAPI | Avoid; ideas only |
| [Azure/openapi-diff](https://github.com/Azure/openapi-diff) | MIT | README: retired 2026-07-01 | npm | Azure Swagger | Avoid |

Why oasdiff: `json` output has a rule id, operation, path, source line and a 12-character fingerprint, and `oasdiff schema` prints its JSON Schema ([output](https://github.com/oasdiff/oasdiff/blob/main/docs/OUTPUT-FORMATS.md), [fingerprint](https://github.com/oasdiff/oasdiff/blob/main/docs/FINGERPRINT.md)). Each check is also tagged by area, kind, action, effect and direction ([checks](https://github.com/oasdiff/oasdiff/blob/main/docs/CHECKS.md)). We can map by tags instead of by hundreds of ids.

Traps:

- **SSRF.** It follows external `$ref`s by default. Always pass `--allow-external-refs=false`; the `=` is required. Exit code 123 means a ref was refused ([docs](https://github.com/oasdiff/oasdiff/blob/main/docs/EXTERNAL-REFS.md)).
- **Known gaps.** Callbacks, parameters that use `content`, and object properties inside response headers ([list](https://github.com/oasdiff/oasdiff/blob/main/docs/BREAKING-CHANGES.md#known-limitations)).
- **allOf.** Without `--flatten-allof`, changes inside `allOf` are at most warnings. That flag is beta ([docs](https://github.com/oasdiff/oasdiff/blob/main/docs/ALLOF.md)).
- **Shared schemas.** A change is reported once per payload, listing up to three properties plus a count ([docs](https://github.com/oasdiff/oasdiff/blob/main/docs/SHARED-SCHEMAS.md)). Expand the schema ourselves to find every affected field.
- **Fingerprints** can change when the base spec changes. Include both spec hashes in our own dedupe key.
- **Renames.** Path parameter renames are matched. We found no field or endpoint rename rule in the ids we read, so expect remove plus add.
- **Hosted service.** Do not use the hosted MCP server or `--open` with private specs; both involve oasdiff's service.

## Python SDKs: griffe

[griffe](https://github.com/mkdocstrings/griffe): ISC, 2.5.0 (2026-12-21), Python 3.11+, 714 stars. The core is `griffelib`, whose base install has no required dependencies ([PyPI](https://pypi.org/pypi/griffelib/json)).

It reports: parameter moved, removed, changed kind, changed default, became required, added as required; return type changed; object removed or changed kind; base class removed ([enum](https://github.com/mkdocstrings/griffe/blob/main/packages/griffelib/src/griffe/_internal/enumerations.py)).

Gaps confirmed in [diff.py](https://github.com/mkdocstrings/griffe/blob/main/packages/griffelib/src/griffe/_internal/diff.py):

- `ATTRIBUTE_CHANGED_TYPE` exists in the enum but the attribute check yields nothing (a TODO). Typed model fields that change type are missed.
- Parameter annotation changes are not compared.
- Decorator changes are not checked.
- A removed parameter is not reported when the new signature has suitable `*args`/`**kwargs`. Many SDKs use `**kwargs`, so this can hide real breaks.
- No rename detection.

Add our own pass over griffe's object tree for attribute types, parameter annotations and swallowed parameters.

**Security.** griffe's PyPI loader runs `pip install --no-deps` without `--only-binary`, and its docs say source distributions are supported ([loader.py](https://github.com/mkdocstrings/griffe/blob/main/packages/griffelib/src/griffe/_internal/loader.py)). Building an sdist can run its code. Instead download the wheel, check its hash, unzip it with path checks, and call `load(..., allow_inspection=False)`. Never import the package. If there is no wheel, unpack the sdist and read the source without building.

## TypeScript SDKs

| Tool | License | State | Verdict |
|---|---|---|---|
| [semver-checks](https://github.com/kyungseopk1m/semver-checks) | MIT | Created 2026-04; 1 star; about 420 npm downloads last week; pushed 2026-12-24 | Best fit. Trial behind an adapter, pinned |
| [@microsoft/api-extractor](https://github.com/microsoft/rushstack/tree/main/apps/api-extractor) | MIT | 7.61.2, mature | API snapshot for review; its [docs page](https://api-extractor.com/pages/overview/demo_api_report/) describes no breaking classification. Ideas or snapshots only |
| [tsdiff](https://github.com/evrys/tsdiff) | MIT | 0 stars, last push 2026-04; README says prototype, "don't rely on it" | Ideas only: checks assignability old to new |
| [@clerk/break-check](https://github.com/clerk/break-check) | MIT | 3 stars | Built on API Extractor per search result; not examined |
| [arethetypeswrong](https://github.com/arethetypeswrong/arethetypeswrong.github.io) | MIT | 1,618 stars | Not a version diff tool |

semver-checks has over 40 breaking rules, JSON output and a `proven` or `heuristic` label. Its author's own 60-pair test reports strict mode at 46.2% precision and 92.3% recall ([accuracy](https://github.com/kyungseopk1m/semver-checks/blob/main/docs/accuracy.md)). That is self-reported, and the author notes many "false" alerts were real for other callers. So **use it to nominate changes, then prove impact by compiling the customer's call site against old and new types**. It says npm-spec comparisons can install dependencies; set that off or unpack tarballs ourselves ([security scope](https://github.com/kyungseopk1m/semver-checks/blob/main/SECURITY.md)).

**Compiler trap.** npm's latest `typescript` is 7.1.2 and its package exports no longer look like the old `ts.*` API ([registry](https://registry.npmjs.org/typescript/latest)). API Extractor pins 6.0.3 and semver-checks uses `ts-morph`. Give our detector its own pinned TypeScript 6, apart from the frontend.

## GraphQL and protobuf (later)

- **GraphQL.** [graphql-js](https://github.com/graphql/graphql-js/blob/main/src/utilities/findSchemaChanges.ts) (MIT) defines 16 breaking and 7 dangerous types. [graphql-inspector](https://github.com/graphql-hive/graphql-inspector) (MIT) has finer types with structured metadata, and an option to mark a change safe based on usage. Both are npm packages, so no Docker. Prefer inspector.
- **Protobuf.** [buf](https://github.com/bufbuild/buf) (Apache-2.0, v1.76.0) ships Windows binaries of about 50 MB. Its [rules](https://buf.build/docs/breaking/rules/) come in four levels: FILE, PACKAGE, WIRE_JSON, WIRE. Use PACKAGE for generated-code users and WIRE_JSON for JSON users.

## Where changes are announced

| Source | Finding | Use |
|---|---|---|
| Spec file in Git | GitHub, Stripe, OpenAI publish MIT-licensed specs. Commit Atom feeds return ETags | **Primary.** Fetch both commits, hash, diff |
| PyPI | [Per-project release RSS](https://docs.pypi.org/api/feeds/); JSON has `yanked` | SDK release trigger |
| npm registry | Per-version `deprecated` message. Full `stripe` document is 2.9 MB; ask for the [abbreviated form](https://github.com/npm/registry/blob/main/docs/responses/package-metadata.md) | SDK release trigger |
| GitHub releases Atom | Works without a token; returns ETags | Trigger and prose |
| [Stripe changelog](https://docs.stripe.com/changelog.md) | Markdown table with a "Breaking change?" column (360 Breaking, 747 Non-breaking rows on this date). Entries we opened list each field per SDK language and give migration steps | Best structured prose source. The `.rss` URL we tried is 404 |

Do not depend on `github/rest-api-description` or `openai/openai-openapi` releases: their newest releases date from 2022 and 2023, while commits continue. Watch the file, not releases.

An LLM may read changelogs to propose a rename, replacement or behaviour change. It must return the exact quoted sentence, and we check that the quote exists in the saved page. Changelog text is untrusted: keep it away from tools and credentials.

## Deprecation and Sunset headers

- [RFC 9745](https://www.rfc-editor.org/rfc/rfc9745.html) `Deprecation`: Standards Track, March 2025. Value is a structured date: `Deprecation: @1688169599`. It may be in the future.
- [RFC 8594](https://www.rfc-editor.org/rfc/rfc8594.html) `Sunset`: Informational, May 2019. Value is an HTTP date. A past date means now.
- Both are hints, both cover only the returned resource unless the provider documents more, and Sunset must not be earlier than Deprecation.
- Both define a `Link` relation (`deprecation`, `sunset`) that can lead to a migration guide.

**Real servers differ from the RFC.** GitHub documents `Deprecation` as an HTTP date, not `@seconds` ([docs](https://docs.github.com/en/rest/about-the-rest-api/api-versions)). A live call on version 2022-11-28 listed both headers in `Access-Control-Expose-Headers` but sent neither. The parser must accept `@seconds`, HTTP dates and the older `true` form (the last from earlier drafts; unverified here), and keep the raw value.

Headers say *when*, never *what to change*. We also cannot see a customer's traffic by scanning code. Use them to set urgency, through a probe of safe public GET endpoints or a later opt-in client hook. Never follow a `Link` URL without SSRF checks.

## Change taxonomy

Two fields, kept separate:

- **contract_effect**: `breaking`, `conditional`, `behavioral`, `deprecation`, `additive`, `unknown`
- **customer_impact**: decided after the code scan: `confirmed`, `possible`, `none_found`

`Auto-fix` means a codemod can do it without an LLM once usage is resolved.

| # | Kind | Contract effect | Detected by | Auto-fix |
|---|---|---|---|---|
| 1 | `operation.removed` | breaking | oasdiff | Only with a known replacement |
| 2 | `operation.moved` (path or method) | breaking | remove + add pair | Yes, when confirmed |
| 3 | `request.field_removed` | conditional | oasdiff | Usually: drop the argument; needs review |
| 4 | `request.field_renamed` | breaking | remove + add pair, changelog | **Yes** |
| 5 | `request.field_required` (new or became) | breaking | oasdiff | No: the value is a business choice |
| 6 | `request.type_changed` | breaking | oasdiff | Simple casts only |
| 7 | `request.constraint_tightened` (enum, max, pattern) | breaking | oasdiff | Enum rename only |
| 8 | `request.default_changed` | behavioral | oasdiff INFO | Yes: pass the old default explicitly |
| 9 | `response.field_removed` | conditional | oasdiff, including INFO | Only with a replacement |
| 10 | `response.field_renamed_or_moved` | breaking | pair, changelog | **Yes** |
| 11 | `response.type_changed` or `became_nullable` | breaking | oasdiff | Partial; LLM or null guard |
| 12 | `response.enum_added` | conditional | oasdiff | No; suggest a default branch |
| 13 | `response.status_or_media_changed` | breaking | oasdiff | No |
| 14 | `auth.changed` (scheme, scope, header) | breaking | oasdiff | No; always human |
| 15 | `server.changed` (base URL, API version pin) | conditional | own check, changelog | Yes, for literals |
| 16 | `sdk.symbol_removed` or `renamed` | breaking | griffe, semver-checks | Yes, if renamed |
| 17 | `sdk.signature_changed` (moved, kind, required, removed) | breaking | griffe, semver-checks | Often: turn positional into keyword |
| 18 | `sdk.type_changed` (return, field, base class) | conditional | griffe plus our pass, semver-checks | Rarely |
| 19 | `lifecycle.deprecated` or `sunset` | deprecation | spec flag, headers, changelog, registry | As the replacement kind |
| 20 | `behavior.changed` (pagination, rate limits, ordering, errors) | behavioral | changelog only | No; report with quote |

Any unmapped rule becomes `unknown` and is shown. Never drop it.

**First release:** 1, 4, 5, 9, 10, 16, 17 for full fixes; the rest as detection only. Renames are the best deterministic demo.

### Rename detection

No tool we chose reports field renames, and renames are the easiest thing to fix. Make candidates from remove/add pairs in the same schema and direction. Score on equal type, equal description, name similarity and position. Then require one of:

1. the provider states it (changelog quote, spec description or extension), or
2. a human confirms it.

A score alone must not open a PR as a fact. The same old field can map to different places: GitHub's `rate` moved to `resources.core`.

### Event record

```
ChangeEvent
  id               sha256(provider, base_hash, revision_hash, kind, location)
  provider, surface            openapi | python_sdk | ts_sdk | graphql | protobuf
  base, revision               version label, URL, commit, sha256
  kind, direction, contract_effect
  location                     method, path, JSON pointer, or symbol path
  before, after                schema or signature fragment
  replacement                  target, basis (stated | inferred), quote, source URL, or null
  effective_at, sunset_at
  evidence[]                   tool, tool version, rule id, raw output, source line
  confidence                   proven | stated | inferred
```

## Pipeline

1. **Watch.** Poll with `If-None-Match`. Save raw bytes and SHA-256.
2. **Check input.** Size cap, timeout, no external refs, no YAML alias bombs, pretty-print minified JSON.
3. **Diff.** Run the pinned tool in a subprocess with a timeout, one at a time (about 2.6 GB RAM free).
4. **Cross-check.** Our own small pass counts removed operations and fields. Any item missing from the tool output is an alarm.
5. **Normalize** to `ChangeEvent`, pair renames, attach changelog quotes.
6. **Map surfaces.** Customers call either raw HTTP or an SDK. Diff both, and link them by operation where possible.
7. **Scan.** Only events that touch used symbols move on.

**What to compare.** The base is the version the *customer* uses (lockfile or pinned API version header), not the provider's previous release. Diffing only neighbouring releases misses customers who are several versions behind.

## Tests to write

- One small before/after fixture per taxonomy row, plus a no-change and an additive-only case.
- A removal after deprecation, with sunset in the past: must still produce an event.
- The GitHub 2022 to 2026 pair: the event list must include `rate`, `use_squash_pr_title_as_default` and `authorizations_url`.
- An external `$ref` to a metadata IP must be refused.
- The same input run twice gives the same ids.

## Not verified

- No tool was run. oasdiff speed and memory on 15 MB specs, and semver-checks on Windows, need a short trial.
- oasdiff's exact rule count. 835 is our count of message keys, excluding comments and descriptions.
- How many providers send Deprecation or Sunset. Only GitHub was checked.
- Whether oasdiff reports GitHub's nested or inline changes that our script ignored.
- semver-checks accuracy figures are the author's.
- The npm change stream at `replicate.npmjs.com/_changes` answered, but its terms and limits were not checked. Per-package polling is enough.
