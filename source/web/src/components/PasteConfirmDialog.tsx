import { useEffect, useRef } from "react";

export interface PasteConfirmDialogProps {
  text: string;
  note?: string;
  onAccept: () => void;
  onCancel: () => void;
}

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function PasteConfirmDialog({
  text,
  note,
  onAccept,
  onCancel,
}: PasteConfirmDialogProps) {
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const scrollBoxRef = useRef<HTMLPreElement | null>(null);

  useEffect(() => {
    if (scrollBoxRef.current) {
      scrollBoxRef.current.focus();
    } else {
      dialogRef.current?.focus();
    }
  }, []);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        onCancel();
        return;
      }
      // Enter accepts, like clicking "Yes, paste it". Shift+Enter does nothing special.
      // On a focused button, Enter presses that button instead (so Enter on "No" still cancels).
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        const active = document.activeElement as HTMLElement | null;
        if (active && active.tagName === "BUTTON") return;
        e.preventDefault();
        e.stopPropagation();
        onAccept();
        return;
      }
      if (e.key === "Tab") {
        const container = dialogRef.current;
        if (!container) return;
        const focusables = Array.from(
          container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)
        ).filter((el) => !el.hasAttribute("disabled"));
        if (focusables.length === 0) {
          e.preventDefault();
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement as HTMLElement | null;
        if (e.shiftKey) {
          if (!active || active === first || !container.contains(active)) {
            e.preventDefault();
            last.focus();
          }
        } else if (!active || active === last || !container.contains(active)) {
          e.preventDefault();
          first.focus();
        }
      }
    };

    document.addEventListener("keydown", handleKeyDown, true);
    return () => document.removeEventListener("keydown", handleKeyDown, true);
  }, [onCancel, onAccept]);

  return (
    <div className="modal-backdrop">
      <div
        ref={dialogRef}
        className="modal-dialog card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="paste-dialog-title"
        aria-describedby="paste-dialog-desc"
        tabIndex={-1}
      >
        <h2 id="paste-dialog-title">Check what you are pasting</h2>
        <p id="paste-dialog-desc" className="paste-dialog-desc">
          {note ?? "This text will become part of your request. Read all of it before you accept."}
        </p>

        <pre
          ref={scrollBoxRef}
          className="paste-preview-box"
          tabIndex={0}
          aria-label="Cleaned pasted text"
        >
          {text}
        </pre>

        <p className="paste-disabled-reason">Press Enter to paste, Esc to cancel.</p>

        <div className="modal-actions">
          <button
            type="button"
            className="btn btn-primary"
            onClick={onAccept}
          >
            Yes, paste it
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={onCancel}
          >
            No, do not paste it
          </button>
        </div>
      </div>
    </div>
  );
}
