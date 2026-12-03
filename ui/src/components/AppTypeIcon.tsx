"use client";

import CodeOutlinedIcon from "@mui/icons-material/CodeOutlined";
import PublicOutlinedIcon from "@mui/icons-material/PublicOutlined";
import TerminalOutlinedIcon from "@mui/icons-material/TerminalOutlined";
import Tooltip from "@mui/material/Tooltip";
import { APP_TYPE_LABELS } from "@/lib/pythonApps";
import type { AppType } from "@/lib/types";

const ICONS = {
  streamlit: TerminalOutlinedIcon,
  python: CodeOutlinedIcon,
  static: PublicOutlinedIcon,
} as const;

/** Small icon distinguishing the app types: a Streamlit app, a Python web
 * app started by its own command, a static site (served files). */
export default function AppTypeIcon({
  appType,
  fontSize = 16,
}: {
  readonly appType: AppType;
  readonly fontSize?: number;
}) {
  const Icon = ICONS[appType] ?? TerminalOutlinedIcon;
  return (
    <Tooltip title={APP_TYPE_LABELS[appType]}>
      <Icon sx={{ fontSize, color: "text.secondary" }} />
    </Tooltip>
  );
}
