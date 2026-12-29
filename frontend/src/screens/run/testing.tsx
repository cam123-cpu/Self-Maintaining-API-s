import { render } from "@testing-library/react";
import { createMemoryRouter } from "react-router";
import { RouterProvider } from "react-router/dom";
import { vi } from "vitest";
import { MockApi, type Reply, type Scenario } from "../../api/mock/api.ts";
import { routes } from "../../app/router.tsx";

interface Options {
  readonly scenario?: Scenario;
  /** Replies by "METHOD /path", in place of the mock server's own. A function runs on each request. */
  readonly replies?: Readonly<Record<string, unknown>>;
}

/** Tests only: open an address of the app against the mock server. Returns the list of requests made. */
export function openScreen(address: string, { scenario = "default", replies = {} }: Options = {}): string[] {
  const mock = new MockApi(scenario);
  const requests: string[] = [];
  window.scrollTo = () => undefined;
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const path = url.replace(/^\/api/, "");
    const request = `${init.method} ${path}`;
    requests.push(request);
    const body = typeof init.body === "string" ? JSON.parse(init.body) : null;
    const given = replies[request];
    const reply: Reply =
      typeof given === "function"
        ? given()
        : given === undefined
          ? mock.handle(init.method ?? "GET", path, new Headers(init.headers).has("X-SMA-Client"), body)
          : { status: 200, body: given };
    return new Response(JSON.stringify(reply.body), { status: reply.status });
  });
  render(<RouterProvider router={createMemoryRouter(routes, { initialEntries: [address] })} />);
  return requests;
}
