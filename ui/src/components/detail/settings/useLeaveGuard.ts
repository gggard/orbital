"use client";

import { useEffect, useRef, useState } from "react";
import { leavingTarget, setLeaveGuard } from "./leaveGuard";

/** While `dirty`, asks before leaving (see leaveGuard.ts). Returns the state of
 *  the "Discard unsaved changes?" dialog: `confirm` discards and goes on. */
export function useLeaveGuard(dirty: boolean, discard: () => void) {
  const [pending, setPending] = useState<(() => void) | null>(null);
  const bypass = useRef(false);

  useEffect(() => {
    if (!dirty) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      // older browsers want a returnValue to show their dialog
      e.returnValue = "";
    };
    const onClick = (e: MouseEvent) => {
      // a modified click opens a new tab or window: nothing is lost
      if (bypass.current || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const el = leavingTarget(e.target);
      if (!el) return;
      e.preventDefault();
      e.stopPropagation();
      setPending(() => () => {
        bypass.current = true;
        try {
          el.click();
        } finally {
          bypass.current = false;
        }
      });
    };
    setLeaveGuard((proceed) => setPending(() => proceed));
    window.addEventListener("beforeunload", onBeforeUnload);
    document.addEventListener("click", onClick, true);
    return () => {
      setLeaveGuard(null);
      window.removeEventListener("beforeunload", onBeforeUnload);
      document.removeEventListener("click", onClick, true);
    };
  }, [dirty]);

  return {
    open: pending !== null,
    cancel: () => setPending(null),
    confirm: () => {
      const proceed = pending;
      setPending(null);
      discard();
      proceed?.();
    },
  };
}
