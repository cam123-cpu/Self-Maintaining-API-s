import { useParams } from "react-router";
import { api } from "../../api/client.ts";
import { useResource } from "../../api/use-resource.ts";
import { paths } from "../../app/paths.ts";
import { Empty, Page, ResourceView, visibleText } from "../../ui/index.ts";
import { ChangeEvidence } from "./ChangeEvidence.tsx";
import { DecisionPanel } from "./DecisionPanel.tsx";
import { EditedNotice, useEdited } from "./EditedNotice.tsx";
import { releaseName } from "./words.ts";
import "./changes.css";

export default function ChangeDetail() {
  const { releaseId = "", changeId = "" } = useParams();
  const release = useResource(releaseId, (signal) => api.getRelease(releaseId, signal));
  const { edited, markEdited, clearEdited } = useEdited(changeId);
  const view = release.data?.changes.find((item) => item.change.id === changeId);

  return (
    <Page
      title={view ? visibleText(view.title) : "Change"}
      parents={[
        { name: "Changes", to: paths.changes() },
        { name: release.data ? releaseName(release.data.summary) : "Release", to: paths.release(releaseId) },
      ]}
    >
      <ResourceView resource={release} what="this change">
        {({ changes }) =>
          view === undefined ? (
            <Empty title="This change is not in the release">
              {edited ? "It was removed after you opened it, so your decision was not saved." : "The release may have been compared again."}{" "}
              Go back to the release to see its current changes.
            </Empty>
          ) : (
            <>
              {edited && <EditedNotice seen={edited} current={view.change} onReload={release.reload} />}
              <div className="changes-detail">
                <ChangeEvidence view={view} />
                <DecisionPanel
                  key={changeId}
                  view={view}
                  others={changes.filter((item) => item !== view)}
                  blocked={edited?.fingerprint === view.change.fingerprint}
                  onDecided={() => {
                    clearEdited();
                    release.reload();
                  }}
                  onStale={() => {
                    markEdited(view.change);
                    release.reload();
                  }}
                />
              </div>
            </>
          )
        }
      </ResourceView>
    </Page>
  );
}
