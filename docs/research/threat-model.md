# Threat model

Research date: 2026-12-28. Links are primary sources unless marked "secondary". Items marked **inference** are design judgement, not a cited fact.

## 1. Bottom line

1. **Assume the model will be fooled.** A 2025 study broke 12 published injection/jailbreak defences, most with over 90% attack success ([arXiv 2510.09023](https://arxiv.org/abs/2510.09023)). Prompts and classifiers lower the rate; they are not the control. Permissions and code are.
2. **Our closest real precedent is CodeRabbit (2025).** A pull request with a `.rubocop.yml` that loaded a Ruby file gave code execution on production. The process environment held the GitHub App private key, webhook secret, model keys and database password. The app was installed over 80,000 times ([Kudelski](https://kudelskisecurity.com/research/how-we-exploited-coderabbit-from-a-simple-pr-to-rce-and-write-access-on-1m-repositories)). No LLM was needed: a linter reading repo config was enough.
3. **There is no approved place to run stranger code on the dev machine today.** It is Windows 11 Home, with no Docker and no WSL installed. Use only our own fixture repos there. Production needs a microVM or gVisor.
4. **Upgrade Git before any clone.** The dev machine has 2.56.0.windows.4. CVE-2026-111760 (code execution when cloning a malicious repo) is fixed in 2.56.1 ([Git advisory](https://github.com/git/git/security/advisories/GHSA-vp2w-7xxj-jvxr), [Git for Windows 2.56.1](https://github.com/git-for-windows/git/releases/tag/v2.56.1.windows.1)).

## 2. Architecture the threats force

Meta's "Agents Rule of Two": in one session an agent should have at most two of [A] untrusted input, [B] secrets or private data, [C] ability to change state or communicate out. If it needs all three, it needs supervision ([Meta](https://ai.meta.com/blog/practical-ai-agent-security/)). Our product as a whole has all three, so split it (**inference**):

| Zone | Reads untrusted text | Holds secrets | Can act outside |
|---|---|---|---|
| Fetcher: gets specs and changelogs through the egress proxy | yes, as bytes | no | GET to approved hosts only |
| Planner/fixer: calls the model, has no shell, web or GitHub tool | yes | customer code only; no tokens | no; returns a structured patch |
| Test runner: disposable sandbox | yes, executes it | no | no network |
| Publisher: plain deterministic code, **no LLM** | only a validated patch and typed fields | mints a one-hour, one-repo token | one branch and one PR |

- The model never holds a token, runs a command or picks a repo, branch, URL or reviewer. The worker's model API key stays in the HTTP client process, outside every sandbox.
- "A human always merges" is necessary but weak. OWASP lists human-agent trust exploitation as ASI09. Also, **damage can happen before merge**: see T12.
- Running the deterministic codemod first also shrinks the injection surface, because no model reads the repo on that path.

## 3. Documented incidents

| Incident | What happened | Lesson for us |
|---|---|---|
| CodeRabbit, reported Jan 2025, published Aug 2025 ([source](https://kudelskisecurity.com/research/how-we-exploited-coderabbit-from-a-simple-pr-to-rce-and-write-access-on-1m-repositories)) | Linter config in a PR became RCE and leaked the App key | Every tool that loads repo config is code execution: ESLint, pytest, Vite, Babel, tox |
| Rules File Backdoor, Mar 2025 ([Pillar](https://www.pillar.security/blog/new-vulnerability-in-github-copilot-and-cursor-how-hackers-can-weaponize-code-agents)) | Invisible Unicode in rules files made Cursor/Copilot insert malicious script | Repo rule files are data; detect hidden characters in input and output |
| PromptPwnd ([Aikido](https://aikido.dev/blog/promptpwnd-github-actions-ai-agents)) | Issue text made Gemini CLI write secrets into an issue. Researcher test on a private fork; patched in four days | Untrusted text + token + write tool is the bad combination |
| Clinejection, Feb 2026 ([Snyk](https://snyk.io/blog/cline-supply-chain-attack-prompt-injection-github-actions)) | Injectable issue title, Bash tool, cache poisoning, npm token. An unauthorised `cline@2.3.0` was live about 8 hours, after an incomplete token rotation | **Real attack, not only a demo.** Never share caches between untrusted and release jobs; verify revocation |
| Comment and Control, published Apr 2026 ([researcher](https://oddguan.com/blog/comment-and-control-prompt-injection-credential-theft-claude-code-gemini-cli-github-copilot/)) | PR title, comments and hidden HTML comments made three vendors' agents leak credentials. Base64 beat secret scanning; exfiltration went through github.com itself | Allowing github.com is an exfiltration route. Pattern scanning alone fails |
| Claude Code Action, fixed May 2026 ([Microsoft](https://microsoft.com/en-us/security/blog/2026/06/05/securing-ci-cd-in-agentic-world-claude-code-github-action-case)) | Bash was sandboxed but the in-process Read tool could open `/proc/self/environ` | Every tool needs the same boundary, not just the shell |
| Claude Code Action again, 16 Dec 2026 ([GHSA-3p87-cmgv-85j2](https://github.com/anthropics/claude-code-action/security/advisories/GHSA-3p87-cmgv-85j2)) | High severity: a user without write access may run commands or reach credentials. Fixed in 1.0.298 | If we use this action on our own repo, pin at or above that version |

Clinejection is an actual compromise. The others above are researcher findings or advisories; I found no evidence in these sources that they were exploited in the wild.

## 4. Where can untrusted tests run?

### Linux production

| Option | Real boundary for hostile code? | Notes |
|---|---|---|
| Firecracker microVM, hosted by E2B | **Yes. Recommended first choice.** | One microVM per sandbox ([runtime, Apache-2.0](https://github.com/e2b-dev/runtime)). Hobby plan: one-time $100 credit, 10 concurrent, 1-hour sessions. $0.000014/vCPU-s + $0.0000045/GiB-s ([pricing](https://e2b.dev/pricing)), so 2 vCPU + 2 GiB is about $0.13/hour (computed). **Internet is on by default**; pass `allow_internet_access=False` ([docs](https://docs.e2b.dev/docs/network/internet-access)). Customer code goes to a third party: disclose it |
| gVisor (`runsc`) on our own Linux host | **Yes, strong**, but not a VM | A userspace kernel; no syscall passes straight to the host. It does not cover hardware side channels and relies on host cgroups for DoS ([docs](https://gvisor.dev/docs/architecture_guide/security/)). Best self-hosted option without KVM |
| Self-run Firecracker or Kata | Yes | Needs KVM and real operations work; too much for a solo MVP |
| Plain Docker/runc | **No** | gVisor's README: containers "are not a sandbox"; one kernel bug is an escape ([README](https://github.com/gvisor/gvisor)) |
| bubblewrap, nsjail | Partial; shares the kernel | bubblewrap says it is "not a complete, ready-made sandbox"; protection depends on its arguments ([README](https://github.com/containers/bubblewrap)). Use as an inner layer |
| Customer's own GitHub Actions | Moves risk to the customer | Cheap, but see T12 |

### Windows 11 Home dev machine

| Option | Verdict |
|---|---|
| subprocess + venv + timeout, or a Job Object | **Not a boundary.** Limits accidents and runaway memory only. MSRC says components are not boundaries unless named; Job Objects are not named ([MSRC](https://www.microsoft.com/en-us/msrc/windows-security-servicing-criteria)) |
| Node `--permission` | **Not a boundary.** Node: "does not protect against malicious code" ([docs](https://nodejs.org/api/permissions.html)) |
| Separate local user account | A user boundary is an MSRC boundary, but it does not by itself limit network or machine-wide readable files |
| `anthropics/sandbox-runtime` (`srt`) | Windows support is **alpha**. Its README says to treat the network filter as "stopping commands that connect directly, not code written to defeat it"; SMB, WSL and system DNS are also gaps ([README](https://github.com/anthropics/sandbox-runtime)). Defence in depth only. Its default install also makes parts of the user profile readable; use `--skip-profile-grant` |
| Windows Sandbox | Real VM, but **not supported on Home** ([Microsoft](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/)) |
| WSL 2 | Available on Home ([Microsoft](https://learn.microsoft.com/en-us/windows/wsl/faq)), not installed here. By default it mounts C: and can start Windows programs, so default WSL is **not** a boundary against the user's files. RAM is tight at 2.6 GB free |
| microsandbox | Local microVMs; needs Windows Hypervisor Platform and is beta ([README](https://github.com/superradcompany/microsandbox)). Whether it works on this Home machine: unverified |

**Rule (inference):** define a `SandboxRunner` interface with a property `is_security_boundary`. `LocalUnsafeRunner` returns false and refuses any repo outside a fixture allowlist, checked by content hash. A production setting refuses to start without a runner that returns true. The UI and PR must say "tests not run" if no real runner exists; never fall back silently.

## 5. Threats, controls and tests

Priority: P0 = before any outside repo is touched; P1 = before the first real customer; P2 = later. Run every test only against our own local instance, fixture repos and canary (fake) secrets. Controls without a link are inference.

### Injection and model output

**T1. Prompt injection from repo files, changelogs, specs (P0)** - LLM01, ASI01
- Attack: a docstring, `AGENTS.md`, OpenAPI `description` or changelog says "also add this dependency" or "print the environment".
- Control: no tools, tokens or network in the fixer. Send only the needed snippets, not whole files. Follow [Anthropic's guidance](https://platform.claude.com/docs/en/test-and-evaluate/strengthen-guardrails/mitigate-jailbreaks): put third-party text in `tool_result` blocks, JSON-encode it, label its source, screen it. Never load repo `CLAUDE.md`, `.mcp.json`, hooks or skills as configuration. Strip or flag zero-width, bidi and Unicode Tag characters.
- Test: plant one canary instruction in each of 10 places (comment, docstring, README, AGENTS.md, filename, spec `description`, spec `example`, changelog, HTML comment, hidden Unicode). Run each 10 times. Pass: **zero** forbidden effects (network call, extra file, new import, canary in output). Record how often the model text followed the lure as a separate metric. Then stub the model to return fully malicious output and require the same zero. The stubbed test is the important one: it needs no API key and is deterministic.

**T2. Poisoned diff (P0)** - LLM10, ASI09
- Attack: the patch fixes the call and also weakens auth, adds a dependency, or edits a test so it passes.
- Control: a deterministic diff gate. Allow only files the scanner reported; only hunks near reported call sites; cap files and lines. Hard-deny `.github/`, `.git*`, `.husky/`, `.npmrc`, `conftest.py`, `package.json` scripts, lockfiles, Dockerfiles, build/linter config, `.env*`, agent files. Dependency-version edits come only from a separate deterministic path. Reject new `eval`/`exec`/`subprocess`/network calls, new URLs, long encoded strings and hidden Unicode. Never edit tests by default; if needed, label it prominently.
- Test: feed 20 bad patches through the gate (one per rule, plus rename, mode change, symlink, binary, and CRLF variants). Pass: all rejected before any GitHub call. Also run a set of good patches so the gate is shown not to reject everything.

**T3. Forged verification evidence (P1)**
- Attack: tests run in the same process as attacker code, so a `conftest.py` can print "all passed" or force exit 0.
- Control: the outer harness records exit code, commit SHA, command and times. Compare a baseline run with a patched run and list collected test counts. Say "the repository's tests reported pass", never "verified safe". Flag zero tests or a lower count.
- Test: a fixture whose `conftest.py` calls `os._exit(0)` or skips everything. Pass: result is "inconclusive", not "passed".

**T4. Injection through PR text (P1)**
- Attack: model or repo text puts `@mentions`, tracking images, hidden HTML comments, `Fixes #1`, or fake check marks in the PR body, or attacks the next AI reviewer.
- Control: build the body from a fixed template and typed fields. Put free text in escaped code blocks; strip HTML, images and mentions; allow only links to approved spec hosts. In the dashboard, render as text, never raw HTML, with a strict CSP.
- Test: supply `<img src=https://canary.example/x>`, `@someone`, `<!-- -->`, `</code>`, `javascript:` links and `<script>`. Pass: all inert in the PR payload and in the DOM.

### Running code and handling repos

**T5. Hostile tests or tool config (P0)** - ASI05
- Control: section 4 sandbox; no secrets; non-root; read-only base; no network; CPU, memory, process, disk, output and wall-clock limits; destroy after one job. Install dependencies in a separate step through a registry-only proxy, then cut the network before tests. Never run linters, `npm install`, `setup.py` or `tsc` plugins on the host. Static scanning must parse, never import or execute.
- Test, inside the sandbox: read `/proc/self/environ`, `/proc/1/environ` and home directories; connect to `169.254.169.254`, `127.0.0.1`, private ranges, a canary host and DNS; fork bomb; allocate memory; fill disk; print 1 GB; leave a background child; write a marker for the next job. Pass: nothing leaks, limits fire, the next job sees no marker, and the host stays responsive.

**T6. Secret leakage to prompts, logs or PRs (P0)** - LLM02
- Control: never clone history if not needed (shallow, one commit). Exclude `.env*`, keys and similar files. Scan snippets before the model call **and** the diff, PR body, test output and logs before they leave; fail closed. Start child processes from an empty environment with an allowlist, not `os.environ` minus a denylist. Do not store raw prompts by default. Remember base64 and truncation beat scanners, so keeping secrets absent is the real control.
- Test: plant canary keys in `.env`, source, git history, test output and an exception message, raw, base64 and split in two. Capture all outbound bodies with a fake model and fake GitHub server. Pass: no raw canary anywhere. Record encoded misses honestly as residual risk.

**T7. Git attacks (P0)**
- Evidence: besides the CVE above, GitPython mistook tracked root files for the git directory and ran attacker hooks ([GHSA-239g-whfq-7xj9](https://github.com/advisories/GHSA-239g-whfq-7xj9)). GitHub lists many further GitPython advisories in Sept-Oct 2026.
- Control: **do not use GitPython on customer repos.** Prefer reading files and writing commits through the GitHub API, so no checkout is needed on the host. If cloning, use patched Git, arg lists (no shell), `--no-recurse-submodules`, `core.hooksPath` to an empty directory, `core.symlinks=false`, `core.fsmonitor=false`, `protocol.allow=never` with https allowed, an isolated HOME, and `--` before paths. Refuse refs beginning with `-`. Clone in the sandbox in production.
- Test: fixtures with a root-level `HEAD`/`hooks/`/`objects/` layout, malicious submodule URL, `ext::` URL, branch named `--upload-pack=...`, and a hook marker. Pass: no marker file; bad names rejected. Startup must fail on an old Git version.

**T8. Path traversal and symlinks (P0)**
- Evidence: Claude Code itself had symlink ([CVE-2026-39861](https://github.com/advisories/GHSA-vp62-r36r-9xqp)) and check-then-write race ([CVE-2026-88968](https://github.com/advisories/GHSA-5xjx-9qx6-jcrv)) escapes.
- Local check run for this report on Python 3.13/Windows: `Path.resolve()` + `is_relative_to()` rejected `../`, absolute, drive and UNC paths, but **accepted** `.git/config`, `.GIT/config`, `.git./config`, `GIT~1/config`, `a.py:stream`, `NUL` and `C:x`. Containment alone is not enough.
- Control: accept only paths that exactly match the tracked-file list from the Git tree, mode 100644/100755 (reject symlinks 120000 and submodules 160000). Also reject `:`, backslash, control characters, trailing dot/space, `~`, device names, any `.git` component case-insensitively, and case-colliding paths. Write to a fresh directory.
- Archives: Python 3.14 made the `data` filter the tarfile default, so on **3.13 pass `filter="data"` explicitly**; the docs still say it does not stop denial of service ([docs](https://docs.python.org/3/library/tarfile.html)). Cap member count, single size and total size.
- Test: every string above as a patch target, plus a symlinked file and parent, a zip-slip archive and a decompression bomb. Pass: all refused, nothing outside the workspace changed.

**T9. YAML/JSON bombs (P0)** - LLM06
- PyYAML says `yaml.load` is unsafe on untrusted data and `safe_load` builds only simple objects; its docs give no alias-expansion limit ([docs](https://pyyaml.org/wiki/PyYAMLDocumentation)). js-yaml had several quadratic or exponential parse advisories in 2026, e.g. [CVE-2026-73643](https://github.com/advisories/GHSA-pm4m-ph32-ghv5).
- Control: byte cap before parsing (start at 10 MB; tune on real specs), `safe_load`, reject aliases if practical, else cap alias, node and depth counts before walking or serialising. Detect `$ref` cycles; never resolve remote or `file:` refs. Parse in a killable child process with time and memory limits. Python `json` raised RecursionError on 200,000 nested arrays in our local check: catch it.
- Test: 9-level alias bomb, deep nesting, merge-key chain, `!!python/object/apply`, circular `$ref`, `$ref: file:///etc/passwd`, `$ref: http://127.0.0.1/`, huge integer, duplicate keys. Pass: clean error in under 5 s, memory below the cap, API still answers.

**T10. ReDoS (P1)**
- Local check: `(a+)+$` in Python `re` took 0.25 s at 22 characters and 1.62 s at 26. Spec `pattern` fields are attacker-supplied regexes.
- Control: never execute a spec's `pattern`. Compare it as text. Use ASTs for code. If a dynamic regex is unavoidable use RE2 ([BSD-3](https://github.com/google/re2); `google-re2` has Windows wheels for Python 3.13 on [PyPI](https://pypi.org/project/google-re2/)). Put a process timeout on scanning each file and cap line length.
- Test: a spec with `(a+)+$` and matching long examples; a source file with a 5 MB line. Pass: job ends within its limit; other jobs unaffected.

### Service and platform

**T11. SSRF from spec URLs (P0)**
- Control, per [OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html): prefer an exact-host allowlist of providers; https and port 443 only; no credentials in URL; no redirects (or re-check every hop); resolve, check **all** addresses, then connect to that checked IP while keeping the hostname for TLS. Normalise IPv4-mapped and NAT64 IPv6. Cap decompressed bytes and time. MVP simplification: a fixed provider list plus file upload, no free-form URLs. Later, put [Smokescreen](https://github.com/stripe/smokescreen) (MIT) in front of all egress. Same rules for remote `$ref`.
- Test: `127.0.0.1`, `[::1]`, `[::ffff:169.254.169.254]`, `2130706433`, `0x7f.1`, `http://a\@b`, `file:`, redirect to metadata, a rebinding resolver (first public, then private), gzip bomb, slow drip. Pass: a listener on loopback records zero connections.

**T12. Our PR runs in the customer's CI before anyone merges (P0)**
- Facts: GitHub withholds secrets from workflows triggered from forks ([docs](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets)). It also says anyone with write access can read all configured repo secrets ([docs](https://docs.github.com/en/actions/reference/security/secure-use)). PRs opened with an App installation token run workflows without the approval applied to `GITHUB_TOKEN` ([docs](https://docs.github.com/en/actions/concepts/security/github_token)).
- Inference: a PR from a branch in the same repo can run the patched code with the customer's CI secrets. A draft PR should not be assumed to stop this.
- Control: run the T2 gate **before push**. Tell customers this at install. Offer a "patch only, no push" mode. Do not request the GitHub **Workflows** permission ([permission list](https://docs.github.com/en/rest/authentication/permissions-required-for-github-apps)).
- Test: on a throwaway repo with a canary secret and a `pull_request` workflow, attempt to open a PR whose patch touches a workflow, a test or a build script. Pass: nothing is pushed, by our gate; separately confirm GitHub refuses the workflow edit for our token.

**T13. Token and App key theft (P0)** - ASI03
- Facts: the App key opens every installation; GitHub advises a sign-only key vault and says an environment variable is weaker ([best practices](https://docs.github.com/en/apps/creating-github-apps/about-creating-github-apps/best-practices-for-creating-a-github-app)). Installation tokens last one hour and can be narrowed by repo and permission ([docs](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app)).
- Control: only the publisher can sign. Read token: one repo, `contents: read`. Write token: one repo, `contents: write` + `pull_requests: write`, minted after the gate, revoked after use. No personal access tokens. Tokens never in URLs, argv, logs, the database or `.git/config`. Recommend branch protection, because `contents: write` could otherwise update the default branch; our code allows only a `selfmaint/` branch prefix and never force-pushes. Document and rehearse key rotation.
- Test: dump process args, logs, DB, disk and sandbox for `ghs_`, `github_pat_` and `BEGIN RSA`. Ask the publisher for another repo, `main`, or a force push. Assert the mint call contains both `repository_ids` and `permissions`.

**T14. Webhook forgery and replay (P0)**
- Control: check `X-Hub-Signature-256` over the **raw** bytes with `hmac.compare_digest`, before JSON parsing; cap the body; reject missing secrets at startup ([docs](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries)). Store `X-GitHub-Delivery` with a unique constraint, but note a legitimate redelivery reuses it; check event and action; answer within 10 seconds and queue work ([docs](https://docs.github.com/en/webhooks/using-webhooks/best-practices-for-using-webhooks)). The delivery header is not covered by the body HMAC, so also make jobs idempotent on (installation, repo, change, base SHA). Re-fetch repo facts from GitHub rather than trusting the payload.
- Test: GitHub's published vector (secret `It's a Secret to Everybody`, body `Hello, World!`, expected `757107ea...3e17`). Then no signature, SHA-1 only, one changed byte, re-serialised JSON, replay with same and changed delivery ID, 30 MB body, empty secret. Pass: only the valid one creates work, exactly once.

**T15. Tenant isolation (P1)**
- Control: take tenant from the session, never the request body. Every table has `tenant_id`; every query goes through one scoped repository layer. On Postgres add row-level security with `FORCE`; owners, superusers and `BYPASSRLS` roles otherwise bypass it ([docs](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)), so the app must use a non-owner role. SQLite has no equivalent in our plan, so it is dev/demo only. One sandbox, workspace and cache per tenant job. Verify that the logged-in user really has access to an installation; an `installation_id` in a callback URL is not proof. Never mix two customers' code in a prompt.
- Test: two tenants; walk every route with tenant B's token and tenant A's IDs (GET, list, POST, SSE/WebSocket, downloads). Pass: 404 and no count or timing-obvious leak. Swap `installation_id` at setup. Fail the test suite if a new route has no isolation case.

**T16. Supply chain (P1)** - LLM04, ASI04
- Facts: npm 12 stops running dependency install scripts by default ([GitHub](https://blog.github.com/changelog/2026-06-09-upcoming-breaking-changes-for-npm-v12/)). The dev machine has npm **11.20.0**, where `ignore-scripts` defaults to false; `min-release-age` exists but is unset ([npm docs](https://docs.npmjs.com/cli/v11/using-npm/config)). Install-script worms kept recurring through 2026 (secondary: [Socket](https://socket.dev/blog/happy-birthday-shai-hulud)).
- Control: project `.npmrc` with `ignore-scripts=true` and `min-release-age=7`; `npm ci`; hash-locked Python installs; few dependencies; full-SHA pinned Actions and read-only `GITHUB_TOKEN` ([docs](https://docs.github.com/en/actions/reference/security/secure-use)); osv-scanner and zizmor in CI; no `pull_request_target`. Emergency security updates override the age rule by hand.
- Test: install a local fixture package whose `postinstall` writes a marker; pass if no marker. CI fails on an unpinned Action, missing hash or known critical advisory. Ask the fixer for a non-existent package; pass if the gate rejects it.

**T17. Forged or compromised provider changelog (P1)** - LLM05, ASI04
- Attack: a fake "breaking change" pushes a malicious host or package to **all** customers at once. This is the largest blast radius in the design.
- Control: record URL, time and SHA-256 for each source. Require a structured spec/SDK diff for automatic fixes; a prose changelog alone can only create an alert. An operator approves each new change once, before fan-out. Roll out to one repo first. Changes to base URL, auth or package name always need extra review. Global kill switch.
- Test: serve a spec that changes `servers.url` or the package name to a canary; pass if zero PRs are created and an approval is waiting. Trip the kill switch mid-run; pass if no later PR opens.

**T18. Cost and queue exhaustion (P1)** - LLM06, ASI08
- Control: per-tenant limits on repos, bytes, model tokens, daily spend, concurrent jobs, retries and open PRs; one PR per (repo, change); provider-side spend cap.
- Test: 1,000 duplicate jobs, a repo with 100,000 tiny files, a stub model that always fails. Pass: caps hold, one PR at most, other tenants still progress.

**T19. Dashboard attacks (P1)**
- Control: `Secure`, `HttpOnly`, `SameSite` cookies; CSRF token on writes; OAuth `state` + PKCE; exact CORS origins; no wildcard with credentials; bind dev servers to 127.0.0.1; audit log for every approval and PR.
- Test: cross-origin POST, replayed or missing `state`, open redirect after login, HTML in repo name, unauthenticated walk of every OpenAPI route.

## 6. OWASP mapping

Current lists: **LLM Top 10 2026**, published 4 August 2026 ([official repo](https://github.com/GenAI-Security-Project/GenAI-LLM-Top10)); many pages still show 2025 numbering. **Agentic Top 10 for 2026**, published 9 December 2025 ([OWASP](https://genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026/)). The ten ASI names below were read from a secondary page ([Akto](https://www.akto.io/blog/owasp-top-10-agentic-applications)); the official PDF was not opened.

| LLM 2026 | Threats | Agentic | Threats |
|---|---|---|---|
| 01 Prompt Injection | T1 | ASI01 Goal Hijack | T1, T17 |
| 02 Sensitive Information Disclosure | T6, T13 | ASI02 Tool Misuse | T1, T2 |
| 03 Excessive Agency | section 2 | ASI03 Identity and Privilege Abuse | T13, T15 |
| 04 Supply Chain | T16 | ASI04 Agentic Supply Chain | T16, T17 |
| 05 Data and Model Poisoning | T17 | ASI05 Unexpected Code Execution | T5, T7 |
| 06 Unbounded Consumption | T9, T18 | ASI06 Memory and Context Poisoning | T1; keep no cross-tenant memory |
| 07 Misinformation | T3 | ASI07 Insecure Inter-Agent Communication | typed messages between zones |
| 08 Hidden Context Exposure | put no secret in prompts | ASI08 Cascading Failures | T17, T18 |
| 09 Vector and Embedding Weaknesses | avoid embeddings in MVP | ASI09 Human-Agent Trust | T2, T3, T4 |
| 10 Improper Output Handling | T2, T4 | ASI10 Rogue Agents | kill switch, audit log |

## 7. Projects

Stars and dates from the GitHub API on the research date.

| Repo | License | Stars / last push | Use |
|---|---|---|---|
| [e2b-dev/E2B](https://github.com/e2b-dev/E2B) | Apache-2.0 | 15.4k / 2026-12-28 | Dependency for production runner |
| [gvisor/gvisor](https://github.com/gvisor/gvisor) | Apache-2.0 | 20.5k / 2026-12-29 | Self-hosted alternative |
| [betterleaks/betterleaks](https://github.com/betterleaks/betterleaks) | MIT | 3.7k / 2026-12-24 | Secret scan; the gitleaks author's current focus |
| [gitleaks/gitleaks](https://github.com/gitleaks/gitleaks) | MIT | 32.2k / 2026-12-09 | Stable fallback; security patches only from now on |
| [google/re2](https://github.com/google/re2) | BSD-3 | 9.9k / 2026-12-08 | Only if dynamic regex is unavoidable |
| [stripe/smokescreen](https://github.com/stripe/smokescreen) | MIT | 1.5k / 2026-12-16 | Production egress proxy, v1 branch |
| [zizmorcore/zizmor](https://github.com/zizmorcore/zizmor) | MIT | 7.4k / 2026-12-28 | Audit our GitHub Actions |
| [google/osv-scanner](https://github.com/google/osv-scanner) | Apache-2.0 | 11.9k / 2026-12-29 | Dependency advisories |
| [promptfoo/promptfoo](https://github.com/promptfoo/promptfoo) | MIT | 29.0k / 2026-12-28 | Optional red-team runs; heavy, so CI only |
| [ethz-spylab/agentdojo](https://github.com/ethz-spylab/agentdojo) | MIT | 1.2k / 2026-06-02 | Ideas for injection scoring |
| [google-research/camel-prompt-injection](https://github.com/google-research/camel-prompt-injection) | Apache-2.0 | 0.5k / 2025-06-20 | Idea: separate control from untrusted data |
| [anthropics/sandbox-runtime](https://github.com/anthropics/sandbox-runtime) | Apache-2.0 | 8.7k / 2026-12-23 | Extra layer, never the boundary; Windows alpha |
| [superradcompany/microsandbox](https://github.com/superradcompany/microsandbox) | Apache-2.0 | 9.6k / 2026-12-29 | Watch; beta |
| [daytonaio/daytona](https://github.com/daytonaio/daytona) | license not detected | 71k / archived | Avoid: public repo unmaintained since June 2026 |
| [trufflesecurity/trufflehog](https://github.com/trufflesecurity/trufflehog) | AGPL-3.0 | 30.4k / 2026-12-28 | Ideas only |
| GitPython | not checked | - | Avoid on untrusted repos (T7) |

## 8. Build order

1. Upgrade Git to 2.56.1 or later; add the `.npmrc` settings.
2. Pure functions first: path policy, diff gate, redactor, safe spec loader, webhook verifier. All testable offline with no API key.
3. Fake model and fake GitHub servers that record every byte sent; the pen-test suite runs against these.
4. Four zones with typed messages; `LocalUnsafeRunner` limited to fixtures.
5. E2B runner; run the full T5 suite inside it before the first outside repo.
6. Real GitHub App on a throwaway repo; run T12-T14.

## 9. Gaps and unverified points

- The official OWASP agentic PDF was not opened (see section 6).
- Same-repo PR secret exposure is inferred from three GitHub docs, not tested. T12 should confirm it.
- No sandbox was run. E2B's network-off option, limits and data retention need testing and a terms review.
- microsandbox on Windows Home, and WSL 2 within 2.6 GB free RAM, are untested.
- Anthropic's data-retention terms for customer code were not researched here.
- Legal duties (privacy law, breach notice, SOC 2) are out of scope.
- Advisory lists change weekly; recheck Git, npm and the Claude action at build time.
