import type { IncomingHttpHeaders } from "node:http";
import type { Connect, Plugin } from "vite";

/**
 * Protects `npm run dev` from other web pages. Vite looks at the file that a request names before it decides
 * whether to serve it. On Windows `//host/share` is a file on another computer, and only looking at it signs
 * in to that computer with the user's account.
 */
export function devGuard(): Plugin {
  const guard: Connect.NextHandleFunction = (request, response, next) => {
    if (!isRefused(request.url ?? "/", request.headers)) return next();
    response.statusCode = 403;
    response.end();
  };
  return {
    name: "sma-dev-guard",
    enforce: "pre",
    configureServer: (server) => void server.middlewares.use(guard),
    configurePreviewServer: (server) => void server.middlewares.use(guard),
  };
}

export function isRefused(url: string, headers: IncomingHttpHeaders): boolean {
  const target = decoded(url);
  if (target === null) return true;
  const path = target.split("?", 1)[0] ?? "";
  // The query counts too: `/__open-in-editor?file=` looks at a file.
  if (/[\\/]{2}/.test(target) || path.includes("\\")) return true;
  // Another site may only link to the start page.
  return headers["sec-fetch-site"] === "cross-site" && !(headers["sec-fetch-mode"] === "navigate" && path === "/");
}

/** Decoded until nothing changes, because we cannot know how often Vite does it. */
function decoded(url: string): string | null {
  let text = url;
  try {
    for (let round = 0; round < 5; round += 1) {
      const next = decodeURIComponent(text);
      if (next === text) return text;
      text = next;
    }
  } catch {
    // Not a valid address.
  }
  return null;
}
