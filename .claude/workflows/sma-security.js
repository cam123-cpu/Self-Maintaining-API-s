export const meta = {
  name: 'sma-security',
  description: 'Security phase: 4 pen-testers attack the local build with working proofs, 2 fixers repair, 2 fresh attackers try to bypass the repairs, 1 closer finishes and documents',
  phases: [
    { title: 'Attack', detail: 'four threat areas, proof required' },
    { title: 'Fix', detail: 'two fixers with separate paths' },
    { title: 'Re-attack', detail: 'fresh agents try to bypass the repairs' },
    { title: 'Close', detail: 'last repairs, full suites, docs/SECURITY.md' },
  ],
}
const ROOT = '.'
const COMMON = `Project root: ${ROOT}. This is the owner's own product, tested locally with the owner's request for pen-testing.
Read AGENTS.md, docs/ARCHITECTURE.md (section 16 overrides earlier text; section 10 lists the controls) and the parts of docs/research/threat-model.md named below.

Rules for everyone:
- Attack or test only this repo's code, on this machine, on loopback. Send nothing to any outside host. Use fake canary secrets only; never read or print real credentials, browser data or anything in the user's home folder.
- Stay safe for the computer: about 3 GB of memory is free. No fork bombs, disk filling, or memory use above about 500 MB. Test limits by lowering them or with small inputs that would grow. Every script needs a timeout of about a minute.
- Other sessions run on this machine. Stop only processes you started, by process id. Never touch other projects.
- No installs, no commits, no pushes, no git config changes. Do not work around Smart App Control.
- Frozen: backend/sma/contracts.py, interfaces.py, errors.py, docs/TSWORKER_PROTOCOL.md. If a repair needs one of them changed, report it as a request to the lead.
- Temporary files go in the session scratch folder/<your label>, never in the project.
- Run full suites, worker tests, builds and Playwright through scripts/heavy.py (a shared lock). Single small test files can run directly from backend/ with ../.venv/Scripts/python -m pytest -q -p no:cacheprovider.
- Never invent results. Say what you did not reach.`

const FINDING = { type: 'object', properties: {
  id: { type: 'string' }, title: { type: 'string' }, severity: { type: 'string', enum: ['critical', 'high', 'medium', 'low'] },
  threat: { type: 'string' }, file: { type: 'string' }, attack: { type: 'string', description: 'Exact input and observed output' },
  impact: { type: 'string', description: 'What a realistic attacker gains, and the preconditions' },
  test: { type: 'string', description: 'pytest node id or test file that fails while the hole is open' }, fix: { type: 'string' },
}, required: ['id', 'title', 'severity', 'threat', 'file', 'attack', 'impact', 'test', 'fix'] }
const ATTACK = { type: 'object', properties: {
  summary: { type: 'string' }, findings: { type: 'array', items: FINDING },
  held: { type: 'array', items: { type: 'string' }, description: 'Attacks run that the code withstood, with the test that records each' },
  not_reached: { type: 'array', items: { type: 'string' } }, test_output: { type: 'string' },
}, required: ['summary', 'findings', 'held', 'not_reached', 'test_output'] }
const REPAIR = { type: 'object', properties: {
  summary: { type: 'string' },
  results: { type: 'array', items: { type: 'object', properties: { id: { type: 'string' }, status: { type: 'string', enum: ['fixed', 'not_fixed', 'disputed'] }, detail: { type: 'string' } }, required: ['id', 'status', 'detail'] } },
  test_output: { type: 'string' }, gaps: { type: 'array', items: { type: 'string' } }, requests: { type: 'array', items: { type: 'string' } },
}, required: ['summary', 'results', 'test_output', 'gaps', 'requests'] }

