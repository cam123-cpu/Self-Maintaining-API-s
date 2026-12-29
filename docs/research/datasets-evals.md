# Real data for evaluation

Checked 2026-12-28. Repo facts come from the GitHub API, dataset licenses from the Hugging Face API. No third-party code was run. Cases are in `change_cases.json` (51 cases, 15 providers, Python 34, TypeScript 12, JavaScript 5).

## Main points

1. **No public benchmark covers our exact job** (provider ships a change, find call sites in a customer repo, patch, or decline). We found none for REST API changes seen from the client side. Several cover dependency upgrades, which is close.
2. **Best fits:** TimeMachine-bench (Python, 100 verified repos) and BBCBench (41 Python, 59 JavaScript). Both are Apache-2.0 and both need Docker, which the dev machine lacks. Build our own small executable set first and run these two later in Linux CI.
3. **Clean evidence matters more than more evidence.** DepRepair reports that raw upstream material lowered pass rates by 7 to 23 points, while structured evidence raised them. It also reports that empty patches were the main failure. Feed the model a typed change record, not a whole changelog.
4. **Passing tests is not enough.** A study of ten SQLAlchemy apps found 100% median migration coverage but only a 39.75% median test-pass rate. Pooled over all apps, coverage was only 45.48% and the test-pass rate 53.61%, because one large app was mostly not migrated. The paper's section 3.1 prose swaps the median and pooled test figures; its abstract and Table 2 agree with the numbers here ([Table 2](https://arxiv.org/html/2510.26699v3)) (corrected: pooled figures added). TimeMachine-bench reports fixes that exploit low test coverage, and needless edits. Measure edits and tests separately.
5. **29 of 51 cases look safe for a deterministic rewrite, under the conditions in each note.** Most of the others are easy to edit but hard to locate (`.get()`, `.dict()`, `.append()` on an unknown type), or need a product decision. This is our judgement, not a measurement, and the set is hand-picked, so do not quote it as a real-world rate.

## Benchmarks and datasets

Code and data licenses can differ. Repos inside a dataset also keep their own licenses.

