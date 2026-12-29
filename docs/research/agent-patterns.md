# Agent patterns for production

Research date: 2026-12-28. Star counts, licenses and push dates come from the GitHub API that day. Code was read, never run.
Labels: **[S]** = read in the primary source. **[J]** = our judgement, to be tested by our own evals.

## 1. The answer

Build a **fixed pipeline with small LLM steps inside it**, not a free-roaming agent and not a team of chatting agents.

    detect change -> scan call sites -> choose route -> patch -> cheap gates -> tests -> review -> draft PR -> human merges
                                         |-- codemod (no key needed)
                                         |-- LLM patch (max 3 attempts)
                                         `-- report only

The orchestrator is ordinary Python: a state machine with a saved row per step. The LLM is called for three jobs only: turning prose changelogs into a typed change spec, patching sites a codemod cannot handle, and reviewing a diff.

Why:

- Agentless used a fixed localize, repair, validate sequence and beat the open-source agents of its time on SWE-bench Lite: 32.00% at $0.70 per issue. [S] https://arxiv.org/abs/2407.01489 (2024, GPT-4o; the ranking is dated, the design lesson is what we use)
- Google's migration teams say LLM planning is "often not needed" and adds complexity "that should be avoided when possible". They needed AST techniques, heuristics and LLMs together; simple prompting was enough only for the simplest migrations. [S] https://arxiv.org/html/2501.06972v1
- Anthropic says multi-agent systems use about 15x the tokens of a chat, and that most coding tasks have fewer truly parallel parts than research. [S] https://www.anthropic.com/engineering/multi-agent-research-system
- Our problem is narrower than SWE-bench. The change is known before we open the customer's repo. [J]

**Two different things are called "agents" here.** The team of Claude agents that *builds* this project can be large and parallel. The *product* that runs on customer code should be small and predictable.

## 2. Karpathy's repos: what is and is not useful

I listed all his public repos through the API. Most are neural-network teaching code. Four relate to agents or LLM pipelines. None is a coding agent, a codemod tool or a PR bot, so **none should be a dependency**.

| Repo | License | Useful | Not useful |
|---|---|---|---|
| [autoresearch](https://github.com/karpathy/autoresearch) (103k stars, last push 2026-03-26) | README says "MIT", but there is no LICENSE file and GitHub detects none. Treat as ideas only. | The loop in `program.md`, see below | The training code needs a GPU. The prompt says "NEVER STOP", the opposite of what a paid product needs |
| [llm-council](https://github.com/karpathy/llm-council) (28k, 2025-11-22) | None found: ideas only | Answers are anonymized before models rank each other, which hides whose answer is whose | README: "99% vibe coded", unsupported. It ranks opinions and never runs code. Rankings are pulled from prose with regex. Several models per question multiplies cost |
| [hn-time-capsule](https://github.com/karpathy/hn-time-capsule) (705, 2025-12-10) | README says MIT, no LICENSE file: ideas only | `pipeline.py`: named stages (fetch, prompt, analyze, parse, render), each writing files and skipping work already done. Good model for resumable runs | Grades are parsed from free text. We should use schemas |
| [rendergit](https://github.com/karpathy/rendergit) (2.6k, 2025-08-21) | 0BSD stated in README and pyproject | Small example of flattening a repo for an LLM | We must not send whole customer repos to a model |
| [nanoGPT](https://github.com/karpathy/nanoGPT), [micrograd](https://github.com/karpathy/micrograd), [minbpe](https://github.com/karpathy/minbpe), [nanochat](https://github.com/karpathy/nanochat) | MIT | Style only: few files, little abstraction, readable top to bottom | Model training. We are not training a model |

**What to take from `autoresearch/program.md`** [S] https://github.com/karpathy/autoresearch/blob/master/program.md

1. One file may be edited. The file holding the evaluation is read-only. For us: the patcher may edit only allowed files, and never the checks that judge it.
2. The first run is always the unmodified baseline. For us: run customer tests before patching.
3. Commit, run, then keep if better or reset if not. For us: every attempt starts from a clean tree.
4. Fixed time per experiment, and a hard kill at twice that time.
5. Output goes to a log file; only the key lines enter the model's context.
6. Every try is logged with commit, score and `keep`, `discard` or `crash`.
7. Simpler wins a tie. For us: prefer the smaller diff.

The best use of this loop is **offline**: improving our own prompts and codemods against a fixed eval set.

## 3. Coding agents

| Project | License, activity | Verdict |
|---|---|---|
| [mini-swe-agent](https://github.com/SWE-agent/mini-swe-agent) | MIT, 11.0k, pushed 2026-12-21 | **Best code to learn from.** Copy the limit pattern in `agents/default.py`, with attribution if copied. Not a dependency: it pulls in litellm, openai, datasets and textual, its only tool is bash, and its local environment runs commands directly on the machine. On Windows its timeout calls `process.kill()` on one process, not the process tree |
| [SWE-agent](https://github.com/SWE-agent/SWE-agent) | MIT, 21.1k, pushed 2026-12-21, last release 2025-05-22 | Ideas only. Its README says mini-swe-agent has superseded it |
| [OpenHands](https://github.com/OpenHands/OpenHands) and its [SDK](https://github.com/OpenHands/software-agent-sdk) | MIT (root LICENSE), 96.6k and 1.6k, pushed 2026-12-29 | Ideas only. Too large for us. Take the stuck detector |
| [Agentless](https://github.com/OpenAutoCoder/Agentless) | MIT, 2.1k, no push since 2024-12-22 | Ideas only: right shape, but stale and built around SWE-bench |
| [aider](https://github.com/Aider-AI/aider) | Apache-2.0, 50.6k, pushed 2026-05-22, last release 2025-08-09 | Ideas, or small copied parts with notices. It is an interactive terminal tool |

Patterns confirmed in source:

- **Reject broken edits at once.** SWE-agent discards an edit that fails its linter and asks again. Removing that check cut the solve rate by 3.0 points, to 15.0%. 51.7% of its GPT-4 Turbo runs had at least one failed edit, and recovery got less likely as failures piled up. [S] https://arxiv.org/html/2405.15793
- **Show a window, not the whole file.** In the same study a 30-line view cost 3.7 points and the entire file cost 5.3, against the default 100 lines. [S] These numbers are from older models.
- **Search/replace edits with helpful errors.** Aider requires an exact match. On failure it shows similar real lines, says which edits already applied, and asks only for the failed ones. [S] https://github.com/Aider-AI/aider/blob/main/aider/coders/editblock_coder.py
- **Small retry count.** Aider sets `max_reflections = 3` for lint and test repair. [S] https://github.com/Aider-AI/aider/blob/main/aider/coders/base_coder.py
- **Limits in code.** mini-swe-agent checks steps, dollars and wall time before each model call, stops after 3 format errors in a row, and saves the full trajectory every step. The cost check runs before a call, so one call can overshoot. Defaults are $3 with steps and time unlimited. We should set all three. [S] https://github.com/SWE-agent/mini-swe-agent/blob/main/src/minisweagent/agents/default.py
- **Do not start what you cannot afford.** SWE-agent's retry loop has `min_budget_for_new_attempt`. [S] https://github.com/SWE-agent/SWE-agent/blob/main/sweagent/agent/reviewer.py
- **Detect being stuck.** OpenHands stops on repeats: 4 identical action/result pairs, 3 action/error pairs, 3 messages with no action, or 6 steps of an alternating pattern. [S] https://github.com/OpenHands/software-agent-sdk/blob/main/openhands-sdk/openhands/sdk/conversation/types.py
- **Execution beats voting.** In Agentless, majority voting alone solved 77 of 300, adding regression tests gave 81, and adding a generated reproduction test gave 96. [S] https://arxiv.org/html/2407.01489v2

## 4. Evidence from real migrations

- **LLMs are good at single edits, weaker at whole repos.** GPT-4o got 94% of individual migration changes right, but only 64% of its migrations passed the tests the developer's version passed. That test-based figure rests on just 25 migrations. [S] https://arxiv.org/html/2504.13272v1
- **Deterministic follow-up adds a little.** MigrateLib fully migrated 27% with the LLM alone, 30% after restoring skipped code, and 32% after spreading `async` to callers (717 simulated migrations between *different* libraries, a harder job than a version bump). [S] https://arxiv.org/html/2510.08810v3
- **Often no test covers the changed line.** In the MigrateLib study, of 314 real migrations, 218 had tests, 46 could be run, and only 27 had a test covering the change. **Passing tests is not proof unless we check coverage.** [S] same source
- **Order checks from cheap to expensive.** Google's order: valid response, not whitespace only, parses and AST really changed, LLM asked "was this change needed?", build, tests. [S] https://arxiv.org/html/2504.09691v1
- **Expect humans to do some of it.** In that study 74.45% of code changes were LLM-generated; developers handled the rest. [S] same source
- **Review is the bottleneck.** Google limited weekly changes on purpose so reviewers were not overwhelmed. In that JUnit migration about 87% of AI code was committed unchanged. [S] https://arxiv.org/html/2501.06972v1

No source I found compares codemods and LLMs head to head on the same API changes. We should measure that ourselves.

## 5. Codemod or LLM?

Google calls AST tooling "always correct" and immune to model and prompt changes, but also says deterministic tools were less effective where context and edits vary a lot. [S] https://arxiv.org/html/2501.06972v1 "Always correct" is too strong for us: a codemod is only as right as its rule and its name resolution. [J]

| Situation | Route [J] |
|---|---|
| Rename of a function, class, module, parameter or endpoint path; symbol resolves to the SDK import | Codemod |
| New required argument with a documented fixed default | Codemod |
| Positional to keyword arguments, all visible at the call | Codemod |
| `**kwargs`, dynamic attribute access, wrapper around the SDK, method name on a value of unknown type | LLM proposes, human must look |
| Response shape changed and the value flows through other code | LLM |
| Sync to async, pagination or auth flow changed | LLM, always "needs review" |
| Endpoint removed with no replacement, or a business choice is needed | Report only |

A route is chosen **per call site**, so one PR may mix them. If the same LLM edit appears many times, a developer can turn it into a reviewed codemod. Never auto-promote it.

Tools: LibCST for Python keeps formatting, ships Windows wheels for Python 3.13 (PyPI 1.10.0), and includes a `RenameCommand` that resolves qualified names. Its LICENSE is MIT with some PSF and Apache-2.0 files, which is why GitHub shows "NOASSERTION". [S] https://github.com/Instagram/LibCST/blob/main/LICENSE and https://github.com/Instagram/LibCST/blob/main/libcst/codemod/commands/rename.py . For TypeScript/JavaScript, ast-grep (MIT) has Windows wheels, but it matches syntax rather than resolved types, so add an import check. [S for license and wheels, J for the advice] https://github.com/ast-grep/ast-grep

## 6. Roles

| Role | Kind | Input -> output | May not |
|---|---|---|---|
| Orchestrator | Python code | run state -> next step | Call an LLM to decide the next step |
| Change analyst | Diff tool, plus LLM for prose | specs, changelog -> `ChangeSpec[]` with source quotes | See customer code |
| Scanner | AST code | repo + ChangeSpec -> `CallSite[]` | Edit |
| Router | Rules | CallSite -> route + reason | |
| Codemod patcher | Code | call site -> edits | |
| LLM patcher | Claude | snippets + one ChangeSpec -> search/replace edits | Use shell, network or secrets; edit tests, CI or lockfiles |
| Verifier | Code in a sandbox | diff -> `VerificationReport` | Be overridden by an LLM |
| Reviewer | Claude, fresh context | ChangeSpec + diff + report -> typed objections | Edit code, or upgrade a failed result |
| PR author | Template | report -> draft PR | Merge |

Anthropic recommends giving each worker "an objective, an output format, guidance on the tools and sources to use, and clear task boundaries". [S] https://www.anthropic.com/engineering/multi-agent-research-system
Parallelize across repos and independent files, not inside one edit. With 2.6 GB of free RAM, run one test job at a time. [J]

The reviewer fits the evaluator-optimizer pattern, which works when there are clear criteria. [S] https://www.anthropic.com/engineering/building-effective-agents Our strongest evaluator is the test run; the LLM reviewer can only lower confidence.

## 7. Tools for the LLM patcher

Start with **no tools**: we already know the call sites, so send the snippets and ask for edits. If evals show missing context, add at most four: `read_lines`, `find_symbol`, `propose_edit`, `give_up(reason)`. [J]

- Require absolute paths; Anthropic fixed repeated errors that way. [S] https://www.anthropic.com/engineering/building-effective-agents In our code, also check that each path stays inside the repo.
- More tools do not always help. Limit and paginate results, and write errors that say what to do next. [S] https://www.anthropic.com/engineering/writing-tools-for-agents
- Give the model an honest exit. `give_up` is a successful outcome, not a failure. [J]
- Customer code and changelogs are untrusted. Anthropic advises putting third-party content in `tool_result` blocks, JSON-encoding it, stating the policy in the system prompt, and least privilege. [S] https://platform.claude.com/docs/en/test-and-evaluate/strengthen-guardrails/mitigate-jailbreaks With no tools there is no natural `tool_result`, so JSON-encode, and rely on the patcher having no power beyond proposing edits.

## 8. Verify and retry

1. Clean checkout at a pinned commit. Run tests: this is the **baseline**. If they cannot run, record why and continue as "not verified".
2. Apply edits in memory. All must match exactly once, or none apply.
3. Cheap gates, in order: only allowed files; parses; AST changed; no edit outside target call sites and their imports; diff size limit; old API usage gone; formatter, linter and type checker add no new errors.
4. Run tests. Compare **per test** with the baseline: a test that passed must still pass. Earlier failures are listed, not blamed on us.
5. Check whether any test executed the changed lines.
6. On failure, reset to clean and retry with the ChangeSpec, the previous diff and a shortened error.
7. Stop at the first pass. Never delete, skip or loosen a test. If a test itself uses the old API, put that edit in a separate, clearly marked change.

Anthropic saw agents declare work done too early, and tells them that removing or editing tests is unacceptable. [S] https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents A prompt is not enough: enforce it with a file check in code. [J]

## 9. Budgets and stopping

Starting values, all [J], to be replaced by measured numbers:

| Limit | Value |
|---|---|
| LLM attempts per file group | 3 |
| Cost per repo run | $1.00 hard stop, no new attempt with under $0.25 left |
| Tool turns per attempt, if tools exist | 12 |
| Test run | 10 minutes, then kill the whole process tree |
| Open PRs per repo | 1 per API change; do not reopen one a human closed |

Stop and report when: a limit is hit, the same error comes back twice, the same diff comes back twice, a gate finds a forbidden edit, the model gives up or refuses, or the target branch moved.

**Claude API facts** (docs read 2026-12-28)

- Prices per million tokens, input/output: Haiku 5.5 $0.10/$0.50 for prompts up to 100k tokens; Sonnet 5.6 $2/$10; Opus 5.6 $4/$20. Batch is 50% off. https://platform.claude.com/docs/en/about-claude/pricing
- There is no free API tier; the smallest credit purchase is $5. Same page. This supports having a path with no key.
- Example: 40k input and 8k output, thinking included, costs $0.16 on Sonnet 5.6 or $0.32 on Opus 5.6, before caching. (our arithmetic)
- Anthropic suggests starting with Opus 5.6 and testing cheaper models by cost per *completed* task. Same page. Suggested trial: Haiku for changelog extraction, Sonnet for patches, Opus for the last attempt. [J]
- Structured outputs: `client.messages.parse(..., output_format=PydanticModel)`, then read `parsed_output`. Check `stop_reason` first; string lengths are not enforced. https://platform.claude.com/docs/en/build-with-claude/structured-outputs
- Handle `max_tokens`, `refusal`, `model_context_window_exceeded` and `schema_enforcement_failed` as failures, not answers. https://platform.claude.com/docs/en/build-with-claude/handling-stop-reasons
- `effort` defaults to `medium` on these three models; set it explicitly. Thinking counts toward `max_tokens`, so leave room. https://platform.claude.com/docs/en/build-with-claude/effort
- Task budgets are beta, advisory, and at least 20,000 tokens. They are **not** a hard cap, so our own cost counter is required. https://platform.claude.com/docs/en/build-with-claude/task-budgets
- The SDK tool runner is beta and has `max_iterations`. The docs say to use a manual loop for approval, custom logging or conditional execution, which is our case. https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-runner
- **Privacy:** Covered Models, including Opus 5.6, require 30-day data retention unless the organization qualifies for an exemption. Sonnet 5.6 and Haiku 5.5 are not on that list. This only separates the models if we have a zero-data-retention agreement: a standard API organization already meets the 30-day rule, and Anthropic's standard policy is to delete API inputs and outputs within 30 days (https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data). So retention alone is not a reason to prefer Sonnet on a standard account; cost may be. (corrected) Tell customers before sending code to any model. https://platform.claude.com/docs/en/manage-claude/api-and-data-retention

## 10. Confidence

Do not ask the model "how sure are you, 0 to 100?" and show that number. I found no evidence here that it would be calibrated. Compute a label from facts instead: [J]

| Label | Rule |
|---|---|
| **Verified** | Old usage gone, all gates pass, no newly failing test, and a test executed every changed site |
| **Partly verified** | Gates and tests pass, but some changed sites were not executed. List them |
| **Not verified** | Tests missing or could not run. Open a draft only if the customer opted in |
| **No PR** | A test newly fails, a gate fails, or the route is report only. Send a report |

"Verified" still does not prove correct behaviour: mocked tests may never touch the real API. Say so in the PR. Show the route for each site, the commands run, before and after test counts, uncovered lines and cost. Later, compare labels with merge and revert rates.

## 11. Evals first

Anthropic suggests starting with 20 to 50 simple tasks from real failures, grading what was produced rather than the path, balancing cases where the behaviour should and should not happen, and starting each trial clean. [S] https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents

Our first set: about 24 tiny Python and TypeScript repos. [J]

- 8 codemod cases, 8 LLM cases, and 8 where the right answer is **no change** or **report only** (a same-named method from another library, an already migrated repo, a removed endpoint).
- Include one repo with no tests, one with already failing tests, and one with a prompt injection in a comment.
- Hidden tests judge the result; the patcher never sees them.
- Report wrong-edit rate first, then solve rate, missed call sites, cost and time. Run LLM cases 3 times and count how often all 3 pass.
- Use recorded LLM responses in CI, so it is free and repeatable.

## 12. Challenges to the likely stack

- FastAPI, React and the official SDK behind an interface are compatible with all of this. No agent framework is needed.
- **No Docker is the real problem.** Customer tests are untrusted code. A subprocess on the Windows dev machine is not a sandbox. Until there is isolation, run only our own fixture repos locally. For customers, using their existing GitHub Actions CI on the PR branch looks simplest, but it means the PR opens *before* tests finish: keep it a draft until they do. The security researcher should confirm this. [J]
- The Python scanner can be in-process. TypeScript needs type information for harder cases, so expect a small Node helper later. [J]

## 13. Not verified

- Whether aider, SWE-agent or OpenHands results hold with current Claude models. Published ablations use 2024 models.
- mini-swe-agent's README claim of over 74% on SWE-bench Verified was read, not reproduced.
- Our limits, model split and routing table are untested starting points.
- Whether `autoresearch` and `hn-time-capsule` are legally MIT: the README says so, but no license text is included. We copy nothing from them.
- Real cost per customer PR.
