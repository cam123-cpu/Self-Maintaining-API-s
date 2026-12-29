import { ExternalText } from "../../ui/index.ts";
import type { Versions } from "./words.ts";
import "./ReleaseName.css";

/** A date used as a version has hyphens, where a browser would break the line. Break between the parts first. */
export function ReleaseName({ release }: { readonly release: Versions }) {
  return (
    <>
      <span className="release-part">
        <ExternalText text={release.package} />
      </span>{" "}
      <span className="release-part">
        <ExternalText text={release.from_version} />
      </span>{" "}
      to{" "}
      <span className="release-part">
        <ExternalText text={release.to_version} />
      </span>
    </>
  );
}
