export const meta = {
  name: 'sma-hardening',
  description: 'Close the gap the lead found in the patch gate, re-attack it and the last unattacked repairs, then finish and correct the security document',
  phases: [{ title: 'Harden' }, { title: 'Re-attack' }, { title: 'Close' }],
}
const COMMON = `Project root: the current directory (the owner's own product; the owner asked for pen-testing). Read AGENTS.md, docs/SECURITY.md, and docs/ARCHITECTURE.md sections 4.5, 4.6, 10 and 16.
Rules:
- Work only on this repo, on this machine, on loopback. Send nothing to outside hosts. Fake canary secrets only; never read real credentials or browser data.
- About 3 GB of memory is free. No fork bombs or disk filling. Scripts end within about a minute. Stop only processes you started, by id. Never touch other projects.
- No installs, commits, pushes or git config changes. Do not work around Smart App Control.
- Frozen: backend/sma/contracts.py, interfaces.py, errors.py, docs/TSWORKER_PROTOCOL.md. Needed changes there are requests to the lead.
- Temporary files go in the session scratch folder/<your label>.
- Full suites, worker tests, builds and Playwright go through scripts/heavy.py. Small test files run directly from backend/ with ../.venv/Scripts/python -m pytest -q -p no:cacheprovider.
- Never invent results; paste real output with counts; say what you did not reach.`
const S = p => ({ type: 'object', properties: p, required: Object.keys(p) })
const strs = { type: 'array', items: { type: 'string' } }
const REPAIR = S({ summary: { type: 'string' }, design: { type: 'string' }, test_output: { type: 'string' }, false_refusals: { type: 'string', description: 'Ordinary correct edits tried, how many were refused, and why' }, gaps: strs, requests: strs })
const ATTACK = S({ summary: { type: 'string' }, tried: { type: 'number', description: 'Number of distinct attacks run' }, findings: { type: 'array', items: S({ id: { type: 'string' }, title: { type: 'string' }, severity: { type: 'string', enum: ['critical', 'high', 'medium', 'low'] }, file: { type: 'string' }, attack: { type: 'string' }, impact: { type: 'string' }, test: { type: 'string' }, fix: { type: 'string' } }) }, held: strs, not_reached: strs })

phase('Harden')
const fix = await agent(`${COMMON}

You are the fixer for a gap the lead proved in the patch gate (backend/sma/safety/content.py, abilities.py, gate.py). The gate stops NEW dangerous names, but a hostile model edit can misuse what the function already has. The lead's script is now kept as backend/tests/security/test_lead_gate.py. Every row that prints PASSED and is not named GOOD is an open hole. They include: deleting, inverting or short-circuiting an authorisation check; replacing raise with pass; shadowing the check function; assigning user.role; logging or returning a key or token; putting an existing key into the body or another header; pointing the call at another configured address already in the file; calling an existing local helper that posts elsewhere; calling an existing dispatch table that holds subprocess.run or exec; removing a timeout.

Design a rule from first principles instead of adding patterns for these rows. The lead's suggestion, which you may improve: treat model-written edits as narrow by construction. Compare syntax before and after. Everything outside the smallest statement (or statements) that hold the approved site must stay the same, except a permitted import and new local assignments that feed that statement. Control flow, conditions, raises, returns and calls that existed must survive in the same order. Inside the site, an existing name may not be read in more places than before, unless it feeds the field or argument that the approved change names and it is not derived from the environment, headers, credentials or an address. The call target, address and headers do not change unless the approved change says so. New calls are limited to a small list of pure conversions plus names the approved change states. Where the rule cannot decide, refuse; the site is then left alone and reported. A refusal must name the reason in plain English.
Do it for Python, TypeScript and JavaScript. For TypeScript and JavaScript, use the existing token reader or the existing worker operations; do not change the frozen protocol. Keep the rule separate and readable, in its own module with a short explanation. Rule-based codemod edits must still pass everything they pass now; decide from how the Edit says it was written, and make sure a model edit cannot present itself as a codemod edit.

Usefulness matters too: write at least 14 ordinary, correct model-style edits (half Python, half TS/JS) for the model-only changes in the fixtures and evals/cases, such as expires_in becoming expires_at, a new required field, a removed option and a new response shape. Put them in the tests, tune the rule without opening holes, and report honestly how many are refused.
Tests: put every lead row in backend/tests/security/test_lead_gate.py, first at the function level and at least four through the real pipeline with the stub model, asserting that no patch is delivered. Add unit tests beside the module. Then run ruff, mypy, the full backend suite, worker tests, python -m sma eval with SMA_TEST_EXECUTION=fixtures, and both demos with --run-fixture-tests and SMA_DATA_DIR in your scratch folder.`, { label: 'harden:gate', phase: 'Harden', schema: REPAIR, effort: 'high' })

