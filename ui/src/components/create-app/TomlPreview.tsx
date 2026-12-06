"use client";

import CheckIcon from "@mui/icons-material/Check";
import ContentCopyIcon from "@mui/icons-material/ContentCopy";
import Box from "@mui/material/Box";
import Button from "@mui/material/Button";
import Collapse from "@mui/material/Collapse";
import Link from "@mui/material/Link";
import Typography from "@mui/material/Typography";
import { useState } from "react";
import { mono } from "@/theme";

/** "Same as orbital apply with this orbital.toml": the link that toggles it. */
export function TomlLink({
  open,
  onToggle,
}: Readonly<{ open: boolean; onToggle: () => void }>) {
  return (
    <Typography variant="body2" color="text.secondary">
      Same as <code style={{ fontFamily: mono }}>orbital apply</code> with this{" "}
      <Link
        component="button"
        type="button"
        variant="body2"
        onClick={onToggle}
        aria-expanded={open}
        aria-controls="new-app-toml"
        sx={{ verticalAlign: "baseline" }}
      >
        orbital.toml
      </Link>
    </Typography>
  );
}

/** The equivalent orbital.toml, copyable (issue #406). */
export function TomlPreview({ open, toml }: Readonly<{ open: boolean; toml: string }>) {
  const [copied, setCopied] = useState(false);
  return (
    <Collapse
      in={open}
      unmountOnExit
      // it opens at the end of the scrolled content, under the fold
      onEntered={(node: HTMLElement) => node.scrollIntoView?.({ block: "nearest" })}
    >
      <Box
        id="new-app-toml"
        sx={{ position: "relative", mt: 2, borderRadius: 2, bgcolor: "action.hover", p: 1.5 }}
      >
        <Box
          component="pre"
          aria-label="orbital.toml"
          sx={{
            m: 0,
            pr: 10,
            fontFamily: mono,
            fontSize: "0.8rem",
            whiteSpace: "pre-wrap",
            overflowWrap: "anywhere",
          }}
        >
          {toml}
        </Box>
        <Button
          size="small"
          variant="outlined"
          startIcon={copied ? <CheckIcon /> : <ContentCopyIcon />}
          sx={{ position: "absolute", top: 8, right: 8 }}
          onClick={() => {
            void navigator.clipboard?.writeText(toml);
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
          }}
        >
          {copied ? "Copied" : "Copy"}
        </Button>
      </Box>
    </Collapse>
  );
}
