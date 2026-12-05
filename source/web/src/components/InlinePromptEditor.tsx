import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ClipboardEvent,
  type DragEvent,
  type KeyboardEvent,
} from "react";
import {
  MAX_ATTACHMENTS,
  MAX_PROMPT_CHARS,
  PROMPT_CHAR_WARN_THRESHOLD,
  PASTE_DISPLAY_PREFIX,
  applyComposerTextEdit,
  buildDisplayTextWithPastes,
  buildWireTextWithPastes,
  cleanPastedText,
  hasLiteralPasteTag,
  insertPasteRange,
  removePasteRange,
} from "../state";
import type { PasteRange } from "../types";
import { renderHighlightedPromptText } from "./ComposerPanel";
import { PasteConfirmDialog } from "./PasteConfirmDialog";

export interface InlinePromptEditorProps {
  initialText: string;
  initialPastes?: PasteRange[];
  attachmentsCount: number;
  disabledReason: string | null;
  onCancel: () => void;
  onSend: (wireText: string, displayText: string) => boolean;
}

interface PendingPaste {
  text: string;
  start: number;
  end: number;
}

export function InlinePromptEditor({
  initialText,
  initialPastes = [],
  attachmentsCount,
  disabledReason,
  onCancel,
  onSend,
}: InlinePromptEditorProps) {
  const [text, setText] = useState(initialText);
  const [pastes, setPastes] = useState<PasteRange[]>(initialPastes);
  const nextPasteNumRef = useRef(initialPastes.length + 1);
  const [pendingPaste, setPendingPaste] = useState<PendingPaste | null>(null);
  const [error, setError] = useState<string | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const backdropRef = useRef<HTMLDivElement | null>(null);

  const isDisabled = disabledReason !== null;
  const wireTextPreview = buildWireTextWithPastes(text, pastes);
  const charCount = wireTextPreview.length;
  const isOverLimit = charCount > MAX_PROMPT_CHARS;

  const syncBackdropScroll = () => {
    if (backdropRef.current && textareaRef.current) {
      backdropRef.current.scrollTop = textareaRef.current.scrollTop;
    }
  };

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    const focusAtEnd = () => {
      if (el.disabled) return;
      el.focus({ preventScroll: true });
      const end = el.value.length;
      el.setSelectionRange(end, end);
      syncBackdropScroll();
    };
    focusAtEnd();
    const frame = window.requestAnimationFrame(() => {
      if (!el.disabled && document.activeElement !== el) {
        focusAtEnd();
      }
    });
    return () => window.cancelAnimationFrame(frame);
  }, []);

  useEffect(() => {
    if (isDisabled && pendingPaste !== null) {
      setPendingPaste(null);
    }
  }, [isDisabled, pendingPaste]);

  useLayoutEffect(() => {
    syncBackdropScroll();
    const frame = window.requestAnimationFrame(syncBackdropScroll);
    return () => window.cancelAnimationFrame(frame);
  }, [text]);

  const handleTextChange = (nextRaw: string) => {
    const edited = applyComposerTextEdit(text, nextRaw, pastes);
    setText(edited.text);
    setPastes(edited.pastes);
    if (error !== null) setError(null);
  };

  const openPasteDialog = (rawText: string, start: number, end: number) => {
    if (!rawText) return;
    const cleaned = cleanPastedText(rawText);
    if (!cleaned) return;
    const selStart = Math.max(0, Math.min(start, end, text.length));
    const selEnd = Math.max(selStart, Math.min(Math.max(start, end), text.length));
    const simulated = insertPasteRange(text, pastes, "_preview", cleaned, selStart, selEnd);
    const resultingLength = buildWireTextWithPastes(simulated.text, simulated.pastes).length;
    if (resultingLength > MAX_PROMPT_CHARS) {
      setError("This is too long to paste. Attach it as a file instead.");
      return;
    }
    setError(null);
    setPendingPaste({ text: cleaned, start: selStart, end: selEnd });
  };

  const handlePaste = (e: ClipboardEvent<HTMLTextAreaElement>) => {
    e.preventDefault();
    if (isDisabled) return;
    const pasted = e.clipboardData.getData("text/plain");
    if (!pasted) return;
    const el = textareaRef.current;
    const start = el ? el.selectionStart : text.length;
    const end = el ? el.selectionEnd : text.length;
    openPasteDialog(pasted, start, end);
  };

  const handleDrop = (e: DragEvent<HTMLTextAreaElement>) => {
    e.preventDefault();
    if (isDisabled) return;
    const dropped = e.dataTransfer.getData("text/plain");
    if (!dropped) return;
    const el = textareaRef.current;
    const start = el ? el.selectionStart : text.length;
    const end = el ? el.selectionEnd : text.length;
    openPasteDialog(dropped, start, end);
  };

  const handleAcceptPaste = () => {
    if (!pendingPaste || isDisabled) {
      setPendingPaste(null);
      return;
    }
    const { text: cleaned, start, end } = pendingPaste;
    const clampedStart = Math.min(start, text.length);
    const clampedEnd = Math.min(Math.max(end, clampedStart), text.length);
    const hits = pastes.filter(
      (b) => b.end > b.start && b.start <= clampedEnd && b.end >= clampedStart
    );
    const regionStart = Math.min(clampedStart, ...hits.map((b) => b.start));
    const markerSpans = hits
      .filter((b) => text.slice(b.start, b.end).startsWith(PASTE_DISPLAY_PREFIX))
      .map((b) => [b.start, Math.min(b.start + PASTE_DISPLAY_PREFIX.length, b.end)] as const);
    let keptBeforeLen = 0;
    for (let i = regionStart; i < clampedStart; i += 1) {
      if (!markerSpans.some(([ms, me]) => i >= ms && i < me)) keptBeforeLen += 1;
    }
    const nextCaretPos =
      regionStart + PASTE_DISPLAY_PREFIX.length + keptBeforeLen + cleaned.length;

    const inserted = insertPasteRange(
      text,
      pastes,
      `edit-paste-${nextPasteNumRef.current++}`,
      cleaned,
      clampedStart,
      clampedEnd
    );
    setText(inserted.text);
    setPastes(inserted.pastes);
    setPendingPaste(null);

    window.requestAnimationFrame(() => {
      if (textareaRef.current) {
        textareaRef.current.focus();
        textareaRef.current.setSelectionRange(nextCaretPos, nextCaretPos);
      }
    });
  };

  const handleCancelPaste = () => {
    const saved = pendingPaste;
    setPendingPaste(null);
    window.requestAnimationFrame(() => {
      if (textareaRef.current) {
        textareaRef.current.focus();
        if (saved) {
          const clampedStart = Math.min(saved.start, text.length);
          const clampedEnd = Math.min(Math.max(saved.end, clampedStart), text.length);
          textareaRef.current.setSelectionRange(clampedStart, clampedEnd);
        }
      }
    });
  };

  const handleSendClick = () => {
    if (isDisabled) return;
    if (!text.trim()) {
      setError(
        attachmentsCount > 0
          ? "Say what this document is and what you want done with it."
          : "Describe what you want to do before running."
      );
      return;
    }
    if (hasLiteralPasteTag(text)) {
      setError("Remove the text <paste> from your request.");
      return;
    }
    const wireText = buildWireTextWithPastes(text, pastes);
    if (wireText.length > MAX_PROMPT_CHARS) {
      setError(
        `Request text exceeds the ${MAX_PROMPT_CHARS.toLocaleString()}-character limit.`
      );
      return;
    }
    if (attachmentsCount > MAX_ATTACHMENTS) {
      setError(`At most ${MAX_ATTACHMENTS} attached files are allowed.`);
      return;
    }
    setError(null);
    const displayText = buildDisplayTextWithPastes(text, pastes).trim() || wireText.trim();
    onSend(wireText, displayText);
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (pendingPaste) {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
      } else if (e.key === "Escape") {
        e.preventDefault();
        handleCancelPaste();
      }
      return;
    }
    if (
      (e.key === "Backspace" || e.key === "Delete") &&
      pastes.length > 0 &&
      !isDisabled
    ) {
      const el = textareaRef.current;
      if (el && el.selectionStart === el.selectionEnd) {
        const caret = el.selectionStart;
        const target = pastes.find((p) =>
          e.key === "Backspace"
            ? caret > p.start && caret <= p.start + PASTE_DISPLAY_PREFIX.length
            : caret >= p.start && caret < p.start + PASTE_DISPLAY_PREFIX.length
        );
        if (target) {
          e.preventDefault();
          const removed = removePasteRange(text, pastes, target.id);
          setText(removed.text);
          setPastes(removed.pastes);
          window.requestAnimationFrame(() => {
            if (textareaRef.current) {
              textareaRef.current.focus();
              textareaRef.current.setSelectionRange(target.start, target.start);
            }
          });
          return;
        }
      }
    }
    if (e.key === "Escape") {
      e.preventDefault();
      onCancel();
      return;
    }
    if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
    e.preventDefault();
    handleSendClick();
  };

  return (
    <div className="kibo-user-edit-wrap">
      <div
        className={
          isOverLimit
            ? "kibo-user-bubble kibo-user-bubble-editing is-over-limit"
            : "kibo-user-bubble kibo-user-bubble-editing"
        }
        onMouseDown={(e) => {
          if (e.target !== textareaRef.current && !isDisabled) {
            e.preventDefault();
            textareaRef.current?.focus({ preventScroll: true });
          }
        }}
      >
        <div className="kibo-user-edit-grid">
          <div className="kibo-user-edit-sizer" aria-hidden="true">
            {(text || "Edit your request") + (text.endsWith("\n") ? " " : "")}
          </div>
          {pastes.length > 0 ? (
            <div
              ref={backdropRef}
              className="kibo-prompt-backdrop kibo-user-edit-backdrop"
              aria-hidden="true"
            >
              {renderHighlightedPromptText(text, pastes)}
              {" "}
            </div>
          ) : null}
          <textarea
            ref={textareaRef}
            className={
              pastes.length > 0
                ? "kibo-user-edit-input kibo-user-edit-input-overlay"
                : "kibo-user-edit-input"
            }
            aria-label="Edit your prompt"
            autoFocus={!isDisabled}
            rows={1}
            value={text}
            disabled={isDisabled}
            placeholder="Edit your request"
            onChange={(e) => handleTextChange(e.target.value)}
            onKeyDown={handleKeyDown}
            onKeyUp={syncBackdropScroll}
            onScroll={syncBackdropScroll}
            onPaste={handlePaste}
            onDrop={handleDrop}
          />
        </div>
      </div>

      {disabledReason ? (
        <p className="disabled-reason kibo-user-edit-status" role="status">
          Disabled: {disabledReason}
        </p>
      ) : null}

      {error ? (
        <p className="inline-error kibo-user-edit-error" role="alert">
          {error}
        </p>
      ) : null}

      <div className="kibo-user-edit-footer">
        {charCount >= PROMPT_CHAR_WARN_THRESHOLD ? (
          <div className="kibo-composer-limits" aria-live="polite">
            <span className="inline-count-over">
              {charCount.toLocaleString()} / {MAX_PROMPT_CHARS.toLocaleString()} chars
            </span>
          </div>
        ) : null}
        <div className="kibo-user-edit-actions">
          <button type="button" className="kibo-user-edit-btn" onClick={onCancel}>
            Cancel
          </button>
          <button
            type="button"
            className="kibo-user-edit-btn kibo-user-edit-send"
            disabled={isDisabled}
            title={disabledReason ?? undefined}
            onClick={handleSendClick}
          >
            Send
          </button>
        </div>
      </div>

      {pendingPaste ? (
        <PasteConfirmDialog
          text={pendingPaste.text}
          onAccept={handleAcceptPaste}
          onCancel={handleCancelPaste}
        />
      ) : null}
    </div>
  );
}
