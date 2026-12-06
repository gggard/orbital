import { describe, expect, it } from "vitest";
import {
  collapseProgress,
  fmtDuration,
  focusSection,
  isErrorLine,
  markErrors,
  parseBuildLog,
  repoName,
} from "./buildlog";

// as k8s/inspect.py concatenates the build pod's containers, with what
// scripts.FETCH_SH / DETECT_SH / BUILD_SH and BuildKit print
const FETCH = [
  "--- fetch ---",
  "[fetch] cloning https://github.com/acme/forecast.git (branch main)",
  "Cloning into '/workspace/src'...",
  "[fetch] at commit 9c41e07d2b1f0a6c3e5d7f9b1a2c4e6f8a0b2c4d",
];
const DETECT = [
  "--- detect ---",
  "[detect] using ./requirements.txt",
  "[detect] generated Dockerfile:",
  "FROM registry.local/orbital-streamlit:3.12",
  "WORKDIR /app",
];
const UV_FAILURE = [
  "--- buildkit ---",
  "[build] building and pushing registry.local/app-a1:b7",
  "#1 [internal] load build definition from Dockerfile.orbital",
  "#1 DONE 0.0s",
  "#6 [3/5] COPY ./requirements.txt /tmp/deps/requirements.txt",
  "#6 DONE 0.1s",
  "#7 [4/5] RUN --mount=type=secret,id=orbital-ca,target=/run/orbital-ca.crt,mode=0444 export SSL_CERT_FILE=/run/orbital-ca.crt NODE_EXTRA_CA_CERTS=/run/orbital-ca.crt && uv pip install --system -r /tmp/deps/requirements.txt",
  "#7 0.198 Resolved 41 packages in 160ms",
  "#7 0.231   × No solution found when resolving dependencies:",
  "#7 0.231   ╰─▶ Because there is no version of prophet==2.0 and you require prophet==2.0,",
  "#7 0.231       we can conclude that your requirements are unsatisfiable.",
  "#7 ERROR: process \"/bin/sh -c uv pip install\" did not complete successfully: exit code: 1",
  "------",
  " > [4/5] RUN uv pip install --system -r /tmp/deps/requirements.txt:",
  "error: failed to solve: process \"/bin/sh -c uv pip install\" did not complete successfully: exit code: 1",
];
const SUCCESS = [
  "--- buildkit ---",
  "[build] building and pushing registry.local/app-a1:b8",
  "#7 [4/5] RUN uv pip install --system -r /tmp/deps/requirements.txt",
  "#7 3.032 Installed 6 packages in 118ms",
  "#8 [5/5] COPY --chown=1000:1000 . /app",
  "#9 exporting to image",
  "[build] pushed registry.local/app-a1:b8 (sha256:0123abcd)",
];

const log = (...parts: string[][]) => parts.flat().join("\n");

