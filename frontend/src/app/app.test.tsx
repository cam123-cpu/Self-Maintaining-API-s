import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { paths } from "./paths.ts";
import { testApp } from "./test-app.tsx";

const { open, requests, use } = testApp();
const STOP = 'POST /kill-switch {"engaged":true}';

describe("routes", () => {
  it.each(Object.entries(paths).map(([name, path]) => [name, path("rel_or_run", "chg")] as const))(
    "%s opens a screen with one heading and a tab title",
    async (_name, address) => {
      open(address);
      const heading = await screen.findByRole("heading", { level: 1 });
      expect(heading.textContent).not.toBe("Page not found");
      expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
      await waitFor(() => expect(document.title).toBe(`${heading.textContent} - sma`));
    },
  );

  it("has a page for an unknown address, with the navigation still there", async () => {
    open("/nowhere");
    expect(await screen.findByRole("heading", { name: "Page not found" })).toBeTruthy();
    expect(screen.getByRole("navigation", { name: "Main" })).toBeTruthy();
  });

  it("moves focus to the content and marks the current screen", async () => {
    open("/nowhere");
    fireEvent.click(await screen.findByRole("link", { name: "Benchmark" }));
    await screen.findByRole("heading", { name: "Benchmark" });
    expect(document.activeElement).toBe(screen.getByRole("main"));
    expect(screen.getByRole("link", { name: "Benchmark" }).getAttribute("aria-current")).toBe("page");
  });
});

describe("status bar", () => {
  it("says what is on, and links to the active run", async () => {
    open("/nowhere");
    const list = within(await screen.findByRole("list", { name: "What is on" }));
    expect(list.getByText("Dry run, nothing is sent")).toBeTruthy();
    expect(list.getByRole("link", { name: "Run in progress" }).getAttribute("href")).toBe("/runs/run_g7running");
  });

  it("says when there is no key and no network", async () => {
    open("/nowhere", "empty");
    expect(await screen.findByText("No AI fixes")).toBeTruthy();
    expect(screen.getByText("Tests do not run")).toBeTruthy();
    expect(screen.getByText(/^Offline, using files fetched on 28 Dec 2026/)).toBeTruthy();
  });

  it("shows a failed status with a way to retry, and no guess about what is on", async () => {
    open("/nowhere", "error");
    expect(await screen.findByText("Server status unavailable")).toBeTruthy();
    expect(screen.queryByText("Dry run, nothing is sent")).toBeNull();
    expect(screen.getByRole("button", { name: "Stop everything" })).toBeTruthy();
    use("default");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Dry run, nothing is sent")).toBeTruthy();
  });

  it("stops everything only after a confirmation, and can allow runs again", async () => {
    open("/nowhere");
    fireEvent.click(await screen.findByRole("button", { name: "Stop everything" }));
    expect(requests()).not.toContain(STOP);
    const dialog = within(screen.getByRole("dialog", { name: "Stop everything?" }));
    fireEvent.click(dialog.getByRole("button", { name: "Stop everything" }));
    expect(await screen.findByText("Everything is stopped")).toBeTruthy();
    expect(requests()).toContain(STOP);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("button", { name: "Allow runs again" })).toBeTruthy();
  });
});
