"use client";

// The ⌘K jump palette and the console's keyboard shortcuts (issue #402):
// a search button in the top bar opens a dialog (an ARIA combobox and
// listbox) that fuzzy-matches the apps and the pages; `?` lists the
// shortcuts. See lib/shortcuts.ts for the keys and lib/palette.ts for the
// ranking.

import KeyboardReturnIcon from "@mui/icons-material/KeyboardReturn";
import NorthEastIcon from "@mui/icons-material/NorthEast";
import SearchIcon from "@mui/icons-material/Search";
import Box from "@mui/material/Box";
import ButtonBase from "@mui/material/ButtonBase";
import Dialog from "@mui/material/Dialog";
import DialogContent from "@mui/material/DialogContent";
import DialogTitle from "@mui/material/DialogTitle";
import Stack from "@mui/material/Stack";
import Typography from "@mui/material/Typography";
import { usePathname, useRouter } from "next/navigation";
import { Fragment, useEffect, useId, useMemo, useRef, useState } from "react";
import { useApps, useMe } from "@/lib/api";
import {
  appItem,
  matchedPositions,
  pageItems,
  rankItems,
  readRecent,
  rememberRecent,
  STATE_LABELS,
  TYPE_LABELS,
  type PaletteItem,
} from "@/lib/palette";
import {
  APPS_SEARCH_SELECTOR,
  focusWhenPresent,
  modalOpen,
  OWN_DIALOG_ATTR,
  requestAppsSearch,
  SHORTCUTS,
  useIsMac,
  useShortcuts,
} from "@/lib/shortcuts";
import type { AppState, Me } from "@/lib/types";
import { linkColor } from "@/theme";

const TRIGGER_LABEL = "Jump to an app or page";

const DOT_COLORS: Record<AppState, string> = {
  created: "info.main",
  building: "warning.main",
  deploying: "warning.main",
  running: "success.main",
  sleeping: "text.disabled",
  build_failed: "error.main",
  deploy_failed: "error.main",
  deleting: "text.disabled",
};

const visuallyHidden = {
  position: "absolute",
  width: 1,
  height: 1,
  overflow: "hidden",
  clip: "rect(0 0 0 0)",
  whiteSpace: "nowrap",
} as const;

function Kbd({ children }: { readonly children: React.ReactNode }) {
  return (
    <Box
      component="kbd"
      sx={{
        fontFamily: "inherit",
        fontSize: 11.5,
        fontWeight: 600,
        lineHeight: "18px",
        minWidth: 20,
        px: 0.6,
        textAlign: "center",
        borderRadius: 0.75,
        border: 1,
        borderColor: "divider",
        bgcolor: "background.paper",
        color: "text.secondary",
        whiteSpace: "nowrap",
      }}
    >
      {children}
    </Box>
  );
}

/** `text` in runs of matched and unmatched characters, each keyed by
 * where it starts in the text. */
function runs(text: string, positions: Set<number>): { start: number; text: string; matched: boolean }[] {
  const out: { start: number; text: string; matched: boolean }[] = [];
  Array.from(text).forEach((ch, i) => {
    const matched = positions.has(i);
    const last = out.at(-1);
    if (last?.matched === matched) last.text += ch;
    else out.push({ start: i, text: ch, matched });
  });
  return out;
}

/** What the live region says: "No results", "12 results", or "80 results,
 * showing the first 50". */
export function resultsStatus(total: number, shown: number): string {
  if (shown === 0) return "No results";
  const count = `${total} ${total === 1 ? "result" : "results"}`;
  return total > shown ? `${count}, showing the first ${shown}` : count;
}

/** A key as the shortcuts sheet shows it: the modifier per platform. */
function keyLabel(key: string, isMac: boolean): string {
  if (key !== "mod") return key;
  return isMac ? "⌘" : "Ctrl";
}

function Highlighted({ text, positions }: { readonly text: string; readonly positions: Set<number> }) {
  if (positions.size === 0) return <>{text}</>;
  return (
    <>
      {runs(text, positions).map((run) =>
        run.matched ? (
          <Box key={run.start} component="mark" sx={{ bgcolor: "transparent", color: "inherit", fontWeight: 800, textDecoration: "underline", textUnderlineOffset: 2 }}>
            {run.text}
          </Box>
        ) : (
          <Fragment key={run.start}>{run.text}</Fragment>
        ),
      )}
    </>
  );
}

