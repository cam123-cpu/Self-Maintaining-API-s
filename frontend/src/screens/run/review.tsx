import type { ReviewResult, SiteView } from "../../api/types.ts";
import { Badge, CheckBadge, count, ExternalText, Section } from "../../ui/index.ts";
import { OBJECTION_TEXT } from "./words.ts";

interface Props {
  readonly review: ReviewResult;
  readonly sites: readonly SiteView[];
}

/** The second model's opinion. It can object, but its silence proves nothing. */
export function Review({ review, sites }: Props) {
  return (
    <Section title="Second opinion on AI edits">
      {review.status === "not_run" && (
        <p>
          <CheckBadge status="not_run" />{" "}
          {review.not_run_reason !== null && <ExternalText text={review.not_run_reason} />}
        </p>
      )}
      {review.status === "no_objection" && (
        <p>
          <Badge tone="neutral" shape="dash">
            No objection
          </Badge>{" "}
          This does not raise the label.
        </p>
      )}
      {review.status === "objections" && (
        <>
          <p>
            <Badge tone="bad" shape="alert">
              {count(review.objections.length, "objection")}
            </Badge>
          </p>
          <ul className="run-sites">
            {review.objections.map((objection, index) => {
              const site = sites.find((view) => view.site.id === objection.site_id)?.site;
              return (
                <li key={index}>
                  {site && (
                    <code className="run-site-place">
                      <ExternalText text={site.path} />:{site.line}
                    </code>
                  )}
                  <p>
                    {OBJECTION_TEXT[objection.code]}: <ExternalText text={objection.detail} />
                  </p>
                </li>
              );
            })}
          </ul>
        </>
      )}
    </Section>
  );
}
