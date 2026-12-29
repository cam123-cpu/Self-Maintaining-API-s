import { Link } from "react-router";
import { api } from "../../api/client.ts";
import type { DetectedVersion, Repo, RepoView } from "../../api/types.ts";
import { useResource } from "../../api/use-resource.ts";
import { paths } from "../../app/paths.ts";
import { Empty, ExternalText, Facts, Page, ResourceView, Section, visibleText } from "../../ui/index.ts";
import { Settings } from "./Settings.tsx";
import "./repos.css";

const VERSION_SOURCES: Record<DetectedVersion["source"], string> = {
  manifest: "package list",
  lockfile: "lock file",
  http_header: "request header",
  client_option: "client option",
  module_attribute: "module setting",
};

export default function Repos() {
  const repos = useResource("repos", api.listRepos);
  return (
    <Page
      title="Repositories"
      intro={
        <>
          To add a repository or allow pull requests on GitHub, use <code>python -m sma repo add</code> on the
          command line. This page cannot do either, on purpose.
        </>
      }
    >
      <ResourceView resource={repos} what="the repositories">
        {(data) =>
          data.repos.length === 0 ? (
            <Empty title="No repository is registered">
              Add your own with <code>python -m sma repo add</code>, or run <code>python -m sma demo</code> to
              see the samples.
            </Empty>
          ) : (
            <div className="repos-list">
              {data.repos.map((view) => (
                <Repository key={view.repo.id} view={view} onChanged={repos.reload} />
              ))}
            </div>
          )
        }
      </ResourceView>
    </Page>
  );
}

function Repository({ view, onChanged }: { readonly view: RepoView; readonly onChanged: () => void }) {
  const { repo, detected_version: version, last_run_id: run } = view;
  return (
    <Section title={visibleText(repo.name)}>
      <div className="repos-columns">
        <Facts
          items={[
            { name: "Source", value: <Source repo={repo} /> },
            { name: "Version in use", value: <Version version={version} hasRun={run !== null} /> },
            { name: "Base branch", value: <ExternalText text={repo.base_branch} /> },
            { name: "GitHub pull requests", value: repo.allow_publish ? "Allowed" : "Not allowed" },
            { name: "Last run", value: run === null ? "None" : <Link to={paths.run(run)}>Open the last run</Link> },
          ]}
        />
        <Settings repo={repo} onChanged={onChanged} />
      </div>
    </Section>
  );
}

function Source({ repo }: { readonly repo: Repo }) {
  const place = (
    <code>
      <ExternalText text={repo.full_name ?? repo.root ?? "unknown"} />
    </code>
  );
  if (repo.source === "github") return <>GitHub, {place}</>;
  return repo.source === "local" ? <>Folder on this computer, {place}</> : <>Our sample, {place}</>;
}

function Version({ version, hasRun }: { readonly version: DetectedVersion | null; readonly hasRun: boolean }) {
  if (version === null) return hasRun ? "Not found in the code" : "Not known before the first run";
  return (
    <>
      <ExternalText text={version.value} />, from the {VERSION_SOURCES[version.source]} in{" "}
      <code>
        <ExternalText text={version.path} />
      </code>
    </>
  );
}
