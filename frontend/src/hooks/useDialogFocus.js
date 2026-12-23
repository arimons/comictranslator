import { useEffect, useRef } from "react";

const FOCUSABLE = "button, input, select, textarea, summary, a[href], [tabindex]:not([tabindex='-1'])";

// 창이 열리면 초점을 창 안으로 옮기고, Tab이 창 밖으로 나가지 않게 하고, 닫히면 원래 자리로 돌려준다.
export default function useDialogFocus(open) {
  const dialogRef = useRef(null);
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!open || !dialog) return undefined;
    const previous = document.activeElement;
    dialog.tabIndex = -1;
    dialog.focus({ preventScroll: true });
    const onKeyDown = (event) => {
      if (event.key !== "Tab") return;
      const items = Array.from(dialog.querySelectorAll(FOCUSABLE)).filter((node) => !node.disabled && node.getClientRects().length);
      if (!items.length) { event.preventDefault(); return; }
      const active = document.activeElement;
      const outside = active === dialog || !dialog.contains(active);
      if (event.shiftKey && (outside || active === items[0])) { event.preventDefault(); items.at(-1).focus(); }
      else if (!event.shiftKey && (outside || active === items.at(-1))) { event.preventDefault(); items[0].focus(); }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      if (previous?.isConnected) previous.focus({ preventScroll: true });
    };
  }, [open]);
  return dialogRef;
}
