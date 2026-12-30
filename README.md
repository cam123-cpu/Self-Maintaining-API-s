# Self-Maintaining APIs

**Agents that don't just announce API changes. They scan your code and prepare the pull request with the fix.**

When an API provider ships a breaking change, `sma` finds the affected calls in a Python or TypeScript/JavaScript
repository, writes the smallest fix it can justify, checks it, and prepares one pull request that says what was
and was not verified. When it cannot justify a fix it leaves the code alone and says why. A person always merges.

![The dashboard: changes waiting for a decision, and recent runs with their results](docs/images/overview.png)

A fix from the offline demo. GitHub's 2026-03-10 API version renamed and moved fields that this small bot uses:

![The patch: the API version, two renamed request fields and one moved response field](docs/images/patch.png)

Every result lists all of its checks, including the ones that did not run:

![The list of checks: 13 passed and 1 not run](docs/images/checks.png)

> **Status: early version.** It works offline on the example repositories in this project, and by default sends nothing
> to GitHub. It has not been used with the live GitHub service or with a real AI model yet. See
> [the limits](#limits-you-should-know).

This is version 1: one user, on one machine. The name is a working name.

## How it works

1. **Detect.** Compare two versions of an API description or SDK and list the changes.
2. **Approve.** You read each change and approve or reject it. Nothing is fixed without this.
3. **Fix.** Scan the repository, then use fixed rewrite rules. If you allow it, Claude may propose edits where no
   rule fits.
4. **Check.** A gate and up to 13 named checks decide whether there is a pull request, and what it may claim.
5. **Deliver.** By default the pull request is written to disk and shown in the dashboard. Nothing is sent.

The design and its reasons are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). What was tested for security, and the
risks that remain, are in [docs/SECURITY.md](docs/SECURITY.md).

## Quick start

You need Python 3.13 and Node.js. From the repository root:

```
python -m venv .venv
.venv/Scripts/python -m pip install --require-hashes -r backend/requirements.txt
npm ci --prefix tsworker
npm ci --prefix frontend
npm run build --prefix frontend
```

On Linux and macOS use `.venv/bin/python`. Then, from `backend/`:

```
../.venv/Scripts/python -m sma doctor    # what is installed, on and off
../.venv/Scripts/python -m sma demo      # offline, with a made-up provider and two small shops
../.venv/Scripts/python -m sma serve     # dashboard on http://127.0.0.1:8000
```

`demo github` does the same with a reduced excerpt of GitHub's 2022-11-28 and 2026-03-10 API descriptions and a small
bot that we wrote. `--run-fixture-tests` also runs the tests of these example repositories. They run on this computer
with your rights and without a sandbox. The demo approves changes for you; everywhere else a person does.

## Your own repository

Also from `backend/`, with the Python of the virtual environment:

```
python -m sma repo add shop --path C:/work/shop
python -m sma detect github 2022-11-28 2026-03-10
python -m sma serve                   # approve changes and start a run
```

`detect` knows a fixed list of providers. Use `--old FILE --new FILE` for versions it has no files for. Each
file must state the right package or API and exactly the version you gave, or detection stops. For GitHub, only the
files in our catalog are accepted. Stripe's published OpenAPI file cannot be used yet; its Python and npm packages can.
This rules out a mix-up, not a forged file.

The repository folder is only read; a patch lands in `.sma/runs/<run>/`. With the dashboard stopped,
`python -m sma run REPO RELEASE` does the same as the button. Releases saved by a version without this check must be
compared again, and their old runs can only be listed.

`python -m sma eval` runs the benchmark. It runs tests of example repositories only with `--run-fixture-tests` or
`SMA_TEST_EXECUTION=fixtures`. Without them the figures about tests are left out.

## Settings

Environment variables, all optional:

| Name | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | none | Turns on the model, for repositories where it is allowed |
| `SMA_RUN_BUDGET_MICRO_USD` | `1000000` | Spending cap per run. The default, one US dollar, is also the maximum |
| `SMA_OFFLINE` | `0` | `1` stops downloads of provider files |
| `SMA_TEST_EXECUTION` | `off` | `fixtures` runs the tests of our own fixtures on this computer, never of other repositories. There is no sandbox |
| `SMA_PUBLISH` | `dry_run` | `github` also needs the four settings below and `repo add --allow-publish` |
| `SMA_GITHUB_APP_ID`, `SMA_GITHUB_INSTALLATION_ID`, `SMA_GITHUB_PRIVATE_KEY_FILE` | none | GitHub App credentials |
| `SMA_GITHUB_ALLOWLIST` | none | Comma-separated `owner/name` |
| `SMA_DATA_DIR` | `.sma` | Database, saved files and dry-run pull requests |
| `SMA_PORT` | `8000` | Dashboard port. The address is always this machine |

With a key, and only for a repository where you allow the model, the code around an affected call is sent to Anthropic, and the model we use
requires 30-day data retention. Without a key everything else works, and sites that need a model are listed.

## Limits you should know

- **It misses calls.** Wrappers, dependency injection and addresses built from configuration can hide a call. We
  list files we could not read, but we cannot list what we did not notice.
- **It reads Python, JavaScript and TypeScript files only.** A notebook, a `.vue` file or a program in another
  language that names the API is listed as not searched. So are submodules, linked folders and code files over 1 MB.
  The search then counts as incomplete. Settings files count only if they also hold a command such as `curl`.
- **It does not run your tests.** Version 1 has no safe sandbox, so your repository gets static checks only and
  the result is labelled `not_verified`. Run your own tests before merging.
- **Static checks see literal values only.** A request body built at run time is reported as inconclusive.
- **New TypeScript compiler errors are not checked yet,** so a TypeScript fix is at best `partly_verified`.
- **`verified` does not mean correct.** Tests with mocks may never reach the real API. In JavaScript, a changed call
  that only ended in an error during a test still counts as run.
- **It does not upgrade packages.** If a fix needs a newer SDK, you get a patch and the upgrade it belongs to.
- **Few real changes have a safe automatic fix.** Expect many to be reported and not fixed.
- **Real-world accuracy is not measured yet.** Our benchmark uses cases we wrote, so it finds regressions only.
- **GitHub mode has not been tested against the live service.** Keep it off until that test is done.
- **There is no login.** Anyone who can use this computer account can use the dashboard. Do not expose the port.
- **Do not start `sma` from a folder you do not trust.** Python loads files from the current folder first.
- **The gate cannot tell a wrong value from a right one.** It keeps an AI-written edit to the approved change, but the
  amount, unit or list item in it can still be wrong. Read every AI-written line. It also refuses some correct edits.
- **No outside security audit.** The testing so far was done by AI agents inside this project. Each of three rounds found
  new holes.

## Development

Rules and commands are in [AGENTS.md](AGENTS.md).