describe("parseBuildLog", () => {
  it("groups a succeeded build by stage, with summaries", () => {
    const s = parseBuildLog(log(FETCH, DETECT, SUCCESS) + "\n", "succeeded");
    expect(s.map((x) => [x.label, x.status])).toEqual([
      ["Fetch", "done"],
      ["Detect", "done"],
      ["Build", "done"],
    ]);
    expect(s[0].summary).toBe("cloned acme/forecast @ 9c41e07");
    expect(s[1].summary).toBe("requirements.txt");
    expect(s[2].summary).toBe("pushed registry.local/app-a1:b8");
    expect(s[2].lines).toHaveLength(SUCCESS.length - 1); // the final newline adds no line
    expect(s.every((x) => x.durationMs === undefined)).toBe(true); // no timestamps, no durations
    expect(focusSection(s)?.label).toBe("Build");
    expect(s.flatMap((x) => x.lines).some((l) => l.error)).toBe(false);
  });

  it("finds a uv resolution failure: the failed stage, its error block and step", () => {
    const s = parseBuildLog(log(FETCH, DETECT, UV_FAILURE), "failed");
    expect(s.map((x) => x.status)).toEqual(["done", "done", "failed"]);
    const build = s[2];
    expect(build.summary).toBe("step 4/5 · RUN uv pip install --system -r /tmp/deps/requirements.txt exited with 1");
    expect(focusSection(s)).toBe(build);
    const errors = build.lines.filter((l) => l.error).map((l) => l.text);
    expect(errors).toEqual([
      "#7 0.231   × No solution found when resolving dependencies:",
      "#7 0.231   ╰─▶ Because there is no version of prophet==2.0 and you require prophet==2.0,",
      "#7 0.231       we can conclude that your requirements are unsatisfiable.",
      "#7 ERROR: process \"/bin/sh -c uv pip install\" did not complete successfully: exit code: 1",
      "error: failed to solve: process \"/bin/sh -c uv pip install\" did not complete successfully: exit code: 1",
    ]);
    expect(build.lines.find((l) => l.text.includes("Resolved 41"))?.error).toBe(false);
  });

  it("finds an npm failure in a static site's build", () => {
    const npm = [
      "--- buildkit ---",
      "#6 [build 4/5] RUN npm ci || npm install",
      "#6 1.204 npm error code ERESOLVE",
      "#6 1.205 npm error ERESOLVE unable to resolve dependency tree",
      "#6 1.205 npm error While resolving: handbook@1.4.0",
      "#6 1.210 npm ERR! A complete log of this run can be found in: /root/.npm/_logs/x.log",
      "#6 ERROR: process \"/bin/sh -c npm ci || npm install\" did not complete successfully: exit code: 1",
    ];
    const s = parseBuildLog(log(FETCH, DETECT, npm), "failed");
    expect(s[2].status).toBe("failed");
    expect(s[2].summary).toBe("step 4/5 · RUN npm ci || npm install exited with 1");
    expect(s[2].lines.filter((l) => l.error)).toHaveLength(5);
  });

  it("a failed clone: fetch fails, the later stages are skipped", () => {
    const text = log(
      [
        "--- fetch ---",
        "[fetch] cloning https://github.com/acme/private (branch main)",
        "fatal: could not read Username for 'https://github.com': terminal prompts disabled",
      ],
      ["--- detect --- [unavailable: Bad Request]"],
      ["--- buildkit --- [unavailable: Bad Request]"],
    );
    const s = parseBuildLog(text, "failed");
    expect(s.map((x) => x.status)).toEqual(["failed", "skipped", "skipped"]);
    expect(s[0].summary).toBe("fatal: could not read Username for 'https://github.com': terminal prompts disabled");
    expect(s[1]).toMatchObject({ summary: "skipped", unavailable: "Bad Request", lines: [] });
  });

  it("a detect failure says why", () => {
    const text = log(FETCH, [
      "--- detect ---",
      "[detect] ERROR: main file 'app.py' not found in repository",
    ], ["--- buildkit --- [unavailable: Bad Request]"]);
    const s = parseBuildLog(text, "failed");
    expect(s[1]).toMatchObject({ status: "failed", summary: "main file 'app.py' not found in repository" });
  });

  it("a running build: done stages, the running one, pending ones", () => {
    const text = log(FETCH, DETECT.slice(0, 2), ["--- buildkit --- [unavailable: Bad Request]"]);
    const s = parseBuildLog(text, "running");
    expect(s.map((x) => x.status)).toEqual(["done", "running", "pending"]);
    expect(s[2].summary).toBe("waiting");
    expect(focusSection(s)?.label).toBe("Detect");

    const building = parseBuildLog(log(FETCH, DETECT, UV_FAILURE.slice(0, 8)), "running");
    expect(building[2]).toMatchObject({ status: "running", summary: "step 4/5 · RUN uv pip install --system -r /tmp/deps/requirements.txt" });
  });

  it("keeps the stored failure message before the log tail", () => {
    const text = "Job failed: BackoffLimitExceeded\n" + log(FETCH, DETECT, UV_FAILURE);
    const s = parseBuildLog(text, "failed");
    expect(s.map((x) => [x.label, x.status])).toEqual([
      ["Message", "failed"],
      ["Fetch", "done"],
      ["Detect", "done"],
      ["Build", "failed"],
    ]);
    expect(focusSection(s)?.label).toBe("Build");
  });

  it("falls back to one plain section, without losing a line", () => {
    const old = "simulated: pip install failed\nsecond line\n\nfourth";
    const s = parseBuildLog(old, "failed");
    expect(s).toHaveLength(1);
    expect(s[0]).toMatchObject({ label: "Log", status: "failed" });
    expect(s[0].lines.map((l) => l.text)).toEqual(old.split("\n"));
    expect(focusSection(s)).toBe(s[0]);

    expect(parseBuildLog("[no logs available]", "succeeded")[0]).toMatchObject({ status: "done", label: "Log" });
    expect(parseBuildLog("", "succeeded")).toHaveLength(1);
    // a marker-looking line that isn't one stays a line
    const odd = parseBuildLog("--- not a marker\n---  ---", "succeeded");
    expect(odd[0].lines).toHaveLength(2);
  });

  it("collapses carriage-return progress and handles Windows line endings", () => {
    const s = parseBuildLog("--- fetch ---\r\nReceiving objects:  10%\rReceiving objects: 100%, done.\r\nok\r", "succeeded");
    expect(s[0].name).toBe("fetch");
    expect(s[0].lines.map((l) => l.text)).toEqual(["Receiving objects: 100%, done.", "ok"]);
  });

  it("splits on \\n only, never on other separators", () => {
    const s = parseBuildLog("--- fetch ---\na\x1cb c\x85d", "succeeded");
    expect(s[0].lines.map((l) => l.text)).toEqual(["a\x1cb c\x85d"]);
  });

  it("shows durations only from timestamps in the log", () => {
    const text = [
      "--- fetch ---",
      "2026-12-05T10:00:00.000Z [fetch] cloning https://github.com/acme/forecast (branch main)",
      "2026-12-05T10:00:03.200Z [fetch] at commit 9c41e07d2b1f",
    ].join("\n");
    const [fetch] = parseBuildLog(text, "succeeded");
    expect(fetch.durationMs).toBe(3200);
    expect(fetch.lines[0].text).toBe("[fetch] cloning https://github.com/acme/forecast (branch main)");
    expect(fetch.summary).toBe("cloned acme/forecast @ 9c41e07");
  });

  it("parses a 20k-line log quickly, keeping every line", () => {
    const lines = ["--- fetch ---", ...FETCH.slice(1), ...DETECT, "--- buildkit ---"];
    for (let i = 0; i < 20000; i++) lines.push(`#7 ${(i / 100).toFixed(3)} Downloading package-${i} (1.2 MiB)`);
    lines.push("#7 ERROR: process \"/bin/sh -c uv pip install\" did not complete successfully: exit code: 1");
    const t0 = performance.now();
    const s = parseBuildLog(lines.join("\n"), "failed");
    expect(performance.now() - t0).toBeLessThan(1000);
    expect(s[2].lines).toHaveLength(20001);
    expect(s[2].lines.at(-1)?.error).toBe(true);
  });
});

