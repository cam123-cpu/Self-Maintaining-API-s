import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./client.ts";
import { useAction } from "./use-action.ts";
import { POLL_INTERVAL_MS, useResource } from "./use-resource.ts";

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

const settle = () => act(() => vi.advanceTimersByTimeAsync(0));
const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

describe("useResource", () => {
  it("loads once and does not poll without a reason", async () => {
    const load = vi.fn(async () => "done");
    const { result } = renderHook(() => useResource("a", load));
    expect(result.current.status).toBe("loading");
    await settle();
    expect(result.current).toMatchObject({ status: "ready", data: "done", error: null });
    await wait(10 * POLL_INTERVAL_MS);
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("polls each second while the run is active, then stops", async () => {
    const states = ["queued", "running", "finished"];
    const load = vi.fn(async () => states[load.mock.calls.length - 1] ?? "too many");
    const { result } = renderHook(() => useResource("a", load, (state) => state !== "finished"));
    await settle();
    await wait(POLL_INTERVAL_MS - 1);
    expect(load).toHaveBeenCalledTimes(1);
    await wait(1);
    expect(result.current.data).toBe("running");
    await wait(10 * POLL_INTERVAL_MS);
    expect(result.current.data).toBe("finished");
    expect(load).toHaveBeenCalledTimes(3);
  });

  it("stops the timer and the request on unmount", async () => {
    const signals: AbortSignal[] = [];
    const load = vi.fn(async (signal: AbortSignal) => {
      signals.push(signal);
      return "running";
    });
    const { unmount } = renderHook(() => useResource("a", load, () => true));
    await settle();
    unmount();
    expect(signals[0]?.aborted).toBe(true);
    await wait(10 * POLL_INTERVAL_MS);
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("keeps the data and keeps polling when one poll fails", async () => {
    const load = vi.fn(async () => {
      if (load.mock.calls.length === 2) throw new ApiError("unreachable", "No answer", null);
      return `answer ${load.mock.calls.length}`;
    });
    const { result } = renderHook(() => useResource("a", load, () => true));
    await settle();
    await wait(POLL_INTERVAL_MS);
    expect(result.current).toMatchObject({ status: "ready", data: "answer 1", error: { code: "unreachable" } });
    await wait(POLL_INTERVAL_MS);
    expect(result.current).toMatchObject({ status: "ready", data: "answer 3", error: null });
  });

  it("shows a failed first load, and reload tries again", async () => {
    const load = vi.fn(async () => {
      if (load.mock.calls.length === 1) throw new ApiError("not_found", "No such run", 404);
      return "found";
    });
    const { result } = renderHook(() => useResource("a", load, () => true));
    await settle();
    expect(result.current).toMatchObject({ status: "error", data: null, error: { code: "not_found" } });
    await wait(10 * POLL_INTERVAL_MS);
    expect(load).toHaveBeenCalledTimes(1);
    act(() => result.current.reload());
    await settle();
    expect(result.current).toMatchObject({ status: "ready", data: "found" });
  });

  it("never shows the data of another key, even if the old answer comes late", async () => {
    let answerOld: (value: string) => void = () => undefined;
    const load = (key: string) =>
      key === "old" ? new Promise<string>((resolve) => (answerOld = resolve)) : Promise.resolve("new data");
    const { result, rerender } = renderHook(({ id }) => useResource(id, () => load(id)), {
      initialProps: { id: "old" },
    });
    await settle();
    rerender({ id: "new" });
    expect(result.current.status).toBe("loading");
    await settle();
    answerOld("old data");
    await settle();
    expect(result.current.data).toBe("new data");
  });
});

describe("useAction", () => {
  it("ignores a second call while the first is pending", async () => {
    let finish: () => void = () => undefined;
    const perform = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)));
    const { result } = renderHook(() => useAction(perform));
    let first: Promise<boolean> | undefined;
    let second: Promise<boolean> | undefined;
    act(() => {
      first = result.current.run();
      second = result.current.run();
    });
    expect(result.current.pending).toBe(true);
    finish();
    await settle();
    expect(perform).toHaveBeenCalledTimes(1);
    expect(await first).toBe(true);
    expect(await second).toBe(false);
    expect(result.current.pending).toBe(false);
  });

  it("reports a failure as state and can run again", async () => {
    const perform = vi.fn(async (ok: boolean) => {
      if (!ok) throw new ApiError("run_active", "Already running", 409);
    });
    const { result } = renderHook(() => useAction(perform));
    await act(async () => expect(await result.current.run(false)).toBe(false));
    expect(result.current.error?.code).toBe("run_active");
    await act(async () => expect(await result.current.run(true)).toBe(true));
    expect(result.current.error).toBeNull();
  });
});
