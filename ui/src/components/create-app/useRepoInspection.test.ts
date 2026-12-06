import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type RepoInspectIn } from "@/lib/api";
import { INSPECT_DELAY_MS, useRepoInspection } from "./useRepoInspection";

const inspectRepo = vi.fn();
vi.mock("@/lib/api", async (orig) => ({
  ...(await orig<typeof import("@/lib/api")>()),
  inspectRepo: (...a: unknown[]) => inspectRepo(...a),
}));

const ok = { reachable: true, needs_credential: false, detected_type: "streamlit" };
const req = (repo_url: string): RepoInspectIn => ({ repo_url });

beforeEach(() => {
  vi.useFakeTimers();
  inspectRepo.mockReset().mockResolvedValue(ok);
});
afterEach(() => vi.useRealTimers());

const flush = () => act(async () => {});

describe("useRepoInspection", () => {
  it("checks nothing without a request", async () => {
    const { result } = renderHook(() => useRepoInspection(null));
    await act(async () => vi.advanceTimersByTime(5000));
    expect(result.current).toEqual({ status: "idle" });
    expect(inspectRepo).not.toHaveBeenCalled();
  });

  it("waits for the typing to pause, then checks once", async () => {
    const { result, rerender } = renderHook(({ r }) => useRepoInspection(r), {
      initialProps: { r: req("https://github.com/a/f") },
    });
    await act(async () => vi.advanceTimersByTime(INSPECT_DELAY_MS - 100));
    rerender({ r: req("https://github.com/a/fo") });
    await act(async () => vi.advanceTimersByTime(INSPECT_DELAY_MS - 100));
    expect(inspectRepo).not.toHaveBeenCalled();
    expect(result.current.status).toBe("idle");
    await act(async () => vi.advanceTimersByTime(100));
    expect(inspectRepo).toHaveBeenCalledTimes(1);
    expect(inspectRepo.mock.calls[0][0]).toEqual(req("https://github.com/a/fo"));
    await flush();
    expect(result.current).toEqual({ status: "done", result: ok });
  });

  it("checks at once with no delay, and not again when the delay changes", async () => {
    let answer: (v: unknown) => void = () => {};
    inspectRepo.mockImplementationOnce(() => new Promise((r) => (answer = r)));
    const { result, rerender } = renderHook(({ d }) => useRepoInspection(req("https://h/a/b"), d), {
      initialProps: { d: 0 },
    });
    await act(async () => vi.advanceTimersByTime(0));
    expect(result.current.status).toBe("checking");
    rerender({ d: INSPECT_DELAY_MS });
    await act(async () => answer(ok));
    await act(async () => vi.advanceTimersByTime(5000));
    expect(inspectRepo).toHaveBeenCalledTimes(1);
    expect(result.current.status).toBe("done");
  });

  it("cancels a stale check and ignores its answer", async () => {
    let resolveFirst: (v: unknown) => void = () => {};
    inspectRepo.mockImplementationOnce(() => new Promise((r) => (resolveFirst = r)));
    const { result, rerender } = renderHook(({ r }) => useRepoInspection(r, 0), {
      initialProps: { r: req("https://h/a/one") },
    });
    await act(async () => vi.advanceTimersByTime(0));
    const signal: AbortSignal = inspectRepo.mock.calls[0][1];
    rerender({ r: req("https://h/a/two") });
    expect(signal.aborted).toBe(true);
    await act(async () => vi.advanceTimersByTime(0));
    await flush();
    await act(async () => resolveFirst({ ...ok, detected_type: "static" }));
    expect(result.current).toEqual({ status: "done", result: ok });
  });

  it("says a rate limit or an outage quietly", async () => {
    inspectRepo.mockRejectedValueOnce(new ApiError(429, "too many"));
    const { result, rerender } = renderHook(({ r }) => useRepoInspection(r, 0), {
      initialProps: { r: req("https://h/a/one") },
    });
    await act(async () => vi.advanceTimersByTime(0));
    await flush();
    expect(result.current).toEqual({
      status: "unavailable",
      detail: "Couldn't check the repository right now.",
    });

    inspectRepo.mockRejectedValueOnce(new ApiError(422, "git credential 'x': not for this host"));
    rerender({ r: req("https://h/a/two") });
    await act(async () => vi.advanceTimersByTime(0));
    await flush();
    expect(result.current).toEqual({ status: "unavailable", detail: "git credential 'x': not for this host" });

    inspectRepo.mockRejectedValueOnce(new ApiError(403, "viewer"));
    rerender({ r: req("https://h/a/three") });
    await act(async () => vi.advanceTimersByTime(0));
    await flush();
    expect(result.current).toEqual({ status: "unavailable", detail: "" });
  });

  it("cancels what's in flight on unmount", async () => {
    inspectRepo.mockImplementationOnce(() => new Promise(() => {}));
    const { unmount } = renderHook(() => useRepoInspection(req("https://h/a/b"), 0));
    await act(async () => vi.advanceTimersByTime(0));
    const signal: AbortSignal = inspectRepo.mock.calls[0][1];
    unmount();
    expect(signal.aborted).toBe(true);
  });
});
