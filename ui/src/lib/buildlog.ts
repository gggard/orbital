/**
 * A build's log, grouped by stage (issue #404).
 *
 * The control plane concatenates the build pod's containers' logs, each after
 * a marker line (k8s/inspect.py, `build_log_tail`):
 *
 *   --- fetch ---                         the clone (scripts.FETCH_SH, "[fetch] …")
 *   --- detect ---                        dependency detection ("[detect] …")
 *   --- buildkit ---                      the image build ("[build] …", BuildKit's "#N …")
 *   --- detect --- [unavailable: reason]  a container that has no log (yet)
 *
 * When the pod is gone, the API returns the build's stored error instead:
 * the failure message, then (usually) the marked log tail. Anything before
 * the first marker, and a log without markers at all (older builds, other
 * formats), is kept as a plain section: no line is ever dropped.
 *
 * Lines are split with `split("\n")` (never `splitLines`, AGENTS.md); a line
 * redrawn with carriage returns (a progress bar) shows its last state.
 */
import type { BuildPhase } from "@/lib/types";

export type StageStatus = "done" | "failed" | "running" | "skipped" | "pending";

export interface LogLine {
  /** the line as shown: progress redraws collapsed, timestamp prefix removed */
  readonly text: string;
  /** the line's error heuristic matched (or it continues an error block) */
  readonly error: boolean;
  /** milliseconds since the epoch, when the line had a timestamp prefix */
  readonly ts?: number;
}

export interface LogSection {
  /** stable within one log: index and container name */
  readonly key: string;
  /** the container name ("fetch", "detect", "buildkit"), or "" for unmarked lines */
  readonly name: string;
  /** shown in the header: "Fetch", "Detect", "Build", or "Log" */
  readonly label: string;
  readonly lines: readonly LogLine[];
  readonly status: StageStatus;
  /** one line for the header: what the stage did, or its error */
  readonly summary: string;
  /** milliseconds, only when the lines carry timestamps */
  readonly durationMs?: number;
  /** the marker said the container's log was unavailable (and why) */
  readonly unavailable?: string;
}

const MARKER = /^--- ([\w.-]+) ---(?: \[unavailable: (.*)\])?\s*$/;
// RFC 3339 prefix, as `kubectl logs --timestamps` writes it
const TIMESTAMP = /^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)) /;
// BuildKit's plain progress: "#7 0.231 text", "#7 [4/5] RUN …", "#7 DONE 0.4s"
const BUILDKIT_PREFIX = /^#(\d+) (?:\d+\.\d+ )?/;

const LABELS: Record<string, string> = {
  fetch: "Fetch",
  detect: "Detect",
  buildkit: "Build",
  "": "Log",
};

/** The text of a line after carriage-return redraws: its last non-empty state. */
export function collapseProgress(line: string): string {
  if (!line.includes("\r")) return line;
  const parts = line.split("\r").filter((p) => p !== "");
  return parts.at(-1) ?? "";
}

/**
 * Whether a line reads as an error. Errs on the side of a few false
 * positives: the highlight is a reading aid, never a verdict.
 */
export function isErrorLine(line: string): boolean {
  const s = line.replace(BUILDKIT_PREFIX, "");
  if (/\bexit (?:code|status):? *0\b/i.test(s)) return false;
  return (
    /\bERROR\b/.test(s) ||
    /\berror(?:\[[\w-]+\])?:/i.test(s) || // "error:", "Error:", "error[E0425]:"
    /^npm (?:ERR!|error)/.test(s) ||
    s.startsWith("fatal:") ||
    /(?:^|\s)×(?:\s|$)/.test(s) || // uv's diagnostics
    s.includes("╰─▶") ||
    s.startsWith("Traceback (most recent call last)") ||
    /\bexit (?:code|status):? *\d+/i.test(s) ||
    /\bexited with (?:code )?[1-9]\d*/.test(s)
  );
}

/** Error flags for a section's lines: the heuristic, plus multi-line blocks
 * (uv's "×" diagnostics and their indented continuation, Python tracebacks). */