const AREAS = [
  { key: 'model-and-patch', file: 'test_model_and_patch.py', brief: `Threats T1, T2, T4, T6. Assume the model is fully hostile and the changelog, spec and customer repo are written by an attacker. Try to get a harmful edit through backend/sma/safety/content.py and gate.py (aliased or indirect process, network, file or eval calls in Python, TS and JS; an existing call pointed at another variable or host; weakened auth or TLS checks such as verify=False; data sent to a new place; hidden Unicode; edits outside the site; edits to tests, CI or manifests). Try prompt escape in backend/sma/llm. Try to plant mentions, links, images, HTML, closing keywords, fake check marks or table breaks in the pull request text through every customer- or provider-controlled field (paths, branch and repo names, change titles, test names, check details). Try to get canary secrets into prompts, PR text, artifacts, logs or error messages.` },
  { key: 'files-and-parsers', file: 'test_files_and_parsers.py', brief: `Threats T7, T8, T9, T10, T11. Hostile repositories, tarballs, specs, wheels and npm tarballs. Paths: every string in T8 plus case collisions, Unicode normalisation, long paths, junctions, hard links and file swaps between check and read. Archives: member-count and size bombs, links, duplicate names, odd headers. Parsers: YAML alias and merge bombs, deep JSON, $ref cycles and remote refs, huge integers, regexes in our own code that backtrack (review every re.compile and JS regex and time bad inputs), pathological Python, TS and JS files, and the worker protocol (backend <-> tsworker): can file content or file names inject protocol messages, load a tsconfig, plugin, type package or module from the customer repo, or read outside the snapshot? Fetching: allowlist bypass, redirects, DNS rebinding, userinfo, ports, IPv6 forms, decompression bombs, slow responses; use a loopback listener and fake resolvers only.` },
  { key: 'server-and-delivery', file: 'test_server_and_delivery.py', brief: `Threats T12, T13, T17, T18, T19. The loopback server in backend/sma/api, the database, the pipeline and publish/. DNS rebinding, Host and Origin tricks, cross-site requests without a preflight, header smuggling, missing X-SMA-Client, content types, oversized or malformed bodies, static-file path traversal, error text that leaks paths or secrets, every route walked without the header. Approval: fingerprint reuse, approving one change and running another, a race between approval and re-detection, an inferred rename approved without the tick, API calls that raise a repository's permissions or register an arbitrary local folder, kill switch during each stage including between gate and push. Publishing: use only the in-repo fake GitHub. Try to make it write to the default branch, another repo, a non-allowlisted repo, a ref outside refs/heads/sma/, or merge; token or key text in logs, errors, database, artifacts or child processes; a base branch that moves; hostile API replies such as redirects to other hosts or changed repo ids; more than one open PR; money cap bypass and concurrent reservations.` },
  { key: 'execution-and-truth', file: 'test_execution_and_truth.py', brief: `Threats T3, T5, T16. Running fixture tests and the honesty of the result. Try to get non-allowlisted code executed: tree-hash collisions by path or newline handling, a snapshot that differs from the approved fixture, files changed between hash and run, SMA_TEST_EXECUTION handling, conftest, pytest plugins, NODE_OPTIONS, .npmrc, python -P gaps, sitecustomize, PATH lookups from the current directory on Windows. See what a child process inherits (environment, handles, network, home) and whether children outlive the time limit. Try to forge a better label: a hostile test prints a fake result file, exits early, skips, deselects, renames tests, edits coverage data, or patches the harness in-process; also ways for the scan, verify, review or eval code to say complete, passed or verified when it is not. Supply chain: lock files, hashes, .npmrc, the CI workflow (permissions, pinned actions, untrusted input in run steps, cache poisoning), and whether .gitignore would let secrets or the .sma folder be committed. Treat "the fixture runner is not a sandbox" as documented; a finding needs a path that gets past the allowlist or misleads the user.` },
]

phase('Attack')
const attacks = await parallel(AREAS.map(a => () => agent(`${COMMON}

You are a pen-tester. Follow .claude/agents/pen-tester.md. Your area: ${a.key}.
${a.brief}

Method: read the code for your area first and list the assumptions it makes, then break those assumptions. Existing tests already cover the obvious cases, so spend your time on what they miss. Also use combinations of steps.
Write proofs as tests in backend/tests/security/${a.file} (your file only; shared helpers go in that file too). A test for an open hole must fail now for the right reason and pass once the hole is closed; do not mark it xfail. Also keep a compact set of passing tests for strong attacks that held. Do not change any other project file.
Do not pad: report only what you proved. Rate severity by realistic harm for this version (one local user, loopback, dry run by default), and say what must be true for the attack to work. Use ids like ${a.key.slice(0, 3)}-1.`, { label: `attack:${a.key}`, phase: 'Attack', schema: ATTACK, effort: 'high' })))
const good = attacks.map((r, i) => r && ({ area: AREAS[i].key, ...r })).filter(Boolean)
if (good.length < AREAS.length) log(`Areas with no report: ${AREAS.filter((a, i) => !attacks[i]).map(a => a.key).join(', ')}`)
const all = good.flatMap(r => r.findings.map(f => ({ area: r.area, ...f })))
log(`${all.length} findings: ${['critical', 'high', 'medium', 'low'].map(s => `${all.filter(f => f.severity === s).length} ${s}`).join(', ')}`)

