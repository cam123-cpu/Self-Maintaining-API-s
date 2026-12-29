import type { IncomingMessage, ServerResponse } from "node:http";
import type { Plugin } from "vite";
import { MockApi, SCENARIOS, type Scenario } from "./api.ts";

const COOKIE = "sma-mock";

/**
 * Answers /api from fixtures/samples, for `npm run dev:mock` and Playwright. It is part of the dev server
 * only, so no mock code can reach a production build.
 *
 * Open /__mock/<scenario> to choose a scenario and start with fresh state. A cookie names the state, so each
 * Playwright browser context has its own.
 */
export function mockApi(): Plugin {
  const sessions = new Map<string, MockApi>([["default", new MockApi("default")]]);
  let count = 0;

  function start(scenario: Scenario): string {
    count += 1;
    const session = `${scenario}-${count}`;
    sessions.set(session, new MockApi(scenario));
    return session;
  }

  return {
    name: "sma-mock-api",
    configureServer(server) {
      server.middlewares.use("/__mock/", (request, response) => {
        const scenario = SCENARIOS.find((name) => `/${name}` === request.url);
        if (!scenario) {
          response.statusCode = 404;
          response.end(`Unknown scenario. Choose one of: ${SCENARIOS.join(", ")}`);
          return;
        }
        response.statusCode = 302;
        response.setHeader("Set-Cookie", `${COOKIE}=${start(scenario)}; Path=/; SameSite=Strict`);
        response.setHeader("Location", "/");
        response.end();
      });
      server.middlewares.use("/api/", (request, response) => {
        const session = request.headers.cookie?.match(/(?:^|;\s*)sma-mock=([\w-]+)/)?.[1] ?? "default";
        const mock = sessions.get(session) ?? sessions.get("default");
        if (!mock) return;
        answer(mock, request, response).catch(() => {
          response.statusCode = 400;
          response.end();
        });
      });
    },
  };
}

async function answer(mock: MockApi, request: IncomingMessage, response: ServerResponse): Promise<void> {
  const chunks: Buffer[] = [];
  for await (const chunk of request) chunks.push(chunk as Buffer);
  const text = Buffer.concat(chunks).toString("utf8");
  const path = (request.url ?? "/").split("?")[0] ?? "/";
  const reply = mock.handle(
    request.method ?? "GET",
    path,
    request.headers["x-sma-client"] !== undefined,
    text ? JSON.parse(text) : null,
  );
  response.statusCode = reply.status;
  response.setHeader("Content-Type", "application/json");
  response.end(JSON.stringify(reply.body));
}