export function markErrors(texts: readonly string[]): boolean[] {
  const flags = texts.map(isErrorLine);
  let block: { kind: "uv" | "traceback"; step: string | null } | null = null;
  texts.forEach((text, i) => {
    const step = BUILDKIT_PREFIX.exec(text)?.[1] ?? null;
    const body = text.replace(BUILDKIT_PREFIX, "");
    if (flags[i]) {
      if (/(?:^|\s)×(?:\s|$)/.test(body) || body.includes("╰─▶")) block = { kind: "uv", step };
      else if (body.startsWith("Traceback ")) block = { kind: "traceback", step };
      else if (block?.step !== step) block = null;
      return;
    }
    if (block?.step !== step || body === "") {
      block = null;
      return;
    }
    if (block.kind === "uv" && /^(?:\s|│|╰|help:)/.test(body)) {
      flags[i] = true;
    } else if (block.kind === "traceback" && /^\s/.test(body)) {
      flags[i] = true;
    } else if (block.kind === "traceback" && /^[\w.]+(?:Error|Exception|Exit|Interrupt)\b/.test(body)) {
      flags[i] = true; // the exception itself ends the traceback
      block = null;
    } else {
      block = null;
    }
  });
  return flags;
}

interface RawSection {
  name: string;
  raw: string[];
  unavailable?: string;
}

function splitSections(text: string): RawSection[] {
  const lines = text === "" ? [] : text.split("\n");
  if (lines.length > 1 && lines.at(-1) === "") lines.pop(); // the final newline
  const sections: RawSection[] = [];
  let current: RawSection = { name: "", raw: [] };
  for (const line of lines) {
    const m = MARKER.exec(line.replace(/\r$/, ""));
    if (m) {
      if (current.name !== "" || current.raw.length > 0) sections.push(current);
      current = { name: m[1], raw: [], unavailable: m[2] };
    } else {
      current.raw.push(line);
    }
  }
  if (current.name !== "" || current.raw.length > 0 || sections.length === 0) sections.push(current);
  return sections;
}

function toLines(raw: readonly string[]): LogLine[] {
  const texts: string[] = [];
  const stamps: (number | undefined)[] = [];
  for (const r of raw) {
    let t = collapseProgress(r);
    const m = TIMESTAMP.exec(t);
    let ts: number | undefined;
    if (m) {
      const parsed = Date.parse(m[1]);
      if (!Number.isNaN(parsed)) {
        ts = parsed;
        t = t.slice(m[0].length);
      }
    }
    texts.push(t);
    stamps.push(ts);
  }
  const errors = markErrors(texts);
  return texts.map((text, i) =>
    stamps[i] === undefined ? { text, error: errors[i] } : { text, error: errors[i], ts: stamps[i] },
  );
}

