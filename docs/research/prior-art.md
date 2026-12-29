# Prior art and competitors

Checked 2026-12-28. Repo facts (stars, license, activity) come from the GitHub API that day. No third-party code was run. Vendor claims are marked as such. "Inference" marks our own judgement.

## Bottom line

1. **The idea is not new, and the niche is crowded with small projects.** A mirror of Y Combinator's Fall 2026 Requests for Startups lists "Self-Maintaining APIs" almost exactly as we describe it ([mirror](https://modelence.com/yc-rfs-fall-2026/self-maintaining-apis)). YC's live page now shows a newer batch, so the original wording is **unverified**. A GitHub repo search returned 44 hits for "self-maintaining apis" and 18 for "dependabot for apis" (search hits, not all checked).
2. **The closest match is [manohosnyy/apimend](https://github.com/manohosnyy/apimend)** (Apache-2.0, 0 stars, created 2026-12-02). It already does OpenAPI diff, call-site scan, deterministic fix without an API key, tests, contract check and a PR that is never auto-merged. It is Python only, with no hosted service.
3. **We found no sign that anyone has won.** The niche repos we checked have 0 to 15 stars. That can mean the market is open, or that demand is weak. We cannot tell which from public data.
4. **The gap is trust, not detection.** The open space is proof that a fix is right when the customer's tests are weak, across Python and TypeScript, with published accuracy numbers.
5. **Start with the API consumer as user. Test the API provider as payer.**

## Who does what, and where they stop

### Dependency bots

| Tool | Does | Stops at |
|---|---|---|
| [Dependabot](https://github.com/dependabot/dependabot-core) (MIT, 5,930 stars) | Opens PRs that update manifests, lockfiles, vendored copies and Actions references ([docs](https://docs.github.com/en/code-security/dependabot/dependabot-version-updates/about-dependabot-version-updates)) | The docs describe no edits to application code |
| Dependabot alerts + AI agents (April 2026) | Assign an alert to Copilot, Claude or Codex; it opens a draft PR and tries to fix breaking API changes and failing tests ([GitHub](https://blog.github.com/changelog/2026-04-07-dependabot-alerts-are-now-assignable-to-ai-agents-for-remediation/)) | Starts from a security alert. Needs GitHub Code Security and a Copilot plan with the coding agent |
| [Renovate](https://github.com/renovatebot/renovate) (**AGPL-3.0**, 23,671 stars) | Version PRs, grouping, automerge after passing checks ([docs](https://docs.renovatebot.com/key-concepts/automerge/)) | Its docs tell you to make the code changes yourself when an update breaks the linter |
| [fossabot](https://docs.fossa.com/docs/fossabot/dependency-upgrades) (commercial) | Reads Dependabot, Renovate and Snyk PRs, analyses impact, commits fixes using CI failures | Package upgrades. Its docs do not mention HTTP API changes |
| [GitLab breaking change resolution](https://docs.gitlab.com/user/application_security/dependency_scanning/agentic-breaking-change-resolution/) (GA in 19.7) | Fixes a failed dependency-bump pipeline and reruns it | Ultimate tier only. Needs a failed pipeline first |

These are the most dangerous competitors for SDK upgrades, because they already sit inside the customer's Git host. Their shared blind spot (inference) is a provider change with no package bump and no failing test: a REST version sunset, a removed field, a changed webhook.

### Codemod engines

| Tool | License | Notes |
|---|---|---|
| [OpenRewrite](https://github.com/openrewrite/rewrite) / Moderne | **Mixed** | GitHub reports Apache-2.0, but the [licensing page](https://docs.openrewrite.org/licensing/openrewrite-licensing) puts the Python, JavaScript and TypeScript modules under the Moderne Source Available License, which bars managed-service use. Commercial migration recipes are proprietary. Moderne sells the multi-repo platform. |
| [Codemod](https://github.com/codemod/codemod) | Apache-2.0, 1,152 stars | [codemod.com](https://codemod.com/) sells enterprise migration campaigns across repos and teams. Its site does not pitch third-party API providers. |
| [GritQL](https://github.com/biomejs/gritql) | MIT, 4,643 stars | Now lives under the Biome organisation. See the OpenAI case below. |
| [ast-grep](https://github.com/ast-grep/ast-grep) | MIT, 17,261 stars | Active. Search and rewrite for Python and TypeScript. |
| [LibCST](https://github.com/Instagram/LibCST) | MIT, some files PSF or Apache-2.0 | Python edits that keep formatting. |
| [jscodeshift](https://github.com/facebook/jscodeshift) | MIT, 10,059 stars | JavaScript/TypeScript codemods. |

**Best real precedent for a provider-shipped fix:** OpenAI shipped `openai migrate` for its Python v1 release, powered by Grit. It ran on Mac and Linux, needed WSL on Windows, and users in the thread reported code left broken ([guide](https://github.com/openai/openai-python/discussions/742)). Customers still had to hear about it, run it and check it.

### SDK generators and spec diff

- **Stainless:** Anthropic announced the acquisition on 2026-05-18 ([Anthropic](https://www.anthropic.com/news/anthropic-acquires-stainless)). Its hosted products, including the SDK generator, are being wound down ([TechCrunch](https://techcrunch.com/2026/05/18/anthropic-has-acquired-the-dev-tools-startup-used-by-openai-google-and-cloudflare/)). A search summary gave a 2026-09-01 shutdown date; **unverified**.
- **Fern:** bought by Postman in January 2026 ([Postman](https://blog.postman.com/postman-acquires-fern/), read as a search result only). Repo is Apache-2.0, 3,847 stars.
- **Speakeasy:** independent as far as we found. The CLI repo is **Elastic License 2.0**; [speakeasy-api/openapi](https://github.com/speakeasy-api/openapi) is MIT.
- **Optic:** repo [archived](https://github.com/opticdev/optic), last push January 2026. Use [oasdiff](https://github.com/oasdiff/oasdiff) (Apache-2.0, active).

These tools serve the provider: they produce a new SDK or a diff. We found no evidence that they edit the customer's calling code. They could add it, and Postman has both the specs and the provider relationships (inference).

### Coding agents

Copilot, Claude Code, Codex, Cursor and [OpenHands](https://github.com/OpenHands/OpenHands) can all do a migration when asked. **A user with a coding agent and a migration guide is our real baseline.** We must beat it on noticing the change, finding every call site, and proving the result.

### Projects in this exact niche

| Project | License, stars | What it does | Where it stops |
|---|---|---|---|
| [manohosnyy/apimend](https://github.com/manohosnyy/apimend) | Apache-2.0, 0 | See above. Isolates the write token from customer code. | Python only. Stripe, GitHub, OpenAI manifests. In real manifests only version bumps are model-free. SDK-call fixes get no contract check. |
| [Diffkind](https://diffkind.com/) | Closed source as far as we found | Checks changelogs every six hours, reviews PRs, opens draft fix PRs. JS, TS, Python ([Product Hunt](https://www.producthunt.com/products/diffkind)). Free in early access. | Its site does not say it runs the customer's tests. Sends code to Gemini. |
| [mendapi](https://github.com/mendapi/mendapi) | **AGPL-3.0**, 1 | Feed for 20 providers, local scan, rule-pack fixes, PR | Last push August 2026 |
| [ApiPatch](https://github.com/MoradMoqbel/apipatch) | MIT, 0 | Model-written fixes for Python and JS/TS, opens PRs | README describes syntax checks, not running the customer's tests |
| [Ripple](https://github.com/Aakash2408/ripple) | **No license**, 1 | Provider side: you change your API, it fixes your known consumers | Aimed at your own APIs and repos |
| [milan6190/self-maintaining-apis](https://github.com/milan6190/self-maintaining-apis) | MIT, 1 | Drift checks for REST, GraphQL and MCP; runtime field mapping | Repair is mostly plans and query fixes, not call-site PRs |
| [Contractbot](https://github.com/optimusbuilder/contractbot) | MIT, 15 | Baseline contract, CI fails on breaking change, human accepts | You update the integration |
| [apiwatcher](https://github.com/madhawk1296/apiwatcher) | **No license**, 0 | Stripe + TypeScript call-site report | Report only, by its own README |

**Name warning:** two unrelated projects already use "apimend", and "self-maintaining-apis" is a common repo name. Pick a distinct product name.

## Merge rates, and why PRs get ignored

| Evidence | Result |
|---|---|
| Greenkeeper, 7,470 projects ([2017](https://par.nsf.gov/servlets/purl/10057926)) | 32% of bot PRs merged. Projects using them still upgraded 1.6x as often as projects without. |
| Dependabot, 1,823 active projects ([He et al.](https://arxiv.org/abs/2206.07230)) | 70.13% merged for regular updates; about 74 to 76% for security. |
| Coding-agent PRs, 33,596 ([2026](https://arxiv.org/html/2601.15195)) | 71.48% merged. Build tasks 74%, fixes 64%. |
| ApiPatch, 14 titled PRs to outside repos (our GitHub search) | 5 merged, 5 closed unmerged, 4 open. All 5 merges are in one repo. |
| apimend, 1 outside PR | [Merged](https://github.com/DRYTRIX/TimeTracker/pull/1066): 19 lines added, 1 removed, 3 files. |

The Dependabot sample only includes projects with at least 10 merged Dependabot PRs, so its 70% is a friendly number. The last two rows are far too small to be a rate. Most version bumps are also easier than a breaking-change fix. **Do not quote 70% as our forecast.**

Reasons PRs die:

- **Nobody looks.** In 600 sampled rejected agent PRs (stratified over five agents; 38 were no longer accessible, so 562 were classified, but the percentages use 600) (corrected), 38% had no meaningful review, 23% were duplicates and 17% failed CI. Wrong implementation was only 3% ([source](https://arxiv.org/html/2601.15195)).
- **Size and red CI.** In the same study each failed check cut merge odds by about 15%; bigger diffs also did worse.
- **Noise.** 11.3% of Dependabot projects dropped it. Of those, 68.4% moved to another bot or custom CI, mostly Renovate. Grouped PRs were the most requested feature ([He et al.](https://arxiv.org/abs/2206.07230)).
- **No reason to trust it.** Only 3.4% of Dependabot PRs had a known compatibility score. Developers said the bot works well only with a good test suite.

## What research says about model-written migrations

- **Google:** 39 migrations, 595 changes, 74.45% of changes and 69.46% of edits generated by the model. Developers *estimated* 50% time saved; it was not timed. Checks run cheapest first: parse, "was this needed?", build, test, then human owners approve ([paper](https://arxiv.org/html/2504.09691v1)). This is one company with one monorepo and strong tests.
- **Byam:** the best model fully repaired 27% of broken Java builds, though it fixed 78% of individual compile errors ([paper](https://arxiv.org/abs/2505.07522)). The models are old now. The lesson holds: partial fixes are common.
- **TimeMachine-bench (Python):** Claude Sonnet 4 passed tests on 99% of 100 verified repos, but scored 78% on the paper's precision measure. That measure is about unneeded edits: the authors read it as over 20% of edits being redundant, not as 22% of fixes being wrong (corrected). Separately, the authors warn of "spurious solutions that exploit low test coverage", such as dummy constants that silence import errors ([paper](https://arxiv.org/html/2601.22597)). **Passing tests is not proof.**
- **Web API versions are unreliable signals.** Of 3,075 web APIs, 1,970 did not always flag breaking changes with a major version. That is the paper's best case; its worst case is 2,307. Only 2,487 of the 3,075 introduced breaking changes, so 1,970 is about 79% of those (corrected) ([Serbout and Pautasso](https://design.inf.usi.ch/sites/default/files/biblio/apiace-icwe2024.pdf)). Diff the spec; do not trust the version number.

## The honest gap

Not a gap: detecting spec changes, bumping versions, letting a model edit code, or opening a PR.

What still looks open (inference from the tables above):

1. **Proof beyond the customer's tests.** Report whether a test actually executes each changed line, check outgoing requests against the new spec, and show before and after results. If no test covers the line, say so and open an issue or a draft. apimend does part of this for Python HTTP calls; we found nobody doing it for TypeScript.
2. **Published accuracy.** We found no niche tool with a public benchmark of call-site recall, wrong edits and fix success. A small, reproducible one would set us apart.
3. **Changes with no package bump.** REST versions, removed fields, webhook payloads.
4. **A provider view.** Which consenting customers are affected, notified, fixed and still stuck. Ripple is the nearest.

Risks: GitHub, GitLab or Postman can add this. Breaking changes at any one provider may be too rare for a subscription; GitHub, for example, supports an old REST version for at least 24 months after a new one ([docs](https://docs.github.com/en/rest/about-the-rest-api/breaking-changes)), so urgency is low. Our wedge may be a feature, not a company.

## Who is the buyer?

| | API consumer | API provider |
|---|---|---|
| Pain | Outages, forced migration work | Old versions kept alive, support load, slow launches |
| Repo access | Can grant it today | Has none; every customer must opt in |
| Frequency | Low per API, higher across many APIs | Each breaking release |
| Alternative | Their own coding agent, nearly free | Migration guide, codemod, long support window |
| Sales effort | Self-serve | Slow, few and large deals |

**Recommendation (inference, no buyer interviews done):** the consumer is the user and must come first, because only they can grant repo access and merge. The provider is the more likely payer, because one release creates the same work for many customers. Build a free consumer GitHub App for one or two providers, then take merged-PR evidence to a small or mid-size provider. Do not start with provider sales.

**Cheap test before building much:** interview 5 consumers and 5 provider developer-relations or API teams. Ask what their last forced migration cost and what they do today. If consumers say "I just ask my coding agent", rethink the wedge.

## What this means for the design

1. Study apimend first. Decide openly whether to contribute, reuse parts under Apache-2.0, or differ. Do not claim to be first.
2. Use oasdiff for diffs and LibCST plus ast-grep for edits. Avoid OpenRewrite's Python and TypeScript modules for a hosted service.
3. Keep the no-key path honest. apimend finds that, in its real manifests, only version bumps qualify. Expect most real changes to need a model or a human.
4. One grouped PR per provider release, small diff, no duplicates, a cap on open PRs, and no PR when CI was already red.
5. Never open unsolicited PRs on strangers' repos.
6. Track merge rate, time to merge, wrong edits and "no action needed" results from day one.

## Not verified

- YC's original request text.
- Stainless's exact shutdown date.
- Traction, revenue or funding for any niche project. Stars are a weak proxy.
- Diffkind's fix quality; we did not install it.
- Any provider that opens PRs in customers' repos as a routine. One search found none, which does not prove there are none.
- Merge rates specific to breaking web API fixes. We found no study.