describe("error heuristic", () => {
  it.each([
    "#7 ERROR: process did not complete successfully: exit code: 1",
    "error: failed to solve",
    "Error: Cannot find module 'vite'",
    "  × No solution found when resolving dependencies:",
    "  ╰─▶ Because foo was not found",
    "Traceback (most recent call last):",
    "npm ERR! code 1",
    "npm error code ERESOLVE",
    "fatal: repository not found",
    "[detect] ERROR: output_dir 'dist' not found in repository",
    "command exited with 2",
  ])("flags %s", (line) => expect(isErrorLine(line)).toBe(true));

  it.each([
    "#7 0.198 Resolved 41 packages in 160ms",
    "[detect] WARNING: no dependency file found",
    "#7 3.032  + error-handler==1.0",
    "exit code: 0",
    "errors were handled gracefully",
    "",
  ])("leaves %s", (line) => expect(isErrorLine(line)).toBe(false));

  it("marks a Python traceback through its exception", () => {
    const flags = markErrors([
      "starting",
      "Traceback (most recent call last):",
      '  File "setup.py", line 3, in <module>',
      "    import numpy",
      "ModuleNotFoundError: No module named 'numpy'",
      "after",
    ]);
    expect(flags).toEqual([false, true, true, true, true, false]);
  });

  it("ends a uv block at a new step or a blank line", () => {
    expect(markErrors(["#7 0.2 × bad", "#7 0.2     because", "#8 [5/5] COPY . /app", "#8   indented"])).toEqual([
      true,
      true,
      false,
      false,
    ]);
    expect(markErrors(["× bad", "", "  later"])).toEqual([true, false, false]);
  });
});

describe("helpers", () => {
  it("collapseProgress keeps the last state", () => {
    expect(collapseProgress("a\rb\r")).toBe("b");
    expect(collapseProgress("plain")).toBe("plain");
    expect(collapseProgress("\r")).toBe("");
  });

  it("repoName", () => {
    expect(repoName("https://github.com/acme/forecast.git")).toBe("acme/forecast");
    expect(repoName("git@github.com:acme/forecast.git")).toBe("acme/forecast");
    expect(repoName("ssh://git@git.example.com/group/sub/app")).toBe("sub/app");
    expect(repoName("weird")).toBe("weird");
  });

  it("fmtDuration", () => {
    expect(fmtDuration(850)).toBe("850 ms");
    expect(fmtDuration(22_000)).toBe("22s");
    expect(fmtDuration(64_000)).toBe("1m 04s");
    expect(fmtDuration(210_000)).toBe("3m 30s");
    expect(fmtDuration(3_720_000)).toBe("1h 02m");
  });
});
