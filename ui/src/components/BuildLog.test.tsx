import { afterEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import BuildLog, { LINE_LIMIT, chunkLines } from "./BuildLog";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const FAILED = [
  "--- fetch ---",
  "[fetch] cloning https://github.com/acme/forecast.git (branch main)",
  "[fetch] at commit 9c41e07d2b1f0a6c",
  "--- detect ---",
  "[detect] using ./requirements.txt",
  "--- buildkit ---",
  "#7 [4/5] RUN uv pip install --system -r /tmp/deps/requirements.txt",
  "#7 0.198 Resolved 41 packages in 160ms",
  "#7 0.231   × No solution found when resolving dependencies:",
  "#7 ERROR: process \"/bin/sh -c uv pip install\" did not complete successfully: exit code: 1",
].join("\n");

const header = (name: RegExp) => screen.getByRole("button", { name });

function renderLog(props: Partial<Parameters<typeof BuildLog>[0]> = {}) {
  return render(
    <BuildLog text={FAILED} phase="failed" title="Build 9c41e07 log" fileName="b.log" {...props} />,
  );
}

describe("BuildLog", () => {
  it("opens the failed stage, with its error lines highlighted", () => {
    renderLog({ deploy: { status: "skipped", summary: "skipped · the previous build keeps serving" } });
    const build = header(/failed: Build/);
    expect(build).toHaveAttribute("aria-expanded", "true");
    expect(build).toHaveTextContent("step 4/5 · RUN uv pip install --system -r /tmp/deps/requirements.txt exited with 1");
    expect(header(/done: Fetch/)).toHaveAttribute("aria-expanded", "false");
    expect(header(/done: Fetch/)).toHaveTextContent("cloned acme/forecast @ 9c41e07");
    expect(header(/done: Detect/)).toHaveTextContent("requirements.txt");

    const region = screen.getByRole("region", { name: "Build log" });
    expect(build).toHaveAttribute("aria-controls", region.id);
    const blocks = [...region.querySelectorAll(":scope > div")];
    expect(blocks.map((b) => [b.hasAttribute("data-error"), b.textContent])).toEqual([
      [false, "#7 [4/5] RUN uv pip install --system -r /tmp/deps/requirements.txt\n#7 0.198 Resolved 41 packages in 160ms"],
      [
        true,
        "#7 0.231   × No solution found when resolving dependencies:\n" +
          "#7 ERROR: process \"/bin/sh -c uv pip install\" did not complete successfully: exit code: 1",
      ],
    ]);

    const deploy = screen.getByTestId("stage-deploy");
    expect(deploy).toHaveTextContent("skipped: Deploy");
    expect(deploy).toHaveTextContent("skipped · the previous build keeps serving");
    expect(within(deploy).queryByRole("button")).toBeNull();
  });

  it("toggles sections with their buttons", () => {
    renderLog();
    fireEvent.click(header(/Fetch/));
    expect(header(/Fetch/)).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("region", { name: "Fetch log" })).toHaveTextContent("[fetch] at commit 9c41e07d2b1f0a6c");
    fireEvent.click(header(/Build/));
    expect(header(/Build/)).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("region", { name: "Build log" })).toBeNull();
  });

  it("follows a running build's stage as it moves on", () => {
    const running = FAILED.split("\n").slice(0, 5).join("\n") + "\n--- buildkit --- [unavailable: Bad Request]";
    const { rerender } = renderLog({ text: running, phase: "running" });
    expect(header(/running: Detect/)).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByTestId("stage-buildkit")).toHaveAttribute("data-status", "pending");
    expect(screen.getByTestId("stage-buildkit")).toHaveTextContent("waiting");
    // a pending stage without output isn't a button
    expect(screen.queryByRole("button", { name: /Build/ })).toBeNull();

    const later = FAILED.split("\n").slice(0, 8).join("\n");
    rerender(<BuildLog text={later} phase="running" title="t" fileName="b.log" />);
    expect(header(/running: Build/)).toHaveAttribute("aria-expanded", "true");
    expect(header(/done: Detect/)).toHaveAttribute("aria-expanded", "false");
  });

  it("keeps a stage the reader opened open", () => {
    const running = FAILED.split("\n").slice(0, 5).join("\n");
    const { rerender } = renderLog({ text: running, phase: "running" });
    fireEvent.click(header(/Fetch/));
    rerender(<BuildLog text={FAILED.split("\n").slice(0, 8).join("\n")} phase="running" title="t" fileName="b.log" />);
    expect(header(/Fetch/)).toHaveAttribute("aria-expanded", "true");
  });

  it("follows the end of a live log unless the reader scrolled up", () => {
    const running = FAILED.split("\n").slice(0, 7).join("\n");
    const { rerender } = renderLog({ text: running, phase: "running" });
    const scroller = screen.getByTestId("build-log");
    Object.defineProperty(scroller, "scrollHeight", { configurable: true, value: 500 });
    Object.defineProperty(scroller, "clientHeight", { configurable: true, value: 100 });
    rerender(<BuildLog text={running + "\nmore"} phase="running" title="t" fileName="b.log" />);
    expect(scroller.scrollTop).toBe(500);

    scroller.scrollTop = 10;
    fireEvent.scroll(scroller);
    rerender(<BuildLog text={running + "\nmore\nand more"} phase="running" title="t" fileName="b.log" />);
    expect(scroller.scrollTop).toBe(10);
  });

  it("shows a log without markers as one plain section", () => {
    renderLog({ text: "simulated: pip install failed", phase: "failed" });
    const log = header(/failed: Log/);
    expect(log).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("simulated: pip install failed")).toBeInTheDocument();
  });

  it("says when there is no output", () => {
    renderLog({ text: "", phase: "succeeded" });
    expect(screen.getByText("— no output —")).toBeInTheDocument();
  });

  it("loading and error states", () => {
    const { rerender } = renderLog({ text: undefined, phase: "running" });
    expect(screen.getByText("Loading log…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Download" })).toBeDisabled();
    rerender(
      <BuildLog text={undefined} error={new Error("HTTP 500")} phase="failed" title="t" fileName="b.log" />,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("Couldn't load the log: HTTP 500");
  });

  it("shows an error that isn't an Error as text, never [object Object]", () => {
    const { rerender } = renderLog({ text: undefined, error: "timed out" });
    expect(screen.getByRole("alert")).toHaveTextContent("Couldn't load the log: timed out");
    rerender(<BuildLog text={undefined} error={{ status: 502 }} phase="failed" title="t" fileName="b.log" />);
    expect(screen.getByRole("alert")).toHaveTextContent('Couldn\'t load the log: {"status":502}');
  });

  it("renders a 20k-line log capped to its last lines", () => {
    const lines = ["--- buildkit ---"];
    for (let i = 0; i < 20000; i++) lines.push(`#7 ${i} line ${i}`);
    const t0 = performance.now();
    renderLog({ text: lines.join("\n"), phase: "succeeded" });
    expect(performance.now() - t0).toBeLessThan(4000); // jsdom on a busy machine; a browser takes ~100 ms
    const region = screen.getByRole("region", { name: "Build log" });
    const rendered = region.querySelectorAll(":scope > div");
    expect(rendered).toHaveLength(2); // the "show earlier lines" row, and one block of text
    const shown = rendered[1].textContent!.split("\n");
    expect(shown).toHaveLength(LINE_LIMIT);
    expect(shown[0]).toBe(`#7 ${20000 - LINE_LIMIT} line ${20000 - LINE_LIMIT}`);
    expect(shown.at(-1)).toBe("#7 19999 line 19999");
    expect(screen.getByRole("button", { name: `Show ${(20000 - LINE_LIMIT).toLocaleString("en-US")} earlier lines` })).toBeInTheDocument();
  });

  it("starts a long failed section shortly before its first error", () => {
    const lines = ["--- buildkit ---"];
    for (let i = 0; i < 3000; i++) lines.push(i === 500 ? "#7 ERROR: boom" : `#7 ${i} line ${i}`);
    renderLog({ text: lines.join("\n"), phase: "failed" });
    expect(screen.getByRole("button", { name: "Show 480 earlier lines" })).toBeInTheDocument();
    const region = screen.getByRole("region", { name: "Build log" });
    expect(region.querySelector("[data-error]")).toHaveTextContent("#7 ERROR: boom");
  });

  it("shows a capped section's earlier lines on request", () => {
    const lines = ["--- buildkit ---"];
    for (let i = 0; i < LINE_LIMIT + 5; i++) lines.push(`#7 ${i} line ${i}`);
    renderLog({ text: lines.join("\n"), phase: "succeeded" });
    const region = screen.getByRole("region", { name: "Build log" });
    expect(region).not.toHaveTextContent("#7 0 line 0");
    fireEvent.click(screen.getByRole("button", { name: "Show 5 earlier lines" }));
    expect(screen.queryByRole("button", { name: /earlier lines/ })).toBeNull();
    const text = region.querySelector(":scope > div")!.textContent!.split("\n");
    expect(text).toHaveLength(LINE_LIMIT + 5);
    expect(text[0]).toBe("#7 0 line 0");
  });

  it("copies the whole log", async () => {
    vi.useFakeTimers();
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    renderLog();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Copy" }));
    });
    expect(writeText).toHaveBeenCalledWith(FAILED);
    expect(screen.getByRole("button", { name: "Copied" })).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(2100));
    expect(screen.getByRole("button", { name: "Copy" })).toBeInTheDocument();
  });

  it("says when copying failed", async () => {
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText: vi.fn().mockRejectedValue(new Error("no")) } });
    renderLog();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Copy" }));
    });
    expect(screen.getByRole("button", { name: "Copy failed" })).toBeInTheDocument();
  });

  it("downloads the whole log", () => {
    const createObjectURL = vi.fn(() => "blob:x");
    const revokeObjectURL = vi.fn();
    vi.stubGlobal("URL", { ...URL, createObjectURL, revokeObjectURL });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    renderLog({ fileName: "forecast-build-b7.log" });
    fireEvent.click(screen.getByRole("button", { name: "Download" }));
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    const blob = (createObjectURL.mock.calls[0] as unknown[])[0] as Blob;
    expect(blob.size).toBe(new Blob([FAILED]).size);
    const anchor = click.mock.instances[0] as unknown as HTMLAnchorElement;
    expect(anchor.download).toBe("forecast-build-b7.log");
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:x");
    click.mockRestore();
  });
});

describe("chunkLines", () => {
  const l = (text: string, error = false) => ({ text, error });
  it("joins runs of lines with the same error flag", () => {
    expect(chunkLines([l("a"), l("b"), l("x", true), l("y", true), l("c")], 10)).toEqual([
      { start: 10, error: false, text: "a\nb" },
      { start: 12, error: true, text: "x\ny" },
      { start: 14, error: false, text: "c" },
    ]);
  });
  it("keeps empty lines, a final one included", () => {
    expect(chunkLines([l("a"), l("")])[0].text).toBe("a\n\n");
    expect(chunkLines([l(""), l("")])[0].text).toBe("\n\n");
    expect(chunkLines([l("")])[0].text).toBe("");
    expect(chunkLines([])).toEqual([]);
  });
});
