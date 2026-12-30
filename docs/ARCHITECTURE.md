# Architecture

Version 1 design, 2026-12-28. Evidence is in `docs/research/`; this file holds the decisions. "Judgement" marks a choice our own evals must still confirm. The working package name is `sma`; the product name is not decided.

## 1. The product

When an API provider ships a breaking change, we read what changed, find the call sites in a customer's Python or TypeScript/JavaScript repository, write the smallest fix we can justify, check it, and open one pull request that says exactly what was and was not verified. When we cannot justify a fix, we say so and list the affected lines instead. A human always merges.

**The honest gap.** The idea is not new. [apimend](https://github.com/manohosnyy/apimend) (Apache-2.0) already does most of this loop for Python, and GitHub's own agents fix code that a package bump breaks. We do not claim to be first. We aim at three things that still look open:

1. **Proof when the customer's tests are weak.** Every edited site is checked against the new API contract without running customer code, and we report whether a test executed it.
2. **TypeScript as well as Python**, with the same checks.
3. **Published accuracy**: a reproducible benchmark that counts wrong edits first.

We differ from apimend instead of forking it. Its design is worth reading, and we copy no code from it in v1.

**The baseline to beat** is a developer who hands a coding agent the migration guide. If we do not find more call sites or make fewer wrong edits than that, the product has no reason to exist.

## 2. Rules that code enforces

| # | Rule | Enforced by |
|---|---|---|
| R1 | Never merge | The GitHub client has a closed list of allowed routes. The two merge endpoints are not on it. Refs outside `refs/heads/sma/` are refused |
| R2 | Abstain and report instead of guessing | Every fixer returns edits **or** an `Abstention` with a reason. An empty result without a reason is an error |
| R3 | The PR states what was and was not verified | The PR is a template over a ledger of named checks. If any check name is missing, rendering fails |
| R4 | Untrusted text never becomes instructions | The model has no tools. Specs, changelogs and customer code are passed as JSON-encoded data. Output is a typed object that passes a deterministic gate |
| R5 | Customer tests do not run by default | `SMA_TEST_EXECUTION=off` is the default. The only other v1 value is `fixtures`: our own repos, matched by content hash. Anything else needs a runner with `is_security_boundary = True`, and v1 ships none |
| R6 | A model can lower confidence, never raise it | Labels are computed from the ledger. The reviewer's output can only move a label down |
| R7 | No fix without human approval of the change | An operator approves each `ChangeSpec` once. The approval is bound to a hash of its content, so an edited change needs a new approval |

## 3. Shape of the system

Two flows, one Python process, one SQLite file, and short-lived child processes for TypeScript work and spec diffs.

```
PROVIDER FLOW (once per release)
  old + new spec or SDK --> detect --> Release { ChangeSpec[] } --> operator approves

REPOSITORY FLOW (once per repository and release)
  snapshot -> scan -> plan -> fix -> gate + verify -> review -> deliver
                               |                                 |
                 codemod | model | report           PR | draft PR | patch | report
```

The orchestrator is a plain Python state machine that saves a row per stage. It uses no agent framework, and no model chooses the next step. Published results favour this shape: Agentless beat the open-source agents of its time with a fixed pipeline, and Google's migration teams report that LLM planning was often not needed.

The large team of agents that **builds** this project is a separate thing from the **product**, which stays small and predictable.

**Four zones.** No component both reads untrusted text and holds a credential that can change GitHub.

| Zone | Reads untrusted text | Secrets | Effect outside |
|---|---|---|---|
| Fetcher | As bytes | None | GET to allowlisted provider hosts |
| Analyzer and fixer | Yes | Model key, only inside the HTTP client | Calls the Claude API |
| Test runner | Executes it (fixtures only in v1) | None; empty environment | None intended |
| Publisher | Only the gated patch and typed fields | Mints a one-hour, one-repo token | One branch, one PR |

In v1 these are modules, not separate machines. That is acceptable only because v1 is single-user, bound to loopback, and executes no outside code.

## 4. Pipeline, stage by stage

Shared behaviour: each stage takes and returns a Pydantic model saved as a JSON artifact named by its SHA-256. A restarted run resumes after the last finished stage. Every stage has a timeout. An unexpected exception ends the run as `tool_error`, never as "nothing found". So does a second crash of the whole process during the same stage, because one file could otherwise crash every restart. A normal stop does not count: the stage is left behind after a moment and starts again next time. The kill switch is checked before every stage and before every GitHub write.

### 4.1 Detect (provider flow)

- **Input:** provider ID, from-version, to-version, and two spec files or two SDK wheels. Sources are a fixed provider catalog or files given on the command line. There is no free-form URL field.
- **Output:** `Release` with `ChangeSpec[]`.
- **Identity first:** both files must prove which package and version they are before anything is compared. See section 16, "Artifact identity".
- **OpenAPI:**
  1. Check size and depth limits. Refuse remote and `file:` references.
  2. Run the pinned oasdiff binary: `changelog -f json --allow-external-refs=false --stability-level draft`. Never use `breaking`; it hides removals that break customers.
  3. Run it in an empty directory with `OASDIFF_CONFIG` unset, because it loads config files from the current directory.
  4. Apply our own severity. Unmapped rules become `unknown` and are shown.
- **Cross-check:** a small pass of our own lists removed operations and fields. oasdiff omits removals whose sunset date has passed, so anything it missed is added and flagged.
- **Python SDKs:** `griffelib` with `allow_inspection=False`, on wheels we download, hash and unzip. Never its PyPI loader, never a source distribution.
- **TypeScript SDKs:** v1 has no automatic diff. Changes come from reviewed change packs, and the worker checks that each old and new symbol exists in the two npm tarballs.
- **Change packs** (`sma/packs/*.json`): hand-written, source-linked statements such as "`rate` moved to `resources.core`". A pack supplies the replacement; the diff supplies the proof that something changed.
- **Prose changelog (needs a key):** the model proposes a `ChangeSpec` with an exact quote, and code checks that the quote exists in the saved page. These have `basis = prose`, are alerts only, and can never drive an edit.
- **Rename pairing:** a remove and an add in the same schema make a candidate. It becomes usable only with a provider quote or an operator's explicit confirmation.
- **Failure:** a refused reference, parse error, timeout or missing oasdiff binary fails the release with that reason. A partial diff is never saved as complete.

### 4.2 Snapshot

- **Input:** a registered repository: fixture, local folder, or GitHub repository.
- **Output:** `Snapshot`: a list of path, size, mode and hash, plus a base ID.
- **How:** Local folders are walked without following links. GitHub repositories come as one API tarball at a fixed commit. **We never run `git` on customer content**, which avoids hooks, fsmonitor and clone vulnerabilities.
- `.env*`, key files, `.git`, vendored folders and files over 1 MB are left out, and every omission is recorded. So is any other name (hard link) of a secret file in the folder.
- **Failure:** symlinks, submodules, unsafe or case-colliding paths are skipped and listed. An unsafe archive fails the run.

### 4.3 Scan

- **Input:** `Snapshot`, `Release`.
- **Output:** `ScanReport`: detected version, `CallSite[]`, skipped files with reasons, and a `complete` flag.
- **Prefilter:** a byte search for package name, host and known paths, then files that import a matching file.
- **Python:** LibCST qualified names plus our own binding tracker, which follows clients through variables, `self.x`, `with ... as` and local factories, two levels deep.
- **TypeScript/JavaScript:** a one-shot Node worker using ts-morph, with SDK types unpacked from the npm tarball. One worker at a time, 1.5 GB heap cap. It reads only the `paths`, `jsx` and `allowJs` fields of a `tsconfig.json`.
- **Raw HTTP:** constants, f-strings and base URLs are folded into a template such as `https://host/v1/users/{}`, then matched on method, host and path.
- **Version pins are call sites**, for example the `X-GitHub-Api-Version` header.
- **Confidence:** `exact` (symbol or URL fully resolved), `probable` (import evidence, value uncertain), `possible` (text match only).
- **One response, many places:** if a response is changed, tested for the moved field or given to unknown code anywhere, none of its reads is `exact`.
- **Failure:** a file that cannot be parsed or times out is listed and sets `complete = false`. So does a file that no Python or JavaScript engine would load. So do submodules, linked folders, code files over the size limit, and files of a kind we do not read (`.vue`, `.ipynb`, other languages) that name the API. For an HTTP API that includes settings files that also hold a command such as `curl`; for an SDK, any file that imports it, such as a shell script or a template. The files read together have a limit: 800,000 words and symbols for Python, 4 million for scripts, and 20 MB for each. The rest is listed. A worker crash is retried once on prefiltered files only, and no site from that retry can be `exact`.
- Jedi is not in v1. Add it only if measured recall stays below target.

### 4.4 Plan

Deterministic. **Input:** scan, release, approvals. **Output:** a route and reason per site, and a delivery mode.

| Route | When |
|---|---|
| `codemod` | Site is `exact`, the change is approved, and it has a `transform` whose conditions hold here |
| `model` | Site is `exact` or `probable`, the change is approved and has a stated replacement, the repository allows model use, and a key exists |
| `report` | Everything else: no replacement, a business choice, `possible` sites, auth changes, prose-only changes |

**Merge-safety rule.** The PR must work the moment it is merged. Each `ChangeSpec` says whether the new code also works on the old version.

- `works_on = both`: the edit may ship alone.
- `works_on = new_only`: it may ship only if the repository is already on the target version, or if the patch also moves the version pin **and** every affected site in that workspace is fixed **and** the scan is complete.
- Otherwise the result is `patch_only`: we produce the patch and say which upgrade it must be merged with. We open no PR.
- A version pin moves only under the same "every site fixed, scan complete" condition.

v1 never edits manifests or lockfiles, so an SDK change on a repository that has not upgraded yet is `patch_only`.

**Failure:** an unknown current version makes every `new_only` change `patch_only`. If there are no affected sites and the scan is complete, the outcome is `no_action`. If the scan is incomplete, the outcome is `report_only`, never "you are fine".

### 4.5 Fix

- **Input:** planned sites. **Output:** `Edit[]` and `Abstention[]`.
- **One edit format for both languages:** path, file hash, start byte, end byte, replacement bytes. One Python function applies all edits, from the end of the file backwards. It checks the hash and rejects overlaps, so untouched bytes, CRLF and BOM survive. LibCST supplies UTF-8 byte spans; the Node worker converts its string offsets before replying.
- **Codemods** implement a closed set of five transforms: `rename_symbol`, `rewrite_args`, `rename_request_field`, `move_response_field`, `set_version_pin`. Anything else is not a codemod. A `**kwargs`, spread or computed key at the site causes an abstention.
- **Model fixer:** receives one `ChangeSpec`, the enclosing function, the file's imports and the relevant new types. It returns search/replace pairs or `give_up`. Each search string must match exactly once inside the allowed window.
- **Failure:** a failed codemod is not retried; the site becomes a report. The model gets at most three attempts, each from a clean copy with a short typed error. It stops early on the same error twice, the same diff twice, a forbidden edit, a refusal or the cost limit. After dropping any site, the merge-safety rule runs again.

### 4.6 Gate and verify

The gate runs before anything is pushed. Even a draft PR from a same-repository branch can probably run in the customer's CI with their secrets, so checking after the push is too late.

- **Input:** snapshot, edits, plan, new spec or SDK. **Output:** `VerificationReport`, with one row per check. Status is `passed`, `failed`, `inconclusive` or `not_run`.

| Check | What it proves | If it fails |
|---|---|---|
| `edits_apply` | Hashes match, no overlaps | No PR |
| `allowed_paths` | Only scanned files; never CI, tests, build config, manifests, lockfiles, dotfiles, agent files | No PR |
| `edit_windows` | Each change is inside a reported site's window or its imports | No PR |
| `forbidden_content` | The code is read as tokens, and only known names and abilities may be added. No new process, file or network ability, import, address, weaker TLS check, computed name, encoded or hidden text, unless the approved change contains it. An edit written by the model must also make only the approved change at the approved place: both versions are compared statement by statement, and any other difference is refused | No PR |
| `secrets` | No credential pattern in the diff or PR text | No PR |
| `parses` | Python or JavaScript would load every edited file. It is compiled and never run. An import that does not exist is not noticed | No PR |
| `idempotent` | A second run makes no further edit | No PR |
| `old_usage_gone` | A rescan finds no old usage at the edited sites | No PR |
| `new_contract` | The new call matches the **new** spec: method, path, literal request keys, required fields, response path. For SDKs, the symbol exists and the arguments bind to its signature | No PR |
| `types_delta` | Planned: no new TypeScript compiler errors in edited files. Not built in v1, so it is always `not_run`, and a TypeScript fix is at best `partly_verified` | No PR |
| `tests_baseline` | The repository's tests before the change | Recorded |
| `tests_after` | No test fails that did not fail before | No PR |
| `changed_lines_executed` | Which edited sites a test executed | Lowers the label |
| `sites_resolved` | No affected site was left unfixed | Lowers the label, and listed |

`new_contract` is our main answer to weak tests, and it needs no code execution. It cannot see values built at run time; those are `inconclusive`.

- **When tests run (fixtures only):** Python uses pytest under `coverage`; JavaScript uses Node's built-in test runner with the raw V8 coverage. A line counts as executed only when all of it ran, so a function on one line that nothing called does not count. Only passed tests count. In Python the whole statement must also have ended without an error at least once; V8 does not report that, so JavaScript has this gap, and the check says so. If tests share a name and one of them does not pass, `tests_after` is `inconclusive`. The harness starts from an empty environment, allows 10 minutes, kills the whole process tree, records command and exit code itself, and compares per test. Zero tests, or fewer than the baseline, is `inconclusive`.

**Labels:**

| Label | Rule |
|---|---|
| `verified` | Every check that applies to the language passes, tests ran before and after, every edited site was executed, and every edit is a codemod |
| `partly_verified` | Tests ran with no new failure, but a site was not executed, a check is inconclusive, a site is unresolved, or an edit came from the model |
| `not_verified` | Static checks pass but tests did not run |
| `rejected` | A "No PR" check failed |

`verified` still does not mean correct: mocked tests may never reach the real API. The PR says so.

### 4.7 Review

- **Input:** change, diff, verification report. The reviewer has a fresh context and never sees the fixer's reasoning.
- **Output:** typed objections, each naming a site and a reason code.
- **When:** only if the diff has model-written edits and a key exists.
- **Failure:** refusal, error or no budget is recorded as `review: not_run`. An objection turns a PR into a report. A silent reviewer adds no credit.

### 4.8 Deliver

- **Input:** the full bundle. **Output:** `PullRequestDraft`, then `Delivery`.

| Label | Result |
|---|---|
| `verified` | Normal PR |
| `partly_verified` | Draft PR |
| `not_verified` | Draft PR if the repository opted in, otherwise patch plus report |
| `rejected`, `patch_only`, `report_only` | No PR. Report, with the patch when it is safe to show |

- **Dry run is the default.** It writes `pr.md`, `pr.json` and `change.patch` to the run's folder and shows them in the dashboard.
- **GitHub mode** needs four switches: `SMA_PUBLISH=github`, App credentials, the repository on the server allowlist, and `allow_publish` on the repository. It stays off until the manual live test in section 12 is done.
- **Our commits carry a seal,** a code made with the app's private key over the change, patch, tree and parent. A PR is reported as `open` only if its newest commit has a valid seal for the patch shown.
- **One open PR per repository.** We ask for the open PR of each branch under `sma/`, because strangers cannot change that list. As a second check, the list of open PRs is read page by page, and again until two readings agree.
- **Order of writes:** look for an existing PR in all states; blobs; tree; commit with no author fields, so GitHub signs it; the branch ref last; then the PR.
- **One PR per repository and release.** `change_key = sha256(repo numeric ID, base branch, provider, package, to_version)`. It names the branch, is unique in the database, and is a hidden marker in the PR.
- **Failure:**
  - After a timeout, look before retrying.
  - If a human pushed to our branch, stop.
  - If a human closed the PR, never reopen it.
  - If the base branch moved, rerun from the snapshot.
  - On a rate limit, obey `retry-after`.
  - A plan without draft PRs gets a report.
- **PR body:** source link, site table with "codemod" or "AI-written" per row, **Checked**, **Not checked**, sites left unchanged, required upgrade order, how to undo. Text from outside is escaped, with mentions, images, HTML and closing keywords neutralised. No confidence percentages and no advertising.

## 5. Runtime roles

| Role | Kind | May not |
|---|---|---|
| Orchestrator | Code | Ask a model what to do next |
| Spec and SDK differ | Code | Follow external references |
| Changelog reader | **LLM** | See customer code; create an actionable change |
| Scanner | Code | Edit |
| Planner | Code | Route an unapproved change to a fix |
| Codemod fixer | Code | Edit a site that is not `exact` |
| Model fixer | **LLM** | Use tools, network or secrets; edit outside its window |
| Gate and verifier | Code | Be overridden by a model |
| Reviewer | **LLM** | Edit; raise a label |
| Publisher | Code | Call a model; merge |

**Model settings (judgement, to be tuned by evals).**

- `claude-opus-5-6` for all three LLM roles, effort set explicitly to `medium`, one setting for the model ID. Try cheaper models only against the benchmark, by cost per solved case.
- Structured output through `client.messages.parse(...)`. Check `stop_reason` first; anything but `end_turn` is a failed attempt. A refusal is an abstention, with no fallback model, so each eval result belongs to one model.
- 12,000 output tokens and about 20,000 input tokens per call. At $4 and $20 per million tokens, the worst case is $0.32 per call.
- **$1.00 hard cap per run.** The worst-case cost is reserved before each call and settled afterwards. SDK retries are off; our wrapper retries once on 429 and 5xx.
- Repository setting `allow_model` is off by default. Turning it on shows that code snippets go to Anthropic and that this model requires 30-day data retention.

## 6. With no API key and no GitHub token

Everything runs except the three LLM roles and live delivery.

| Missing | Effect | Shown as |
|---|---|---|
| Model key | Model-routed sites are listed, not fixed. No changelog reading or AI review | "Needs a model: 3 sites" |
| GitHub credentials | Delivery is a dry-run PR on disk | "Dry run. Nothing was sent to GitHub" |
| Network | Fixtures and cached specs still work | "Offline: using files fetched on ..." |

`python -m sma demo` works offline. It takes AcmePay, a fictional provider we write, through a breaking release, fixes one Python and one TypeScript shop, abstains on one site in each, and writes two dry-run PRs. With `--run-fixture-tests` it also runs their tests. A second demo uses a reduced excerpt of GitHub's 2022-11-28 and 2026-03-10 specs (MIT, notice kept).

**Expect the no-key path to fix few real changes.** apimend found that only version bumps qualified in its real manifests. We publish our own rate.

## 7. Data model

Contracts live in `backend/sma/contracts.py` and are frozen Pydantic models. Main fields:

```
ChangeSpec    id, fingerprint, release_id, surface(openapi|python_sdk|ts_sdk), kind,
              location{method,path,pointer,symbol,direction}, contract_effect, before, after,
              basis(diff|reviewed_pack|prose), replacement{target,basis,quote,source_url}|null,
              transform|null, works_on(both|new_only), evidence[]
Release       id, provider, package, from_version, to_version, from_sha, to_sha,
              from_identity, to_identity {method,name,version,sha256},
              effective_at, crosscheck_notes[], changes[]
Snapshot      id, repo_id, base_ref, base_sha|null, files[{path,size,mode,sha256}], skipped[]
CallSite      id, change_id, language, path, start_byte, end_byte, line, target,
              confidence(exact|probable|possible), reason, window{start_byte,end_byte}
ScanReport    snapshot_id, detected_version{value,source}|null, sites[], skipped[], complete
Plan          delivery_mode(pull_request|patch_only|report_only|no_action), reason,
              routes[{site_id,route,reason}], pin_moves
Edit          path, file_sha256, start_byte, end_byte, replacement_b64, site_id,
              author(codemod|model)
Abstention    site_id, code, detail
Check         name, status(passed|failed|inconclusive|not_run), detail, command, duration_ms
VerificationReport  snapshot_id, patch_id, checks[], sites[{site_id,contract,executed}],
              tests{before,after}|null, label
ReviewResult  status(no_objection|objections|not_run), objections[{site_id,code,detail}]
PullRequestDraft    change_key, branch, base_sha, title, body, is_draft, patch
Delivery      change_key, mode(dry_run|github), state, url|null
```

`fingerprint` is the hash of the whole change except its ID. Approvals point to it. `kind` uses the 20-kind taxonomy in `research/change-detection.md`.

SQLite tables (standard library `sqlite3`, no ORM): `release`, `approval`, `repo`, `run`, `stage`, `llm_call`, `delivery`, `audit`, `setting`. Large JSON goes to `.sma/artifacts/<sha256>`; rows hold the hash.

- `run.status`: `queued`, `running`, `finished`, `tool_error`, `cancelled`.
- `run.outcome`: `no_action`, `pull_request`, `draft_pull_request`, `patch_only`, `report_only`, `rejected`.
- `delivery.change_key` is unique. States: `planned`, `branch_pushed`, `open`, `merged`, `closed_by_human`, `blocked`.
- `llm_call` stores tokens, cost, stop reason and a request hash. It never stores prompt text.
- One active run per repository and release. One background worker thread, one job at a time, because the machine has under 3 GB of free RAM.

## 8. HTTP API

JSON under `/api`, served by FastAPI on `127.0.0.1` only. The frontend polls once a second while a run is active; there are no sockets.

| Method and path | Purpose |
|---|---|
| `GET /api/status` | What is on and off: key, publish mode, test execution, kill switch, tool versions |
| `GET /api/releases`, `GET /api/releases/{id}` | Releases and their changes |
| `POST /api/releases/detect` | Start detection for a catalog provider and two versions |
| `POST /api/changes/{id}/decision` | `approve` or `reject`, with fingerprint and optional replacement confirmation |
| `GET /api/repos`, `PATCH /api/repos/{id}` | List; change `allow_model` and `allow_unverified_draft` |
| `POST /api/runs`, `GET /api/runs`, `GET /api/runs/{id}` | Start, list, full evidence |
| `POST /api/runs/{id}/cancel` | Cancel |
| `GET /api/runs/{id}/pull-request` | Rendered body and patch, as text |
| `GET /api/evals` | Latest benchmark results |
| `POST /api/kill-switch` | Stop all runs and deliveries |

- Errors are `{ "error": { "code", "message" } }`. A stale fingerprint returns 409. So does a release saved before artifacts proved their identity (`release_outdated`); the release list has these under `outdated`, with `compared_again` once a usable release has the same package, surface and versions.
- Registering a repository, setting `allow_publish` and enabling test execution are **command line only**, so a web page can never add a path or widen permissions.
- The server refuses a non-loopback address. It checks `Host` and `Origin`, and every write needs an `X-SMA-Client` header. v1 has no login because it has one local user. It must not be exposed.

CLI: `python -m sma doctor | demo | serve | repo add | detect | run | eval`.

## 9. Frontend screens

React with plain CSS and no component library. Seven screens:

1. **Overview:** what is on and off, changes waiting for approval, recent runs.
2. **Changes:** releases, with counts by effect and how many can be fixed.
3. **Change detail:** before and after, the provider's quote and link, the proposed transform, and Approve or Reject. An inferred rename needs a separate confirmation.
4. **Repositories:** source, detected version, model and draft settings with plain-language warnings.
5. **Run:** stage timeline, affected sites grouped as fixed, left alone or needs a model, the diff, and the check ledger.
6. **Pull request:** exactly what would be sent, marked "Dry run" when it is one.
7. **Benchmark:** wrong edits first, then the other metrics with counts and intervals.

Rules: `not_run` is grey and says "Not run", never green. Abstentions are a normal result, not an error. All external text is rendered as text; `dangerouslySetInnerHTML` is banned by a lint check. Every screen has loading, empty and error states, works with a keyboard and is readable at phone width.

## 10. Security controls

The full threat list is in `research/threat-model.md`. The tests for each control, what was attacked and the open risks are in `SECURITY.md`. v1 implements:

| Threat | Control |
|---|---|
| Prompt injection (T1) | No tools, JSON-encoded data, narrow snippets, gate on output. The key test replaces the model with a fully malicious stub and requires zero forbidden effects |
| Poisoned diff (T2) | Section 4.6 gate, before any push |
| Forged test results (T3) | Outer harness records evidence; lower test counts are inconclusive |
| PR text injection (T4) | Fixed template, escaped fields, links only to catalog hosts |
| Running hostile code (T5) | R5. We parse, and never import, install or build. No customer linters. The fixture runner is not a sandbox |
| Secret leakage (T6) | Secret files excluded, text redacted before model calls and before delivery, child processes start from an empty environment |
| Git attacks (T7) | No git on customer content |
| Path tricks (T8) | Exact match against the snapshot list, plus Windows rules for streams, device names, short names and case. Tar extraction with `filter="data"` and size caps |
| Spec bombs, ReDoS, SSRF (T9 to T11) | Byte, depth and alias caps; `yaml.safe_load`; parsing in a killable child process; spec `pattern` values never executed; exact-host allowlist, HTTPS only, no redirects except GitHub's tarball host |
| PR runs in customer CI (T12) | Gate before push, no Workflows permission, explained at setup |
| Token theft (T13) | Only `publish/` can sign. Read token for snapshots; separate one-repo write token after the gate, revoked after use; tokens treated as opaque in redaction |
| Forged provider change (T17) | R7, the diff cross-check, one repository first, kill switch |
| Cost exhaustion (T18) | Caps on files, bytes, attempts, dollars and open PRs (one per repository) |
| Dashboard attacks (T19) | Loopback, Host and Origin checks, required header, strict content security policy. The server looks up built files in a list; the development server refuses network paths and other sites |
| Supply chain (T16) | Exact pins with hashes, `ignore-scripts=true` and `min-release-age=7` in each npm folder, Actions pinned to full commit IDs, osv-scanner and zizmor in CI |

Not needed in v1: webhooks (T14; we poll PR state with `sma run --sync`) and tenant isolation (T15; single user). Both are required before hosting.

**Do before anything else:** this machine has Git 2.56.0.windows.4, which is affected by CVE-2026-111760 (code execution when cloning a malicious repository). Upgrade to 2.56.1 or later. The product does not need git, but the people building it use it.

## 11. Evaluation protocol

**Data, built in this order:**

| Split | v1 content | Runs |
|---|---|---|
| A. Rules | The 10 cases below, each with at least 3 positives, 5 negatives and 1 already-migrated file | Every commit, no key |
| B. Mini repos | 10 small repos we write (5 Python, 5 TS/JS), with tests | Every commit, no key |
| D. No-op | 6 repos that do not use the API, use a look-alike, or are already migrated | Every commit |
| E. Abstain | 5 cases with no safe automatic answer | Every commit |
| C. Outside repos | 10 permissively licensed TimeMachine-bench rows, then BBCBench | After v1, on throwaway Linux CI with no secrets |

Deterministic cases: `github-api-2026-assignee`, `github-api-2026-rate`, `stripe-py-v16-reversal-rename`, `stripe-py-v16-positional-path`, `twilio-py-v8-ssml`, `openai-node-v5-del`, `openai-node-v5-path-params`, `stripe-node-v22-options-last`, `stripe-node-v23-error-type`, `twilio-node-v4-ssml`.

Abstain cases: `github-api-2026-merge-sha`, customer-only `stripe-api-basil-upcoming-invoice`, `express-5-req-param`, `openai-py-v2-output-union`, multi-item `stripe-api-basil-subscription-period`.

Every rule is checked against the real SDK signature before use, because official guides contain errors.

**Labels.** One per call site: `edit`, `flag` or `ignore`. They are written from the change record before the tool runs, by a builder who does not own the scanner. A second reader labels 20%, and we report agreement.

**Metrics, in reporting order:**

| Metric | v1 gate |
|---|---|
| False edits by codemods (sites labelled `ignore` or `flag`) | **0; fails CI** |
| Edits in split D | **0; fails CI** |
| Abstention recall on split E | 1.0; fails CI |
| Call-site precision | 0.95 or more |
| Call-site recall, with misses listed | 0.90 or more |
| **Strict success** (headline): tests pass, every `edit` site right, no false edit | Report |
| Migration coverage, test pass rate, cost and time per success | Report |

**Rules for honest numbers.**

- Results are solved, wrong patch, abstained or tool error. An abstention is never a success.
- Always print counts. Zero wrong edits in 60 sites is not "0% error"; it shows only a rate below about 5% (rule of three).
- Model runs are repeated three times, with intervals by resampling repositories. CI replays recorded responses and costs nothing; live runs are manual.
- Hold out whole providers. Report changes from July 2026 onward separately, since models may have memorised older ones.
- We wrote A, B, D and E ourselves, so they measure regressions, not real-world accuracy. Only split C can support a public claim.

**Systems compared:** text search and replace; rules only; model with the raw changelog; model with our structured change and located sites; full hybrid. A general coding agent given the migration guide is added with split C.

## 12. Repository layout and owners

Each path has exactly one owner. Nobody edits another owner's path; ask for a change instead.

```
backend/pyproject.toml, requirements*.txt        B1
backend/sma/contracts.py                         B1  written first, then frozen
backend/sma/{__main__,config,db,pipeline}.py     B1
backend/sma/api/                                 B1
backend/sma/llm/      client, budget, propose, review, extract   B1
backend/sma/detect/   load, openapi, sdk, renames, catalog, fetch   B2
backend/sma/packs/    reviewed change packs      B2
backend/sma/scan/     python, http, versions, worker client   B3
backend/sma/fix/      plan, codemods             B3
tsworker/             Node worker, own package.json and .npmrc   B3
backend/sma/safety/   snapshot, paths, apply, gate, redact, escape   B4
backend/sma/verify/   checks, runner, labels     B4
backend/sma/publish/  compose, dry_run, github, fake_github   B4
backend/tests/conftest.py, tests/{core,llm}/     B1
backend/tests/{detect,evals}/                    B2
backend/tests/{scan,fix}/                        B3
backend/tests/{safety,verify,publish}/           B4
evals/                harness, labels, results   B2
fixtures/{specs,repos}/                          B2
fixtures/samples/     one valid JSON per contract and API response   B1
frontend/package.json, .npmrc, config, index.html   F1
frontend/src/{app,api,ui,styles}/                F1  shell, client, types, shared parts
frontend/src/screens/{overview,changes,repos}/   F1
frontend/src/screens/{run,pull-request,benchmark}/   F2
frontend/e2e/                                    F2
.github/, .gitignore                             B4
README.md                                        B1
docs/ARCHITECTURE.md                             Lead architect
backend/tests/security/, docs/SECURITY.md        Security and pen-test team
```

| Builder | Job |
|---|---|
| B1 Core | Contracts, storage, orchestrator, API, CLI, demo command, LLM client and prompts |
| B2 Change intelligence | Detection, change packs, fixtures, benchmark and labels |
| B3 Code analysis | Scanners, planner, codemods, TypeScript worker |
| B4 Trust | Snapshot, gate, verification, PR text, GitHub client, CI |
| F1 Shell and changes | Design tokens, shared components, first three screen groups |
| F2 Evidence | Run, pull request and benchmark screens, browser tests |

Security and pen-test agents run after the builders. They write tests and file findings; the owner of the code fixes it.

**Module boundaries.** These functions are the only cross-module calls. Builders stub each other's from day one.

```
detect.build_release(provider, from_version, to_version, old_path, new_path) -> Release
safety.take_snapshot(repo) -> Snapshot
safety.apply_edits(snapshot, edits) -> Snapshot          # new copy, never in place
safety.check_patch(before, after, scan, edits, release) -> list[Check]
scan.scan(snapshot, release) -> ScanReport
scan.check_contract(snapshot, sites, release) -> list[SiteContract]
fix.plan(scan, release, approvals, repo, has_model) -> Plan
fix.codemod(snapshot, site, change) -> list[Edit] | Abstention
llm.propose(snapshot, site, change, budget) -> list[Edit] | Abstention
llm.review(changes, patch_text, report, budget) -> ReviewResult
verify.verify(before, after, scan, plan, edits, release, runner) -> VerificationReport
publish.compose(bundle) -> PullRequestDraft
publish.deliver(draft, target) -> Delivery
```

Import direction: every module imports `contracts`. `verify` may also import `scan` and `safety`; `llm` and `publish` may import `safety`. Only `pipeline` imports everything. A test checks this.

**Order of work.**

1. B1 writes `contracts.py` and `fixtures/samples/`. The lead reviews, then they freeze.
2. All six builders work in parallel. Frontend tests render `fixtures/samples/`, not hand-made mocks.
3. Integrate on the AcmePay demo with codemods only. **This must work end to end before any LLM code is connected.**
4. Connect the LLM roles and the GitHub client, against recorded responses and the stateful fake.
5. Security review, fixes, benchmark run.
6. A person runs one live GitHub test on a private throwaway repository: Verified badge, blocked merge, blocked workflow edit, and whether a draft PR reaches CI secrets.

**Definition of done for v1:** the offline demo works from a clean checkout; the CI gates in section 11 pass; the malicious-model test passes; fault tests that fail before and after every GitHub write leave exactly one branch and one PR.

## 13. Dependencies

Exact versions and licenses read from PyPI and npm on 2026-12-28. Every pin is at least seven days old, which is our own supply-chain rule, so some are slightly behind the newest release. All three dependency trees resolved without conflict on this machine, using metadata only; nothing was installed or run. Lock with hashes.

**Backend runtime** (Python 3.13)

| Package | Version | License | Why |
|---|---|---|---|
| fastapi | 0.168.3 | MIT | API |
| uvicorn | 0.58.0 | BSD-3-Clause | Server |
| pydantic | 2.14.4 | MIT | Contracts |
| PyYAML | 6.0.5 | MIT | YAML specs |
| libcst | 1.10.0 | MIT, some files PSF or Apache-2.0 | Python analysis |
| griffelib | 2.4.1 | ISC | Python SDK diff and signatures |
| packaging | 26.4 | Apache-2.0 or BSD-2-Clause | Version comparison |
| httpx2 | 2.18.1 | BSD-3-Clause | Fetcher, GitHub client, API tests |
| anthropic | 2.23.0 | Apache-2.0 | Model calls |
| PyJWT[crypto] | 2.15.1 | MIT | GitHub App signing. `cryptography` 51.0.1 is Apache-2.0 or BSD-3-Clause |

**Backend development:** pytest 9.2.0 (MIT), coverage 7.18.0 (Apache-2.0), ruff 0.17.8 (MIT), mypy 2.5.0 (MIT).

**`tsworker/`:** ts-morph 28.0.0 (MIT, carries its own TypeScript 6.0.x; the 29 line is less than a week old) and @oasdiff/oasdiff 1.46.0 (Apache-2.0, no install script). Python calls `oasdiff.exe` directly from the platform package. The worker is plain `.mjs` with no build step.

**Frontend runtime:** react and react-dom 19.3.1, react-router 8.5.5 (all MIT).

**Frontend development:** vite 8.4.4, @vitejs/plugin-react 6.3.1, vitest 5.1.2, jsdom 31.3.0, @testing-library/react 16.3.3, @testing-library/dom 10.4.2, @types/react 19.3.4, @types/react-dom 19.3.0, @types/node 26.6.12 (all MIT); typescript 7.1.2 and @playwright/test 1.66.1 (Apache-2.0); @biomejs/biome 2.6.11 (MIT or Apache-2.0).

**License notes.** Some indirect packages fall outside MIT, Apache, BSD and ISC. `lightningcss` (through Vite) and `pathspec` (through mypy) are MPL-2.0; they are unmodified development tools that we do not ship. `minimatch` and one helper (through ts-morph) and `lru-cache` (through jsdom) are BlueOak-1.0.0, a permissive license. `typing_extensions` is PSF-2.0, also permissive. Add no direct dependency outside the four families.

**Where this differs from the research:**

- **Our own small GitHub client instead of githubkit.** We need about a dozen routes, and a closed route list is the strongest way to enforce R1. githubkit would also add plain `httpx` beside `httpx2`.
- **Biome instead of ESLint.** `typescript-eslint` 8.79.0 supports TypeScript only below 6.1. For the same reason API types are written by hand and tested against `fixtures/samples/`, not generated by `openapi-typescript`, which wants TypeScript 5.
- **No Jedi, ast-grep, magic-string or semver-checks in v1.** Fewer parts until the benchmark shows a need.

## 14. Not in v1

- Running tests for any repository except our fixtures
- Hosting, login, several users, webhooks, billing
- Editing manifests or lockfiles, or doing the SDK upgrade itself
- Automatic TypeScript SDK diff, GraphQL, protobuf, webhook payload changes
- Python type checking, and recording live requests during tests
- Forks, GitHub Enterprise Server, GitLab, check runs
- PRs to repositories that did not opt in (never, in any version)
- Provider dashboard and staged rollout across many customers
- Languages other than Python, TypeScript and JavaScript

**First step after v1:** an E2B runner with network access off, then the full sandbox pen test (T5). Until it passes, outside repositories get static checks only.

## 15. Open risks

1. **Demand is unproven.** No buyer was interviewed, and similar projects have almost no stars. This is the largest risk, and code will not reduce it.
2. **Platforms can absorb this.** GitHub, GitLab and Postman already have the repository or provider relationship.
3. **The no-key path may fix very little.** 29 of our 51 hand-picked cases look deterministic, but that is not a real-world rate.
4. **Recall on real code is unknown.** Wrappers, dependency injection and URLs from config will be missed. We list gaps, but cannot list what we never noticed.
5. **v1 cannot run a real customer's tests.** Outside repositories reach `not_verified` at best. That is honest, and weaker than the pitch.
6. **Static contract checks only see literal values.** Dynamic request bodies stay inconclusive.
7. **Untested tools.** oasdiff on 15 MB specs, and ts-morph memory use, were never measured here. B2 and B3 measure these first.
8. **A PR may expose customer CI secrets before merge.** This is inferred from GitHub's docs, not tested.
9. **Self-written benchmarks flatter their authors.** Split C is the only outside check, and it comes after v1.
10. **Our limits are guesses:** $1.00 per run, three attempts, two tracking levels. Replace them with measured values.

## 16. Lead decisions after the environment check (these override the text above)

Measured on the development machine, 2026-12-28. Windows Smart App Control blocks unsigned native programs. We do not switch it off or work around it.

1. **Our own OpenAPI diff is primary** (`detect/openapi.py`, pure Python). oasdiff is an optional cross-check: used when it can be launched (Linux CI), otherwise recorded in `Release.crosscheck_notes` as "oasdiff not available". A missing or blocked oasdiff never fails a release. Where 4.1 says a missing oasdiff fails the release, this replaces it. The diff covers operations, parameters, request fields, response fields, types, enums and required-ness, resolves local `$ref` with cycle and depth limits, and reports what it does not cover as `unknown`.
2. **No Biome.** The frontend is checked by strict TypeScript, Vitest, and a test that scans `src/` for banned patterns (`dangerouslySetInnerHTML`, `innerHTML`, `eval`, remote URLs in code). There is no `npm run lint`.
3. **Playwright is pinned to 1.66.0** (matches the installed Chromium). **mypy runs here and in CI** (pure-Python wheel; Smart App Control blocked the compiled one).
4. **Memory.** Heavy commands take a shared lock: `python scripts/heavy.py <command...>` runs one at a time across all agents. Use it for the full backend suite, Playwright, production builds and ts-morph suites. Small targeted test files need no lock.
5. **Model errors.** `stop_reason` values other than `end_turn`, including `refusal` and `schema_enforcement_failed`, are failed attempts.
6. **Nobody commits except the lead.** No builder installs or upgrades a dependency; ask the lead.

### Contract freeze, 2026-12-28

`contracts.py`, `interfaces.py`, `errors.py` and `docs/TSWORKER_PROTOCOL.md` are frozen. Their hashes are in `docs/contracts.sha256`. Rulings:

1. The additions to section 12 made in `interfaces.py` are accepted; that file is now the reference for signatures.
2. `idempotent` is a rescan of the edited files. A codemod acts only on `exact` sites with a transform, so no such site left means a second run would edit nothing.
3. Only `llm`, `publish`, `pipeline`, `api` and `__main__` read `config`.
4. `verify.labels` calls `contracts.ceiling_label`; it never reimplements it.
5. Pins are judged per repository in v1, which abstains more than the per-workspace rule in 4.4.

### Artifact identity, 2026-12-29

`detect/identity.py` runs in the child process of 4.1, on both files, before the diff. A name or version that is missing, repeated, unreadable or different stops detection with `artifact_identity`. A file that cannot be opened at all stops it with `invalid_spec`, and one over a limit with `input_limit_exceeded`. The message says which of the two files it is. There is no warning and no way around it, also not with `--old` and `--new`, and nothing is saved.

| Artifact | What must be right |
|---|---|
| Wheel | One top-level `*.dist-info` folder, named after the package and version, and none inside `*.data`. Its `METADATA` has one `Name` (compared as PEP 503 says) and one `Version`. No code in `*.data` that pip would put over the package |
| npm tarball | One `package.json` in the root folder, with one `name` and one `version`, both text |
| OpenAPI | `info.title` as in the catalog and `info.version`. If the file lists servers, each is a base URL in the catalog. No YAML merge (`<<`) in the root, in `info` or in a server |
| GitHub's OpenAPI | The SHA-256 is in the catalog for that version, because every file says `info.version: 1.1.4`. Both are complete files or both are our excerpts |

1. Versions are compared as exact text: `1.0` is not `1.0.0`.
2. `Product.identity` in `detect/catalog.py` says which way applies: `declared` or `pinned`.
3. `Release.from_identity` and `to_identity` keep the result. The release ID covers them, and every change fingerprint covers the release ID. The contract also requires that the proved name is the release's package, except for an API title.
4. Releases saved earlier have no identity. They stay in the database, but cannot be opened, approved or run. Detect them again. **Runs that used one are listed but cannot be opened, also finished ones,** because their report is built from the release. The message says where a patch would be: `runs/<run>/` in the data folder.
5. Servers must match exactly, apart from letter case, port 443 and one final slash. An address with `?`, `#` or white space never matches. The scan puts the paths of the file behind the catalog's base URL, so another base would find nothing and look like a clean result. Stripe's own file has the server `https://api.stripe.com/` and paths that start with `/v1`, while our catalog and pack use `https://api.stripe.com/v1`. **It is therefore refused.** Bringing the two in line is not enough: with the server accepted, `2025-02-24.acacia` against `2025-03-31.basil` stops at the limit of 20,000 differences. Our tests use small stand-ins for these files.
6. **Two programs must not read one file differently.** `detect/tarball.py` reads npm tarballs block by block and refuses what `tarfile` and npm disagree about, such as data after the end or a header with a wrong checksum. It also refuses a path with a colon or a Windows root (`//?/`) below the first folder, because npm removes those. A wheel is refused if an entry has two names, a colon, a Windows short name (`ACMEPA~1`), a name that Windows would change, or the same place as another entry. A YAML file is refused if it holds U+0085, U+2028, U+2029, a carriage return alone, or a byte order mark after the start, because readers disagree about these, or if an object is used as text or as a key. Two keys that become one, such as `200` and `'200'`, stop the diff.
7. oasdiff gets a private copy of the bytes that were checked, never the caller's path.
8. This is not proof of who published a file. See SECURITY.md, open risk 27.
