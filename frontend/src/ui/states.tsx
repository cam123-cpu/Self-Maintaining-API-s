import type { ReactNode } from "react";
import { Link } from "react-router";
import type { ApiError } from "../api/client.ts";
import type { Resource } from "../api/use-resource.ts";
import { paths } from "../app/paths.ts";
import { Button } from "./Button.tsx";
import { ExternalText } from "./external.tsx";
import "./states.css";

/** `what` completes "Loading ...", such as "runs". Appears after a moment, so a fast answer does not flicker. */
export function Loading({ what }: { readonly what: string }) {
  return (
    <p className="loading" role="status">
      Loading {what}
    </p>
  );
}

interface EmptyProps {
  readonly title: string;
  /** What to do next, or why nothing is here. */
  readonly children?: ReactNode;
}

/** Nothing to show, and nothing is wrong. */
export function Empty({ title, children }: EmptyProps) {
  return (
    <div className="empty">
      <p className="empty-title">{title}</p>
      {children !== undefined && <div className="empty-body">{children}</div>}
    </div>
  );
}

interface ErrorProps {
  /** What failed, such as "The runs could not be loaded". */
  readonly title: string;
  readonly error: Pick<ApiError, "code" | "message">;
  readonly onRetry?: () => void;
}

export function ErrorNotice({ title, error, onRetry }: ErrorProps) {
  // Trying again cannot help here: the release needs a new comparison first.
  const outdated = error.code === "release_outdated";
  return (
    <div className="error" role="alert">
      <p className="error-title">{title}</p>
      <p>
        <ExternalText text={error.message} />
      </p>
      <p className="error-code">
        Code: <code>{error.code}</code>
      </p>
      {outdated && (
        <p>
          <Link to={paths.changes()}>Go to Changes to compare again</Link>
        </p>
      )}
      {onRetry && !outdated && <Button onClick={onRetry}>Try again</Button>}
    </div>
  );
}

interface NoticeProps {
  readonly title: string;
  readonly children: ReactNode;
}

/** Something the reader must know before going on, when nothing has failed. */
export function Notice({ title, children }: NoticeProps) {
  return (
    <div className="notice">
      <p className="notice-title">{title}</p>
      {children}
    </div>
  );
}

interface ResourceProps<T> {
  readonly resource: Resource<T>;
  /** Completes "Loading ..." and "Could not load ...", such as "runs". */
  readonly what: string;
  readonly children: (data: T) => ReactNode;
}

/** Loading, error and ready states of a `useResource`. When a refresh fails, the old data stays below a notice. */
export function ResourceView<T>({ resource, what, children }: ResourceProps<T>) {
  if (resource.status === "loading") return <Loading what={what} />;
  if (resource.status === "error") {
    return <ErrorNotice title={`Could not load ${what}`} error={resource.error} onRetry={resource.reload} />;
  }
  return (
    <>
      {resource.error && (
        <ErrorNotice
          title={`Could not refresh ${what}. What you see may be out of date`}
          error={resource.error}
          onRetry={resource.reload}
        />
      )}
      {children(resource.data)}
    </>
  );
}