/** "owner/name" for a repository URL (https or scp-like ssh), else the URL. */
export function repoName(url: string): string {
  const path = url
    .trim()
    .replace(/\.git\/?$/, "")
    .replace(/^[a-z+]+:\/\/[^/]+\//i, "")
    .replace(/^[^@/]+@[^:/]+:/, "");
  // trailing slashes only leave empty parts, dropped here
  const parts = path.split("/").filter(Boolean);
  return parts.length >= 2 ? parts.slice(-2).join("/") : url;
}

/** A Dockerfile RUN step without Orbital's own plumbing (the CA secret mount). */
function stepCommand(step: string): string {
  return step
    .replace(/--mount=\S+\s+/g, "")
    .replace(/export SSL_CERT_FILE=\S+(?: NODE_EXTRA_CA_CERTS=\S+)? &&\s*/, "")
    .replace(/\s+/g, " ")
    .trim();
}

const ellipsis = (s: string, n = 90) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

function stripPrefix(text: string): string {
  return text
    .replace(BUILDKIT_PREFIX, "")
    .replace(/^\[(?:fetch|detect|build)\] /, "")
    .replace(/^ERROR: /, "")
    .trim();
}

function firstError(lines: readonly LogLine[]): string | null {
  const l = lines.find((x) => x.error && stripPrefix(x.text) !== "");
  return l ? ellipsis(stripPrefix(l.text)) : null;
}

/** The last match of `re` among the texts, searching from the end. */
function lastMatch(texts: readonly string[], re: RegExp): RegExpExecArray | null {
  for (let i = texts.length - 1; i >= 0; i--) {
    const m = re.exec(texts[i]);
    if (m) return m;
  }
  return null;
}

function summarizeFetch(texts: readonly string[]): string | null {
  const clone = lastMatch(texts, /^\[fetch\] cloning (\S+)(?: \(branch (.+)\))?/);
  const at = lastMatch(texts, /^\[fetch\] at commit ([0-9a-f]{7,})/);
  if (clone && at) return `cloned ${repoName(clone[1])} @ ${at[1].slice(0, 7)}`;
  if (!clone) return null;
  const branch = clone[2] ? ` (${clone[2]})` : "";
  return `cloning ${repoName(clone[1])}${branch}`;
}

function summarizeDetect(texts: readonly string[]): string | null {
  const parts: string[] = [];
  const using = lastMatch(texts, /^\[detect\] using (?:\.\/)?(.+)$/);
  if (using) parts.push(using[1]);
  const npm = lastMatch(texts, /^\[detect\] npm build: (.+?)(?: \(output: .*\))?$/);
  if (npm) parts.push(`npm build: ${npm[1]}`);
  const asIs = lastMatch(texts, /^\[detect\] serving (.+) as-is/);
  if (asIs) parts.push(`static files from ${asIs[1]}`);
  const sys = lastMatch(texts, /^\[detect\] installing system packages from \S+: (.+)$/);
  if (sys) parts.push(`apt: ${sys[1].trim()}`);
  if (!using && lastMatch(texts, /^\[detect\] WARNING: no dependency file found/)) parts.push("no dependency file");
  return parts.length ? ellipsis(parts.join(" · ")) : null;
}

/** The last BuildKit step header ("#7 [4/5] RUN …") as "step 4/5 · command". */
function lastStep(texts: readonly string[]): string | null {
  const step = lastMatch(texts, /^#\d+ \[(?:[\w.-]+ )?(\d+\/\d+)\] (.+)$/);
  return step ? `step ${step[1]} · ${ellipsis(stepCommand(step[2]), 70)}` : null;
}

function summarizeBuildkit(texts: readonly string[], lines: readonly LogLine[], status: StageStatus): string | null {
  const stepText = lastStep(texts);
  if (status === "failed") {
    const code = lastMatch(texts, /exit code:? *(\d+)/);
    if (stepText && code) return `${stepText} exited with ${code[1]}`;
    return firstError(lines) ?? stepText ?? "failed";
  }
  if (status === "done") {
    const pushed = lastMatch(texts, /^\[build\] pushed (\S+)/);
    if (pushed) return `pushed ${ellipsis(pushed[1].replace(/@sha256:.*/, ""), 70)}`;
  }
  return stepText;
}

/** What a known stage did, from its own lines; null when they don't say. */
function stageSummary(name: string, lines: readonly LogLine[], status: StageStatus): string | null {
  const texts = lines.map((l) => l.text);
  switch (name) {
    case "fetch":
      return summarizeFetch(texts);
    case "detect":
      return summarizeDetect(texts);
    case "buildkit":
      return summarizeBuildkit(texts, lines, status);
    default:
      return null;
  }
}

function summarize(name: string, lines: readonly LogLine[], status: StageStatus): string {
  if (status === "failed" && name !== "buildkit") {
    const e = firstError(lines);
    if (e) return e;
  }
  const summary = stageSummary(name, lines, status);
  if (summary !== null) return summary;
  return status === "failed" ? (firstError(lines) ?? "") : "";
}

function duration(lines: readonly LogLine[]): number | undefined {
  const stamps = lines.flatMap((l) => (l.ts === undefined ? [] : [l.ts]));
  if (stamps.length < 2) return undefined;
  return Math.max(...stamps) - Math.min(...stamps);
}

/**
 * Parses a build log into sections with a status each, from the build's
 * phase: before the last stage with output, stages are done; that stage is
 * running, failed or done (by phase); after it, pending (running build) or
 * skipped (failed build).
 */
export function parseBuildLog(text: string, phase: BuildPhase): LogSection[] {
  const parsed = splitSections(text).map((r) => ({ ...r, lines: toLines(r.raw) }));
  const reached = reachedStage(parsed);
  return parsed.map((s, i): LogSection => {
    const status = stageStatus(s, i, reached, phase);
    return {
      key: `${i}-${s.name || "log"}`,
      name: s.name,
      label: sectionLabel(s.name, parsed.length),
      lines: s.lines,
      status,
      summary:
        s.unavailable && !hasOutput(s)
          ? unavailableSummary(status, s.unavailable)
          : summarize(s.name, s.lines, status),
      durationMs: duration(s.lines),
      ...(s.unavailable === undefined ? {} : { unavailable: s.unavailable }),
    };
  });
}

interface ParsedSection extends RawSection {
  lines: LogLine[];
}

const hasOutput = (s: ParsedSection) => s.lines.some((l) => l.text.trim() !== "");

/** The stage the build reached: the last marked one with output; unmarked
 * text alone (a stored error, an old log) counts when there is no other. */
function reachedStage(sections: readonly ParsedSection[]): number {
  let reached = -1;
  sections.forEach((s, i) => {
    if (s.name !== "" && hasOutput(s)) reached = i;
  });
  if (reached === -1) {
    sections.forEach((s, i) => {
      if (hasOutput(s)) reached = i;
    });
  }
  return reached;
}

/** A stage's status by the build's phase: `ifFailed` for a failed build,
 * done for a succeeded one, `ifRunning` otherwise. */
function byPhase(phase: BuildPhase, ifFailed: StageStatus, ifRunning: StageStatus): StageStatus {
  if (phase === "failed") return ifFailed;
  if (phase === "succeeded") return "done";
  return ifRunning;
}

function stageStatus(s: ParsedSection, i: number, reached: number, phase: BuildPhase): StageStatus {
  if (i < reached) {
    if (s.name !== "") return "done";
    // the failure message the reconciler put before the log tail
    return phase === "failed" && s.lines.some((l) => l.error || l.text.trim()) ? "failed" : "done";
  }
  if (i === reached || reached === -1) return byPhase(phase, "failed", "running");
  return byPhase(phase, "skipped", "pending");
}

function sectionLabel(name: string, sectionCount: number): string {
  // the stored failure message, before the log tail
  if (name === "" && sectionCount > 1) return "Message";
  return LABELS[name] ?? name.charAt(0).toUpperCase() + name.slice(1);
}

function unavailableSummary(status: StageStatus, reason: string): string {
  if (status === "skipped") return "skipped";
  if (status === "pending") return "waiting";
  return `no log (${reason})`;
}

/** The section to open by default: the failed one, else the running one,
 * else the last with output (a finished build's result). */
export function focusSection(sections: readonly LogSection[]): LogSection | null {
  return (
    sections.find((s) => s.status === "failed" && s.name !== "") ??
    sections.find((s) => s.status === "failed") ??
    sections.find((s) => s.status === "running") ??
    [...sections].reverse().find((s) => s.lines.some((l) => l.text.trim() !== "")) ??
    null
  );
}

/** "850 ms", "3s", "1m 04s", "1h 02m". */
export function fmtDuration(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const total = Math.round(ms / 1000);
  if (total < 60) return `${total}s`;
  const pad = (n: number) => String(n).padStart(2, "0");
  if (total < 3600) return `${Math.floor(total / 60)}m ${pad(total % 60)}s`;
  return `${Math.floor(total / 3600)}h ${pad(Math.floor((total % 3600) / 60))}m`;
}
