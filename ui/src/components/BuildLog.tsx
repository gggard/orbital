"use client";

import CheckIcon from "@mui/icons-material/Check";
import CloseIcon from "@mui/icons-material/Close";
import ContentCopyIcon from "@mui/icons-material/ContentCopy";
import DownloadIcon from "@mui/icons-material/Download";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import RadioButtonUncheckedIcon from "@mui/icons-material/RadioButtonUnchecked";
import RemoveIcon from "@mui/icons-material/Remove";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import ButtonBase from "@mui/material/ButtonBase";
import CircularProgress from "@mui/material/CircularProgress";
import Stack from "@mui/material/Stack";
import type { ReactNode } from "react";
import { memo, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  fmtDuration,
  focusSection,
  parseBuildLog,
  type LogLine,
  type LogSection,
  type StageStatus,
} from "@/lib/buildlog";
import type { BuildPhase } from "@/lib/types";
import { logColors, mono } from "@/theme";

/** Lines of one section rendered at first; the rest behind "Show earlier lines". */
export const LINE_LIMIT = 1000;

// read by screen readers only (MUI's visuallyHidden, without a dependency on @mui/utils)
const visuallyHidden = {
  border: 0,
  clip: "rect(0 0 0 0)",
  height: "1px",
  margin: "-1px",
  overflow: "hidden",
  padding: 0,
  position: "absolute",
  whiteSpace: "nowrap",
  width: "1px",
} as const;

const STATUS_TEXT:Record<StageStatus, string> = {
  done: "done",
  failed: "failed",
  running: "running",
  skipped: "skipped",
  pending: "waiting",
};

function StatusIcon({ status }: { readonly status: StageStatus }) {
  const sx = { fontSize: 16, display: "block" };
  switch (status) {
    case "done":
      return <CheckIcon aria-hidden sx={{ ...sx, color: logColors.ok }} />;
    case "failed":
      return <CloseIcon aria-hidden sx={{ ...sx, color: logColors.fail }} />;
    case "running":
      return <CircularProgress aria-hidden size={13} thickness={5} sx={{ color: logColors.fg, display: "block" }} />;
    case "skipped":
      return <RemoveIcon aria-hidden sx={{ ...sx, color: logColors.muted }} />;
    default:
      return <RadioButtonUncheckedIcon aria-hidden sx={{ ...sx, fontSize: 13, color: logColors.muted }} />;
  }
}

interface Chunk {
  readonly start: number;
  readonly error: boolean;
  readonly text: string;
}

/** Runs of lines with the same error flag, one text block each: tens of
 * thousands of lines render as a handful of elements. */
export function chunkLines(lines: readonly LogLine[], offset = 0): Chunk[] {
  const chunks: Chunk[] = [];
  let i = 0;
  while (i < lines.length) {
    const start = i;
    const error = lines[i].error;
    while (i < lines.length && lines[i].error === error) i++;
    const run = lines.slice(start, i).map((l) => l.text);
    // pre-wrap drops a block's final line break: a final empty line needs another
    const text = run.join("\n") + (run.length > 1 && run.at(-1) === "" ? "\n" : "");
    chunks.push({ start: start + offset, error, text });
  }
  return chunks;
}

/** An error's message: an Error's message, a string as is, anything else as JSON. */
function errorText(error: unknown): string {
  if (error instanceof Error) return error.message;
  if (typeof error === "string") return error;
  if (typeof error === "object" && error !== null) {
    try {
      return JSON.stringify(error);
    } catch {
      return "the log couldn't be loaded"; // (a circular object)
    }
  }
  return String(error as number | boolean | bigint | symbol | null | undefined);
}

// plain elements, styled by the section's CSS
const ChunkBlock = memo(function ChunkBlock({ error, text }: { readonly error: boolean; readonly text: string }) {
  return <div data-error={error ? "" : undefined}>{text}</div>;
});

