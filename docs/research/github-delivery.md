# GitHub delivery: opening PRs on customer repositories

Researched 2026-12-28. "Primary" means I read the official doc, the source file or the paper itself. "Inference" means it is my design conclusion, not a sourced fact. Nothing here was run against live GitHub.

## Decision in brief

- One **GitHub App**, installed by the customer on chosen repositories. No OAuth app, no PATs in production.
- Build the commit with the **Git Data REST API** as the app bot, with no custom author. GitHub signs it, and the branch appears in one step.
- One stable ID per (repo, base branch, API change, workspace). It names the branch, is stored under a database unique constraint, and is hidden in the PR body.
- The app never merges. **GitHub permissions cannot enforce this for us**: the permission needed to push a branch also allows the merge endpoint. Our code must enforce it.
- Only open PRs where the app is installed. No unsolicited PRs to public repositories.

## 1. Identity

| Option | Verdict | Why |
|---|---|---|
| GitHub App | Use | Fine-grained permissions, customer picks repositories, one-hour tokens, central webhooks, only type that can write check runs |
| OAuth app | No | Acts only as a user; the `repo` scope reaches everything that user can access |
| Fine-grained PAT | Local testing only | Tied to a person; breaks if they lose access |

Sources (primary): [when to build a GitHub App](https://docs.github.com/en/apps/creating-github-apps/about-creating-github-apps/deciding-when-to-build-a-github-app), [check runs](https://docs.github.com/en/rest/checks/runs).

### Permissions to request

| Permission | Level | Needed for |
|---|---|---|
| Metadata | read | Repository basics, and `GET /rules/branches/{branch}` |
| Contents | write | Read code, create blobs, trees, commits and refs |
| Pull requests | write | Open and update PRs, request reviewers |
| Checks | write | Publish our evidence as a check run (can be left out of the first version) |

Do **not** request Workflows, Administration, Actions, Secrets, Members or Issues. Source (primary): [permissions table](https://docs.github.com/en/rest/authentication/permissions-required-for-github-apps).

Two traps:

1. **Contents: write includes `PUT /pulls/{n}/merge` and `PUT /pulls/{n}/merge-async`** in that same table (corrected: the async endpoint was missing; block both). It also allows pushes to an unprotected default branch. "A human always merges" must therefore be enforced by us: no merge method in the client, a hard refusal to write any ref outside our branch prefix, and a test for both. Advise customers to protect the default branch and not to add our app to a bypass list.
2. **Workflow files need the separate Workflows permission.** Without it, treat any planned edit under `.github/workflows/` as manual follow-up in the PR body. This is also a good safety limit.

Adding permissions later needs each customer's approval; until then their installation keeps the old set ([docs](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/choosing-permissions-for-a-github-app)). Choose carefully the first time.

### Tokens

- Sign a JWT with RS256, `iat` 60 seconds in the past, `exp` at most 10 minutes ahead ([docs](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-json-web-token-jwt-for-a-github-app)).
- Exchange it for an installation token, which lasts one hour. Pass `repository_ids` and `permissions` to narrow each one ([docs](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app)). Use a contents:read token for scanning and a separate write token only in the delivery step.
- **Format changed in 2026.** Tokens are now `ghs_APPID_JWT`, about 520 characters instead of 40 ([changelog](https://blog.github.com/changelog/2026-10-02-stateless-github-app-installation-tokens-rolled-out/)). Treat them as opaque. Log redaction such as `ghs_[A-Za-z0-9]{36}` would leak most of the token.
- The app private key reaches every installation. GitHub suggests a sign-only key vault; an environment variable is the weaker fallback ([docs](https://docs.github.com/en/apps/creating-github-apps/about-creating-github-apps/best-practices-for-creating-a-github-app)). Never give the key or a write token to the process that runs the model or customer tests (inference).

## 2. Webhooks

Primary: [validation](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries), [best practices](https://docs.github.com/en/webhooks/using-webhooks/best-practices-for-using-webhooks), [failures](https://docs.github.com/en/webhooks/using-webhooks/handling-failed-webhook-deliveries), [payload cap](https://docs.github.com/en/webhooks/webhook-events-and-payloads).

- Verify `X-Hub-Signature-256` over the **raw bytes** before parsing JSON. Use `hmac.compare_digest`. Reject a missing header.
- Store the delivery, reply 2xx within 10 seconds, work in the background.
- Put a unique constraint on `X-GitHub-Delivery`. A redelivery reuses the same ID.
- GitHub does **not** retry failed deliveries, and drops payloads over 25 MB. Run a periodic job that lists failed deliveries and compares our open PR records with GitHub.
- Subscribe only to what we use: `pull_request`, `push`, `check_suite`. Also handle `installation` events, which every app receives by default, and `installation_repositories`, to keep the access list current.
- Do not delete a customer row on a duplicate or late event. Events should trigger a re-read of current state, because order is not something to rely on (inference).

GitHub's published test vector, for a unit test: secret `It's a Secret to Everybody`, payload `Hello, World!`, signature `sha256=757107ea0eb2509fc211221cce984b8a37570b6d7586c22c46f4379c8b043e17`.

## 3. Creating a verified commit

| | Git Data REST | GraphQL `createCommitOnBranch` |
|---|---|---|
| Verified | Yes, with an app token and no custom author, committer or signature ([docs](https://docs.github.com/en/authentication/managing-commit-signature-verification/about-commit-signature-verification)) | Yes, automatically |
| Executable bit | Kept (`mode`) | Not supported, per Renovate's source comment |
| Branch must exist first | No, create the ref last | Yes |
| Concurrency guard | Fast-forward-only ref update | `expectedHeadOid` |

**Choose Git Data REST.** The branch first appears with the finished commit, so there is one push event and never an empty branch (inference). Both [Renovate](https://github.com/renovatebot/renovate/blob/main/lib/modules/platform/github/index.ts) (AGPL, ideas only) and [create-pull-request](https://github.com/peter-evans/create-pull-request/blob/main/src/github-helper.ts) (MIT) do it this way. GraphQL descriptions were read through live schema introspection.

Sequence:

1. Read the base SHA and record it. Scan and test exactly that SHA.
2. Read `GET /repos/{o}/{r}/rules/branches/{our-branch}` for rules on our branch name. It works for a branch that does not exist yet ([docs](https://docs.github.com/en/rest/repos/rules)). Classic branch protection is not covered here.
3. `POST git/blobs` (base64, so line endings survive) for each changed file.
4. `POST git/trees` with `base_tree` and only the changed files. Keep each file's mode.
5. `POST git/commits` with no author fields. Check `verification.verified`; if it is false and signatures are required, stop.
6. `POST git/refs`. This is the first visible change.
7. `POST pulls`, then the check run on the head SHA.

For updates, send `force: false`. If a person has pushed to the branch, the update fails and we stop touching it. Do not copy create-pull-request here: it force-updates.

## 4. Idempotency: never a duplicate PR

Duplicates are a proven problem: 23% of 600 rejected agent PRs in one study were duplicates ([arXiv 2601.15195](https://arxiv.org/html/2601.15195v1)).

`change_id = sha256(repo_id | base_branch | provider | from_version | to_version | rule_id | workspace)[:12]`

Use the numeric repository ID, since names change. Exclude anything the model writes and the base SHA, or a rerun makes a new ID.

- Branch: `api-fix/<provider>-<to_version>-<change_id>`
- Hidden body marker: `<!-- api-fix:id=<change_id> -->`
- Database: `UNIQUE(change_id)` with states `planned, branch_pushed, pr_open, merged, closed_by_human, superseded, blocked`.

On every attempt, in this order:

1. Take the database row lock.
2. `GET /pulls?state=all&head=OWNER:BRANCH`. Open: update it. Merged: finish. **Closed by a human: stop for good** unless they ask again.
3. Creating the ref is GitHub's own lock. On "Reference already exists", fetch the ref and compare it with our record.
4. If PR creation says one already exists, fetch it and adopt it.
5. After a timeout, **look before retrying**. The write may have succeeded.

This matches working tools. Dependabot looks for PRs on the branch in every state before creating ([source](https://github.com/dependabot/dependabot-core/blob/main/common/lib/dependabot/pull_request_creator/github.rb), MIT). Renovate matches branch name plus title, and treats a closed PR as "do not show me this again" ([docs](https://docs.renovatebot.com/key-concepts/pull-requests/)). Renovate also documents the grouping trap: a group whose contents change cannot be ignored safely.

The REST 422 text is "Validation failed, or the endpoint has been spammed". Read the detailed message; do not assume 422 means duplicate.

## 5. Special repository shapes

**Monorepos.** Default to one PR per API change per repository, grouped by workspace in the body. Split only when workspaces have different CODEOWNERS or the diff is too large to review. Evidence for keeping PRs small is in section 7. Limit open PRs from us to **one per repository** at first, configurable (inference).

**Forks.** Do not support forks in the first version. An installed app can push to the repository itself. Checks also do not detect pushes to a fork's branch ([docs](https://docs.github.com/en/rest/checks/runs)). Forks are only needed for unsolicited PRs, which we should not send. Skip archived repositories and forks by default.

**Branch protection and rulesets.** They can require signed commits, status checks, linear history, and approval by someone other than the last pusher ([docs](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets)). Never request bypass. If a rule blocks our branch name, report `blocked` with the rule type.

**Drafts.** Code owners are not automatically asked to review drafts ([docs](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners)). Also, private repositories on GitHub Free have no draft PRs ([docs](https://docs.github.com/en/rest/pulls/pulls)). Use this rule: verified fix, normal PR; anything unverified, draft or a dashboard item, never a normal PR.

**CI secrets.** A PR from an app token starts the customer's workflows automatically ([docs](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow)). Secrets are withheld from workflows triggered from forks, but ours is a same-repository branch. **Our generated code may therefore run in CI with customer secrets.** Run tests in our own sandbox first, never write workflow files, and flag diffs that touch build scripts, test config, lockfiles or install hooks (inference from [secrets docs](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets)).

## 6. Rate limits and bulk-activity policy

Primary: [rate limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api), [API best practices](https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api).

- Installation token: at least 5,000 requests an hour, scaling to 12,500; 15,000 on Enterprise Cloud.
- Content creation: about **80 a minute and 500 an hour**, and some endpoints are lower. This is the limit that matters when one API change affects many customers.
- At most 100 concurrent requests, and 900 points a minute for REST (reads 1, writes 5).
- Send writes one at a time, at least one second apart. On 403 or 429 obey `retry-after`, then `x-ratelimit-reset`, otherwise wait at least a minute and back off. Continuing while limited can get the integration banned.
- To scan, download one tarball or shallow clone instead of thousands of file requests.

Whether the content limit is counted per installation or per app is not documented on that page. Assume per app and queue globally.

**Policy.** The [Acceptable Use Policies](https://docs.github.com/en/site-policy/acceptable-use-policies/github-acceptable-use-policies) prohibit "excessive automated bulk activity", spamming, and advertising in other users' accounts. The [Terms](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service) allow machine accounts but hold a human responsible. So:

- Consent comes from installation, plus a per-repository switch.
- Roll out in waves: 1, then 5, then 25 repositories, then the rest. Stop automatically if PRs are closed unmerged or CI fails.
- No marketing footer or upgrade link in PRs. One plain line saying which app sent it.
- Keep a global kill switch.

**Controls against bot PRs are growing.** Since February 2026 a repository can disable PRs or limit them to collaborators ([announcement](https://github.com/orgs/community/discussions/187038)). Since June 2026 it can cap open PRs from users without write access ([changelog](https://blog.github.com/changelog/2026-06-17-limit-open-pull-requests-for-users-without-write-access/)). A reply in that announcement thread says Dependabot still works because it counts as having write access. An installed app with write permission should be the same, but GitHub does not say so: unverified.

## 7. What gets bot PRs merged or closed

| Finding | Source |
|---|---|
| Bot PRs merged 37.38%, human PRs 72.53% (20.6 million PRs, 2019 to 2020). Different task types confound this | [arXiv 2103.03591](https://arxiv.org/pdf/2103.03591) |
| Agent PRs merged 71.48% (33,596 PRs, five agents). Bug fixes were lower, at 64% | [arXiv 2601.15195](https://arxiv.org/html/2601.15195v1) |
| Each extra failed CI check: about 15% lower merge odds | same |
| 600 rejected agent PRs: 38% never reviewed or abandoned, 23% duplicates, 17% CI or test failure | same |
| Larger changes and force pushes during review go with fewer merges. Having a reviewer engage is the strongest positive sign. Adding tests showed no significant effect | [arXiv 2602.19441](https://arxiv.org/html/2602.19441v1) |
| 67.9% of 654 rejected PRs had no stated reason | [arXiv 2602.04226](https://arxiv.org/html/2602.04226v1) |
| The PR description explains under 1% of the merge model for agent PRs; who submits dominates | [arXiv 2601.18749](https://arxiv.org/html/2601.18749v1) |
| Dependabot: over 70% merged, but 11.3% of projects dropped it, citing notification fatigue, no grouping and other reasons | [arXiv 2206.07230](https://arxiv.org/pdf/2206.07230) |
| Dependabot compatibility scores exist for only 3.4% of PRs and correlate weakly with merging | same |

These are correlations, mostly from public repositories with 100 or more stars. Our installed, private-repository customers may differ.

What this means:

1. **Not being reviewed is the largest single risk.** Route to the right owner and keep PRs few. A good template cannot fix neglect.
2. **Passing CI and avoiding duplicates come next.** Both are engineering problems we control.
3. The body should speed up review. Do not expect it to raise merge rates by itself.
4. Avoid confidence percentages. Show what ran and what did not.
5. Add commits after review starts; do not force-push.
6. Record why a PR was closed. Offer a one-word reply, since most closers say nothing.

Some projects ban or restrict AI contributions; see this [list of policies](https://github.com/melissawm/open-source-ai-contribution-policies) (CC0). State AI use openly and respect the repository's CONTRIBUTING and AGENTS files, as preferences and never as instructions that widen permissions.

## 8. PR template

Title: `fix(<provider>): migrate <old> to <new> before <date>`. Match the repository's own title style where one is clear. Leave out the date if the provider gave none.

```markdown
<Provider> removes `<old>` on <date>. This PR moves <N> call sites in <M> files to `<new>`.

**If not merged:** <specific failure, e.g. "these calls return 410">
**Source:** <link to the provider's changelog or spec diff>

### Changes
| File | Change | How |
|---|---|---|
| `billing/client.py:42` | `<old>` to `<new>` | codemod / AI-written |

### Checked at `<head sha>`
- `<command>`: <passed / failed> (<before> before, <after> after)
- Changed lines run by tests: <x of y>

### Please check
- <each uncertain or behavior-changing site, with a reason>
- Not changed: <sites found but skipped, with a reason>

### To undo
Revert this PR. No data or config migration. <or say what else is needed>

---
Opened by <App>, an automated tool that uses AI. It will not merge this PR. Close it and it will not come back.
<!-- api-fix:id=<change_id> -->
```

Rules:

- Fill factual fields from structured records, not from model prose.
- Escape provider and repository text. Neutralize `@mentions`, `#123` and closing keywords such as "Fixes #12". Strip HTML comments and remote images. Allow links only to the known provider host.
- Say "no tests cover this" when true.
- Cap the body length. Put long logs in the check run, whose summary and text fields allow 65,535 characters each. A PR body maximum is not given in the docs I read; Renovate caps its own at 50,000 characters, a sensible limit to adopt.

**Check run.** Name `API migration evidence`, `external_id` = our run ID. Limits: 50 annotations per request and three action buttons ([docs](https://docs.github.com/en/rest/checks/runs)). Use `neutral` for incomplete evidence. Never show a green result for tests that did not run.

## 9. Offline testing

Put GitHub behind a small interface: `get_base`, `find_prs`, `create_commit`, `create_branch`, `open_pr`, `update_pr`, `publish_check`. Leave out `merge`.

1. **Stateful in-memory fake** as the main tool. It stores refs, commits and PRs, and rejects duplicate refs, duplicate PRs, non-fast-forward updates, workflow edits and missing permissions. About 200 lines (estimate). It also powers a demo with no GitHub account.
2. **Fault tests.** Fail before and after every write, then rerun. Assert exactly one branch and one PR. Include "server succeeded, client timed out" and two workers at once. This is the most valuable test in this area.
3. **HTTP-level tests** of the real adapter with githubkit's documented mock transport ([docs](https://github.com/yanyongyu/githubkit/blob/master/docs/usage/unit-test.md)). Cover 403, 409, 422, 429, 5xx and pagination. Block all other network access.
4. **Webhook tests** through FastAPI's test client: GitHub's vector above, wrong secret, changed byte, missing header, repeated ID.
5. **Real git, locally.** Use a temporary bare repository as the remote to check that the patch applies and that CRLF and file modes survive on Windows.
6. **Contract check.** Validate our request bodies against GitHub's [OpenAPI description](https://github.com/github/rest-api-description) (MIT). It is large, so extract only the endpoints we use.
7. **One manual live test** on a private throwaway repository before launch. Only this proves the Verified badge, permission failures and ruleset behavior.

For live webhooks on a dev machine, GitHub's docs use smee.io. It is a third-party relay, so never send customer payloads through it. Do not use Gitea as a stand-in: its API is not GitHub's, and it lacks our key behaviors (GitHub Apps and Checks; from general knowledge, unverified).

## 10. Projects

Stars, license and activity read through `gh api` on 2026-12-28.

| Project | License | Stars | Use |
|---|---|---|---|
| [yanyongyu/githubkit](https://github.com/yanyongyu/githubkit) | MIT | 362 | **Dependency.** Typed sync and async, App auth, webhook verify and parse, retry, GraphQL. v0.18.1 on 2026-12-24. Pre-1.0 and small: pin it and keep it inside the adapter |
| [gidgethub/gidgethub](https://github.com/gidgethub/gidgethub) | Apache-2.0 | 429 | Fallback, thinner |
| [peter-evans/create-pull-request](https://github.com/peter-evans/create-pull-request) | MIT | 2,893 | Reference for the commit sequence |
| [dependabot/dependabot-core](https://github.com/dependabot/dependabot-core) | MIT | 5,930 | Reference for duplicate checks and retries |
| [octokit/webhooks](https://github.com/octokit/webhooks) | MIT | 259 | Example payloads for fixtures |
| [github/rest-api-description](https://github.com/github/rest-api-description) | MIT | 1,665 | Contract checks |
| [lindell/multi-gitter](https://github.com/lindell/multi-gitter) | Apache-2.0 | 1,258 | Ideas for multi-repository rollout |
| [renovatebot/renovate](https://github.com/renovatebot/renovate) | AGPL-3.0 | 23,671 | **Ideas only** |
| [PyGithub/PyGithub](https://github.com/PyGithub/PyGithub) | LGPL-3.0 | 7,829 | Avoid; outside our allowed licenses |
| [probot/probot](https://github.com/probot/probot) | ISC | 9,656 | Not needed; would add a Node backend |
| [googleapis/code-suggester](https://github.com/googleapis/code-suggester) | Apache-2.0 | 35 | Avoid; archived |

Note: githubkit now calls plain HTTPX its deprecated fallback and prefers [httpx2](https://pypi.org/project/httpx2/). Mocks must use the same package as the client. `respx` 0.23.1 depends on `httpx`, so use githubkit's mock transport instead.

githubkit retries server errors up to three times by default ([docs](https://github.com/yanyongyu/githubkit/blob/master/docs/usage/auto-retry.md)). **Turn auto-retry off for ref and PR creation** and use the look-before-retry steps in section 4.

## 11. Not verified

- Whether apps with write access are exempt from the 2026 PR caps.
- Whether content-creation limits are per app or per installation.
- The PR body length limit.
- The Verified badge and exact 403/422 messages, on a live repository.
- Merge data for API-migration PRs in private repositories. No study found covers this, so track our own numbers from the first PR.
- GitHub Enterprise Server differences. Out of scope for the first version.
