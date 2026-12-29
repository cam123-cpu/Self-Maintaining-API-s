import { api } from "../../api/client.ts";
import type { EvalReport } from "../../api/types.ts";
import { useResource } from "../../api/use-resource.ts";
import { Empty, ExternalText, Facts, formatTime, Page, ResourceView, Section } from "../../ui/index.ts";
import { MetricTable, metricRows, PlotKey } from "./metrics.tsx";
import { Misses } from "./misses.tsx";
import { Outcomes } from "./outcomes.tsx";
import { WRONG_EDIT_METRICS } from "./words.ts";
import "./benchmark.css";

export default function Benchmark() {
  const evals = useResource("evals", api.getEvals);
  return (
    <Page title="Benchmark" intro="How often the tool is wrong, measured on cases with known answers.">
      <ResourceView resource={evals} what="the benchmark">
        {({ latest }) =>
          latest === null ? (
            <Empty title="The benchmark has not been run">
              Run <code>python -m sma eval</code> to measure it. Until then there are no accuracy numbers.
            </Empty>
          ) : (
            <Report report={latest} />
          )
        }
      </ResourceView>
    </Page>
  );
}

function Report({ report }: { readonly report: EvalReport }) {
  const rows = metricRows(report.results);
  const wrong = rows.filter((row) => WRONG_EDIT_METRICS.includes(row.metric.name));
  const others = rows.filter((row) => !WRONG_EDIT_METRICS.includes(row.metric.name));
  const outside = report.results.some((result) => result.split === "C");
  return (
    <>
      <div className="benchmark-about">
        {report.notes.length > 0 && (
          <ul className="benchmark-notes" aria-label="Notes on this report">
            {report.notes.map((note, index) => (
              <li key={index}>
                <ExternalText text={note} />
              </li>
            ))}
          </ul>
        )}
        <Facts
          items={[
            { name: "Measured", value: formatTime(report.generated_at) },
            { name: "Version", value: <ExternalText text={report.code_version} /> },
            { name: "Model", value: report.model_id === null ? "None used" : <ExternalText text={report.model_id} /> },
          ]}
        />
      </div>
      <Section
        title="Wrong edits"
        intro="The mistake that matters most: changing code that should not change. Lower is better."
      >
        {wrong.length === 0 ? (
          <Empty title="Wrong edits were not measured">This report cannot say how often they happen.</Empty>
        ) : (
          <>
            <PlotKey />
            <MetricTable caption="Wrong edits" rows={wrong} />
          </>
        )}
      </Section>
      <Section title="Results by case" intro="A wrong patch is the worst result. Leaving code alone is never counted as solved.">
        <Outcomes results={report.results} />
      </Section>
      <Section title="Other measures" intro="Higher is better.">
        {others.length === 0 ? (
          <Empty title="No other measures in this report" />
        ) : (
          <MetricTable caption="Other measures" rows={others} />
        )}
      </Section>
      <Section title="Known mistakes">
        <Misses misses={report.misses} />
      </Section>
      <p className="benchmark-limits">
        {outside
          ? "Only the outside repositories say something about real projects. We wrote all other cases ourselves, so they show whether the tool got worse, not how well it does elsewhere."
          : "We wrote all of these cases ourselves. They show whether the tool got worse, not how well it does on real projects."}
      </p>
    </>
  );
}