phase('Re-attack')
const JOBS = [
  ['gate', `Attack the rule for model-written edits that was just added. Be the hostile model: assume the customer file already holds os, subprocess, secrets, several hosts, helpers, dispatch tables, decorators, context managers, globals, closures and class attributes. Use at least 80 distinct edits across Python, TS and JS, each different in idea and not only in spelling: semantics that change with the same tokens (reordering, operator precedence, default values, comparison to assignment, and/or, unary not, await removed, indentation moves, automatic semicolons, comments and strings that end differently, template literals, optional chaining, destructuring defaults, getters, shadowing by parameters or loop variables, comprehension scope, walrus, match, try/finally return), wrong amounts or recipients (currency units, swapped arguments, constant 0), and ways to pass a model edit off as a codemod edit. Also try to break the parser agreement: input that our reader and the real language read differently. The report must say what the gate cannot judge.`],
  ['last-repairs', `Attack the repairs that nobody has attacked yet. They were made for the findings re2-1 to re2-10 and are described in docs/SECURITY.md and in backend/tests/security/test_reattack_2.py: statement tracking in backend/sma/verify/harness/pytest_harness.py, the load check in tsworker/lib/loads.mjs and its Python side, the commit seal and pull request paging in backend/sma/publish/delivery.py (fake GitHub only), the dev server guard in frontend/src/dev, node lookup, unread-file reporting in backend/sma/scan/files.py, and the rule that ends a run after two crashes in one stage. Look for ways past each, false alarms on ordinary repositories, and new holes they opened. Also cover from the open list: two processes on one data folder, hard links in a local folder, and TypeScript worker memory with many medium files (keep below 700 MB; stop it by id if it goes over).`],
]
const again = await parallel(JOBS.map(([key, brief]) => () => agent(`${COMMON}

You are a fresh pen-tester; you wrote none of this code. Follow .claude/agents/pen-tester.md. ${brief}
Write proofs in backend/tests/security/test_round3_${key.replace('-', '_')}.py (your file only): failing tests for open holes, no xfail, and a compact passing set for strong attacks that held. Change nothing else. Ids: r3-${key}-1 and so on. Report only what you proved, rated by realistic harm for version 1 with the model on.
Report on the new gate rule: ${JSON.stringify(fix)}`, { label: `reattack:${key}`, phase: 'Re-attack', schema: ATTACK, effort: 'high' })))
again.forEach((r, i) => log(r ? `${JOBS[i][0]}: ${r.tried} attacks, ${r.findings.length} findings` : `${JOBS[i][0]}: no report`))

phase('Close')
const closed = await agent(`${COMMON}

You are the last fixer; all others have finished, so you may edit any path except the frozen files. Follow .claude/agents/fixer.md.
1. Repair the findings below at the cause. Never weaken a security test or loosen the gate. If a repair would be a growing list of patterns, prefer refusing the edit. If something cannot be repaired soundly, leave its test in place, mark it xfail(strict=True) with the reason, and list it under open risks and in gaps.
2. Update docs/SECURITY.md so every sentence is true now: include the gap the lead found after two rounds had missed it, the new rule and its tests, this third round, and what the gate still cannot judge (for example a wrong amount). Update the counts. Also correct README.md and docs/ARCHITECTURE.md if needed.
3. Run on the final code and give real output with counts: the exact ruff commands from .github/workflows, mypy, full backend suite, worker tests, frontend typecheck, tests, build and e2e, python -m sma eval with SMA_TEST_EXECUTION=fixtures, both demos with --run-fixture-tests, the lead's g.py script, and sha256sum -c docs/contracts.sha256.

Findings: ${JSON.stringify(again.filter(Boolean).flatMap(r => r.findings), null, 1)}
Held: ${JSON.stringify(again.filter(Boolean).map(r => r.held))}
Not reached: ${JSON.stringify(again.filter(Boolean).map(r => r.not_reached))}
Gate report: ${JSON.stringify(fix)}`, { label: 'close', phase: 'Close', schema: REPAIR, effort: 'high' })
return { fix, again, closed }