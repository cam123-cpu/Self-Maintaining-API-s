/**
 * Shared parts for every screen. Import from here, not from the files.
 *
 * A screen
 *   - src/screens/<name>/index.tsx has a default export, a component without props. src/app/router.tsx loads it.
 *   - Return one <Page title="...">, with <Section title="..."> inside. Page sets the h1 and the tab title.
 *     A title takes plain text only, so pass outside text through visibleText. `parents` adds links upwards.
 *   - Read the address with useParams() from react-router and link inside the app with <Link>. Paths come from
 *     `paths` in src/app/paths.ts, for example paths.run(id).
 *
 * Data
 *   const run = useResource(runId, (signal) => api.getRun(runId, signal), (data) => isActive(data.run));
 *   return <ResourceView resource={run} what="this run">{(data) => ...}</ResourceView>;
 *   - ResourceView covers loading, error and "refresh failed". You write the empty state, with <Empty>.
 *   - The third argument is the only polling: once a second while it returns true. Leave it out otherwise.
 *   - Use useAction for a write, then reload(). Pass its `pending` and `error` to Button or ConfirmDialog.
 *   - useStatus() from src/app/status.tsx has what is on and off. Call its reload() after you start a run.
 *
 * Text from a provider, customer or model (titles, quotes, details, paths, code)
 *   - <ExternalText text>, or `block` to keep line breaks. <CodeBlock code label> for code and PR bodies.
 *   - <Diff patch> for a patch. <ExternalLink url> for a link; it accepts https only and shows the host.
 *   - src/app/banned-patterns.test.ts refuses HTML injection, fetch outside src/api and other outside links.
 *
 * Status
 *   - Use CheckBadge, LabelBadge, RunBadge, OutcomeBadge, StageBadge and EffectBadge, so one status has one
 *     word everywhere. "Not run" is grey. Badge is for a status that has none of these.
 *   - An abstention is a normal result: use neutral or plain text, never ErrorNotice.
 *   - Notice is for something the reader must know first when nothing has failed.
 *
 * Style
 *   - Put screen CSS next to the screen and start its class names with the screen name, such as `run-sites`.
 *   - Colours, sizes and spaces come from src/styles/tokens.css. No colour values elsewhere, and no style={}
 *     with colours. The phone breakpoint is 40rem.
 *
 * Trying it: `npm run dev:mock` serves fixtures/samples at 127.0.0.1:5174 without a backend. Open
 * /__mock/default, /__mock/empty, /__mock/stopped or /__mock/error to choose a scenario with fresh state.
 * In a test, loadSample("run_detail.verified") from src/api/samples.ts reads one sample.
 */
export { Badge, CheckBadge, EffectBadge, LabelBadge, OutcomeBadge, RunBadge, StageBadge } from "./Badge.tsx";
export { Button } from "./Button.tsx";
export { ConfirmDialog } from "./ConfirmDialog.tsx";
export { Diff } from "./Diff.tsx";
export { CodeBlock, ExternalLink, ExternalText } from "./external.tsx";
export { Field } from "./Field.tsx";
export { count, formatCost, formatDate, formatDay, formatDuration, formatTime, visibleText } from "./format.ts";
export { Facts, Page, Section } from "./page.tsx";
export { Empty, ErrorNotice, Loading, Notice, ResourceView } from "./states.tsx";
export { type Column, Table } from "./Table.tsx";
export { STAGE_WORDS, Timeline } from "./Timeline.tsx";
