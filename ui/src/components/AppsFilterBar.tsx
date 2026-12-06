"use client";

import ArrowDropDownIcon from "@mui/icons-material/ArrowDropDown";
import CheckIcon from "@mui/icons-material/Check";
import CloseIcon from "@mui/icons-material/Close";
import SearchIcon from "@mui/icons-material/Search";
import Button from "@mui/material/Button";
import Divider from "@mui/material/Divider";
import IconButton from "@mui/material/IconButton";
import InputAdornment from "@mui/material/InputAdornment";
import ListItemIcon from "@mui/material/ListItemIcon";
import ListItemText from "@mui/material/ListItemText";
import Menu from "@mui/material/Menu";
import MenuItem from "@mui/material/MenuItem";
import Stack from "@mui/material/Stack";
import TextField from "@mui/material/TextField";
import Typography from "@mui/material/Typography";
import { useId, useMemo, useState } from "react";
import FleetHealthStrip from "@/components/FleetHealthStrip";
import { SORT_LABEL, type Category, type SortKey } from "@/lib/appsOverview";
import type { AdminAppOut, AppState } from "@/lib/types";

export interface AppsFilter {
  search: string;
  states: AppState[];
  owners: string[];
  tags: string[];
}

export const EMPTY_FILTER: AppsFilter = { search: "", states: [], owners: [], tags: [] };

export function filterCount(filter: AppsFilter): number {
  return (
    (filter.search ? 1 : 0) + filter.states.length + filter.owners.length + filter.tags.length
  );
}

/** The apps `filter` keeps: the search matches a slug, repository or tag;
 * each list matches any of its entries; the lists combine with AND. */
export function applyFilter(apps: AdminAppOut[], filter: AppsFilter): AdminAppOut[] {
  const needle = filter.search.trim().toLowerCase();
  return apps.filter((app) => {
    if (
      needle &&
      !app.slug.toLowerCase().includes(needle) &&
      !app.repo_url.toLowerCase().includes(needle) &&
      !app.tags.some((t) => t.toLowerCase().includes(needle))
    )
      return false;
    if (filter.states.length && !filter.states.includes(app.state)) return false;
    if (filter.owners.length && !app.owner_groups.some((g) => filter.owners.includes(g)))
      return false;
    if (filter.tags.length && !app.tags.some((t) => filter.tags.includes(t))) return false;
    return true;
  });
}

/** A dropdown button over a menu: `Owner: any ▾`. With `multiple`, each item
 * toggles and the menu stays open; otherwise picking closes it. */
function MenuButton({
  label,
  summary,
  options,
  selected,
  onToggle,
  onClear,
  multiple,
  emptyText,
  hideLabel,
}: {
  readonly label: string;
  readonly hideLabel?: boolean;
  readonly summary: string;
  readonly options: { value: string; label: string }[];
  readonly selected: string[];
  readonly onToggle: (value: string) => void;
  readonly onClear?: () => void;
  readonly multiple?: boolean;
  readonly emptyText?: string;
}) {
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  const id = useId();
  return (
    <>
      <Button
        variant="outlined"
        endIcon={<ArrowDropDownIcon />}
        onClick={(e) => setAnchor(e.currentTarget)}
        aria-haspopup="menu"
        aria-expanded={anchor ? "true" : undefined}
        aria-controls={anchor ? id : undefined}
        aria-label={hideLabel ? `${label}: ${summary}` : undefined}
        sx={{ whiteSpace: "nowrap", flexShrink: 0, fontWeight: 500, height: 40 }}
      >
        {hideLabel ? summary : `${label}: ${summary}`}
      </Button>
      <Menu
        id={id}
        anchorEl={anchor}
        open={!!anchor}
        onClose={() => setAnchor(null)}
        slotProps={{ paper: { sx: { maxHeight: 360, minWidth: 200 } } }}
      >
        {multiple && onClear && (
          <MenuItem
            selected={selected.length === 0}
            onClick={() => {
              onClear();
              setAnchor(null);
            }}
          >
            <ListItemIcon>{selected.length === 0 && <CheckIcon fontSize="small" />}</ListItemIcon>
            <ListItemText>Any</ListItemText>
          </MenuItem>
        )}
        {multiple && onClear && options.length > 0 && <Divider />}
        {options.length === 0 && emptyText && (
          <MenuItem disabled>
            <ListItemText>{emptyText}</ListItemText>
          </MenuItem>
        )}
        {options.map((o) => {
          const on = selected.includes(o.value);
          return (
            <MenuItem
              key={o.value}
              selected={on}
              role={multiple ? "menuitemcheckbox" : "menuitemradio"}
              aria-checked={on}
              onClick={() => {
                onToggle(o.value);
                if (!multiple) setAnchor(null);
              }}
            >
              <ListItemIcon>{on && <CheckIcon fontSize="small" />}</ListItemIcon>
              <ListItemText>{o.label}</ListItemText>
            </MenuItem>
          );
        })}
      </Menu>
    </>
  );
}