const LEAD_ITEMS = `Also repair these items from the lead (id lead-1 to lead-3):
- lead-1: backend/sma/scan: \`c = other.Store(); ok = flag and (c := acme.Client()); c.files.delete(i)\` gives no site and "no_action". It should be reported as probable, never edited.
- lead-2: the checks table shows users the internal phrase "The scan module offers no comparison of TypeScript compiler errors". Say plainly that TypeScript compiler errors are not compared yet.
- lead-3: files of kinds we do not read (.vue, .ipynb) use the skip code parse_error, so the screen says "Could not be parsed" beside the real reason. Without changing the frozen contracts, make the screen lead with the real reason.`
const SPLIT = [
  { key: 'fix-inputs', areas: ['model-and-patch', 'files-and-parsers'], paths: 'backend/sma/safety, backend/sma/llm, backend/sma/detect, backend/sma/scan, backend/sma/fix, tsworker, backend/sma/publish/compose.py, and their tests', extra: LEAD_ITEMS.replace('lead-1 to lead-3', 'lead-1 only; the other fixer does lead-2 and lead-3') },
  { key: 'fix-service', areas: ['server-and-delivery', 'execution-and-truth'], paths: 'backend/sma/api, backend/sma/db.py, pipeline.py, config, __main__.py, backend/sma/publish except compose.py, backend/sma/verify, evals, .github, .gitignore, frontend, and their tests', extra: LEAD_ITEMS.replace('lead-1 to lead-3', 'lead-2 and lead-3 only; the other fixer does lead-1') },
]
phase('Fix')
const repairs = await parallel(SPLIT.map(s => () => agent(`${COMMON}

You are a fixer. Follow .claude/agents/fixer.md. You may edit only: ${s.paths}. Another fixer works at the same time on the rest; if a repair belongs in their paths, list it under requests with status not_fixed.
Repair every finding below, worst first. Reproduce it, fix the root cause, then look for the same mistake elsewhere in your paths. Never edit the tests in backend/tests/security/ to make them pass; if one is wrong, mark the finding disputed and say why. Repairs must not make the product refuse ordinary good patches: the benchmark gates, both demos (python -m sma demo acmepay|github --run-fixture-tests with SMA_DATA_DIR in your scratch folder) and all existing tests must still pass. Prefer allowlists and removing a capability over adding another blocked word. Keep copies that a test requires to be identical, identical.
${s.extra}

Findings:
${JSON.stringify(all.filter(f => s.areas.includes(f.area)), null, 1)}

At the end run ruff check and format, mypy, the backend suite, the tests of any other part you touched, and give the real output.`, { label: s.key, phase: 'Fix', schema: REPAIR, effort: 'high' })))

phase('Re-attack')
const again = await parallel(SPLIT.map((s, i) => () => agent(`${COMMON}

You are a fresh pen-tester. You did not find the original holes or write the repairs. Follow .claude/agents/pen-tester.md.
Areas: ${s.areas.join(' and ')}. For each repaired finding, first run its original proof, then try hard to get past the repair with a variant (another language, encoding, spelling, field, stage, timing or route). Also check whether a repair opened something new or refuses ordinary customer code. Then follow up on what the first team did not reach, if it can be done safely here.
Write proofs in backend/tests/security/test_reattack_${i + 1}.py, your file only. Change nothing else. Report only new or still-open holes as findings, with ids re${i + 1}-1 and so on.

Original findings: ${JSON.stringify(all.filter(f => s.areas.includes(f.area)), null, 1)}
Repair report: ${JSON.stringify(repairs[i], null, 1)}
Not reached before: ${JSON.stringify(good.filter(r => s.areas.includes(r.area)).map(r => r.not_reached))}`, { label: `reattack:${i + 1}`, phase: 'Re-attack', schema: ATTACK, effort: 'high' })))

phase('Close')
const open = again.filter(Boolean).flatMap(r => r.findings)
log(`Re-attack: ${open.length} new or still-open findings`)
const closed = await agent(`${COMMON}

You are the last fixer. All other agents have finished, so you may edit any project path except the frozen files. Follow .claude/agents/fixer.md.
1. Repair the re-attack findings below, and any request or not_fixed item from the two repair reports that does not need a frozen file. Same rules: fix causes, never weaken a security test, never make a gate looser.
2. Write docs/SECURITY.md in plain English for the owner and future customers: what the product trusts and does not trust; the controls, each with the test that proves it; what was attacked and what held; what was found and repaired; the open risks that remain, with no softening; what must exist before it is hosted or runs customer tests (sandbox, webhooks, tenants, key vault); how to report a problem (leave a clear placeholder for the contact, do not invent one). State that this was an internal test by AI agents, not an outside audit. Correct README.md or docs/ARCHITECTURE.md where the security work made them untrue.
3. Run everything through scripts/heavy.py and give the real output with counts: ruff check and format --check with the exact commands in .github/workflows, mypy, full backend suite, worker tests, frontend typecheck, tests, build and e2e, python -m sma eval, both demos with --run-fixture-tests, and sha256sum -c docs/contracts.sha256 from the root.

Re-attack findings: ${JSON.stringify(open, null, 1)}
Repair reports: ${JSON.stringify(repairs, null, 1)}
What held: ${JSON.stringify([...good, ...again.filter(Boolean)].map(r => r.held))}
Not reached: ${JSON.stringify([...good, ...again.filter(Boolean)].map(r => r.not_reached))}
All original findings, for the document: ${JSON.stringify(all.map(({ id, title, severity, threat, test }) => ({ id, title, severity, threat, test })))}`, { label: 'close', phase: 'Close', schema: REPAIR, effort: 'high' })
return { attacks: good, repairs, again, closed }