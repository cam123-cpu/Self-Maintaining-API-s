const id = encodeURIComponent;

/** Every address in the app. The server must answer each of them with index.html. */
export const paths = {
  overview: () => "/",
  changes: () => "/changes",
  release: (releaseId: string) => `/changes/${id(releaseId)}`,
  change: (releaseId: string, changeId: string) => `/changes/${id(releaseId)}/${id(changeId)}`,
  repos: () => "/repos",
  run: (runId: string) => `/runs/${id(runId)}`,
  pullRequest: (runId: string) => `/runs/${id(runId)}/pull-request`,
  benchmark: () => "/benchmark",
};
