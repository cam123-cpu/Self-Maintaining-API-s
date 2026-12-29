import type { ComponentType } from "react";
import type { RouteObject } from "react-router";
import { Loading } from "../ui/index.ts";
import { Layout } from "./Layout.tsx";
import { NotFound, RouteError } from "./RouteError.tsx";

const screen = (load: () => Promise<{ default: ComponentType }>) => async () => ({
  Component: (await load()).default,
});

const changes = screen(() => import("../screens/changes/index.tsx"));

export const routes: RouteObject[] = [
  {
    path: "/",
    Component: Layout,
    HydrateFallback: () => <Loading what="the dashboard" />,
    children: [
      {
        // Inside the layout, so the navigation still works when a screen fails.
        ErrorBoundary: RouteError,
        children: [
          { index: true, lazy: screen(() => import("../screens/overview/index.tsx")) },
          { path: "changes", lazy: changes },
          { path: "changes/:releaseId", lazy: changes },
          { path: "changes/:releaseId/:changeId", lazy: screen(() => import("../screens/changes/detail.tsx")) },
          { path: "repos", lazy: screen(() => import("../screens/repos/index.tsx")) },
          { path: "runs/:runId", lazy: screen(() => import("../screens/run/index.tsx")) },
          {
            path: "runs/:runId/pull-request",
            lazy: screen(() => import("../screens/pull-request/index.tsx")),
          },
          { path: "benchmark", lazy: screen(() => import("../screens/benchmark/index.tsx")) },
          { path: "*", Component: NotFound },
        ],
      },
    ],
  },
];
