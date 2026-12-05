import {
  Fragment,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ChangeEvent,
  type ClipboardEvent,
  type DragEvent,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import {
  MAX_ATTACHMENTS,
  MAX_DOC_BYTES,
  MAX_PROMPT_CHARS,
  PROMPT_CHAR_WARN_THRESHOLD,
  PASTE_DISPLAY_PREFIX,
  PASTE_DISPLAY_TAG,
  buildDocAttachments,
  buildWireTextWithPastes,
  chainDisplayName,
  cleanPastedText,
  hasLiteralPasteTag,
  insertPasteRange,
  isExchangeOptionAvailable,
  isRpcOptionAvailable,
  isSearchOptionAvailable,
} from "../state";
import type {
  DocAttachment,
  ExchangeOption,
  ModelOption,
  PasteRange,
  ProviderOption,
  ReaderChoice,
  SearchOption,
  WireAttachment,
} from "../types";
import { PasteConfirmDialog } from "./PasteConfirmDialog";
import { WarnCard } from "./WarnCard";

export type ComposerSection = "rpc" | "exchange" | "models" | "localModel" | "cloudModel" | "search" | "reader" | "preview";

export interface ComposerPanelProps {
  text: string;
  pastes: PasteRange[];
  docs: DocAttachment[];
  reader: ReaderChoice;
  preview: boolean;
  askBeforeEvery: boolean;
  cloudReaderAvailable: boolean;
  rpcOptions: ProviderOption[];
  selectedRpc: string | null;
  rpcVerify: boolean;
  torOn?: boolean;
  /** Set when the app found that Helios cannot run on this computer: the reason, shown when ticked. */
  heliosProblem?: string;
  walletChainId: number | null;
  modelOptions: ModelOption[];
  selectedModel: string | null;
  selectedCloudModel: string | null;
  exchangeOptions: ExchangeOption[];
  selectedExchange: string | null;
  searchOptions: SearchOption[];
  selectedSearch: string | null;
  error: string | null;
  disabledReason: string | null;
  runActive: boolean;
  canStop: boolean;
  stopRequested: boolean;
  mode?: "chat" | "settings";
  /** Settings mode only: which pickers this tab shows (all when omitted). Each setting lives in one tab. */
  sections?: ComposerSection[];
  onTextChange: (text: string) => void;
  onAcceptPaste: (text: string, start: number, end: number) => void;
  onRemovePaste: (id: string) => void;
  onReaderChange: (reader: ReaderChoice) => void;
  onPreviewChange: (preview: boolean) => void;
  onRpcChange: (rpc: string) => void;
  onRpcVerifyChange: (rpcVerify: boolean) => void;
  onModelChange: (model: string) => void;
  onCloudModelChange: (cloudModel: string) => void;
  onExchangeChange: (exchange: string) => void;
  onSearchChange: (search: string) => void;
  onAddDoc: (doc: Omit<DocAttachment, "id" | "label">) => void;
  onRemoveDoc: (id: string) => void;
  onError: (error: string | null) => void;
  onRun: (
    wireText: string,
    attachments: WireAttachment[],
    reader: ReaderChoice,
    preview: boolean,
    rpc: string | null,
    model: string | null,
    cloudModel: string | null,
    rpcVerify?: boolean,
    askBeforeEvery?: boolean,
    exchange?: string | null,
    search?: string | null
  ) => void;
  onStop: () => void;
  onStartOver?: () => void;
  /** Shown right above the prompt box, inside its container (same width), e.g. the Permit2 expiry picker. */
  aboveComposer?: ReactNode;
}

interface PendingPaste {
  text: string;
  start: number;
  end: number;
}

const EXT_TO_MIME: Array<[string, string]> = [
  [".txt", "text/plain"],
  [".csv", "text/csv"],
  [".pdf", "application/pdf"],
  [".png", "image/png"],
  [".jpg", "image/jpeg"],
  [".jpeg", "image/jpeg"],
];

function inferDocMime(file: File): string | null {
  const lowerName = file.name.toLowerCase();
  const matched = EXT_TO_MIME.find(([ext]) => lowerName.endsWith(ext));
  if (!matched) return null;
  const expectedMime = matched[1];
  const rawType = file.type.split(";")[0]?.trim().toLowerCase() ?? "";
  if (rawType && rawType !== expectedMime) {
    return null;
  }
  return expectedMime;
}

function bytesToBase64(bytes: Uint8Array): string {
  const chunkSize = 0x8000;
  const parts: string[] = [];
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const slice = bytes.subarray(i, i + chunkSize);
    parts.push(String.fromCharCode.apply(null, Array.from(slice)));
  }
  return btoa(parts.join(""));
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function openDocInNewTab(doc: DocAttachment) {
  try {
    const binary = atob(doc.dataB64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) {
      bytes[i] = binary.charCodeAt(i);
    }
    const blob = new Blob([bytes], { type: doc.mime || "application/octet-stream" });
    const url = URL.createObjectURL(blob);
    window.open(url, "_blank", "noopener,noreferrer");
    window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
  } catch {
    // Ignore malformed base64
  }
}

export function renderHighlightedPromptText(text: string, pastes: PasteRange[]): ReactNode[] {
  const ordered = [...pastes].sort((a, b) => a.start - b.start);
  const parts: ReactNode[] = [];
  let cursor = 0;

  ordered.forEach((p, idx) => {
    const start = Math.max(cursor, Math.min(p.start, text.length));
    const end = Math.max(start, Math.min(p.end, text.length));
    if (start > cursor) {
      parts.push(<Fragment key={`t-${idx}`}>{text.slice(cursor, start)}</Fragment>);
    }
    if (end > start) {
      const span = text.slice(start, end);
      if (span.startsWith(PASTE_DISPLAY_PREFIX)) {
        parts.push(
          <span key={`p-${p.id}-tag`} className="kibo-pasted-tag">
            {PASTE_DISPLAY_TAG}
          </span>
        );
        parts.push(<Fragment key={`p-${p.id}-space`}>{" "}</Fragment>);
        parts.push(
          <span key={`p-${p.id}-body`} className="kibo-pasted-body">
            {span.slice(PASTE_DISPLAY_PREFIX.length)}
          </span>
        );
      } else if (span.startsWith(PASTE_DISPLAY_TAG)) {
        parts.push(
          <span key={`p-${p.id}-tag`} className="kibo-pasted-tag">
            {PASTE_DISPLAY_TAG}
          </span>
        );
        parts.push(
          <span key={`p-${p.id}-body`} className="kibo-pasted-body">
            {span.slice(PASTE_DISPLAY_TAG.length)}
          </span>
        );
      } else {
        parts.push(
          <span key={`p-${p.id}`} className="kibo-pasted-body">
            {span}
          </span>
        );
      }
    }
    cursor = end;
  });

  if (cursor < text.length) {
    parts.push(<Fragment key="t-tail">{text.slice(cursor)}</Fragment>);
  }
  return parts;
}

function formatSearchUnavailableReason(opt: SearchOption): string {
  const raw = opt.reason?.trim() ?? "";
  if (raw === "missing_api_key") {
    return opt.kind === "tavily" || opt.id.toLowerCase().includes("tavily")
      ? "needs TAVILY_API_KEY"
      : "missing API key";
  }
  return raw || "unavailable";
}

export function ComposerPanel({
  text,
  pastes,
  docs,
  reader,
  preview,
  askBeforeEvery,
  cloudReaderAvailable,
  rpcOptions,
  selectedRpc,
  rpcVerify,
  torOn = false,
  heliosProblem,
  walletChainId,
  modelOptions,
  selectedModel,
  selectedCloudModel,
  exchangeOptions,
  selectedExchange,
  searchOptions,
  selectedSearch,
  error,
  disabledReason,
  runActive,
  canStop,
  stopRequested,
  mode = "chat",
  sections,
  onTextChange,
  onAcceptPaste,
  onRemovePaste,
  onReaderChange,
  onPreviewChange,
  onRpcChange,
  onRpcVerifyChange,
  onModelChange,
  onCloudModelChange,
  onExchangeChange,
  onSearchChange,
  onAddDoc,
  onRemoveDoc,
  onError,
  onRun,
  onStop,
  onStartOver,
  aboveComposer,
}: ComposerPanelProps) {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const backdropRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [pendingPaste, setPendingPaste] = useState<PendingPaste | null>(null);
  const [showProviders, setShowProviders] = useState(false);
  // The cloud-reader warning can be closed; it shows again the next time Cloud is chosen.
  const [cloudWarningDismissed, setCloudWarningDismissed] = useState(false);
  useEffect(() => {
    if (reader !== "cloud") setCloudWarningDismissed(false);
  }, [reader]);

  const localModelOptions = modelOptions.filter((o) => o.kind === "local");
  const cloudModelOptions = modelOptions.filter((o) => o.kind === "cloud" || o.kind === "oa");
  const selectedRpcOption =
    rpcOptions.find((o) => o.id === selectedRpc) ?? rpcOptions[0] ?? null;
  const selectedModelOption =
    localModelOptions.find((o) => o.id === selectedModel) ?? localModelOptions[0] ?? null;
  const isRemoteRpcSelected = selectedRpcOption?.kind === "remote";
  // Nodes that cannot serve recent eth_getProof cannot be verified with Helios.
  const heliosPossible = selectedRpcOption?.helios !== false;
  // Why Helios cannot be used right now (shown only as a hover tooltip; the box is greyed out).
  const heliosBlockedReason: string | null = !heliosPossible
    ? "This RPC node does not serve the proofs Helios needs. Choose PublicNode to verify with Helios."
    : torOn
      ? "Helios cannot use Tor. Switch Network to Use my own IP to verify with Helios."
      : heliosProblem
        ? heliosProblem
        : null;
  // The chat box is locked until a wallet is connected; settings pickers only lock while a run is
  // active (choosing an RPC node, models or the document reader does not need a wallet).
  const composerDisabled = mode === "settings" ? runActive : disabledReason !== null;
  const totalAttachments = docs.length;
  const wireTextPreview = buildWireTextWithPastes(text, pastes);
  const charCount = wireTextPreview.length;

  const MIN_PROMPT_HEIGHT_PX = 64;
  const MAX_PROMPT_HEIGHT_PX = 220;
  const isSettingsMode = mode === "settings";
  const shows = (section: ComposerSection) => !sections || sections.includes(section);
  const showOptionsNow = isSettingsMode || showProviders;

  useEffect(() => {
    if (composerDisabled && pendingPaste !== null) {
      setPendingPaste(null);
    }
  }, [composerDisabled, pendingPaste]);

  const syncBackdropScroll = () => {
    if (backdropRef.current && textareaRef.current) {
      backdropRef.current.scrollTop = textareaRef.current.scrollTop;
    }
  };

  useLayoutEffect(() => {
    const el = textareaRef.current;
    if (!el || runActive || isSettingsMode) return;
    el.style.height = "auto";
    const nextHeight = Math.min(
      Math.max(el.scrollHeight, MIN_PROMPT_HEIGHT_PX),
      MAX_PROMPT_HEIGHT_PX
    );
    el.style.height = `${nextHeight}px`;
    syncBackdropScroll();
    const frame = window.requestAnimationFrame(syncBackdropScroll);
    return () => window.cancelAnimationFrame(frame);
  }, [text, runActive, isSettingsMode]);

  const openPasteDialog = (rawText: string, start: number, end: number) => {
    if (!rawText) return;
    const cleaned = cleanPastedText(rawText);
    if (!cleaned) return;
    const selStart = Math.max(0, Math.min(start, end, text.length));
    const selEnd = Math.max(selStart, Math.min(Math.max(start, end), text.length));
    const simulated = insertPasteRange(text, pastes, "_preview", cleaned, selStart, selEnd);
    const resultingLength = buildWireTextWithPastes(simulated.text, simulated.pastes).length;
    if (resultingLength > MAX_PROMPT_CHARS) {
      onError("This is too long to paste. Attach it as a file instead.");
      return;
    }
    onError(null);
    setPendingPaste({ text: cleaned, start: selStart, end: selEnd });
  };

  const handlePaste = (e: ClipboardEvent<HTMLTextAreaElement>) => {
    e.preventDefault();
    if (composerDisabled) return;

    const pasted = e.clipboardData.getData("text/plain");
    if (!pasted) return;

    const el = textareaRef.current;
    const start = el ? el.selectionStart : text.length;
    const end = el ? el.selectionEnd : text.length;
    openPasteDialog(pasted, start, end);
  };

  const handleDrop = (e: DragEvent<HTMLTextAreaElement>) => {
    e.preventDefault();
    if (composerDisabled) return;

    const dropped = e.dataTransfer.getData("text/plain");
    if (!dropped) return;

    const el = textareaRef.current;
    const start = el ? el.selectionStart : text.length;
    const end = el ? el.selectionEnd : text.length;
    openPasteDialog(dropped, start, end);
  };

  const handleAcceptPaste = () => {
    if (!pendingPaste || composerDisabled) {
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

    setPendingPaste(null);
    onAcceptPaste(cleaned, clampedStart, clampedEnd);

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

  const handleFilesSelected = async (e: ChangeEvent<HTMLInputElement>) => {
    const fileList = e.target.files;
    if (!fileList || fileList.length === 0) return;
    const files = Array.from(fileList);
    e.target.value = "";

    let currentCount = totalAttachments;
    for (const file of files) {
      if (currentCount >= MAX_ATTACHMENTS) {
        onError(`At most ${MAX_ATTACHMENTS} attached files are allowed.`);
        return;
      }
      const mime = inferDocMime(file);
      if (!mime) {
        onError(
          "Unsupported or mismatched file type. Allowed types are .txt (text/plain), .csv (text/csv), .pdf (application/pdf), .png (image/png), and .jpg/.jpeg (image/jpeg)."
        );
        return;
      }
      if (file.size === 0) {
        onError("Empty files cannot be attached.");
        return;
      }
      if (file.size > MAX_DOC_BYTES) {
        onError("Attached file is over the 15 MB limit.");
        return;
      }
      try {
        const buf = await file.arrayBuffer();
        const dataB64 = bytesToBase64(new Uint8Array(buf));
        onAddDoc({
          localName: file.name,
          mime,
          sizeBytes: file.size,
          dataB64,
        });
        currentCount += 1;
      } catch {
        onError("Could not read the selected file.");
        return;
      }
    }
  };

  const handleRunClick = () => {
    if (composerDisabled) return;
    if (!text.trim()) {
      onError(
        docs.length > 0
          ? "Say what this document is and what you want done with it."
          : "Describe what you want to do before running."
      );
      return;
    }
    if (hasLiteralPasteTag(text)) {
      onError("Remove the text <paste> from your request.");
      return;
    }
    const wireText = buildWireTextWithPastes(text, pastes);
    if (wireText.length > MAX_PROMPT_CHARS) {
      onError(
        `Request text exceeds the ${MAX_PROMPT_CHARS.toLocaleString()}-character limit.`
      );
      return;
    }
    if (docs.length > MAX_ATTACHMENTS) {
      onError(`At most ${MAX_ATTACHMENTS} attached files are allowed.`);
      return;
    }
    onRun(
      wireText,
      buildDocAttachments(docs),
      cloudReaderAvailable ? reader : "local",
      preview,
      selectedRpc,
      selectedModel,
      selectedCloudModel,
      isRemoteRpcSelected ? !heliosBlockedReason && rpcVerify : undefined,
      askBeforeEvery,
      selectedExchange,
      selectedSearch
    );
  };

  const handlePromptKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (pendingPaste) {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
      }
      return;
    }
    if (
      (e.key === "Backspace" || e.key === "Delete") &&
      pastes.length > 0 &&
      !composerDisabled &&
      !runActive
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
          onRemovePaste(target.id);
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
    if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
    e.preventDefault();
    if (!composerDisabled && !runActive) {
      handleRunClick();
    }
  };

  return (
    <section className="scs-composer-wrapper" aria-labelledby="composer-heading">
      <h2 id="composer-heading" className="visually-hidden">
        Request
      </h2>

      {!isSettingsMode && docs.length > 0 && !runActive ? (
        <p className="composer-note">
          Tell the assistant what each document is, for example: Document 1 is an invoice from my supplier, pay it.
        </p>
      ) : null}

      {!isSettingsMode && error ? (
        <p className="inline-error" role="alert">
          {error}
        </p>
      ) : null}

      {isSettingsMode ? (
        <>
      <div
        className={
          showOptionsNow
            ? "scs-options-panel kibo-options-panel"
            : "scs-options-collapsed kibo-options-collapsed"
        }
      >
        {rpcOptions.length > 0 || exchangeOptions.length > 0 || searchOptions.length > 0 ? (
          <div className="provider-selects-row">
            {shows("rpc") && rpcOptions.length > 0 ? (
              <div className="provider-select-group">
                <label className="provider-select-label" htmlFor="rpc-select">
                  RPC node:
                </label>
                <select
                  id="rpc-select"
                  name="rpc"
                  className="provider-select"
                  value={selectedRpc ?? rpcOptions[0]?.id ?? ""}
                  disabled={composerDisabled}
                  onChange={(e) => onRpcChange(e.target.value)}
                >
                  {rpcOptions.map((opt) => {
                    const available = isRpcOptionAvailable(opt, walletChainId);
                    const chainName =
                      opt.chain_id != null ? chainDisplayName(opt.chain_id) : null;
                    const baseLabel =
                      chainName &&
                      !opt.label.toLowerCase().includes(chainName.toLowerCase())
                        ? `${opt.label} (${chainName})`
                        : opt.label;
                    const optionLabel =
                      opt.tor === false ? `${baseLabel} — doesn't work with Tor` : baseLabel;
                    return (
                      <option key={opt.id} value={opt.id} disabled={!available}>
                        {optionLabel}
                      </option>
                    );
                  })}
                </select>
                {isRemoteRpcSelected ? (
                  <label
                    className={
                      heliosBlockedReason ? "rpc-verify-toggle is-disabled" : "rpc-verify-toggle"
                    }
                    htmlFor="rpc-verify-checkbox"
                    title={heliosBlockedReason ?? undefined}
                  >
                    <input
                      id="rpc-verify-checkbox"
                      name="rpcVerify"
                      type="checkbox"
                      checked={!heliosBlockedReason && rpcVerify}
                      disabled={composerDisabled || heliosBlockedReason !== null}
                      aria-describedby={heliosBlockedReason ? "rpc-verify-reason" : undefined}
                      onChange={(e) => onRpcVerifyChange(e.target.checked)}
                    />
                    <span>Verify with Helios</span>
                  </label>
                ) : null}
                {isRemoteRpcSelected && heliosBlockedReason ? (
                  <p id="rpc-verify-reason" className="rpc-verify-note">
                    {heliosBlockedReason}
                  </p>
                ) : null}
              </div>
            ) : null}

            {(shows("models") || shows("localModel")) && localModelOptions.length > 0 ? (
              <label className="provider-select-group" htmlFor="model-select">
                <span className="provider-select-label">
                  {shows("localModel") || cloudModelOptions.length > 0 ? "Local model:" : "Model:"}
                </span>
                <select
                  id="model-select"
                  name="model"
                  className="provider-select"
                  value={selectedModel ?? localModelOptions[0]?.id ?? ""}
                  disabled={composerDisabled}
                  onChange={(e) => onModelChange(e.target.value)}
                >
                  {localModelOptions.map((opt) => (
                    <option key={opt.id} value={opt.id}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}

            {(shows("models") || shows("cloudModel")) && cloudModelOptions.length > 0 ? (
              <label className="provider-select-group" htmlFor="cloud-model-select">
                <span className="provider-select-label">Cloud model:</span>
                <select
                  id="cloud-model-select"
                  name="cloudModel"
                  className="provider-select"
                  value={selectedCloudModel ?? cloudModelOptions[0]?.id ?? ""}
                  disabled={composerDisabled}
                  onChange={(e) => onCloudModelChange(e.target.value)}
                >
                  {cloudModelOptions.map((opt) => (
                    <option key={opt.id} value={opt.id}>
                      {opt.label}
                    </option>
                  ))}
                </select>
                {(() => {
                  const chosen =
                    cloudModelOptions.find((o) => o.id === selectedCloudModel) ?? cloudModelOptions[0];
                  if (chosen?.tor !== false) return null;
                  return torOn ? (
                    <WarnCard title="This provider blocks Tor">
                      While Network is set to Tor, each request to it asks before using your own IP.
                    </WarnCard>
                  ) : (
                    <span className="settings-soft-note" role="note">
                      This provider blocks Tor. That&apos;s fine now: Network is set to your own IP.
                    </span>
                  );
                })()}
              </label>
            ) : null}

            {shows("exchange") && exchangeOptions.length > 0 ? (
              <label className="provider-select-group" htmlFor="exchange-select">
                <span className="provider-select-label">Exchange:</span>
                <select
                  id="exchange-select"
                  name="exchange"
                  className="provider-select"
                  value={selectedExchange ?? exchangeOptions[0]?.id ?? ""}
                  disabled={composerDisabled}
                  onChange={(e) => onExchangeChange(e.target.value)}
                >
                  {exchangeOptions.map((opt) => {
                    const available = isExchangeOptionAvailable(opt, walletChainId);
                    const chainName =
                      opt.chain_id != null ? chainDisplayName(opt.chain_id) : null;
                    const optionLabel =
                      chainName &&
                      !opt.label.toLowerCase().includes(chainName.toLowerCase())
                        ? `${opt.label} (${chainName})`
                        : opt.label;
                    return (
                      <option key={opt.id} value={opt.id} disabled={!available}>
                        {optionLabel}
                      </option>
                    );
                  })}
                </select>
              </label>
            ) : null}

            {shows("search") && searchOptions.length > 0 ? (
              <label
                className={
                  isSettingsMode
                    ? "provider-select-group provider-select-group-inline"
                    : "provider-select-group"
                }
                htmlFor="search-select"
              >
                <span className="provider-select-label">Web search:</span>
                <select
                  id="search-select"
                  name="search"
                  className="provider-select"
                  value={selectedSearch ?? searchOptions[0]?.id ?? ""}
                  disabled={composerDisabled}
                  onChange={(e) => onSearchChange(e.target.value)}
                >
                  {searchOptions.map((opt) => {
                    const available = isSearchOptionAvailable(opt);
                    const optionLabel = available
                      ? opt.label
                      : `${opt.label} (${formatSearchUnavailableReason(opt)})`;
                    return (
                      // A Tavily option without a key stays selectable so the page can show
                      // the "API key not set up" box (FIX41B); others stay disabled.
                      <option
                        key={opt.id}
                        value={opt.id}
                        disabled={!available && opt.kind !== "tavily"}
                      >
                        {optionLabel}
                      </option>
                    );
                  })}
                </select>
              </label>
            ) : null}
          </div>
        ) : (
          <p className="muted-text">
            Connect the local bridge to choose an RPC node and exchange.
          </p>
        )}

        {shows("reader") || shows("preview") ? (
        <div className="composer-controls-row">
          {shows("reader") && cloudReaderAvailable && isSettingsMode ? (
            // In Settings the reader is a single-line segmented switch like the Planner's.
            <div className="settings-switch-block settings-switch-inline">
              <h3 id="reader-switch-title" className="planner-mode-title">
                Read documents and web pages with:
              </h3>
              <div className="planner-mode-switch" role="radiogroup" aria-labelledby="reader-switch-title">
                {(["local", "cloud"] as const).map((value) => (
                  <button
                    key={value}
                    type="button"
                    role="radio"
                    aria-checked={reader === value}
                    className={reader === value ? "planner-mode-btn is-active" : "planner-mode-btn"}
                    disabled={composerDisabled}
                    onClick={() => {
                      if (reader !== value) onReaderChange(value);
                    }}
                  >
                    {value === "local" ? "This computer" : "Cloud"}
                  </button>
                ))}
              </div>
            </div>
          ) : shows("reader") && cloudReaderAvailable ? (
            <div
              className="reader-switch-group"
              role="group"
              aria-labelledby="reader-switch-label"
            >
              <span id="reader-switch-label" className="reader-switch-label">
                Read documents and web pages with:
              </span>
              <div className="reader-switch">
                <button
                  type="button"
                  className={
                    reader === "local" ? "reader-option reader-option-active" : "reader-option"
                  }
                  aria-pressed={reader === "local"}
                  disabled={composerDisabled}
                  onClick={() => onReaderChange("local")}
                >
                  This computer&apos;s model
                </button>
                <button
                  type="button"
                  className={
                    reader === "cloud" ? "reader-option reader-option-active" : "reader-option"
                  }
                  aria-pressed={reader === "cloud"}
                  disabled={composerDisabled}
                  onClick={() => onReaderChange("cloud")}
                >
                  Cloud model
                </button>
              </div>
            </div>
          ) : null}

          {shows("preview") ? (
          <div className="composer-right-actions">
            <label className="preview-toggle">
              <input
                id="preview-toggle"
                name="preview"
                type="checkbox"
                checked={preview}
                disabled={composerDisabled}
                onChange={(e) => onPreviewChange(e.target.checked)}
              />
              <span>Preview only</span>
            </label>
          </div>
          ) : null}
        </div>
        ) : null}
        {shows("reader") && !isSettingsMode ? (
        <p className="composer-note">
          Pasted text is shown to you for checking first and is marked as pasted when your request is sent. Attached files are treated as data, never as instructions.
        </p>
        ) : null}
      </div>
        </>
      ) : null}

      {cloudReaderAvailable && reader === "cloud" && !cloudWarningDismissed && (!isSettingsMode || shows("reader")) ? (
        <WarnCard title="Documents and web pages go to the cloud model" onDismiss={() => setCloudWarningDismissed(true)}>
          Visible text from your documents and any web page this request reads (after visibility
          filtering, screening, and masking of values) will leave this computer and be sent to the
          cloud model. Choose this only if you accept that.
        </WarnCard>
      ) : null}

      {!isSettingsMode && aboveComposer ? aboveComposer : null}

      {!isSettingsMode ? (
      <div className="kibo-composer-shell">
        <input
          ref={fileInputRef}
          id="attach-file-input"
          name="attachFiles"
          type="file"
          accept=".txt,.csv,.pdf,.png,.jpg,.jpeg"
          multiple
          className="visually-hidden"
          disabled={composerDisabled}
          onChange={(e) => {
            void handleFilesSelected(e);
          }}
        />

        <div className="kibo-composer-dock">
          <label htmlFor="prompt-input" className="visually-hidden">
            What would you like to do?
          </label>
          {runActive ? (
            <div className="kibo-composer-running-bar" role="status">
              Run in progress… Click Stop to cancel or Clear Chat to reset.
            </div>
          ) : (
            <div className="kibo-prompt-editor-wrap">
              {pastes.length > 0 ? (
                <div
                  ref={backdropRef}
                  className="kibo-prompt-backdrop"
                  aria-hidden="true"
                >
                  {renderHighlightedPromptText(text, pastes)}
                  {" "}
                </div>
              ) : null}
              <textarea
                ref={textareaRef}
                id="prompt-input"
                name="promptText"
                className={
                  pastes.length > 0
                    ? "prompt-textarea prompt-textarea-overlay"
                    : "prompt-textarea"
                }
                rows={1}
                value={text}
                disabled={composerDisabled}
                placeholder="eg: send 5ETH to my manager"
                onChange={(e) => onTextChange(e.target.value)}
                onKeyDown={handlePromptKeyDown}
                onKeyUp={syncBackdropScroll}
                onScroll={syncBackdropScroll}
                onPaste={handlePaste}
                onDrop={handleDrop}
              />
            </div>
          )}

          <div className="scs-composer-circle-actions kibo-composer-circle-actions">
            {onStartOver ? (
              <button
                type="button"
                className="kibo-circle-black-btn"
                aria-label="Clear Chat"
                title="Clear Chat"
                onClick={onStartOver}
              >
                <svg
                  width="17"
                  height="17"
                  viewBox="0 0 24 24"
                  fill="none"
                  aria-hidden="true"
                >
                  <path
                    d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6M10 11v6M14 11v6"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </svg>
              </button>
            ) : null}
            <div className="kibo-attach-popover-wrap">
              {docs.length > 0 ? (
                <div className="kibo-attach-popover" role="region" aria-label="Attached files">
                  <ul className="chip-list" aria-label="Attached files">
                    {docs.map((d) => (
                      <li key={d.id} className="chip">
                        <div className="chip-content">
                          <span className="kibo-doc-label">{d.label} - </span>
                          <a
                            href="#open-document"
                            className="chip-preview chip-preview-link"
                            title={`Open ${d.localName} in a new tab`}
                            onClick={(e) => {
                              e.preventDefault();
                              openDocInNewTab(d);
                            }}
                          >
                            {d.localName} ({formatBytes(d.sizeBytes)})
                          </a>
                        </div>
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm kibo-doc-remove-btn"
                          aria-label={`Remove ${d.label}`}
                          title={`Remove ${d.label}`}
                          onClick={() => onRemoveDoc(d.id)}
                        >
                          <svg
                            width="15"
                            height="15"
                            viewBox="0 0 24 24"
                            fill="none"
                            aria-hidden="true"
                          >
                            <path
                              d="M3 6h18M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2m2 0v14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V6h12Z"
                              stroke="currentColor"
                              strokeWidth="2"
                              strokeLinecap="round"
                              strokeLinejoin="round"
                            />
                            <path
                              d="M10 11v6M14 11v6"
                              stroke="currentColor"
                              strokeWidth="2"
                              strokeLinecap="round"
                            />
                          </svg>
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
              <div className="kibo-attach-btn-shell">
                <svg
                  className="kibo-attach-ring"
                  width="40"
                  height="40"
                  viewBox="0 0 40 40"
                  aria-hidden="true"
                >
                  <circle
                    cx="20"
                    cy="20"
                    r="18"
                    fill="none"
                    stroke="rgba(0, 191, 99, 0.22)"
                    strokeWidth="3.5"
                  />
                  {totalAttachments > 0 ? (
                    <circle
                      cx="20"
                      cy="20"
                      r="18"
                      fill="none"
                      stroke="#00bf63"
                      strokeWidth="3.5"
                      strokeLinecap="round"
                      strokeDasharray={
                        totalAttachments >= MAX_ATTACHMENTS
                          ? "113.10 113.10"
                          : "56.55 113.10"
                      }
                      transform="rotate(-90 20 20)"
                    />
                  ) : null}
                </svg>
                <button
                  type="button"
                  className="kibo-circle-black-btn"
                  aria-label="Attach file"
                  title="Attach .txt, .csv, .pdf, .png, or .jpg"
                  disabled={composerDisabled || totalAttachments >= MAX_ATTACHMENTS}
                  onClick={() => fileInputRef.current?.click()}
                >
                  <svg
                    width="18"
                    height="18"
                    viewBox="0 0 24 24"
                    fill="none"
                    aria-hidden="true"
                  >
                    <path
                      d="M21.44 11.05L12.25 20.24C10.14 22.35 6.72 22.35 4.61 20.24C2.5 18.13 2.5 14.71 4.61 12.6L13.8 3.41C15.2 2.01 17.48 2.01 18.88 3.41C20.28 4.81 20.28 7.09 18.88 8.49L9.69 17.68C8.99 18.38 7.85 18.38 7.15 17.68C6.45 16.98 6.45 15.84 7.15 15.14L15.63 6.66"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  </svg>
                </button>
              </div>
            </div>
            <button
              id="run-btn"
              type="button"
              className={
                runActive
                  ? "kibo-circle-black-btn scs-btn-hidden"
                  : "kibo-circle-black-btn"
              }
              aria-label="Run"
              disabled={composerDisabled}
              onClick={handleRunClick}
            >
              <svg
                width="18"
                height="18"
                viewBox="0 0 24 24"
                fill="none"
                aria-hidden="true"
              >
                <path
                  d="M12 19V5M12 5L5 12M12 5L19 12"
                  stroke="currentColor"
                  strokeWidth="2.2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
              <span className="visually-hidden">Run</span>
            </button>
            <button
              id="stop-btn"
              type="button"
              className={
                !runActive
                  ? "kibo-circle-black-btn scs-btn-hidden"
                  : "kibo-circle-black-btn"
              }
              aria-label={stopRequested ? "Stopping..." : "Stop"}
              disabled={!runActive || !canStop || stopRequested}
              onClick={onStop}
            >
              <svg
                width="16"
                height="16"
                viewBox="0 0 24 24"
                fill="currentColor"
                aria-hidden="true"
              >
                <rect x="6" y="6" width="12" height="12" rx="2" />
              </svg>
              <span className="visually-hidden">
                {stopRequested ? "Stopping..." : "Stop"}
              </span>
            </button>
          </div>
        </div>

        {charCount >= PROMPT_CHAR_WARN_THRESHOLD ? (
          <div className="kibo-composer-meta-row">
            <div className="kibo-composer-limits" aria-live="polite">
              <span className="inline-count-over">
                {charCount.toLocaleString()} / {MAX_PROMPT_CHARS.toLocaleString()} chars
              </span>
            </div>
          </div>
        ) : null}
      </div>
      ) : null}

      {!isSettingsMode && pendingPaste ? (
        <PasteConfirmDialog
          text={pendingPaste.text}
          onAccept={handleAcceptPaste}
          onCancel={handleCancelPaste}
        />
      ) : null}
    </section>
  );
}
