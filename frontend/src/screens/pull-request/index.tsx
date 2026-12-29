import { useParams } from "react-router";
import { ApiError, api, isActive } from "../../api/client.ts";
import type { PullRequestView, RunSummary } from "../../api/types.ts";
import { useResource } from "../../api/use-resource.ts";
import { paths } from "../../app/paths.ts";
import { CodeBlock, Diff, Empty, ExternalText, Facts, Page, ResourceView, Section, visibleText } from "../../ui/index.ts";
import { DeliveryNotice } from "./delivery.tsx";
import "./pull-request.css";

interface Loaded {
  readonly run: RunSummary;
  /** Null while the run is active, and when the run has nothing to say about a pull request. */
  readonly pull: PullRequestView | null;
}

async function load(runId: string, signal: AbortSignal): Promise<Loaded> {
  const { run } = await api.getRun(runId, signal);
  if (isActive(run)) return { run, pull: null };
  try {
    return { run, pull: await api.getPullRequest(runId, signal) };
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return { run, pull: null };
    throw error;
  }
}

export default function PullRequest() {
  const { runId = "" } = useParams();
  const loaded = useResource(
    runId,
    (signal) => load(runId, signal),
    (data) => isActive(data.run),
  );
  return (
    <Page
      title="Pull request"
      parents={[
        { name: "Overview", to: paths.overview() },
        { name: loaded.data ? `Run for ${visibleText(loaded.data.run.repo_name)}` : "Run", to: paths.run(runId) },
      ]}
    >
      <ResourceView resource={loaded} what="this pull request">
        {({ run, pull }) => {
          if (pull === null) return <Missing active={isActive(run)} />;
          return pull.kind === "none" ? (
            <NoPullRequest pull={pull} rejected={run.outcome === "rejected"} />
          ) : (
            <Contents pull={pull} repoName={run.repo_name} />
          );
        }}
      </ResourceView>
    </Page>
  );
}

function Missing({ active }: { readonly active: boolean }) {
  return active ? (
    <Empty title="The run has not finished">The pull request is shown here when it has.</Empty>
  ) : (
    <Empty title="No pull request">The run ended without a result.</Empty>
  );
}

function NoPullRequest({ pull, rejected }: { readonly pull: PullRequestView; readonly rejected: boolean }) {
  return (
    <>
      <Empty title="No pull request for this run">
        {pull.reason !== null && <ExternalText text={pull.reason} block />}
      </Empty>
      {pull.body !== null && (
        <Section title="Report">
          <PlainText text={pull.body} label="Report" />
        </Section>
      )}
      {pull.patch !== null && (
        <Section title="Patch" intro={rejected ? "Refused. Do not use this patch." : "Nothing here was sent."}>
          <Diff patch={pull.patch} />
        </Section>
      )}
    </>
  );
}

function Contents({ pull, repoName }: { readonly pull: PullRequestView; readonly repoName: string }) {
  return (
    <>
      <DeliveryNotice dryRun={pull.dry_run} delivery={pull.delivery} />
      <Section title="Title and branch">
        <Facts
          items={[
            { name: "Title", value: <strong>{pull.title !== null && <ExternalText text={pull.title} />}</strong> },
            { name: "Repository", value: <ExternalText text={repoName} /> },
            {
              name: "Branch",
              value: (
                <>
                  <code>{pull.branch !== null && <ExternalText text={pull.branch} />}</code> into{" "}
                  <code>
                    <ExternalText text={pull.base_branch} />
                  </code>
                </>
              ),
            },
            {
              name: "Opened as",
              value:
                pull.kind === "draft_pull_request"
                  ? "A draft, which cannot be merged until someone marks it ready"
                  : "A normal pull request, for a person to review and merge",
            },
          ]}
        />
      </Section>
      <Section title="Description" intro="The exact text, before GitHub formats it.">
        <PlainText text={pull.body ?? ""} label="Pull request description" />
      </Section>
      <Section title="Changed files">
        <Diff patch={pull.patch ?? ""} />
      </Section>
    </>
  );
}

function PlainText({ text, label }: { readonly text: string; readonly label: string }) {
  return (
    <div className="pull-request-text">
      <CodeBlock code={text} label={label} />
    </div>
  );
}
