import { render } from "@testing-library/react";
import { createMemoryRouter } from "react-router";
import { RouterProvider } from "react-router/dom";
import { beforeEach, vi } from "vitest";
import { MockApi, type Reply, type Scenario } from "../api/mock/api.ts";
import { routes } from "./router.tsx";

/** Receives the mock's reply and may change it, or wait before giving it. */
type Intercept = (reply: Reply) => Reply | Promise<Reply>;

/** The whole app against the mock API. Call it once at the top of a test file. */
export function testApp() {
  let mock = new MockApi("default");
  let requests: string[] = [];
  let intercepts = new Map<string, Intercept>();

  beforeEach(() => {
    requests = [];
    intercepts = new Map();
    window.scrollTo = () => undefined;
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
      const path = url.replace(/^\/api/, "");
      const call = `${init.method} ${path}`;
      requests.push(typeof init.body === "string" ? `${call} ${init.body}` : call);
      const hasHeader = new Headers(init.headers).has("X-SMA-Client");
      const body = typeof init.body === "string" ? JSON.parse(init.body) : null;
      const answer = mock.handle(init.method ?? "GET", path, hasHeader, body);
      const reply = await (intercepts.get(call)?.(answer) ?? answer);
      return new Response(JSON.stringify(reply.body), { status: reply.status });
    });
  });

  return {
    open(address: string, scenario: Scenario = "default") {
      mock = new MockApi(scenario);
      return render(<RouterProvider router={createMemoryRouter(routes, { initialEntries: [address] })} />);
    },
    /** Swap the server behind an open page. */
    use(scenario: Scenario) {
      mock = new MockApi(scenario);
    },
    /** `call` is method and path, such as "GET /repos". The mock still handles the call first. */
    intercept(call: string, change: Intercept) {
      intercepts.set(call, change);
    },
    /** Each call so far: method, path, and the JSON body of a write. */
    requests: () => requests,
  };
}
