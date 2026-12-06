"use client";

import Box from "@mui/material/Box";
import ButtonBase from "@mui/material/ButtonBase";
import { useEffect, useState } from "react";
import { type SectionId, SECTIONS } from "./form";

/** The section's element id (an anchor: /apps/<id>#settings-deploys). */
export const sectionAnchor = (id: SectionId) => `settings-${id}`;

/** The section in view: the first one whose top is in the upper part of the
 *  viewport, as an IntersectionObserver reports it; the first until then. */
export function useActiveSection(ids: readonly SectionId[]): [SectionId, (id: SectionId) => void] {
  const [active, setActive] = useState<SectionId>(ids[0]);
  const key = ids.join(",");
  useEffect(() => {
    if (typeof IntersectionObserver === "undefined") return;
    const visible = new Map<string, boolean>();
    const observer = new IntersectionObserver(
      (entries) => {
        for (const e of entries) visible.set(e.target.id, e.isIntersecting);
        const first = ids.find((id) => visible.get(sectionAnchor(id)));
        if (first) setActive(first);
      },
      // below the sticky top bar, the upper 40% of the window
      { rootMargin: "-56px 0px -60% 0px" },
    );
    for (const id of ids) {
      const el = document.getElementById(sectionAnchor(id));
      if (el) observer.observe(el);
    }
    return () => observer.disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- ids by value
  }, [key]);
  return [active, setActive];
}

/** The sticky list of sections at the left (a row above them on phones). */
/** A nav item's text colour: the danger zone's is red, the current one's
 * the text colour, the others' secondary. */
function navColor(danger: boolean, current: boolean): string {
  if (danger) return "error.main";
  return current ? "text.primary" : "text.secondary";
}

export default function SectionNav({ ids }: Readonly<{ ids: readonly SectionId[] }>) {
  const [active, setActive] = useActiveSection(ids);
  const go = (id: SectionId) => {
    setActive(id);
    const el = document.getElementById(sectionAnchor(id));
    el?.scrollIntoView?.({ behavior: "smooth", block: "start" });
    // the heading takes the focus, for keyboard and screen reader users
    el?.querySelector<HTMLElement>("h2")?.focus({ preventScroll: true });
    history.replaceState(null, "", `#${sectionAnchor(id)}`);
  };
  return (
    <Box
      component="nav"
      aria-label="Settings sections"
      sx={{
        position: "sticky",
        top: { xs: 48, md: 72 },
        zIndex: 2,
        alignSelf: "flex-start",
        bgcolor: { xs: "background.default", md: "transparent" },
        py: { xs: 1, md: 0 },
        mx: { xs: -2, md: 0 },
        px: { xs: 2, md: 0 },
        overflowX: { xs: "auto", md: "visible" },
      }}
    >
      <Box
        component="ul"
        sx={{
          listStyle: "none",
          m: 0,
          p: 0,
          display: "flex",
          flexDirection: { xs: "row", md: "column" },
          gap: 0.5,
        }}
      >
        {SECTIONS.filter((s) => ids.includes(s.id)).map((s) => {
          const current = s.id === active;
          return (
            <li key={s.id}>
              <ButtonBase
                component="a"
                href={`#${sectionAnchor(s.id)}`}
                aria-current={current ? "location" : undefined}
                onClick={(e: React.MouseEvent) => {
                  e.preventDefault();
                  go(s.id);
                }}
                sx={{
                  display: "block",
                  whiteSpace: "nowrap",
                  textAlign: "left",
                  width: { md: "100%" },
                  px: 1.5,
                  py: 0.75,
                  borderRadius: 1,
                  typography: "body2",
                  fontWeight: current ? 600 : 400,
                  color: navColor(s.id === "danger", current),
                  bgcolor: current ? "action.selected" : "transparent",
                  "&:hover": { bgcolor: "action.hover" },
                  "&.Mui-focusVisible": { outline: 2, outlineColor: "primary.main", outlineOffset: 1 },
                }}
              >
                {s.title}
              </ButtonBase>
            </li>
          );
        })}
      </Box>
    </Box>
  );
}
