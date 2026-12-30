import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { Reply } from "../../api/mock/api.ts";
import type { ChangeView, ReleaseDetail } from "../../api/types.ts";
import { testApp } from "../../app/test-app.tsx";

const { open, intercept, requests } = testApp();

const RELEASE = "rel_b1f20dbc824d7c7d";
const SDK = "rel_50baac4378ec755a";
const QUOTED = "chg_417a7d773668d782";
const GUESSED = "chg_3f8f293d60e72222";
const NEW_FINGERPRINT = "0".repeat(64);

const posts = () => requests().filter((call) => call.startsWith("POST"));
const press = async (name: string) => fireEvent.click(await screen.findByRole("button", { name }));

function withChange(reply: Reply, id: string, edit: (view: ChangeView) => ChangeView | null): Reply {
  const body = reply.body as ReleaseDetail;
  const changes = body.changes.flatMap((view) => (view.change.id === id ? (edit(view) ?? []) : view));
  return { ...reply, body: { ...body, changes } };
}

const undecided = (view: ChangeView): ChangeView => ({ ...view, approval: null });
const edited = (view: ChangeView): ChangeView => ({
  ...view,
  approval: null,
  change: { ...view.change, fingerprint: NEW_FINGERPRINT, after: "refund_status: string" },
});

/** Someone edits the change between the first load and the decision. */
function editAfterLoad(edit: (view: ChangeView) => ChangeView | null) {
  let refused = false;
  intercept(`GET /releases/${RELEASE}`, (reply) => withChange(reply, GUESSED, refused ? edit : undecided));
  intercept(`POST /changes/${GUESSED}/decision`, () => {
    refused = true;
    return { status: 409, body: { error: { code: "stale_fingerprint", message: "Edited" } } };
  });
}

