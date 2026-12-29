import { type Check, CHECK_STATUSES, type SuiteComparison, type VerificationReport } from "../../api/types.ts";
import {
  CheckBadge,
  type Column,
  count,
  ExternalText,
  formatDuration,
  Section,
  Table,
} from "../../ui/index.ts";
import { CHECK_TEXT, consequence } from "./words.ts";

const COLUMNS: readonly Column<Check>[] = [
  { header: "Check", cell: (check) => CHECK_TEXT[check.name].name },
  { header: "Result", cell: (check) => <Result check={check} /> },
  { header: "What it found", cell: (check) => <Finding check={check} /> },
];

const STATUS_WORDS = { passed: "passed", failed: "failed", inconclusive: "inconclusive", not_run: "not run" } as const;

/** One row for each check, including those that did not run. */
export function CheckLedger({ verification }: { readonly verification: VerificationReport }) {
  const totals = CHECK_STATUSES.map((status) => ({
    status,
    total: verification.checks.filter((check) => check.status === status).length,
  })).filter(({ total }) => total > 0);
  return (
    <Section title="Checks" intro={`${totals.map(({ status, total }) => `${total} ${STATUS_WORDS[status]}`).join(", ")}.`}>
      <Table caption="Checks of the patch" columns={COLUMNS} rows={verification.checks} rowKey={(check) => check.name} />
      {verification.tests && <BrokenTests tests={verification.tests} />}
      <p className="run-caution">
        Passing checks do not prove that the code is right. Tests that imitate the API never reach the real one.
      </p>
    </Section>
  );
}

function Result({ check }: { readonly check: Check }) {
  const effect = consequence(check);
  return (
    <>
      <CheckBadge status={check.status} />
      {effect !== null && <div className="run-consequence">{effect}</div>}
    </>
  );
}

function Finding({ check }: { readonly check: Check }) {
  return (
    <>
      <ExternalText text={check.detail} />
      {check.command !== null && (
        <div className="run-command">
          <code>
            <ExternalText text={check.command} />
          </code>
          {check.duration_ms !== null && ` ${formatDuration(check.duration_ms)}`}
        </div>
      )}
    </>
  );
}

/** Tests that passed before and do not now, including those that disappeared. */
function BrokenTests({ tests }: { readonly tests: SuiteComparison }) {
  const passing = new Set(tests.after.cases.filter((item) => item.status === "passed").map((item) => item.name));
  const broken = tests.before.cases.filter((item) => item.status === "passed" && !passing.has(item.name));
  if (broken.length === 0) return null;
  return (
    <div>
      <h3>{count(broken.length, "test")} passed before and did not pass after</h3>
      <ul className="run-broken">
        {broken.map((item, index) => (
          <li key={index}>
            <ExternalText text={item.name} />
          </li>
        ))}
      </ul>
    </div>
  );
}
