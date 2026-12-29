import { type FormEvent, useState } from "react";
import { useNavigate } from "react-router";
import { api } from "../../api/client.ts";
import type { RepoView } from "../../api/types.ts";
import { useAction } from "../../api/use-action.ts";
import { useResource } from "../../api/use-resource.ts";
import { paths } from "../../app/paths.ts";
import { useStatus } from "../../app/status.tsx";
import { Button, Empty, ErrorNotice, Field, ResourceView, visibleText } from "../../ui/index.ts";

export function StartRun({ releaseId }: { readonly releaseId: string }) {
  const repos = useResource("repos", api.listRepos);
  return (
    <ResourceView resource={repos} what="the repositories">
      {(data) =>
        data.repos.length === 0 ? (
          <Empty title="No repository is registered">
            Add one on the command line with <code>python -m sma repo add</code>.
          </Empty>
        ) : (
          <Form releaseId={releaseId} repos={data.repos} />
        )
      }
    </ResourceView>
  );
}

function Form({ releaseId, repos }: { readonly releaseId: string; readonly repos: readonly RepoView[] }) {
  const [repoId, setRepoId] = useState("");
  const status = useStatus();
  const navigate = useNavigate();
  const stopped = status.data?.kill_switch.engaged ?? false;
  const start = useAction(async () => {
    const run = await api.createRun({ repo_id: repoId, release_id: releaseId });
    status.reload();
    void navigate(paths.run(run.id));
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    void start.run();
  }

  return (
    <>
      <form className="field-row" onSubmit={submit}>
        <Field label="Repository">
          <select required value={repoId} onChange={(event) => setRepoId(event.target.value)}>
            <option value="" disabled>
              Choose a repository
            </option>
            {repos.map(({ repo }) => (
              <option key={repo.id} value={repo.id}>
                {visibleText(repo.name)}
              </option>
            ))}
          </select>
        </Field>
        <Button type="submit" busy={start.pending} disabled={stopped}>
          Start run
        </Button>
      </form>
      {stopped && <p>Everything is stopped. Allow runs again at the top of the page first.</p>}
      {start.error && <ErrorNotice title="The run did not start" error={start.error} />}
    </>
  );
}
