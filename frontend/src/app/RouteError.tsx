import { Link, useRouteError } from "react-router";
import { ErrorNotice, Page } from "../ui/index.ts";
import { paths } from "./paths.ts";

export function NotFound() {
  return (
    <Page title="Page not found" intro="There is no page at this address.">
      <p>
        <Link to={paths.overview()}>Go to the overview</Link>
      </p>
    </Page>
  );
}

/** A screen that crashed or could not be loaded. */
export function RouteError() {
  const error = useRouteError();
  return (
    <Page title="This page failed">
      <ErrorNotice
        title="The page stopped because of an error in the dashboard"
        error={{ code: "page_failed", message: error instanceof Error ? error.message : String(error) }}
        onRetry={() => window.location.reload()}
      />
    </Page>
  );
}
