import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/client.ts";
import { loadSample } from "../api/samples.ts";
import { CHECK_STATUSES, type RunDetail, VERIFICATION_LABELS } from "../api/types.ts";
import {
  Button,
  CheckBadge,
  CodeBlock,
  ConfirmDialog,
  count,
  Diff,
  ExternalLink,
  ExternalText,
  formatCost,
  formatDuration,
  LabelBadge,
  ResourceView,
  Table,
  Timeline,
} from "./index.ts";

const RLO = "\u202e";

describe("badges", () => {
  it("shows a check that did not run in grey, with its own words", () => {
    const { container } = render(<CheckBadge status="not_run" />);
    expect(container.textContent).toBe("Not run");
    expect(container.querySelector(".badge-neutral")).not.toBeNull();
  });

  it("gives each status its own word and shape, so colour is never needed", () => {
    for (const badges of [
      CHECK_STATUSES.map((status) => <CheckBadge key={status} status={status} />),
      VERIFICATION_LABELS.map((label) => <LabelBadge key={label} label={label} />),
    ]) {
      const { container, unmount } = render(<>{badges}</>);
      const found = [...container.querySelectorAll(".badge")];
      expect(new Set(found.map((badge) => badge.textContent)).size).toBe(badges.length);
      expect(new Set(found.map((badge) => badge.querySelector("svg")?.dataset["shape"])).size).toBe(badges.length);
      unmount();
    }
  });
});

describe("external text and links", () => {
  it("keeps markup inert and spells out hidden characters", () => {
    const attack = `<img src=x onerror=alert(1)>${RLO}evil\u200b`;
    const { container } = render(<ExternalText text={attack} />);
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).toBe("<img src=x onerror=alert(1)>[U+202E]evil[U+200B]");
  });

  it("does the same in code and diffs", () => {
    const patch = `--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b${RLO}<script>\n`;
    render(
      <>
        <CodeBlock code={`x${RLO}`} label="Before" />
        <Diff patch={patch} />
      </>,
    );
    expect(screen.getByRole("region", { name: "Before" }).textContent).toBe("x[U+202E]");
    expect(screen.getByText("b[U+202E]<script>")).toBeTruthy();
  });

  it("opens https links safely and shows the host", () => {
    const { container } = render(<ExternalLink url="https://docs.acmepay.example/x">Source</ExternalLink>);
    const link = screen.getByRole("link", { name: /^Source ?\(opens a new tab\)$/ });
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(container.textContent).toContain("docs.acmepay.example");
  });

  it.each(["javascript:alert(1)", "http://docs.example/", "https://github.com@evil.example/", "/runs", ""])(
    "does not link to %j",
    (url) => {
      render(<ExternalLink url={url}>Source</ExternalLink>);
      expect(screen.queryByRole("link")).toBeNull();
    },
  );
});

describe("Diff", () => {
  it("names added and removed lines in words", () => {
    render(<Diff patch={"--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-old\n+new\n"} />);
    expect(screen.getByRole("row", { name: "1 Removed old" })).toBeTruthy();
    expect(screen.getByRole("row", { name: "1 Added new" })).toBeTruthy();
    expect(screen.getByText("Changed: 1 line added, 1 removed")).toBeTruthy();
  });

  it("shows a patch it cannot read as plain text", () => {
    render(<Diff patch="Binary files differ" />);
    expect(screen.getByRole("region", { name: "Patch" }).textContent).toBe("Binary files differ");
  });
});

describe("Table", () => {
  it("has a caption, column headers and row headers", () => {
    render(
      <Table
        caption="Runs"
        columns={[
          { header: "Repository", cell: (row: { name: string; sites: number }) => row.name },
          { header: "Sites", cell: (row) => row.sites, numeric: true },
        ]}
        rows={[{ name: "shop", sites: 3 }]}
        rowKey={(row) => row.name}
      />,
    );
    const table = within(screen.getByRole("table", { name: "Runs" }));
    expect(table.getByRole("columnheader", { name: "Sites" })).toBeTruthy();
    expect(table.getByRole("rowheader", { name: "shop" })).toBeTruthy();
    expect(table.getByRole("cell", { name: "3" })).toBeTruthy();
  });
});

describe("Timeline", () => {
  it("shows every stage in order, with the reason for a failure", () => {
    render(<Timeline stages={loadSample<RunDetail>("run_detail.tool_error").stages} />);
    const items = screen.getAllByRole("listitem").map((item) => item.textContent ?? "");
    expect(items).toHaveLength(7);
    expect(items[1]).toMatch(/^Find affected codeFailed6\.0 s.*stopped twice$/);
    expect(items[2]).toMatch(/Waiting$/);
  });

  it("marks the stage that is running", () => {
    render(<Timeline stages={loadSample<RunDetail>("run_detail.running").stages} />);
    const current = screen.getAllByRole("listitem").filter((item) => item.getAttribute("aria-current") === "step");
    expect(current.map((item) => item.textContent)).toEqual(["Decide what is safe to fixRunning"]);
  });
});

