import { useParams } from "react-router";
import { api, isActive } from "../../api/client.ts";
import type { RunDetail } from "../../api/types.ts";
import { useResource } from "../../api/use-resource.ts";
import { paths } from "../../app/paths.ts";
import { Diff, Empty, Page, ResourceView, Section, Timeline, visibleText } from "../../ui/index.ts";
import { CancelRun } from "./cancel.tsx";
import { CheckLedger } from "./checks.tsx";
import { Result } from "./result.tsx";
import { Review } from "./review.tsx";
import { AffectedCode } from "./sites.tsx";
import { SkippedFiles } from "./skipped.tsx";
import "./run.css";

const PARENTS = [{ name: "Overview", to: paths.overview() }];

export default function Run() {
  const { runId = "" } = useParams();
  const run = useResource(
    runId,
    (signal) => api.getRun(runId, signal),
    (data) => isActive(data.run),
  );
  const summary = run.data?.run;
  return (
    <Page
      title={summary ? `Run for ${visibleText(summary.repo_name)}` : "Run"}
      parents={PARENTS}
      actions={summary && isActive(summary) && <CancelRun runId={runId} onCancelled={run.reload} />}
    >
      <ResourceView resource={run} what="this run">
        {(data) => <Evidence data={data} />}
      </ResourceView>
    </Page>
  );
}

function Evidence({ data }: { readonly data: RunDetail }) {
  return (
    <>
      <Result data={data} />
      <Section title="Stages">
        <Timeline stages={data.stages} />
      </Section>
      <AffectedCode data={data} />
      {data.patch === null && data.verification === null ? (
        <Section title="Patch and checks">
          <Empty title={isActive(data.run) ? "No patch yet" : "This run made no patch"}>
            {isActive(data.run) ? undefined : "Checks run only when there is a patch to check."}
          </Empty>
        </Section>
      ) : (
        <>
          <Section
            title="Patch"
            intro={data.run.outcome === "rejected" ? "Refused. Do not use this patch." : undefined}
          >
            {data.patch ? <Diff patch={data.patch} /> : <Empty title="The patch cannot be shown" />}
          </Section>
          {data.verification && <CheckLedger verification={data.verification} />}
        </>
      )}
      {data.review && <Review review={data.review} sites={data.sites} />}
      <SkippedFiles data={data} />
    </>
  );
}