describe("change detail", () => {
  it("shows before, after, the quote, its source and the fix", async () => {
    open(`/changes/${RELEASE}/${QUOTED}`);
    expect((await screen.findByRole("region", { name: "Before" })).textContent).toBe("source: string");
    expect(screen.getByRole("region", { name: "After" }).textContent).toBe("payment_method: string");
    expect(screen.getByText("Send `payment_method` instead of `source`.")).toBeTruthy();
    expect(screen.getByRole("link", { name: /^Read the source/ }).getAttribute("href")).toBe(
      "https://docs.acmepay.example/changelog/2026-10-01",
    );
    expect(screen.getByText(/^In the request, send/).textContent).toBe(
      "In the request, send payment_method instead of source.",
    );
    expect(screen.queryByText("This is our guess")).toBeNull();
  });

  it.each([
    [SDK, "chg_a4620563c969baac", "Rename Refunds.del to cancel where it is used."],
    [RELEASE, "chg_5ac6a00821b6e1cf", "Read charges.fee from the response instead of fee."],
    [
      RELEASE,
      "chg_48df7f3ba58d8a9e",
      "Set the request header AcmePay-Version to 2026-10-01 where it is now 2026-01-15.",
    ],
  ])("explains the fix of %s %s", async (release, change, sentence) => {
    open(`/changes/${release}/${change}`);
    await screen.findByRole("heading", { name: "The fix we would write" });
    expect([...document.querySelectorAll("p")].map((item) => item.textContent)).toContain(sentence);
  });

  it("does not claim that a person reviewed our own list of changes", async () => {
    intercept(`GET /releases/${RELEASE}`, (reply) =>
      withChange(reply, QUOTED, (view) => ({
        ...view,
        change: {
          ...view.change,
          basis: "reviewed_pack",
          replacement: view.change.replacement && { ...view.change.replacement, basis: "reviewed_pack" },
          evidence: view.change.evidence.map((item) => ({ ...item, source: "pack" })),
        },
      })),
    );
    open(`/changes/${RELEASE}/${QUOTED}`);
    expect(await screen.findByText("From our own list of changes, linked to the provider's page.")).toBeTruthy();
    expect(screen.getAllByText("Our own list of changes").length).toBeGreaterThan(1);
    expect(document.body.textContent).not.toMatch(/reviewed|a person wrote/i);
  });

  it("shows how arguments move", async () => {
    open(`/changes/${SDK}/chg_14f44069458c8f79`);
    expect((await screen.findByRole("region", { name: "New arguments" })).textContent).toBe(
      "(refund, { payment_id: payment })",
    );
  });

  it.each([
    ["chg_2ec8d2832c97d467", /because no replacement is known/],
    ["chg_e64afacab1281c0a", /because of the provider's text alone/],
  ])("offers no approval for %s, which has nothing safe to apply", async (change, reason) => {
    open(`/changes/${RELEASE}/${change}`);
    expect(await screen.findByText(reason)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Approve|Reject/ })).toBeNull();
  });

  it("approves with the fingerprint that was shown, then offers the next change", async () => {
    open(`/changes/${SDK}/chg_a4620563c969baac`);
    await press("Approve");
    expect(await screen.findByText("Approved")).toBeTruthy();
    expect(posts()).toEqual([
      'POST /changes/chg_a4620563c969baac/decision {"decision":"approve","fingerprint":"6328a102d0d03f29a61d894603d04b8976806761c88fcb89133682f6b40984f6","confirm_replacement":false}',
    ]);
    expect(document.activeElement?.textContent).toContain("Approved");
    fireEvent.click(screen.getByRole("link", { name: "Refunds.retrieve changed" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Refunds.retrieve changed" })).toBeTruthy();
    expect(screen.getByText("Waiting")).toBeTruthy();
    expect(screen.queryByRole("navigation", { name: "Next decision" })).toBeNull();
  });

  it("can take an approval back", async () => {
    open(`/changes/${RELEASE}/${QUOTED}`);
    await press("Reject");
    expect(await screen.findByText("Rejected")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
    expect(screen.getByRole("button", { name: "Approve" })).toBeTruthy();
  });

  it("needs a separate confirmation for a replacement that we guessed", async () => {
    intercept(`GET /releases/${RELEASE}`, (reply) =>
      withChange(reply, GUESSED, (view) => (posts().length === 0 ? undecided(view) : view)),
    );
    open(`/changes/${RELEASE}/${GUESSED}`);
    expect(await screen.findByText("This is our guess")).toBeTruthy();
    await press("Approve the guess");
    const dialog = within(screen.getByRole("dialog", { name: "Is our guess right?" }));
    const confirm = dialog.getByRole<HTMLButtonElement>("button", { name: "Approve this replacement" });
    expect(confirm.disabled).toBe(true);
    fireEvent.click(confirm);
    expect(posts()).toEqual([]);

    // Cancelling forgets the tick.
    fireEvent.click(dialog.getByRole("checkbox"));
    fireEvent.click(dialog.getByRole("button", { name: "Cancel" }));
    await press("Approve the guess");
    expect(screen.getByRole<HTMLInputElement>("checkbox").checked).toBe(false);

    fireEvent.click(screen.getByRole("checkbox"));
    await press("Approve this replacement");
    expect(await screen.findByText("Approved")).toBeTruthy();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(posts()).toHaveLength(1);
    expect(posts()[0]).toContain('"confirm_replacement":true');
  });

  it("rejects a guess without that confirmation", async () => {
    open(`/changes/${RELEASE}/${GUESSED}`);
    await press("Reject");
    expect(await screen.findByText("Rejected")).toBeTruthy();
    expect(posts()[0]).toContain('"decision":"reject"');
  });

  it("keeps the dialog open with the reason when saving fails", async () => {
    intercept(`GET /releases/${RELEASE}`, (reply) => withChange(reply, GUESSED, undecided));
    intercept(`POST /changes/${GUESSED}/decision`, () => ({
      status: 500,
      body: { error: { code: "internal_error", message: "Disk full" } },
    }));
    open(`/changes/${RELEASE}/${GUESSED}`);
    await press("Approve the guess");
    fireEvent.click(screen.getByRole("checkbox"));
    await press("Approve this replacement");
    expect(await within(screen.getByRole("dialog")).findByText("Disk full")).toBeTruthy();
    expect(screen.getByText("Waiting")).toBeTruthy();
  });
});

describe("a change that was edited meanwhile", () => {
  it("loads the new version, says what differs and needs a new confirmation", async () => {
    editAfterLoad(edited);
    open(`/changes/${RELEASE}/${GUESSED}`);
    await press("Approve the guess");
    fireEvent.click(screen.getByRole("checkbox"));
    await press("Approve this replacement");

    const notice = await screen.findByText(/The page now shows the current version/);
    expect(notice.textContent).toContain("Different: the text after the change.");
    expect(screen.getByText(/Your decision was not saved/)).toBeTruthy();
    expect(screen.getByRole("region", { name: "After" }).textContent).toBe("refund_status: string");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByText("Waiting")).toBeTruthy();
    expect(document.activeElement?.getAttribute("role")).toBe("alert");
    expect(posts()).toHaveLength(1);

    await press("Approve the guess");
    expect(screen.getByRole<HTMLInputElement>("checkbox").checked).toBe(false);
    fireEvent.click(screen.getByRole("checkbox"));
    await press("Approve this replacement");
    await waitFor(() => expect(posts()).toHaveLength(2));
    expect(posts()[1]).toContain(NEW_FINGERPRINT);
  });

  it("allows no decision on the old version while the new one cannot be loaded", async () => {
    let broken = true;
    editAfterLoad(edited);
    open(`/changes/${RELEASE}/${GUESSED}`);
    await screen.findByText("Waiting");
    intercept(`GET /releases/${RELEASE}`, (reply) =>
      broken
        ? { status: 500, body: { error: { code: "internal_error", message: "Down" } } }
        : withChange(reply, GUESSED, edited),
    );
    await press("Reject");
    expect(await screen.findByText(/so you cannot decide yet/)).toBeTruthy();
    expect(await screen.findByText("Down")).toBeTruthy();
    for (const name of ["Approve the guess", "Reject"]) {
      expect(screen.getByRole<HTMLButtonElement>("button", { name }).disabled).toBe(true);
    }
    broken = false;
    await press("Load the current version");
    expect(await screen.findByText(/The page now shows the current version/)).toBeTruthy();
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Reject" }).disabled).toBe(false);
  });

  it("says so when the change is gone", async () => {
    editAfterLoad(() => null);
    open(`/changes/${RELEASE}/${GUESSED}`);
    await press("Reject");
    expect(await screen.findByText("This change is not in the release")).toBeTruthy();
    expect(screen.getByText(/your decision was not saved/)).toBeTruthy();
  });
});

describe("change detail states", () => {
  it("shows loading, then an error with a retry", async () => {
    open(`/changes/${RELEASE}/${QUOTED}`, "error");
    expect(await screen.findByText("Loading this change")).toBeTruthy();
    expect(await screen.findByText("Could not load this change")).toBeTruthy();
  });

  it("explains an unknown change", async () => {
    open(`/changes/${RELEASE}/chg_missing`);
    expect(await screen.findByText("This change is not in the release")).toBeTruthy();
    expect(screen.queryByText(/your decision was not saved/)).toBeNull();
  });

  it("shows hostile text from a provider as text", async () => {
    intercept(`GET /releases/${RELEASE}`, (reply) =>
      withChange(reply, QUOTED, (view) => ({
        ...view,
        title: "<img src=x>\u202e",
        change: {
          ...view.change,
          replacement: { target: "<b>x</b>", basis: "provider_quote", quote: "q", source_url: "javascript:alert(1)" },
        },
      })),
    );
    open(`/changes/${RELEASE}/${QUOTED}`);
    expect(await screen.findByRole("heading", { level: 1, name: "<img src=x>[U+202E]" })).toBeTruthy();
    expect(document.querySelector("main img, main b, a[href^=javascript]")).toBeNull();
  });
});