function ResultRow({
  item,
  query,
}: {
  readonly item: PaletteItem;
  readonly query: string;
}) {
  const positions = matchedPositions(query, item);
  if (item.kind === "page")
    return (
      <>
        <NorthEastIcon sx={{ fontSize: 15, color: "text.secondary", mx: 0.25 }} />
        <Typography component="span" sx={{ fontWeight: 600, fontSize: 14, flexGrow: 1 }}>
          <Highlighted text={item.label} positions={positions} />
        </Typography>
        <Typography component="span" variant="caption" color="text.secondary">
          Page
        </Typography>
      </>
    );
  const { app } = item;
  const extra = [...app.tags, ...app.owner_groups].join(" · ");
  return (
    <>
      <Box
        aria-hidden
        sx={{ width: 9, height: 9, borderRadius: "50%", bgcolor: DOT_COLORS[app.state] ?? "text.disabled", flexShrink: 0, mx: 0.5 }}
      />
      <Box sx={{ minWidth: 0, flexGrow: 1, display: "flex", alignItems: "baseline", gap: 1 }}>
        <Typography component="span" sx={{ fontWeight: 650, fontSize: 14, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          <Highlighted text={app.slug} positions={positions} />
        </Typography>
        <Typography component="span" variant="caption" color="text.secondary" sx={{ whiteSpace: "nowrap" }}>
          {TYPE_LABELS[app.app_type] ?? app.app_type}
        </Typography>
        {extra && (
          <Typography
            component="span"
            variant="caption"
            color="text.secondary"
            sx={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", display: { xs: "none", sm: "inline" } }}
          >
            {extra}
          </Typography>
        )}
      </Box>
      <Typography component="span" variant="caption" color="text.secondary" sx={{ whiteSpace: "nowrap" }}>
        {STATE_LABELS[app.state] ?? app.state}
      </Typography>
    </>
  );
}

function PaletteBody({ me, onClose }: { readonly me: Me; readonly onClose: () => void }) {
  const router = useRouter();
  const isMac = useIsMac();
  const { data: apps, error, isLoading } = useApps();
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [recent] = useState(readRecent);
  const listRef = useRef<HTMLUListElement>(null);
  const baseId = useId();
  const listId = `${baseId}-list`;
  const optionId = (i: number) => `${baseId}-opt-${i}`;

  const pages = useMemo(() => pageItems(me), [me]);
  const appItems = useMemo(() => (apps ?? []).map(appItem), [apps]);
  const ranked = useMemo(
    () => rankItems(query, pages, appItems, recent),
    [query, pages, appItems, recent],
  );
  const { items } = ranked;
  const current = Math.min(active, Math.max(items.length - 1, 0));

  useEffect(() => {
    listRef.current
      ?.querySelector(`#${CSS.escape(optionId(current))}`)
      ?.scrollIntoView?.({ block: "nearest" });
    // optionId is derived from the stable baseId
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current, items]);

  const choose = (item: PaletteItem, newTab: boolean) => {
    rememberRecent(item.key);
    onClose();
    if (newTab) {
      const url = item.kind === "app" ? item.app.url : item.href;
      window.open(url, "_blank", "noopener,noreferrer");
    } else {
      router.push(item.href);
    }
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (items.length === 0) return;
      const delta = e.key === "ArrowDown" ? 1 : -1;
      setActive((current + delta + items.length) % items.length);
    } else if (e.key === "Home" && e.ctrlKey) {
      e.preventDefault();
      setActive(0);
    } else if (e.key === "End" && e.ctrlKey) {
      e.preventDefault();
      setActive(Math.max(items.length - 1, 0));
    } else if (e.key === "Enter") {
      e.preventDefault();
      const item = items[current];
      if (item) choose(item, e.metaKey || e.ctrlKey);
    }
  };

  const status = resultsStatus(ranked.total, items.length);

  // headed groups: "Recent" then the rest while the query is empty
  const groups: { label: string; start: number; end: number }[] =
    query.trim() === ""
      ? [
          ...(ranked.recentCount > 0 ? [{ label: "Recent", start: 0, end: ranked.recentCount }] : []),
          { label: "Pages and apps", start: ranked.recentCount, end: items.length },
        ].filter((g) => g.end > g.start)
      : [{ label: "Results", start: 0, end: items.length }];

  const mod = isMac ? "⌘" : "Ctrl";

  return (
    <>
      <Box sx={{ display: "flex", alignItems: "center", gap: 1, px: 2, py: 1.25, borderBottom: 1, borderColor: "divider" }}>
        <SearchIcon sx={{ color: "text.secondary", fontSize: 20 }} />
        <Box
          component="input"
          autoFocus
          role="combobox"
          aria-label={TRIGGER_LABEL}
          aria-expanded="true"
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={items.length ? optionId(current) : undefined}
          autoComplete="off"
          spellCheck={false}
          placeholder="Jump to an app or page…"
          value={query}
          onChange={(e: React.ChangeEvent<HTMLInputElement>) => {
            setQuery(e.target.value);
            setActive(0);
          }}
          onKeyDown={onKeyDown}
          sx={{
            flexGrow: 1,
            border: 0,
            outline: 0,
            bgcolor: "transparent",
            color: "text.primary",
            font: "inherit",
            fontSize: 16,
            py: 0.5,
            "&::placeholder": { color: "text.secondary", opacity: 1 },
          }}
        />
        {/* phones have no Esc key: a tap outside closes */}
        <Box sx={{ display: { xs: "none", sm: "inline-flex" } }}>
          <Kbd>Esc</Kbd>
        </Box>
      </Box>
      <Box role="status" aria-live="polite" sx={visuallyHidden}>
        {status}
      </Box>
      <Box
        component="ul"
        ref={listRef}
        id={listId}
        role="listbox"
        aria-label="Results"
        sx={{ listStyle: "none", m: 0, p: 0.75, maxHeight: { xs: "60vh", sm: 380 }, overflowY: "auto" }}
      >
        {groups.map((g) => (
          <Box component="li" role="presentation" key={g.label}>
            <Box component="ul" role="group" aria-labelledby={`${baseId}-${g.start}-h`} sx={{ listStyle: "none", m: 0, p: 0 }}>
              <Box
                component="li"
                role="presentation"
                id={`${baseId}-${g.start}-h`}
                sx={{ px: 1.25, pt: 1, pb: 0.5, fontSize: 11.5, fontWeight: 700, letterSpacing: "0.06em", textTransform: "uppercase", color: "text.secondary" }}
              >
                {g.label}
              </Box>
              {items.slice(g.start, g.end).map((item, k) => {
                const i = g.start + k;
                const selected = i === current;
                return (
                  <Box
                    component="li"
                    key={item.key}
                    id={optionId(i)}
                    role="option"
                    aria-selected={selected}
                    data-key={item.key}
                    onMouseMove={() => {
                      if (!selected) setActive(i);
                    }}
                    onClick={(e: React.MouseEvent) => choose(item, e.metaKey || e.ctrlKey)}
                    sx={{
                      display: "flex",
                      alignItems: "center",
                      gap: 1,
                      px: 1.25,
                      py: 0.9,
                      borderRadius: 1,
                      cursor: "pointer",
                      bgcolor: selected ? "action.selected" : "transparent",
                      boxShadow: selected ? `inset 2px 0 0 ${linkColor}` : "none",
                    }}
                  >
                    <ResultRow item={item} query={query} />
                  </Box>
                );
              })}
            </Box>
          </Box>
        ))}
      </Box>
      {items.length === 0 && (
        <Typography color="text.secondary" sx={{ px: 2.5, py: 3, fontSize: 14 }}>
          {query.trim() ? `Nothing matches “${query.trim()}”.` : "Nothing to show."}
        </Typography>
      )}
      {isLoading && !apps && (
        <Typography color="text.secondary" sx={{ px: 2.5, pb: 1.5, fontSize: 13 }}>
          Loading apps…
        </Typography>
      )}
      {error && !apps && (
        <Typography color="error" sx={{ px: 2.5, pb: 1.5, fontSize: 13 }}>
          Couldn&apos;t load the apps: {error.message}
        </Typography>
      )}
      <Stack
        direction="row"
        spacing={2}
        sx={{ px: 2, py: 1, borderTop: 1, borderColor: "divider", color: "text.secondary", fontSize: 12, display: { xs: "none", sm: "flex" }, alignItems: "center" }}
      >
        <Box sx={{ display: "flex", gap: 0.5, alignItems: "center" }}>
          <Kbd>↑</Kbd>
          <Kbd>↓</Kbd> move
        </Box>
        <Box sx={{ display: "flex", gap: 0.5, alignItems: "center" }}>
          <Kbd>
            <KeyboardReturnIcon sx={{ fontSize: 12, verticalAlign: "-2px" }} />
          </Kbd>{" "}
          open
        </Box>
        <Box sx={{ display: "flex", gap: 0.5, alignItems: "center" }}>
          <Kbd>{mod}</Kbd>
          <Kbd>
            <KeyboardReturnIcon sx={{ fontSize: 12, verticalAlign: "-2px" }} />
          </Kbd>{" "}
          open the app in a new tab
        </Box>
      </Stack>
    </>
  );
}

function ShortcutsHelp({ open, onClose }: { readonly open: boolean; readonly onClose: () => void }) {
  const isMac = useIsMac();
  const titleId = useId();
  return (
    <Dialog
      open={open}
      onClose={onClose}
      aria-labelledby={titleId}
      maxWidth="xs"
      fullWidth
      {...{ [OWN_DIALOG_ATTR]: "" }}
    >
      <DialogTitle id={titleId}>Keyboard shortcuts</DialogTitle>
      <DialogContent>
        <Box component="table" sx={{ width: "100%", borderCollapse: "collapse" }}>
          <tbody>
            {SHORTCUTS.map((s) => (
              <Box component="tr" key={s.label} sx={{ "& td": { py: 0.9, borderBottom: 1, borderColor: "divider" } }}>
                <td>
                  <Typography variant="body2">{s.label}</Typography>
                </td>
                <Box component="td" sx={{ textAlign: "right", whiteSpace: "nowrap" }}>
                  {s.keys.map((k, i) => (
                    <Fragment key={k}>
                      {i > 0 && (
                        <Typography component="span" variant="caption" color="text.secondary" sx={{ mx: 0.5 }}>
                          {k === "K" ? "+" : "then"}
                        </Typography>
                      )}
                      <Kbd>{keyLabel(k, isMac)}</Kbd>
                    </Fragment>
                  ))}
                </Box>
              </Box>
            ))}
          </tbody>
        </Box>
        <Typography variant="caption" color="text.secondary" component="p" sx={{ mt: 1.5 }}>
          Single-key shortcuts don&apos;t fire while you type in a field.
        </Typography>
      </DialogContent>
    </Dialog>
  );
}

function SignedInPalette({ me }: { readonly me: Me }) {
  const router = useRouter();
  const pathname = usePathname();
  const isMac = useIsMac();
  const [open, setOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const titleId = useId();

  useShortcuts(true, {
    onPalette: () => {
      // closes the palette; never opens over another dialog or menu
      if (helpOpen || (!open && modalOpen())) return;
      setOpen((o) => !o);
    },
    onSearch: () => {
      if (open || helpOpen) return;
      if (requestAppsSearch()) return;
      if (pathname !== "/") {
        router.push("/");
        focusWhenPresent(APPS_SEARCH_SELECTOR);
      }
    },
    onGo: (page) => {
      if (open || helpOpen) return;
      router.push(page === "apps" ? "/" : "/credentials");
    },
    onHelp: () => {
      if (!open) setHelpOpen(true);
    },
  });

  return (
    <>
      <ButtonBase
        onClick={() => setOpen(true)}
        aria-label={TRIGGER_LABEL}
        aria-haspopup="dialog"
        aria-keyshortcuts={isMac ? "Meta+K" : "Control+K"}
        sx={{
          display: "flex",
          alignItems: "center",
          gap: 1,
          justifyContent: { xs: "center", md: "flex-start" },
          width: { xs: 36, md: 300 },
          height: 34,
          px: { xs: 0, md: 1.25 },
          borderRadius: 1.5,
          border: { xs: 0, md: 1 },
          borderColor: { md: "divider" },
          bgcolor: { xs: "transparent", md: "action.hover" },
          color: "text.secondary",
          fontSize: 14,
          "&:hover": { borderColor: { md: "text.disabled" }, bgcolor: { xs: "action.hover" } },
          "&.Mui-focusVisible": { outline: "2px solid", outlineColor: "link.main", outlineOffset: 1 },
        }}
      >
        <SearchIcon sx={{ fontSize: 19 }} />
        <Box component="span" sx={{ display: { xs: "none", md: "inline" }, flexGrow: 1, textAlign: "left", whiteSpace: "nowrap" }}>
          Jump to an app or page…
        </Box>
        <Box component="span" aria-hidden sx={{ display: { xs: "none", md: "inline-flex" } }}>
          <Kbd>{isMac ? "⌘K" : "Ctrl K"}</Kbd>
        </Box>
      </ButtonBase>
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        aria-labelledby={titleId}
        fullWidth
        maxWidth="sm"
        {...{ [OWN_DIALOG_ATTR]: "" }}
        sx={{ "& .MuiDialog-container": { alignItems: "flex-start" } }}
        slotProps={{ paper: { sx: { mt: { xs: 2, sm: "12vh" }, mx: { xs: 1, sm: 4 }, width: { xs: "calc(100% - 16px)" } } } }}
      >
        <Box id={titleId} sx={visuallyHidden}>
          {TRIGGER_LABEL}
        </Box>
        {open && <PaletteBody me={me} onClose={() => setOpen(false)} />}
      </Dialog>
      <ShortcutsHelp open={helpOpen} onClose={() => setHelpOpen(false)} />
    </>
  );
}

/** The top bar's jump button, the ⌘K palette and the shortcuts: only for a
 *  signed-in user. */
export default function CommandPalette() {
  const { data: me } = useMe();
  if (!me) return null;
  return <SignedInPalette me={me} />;
}