| Project | What it holds | License | Use for us |
|---|---|---|---|
| [TimeMachine-bench](https://github.com/tohoku-nlp/timemachine-bench) ([paper](https://arxiv.org/abs/2601.22597)) | 1,145 Python repos whose tests broke after dependency updates; 100 human-verified with a gold patch, target dates and versions | Apache-2.0 | **External Python test set.** In the verified file, 20 rows are tagged numpy alone and 15 of 100 have no license value: skip those. Reports pass@1 and prec@1 |
| [BBCBench](https://github.com/Elendil3703/BBCFixer) ([paper](https://arxiv.org/abs/2610.09267)) | 100 behavioral breaks with unchanged interfaces, each with a reference fix | Apache-2.0 for `BBCBench/`; no root license, so `BBCFixer/` is ideas only | **External JS set and abstention test.** 60 cases use lockfiles; the 40 image cases need about 80 GB. 24 cases are lodash, so report per library |
| [DepBench / DepRepair](https://arxiv.org/abs/2607.17957) | 95 dependency updates: Maven 38, npm 33, Cargo 15, PyPI 9 | No public repo or license found | Ideas only. Closest to our pipeline design |
| [PyMigBench](https://github.com/ualberta-smr/PyMigBench) | 3,096 labeled code changes in 335 migrations between different libraries (v2 figures) | MIT | Labels for call-site tests. The task differs: library swap, not version bump |
| [GitChameleon 2.0](https://github.com/mrcabbage972/GitChameleonBenchmark) ([paper](https://arxiv.org/abs/2507.12367)) | 328 version-specific Python problems with unit tests | Code Apache-2.0, data MIT | Model choice only: it writes new code, it does not migrate a repo |
| [VersiCode](https://github.com/wutong8023/VersiCode) ([paper](https://arxiv.org/abs/2406.07411)) | Version-aware completion and migration snippets | Repo license Apache-2.0, README badge and dataset say MIT | Snippets only. Mostly string metrics |
| [CodeUpdateArena](https://github.com/leo-liuzy/CodeUpdateArena) | 670 tasks on 54 functions | MIT | Low value: the updates are synthetic |
| [LibEvolutionEval](https://github.com/amazon-science/LibEvolutionEval) | Version-specific completion | CC-BY-NC-4.0 | Avoid: non-commercial |
| [SWE-Chain](https://github.com/CUHK-ARISE/SWE-Chain) ([paper](https://arxiv.org/abs/2605.14415)) | 155 version steps in 9 Python packages | Apache-2.0 | Ideas: it upgrades the library itself, not its clients |
| [BUMP](https://github.com/chains-project/bump) ([paper](https://arxiv.org/abs/2401.09906)) | 571 breaking updates in 153 Java projects | MIT | Ideas: Java, and asks for 250 GB of disk |
| [MigrationBench](https://github.com/amazon-science/MigrationBench), [FreshBrew](https://github.com/mrcabbage972/freshbrew) | Java version migration | Apache-2.0 | Ideas. FreshBrew targets reward hacking |
| [SWE-bench](https://github.com/SWE-bench/SWE-bench) | Issue to patch, Python | Code MIT; the Verified dataset card has no license tag | Harness ideas. Its docs recommend 120 GB disk, 16 GB RAM |
| [SWE-bench-Live](https://github.com/microsoft/SWE-bench-Live) | Fresh issues; MultiLang has 1,077 tasks in 8 languages | MIT | Later, for a general regression check |
| [SWE-PolyBench](https://github.com/amazon-science/SWE-PolyBench) | 2,110 issues in Java, JS, TS, Python | MIT | Same |
| [Multi-SWE-bench](https://github.com/multi-swe-bench/multi-swe-bench) | Issues in several languages | Code Apache-2.0, data tagged "other" | Read the data terms first |
| [Agent-Diff](https://github.com/agent-diff-bench/agent-diff) | 224 tasks on replicas of enterprise APIs, scored by state change | MIT | Idea: score provider calls by the resulting state |

### Rule sources with test fixtures

These projects contain reviewed before/after pairs, useful as test data and as a baseline.

- [ruff](https://github.com/astral-sh/ruff) (MIT): `NPY201` covers NumPy 2. It marks some renames as fixable and others as manual. Can be a dependency.
- [aws-sdk-js-codemod](https://github.com/aws/aws-sdk-js-codemod) (MIT-0): fixture folders for each v2 to v3 change. Code can be reused.
- [expressjs/codemod](https://github.com/expressjs/codemod) (MIT): ten Express 5 rules plus a combined recipe (corrected: was nine).
- [bump-pydantic](https://github.com/pydantic/bump-pydantic) (MIT): **archived**, since most users have moved. Reuse the rules and unit tests, do not depend on it.
- [gritql-stdlib](https://github.com/biomejs/gritql-stdlib): GitHub reports no license, so ideas only. The OpenAI guides point to grit for their automatic migration, and the Python guide says it needs WSL on Windows.

## Change cases

"yes" means a codemod can make the edit safely when the condition in the JSON `notes` field holds. "no" means it needs type or data-flow proof, a design choice, or a person. Where a source gave prose only, or a snippet was shortened, the note says so. New lines are shown as `;`.

| Case | Old | New | Deterministic | Source |
|---|---|---|---|---|
| openai-py-v1-chat-create | `import openai ; completion = openai.ChatCompletion.create(model="gpt-3.5-turbo", messages=[{"role": "user", "content": "Hello world"}])` | `from openai import OpenAI ; client = OpenAI() ; completion = client.chat.completions.create(model="gpt-3.5-turbo", messages=[{"role": "user", "content": "Hello world"}])` | yes | [source](https://github.com/openai/openai-python/discussions/742) |
| openai-py-v1-async | `import openai ; completion = await openai.ChatCompletion.acreate(model="gpt-3.5-turbo", messages=[{"role": "user", "content": "Hello world"}])` | `from openai import AsyncOpenAI ; client = AsyncOpenAI() ; completion = await client.chat.completions.create(model="gpt-3.5-turbo", messages=[{"role": "user", "content": "Hello world"}])` | yes | [source](https://github.com/openai/openai-python/discussions/742) |
| openai-py-v1-response-access | `print(completion['choices'][0]['text']) ; print(completion.get('usage'))` | `print(completion.choices[0].text) ; print(dict(completion).get('usage'))` | no | [source](https://github.com/openai/openai-python/discussions/742) |
| openai-py-v2-output-union | `text = item.output.strip()` | `text = item.output.strip() if isinstance(item.output, str) else handle_parts(item.output)` | no | [source](https://github.com/openai/openai-python/blob/main/CHANGELOG.md) |
| openai-py-v3-httpx2-client | `import httpx ; from openai import OpenAI ; client = OpenAI(timeout=httpx.Timeout(30.0, connect=5.0))` | `import httpx2 ; from openai import OpenAI ; client = OpenAI(timeout=httpx2.Timeout(30.0, connect=5.0))` | no | [source](https://github.com/openai/openai-python/blob/main/httpx2.md) |
| openai-node-v4-init | `import { Configuration, OpenAIApi } from "openai"; ; const configuration = new Configuration({ apiKey: process.env.OPENAI_API_KEY }); ; const openai = new OpenAIApi(configuration);` | `import OpenAI from 'openai'; ; const openai = new OpenAI({ apiKey: process.env.OPENAI_API_KEY });` | yes | [source](https://github.com/openai/openai-node/discussions/217) |
| openai-node-v4-chat | `const chatCompletion = await openai.createChatCompletion({ model: "gpt-3.5-turbo", messages }); ; console.log(chatCompletion.data.choices[0].message);` | `const chatCompletion = await openai.chat.completions.create({ model: "gpt-3.5-turbo", messages }); ; console.log(chatCompletion.choices[0].message);` | yes | [source](https://github.com/openai/openai-node/discussions/217) |
| openai-node-v4-transcription | `const response = await openai.createTranscription(fs.createReadStream("audio.mp3"), "whisper-1");` | `const response = await openai.audio.transcriptions.create({ model: 'whisper-1', file: fs.createReadStream('audio.mp3') });` | yes | [source](https://github.com/openai/openai-node/discussions/217) |
| openai-node-v5-del | `await client.files.del(fileId);` | `await client.files.delete(fileId);` | yes | [source](https://github.com/openai/openai-node/blob/master/MIGRATION.md) |
| openai-node-v5-path-params | `await client.vectorStores.files.retrieve('vs_123', 'file_456');` | `await client.vectorStores.files.retrieve('file_456', { vector_store_id: 'vs_123' });` | yes | [source](https://github.com/openai/openai-node/blob/master/MIGRATION.md) |
| openai-node-v5-http-agent | `const client = new OpenAI({ httpAgent: new HttpsProxyAgent(process.env.PROXY_URL) });` | `const client = new OpenAI({ fetchOptions: { dispatcher: new undici.ProxyAgent(process.env.PROXY_URL) } });` | no | [source](https://github.com/openai/openai-node/blob/master/MIGRATION.md) |
| stripe-py-v15-dict-methods | `name = customer.get("name", "default")` | `name = customer.to_dict().get("name", "default")` | no | [source](https://github.com/stripe/stripe-python/wiki/Migration-guide-for-v15) |
| stripe-py-v15-decimal-compare | `invoice.lines.data[0].pricing.unit_amount_decimal == "9.99"` | `from decimal import Decimal ; invoice.lines.data[0].pricing.unit_amount_decimal == Decimal("9.99")` | no | [source](https://github.com/stripe/stripe-python/wiki/Migration-guide-for-v15) |
| stripe-py-v16-reversal-rename | `isinstance(reversal, stripe.Reversal)` | `isinstance(reversal, stripe.TransferReversal)` | yes | [source](https://github.com/stripe/stripe-python/wiki/Migration-guide-for-v16) |
| stripe-py-v16-positional-path | `customer = client.v1.customers.retrieve(customer="cus_123")` | `customer = client.v1.customers.retrieve("cus_123")` | yes | [source](https://github.com/stripe/stripe-python/wiki/Migration-guide-for-v16) |
| stripe-py-v16-request-removed | `response = stripe_object.request("get", "/v1/example")` | `client = stripe.StripeClient("sk_test_...") ; response = client.raw_request("get", "/v1/example")` | no | [source](https://github.com/stripe/stripe-python/wiki/Migration-guide-for-v16) |
| stripe-py-v17-pickle-key | `customer = pickle.loads(trusted_cached_bytes) ; customer.refresh()` | `customer = pickle.loads(trusted_cached_bytes) ; customer.reattach_api_key(api_key) ; customer.refresh()` | no | [source](https://github.com/stripe/stripe-python/wiki/Migration-guide-for-v17) |
| stripe-api-basil-subscription-period | `end = subscription['current_period_end']` | `end = subscription['items']['data'][0]['current_period_end']` | no | [source](https://docs.stripe.com/changelog/basil/2025-03-31/deprecate-subscription-current-period-start-and-end) |
| stripe-api-basil-upcoming-invoice | `inv = stripe.Invoice.upcoming(customer=cus, subscription=sub)` | `inv = stripe.Invoice.create_preview(customer=cus, subscription=sub)` | no | [source](https://docs.stripe.com/changelog/basil/2025-03-31/invoice-preview-api-deprecations) |
| stripe-node-v22-options-last | `stripe.customers.retrieve('cus_123', {stripeAccount: 'acct_123'})` | `stripe.customers.retrieve('cus_123', undefined, {stripeAccount: 'acct_123'})` | yes | [source](https://github.com/stripe/stripe-node/wiki/Migration-guide-for-v22) |
| stripe-node-v22-api-key-arg | `stripe.customers.retrieve('cus_123', 'sk_test_123')` | `stripe.customers.retrieve('cus_123', undefined, {apiKey: 'sk_test_123'})` | yes | [source](https://github.com/stripe/stripe-node/wiki/Migration-guide-for-v22) |
| stripe-node-v23-error-type | `function handleError(err: Stripe.ErrorType.StripeCardError) {}` | `function handleError(err: Stripe.errors.StripeCardError) {}` | yes | [source](https://github.com/stripe/stripe-node/wiki/Migration-guide-for-v23) |
| twilio-py-v8-ssml | `say = resp.say("Hello") ; say.ssml_emphasis("you")` | `say = resp.say("Hello") ; say.emphasis("you")` | yes | [source](https://github.com/twilio/twilio-python/blob/main/UPGRADE.md) |
| twilio-py-v8-worker-stats | `client.taskrouter.v1.workspaces('WS...').workers('WK...').cumulative_statistics()` | `client.taskrouter.v1.workspaces('WS...').workers.cumulative_statistics()` | yes | [source](https://github.com/twilio/twilio-python/blob/main/UPGRADE.md) |
| twilio-node-v4-ssml | `say.ssmlEmphasis("you");` | `say.emphasis("you");` | yes | [source](https://github.com/twilio/twilio-node/blob/main/UPGRADE.md) |
| slack-py-files-upload | `client.files_upload(channels="C123", file="report.pdf", title="Report")` | `client.files_upload_v2(channel="C123", file="report.pdf", title="Report")` | no | [source](https://docs.slack.dev/changelog/2024-04-a-better-way-to-upload-files-is-here-to-stay) |
| slack-py-v3-import | `from slack import WebClient` | `from slack_sdk import WebClient` | yes | [source](https://github.com/slackapi/python-slack-sdk/blob/main/docs/english/v3-migration.md) |
| slack-node-v8-agent | `const client = new WebClient(token, { agent });` | `const client = new WebClient(token, { fetch: (url, init) => fetch(url, { ...init, dispatcher }) });` | no | [source](https://github.com/slackapi/node-slack-sdk/blob/main/docs/english/migration/web-api/migrating-web-api-package-to-v8.md) |
| github-api-2026-assignee | `requests.post(url, headers={'X-GitHub-Api-Version': '2022-11-28'}, json={'title': t, 'assignee': login})` | `requests.post(url, headers={'X-GitHub-Api-Version': '2026-03-10'}, json={'title': t, 'assignees': [login]})` | yes | [source](https://docs.github.com/en/rest/about-the-rest-api/breaking-changes) |
| github-api-2026-rate | `remaining = requests.get(f'{API}/rate_limit', headers=h).json()['rate']['remaining']` | `remaining = requests.get(f'{API}/rate_limit', headers=h).json()['resources']['core']['remaining']` | yes | [source](https://docs.github.com/en/rest/about-the-rest-api/breaking-changes) |
| github-api-2026-merge-sha | `sha = pr['merge_commit_sha']` | `# no replacement is documented in the breaking-changes entry` | no | [source](https://docs.github.com/en/rest/about-the-rest-api/breaking-changes) |
| octokit-rest-v5-namespace | `await octokit.issues.create({ owner, repo, title });` | `await octokit.rest.issues.create({ owner, repo, title });` | yes | [source](https://github.com/octokit/plugin-rest-endpoint-methods.js/releases/tag/v5.0.0) |
| shopify-api-js-v9-privacy-topics | `import {gdprTopics} from '@shopify/shopify-api';` | `import {privacyTopics} from '@shopify/shopify-api';` | yes | [source](https://github.com/Shopify/shopify-app-js/blob/main/packages/apps/shopify-api/docs/migrating-to-v9.md) |
| shopify-api-js-v10-hmac-reason | `check.reason === WebhookValidationErrorReason.MissingHeaders && check.missingHeaders.includes(ShopifyHeader.Hmac)` | `check.reason === WebhookValidationErrorReason.MissingHmac` | no | [source](https://github.com/Shopify/shopify-app-js/blob/main/packages/apps/shopify-api/docs/migrating-to-v10.md) |
| gemini-py-genai-client | `import google.generativeai as genai ; model = genai.GenerativeModel('gemini-3.8-flash') ; response = model.generate_content('Tell me a story in 300 words')` | `from google import genai ; client = genai.Client() ; response = client.models.generate_content(model='gemini-3.8-flash', contents='Tell me a story in 300 words')` | no | [source](https://ai.google.dev/gemini-api/docs/migrate) |
| anthropic-py-v1-httpx2 | `import httpx ; from anthropic import Anthropic ; client = Anthropic(timeout=httpx.Timeout(60.0, connect=5.0))` | `import httpx2 as httpx ; from anthropic import Anthropic ; client = Anthropic(timeout=httpx.Timeout(60.0, connect=5.0))` | yes | [source](https://github.com/anthropics/anthropic-sdk-python/blob/main/MIGRATION.md) |
| anthropic-py-v1-raw-async | `response = await client.messages.with_raw_response.create(...) ; message = response.parse()` | `response = await client.messages.with_raw_response.create(...) ; message = await response.parse()` | no | [source](https://github.com/anthropics/anthropic-sdk-python/blob/main/MIGRATION.md) |
| pydantic-v2-model-methods | `data = user.dict() ; obj = User.parse_obj(data)` | `data = user.model_dump() ; obj = User.model_validate(data)` | no | [source](https://github.com/pydantic/pydantic/blob/main/docs/migration.md) |
| pydantic-v2-validator | `@validator('name', pre=True) ; def validate_name(cls, v): ; return v` | `@field_validator('name', mode='before') ; def validate_name(cls, v): ; return v` | yes | [source](https://github.com/pydantic/bump-pydantic) |
| pydantic-v2-config | `class User(BaseModel): ; class Config: ; extra = Extra.forbid` | `class User(BaseModel): ; model_config = ConfigDict(extra="forbid")` | yes | [source](https://github.com/pydantic/bump-pydantic) |
| pydantic-v2-optional-default | `class User(BaseModel): ; name: Optional[str]` | `class User(BaseModel): ; name: Optional[str] = None` | yes | [source](https://github.com/pydantic/bump-pydantic) |
| sqlalchemy-20-query-get | `user = session.query(User).get(42)` | `user = session.get(User, 42)` | yes | [source](https://github.com/sqlalchemy/sqlalchemy/blob/main/doc/build/changelog/migration_20.rst) |
| sqlalchemy-20-engine-execute | `result = engine.execute(select([foo.c.id])) ; print(result.fetchall())` | `with engine.connect() as connection: ; result = connection.execute(select(foo.c.id)) ; print(result.fetchall())` | no | [source](https://github.com/sqlalchemy/sqlalchemy/blob/main/doc/build/changelog/migration_20.rst) |
| numpy-2-trapz | `area = np.trapz(y, x)` | `area = np.trapezoid(y, x)` | yes | [source](https://github.com/numpy/numpy/blob/main/doc/source/numpy_2_0_migration_guide.rst) |
| numpy-2-in1d | `mask = np.in1d(a, b)` | `mask = np.isin(a, b).ravel()` | yes | [source](https://github.com/numpy/numpy/blob/main/doc/source/numpy_2_0_migration_guide.rst) |
| numpy-2-copy-false | `b = np.array(a, copy=False)` | `b = np.asarray(a)` | yes | [source](https://github.com/numpy/numpy/blob/main/doc/source/numpy_2_0_migration_guide.rst) |
| pandas-2-append | `df1 = df1.append(df2)` | `df1 = pd.concat([df1, df2])` | no | [source](https://pandas.pydata.org/docs/whatsnew/v1.4.0.html) |
| flask-23-before-first-request | `@app.before_first_request ; def init(): ; setup_db()` | `def init(): ; setup_db() ; with app.app_context(): ; init()` | no | [source](https://github.com/pallets/flask/blob/main/CHANGES.rst) |
| express-5-redirect | `res.redirect('/users', 302);` | `res.redirect(302, '/users');` | yes | [source](https://expressjs.com/en/guide/migrating-5.html) |
| express-5-req-param | `const id = req.param('id');` | `const id = req.params.id;` | no | [source](https://expressjs.com/en/guide/migrating-5.html) |
| aws-js-v3-getobject-body | `const get = await s3.getObject({ Bucket, Key }).promise(); ; const str = get.Body.toString();` | `const get = await s3.getObject({ Bucket, Key }); ; const str = await get.Body.transformToString();` | no | [source](https://github.com/aws/aws-sdk-js-v3/blob/main/UPGRADING.md) |

### What the cases teach us

- **Official guides can be wrong or incomplete.** Stripe's Node v22 guide prints `retrieve('cus_123', {apiKey: ...})`, but the [v22.0.0 signature](https://github.com/stripe/stripe-node/blob/v22.0.0/src/resources/Customers.ts) is `retrieve(id, params?, options?)`. NumPy's guide says to replace `in1d` with `isin`; the [ruff source](https://github.com/astral-sh/ruff/blob/main/crates/ruff_linter/src/rules/numpy/rules/numpy_2_0_deprecation.rs) adds that `.ravel()` is needed to keep the shape. Check each rule against real signatures and a small run before use.
- **A spec diff alone misses changes.** Stripe v17 pickling, Stripe decimal comparison and the OpenAI v3 trust store all change behavior without a renamed symbol. Read changelogs too.
- **Raw HTTP needs its own detector.** GitHub REST changes reach code with no SDK import, so match on URL, header and JSON key.
- **Some removals have no fix.** GitHub's 2026-03-10 entry removes `merge_commit_sha` and names no replacement. The right output is a report.
- **Check release status.** Pydantic's main-branch guide says `pydantic.v1` was removed in V3, but PyPI's current stable version is 2.14.4. Branch docs are not proof of a release.

## Evaluation protocol

### Data splits

| Split | Content | Purpose |
|---|---|---|
| A. Rule fixtures | For each case: positives, negatives and an already-migrated file | Runs on every commit, no API key |
| B. Mini repos | 20 to 30 small repos we write, with tests that run in a venv or npm on Windows | Main product score |
| C. Real repos | TimeMachine-bench rows with a permissive license, BBCBench lockfile cases, and hand-labeled public repos | External check, in Linux CI |
| D. No-op | Repos that do not use the changed API, or are already migrated | False edits |
| E. Must abstain | No replacement, unclear choice, dynamic calls, no useful tests | Abstention |

Hold out whole providers and versions, not random files. Report **fresh** changes separately: models have probably seen the OpenAI v1 and Pydantic v2 migrations. Stripe v16 and v17, Stripe Node v23, OpenAI Python v3 and Slack web-api v8 (all July to November 2026) are better evidence of real skill. Compare each release date with the chosen model's training cutoff.

GitHub says standard hosted runners are free for public repos ([docs](https://docs.github.com/en/billing/concepts/product-billing/github-actions)), which suits split C. Third-party tests are untrusted code: run them only in throwaway runners, with no secrets and a read-only token.

### Labels

One label per call site: `repo, commit, change_id, file, start_line, end_line, symbol, expected` where `expected` is `edit`, `flag` or `ignore`. Label from the change record before seeing tool output. Have a second person label 20% and report agreement. Include aliases, re-exports, wrappers, dynamic access, comments, strings and test mocks.

### Steps for each repo

1. Run tests on the old version. They must pass, or the case is invalid.
2. Upgrade only the target. Run the tests again and record the failures. If none fail, mark the case "not test-covered" and rely on call-site labels.
3. Run the agent on a clean copy. It must not see the gold patch or the labels.
4. Throw away edits to test files unless the case expects them. Check that the target version is still the new one. BBCBench's judge does both.
5. Run tests, type check and lint. Compare edits with the labels.
6. Run the agent again on its own output. A second diff is a bug.

### Metrics

| Metric | Definition | First target (proposal) |
|---|---|---|
| Call-site precision | correct sites / reported sites | 0.95 or more |
| Call-site recall | correct sites / labeled sites | 0.90 or more, with misses listed |
| Patch passes | previously broken tests pass, no passing test breaks, at least one test ran | Report; no public baseline for our mix |
| Strict success | patch passes, every `edit` site is right, and there are no false edits | **Headline number** |
| Migration coverage | correctly migrated sites / `edit` sites | Report next to patch passes |
| False-edit rate | edited sites labeled `ignore` or `flag` / all edited sites | Below 1% deterministic, below 5% model |
| No-op repo rate | split D repos with any edit | 0 |
| Edit precision | changed lines also in the gold patch / changed lines | Diagnostic: valid fixes can differ |
| Abstention precision and recall | right abstentions / all abstentions; right abstentions / cases that need one | Recall 0.95 or more |
| Coverage against risk | share of cases attempted, and error rate among them, per confidence threshold | Use to set the PR threshold |
| Cost | tokens, dollars and minutes per strict success | Report |

Rules for reading the scores:

- Never count an abstention as success or as a crash. Report four results: solved, wrong patch, abstained, tool error.
- An empty patch without a stated reason is a failure, not an abstention.
- Report per repo and per change as well as pooled, so one large repo or one library cannot dominate.
- Run model paths three times. Give 95% intervals by bootstrapping over repos.
- Zero false edits in 300 independent edits only shows a true rate below about 1% (rule of three). Do not claim more.

### Systems to compare

1. Text search and replace (floor).
2. Deterministic rules only, no API key.
3. Existing codemods where they exist.
4. Model with the raw changelog.
5. Model with a structured change record and located call sites.
6. Full hybrid: rules first, model for the rest, abstain when unsure.

Row 4 against row 5 tests the DepRepair finding on our own data. Row 2 against row 6 shows whether the model is worth its cost.

### Order of work

1. Turn 10 deterministic cases into fixtures, each with at least 3 positives and 5 negatives. Start with Stripe v16 and v23, OpenAI Node v4 and v5, Twilio v8, NumPy 2 and Express 5.
2. Add 5 cases that must abstain: `merge_commit_sha`, customer-only upcoming invoice, `req.param`, tool output union, multi-item subscription period.
3. Build 10 mini repos and the scorer. Gate CI on split A and on zero edits in split D.
4. Run 10 TimeMachine-bench cases in Linux CI, then extend.

## Limits

- Snippets were read, not run. Python snippets were checked for syntax only. No case has executable fixtures yet.
- Paper results are the authors' claims; we did not reproduce them. BUMP, CodeUpdateArena and PyMigBench counts come from their papers or READMEs.
- The BBCBench README links TimeMachine-bench at `fujii-lab`, which returned 404. The working repo is `tohoku-nlp`.
- Targets in the metrics table are proposals, not published norms.
- We did not measure how often each change appears in real customer code.