function SectionHeader({
  section,
  open,
  controls,
  onToggle,
}: {
  readonly section: Pick<LogSection, "label" | "status" | "summary" | "durationMs">;
  readonly open?: boolean;
  readonly controls?: string;
  readonly onToggle?: () => void;
}) {
  const failed = section.status === "failed";
  const quiet = section.status === "skipped" || section.status === "pending";
  const summary =
    section.summary || (quiet ? STATUS_TEXT[section.status] : "");
  const content: ReactNode = (
    <>
      <Box sx={{ width: 18, flexShrink: 0, display: "flex", justifyContent: "center" }}>
        <StatusIcon status={section.status} />
      </Box>
      <Box sx={visuallyHidden}>{`${STATUS_TEXT[section.status]}: `}</Box>
      <Box
        component="span"
        sx={{ fontWeight: 650, color: quiet ? logColors.muted : logColors.fg, flexShrink: 0 }}
      >
        {section.label}
      </Box>
      {summary && (
        <Box
          component="span"
          data-testid="stage-summary"
          sx={{
            color: failed ? logColors.fail : logColors.muted,
            minWidth: 0,
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: { xs: "normal", sm: "nowrap" },
            flexGrow: 1,
          }}
        >
          {summary}
        </Box>
      )}
      <Box sx={{ flexGrow: 1 }} />
      {section.durationMs !== undefined && (
        <Box component="span" sx={{ color: logColors.muted, flexShrink: 0 }}>
          {fmtDuration(section.durationMs)}
        </Box>
      )}
      {onToggle && (
        <ExpandMoreIcon
          aria-hidden
          sx={{
            fontSize: 18,
            color: logColors.muted,
            flexShrink: 0,
            transform: open ? "none" : "rotate(-90deg)",
            transition: "transform 120ms",
          }}
        />
      )}
    </>
  );
  const sx = {
    display: "flex",
    alignItems: "center",
    gap: 1.25,
    width: "100%",
    textAlign: "left",
    px: 2,
    py: 1.25,
    fontSize: "0.875rem",
    fontFamily: "inherit",
    bgcolor: failed ? logColors.errorBg : logColors.header,
  } as const;
  if (!onToggle) {
    return (
      <Box sx={sx} data-testid="stage-header">
        {content}
      </Box>
    );
  }
  return (
    <ButtonBase
      onClick={onToggle}
      aria-expanded={open}
      aria-controls={controls}
      data-testid="stage-header"
      sx={{
        ...sx,
        justifyContent: "flex-start",
        "&:hover": { filter: "brightness(1.15)" },
        "&.Mui-focusVisible": { outline: `2px solid ${logColors.fg}`, outlineOffset: -2 },
      }}
    >
      {content}
    </ButtonBase>
  );
}

function SectionBody({ id, section }: { readonly id: string; readonly section: LogSection }) {
  const [showAll, setShowAll] = useState(false);
  // the end of a long section, from its first error on when it failed earlier
  const firstError = section.status === "failed" ? section.lines.findIndex((l) => l.error) : -1;
  const tail = Math.max(0, section.lines.length - LINE_LIMIT);
  let hidden = 0;
  if (!showAll) hidden = firstError >= 0 ? Math.min(tail, Math.max(0, firstError - 20)) : tail;
  const chunks = useMemo(
    () => chunkLines(hidden ? section.lines.slice(hidden) : section.lines, hidden),
    [section.lines, hidden],
  );
  return (
    <Box
      id={id}
      role="region"
      aria-label={`${section.label} log`}
      sx={{
        fontFamily: mono,
        fontSize: "0.75rem",
        lineHeight: 1.6,
        whiteSpace: "pre-wrap",
        overflowWrap: "anywhere",
        color: logColors.fg,
        py: 1,
        "& > div": { px: { xs: 1.5, sm: 4 }, minHeight: "1.6em" },
        "& > div[data-error]": { bgcolor: logColors.errorBg, color: logColors.errorFg },
      }}
    >
      {hidden > 0 && (
        <Box sx={{ pb: 0.5 }}>
          <Button
            size="small"
            onClick={() => setShowAll(true)}
            sx={{ color: logColors.fg, textDecoration: "underline", px: 0.5 }}
          >
            {`Show ${hidden.toLocaleString("en-US")} earlier lines`}
          </Button>
        </Box>
      )}
      {chunks.map((c) => (
        // a section only grows at its end: a chunk keeps its start
        <ChunkBlock key={c.start} error={c.error} text={c.text} />
      ))}
      {section.lines.length === 0 && (
        <Box sx={{ color: logColors.muted }}>— no output —</Box>
      )}
    </Box>
  );
}

export interface DeployStage {
  readonly status: StageStatus;
  readonly summary: string;
}

/**
 * A build's log grouped by stage (lib/buildlog.ts): collapsible sections with
 * a status, a one-line summary and their duration when the log has
 * timestamps. The failed (or running) stage opens by default; a running build
 * follows its end unless the reader scrolled up. Mount it with `key` = the
 * build's id: a new build starts from its own defaults.
 */