describe("ResourceView", () => {
  const reload = vi.fn();
  const error = new ApiError("unreachable", "No answer", null);

  it("shows loading, then an error with a way to retry", () => {
    const view = render(
      <ResourceView resource={{ status: "loading", data: null, error: null, reload }} what="runs">
        {() => "content"}
      </ResourceView>,
    );
    expect(screen.getByRole("status").textContent).toBe("Loading runs");
    view.rerender(
      <ResourceView resource={{ status: "error", data: null, error, reload }} what="runs">
        {() => "content"}
      </ResourceView>,
    );
    expect(screen.getByRole("alert").textContent).toContain("Could not load runs");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(reload).toHaveBeenCalledOnce();
  });

  it("keeps old data under a notice when a refresh failed", () => {
    render(
      <ResourceView resource={{ status: "ready", data: "old runs", error, reload }} what="runs">
        {(data) => <p>{data}</p>}
      </ResourceView>,
    );
    expect(screen.getByRole("alert").textContent).toContain("may be out of date");
    expect(screen.getByText("old runs")).toBeTruthy();
  });
});

describe("Button and ConfirmDialog", () => {
  it("ignores clicks while busy", () => {
    const onClick = vi.fn();
    render(
      <Button busy onClick={onClick}>
        Start
      </Button>,
    );
    fireEvent.click(screen.getByRole("button"));
    expect(onClick).not.toHaveBeenCalled();
  });

  function dialog(props: Partial<Parameters<typeof ConfirmDialog>[0]> = {}) {
    const calls = { onConfirm: vi.fn(), onCancel: vi.fn() };
    render(
      <ConfirmDialog open title="Stop everything?" confirmLabel="Stop" {...calls} {...props}>
        <p>Active runs stop.</p>
      </ConfirmDialog>,
    );
    return calls;
  }

  it("does nothing until the reader confirms or cancels", () => {
    const calls = dialog();
    expect(screen.getByRole("dialog", { name: "Stop everything?" })).toBeTruthy();
    expect(calls.onConfirm).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(calls.onConfirm).toHaveBeenCalledOnce();
    fireEvent(screen.getByRole("dialog"), new Event("cancel", { cancelable: true }));
    expect(calls.onCancel).toHaveBeenCalledOnce();
  });

  it("cannot be confirmed while a condition is open", () => {
    const blocked = dialog({ confirmDisabled: true });
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(blocked.onConfirm).not.toHaveBeenCalled();
  });

  it("shows a failure, and cannot be cancelled while pending", () => {
    const calls = dialog({ pending: true, error: new ApiError("run_active", "Already running", 409) });
    expect(screen.getByRole("alert").textContent).toContain("Already running");
    fireEvent(screen.getByRole("dialog"), new Event("cancel", { cancelable: true }));
    expect(calls.onCancel).not.toHaveBeenCalled();
  });

  it("cancels when the browser closes it, but not on a late event after it was opened again", () => {
    const calls = dialog();
    const shown = screen.getByRole<HTMLDialogElement>("dialog");
    fireEvent(shown, new Event("close"));
    expect(calls.onCancel).not.toHaveBeenCalled();
    shown.close();
    expect(calls.onCancel).toHaveBeenCalledOnce();
  });

  it("shows nothing while closed", () => {
    dialog({ open: false });
    expect(screen.queryByText("Active runs stop.")).toBeNull();
  });
});

describe("format", () => {
  it("never shows a real cost as zero", () => {
    expect([0, 1, 17_800, 1_250_000].map(formatCost)).toEqual(["$0.00", "under $0.0001", "$0.0178", "$1.25"]);
  });

  it("formats durations and counts", () => {
    expect([840, 1840, 59_990, 119_600].map(formatDuration)).toEqual(["840 ms", "1.8 s", "60.0 s", "2 min 0 s"]);
    expect([count(1, "site"), count(0, "site"), count(2, "repository", "repositories")]).toEqual([
      "1 site",
      "0 sites",
      "2 repositories",
    ]);
  });
});

describe("a day that a provider named", () => {
  it("is the same day in every time zone", async () => {
    const zone = process.env["TZ"];
    process.env["TZ"] = "America/Los_Angeles";
    vi.resetModules();
    try {
      const { formatDay } = await import("./format.ts");
      expect(formatDay("2026-10-01T00:00:00Z")).toBe("1 Oct 2026");
    } finally {
      process.env["TZ"] = zone;
    }
  });
});
