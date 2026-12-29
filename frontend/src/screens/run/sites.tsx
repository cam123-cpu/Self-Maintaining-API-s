import { Link } from "react-router";
import { isActive } from "../../api/client.ts";
import type { RunDetail, SiteVerification, SiteView } from "../../api/types.ts";
import { paths } from "../../app/paths.ts";
import { Badge, CheckBadge, CodeBlock, count, Empty, ExternalText, Section } from "../../ui/index.ts";

const GROUPS = [
  { group: "fixed", title: "Fixed", intro: null },
  {
    group: "needs_model",
    title: "Needs a model",
    intro: "No rule covers these. A model could try them, if you allow it for this repository and set a key.",
  },
  {
    group: "left_alone",
    title: "Left alone",
    intro: "There was no fix we could justify, so the code is unchanged. These need a person.",
  },
] as const;

/** Every affected place in the repository, by what happened to it. */
export function AffectedCode({ data }: { readonly data: RunDetail }) {
  return (
    <Section title="Affected code">
      {data.sites.length === 0 ? <NoSites data={data} /> : <Groups data={data} />}
    </Section>
  );
}

function NoSites({ data }: { readonly data: RunDetail }) {
  const { run } = data;
  if (run.sites_total > 0) {
    return (
      <Empty title={`${count(run.sites_total, "affected place")} found`}>
        {isActive(run)
          ? "They are listed here when the fixes have been written."
          : "The run ended before they could be listed."}
      </Empty>
    );
  }
  if (data.scan_complete === true) return <Empty title="No affected code was found" />;
  if (data.scan_complete === false) {
    return (
      <Empty title="None found in the files that could be searched">
        Some files were not searched, so this does not mean the repository is safe.
      </Empty>
    );
  }
  return <Empty title={isActive(run) ? "The search has not finished" : "The search did not finish"} />;
}

function Groups({ data }: { readonly data: RunDetail }) {
  const checked = new Map(data.verification?.sites.map((site) => [site.site_id, site]));
  const refused = data.run.outcome === "rejected";
  return GROUPS.map(({ group, title, intro }) => {
    const sites = data.sites.filter((view) => view.group === group);
    if (sites.length === 0) return null;
    return (
      <div className="run-group" key={group}>
        <h3>
          {group === "fixed" && refused ? "Fix written, then refused" : title}: {sites.length}
        </h3>
        {intro !== null && <p className="run-group-intro">{intro}</p>}
        <ul className="run-sites">
          {sites.map((view) => (
            <Site key={view.site.id} view={view} releaseId={data.run.release_id} checked={checked.get(view.site.id)} />
          ))}
        </ul>
      </div>
    );
  });
}

interface SiteProps {
  readonly view: SiteView;
  readonly releaseId: string;
  readonly checked: SiteVerification | undefined;
}

function Site({ view, releaseId, checked }: SiteProps) {
  const { site, abstention } = view;
  return (
    <li>
      <div className="run-site-head">
        <code className="run-site-place">
          <ExternalText text={site.path} />:{site.line}
        </code>
        {view.group === "fixed" && <Author author={view.author} />}
      </div>
      <p>
        <Link to={paths.change(releaseId, site.change_id)}>
          <ExternalText text={view.change_title} />
        </Link>
      </p>
      {abstention && (
        <p>
          <ExternalText text={abstention.detail} />
        </p>
      )}
      {site.confidence !== "exact" && (
        <p>
          {site.confidence === "probable" ? "Probably" : "Possibly"} affected:{" "}
          <ExternalText text={site.reason} />
        </p>
      )}
      {checked && <SiteChecks checked={checked} />}
      {view.code_after === null ? (
        <CodeBlock code={view.code_before} label={`Unchanged code at line ${site.line}`} />
      ) : (
        <details>
          <summary>Before and after</summary>
          <div className="run-site-codes">
            <CodeBlock code={view.code_before} label={`Before, line ${site.line}`} />
            <CodeBlock code={view.code_after} label={`After, line ${site.line}`} />
          </div>
        </details>
      )}
    </li>
  );
}

function Author({ author }: { readonly author: SiteView["author"] }) {
  if (author === "model") {
    return (
      <Badge tone="warn" shape="half">
        AI-written
      </Badge>
    );
  }
  return (
    <Badge tone="neutral" shape="dot">
      {author === "codemod" ? "Written by a rule" : "No edit recorded"}
    </Badge>
  );
}

function SiteChecks({ checked }: { readonly checked: SiteVerification }) {
  return (
    <dl className="run-site-checks">
      <div>
        <dt>Matches the new API</dt>
        <dd>
          <CheckBadge status={checked.contract} />
        </dd>
      </div>
      <div>
        <dt>Run by a test</dt>
        <dd>
          <Executed executed={checked.executed} />
        </dd>
      </div>
    </dl>
  );
}

function Executed({ executed }: { readonly executed: boolean | null }) {
  if (executed === null) return <CheckBadge status="not_run" />;
  return executed ? (
    <Badge tone="good" shape="check">
      Yes
    </Badge>
  ) : (
    <Badge tone="warn" shape="dash">
      No
    </Badge>
  );
}
