import { Page, Section } from "../../ui/index.ts";
import { Capabilities } from "./Capabilities.tsx";
import { RecentRuns } from "./RecentRuns.tsx";
import { WaitingChanges } from "./WaitingChanges.tsx";
import "./overview.css";

export default function Overview() {
  return (
    <Page title="Overview">
      <Section title="Changes waiting for your decision">
        <WaitingChanges />
      </Section>
      <Section title="Recent runs">
        <RecentRuns />
      </Section>
      <Section title="What is on and off" intro="Runs can be stopped here. The rest is set when the server starts.">
        <Capabilities />
      </Section>
    </Page>
  );
}