function summarize(selected: string[]): string {
  if (selected.length === 0) return "any";
  if (selected.length === 1) return selected[0];
  return `${selected.length} selected`;
}

const toggled = (list: string[], value: string) =>
  list.includes(value) ? list.filter((v) => v !== value) : [...list, value];

/**
 * The overview's one filter row (UI-SPEC §3.1): an always-visible search,
 * the segmented state filter with counts, Owner and Tags dropdowns and the
 * sort. Owner and tag options come from the loaded apps, so none matches
 * nothing; a selected one that no app has any more is still listed, so it
 * can be cleared.
 */
export default function AppsFilterBar({
  apps,
  search,
  onSearch,
  counts,
  category,
  onCategory,
  owners,
  onOwners,
  tags,
  onTags,
  sort,
  sortOptions,
  onSort,
}: {
  readonly apps: AdminAppOut[];
  readonly search: string;
  readonly onSearch: (search: string) => void;
  readonly counts: Record<Category | "all", number>;
  readonly category: Category | null;
  readonly onCategory: (category: Category | null) => void;
  readonly owners: string[];
  readonly onOwners: (owners: string[]) => void;
  readonly tags: string[];
  readonly onTags: (tags: string[]) => void;
  readonly sort: SortKey;
  readonly sortOptions: readonly SortKey[];
  readonly onSort: (sort: SortKey) => void;
}) {
  const options = (values: string[], selected: string[]) =>
    [...new Set([...values, ...selected])]
      .sort((a, b) => a.localeCompare(b))
      .map((v) => ({ value: v, label: v }));
  const ownerOptions = useMemo(
    () => options(apps.flatMap((a) => a.owner_groups), owners),
    [apps, owners],
  );
  const tagOptions = useMemo(() => options(apps.flatMap((a) => a.tags), tags), [apps, tags]);

  return (
    <Stack
      direction="row"
      spacing={1.5}
      useFlexGap
      sx={{ flexWrap: "wrap", alignItems: "center", mb: 3 }}
    >
      <TextField
        size="small"
        placeholder="Name, repo or tag"
        value={search}
        onChange={(e) => onSearch(e.target.value)}
        sx={{ flex: "1 1 160px", maxWidth: { md: 300 } }}
        slotProps={{
          htmlInput: {
            "aria-label": "Filter apps by name, repository or tag",
            // the `/` shortcut focuses it (lib/shortcuts.ts)
            "data-shortcut": "apps-search",
            "aria-keyshortcuts": "/",
          },
          input: {
            sx: { height: 40 },
            startAdornment: (
              <InputAdornment position="start">
                <SearchIcon fontSize="small" />
              </InputAdornment>
            ),
            endAdornment: search && (
              <InputAdornment position="end">
                <IconButton size="small" aria-label="Clear search" onClick={() => onSearch("")}>
                  <CloseIcon fontSize="inherit" />
                </IconButton>
              </InputAdornment>
            ),
          },
        }}
      />
      <FleetHealthStrip counts={counts} value={category} onChange={onCategory} />
      <MenuButton
        label="Owner"
        summary={summarize(owners)}
        options={ownerOptions}
        selected={owners}
        multiple
        emptyText="No owner groups"
        onToggle={(v) => onOwners(toggled(owners, v))}
        onClear={() => onOwners([])}
      />
      <MenuButton
        label="Tags"
        summary={summarize(tags)}
        options={tagOptions}
        selected={tags}
        multiple
        emptyText="No tags"
        onToggle={(v) => onTags(toggled(tags, v))}
        onClear={() => onTags([])}
      />
      <Stack direction="row" spacing={1} sx={{ alignItems: "center", ml: "auto" }}>
        <Typography variant="body2" color="text.secondary" aria-hidden>
          Sort
        </Typography>
        <MenuButton
          label="Sort"
          hideLabel
          summary={SORT_LABEL[sort]}
          options={sortOptions.map((s) => ({ value: s, label: SORT_LABEL[s] }))}
          selected={[sort]}
          onToggle={(v) => onSort(v as SortKey)}
        />
      </Stack>
    </Stack>
  );
}
