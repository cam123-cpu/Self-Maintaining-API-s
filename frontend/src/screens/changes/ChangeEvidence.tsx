import type { ChangeSpec, ChangeView, Evidence, Replacement } from "../../api/types.ts";
import {
  CodeBlock,
  EffectBadge,
  ExternalLink,
  ExternalText,
  Facts,
  Notice,
  Section,
} from "../../ui/index.ts";
import { TransformText } from "./TransformText.tsx";
import { KIND_WORDS, placeOf } from "./words.ts";

const BASIS_WORDS: Record<ChangeSpec["basis"], string> = {
  diff: "Comparing the two versions",
  reviewed_pack: "Our own list of changes",
  prose: "The provider's text only",
};

const SOURCE_WORDS: Record<Evidence["source"], string> = {
  old_spec: "Old API description",
  new_spec: "New API description",
  old_sdk: "Old SDK",
  new_sdk: "New SDK",
  pack: "Our own list of changes",
  page: "Provider's page",
  oasdiff: "Second comparison tool",
};

export function ChangeEvidence({ view }: { readonly view: ChangeView }) {
  const { change } = view;
  const place = placeOf(change);
  return (
    <div className="changes-evidence">
      <Facts
        items={[
          { name: "Effect", value: <EffectBadge effect={change.contract_effect} /> },
          { name: "Kind", value: KIND_WORDS[change.kind] },
          { name: "Where", value: place === null ? "Everywhere" : <Code text={place} /> },
          ...(change.location.pointer === null
            ? []
            : [{ name: "Field", value: <Code text={change.location.pointer} /> }]),
          { name: "Found by", value: BASIS_WORDS[change.basis] },
        ]}
      />
      <Section title="What changed">
        <BeforeAfter change={change} />
      </Section>
      <Section title="What to use instead">
        {change.replacement === null ? (
          <p>The provider names no replacement that we could find.</p>
        ) : (
          <ReplacementText replacement={change.replacement} />
        )}
      </Section>
      <Section title="The fix we would write">
        <Fix view={view} />
      </Section>
      <Section title="Sources">
        <Sources evidence={change.evidence} />
      </Section>
    </div>
  );
}

function Code({ text }: { readonly text: string }) {
  return (
    <code>
      <ExternalText text={text} />
    </code>
  );
}

export function BeforeAfter({ change }: { readonly change: ChangeSpec }) {
  const { before, after } = change;
  if (before === null && after === null) {
    return <p>There is no before and after to compare. The provider only describes this change in words.</p>;
  }
  return (
    <div className="changes-compare">
      <div>
        <h3>Before</h3>
        {before === null ? <p>Did not exist</p> : <CodeBlock code={before} label="Before" />}
      </div>
      <div>
        <h3>After</h3>
        {after === null ? <p>No longer exists</p> : <CodeBlock code={after} label="After" />}
      </div>
    </div>
  );
}

function ReplacementText({ replacement }: { readonly replacement: Replacement }) {
  const { basis, quote, source_url: url, target } = replacement;
  return (
    <>
      <p>
        <Code text={target} />
      </p>
      {basis === "inferred" && (
        <Notice title="This is our guess">
          <p>
            The provider does not say this. One name was removed and another was added in the same place, so we
            paired them. Check it before you approve.
          </p>
        </Notice>
      )}
      {quote !== null && (
        <figure className="changes-quote">
          <figcaption>The provider says</figcaption>
          <blockquote>
            <ExternalText text={quote} block />
          </blockquote>
        </figure>
      )}
      {basis === "reviewed_pack" && <p>From our own list of changes, linked to the provider's page.</p>}
      {url !== null && (
        <p>
          <ExternalLink url={url}>Read the source</ExternalLink>
        </p>
      )}
    </>
  );
}

function Fix({ view: { change, fixability } }: { readonly view: ChangeView }) {
  if (fixability === "report") {
    return <p>None. A run lists the affected code it finds, and you fix it by hand.</p>;
  }
  return (
    <>
      {change.transform === null ? (
        <p>
          No fixed rule covers this change, so an AI model would write the fix. That happens only in repositories
          where you allow it. Elsewhere the affected code is listed.
        </p>
      ) : (
        <TransformText transform={change.transform} symbol={change.location.symbol?.name ?? null} />
      )}
      <p>
        {change.works_on === "both"
          ? "The new code also works on the old version, so it can be merged on its own."
          : "The new code works only on the new version. We open a pull request only if the repository is already on that version or the same patch moves it there. Otherwise you get the patch to merge with your upgrade."}
      </p>
    </>
  );
}

function Sources({ evidence }: { readonly evidence: readonly Evidence[] }) {
  return (
    <ul className="changes-sources">
      {evidence.map((item, index) => (
        <li key={index}>
          <h3>{SOURCE_WORDS[item.source]}</h3>
          {item.excerpt !== null && <CodeBlock code={item.excerpt} label={SOURCE_WORDS[item.source]} />}
          {item.url !== null && (
            <p>
              <ExternalLink url={item.url}>Open the page</ExternalLink>
            </p>
          )}
          <p className="changes-hash">
            Saved file, SHA-256 <code>{item.sha256}</code>
          </p>
        </li>
      ))}
    </ul>
  );
}