export default function BuildLog({
  text,
  error,
  phase,
  title,
  fileName,
  deploy,
  maxHeight = "70vh",
}: {
  /** the log as the API returns it; undefined while loading */
  readonly text: string | undefined;
  readonly error?: unknown;
  readonly phase: BuildPhase;
  readonly title: ReactNode;
  /** for Download */
  readonly fileName: string;
  /** a last, log-less "Deploy" row (what happened after the image was built) */
  readonly deploy?: DeployStage | null;
  readonly maxHeight?: number | string;
}) {
  const sections = useMemo(
    () => (text === undefined ? [] : parseBuildLog(text, phase)),
    [text, phase],
  );
  const focus = focusSection(sections);
  const [overrides, setOverrides] = useState<Record<string, boolean>>({});
  const [copied, setCopied] = useState<"" | "Copied" | "Copy failed">("");
  const scroller = useRef<HTMLDivElement>(null);
  const atEnd = useRef(true);
  const positioned = useRef(false);
  const id = useId();
  const live = phase === "running" || phase === "pending";

  const isOpen = (s: LogSection) =>
    (s.lines.length > 0 || sections.length === 1) && (overrides[s.key] ?? (sections.length === 1 || s.key === focus?.key));

  // first sight of the log: the first error line, else the end. Then a live
  // build follows its end, unless the reader scrolled away from it.
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el || sections.length === 0) return;
    if (!positioned.current) {
      positioned.current = true;
      const err = el.querySelector<HTMLElement>("[data-error]");
      if (phase === "failed" && err) {
        el.scrollTop = Math.max(0, err.offsetTop - el.offsetTop - 48);
        atEnd.current = false;
        return;
      }
      el.scrollTop = el.scrollHeight;
      return;
    }
    if (live && atEnd.current) el.scrollTop = el.scrollHeight;
  }, [sections, phase, live]);

  useEffect(() => {
    if (!copied) return;
    const t = setTimeout(() => setCopied(""), 2000);
    return () => clearTimeout(t);
  }, [copied]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text ?? "");
      setCopied("Copied");
    } catch {
      setCopied("Copy failed");
    }
  };

  const download = () => {
    const url = URL.createObjectURL(new Blob([text ?? ""], { type: "text/plain" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = fileName;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  let body: ReactNode;
  if (error && text === undefined) {
    body = (
      <Box role="alert" sx={{ p: 2, color: logColors.errorFg }}>
        {`Couldn't load the log: ${errorText(error)}`}
      </Box>
    );
  } else if (text === undefined) {
    body = <Box sx={{ p: 2, color: logColors.muted }}>Loading log…</Box>;
  } else {
    body = sections.map((s, i) => {
      const open = isOpen(s);
      const bodyId = `${id}-s${i}`;
      return (
        <Box
          key={s.key}
          data-testid={`stage-${s.name || "log"}`}
          data-status={s.status}
          sx={{ "& + &": { borderTop: 1, borderColor: logColors.border } }}
        >
          <SectionHeader
            section={s}
            open={open}
            controls={open ? bodyId : undefined}
            onToggle={
              s.lines.length > 0
                ? () => setOverrides((o) => ({ ...o, [s.key]: !open }))
                : undefined
            }
          />
          {open && <SectionBody id={bodyId} section={s} />}
        </Box>
      );
    });
  }

  return (
    <Box>
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", mb: 1 }}>
        <Box sx={{ flexGrow: 1, minWidth: 0 }}>{title}</Box>
        <Button
          size="small"
          variant="outlined"
          startIcon={<ContentCopyIcon />}
          disabled={text === undefined}
          onClick={copy}
        >
          {copied || "Copy"}
        </Button>
        <Button
          size="small"
          variant="outlined"
          startIcon={<DownloadIcon />}
          disabled={text === undefined}
          onClick={download}
        >
          Download
        </Button>
      </Stack>
      <Box
        sx={{
          bgcolor: logColors.bg,
          color: logColors.fg,
          borderRadius: 2,
          border: 1,
          borderColor: logColors.border,
          overflow: "hidden",
        }}
      >
        <Box
          ref={scroller}
          data-testid="build-log"
          onScroll={(e) => {
            const el = e.currentTarget;
            atEnd.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
          }}
          sx={{ maxHeight, overflow: "auto" }}
        >
          {body}
        </Box>
        {deploy && (text !== undefined || !!error) && (
          <Box
            data-testid="stage-deploy"
            data-status={deploy.status}
            sx={{ borderTop: 1, borderColor: logColors.border }}
          >
            <SectionHeader
              section={{ label: "Deploy", status: deploy.status, summary: deploy.summary }}
            />
          </Box>
        )}
      </Box>
    </Box>
  );
}
