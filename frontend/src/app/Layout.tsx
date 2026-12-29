import { useEffect, useRef } from "react";
import { Link, NavLink, Outlet, ScrollRestoration, useLocation } from "react-router";
import { paths } from "./paths.ts";
import { StatusBar } from "./StatusBar.tsx";
import { StatusProvider } from "./status.tsx";
import "./Layout.css";

const NAVIGATION = [
  { to: paths.overview(), name: "Overview" },
  { to: paths.changes(), name: "Changes" },
  { to: paths.repos(), name: "Repositories" },
  { to: paths.benchmark(), name: "Benchmark" },
];

export function Layout() {
  const main = useRef<HTMLElement>(null);
  const { pathname } = useLocation();
  const shown = useRef(pathname);

  // A new screen does not move focus by itself, so keyboard and screen reader users would stay in the menu.
  useEffect(() => {
    if (shown.current === pathname) return;
    shown.current = pathname;
    main.current?.focus({ preventScroll: true });
  }, [pathname]);

  return (
    <StatusProvider>
      <a className="skip-link" href="#main">
        Skip to the content
      </a>
      <header className="masthead">
        <div className="masthead-row">
          <Link className="wordmark" to={paths.overview()} aria-label="sma, go to the overview">
            sma
          </Link>
          <nav aria-label="Main">
            <ul>
              {NAVIGATION.map((item) => (
                <li key={item.to}>
                  <NavLink to={item.to} end={item.to === "/"}>
                    {item.name}
                  </NavLink>
                </li>
              ))}
            </ul>
          </nav>
        </div>
        <StatusBar />
      </header>
      <main id="main" ref={main} tabIndex={-1}>
        <Outlet />
      </main>
      <ScrollRestoration />
    </StatusProvider>
  );
}
