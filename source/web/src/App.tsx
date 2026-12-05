import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import {
  createBridgeController,
  type BridgeController,
  type PageDefaultsPayload,
  type ReceiptSource,
  type SettingsSectionHandle,
  type SetupPayload,
} from "./bridge";
import { ApprovalCard } from "./components/ApprovalCard";
import { ComposerPanel, type ComposerSection } from "./components/ComposerPanel";
import { KiboLogo } from "./components/EthDiamond";
import { HeaderBar } from "./components/HeaderBar";
import { InlinePromptEditor } from "./components/InlinePromptEditor";
import { LoginGate } from "./components/LoginGate";
import { NoInternetOverlay } from "./components/NoInternetOverlay";
import { PlanView } from "./components/PlanView";
import { PreviewCards } from "./components/PreviewCards";
import { QuestionCard } from "./components/QuestionCard";
import { ResultPanel } from "./components/ResultPanel";
import { RunTimeline } from "./components/RunTimeline";
import {
  INITIAL_TOKENS,
  SETTINGS_CATEGORIES,
  SettingsCenter,
  type SettingsCategory,
  type TokenCapPolicy,
} from "./components/SettingsCenter";
import { capRuleErrors } from "./capRules";
import { SetupPanel, SigningPanel } from "./components/SetupPanel";
import { AddTokenPanel } from "./components/AddTokenPanel";
import { AddressBookPanel } from "./components/AddressBookPanel";
import { BlocklistPanel } from "./components/BlocklistPanel";
import { ToolsPanel } from "./components/ToolsPanel";
import { LlamaCppPanel } from "./components/LlamaCppPanel";
import { WebSearchPanel } from "./components/WebSearchPanel";
import { NetworkToggle } from "./components/NetworkToggle";
import { TxTrackingPanel } from "./components/TxTrackingPanel";
import { HelpCenter } from "./components/HelpCenter";
import { PlannerModeSwitch } from "./components/PlannerModeSwitch";
import { NetworkPanel } from "./components/NetworkPanel";
import { WelcomeWizard, type WelcomeChoices } from "./components/WelcomeWizard";
import { WalletOverlay } from "./components/WalletOverlay";
import { PERMIT2_EXPIRY_TECH_LIMIT, Permit2ExpiryPicker, mentionsPermit2 } from "./components/Permit2ExpiryPicker";
import { WarnCard } from "./components/WarnCard";
import { WhatLeftPanel } from "./components/WhatLeftPanel";
import {
  buildDisplayTextWithPastes,
  createInitialState,
  explainRunError,
  explainTokenError,
  explorerTxUrl,
  formatRunWarning,
  getComposerDisabledReason,
  getNextStepHint,
  isSigningTool,
  parseWireTextToComposer,
  pickAvailableRpcId,
  reducer,
  renderTimeMarkers,
  shortenAddress,
} from "./state";
import {
  PLAN_APPROVAL_CANCEL,
  PLAN_APPROVAL_RUN,
  type CloudSetupState,
  type DoneMessage,
  type PasteRange,
  type ReaderChoice,
  type RunError,
  type WireAttachment,
} from "./types";

// Answers longer than this (or with more lines) start folded with a "Show full answer" button.
const BUBBLE_FOLD_CHARS = 280;
const BUBBLE_FOLD_LINES = 4;

function isLongAnswer(text: string): boolean {
  return text.length > BUBBLE_FOLD_CHARS || text.split("\n").length > BUBBLE_FOLD_LINES;
}

function formatAssistantSourceLabel(msg: DoneMessage): string | null {
  if (msg.source === "web") return "From the web";
  if (msg.source === "document") {
    const match = /^From (Document \d+)\b/i.exec(msg.text.trim());
    return match ? `From ${match[1]}` : "From document";
  }
  return msg.source ? `From ${msg.source}` : null;
}

const KNOWN_TOKEN_NAMES: Record<string, string> = {
  ETH: "Ether",
  WETH: "Wrapped Ether",
  USDC: "USD Coin",
  USDT: "Tether USD",
  DAI: "Dai",
  WBTC: "Wrapped Bitcoin",
  ARB: "Arbitrum",
};

/** Settings edits made with switches and pickers, unsaved until the one Save at the bottom of Settings. */
type SimpleDraft = {
  plannerMode?: "local" | "cloud";
  cloudThreshold?: string;
  cloudPlannerAsk?: boolean;
  receiptSource?: ReceiptSource;
  networkMode?: "tor" | "direct";
  ownIpFallback?: "ask" | "never";
  preview?: boolean;
  rpc?: string;
  rpcVerify?: boolean;
  exchange?: string;
  model?: string;
  cloudModel?: string;
  search?: string;
  reader?: ReaderChoice;
};

/** Everything one Save sends: one setup message, then the remembered composer choices. */
type SettingsBundle = {
  setup: SetupPayload | null;
  defaults: PageDefaultsPayload | null;
  composer: SimpleDraft;
  pinChange?: { oldPin: string; newPin: string };
  changes: Array<{ label: string; loosened: boolean }>;
  hasLoosening: boolean;
  cloudModelAfter: string | null;
  redeeming: boolean;
};

type PendingPromptSubmission = {
  wireText: string;
  attachments: WireAttachment[];
  reader: ReaderChoice;
  preview: boolean;
  rpc: string | null;
  model: string | null;
  cloudModel: string | null;
  rpcVerify?: boolean;
  askBeforeEvery?: boolean;
  exchange?: string | null;
  search?: string | null;
  displayText: string;
  /** Unix time the Permit2 permission ends, picked for this request (Settings: "Set every time"). */
  permit2Expiry?: number;
};

function tokensFromCloudSetup(
  setup: CloudSetupState | null,
  chainId: number | null
): TokenCapPolicy[] | null {
  if (!setup) return null;
  const chainTokens =
    chainId !== null && setup.tokens ? setup.tokens[String(chainId)] : undefined;

  if (Array.isArray(chainTokens) && chainTokens.length > 0) {
    return chainTokens.map((ct) => {
      const symKey = ct.symbol.toUpperCase();
      const cap = setup.policyCaps?.[symKey];
      const rawPerReq = cap ? Number(cap.perRequest) : 0;
      const rawPerRecip = cap ? Number(cap.perRecipient) : 0;
      const hasCap =
        Number.isFinite(rawPerReq) &&
        rawPerReq > 0 &&
        Number.isFinite(rawPerRecip) &&
        rawPerRecip > 0;
      const perReq = hasCap ? rawPerReq : 0;
      const perRecip = hasCap ? rawPerRecip : 0;
      const autoLim = Number(setup.autoApproveLimit?.[symKey] ?? "0") || 0;
      const maxBase = hasCap ? Math.max(perReq, perRecip) : 100;
      const step = hasCap
        ? maxBase >= 100
          ? 10
          : maxBase >= 10
            ? 1
            : maxBase >= 1
              ? 0.1
              : 0.01
        : 1;
      const maxSlider = hasCap ? Math.max(maxBase * 5, step * 50) : 1000;
      return {
        symbol: ct.symbol,
        name: ct.name || KNOWN_TOKEN_NAMES[symKey] || ct.symbol,
        address: ct.address,
        decimals: ct.decimals,
        builtin: ct.builtin,
        perTxCap: perReq,
        dailyCap: perRecip,
        maxTxSlider: maxSlider,
        maxDailySlider: maxSlider,
        step,
        autoSignThreshold: autoLim,
      };
    });
  }

  if (!setup.policyCaps) return null;
  const entries = Object.entries(setup.policyCaps);
  if (entries.length === 0) return null;
  return entries.map(([symbol, cap]) => {
    const perReq = Math.max(0.0001, Number(cap.perRequest) || 1);
    const perRecip = Math.max(0.0001, Number(cap.perRecipient) || perReq);
    const autoLim = Number(setup.autoApproveLimit?.[symbol] ?? "0") || 0;
    const maxBase = Math.max(perReq, perRecip);
    const step = maxBase >= 100 ? 10 : maxBase >= 10 ? 1 : maxBase >= 1 ? 0.1 : 0.01;
    const maxSlider = Math.max(maxBase * 5, step * 50);
    return {
      symbol,
      name: KNOWN_TOKEN_NAMES[symbol] ?? symbol,
      builtin: true,
      perTxCap: perReq,
      dailyCap: perRecip,
      maxTxSlider: maxSlider,
      maxDailySlider: maxSlider,
      step,
      autoSignThreshold: autoLim,
    };
  });
}

function buildPolicyPayloadFromTokens(
  tokens: TokenCapPolicy[],
  setup?: CloudSetupState | null
): {
  policyCaps: Record<string, { per_request: string; per_recipient: string }>;
  autoApproveLimit: Record<string, string>;
} {
  const policyCaps: Record<string, { per_request: string; per_recipient: string }> = {};
  const autoApproveLimit: Record<string, string> = {};
  const shownSymbols = new Set(tokens.map((t) => t.symbol.toUpperCase()));

  // Preserve caps for tokens that exist on other networks and are not in the current list.
  if (setup?.policyCaps) {
    for (const [sym, cap] of Object.entries(setup.policyCaps)) {
      const upper = sym.toUpperCase();
      if (!shownSymbols.has(upper)) {
        policyCaps[upper] = {
          per_request: cap.perRequest,
          per_recipient: cap.perRecipient,
        };
      }
    }
  }
  if (setup?.autoApproveLimit) {
    for (const [sym, lim] of Object.entries(setup.autoApproveLimit)) {
      const upper = sym.toUpperCase();
      if (!shownSymbols.has(upper) && Number(lim) > 0) {
        autoApproveLimit[upper] = lim;
      }
    }
  }

  for (const tok of tokens) {
    const sym = tok.symbol.toUpperCase();
    if (tok.perTxCap > 0 && tok.dailyCap > 0) {
      policyCaps[sym] = {
        per_request: String(tok.perTxCap),
        per_recipient: String(tok.dailyCap),
      };
    }
    if (tok.autoSignThreshold > 0) {
      autoApproveLimit[sym] = String(tok.autoSignThreshold);
    }
  }
  return { policyCaps, autoApproveLimit };
}

function buildPolicyDiff(
  setup: CloudSetupState | null,
  policyCaps: Record<string, { per_request: string; per_recipient: string }>,
  autoApproveLimit: Record<string, string>
): { changes: Array<{ label: string; loosened: boolean }>; hasLoosening: boolean } {
  const prevCaps = setup?.policyCaps ?? {};
  const prevAuto = setup?.autoApproveLimit ?? {};
  const syms = Array.from(
    new Set([
      ...Object.keys(prevCaps),
      ...Object.keys(policyCaps),
      ...Object.keys(prevAuto),
      ...Object.keys(autoApproveLimit),
    ])
  ).sort();
  const changes: Array<{ label: string; loosened: boolean }> = [];
  for (const sym of syms) {
    const oc = prevCaps[sym];
    const nc = policyCaps[sym];
    const oldReq = oc ? Number(oc.perRequest) : null;
    const oldRec = oc ? Number(oc.perRecipient) : null;
    const newReq = nc ? Number(nc.per_request) : null;
    const newRec = nc ? Number(nc.per_recipient) : null;
    if (oldReq !== newReq || oldRec !== newRec) {
      const loosened =
        (newReq !== null && (oldReq === null || newReq > oldReq)) ||
        (newRec !== null && (oldRec === null || newRec > oldRec));
      const oldTxt = oc ? `${oc.perRequest}/${oc.perRecipient}` : "unset";
      const newTxt = nc ? `${nc.per_request}/${nc.per_recipient}` : "removed";
      changes.push({ label: `${sym} caps: ${oldTxt} -> ${newTxt}`, loosened });
    }
    const oldAuto = prevAuto[sym] !== undefined ? Number(prevAuto[sym]) : 0;
    const newAuto = autoApproveLimit[sym] !== undefined ? Number(autoApproveLimit[sym]) : 0;
    if (oldAuto !== newAuto) {
      const loosened = newAuto > oldAuto;
      changes.push({
        label: `${sym} auto-approve: ${oldAuto} -> ${newAuto}`,
        loosened,
      });
    }
  }
  return {
    changes,
    hasLoosening: changes.some((c) => c.loosened),
  };
}

export function App() {
  const [state, dispatch] = useReducer(reducer, undefined, createInitialState);
  const [copiedStaleHash, setCopiedStaleHash] = useState<string | null>(null);
  const [isUnlocked, setIsUnlocked] = useState(false);
  const [workspaceMode, setWorkspaceMode] = useState<"chat" | "settings">("chat");
  const [sidebarExpanded, setSidebarExpanded] = useState(false);
  const [showWalletOverlay, setShowWalletOverlay] = useState(false);
  const [showUnsavedSettingsDialog, setShowUnsavedSettingsDialog] = useState(false);

  const [tokens, setTokens] = useState<TokenCapPolicy[]>(INITIAL_TOKENS);
  const [activeCategory, setActiveCategory] = useState<SettingsCategory>("wallet");
  // Help section or answer to open when Help is shown from an answer's "Show in Help" button.
  const [helpFocus, setHelpFocus] = useState<string | null>(null);
  const [showLogsModal, setShowLogsModal] = useState(false);
  const [saveBanner, setSaveBanner] = useState<string | null>(null);
  const [missingApiKeyPrompt, setMissingApiKeyPrompt] = useState<PendingPromptSubmission | null>(null);
  const [permit2ExpiryPrompt, setPermit2ExpiryPrompt] = useState<PendingPromptSubmission | null>(null);
  // A Save that raises a spending or auto-approve limit waits for this confirmation.
  const [pendingPolicySave, setPendingPolicySave] = useState<SettingsBundle | null>(null);

  const controllerRef = useRef<BridgeController | null>(null);
  const lastPolicySigRef = useRef<string | null>(null);
  const savingBundleRef = useRef<SettingsBundle | null>(null);
  const pendingPolicySaveRef = useRef(false);
  const pendingRemoveTokenRef = useRef<string | null>(null);
  const pendingSearchKeyActionRef = useRef<{ action: "save" | "delete"; label: string } | null>(null);
  const pendingModelSecretActionRef = useRef<{ action: "save" | "delete"; label: string } | null>(null);
  const closeAfterPolicySaveRef = useRef(false);
  const saveBannerTimerRef = useRef<number | null>(null);
  const chatStreamRef = useRef<HTMLElement | null>(null);
  const signingCardRef = useRef<HTMLDivElement | null>(null);
  const lastSubmittedRef = useRef<{
    displayText: string;
    wireText: string;
    attachments: WireAttachment[];
  } | null>(null);

  if (controllerRef.current === null) {
    controllerRef.current = createBridgeController(dispatch);
  }

  useEffect(() => {
    const ctrl = controllerRef.current;
    if (!ctrl) return;
    return ctrl.init();
  }, []);

  const signingRequestId = state.pending.request?.id ?? null;
  useEffect(() => {
    if (!signingRequestId) return;
    signingCardRef.current?.scrollIntoView({ block: "center", behavior: "auto" });
  }, [signingRequestId]);

  useEffect(() => {
    const el = chatStreamRef.current;
    if (!el) return;
    if (
      state.run.phase === "idle" &&
      !state.run.requestText &&
      !state.pending.question &&
      !state.pending.request &&
      !state.notice
    ) {
      return;
    }
    const raf = window.requestAnimationFrame(() => {
      el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
    });
    return () => window.cancelAnimationFrame(raf);
  }, [
    state.run.requestText,
    state.run.phase,
    state.run.clarifications.length,
    state.run.graphEvents.length,
    state.run.doneRows.length,
    state.run.previewCards.length,
    state.run.previewTotals.length,
    state.run.planGate?.id,
    state.pending.question?.id,
    state.pending.request?.id,
    state.run.error,
    state.notice,
    state.run.warnings.length,
  ]);

  useEffect(() => {
    const setup = state.connection.cloudSetup;
    const chainId = state.wallet.chainId;
    const synced = tokensFromCloudSetup(setup, chainId);
    if (!synced) return;
    const chainTokens =
      chainId !== null && setup?.tokens ? setup.tokens[String(chainId)] ?? null : null;
    const sig = JSON.stringify([
      chainId,
      chainTokens,
      Object.entries(setup?.policyCaps ?? {}).sort(([a], [b]) => a.localeCompare(b)),
      Object.entries(setup?.autoApproveLimit ?? {}).sort(([a], [b]) => a.localeCompare(b)),
    ]);
    if (lastPolicySigRef.current === sig) return;
    lastPolicySigRef.current = sig;
    setTokens((prev) => {
      const prevBySymbol = new Map(prev.map((t) => [t.symbol, t]));
      return synced.map((next) => {
        const existing = prevBySymbol.get(next.symbol);
        if (!existing) return next;
        return {
          ...next,
          maxTxSlider: Math.max(existing.maxTxSlider, next.maxTxSlider),
          maxDailySlider: Math.max(existing.maxDailySlider, next.maxDailySlider),
        };
      });
    });
  }, [state.connection.cloudSetup, state.wallet.chainId]);

  useEffect(() => {
    if (!state.notice) return;
    const timer = window.setTimeout(() => {
      dispatch({ type: "DISMISS_NOTICE" });
    }, 5000);
    return () => window.clearTimeout(timer);
  }, [state.notice]);

  const ctrl = controllerRef.current;
  const [openBubbles, setOpenBubbles] = useState<Record<string, boolean>>({});
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    if (state.run.doneMessages.length === 0) return;
    setNowMs(Date.now());
    const id = window.setInterval(() => setNowMs(Date.now()), 30_000);
    return () => window.clearInterval(id);
  }, [state.run.doneMessages]);
  const nextStep = getNextStepHint(state);
  const listModels = useCallback(
    (target: string, apiKey?: string) => controllerRef.current!.listModels(target, apiKey),
    []
  );
  const lookupToken = useCallback(
    (chainId: number, address: string) => controllerRef.current!.lookupToken(chainId, address),
    []
  );
  const watchWalletAsset = useCallback(
    (asset: { address: string; symbol: string; decimals: number }) =>
      controllerRef.current!.watchWalletAsset(asset),
    []
  );
  const composerDisabledReason = getComposerDisabledReason(state);

  const cloudSetup = state.connection.cloudSetup;
  const torOn = cloudSetup?.network?.mode === "tor";

  // Composer choices the user makes are remembered in the app's settings file, so they survive a
  // reload or restart. Automatic changes (a wallet switching network) are not saved, only picks.
  const pinVerified = state.connection.pinVerified;
  const rememberChoice = useCallback(
    (choice: PageDefaultsPayload) => {
      if (pinVerified) controllerRef.current?.sendDefaults(choice);
    },
    [pinVerified]
  );
  const pickPreview = (preview: boolean) => {
    dispatch({ type: "SET_COMPOSER_PREVIEW", preview });
    rememberChoice({ preview });
  };
  const pickRpc = (rpc: string) => {
    dispatch({ type: "SET_COMPOSER_RPC", rpc });
    rememberChoice({ rpc });
  };
  const pickRpcVerify = (rpcVerify: boolean) => {
    dispatch({ type: "SET_COMPOSER_RPC_VERIFY", rpcVerify });
    rememberChoice({ rpcVerify });
  };
  const pickModel = (model: string) => {
    dispatch({ type: "SET_COMPOSER_MODEL", model });
    rememberChoice({ model });
  };
  const pickCloudModel = (cloudModel: string) => {
    dispatch({ type: "SET_COMPOSER_CLOUD_MODEL", cloudModel });
    rememberChoice({ cloudModel });
  };
  const pickExchange = (exchange: string) => {
    dispatch({ type: "SET_COMPOSER_EXCHANGE", exchange });
    rememberChoice({ exchange });
  };
  const pickSearch = (search: string) => {
    dispatch({ type: "SET_COMPOSER_SEARCH", search });
    rememberChoice({ search });
  };
  const pickReader = (reader: ReaderChoice) => {
    dispatch({ type: "SET_COMPOSER_READER", reader });
    rememberChoice({ reader });
  };

  // Restore the remembered switches once per unlock (the pickers come back through the defaults).
  const pageDefaultsAppliedRef = useRef(false);
  const readerDefaultAppliedRef = useRef(false);
  const pageDefaults = cloudSetup?.pageDefaults;
  const cloudReaderAvailable = state.connection.cloudReaderAvailable;
  useEffect(() => {
    if (!pinVerified) {
      pageDefaultsAppliedRef.current = false;
      readerDefaultAppliedRef.current = false;
      return;
    }
    if (!cloudSetup) return;
    if (!pageDefaultsAppliedRef.current) {
      pageDefaultsAppliedRef.current = true;
      if (typeof pageDefaults?.rpcVerify === "boolean") {
        dispatch({ type: "SET_COMPOSER_RPC_VERIFY", rpcVerify: pageDefaults.rpcVerify });
      }
      if (typeof pageDefaults?.preview === "boolean") {
        dispatch({ type: "SET_COMPOSER_PREVIEW", preview: pageDefaults.preview });
      }
    }
    if (!readerDefaultAppliedRef.current && pageDefaults?.reader) {
      if (pageDefaults.reader === "cloud") {
        if (cloudReaderAvailable) {
          readerDefaultAppliedRef.current = true;
          dispatch({ type: "SET_COMPOSER_READER", reader: "cloud" });
        }
      } else {
        readerDefaultAppliedRef.current = true;
        dispatch({ type: "SET_COMPOSER_READER", reader: "local" });
      }
    }
  }, [pinVerified, cloudSetup, pageDefaults, cloudReaderAvailable]);

  const setPlannerMode = (plannerMode: "local" | "cloud") =>
    controllerRef.current?.sendSetup({
      cloudThreshold: cloudSetup?.cloudThreshold ?? 5,
      cloudPlannerAsk: cloudSetup?.cloudPlannerAsk ?? true,
      allowRemoteExtractor: cloudSetup?.allowRemoteExtractor ?? false,
      askBeforeEverySigning: cloudSetup?.askBeforeEverySigning ?? false,
      plannerMode,
    }) ?? false;

  // First-run welcome (after the first pincode): the network the wallet should switch to once it connects.
  const pendingWelcomeChainRef = useRef<number | null>(null);
  // The welcome setup's own copy of the Settings "Cloud model setup" panel.
  const welcomeSetupRef = useRef<SettingsSectionHandle>(null);
  const walletAddress = state.wallet.address;
  const walletChain = state.wallet.chainId;
  useEffect(() => {
    const target = pendingWelcomeChainRef.current;
    if (target === null || walletAddress === null) return;
    pendingWelcomeChainRef.current = null;
    if (walletChain === target) return;
    void controllerRef.current?.switchNetwork(target);
  }, [walletAddress, walletChain]);

  const renderWelcome = (done: () => void) => {
    const rpcChain = state.connection.rpcOptions.find((o) => o.id === state.composer.rpc)?.chain_id;
    const knownChain = (c: unknown): c is WelcomeChoices["chainId"] => c === 31337 || c === 11155111 || c === 1;
    const initial: WelcomeChoices = {
      chainId: knownChain(walletChain) ? walletChain : knownChain(rpcChain) ? rpcChain : 11155111,
      planner: cloudSetup?.plannerMode ?? "local",
      reader: state.composer.reader === "cloud" ? "cloud" : "local",
      network: cloudSetup?.network?.mode ?? "tor",
    };
    // Cloud counts as set up only with a saved API key or OA chat ticket; planning and reading share it.
    const readyCloud =
      cloudSetup?.models.find(
        (m) => m.kind !== "local" && m.id === state.connection.cloudModelDefault && (m.keySet || (m.activeTickets ?? 0) > 0)
      ) ??
      cloudSetup?.models.find((m) => m.kind !== "local" && (m.keySet || (m.activeTickets ?? 0) > 0)) ??
      null;
    const cloudReadyLabel = readyCloud
      ? `${readyCloud.kind === "oa" ? "OA chat" : readyCloud.label} · ${readyCloud.model}`
      : null;
    return (
      <WelcomeWizard
        ready={cloudSetup !== null}
        initial={initial}
        cloudReady={readyCloud !== null}
        cloudReadyLabel={cloudReadyLabel}
        cloudSetupPanel={
          <SetupPanel
            ref={welcomeSetupRef}
            bridgeReady={bridgeReady}
            runActive={state.run.active}
            setup={settingsView}
            modelOptions={state.connection.modelOptions}
            selectedCloudModel={resolveConfiguredCloudModel(state.composer.cloudModel)}
            torOn={torOn}
            setupNotice={state.connection.setupNotice}
            onListModels={listModels}
            onModelSecretAction={handleModelSecretAction}
          />
        }
        torOk={cloudSetup?.network?.torOk}
        onSkip={done}
        onFinish={(c) => {
          const usesCloud = c.planner === "cloud" || c.reader === "cloud";
          // Unsaved edits in the cloud panel (model, timeout, reasoning) go with the other choices.
          const draft = usesCloud
            ? (welcomeSetupRef.current?.collect() as
                | { setup?: Partial<SetupPayload>; error?: string }
                | undefined)
            : undefined;
          if (draft?.error) return draft.error;
          const draftSetup = draft?.setup && Object.keys(draft.setup).length > 0 ? draft.setup : null;
          const plannerChanged = c.planner !== (cloudSetup?.plannerMode ?? "local");
          const networkChanged = c.network !== (cloudSetup?.network?.mode ?? "tor");
          if (plannerChanged || networkChanged || draftSetup) {
            const sent =
              controllerRef.current?.sendSetup({
                cloudThreshold: cloudSetup?.cloudThreshold ?? 5,
                cloudPlannerAsk: cloudSetup?.cloudPlannerAsk ?? true,
                allowRemoteExtractor: cloudSetup?.allowRemoteExtractor ?? false,
                askBeforeEverySigning: cloudSetup?.askBeforeEverySigning ?? false,
                ...(draftSetup ?? {}),
                ...(plannerChanged ? { plannerMode: c.planner } : {}),
                ...(networkChanged ? { networkMode: c.network } : {}),
              }) ?? false;
            if (!sent) return "Could not reach the local bridge. Check that the backend is running and try again.";
          }
          if (usesCloud && readyCloud && state.composer.cloudModel !== readyCloud.id) pickCloudModel(readyCloud.id);
          if (c.reader !== state.composer.reader) pickReader(c.reader);
          pendingWelcomeChainRef.current = c.chainId;
          done();
          return null;
        }}
      />
    );
  };

  // Offline overlay dismissal (resets automatically when the browser comes back online).
  const [browserOffline, setBrowserOffline] = useState<boolean>(() =>
    typeof navigator !== "undefined" ? !navigator.onLine : false
  );
  const [offlineDismissed, setOfflineDismissed] = useState(false);

  // Local model timed out: offer the cloud planner next to the error (dismissable, per error).
  const [cloudSuggestDismissed, setCloudSuggestDismissed] = useState<RunError | null>(null);
  const [cloudSwitchNote, setCloudSwitchNote] = useState<string | null>(null);
  const cloudRetryPendingRef = useRef(false);
  const showCloudSuggest =
    state.run.error?.suggestCloud === true &&
    state.run.error !== cloudSuggestDismissed &&
    cloudSetup?.plannerMode !== "cloud";

  // Tokens with only one of the two caps set: the backend needs both, so such an edit cannot be
  // saved. Counted as unsaved and named, instead of being dropped without a word.
  const incompleteCapTokens = useMemo(
    () => tokens.filter((t) => (t.perTxCap > 0) !== (t.dailyCap > 0)).map((t) => t.symbol),
    [tokens]
  );

  // One Save for all of Settings: every panel keeps its edits as a draft until then.
  const setupSectionRef = useRef<SettingsSectionHandle>(null);
  const signingSectionRef = useRef<SettingsSectionHandle>(null);
  const llamaSectionRef = useRef<SettingsSectionHandle>(null);
  const webSearchSectionRef = useRef<SettingsSectionHandle>(null);
  const addressBookSectionRef = useRef<SettingsSectionHandle>(null);
  const blocklistSectionRef = useRef<SettingsSectionHandle>(null);
  const toolsSectionRef = useRef<SettingsSectionHandle>(null);
  const [simpleDraft, setSimpleDraft] = useState<SimpleDraft>({});
  const editDraft = (patch: SimpleDraft) => setSimpleDraft((prev) => ({ ...prev, ...patch }));
  const [pinResetDraft, setPinResetDraft] = useState<{
    oldPin: string;
    newPin: string;
    confirmPin: string;
  }>({ oldPin: "", newPin: "", confirmPin: "" });
  const pendingPinChangeRef = useRef(false);
  const handledPinChangeSeqRef = useRef<number>(state.connection.pinResult?.seq ?? 0);
  // The changes listed in the "Unsaved changes" dialog (taken when it opens).
  const [unsavedList, setUnsavedList] = useState<Array<{ label: string; loosened: boolean }>>([]);
  const unsavedLoosens = unsavedList.some((c) => c.loosened);
  // The Settings save in flight (or the reason the last one failed), shown in the save dialogs.
  const [policySaveStatus, setPolicySaveStatus] = useState<
    { phase: "saving" | "error"; message: string } | null
  >(null);
  const policySaveTimerRef = useRef<number | null>(null);

  // Settings panels show the saved values with the unsaved switches on top.
  const settingsView = useMemo((): CloudSetupState | null => {
    if (!cloudSetup) return null;
    return {
      ...cloudSetup,
      ...(simpleDraft.plannerMode ? { plannerMode: simpleDraft.plannerMode } : {}),
      ...(simpleDraft.receiptSource ? { receiptSource: simpleDraft.receiptSource } : {}),
      ...(cloudSetup.network && (simpleDraft.networkMode || simpleDraft.ownIpFallback)
        ? {
            network: {
              ...cloudSetup.network,
              ...(simpleDraft.networkMode ? { mode: simpleDraft.networkMode } : {}),
              ...(simpleDraft.ownIpFallback ? { ownIpFallback: simpleDraft.ownIpFallback } : {}),
            },
          }
        : {}),
    };
  }, [cloudSetup, simpleDraft]);

  /** Collect every unsaved edit in Settings into one bundle, or the first reason it cannot be saved. */
  const gatherSettings = (): { bundle: SettingsBundle; error: string | null } => {
    const changes: Array<{ label: string; loosened: boolean }> = [];
    const errors: string[] = [];
    const plain = (label: string) => changes.push({ label, loosened: false });

    // Token caps.
    const { policyCaps, autoApproveLimit } = buildPolicyPayloadFromTokens(tokens, cloudSetup);
    let policyChanged = false;
    let hasLoosening = false;
    if (cloudSetup) {
      const diff = buildPolicyDiff(cloudSetup, policyCaps, autoApproveLimit);
      changes.push(...diff.changes);
      policyChanged = diff.changes.length > 0;
      hasLoosening = diff.hasLoosening;
    }
    if (incompleteCapTokens.length > 0) {
      for (const sym of incompleteCapTokens) plain(`${sym}: set both the per-request and the per-recipient cap (or neither)`);
      errors.push(`Set both caps for ${incompleteCapTokens.join(", ")}, or leave both empty.`);
    }
    const capErrors = capRuleErrors(tokens);
    if (capErrors.length > 0) {
      for (const ce of capErrors) {
        errors.push(ce.message);
      }
    }

    // Panels with their own forms (AI model, llama.cpp, web search keys, address book).
    const sectionSetup: Partial<SetupPayload> = {};
    for (const section of [setupSectionRef, signingSectionRef, llamaSectionRef, webSearchSectionRef, addressBookSectionRef, blocklistSectionRef, toolsSectionRef]) {
      const res = section.current?.collect() as
        | { setup?: Partial<SetupPayload>; changes: string[]; loosened?: boolean; error?: string }
        | undefined;
      if (!res) continue;
      const askTurnedOff = res.loosened === true || res.setup?.askBeforeEverySigning === false;
      for (const label of res.changes) {
        const isLoosened = askTurnedOff && label.toLowerCase().includes("ask before every signing");
        changes.push({ label, loosened: isLoosened });
        if (isLoosened) hasLoosening = true;
      }
      if (res.loosened) hasLoosening = true;
      if (res.error) errors.push(res.error);
      if (res.setup) Object.assign(sectionSetup, res.setup);
    }

    // Switches saved in the app's settings (planner, network, transaction tracking).
    const sd = simpleDraft;
    const extra: Partial<SetupPayload> = {};
    if (sd.plannerMode && sd.plannerMode !== (cloudSetup?.plannerMode ?? "local")) {
      extra.plannerMode = sd.plannerMode;
      plain(`Planner: ${sd.plannerMode === "cloud" ? "Cloud" : "Local"}`);
    }
    if (sd.cloudThreshold !== undefined && sd.cloudThreshold.trim() !== String(cloudSetup?.cloudThreshold ?? 5)) {
      const parsedThreshold = Number(sd.cloudThreshold);
      plain(`Complexity score threshold: ${cloudSetup?.cloudThreshold ?? 5} -> ${sd.cloudThreshold.trim()}`);
      if (!Number.isInteger(parsedThreshold) || parsedThreshold < 1 || parsedThreshold > 10000) {
        errors.push("Complexity score must be a whole number from 1 to 10000.");
      } else {
        extra.cloudThreshold = parsedThreshold;
      }
    }
    if (sd.cloudPlannerAsk !== undefined && sd.cloudPlannerAsk !== (cloudSetup?.cloudPlannerAsk ?? true)) {
      extra.cloudPlannerAsk = sd.cloudPlannerAsk;
      plain(`Ask before using the cloud model: ${sd.cloudPlannerAsk ? "on" : "off"}`);
    }
    if (sd.networkMode && sd.networkMode !== (cloudSetup?.network?.mode ?? "tor")) {
      extra.networkMode = sd.networkMode;
      plain(`Network: ${sd.networkMode === "tor" ? "send everything through Tor" : "use my own IP"}`);
    }
    if (sd.ownIpFallback && sd.ownIpFallback !== (cloudSetup?.network?.ownIpFallback ?? "ask")) {
      extra.ownIpFallback = sd.ownIpFallback;
      plain(`When a site blocks Tor: ${sd.ownIpFallback === "never" ? "never use my IP" : "ask me"}`);
    }
    if (sd.receiptSource && sd.receiptSource !== (cloudSetup?.receiptSource ?? "wallet")) {
      extra.receiptSource = sd.receiptSource;
      plain(`Transaction tracking: ${sd.receiptSource === "public" ? "public RPC" : "your wallet"}`);
    }

    // Pickers and switches remembered as composer defaults.
    const defaults: PageDefaultsPayload = {};
    const composer: SimpleDraft = {};
    const labelOf = (opts: Array<{ id: string; label: string }>, id: string) =>
      opts.find((o) => o.id === id)?.label ?? id;
    if (sd.preview !== undefined && sd.preview !== state.composer.preview) {
      defaults.preview = composer.preview = sd.preview;
      plain(`Execution: ${sd.preview ? "Simulation" : "Live"}`);
    }
    if (sd.rpc && sd.rpc !== state.composer.rpc) {
      defaults.rpc = composer.rpc = sd.rpc;
      plain(`RPC node: ${labelOf(state.connection.rpcOptions, sd.rpc)}`);
    }
    if (sd.rpcVerify !== undefined && sd.rpcVerify !== state.composer.rpcVerify) {
      defaults.rpcVerify = composer.rpcVerify = sd.rpcVerify;
      plain(`Verify with Helios: ${sd.rpcVerify ? "on" : "off"}`);
    }
    if (sd.exchange && sd.exchange !== state.composer.exchange) {
      defaults.exchange = composer.exchange = sd.exchange;
      plain(`Exchange: ${labelOf(state.connection.exchangeOptions, sd.exchange)}`);
    }
    if (sd.model && sd.model !== state.composer.model) {
      defaults.model = composer.model = sd.model;
      plain(`Local model: ${labelOf(state.connection.modelOptions, sd.model)}`);
    }
    if (sd.cloudModel && sd.cloudModel !== state.composer.cloudModel) {
      defaults.cloudModel = composer.cloudModel = sd.cloudModel;
      plain(`Cloud model for requests: ${labelOf(state.connection.modelOptions, sd.cloudModel)}`);
    }
    if (sd.search && sd.search !== state.composer.search) {
      defaults.search = composer.search = sd.search;
      plain(`Web search: ${labelOf(state.connection.searchOptions, sd.search)}`);
    }
    if (sd.reader && sd.reader !== state.composer.reader) {
      defaults.reader = composer.reader = sd.reader;
      plain(`Read documents with: ${sd.reader === "cloud" ? "the cloud model" : "the model on this computer"}`);
    }

    let pinChange: { oldPin: string; newPin: string } | undefined;
    if (pinResetDraft.oldPin || pinResetDraft.newPin || pinResetDraft.confirmPin) {
      plain("Reset password");
      if (!/^[0-9]{6}$/.test(pinResetDraft.oldPin)) {
        errors.push("Old password must be 6 digits.");
      } else if (!/^[0-9]{6}$/.test(pinResetDraft.newPin)) {
        errors.push("New password must be 6 digits.");
      } else if (pinResetDraft.newPin !== pinResetDraft.confirmPin) {
        errors.push("New password and re-entered password do not match.");
      } else {
        pinChange = { oldPin: pinResetDraft.oldPin, newPin: pinResetDraft.newPin };
      }
    }

    const hasSetup = policyChanged || Object.keys(sectionSetup).length > 0 || Object.keys(extra).length > 0;
    const setup: SetupPayload | null = hasSetup
      ? {
          cloudThreshold: cloudSetup?.cloudThreshold ?? 5,
          cloudPlannerAsk: cloudSetup?.cloudPlannerAsk ?? true,
          allowRemoteExtractor: cloudSetup?.allowRemoteExtractor ?? false,
          askBeforeEverySigning: cloudSetup?.askBeforeEverySigning ?? false,
          ...sectionSetup,
          ...extra,
          ...(policyChanged ? { policyCaps, autoApproveLimit } : {}),
        }
      : null;
    return {
      bundle: {
        setup,
        defaults: Object.keys(defaults).length > 0 ? defaults : null,
        composer,
        ...(pinChange ? { pinChange } : {}),
        changes,
        hasLoosening,
        cloudModelAfter: typeof sectionSetup.cloudModel === "string" ? sectionSetup.cloudModel : null,
        redeeming: typeof sectionSetup.ticketCode === "string" && sectionSetup.ticketCode.length > 0,
      },
      error: errors[0] ?? null,
    };
  };

  const requestCloseSettings = () => {
    const { bundle, error } = gatherSettings();
    if (bundle.changes.length > 0) {
      setUnsavedList(bundle.changes);
      setPolicySaveStatus((prev) =>
        prev?.phase === "saving" ? prev : error ? { phase: "error", message: error } : null
      );
      setShowUnsavedSettingsDialog(true);
    } else {
      // A "Not saved" banner stays until the next Save; leaving Settings clears it.
      setSaveBanner(null);
      setWorkspaceMode("chat");
    }
  };

  // Wallet choice (Settings -> Wallet & Bridge): switch to the chosen wallet now and remember it
  // in this browser, so the page connects to it after the PIN next time.
  // The choice is saved in the settings file (page_defaults.wallet) like the other remembered picks.
  const [walletChoiceOverride, setWalletChoiceOverride] = useState<string | null>(null);
  const preferredWallet = walletChoiceOverride ?? state.connection.cloudSetup?.pageDefaults?.wallet ?? null;
  // Any wallet you connect yourself (chooser, header, login) becomes the remembered one, but only once
  // it has actually connected: a locked, rejected or timed-out wallet never replaces a working choice.
  const connectAndRemember = async (connectorId: string) => {
    const ok = await ctrl.connectWallet(connectorId);
    if (ok && connectorId !== preferredWallet) {
      setWalletChoiceOverride(connectorId);
      ctrl.sendDefaults({ wallet: connectorId });
    }
    return ok;
  };

  // A page reload restores every wallet that has approved this site; once the saved choice is known,
  // use that wallet (no popup, it is already approved) and keep only one wallet connected.
  // Only once per page load: afterwards every change is one you made, and must not be undone.
  const savedWalletForRestore = state.connection.cloudSetup ? preferredWallet : undefined;
  const restoreSettledRef = useRef(false);
  useEffect(() => {
    if (restoreSettledRef.current) return;
    if (savedWalletForRestore === undefined || !state.wallet.address) return;
    restoreSettledRef.current = true;
    void ctrl.settleRestoredWallets(savedWalletForRestore);
  }, [ctrl, savedWalletForRestore, state.wallet.address]);

  const handleCopyStaleHash = (hash: string) => {
    if (!navigator.clipboard) return;
    void navigator.clipboard.writeText(hash).then(() => {
      setCopiedStaleHash(hash);
      window.setTimeout(() => setCopiedStaleHash(null), 1800);
    });
  };

  const handleRelogin = () => {
    dispatch({ type: "DISMISS_NOTICE" });
    dispatch({ type: "CLEAR_RUN_WARNINGS" });
    if (state.connection.bridgeStatus === "disconnected") {
      ctrl.reconnectSocket();
    } else {
      ctrl.sendLock();
    }
    setShowUnsavedSettingsDialog(false);
    setShowWalletOverlay(false);
    closeAfterPolicySaveRef.current = false;
    setWorkspaceMode("chat");
    setIsUnlocked(false);
  };

  useEffect(() => {
    if (
      isUnlocked &&
      (!state.connection.pinVerified || state.connection.bridgeStatus === "disconnected")
    ) {
      dispatch({ type: "DISMISS_NOTICE" });
      setShowUnsavedSettingsDialog(false);
      setShowWalletOverlay(false);
      closeAfterPolicySaveRef.current = false;
      setWorkspaceMode("chat");
      setIsUnlocked(false);
    }
  }, [isUnlocked, state.connection.pinVerified, state.connection.bridgeStatus]);

  const openSettingsCategory = (category: SettingsCategory) => {
    setActiveCategory(category);
    setWorkspaceMode("settings");
  };

  const getTargetCloudSetup = (cloudModelId: string | null) =>
    cloudSetup?.models.find((m) => m.id === cloudModelId) ?? cloudSetup?.models[0] ?? null;

  const hasConfiguredApiKey = (cloudModelId: string | null): boolean => {
    if (cloudSetup === null) return true;
    const target = getTargetCloudSetup(cloudModelId);
    if (target?.keySet === true) return true;
    if (target?.kind === "oa") {
      return cloudSetup.models.some((m) => m.kind === "cloud" && m.keySet === true);
    }
    return cloudSetup.models.some((m) => m.kind === "oa" && m.keySet === true);
  };

  const resolveConfiguredCloudModel = (cloudModelId: string | null): string | null => {
    if (!cloudSetup) return cloudModelId;
    const target = getTargetCloudSetup(cloudModelId);
    if (target?.keySet === true) return cloudModelId;
    const readyOa = cloudSetup.models.find((m) => m.kind === "oa" && m.keySet === true);
    if (readyOa) return readyOa.id;
    return cloudModelId;
  };

  const selectedSearchOpt =
    state.connection.searchOptions.find((o) => o.id === state.composer.search) ?? null;
  const tavilyMissingKey =
    selectedSearchOpt?.kind === "tavily" && !selectedSearchOpt.available
      ? selectedSearchOpt
      : null;

  useEffect(() => {
    if (!missingApiKeyPrompt || !cloudSetup) return;
    const target =
      cloudSetup.models.find((m) => m.id === missingApiKeyPrompt.cloudModel) ??
      cloudSetup.models[0] ??
      null;
    if (target?.keySet === true) {
      setMissingApiKeyPrompt(null);
    }
  }, [cloudSetup, missingApiKeyPrompt]);

  const submitPromptNow = (sub: PendingPromptSubmission) => {
    // A node for another network (the wallet switched chains and the picker kept the old node): send the
    // node for the wallet's network instead, and show it in the picker.
    const subRpcOpt = state.connection.rpcOptions.find((o) => o.id === sub.rpc);
    const walletCid = state.wallet.chainId;
    if (subRpcOpt?.chain_id != null && walletCid !== null && subRpcOpt.chain_id !== walletCid) {
      const fixedRpc = pickAvailableRpcId(state.connection.rpcOptions, sub.rpc, state.connection.rpcDefault, walletCid);
      if (fixedRpc && fixedRpc !== sub.rpc) {
        sub = { ...sub, rpc: fixedRpc };
        dispatch({ type: "SET_COMPOSER_RPC", rpc: fixedRpc });
      }
    }
    // Settings -> Signing -> Permit2 expiry "Set every time": a request that names Permit2 first asks when
    // the permission ends (the same word check runs in the app, which refuses the request without it).
    if (
      cloudSetup?.permitExpiryMode === "ask" &&
      typeof sub.permit2Expiry !== "number" &&
      (mentionsPermit2(sub.wireText) || mentionsPermit2(sub.displayText))
    ) {
      setMissingApiKeyPrompt(null);
      setPermit2ExpiryPrompt(sub);
      return;
    }
    setPermit2ExpiryPrompt(null);
    lastSubmittedRef.current = {
      displayText: sub.displayText,
      wireText: sub.wireText,
      attachments: sub.attachments,
    };
    setMissingApiKeyPrompt(null);
    ctrl.sendPrompt(
      sub.wireText,
      sub.attachments,
      sub.reader,
      sub.preview,
      sub.rpc,
      sub.model,
      sub.cloudModel,
      sub.rpcVerify,
      sub.askBeforeEvery,
      sub.exchange,
      sub.displayText,
      sub.search,
      sub.permit2Expiry
    );
  };

  const handleRunPrompt = (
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
  ) => {
    const displayText =
      buildDisplayTextWithPastes(state.composer.text, state.composer.pastes).trim() ||
      wireText.trim();
    const effectiveCloudModel = resolveConfiguredCloudModel(cloudModel);
    const sub: PendingPromptSubmission = {
      wireText,
      attachments,
      reader,
      preview,
      rpc,
      model,
      cloudModel: effectiveCloudModel,
      rpcVerify,
      askBeforeEvery,
      exchange,
      search,
      displayText,
    };
    if (!hasConfiguredApiKey(effectiveCloudModel)) {
      setMissingApiKeyPrompt(sub);
      return;
    }
    submitPromptNow(sub);
  };

  const handleResetRun = () => {
    lastSubmittedRef.current = null;
    setMissingApiKeyPrompt(null);
    setEditingPrompt(false);
    setPromptEditDraft("");
    ctrl.resetRun();
  };

  // Copy / Edit under the sent prompt (shown on hover, like chat apps).
  const [promptCopied, setPromptCopied] = useState(false);
  const sentPromptText = () => (lastSubmittedRef.current?.displayText || state.run.requestText || "").trim();
  const handleCopyPrompt = () => {
    const text = sentPromptText();
    if (!text || !navigator.clipboard) return;
    void navigator.clipboard.writeText(text).then(() => {
      setPromptCopied(true);
      window.setTimeout(() => setPromptCopied(false), 1600);
    });
  };
  // Edit the sent prompt in place (like chat apps): the bubble becomes a text box; sending runs the
  // edited text as a new request with the same settings and attachments.
  const [editingPrompt, setEditingPrompt] = useState(false);
  const [promptEditDraft, setPromptEditDraft] = useState("");
  const [promptEditPastes, setPromptEditPastes] = useState<PasteRange[]>([]);
  useEffect(() => {
    if (state.run.active || !state.run.requestText) {
      setEditingPrompt(false);
    }
  }, [state.run.active, state.run.requestText]);
  const handleEditPrompt = () => {
    if (state.run.active) return;
    const wire = lastSubmittedRef.current?.wireText;
    if (wire) {
      const parsed = parseWireTextToComposer(wire);
      if (!parsed.text) return;
      setPromptEditDraft(parsed.text);
      setPromptEditPastes(parsed.pastes);
      setEditingPrompt(true);
      return;
    }
    const text = sentPromptText();
    if (!text) return;
    setPromptEditDraft(text);
    setPromptEditPastes([]);
    setEditingPrompt(true);
  };
  const cancelPromptEdit = () => {
    setEditingPrompt(false);
    setPromptEditDraft("");
    setPromptEditPastes([]);
  };
  const sendPromptEdit = (wireText: string, displayText: string): boolean => {
    const ok = handleRetryPrompt(wireText, displayText);
    if (ok) {
      setEditingPrompt(false);
      setPromptEditDraft("");
      setPromptEditPastes([]);
    }
    return ok;
  };

  // Steps of the last run that were already sent to the wallet. After "wallet changed" we must not
  // replay the request: per-run caps would restart and a sent step could repeat.
  const broadcastRows = state.run.doneRows.filter(
    (r) => !r.error && (r.txHash || r.tx || (isSigningTool(r.tool) && r.status === "ok"))
  );
  const walletChangedRun =
    state.notice?.code === "wallet_changed" || state.run.error?.code === "wallet_changed";
  const retryBlockedByBroadcast = walletChangedRun && broadcastRows.length > 0;

  const handleRetryPrompt = (editedWireText?: string, editedDisplayText?: string): boolean => {
    if (state.run.active || composerDisabledReason !== null) return false;
    if (retryBlockedByBroadcast) return false;
    const fallbackText = state.run.requestText.trim();
    const saved = lastSubmittedRef.current;
    const displayText = editedDisplayText ?? editedWireText ?? (saved?.displayText || fallbackText);
    const wireText = editedWireText ?? (saved?.wireText || fallbackText);
    if (!wireText) return false;
    const attachments = saved?.attachments ?? [];
    const selectedRpcOpt =
      state.connection.rpcOptions.find((o) => o.id === state.composer.rpc) ??
      state.connection.rpcOptions[0] ??
      null;
    const isRemoteRpc = selectedRpcOpt?.kind === "remote";
    const readerChoice: ReaderChoice = state.connection.cloudReaderAvailable
      ? state.composer.reader
      : "local";
    const effectiveCloudModel = resolveConfiguredCloudModel(state.composer.cloudModel);
    const sub: PendingPromptSubmission = {
      wireText,
      attachments,
      reader: readerChoice,
      preview: state.composer.preview,
      rpc: state.composer.rpc,
      model: state.composer.model,
      cloudModel: effectiveCloudModel,
      rpcVerify: isRemoteRpc
        ? !torOn && cloudSetup?.helios?.ok !== false && state.composer.rpcVerify && selectedRpcOpt?.helios !== false
        : undefined,
      askBeforeEvery: state.composer.askBeforeEvery,
      exchange: state.composer.exchange,
      search: state.composer.search,
      displayText,
    };
    if (!hasConfiguredApiKey(effectiveCloudModel)) {
      setMissingApiKeyPrompt(sub);
      return true;
    }
    submitPromptNow(sub);
    return true;
  };

  // "Switch to cloud model" after a local timeout: when the app confirms the planner switch, start the
  // same request over on the cloud model instead of asking the user to press Start over.
  useEffect(() => {
    const notice = state.connection.setupNotice;
    if (!notice || !cloudRetryPendingRef.current) return;
    cloudRetryPendingRef.current = false;
    if (!notice.ok) {
      setCloudSwitchNote(`Could not switch the planner to the cloud model: ${notice.message}`);
      return;
    }
    setCloudSwitchNote(null);
    handleRetryPrompt();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.connection.setupNotice]);

  const handleUpdateToken = (symbol: string, patch: Partial<TokenCapPolicy>) => {
    setTokens((prev) =>
      prev.map((t) => (t.symbol === symbol ? { ...t, ...patch } : t))
    );
  };

  /** Forget every unsaved edit in Settings (tokens back to the saved caps, panels back to saved values). */
  const discardSettingsDrafts = () => {
    const liveTokens = tokensFromCloudSetup(state.connection.cloudSetup, state.wallet.chainId);
    setTokens(liveTokens ?? INITIAL_TOKENS);
    for (const section of [setupSectionRef, signingSectionRef, llamaSectionRef, webSearchSectionRef, addressBookSectionRef, blocklistSectionRef, toolsSectionRef]) {
      section.current?.reset();
    }
    setSimpleDraft({});
    setPinResetDraft({ oldPin: "", newPin: "", confirmPin: "" });
  };

  const handleDiscardAndCloseSettings = () => {
    discardSettingsDrafts();
    setPendingPolicySave(null);
    closeAfterPolicySaveRef.current = false;
    setPolicySaveStatus(null);
    setShowUnsavedSettingsDialog(false);
    setWorkspaceMode("chat");
  };

  /** The one Save in Settings. With closeAfter (the "Save and close" button) Settings closes once saved. */
  const handleSaveSettings = (closeAfter: boolean) => {
    if (policySaveStatus?.phase === "saving") return;
    const { bundle, error } = gatherSettings();
    if (error) {
      setPolicySaveStatus({ phase: "error", message: error });
      showSaveBanner(`Not saved: ${error}`, 0);
      return;
    }
    if (bundle.changes.length === 0) {
      setShowUnsavedSettingsDialog(false);
      setPolicySaveStatus(null);
      if (closeAfter) setWorkspaceMode("chat");
      else showSaveBanner("Nothing to save: no settings were changed.", 2000);
      return;
    }
    // A Save that raises a limit is confirmed first, unless it came from "Save and close" (that
    // dialog already listed the changes, with the raised limits marked).
    if (bundle.hasLoosening && !closeAfter) {
      closeAfterPolicySaveRef.current = false;
      setPendingPolicySave(bundle);
      return;
    }
    sendSettingsBundle(bundle, closeAfter);
  };

  const handleSaveAndCloseSettings = () => handleSaveSettings(true);

  const showSaveBanner = useCallback((text: string, durationMs = 2600) => {
    if (saveBannerTimerRef.current !== null) {
      window.clearTimeout(saveBannerTimerRef.current);
      saveBannerTimerRef.current = null;
    }
    setSaveBanner(text);
    if (durationMs > 0) {
      saveBannerTimerRef.current = window.setTimeout(() => {
        saveBannerTimerRef.current = null;
        setSaveBanner(null);
      }, durationMs);
    }
  }, []);

  useEffect(() => {
    return () => {
      if (saveBannerTimerRef.current !== null) {
        window.clearTimeout(saveBannerTimerRef.current);
      }
    };
  }, []);

  // A picker choice the app refused (for example an RPC node whose API key is missing): say why.
  useEffect(() => {
    const notice = state.connection.defaultsNotice;
    if (!notice || notice.ok) return;
    showSaveBanner(`Not remembered: ${notice.message}`, 8000);
  }, [state.connection.defaultsNotice, showSaveBanner]);

  const clearPolicySaveTimer = () => {
    if (policySaveTimerRef.current !== null) {
      window.clearTimeout(policySaveTimerRef.current);
      policySaveTimerRef.current = null;
    }
  };

  useEffect(() => () => clearPolicySaveTimer(), []);

  const failPolicySave = useCallback(
    (message: string) => {
      pendingPolicySaveRef.current = false;
      pendingPinChangeRef.current = false;
      closeAfterPolicySaveRef.current = false;
      setPolicySaveStatus({ phase: "error", message });
      showSaveBanner(`Not saved: ${message}`, 0);
    },
    [showSaveBanner]
  );

  /** After the app saved the setup (or when there was none): remember the pickers, clear the drafts. */
  const finishSettingsSave = (bundle: SettingsBundle, closeAfter: boolean, bannerText = "Settings saved.") => {
    if (bundle.defaults) ctrl.sendDefaults(bundle.defaults);
    const c = bundle.composer;
    if (c.preview !== undefined) dispatch({ type: "SET_COMPOSER_PREVIEW", preview: c.preview });
    if (c.rpc) dispatch({ type: "SET_COMPOSER_RPC", rpc: c.rpc });
    if (c.rpcVerify !== undefined) dispatch({ type: "SET_COMPOSER_RPC_VERIFY", rpcVerify: c.rpcVerify });
    if (c.exchange) dispatch({ type: "SET_COMPOSER_EXCHANGE", exchange: c.exchange });
    if (c.model) dispatch({ type: "SET_COMPOSER_MODEL", model: c.model });
    if (c.search) dispatch({ type: "SET_COMPOSER_SEARCH", search: c.search });
    if (c.reader) dispatch({ type: "SET_COMPOSER_READER", reader: c.reader });
    const cloudModel = c.cloudModel ?? bundle.cloudModelAfter;
    if (cloudModel) {
      dispatch({ type: "SET_COMPOSER_CLOUD_MODEL", cloudModel });
      if (!c.cloudModel) rememberChoice({ cloudModel });
    }
    for (const section of [setupSectionRef, signingSectionRef, llamaSectionRef, webSearchSectionRef, addressBookSectionRef, blocklistSectionRef, toolsSectionRef]) {
      section.current?.reset();
    }
    setSimpleDraft({});
    setPinResetDraft({ oldPin: "", newPin: "", confirmPin: "" });
    setPolicySaveStatus(null);
    showSaveBanner(bannerText, 2600);
    if (closeAfter) {
      setShowUnsavedSettingsDialog(false);
      setWorkspaceMode("chat");
    }
  };

  /** Send one Save: password change (if any), then the setup message (if any), then the remembered choices. */
  const sendSettingsBundle = (bundle: SettingsBundle, closeAfter: boolean): boolean => {
    if (state.run.active) {
      failPolicySave("a request is still running. Wait for it to finish (or stop it), then save.");
      return false;
    }
    if (bundle.pinChange) {
      if (!pinVerified || state.connection.bridgeStatus === "disconnected") {
        failPolicySave("the access layer is not connected. Start it (or reconnect), then save again.");
        return false;
      }
      const sent = ctrl.sendChangePin(bundle.pinChange.oldPin, bundle.pinChange.newPin);
      if (!sent) {
        failPolicySave("the access layer is not connected. Start it (or reconnect), then save again.");
        return false;
      }
      savingBundleRef.current = bundle;
      pendingPinChangeRef.current = true;
      closeAfterPolicySaveRef.current = closeAfter;
      setPolicySaveStatus({ phase: "saving", message: "Saving password..." });
      showSaveBanner("Saving password...", 0);
      clearPolicySaveTimer();
      policySaveTimerRef.current = window.setTimeout(() => {
        policySaveTimerRef.current = null;
        if (!pendingPinChangeRef.current) return;
        failPolicySave("no answer from the access layer. Restart the backend if it was recently updated, then try again.");
      }, 15000);
      return true;
    }
    if (!bundle.setup) {
      if (!pinVerified || state.connection.bridgeStatus === "disconnected") {
        failPolicySave("the access layer is not connected. Start it (or reconnect), then save again.");
        return false;
      }
      finishSettingsSave(bundle, closeAfter);
      return true;
    }
    const sent = ctrl.sendSetup(bundle.setup);
    if (!sent) {
      failPolicySave("the access layer is not connected. Start it (or reconnect), then save again.");
      return false;
    }
    savingBundleRef.current = bundle;
    pendingPolicySaveRef.current = true;
    closeAfterPolicySaveRef.current = closeAfter;
    const savingText = bundle.redeeming ? "Redeeming tickets and saving settings..." : "Saving settings...";
    setPolicySaveStatus({ phase: "saving", message: savingText });
    showSaveBanner(savingText, 0);
    clearPolicySaveTimer();
    policySaveTimerRef.current = window.setTimeout(() => {
      policySaveTimerRef.current = null;
      if (!pendingPolicySaveRef.current) return;
      failPolicySave("no answer from the access layer. Check that it is still running, then save again.");
    }, bundle.redeeming ? 150000 : 15000);
    return true;
  };

  useEffect(() => {
    const res = state.connection.pinResult;
    if (!res || res.seq === handledPinChangeSeqRef.current) return;
    handledPinChangeSeqRef.current = res.seq;
    if (!pendingPinChangeRef.current) return;
    pendingPinChangeRef.current = false;
    clearPolicySaveTimer();
    const bundle = savingBundleRef.current;
    const shouldClose = closeAfterPolicySaveRef.current;
    if (!res.ok) {
      savingBundleRef.current = null;
      failPolicySave(res.message);
      return;
    }
    setPinResetDraft({ oldPin: "", newPin: "", confirmPin: "" });
    if (bundle?.setup) {
      sendSettingsBundle({ ...bundle, pinChange: undefined }, shouldClose);
    } else {
      savingBundleRef.current = null;
      closeAfterPolicySaveRef.current = false;
      if (bundle) {
        finishSettingsSave(bundle, shouldClose, res.message || "Password updated.");
      } else {
        setPolicySaveStatus(null);
        showSaveBanner(res.message || "Password updated.", 2600);
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.connection.pinResult, failPolicySave, showSaveBanner]);

  useEffect(() => {
    const notice = state.connection.setupNotice;
    if (!notice || !pendingPolicySaveRef.current) return;
    clearPolicySaveTimer();
    if (!notice.ok) {
      // The edits stay on screen, unsaved; the reason is shown in the dialog and the banner.
      const reason =
        notice.code === "pin_required"
          ? "enter your pincode again, then save."
          : /run is already active/i.test(notice.message)
            ? "a request is still running. Wait for it to finish (or stop it), then save."
            : notice.message;
      failPolicySave(reason);
      return;
    }
    pendingPolicySaveRef.current = false;
    const shouldClose = closeAfterPolicySaveRef.current;
    closeAfterPolicySaveRef.current = false;
    const bundle = savingBundleRef.current;
    savingBundleRef.current = null;
    if (bundle) finishSettingsSave(bundle, shouldClose);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.connection.setupNotice, showSaveBanner, failPolicySave]);

  useEffect(() => {
    const notice = state.connection.setupNotice;
    if (!notice || !pendingRemoveTokenRef.current) return;
    const symbol = pendingRemoveTokenRef.current;
    pendingRemoveTokenRef.current = null;
    showSaveBanner(
      notice.ok ? `Removed ${symbol} from this network.` : explainTokenError(notice.code, notice.message),
      notice.ok ? 2600 : 4000
    );
  }, [state.connection.setupNotice, showSaveBanner]);

  const handleRemoveToken = (tok: TokenCapPolicy) => {
    if (state.wallet.chainId === null || !tok.address) return;
    const sent = ctrl.sendSetup({
      cloudThreshold: cloudSetup?.cloudThreshold ?? 5,
      cloudPlannerAsk: cloudSetup?.cloudPlannerAsk ?? true,
      allowRemoteExtractor: cloudSetup?.allowRemoteExtractor ?? false,
      askBeforeEverySigning: cloudSetup?.askBeforeEverySigning ?? false,
      removeToken: {
        chainId: state.wallet.chainId,
        address: tok.address,
      },
    });
    if (sent) {
      pendingRemoveTokenRef.current = tok.symbol;
      showSaveBanner(`Removing ${tok.symbol}...`, 10000);
    } else {
      showSaveBanner(explainTokenError("disconnected"), 3200);
    }
  };

  useEffect(() => {
    const notice = state.connection.setupNotice;
    if (!notice || !pendingSearchKeyActionRef.current) return;
    const { action, label } = pendingSearchKeyActionRef.current;
    pendingSearchKeyActionRef.current = null;
    showSaveBanner(
      notice.ok ? `${action === "save" ? "Saved" : "Deleted"} ${label} API key.` : notice.message,
      notice.ok ? 2600 : 4000
    );
  }, [state.connection.setupNotice, showSaveBanner]);

  const handleSearchKeyAction = (
    action: "save" | "delete",
    searchId: string,
    label: string,
    searchApiKey?: string
  ): boolean => {
    const sent = ctrl.sendSetup({
      cloudThreshold: cloudSetup?.cloudThreshold ?? 5,
      cloudPlannerAsk: cloudSetup?.cloudPlannerAsk ?? true,
      allowRemoteExtractor: cloudSetup?.allowRemoteExtractor ?? false,
      askBeforeEverySigning: cloudSetup?.askBeforeEverySigning ?? false,
      search: searchId,
      ...(action === "save" ? { searchApiKey } : { clearSearchApiKey: true }),
    });
    if (sent) {
      pendingSearchKeyActionRef.current = { action, label };
      showSaveBanner(`${action === "save" ? "Saving" : "Deleting"} ${label} API key...`, 10000);
      return true;
    }
    showSaveBanner("The access layer is not connected. Start it (or reconnect), then try again.", 3200);
    return false;
  };

  useEffect(() => {
    const notice = state.connection.setupNotice;
    if (!notice || !pendingModelSecretActionRef.current) return;
    const { action, label } = pendingModelSecretActionRef.current;
    pendingModelSecretActionRef.current = null;
    showSaveBanner(
      notice.ok ? `${action === "save" ? "Saved" : "Deleted"} ${label}.` : notice.message,
      notice.ok ? 2600 : 4000
    );
  }, [state.connection.setupNotice, showSaveBanner]);

  const handleModelSecretAction = (
    action: "save" | "delete",
    payload: Partial<SetupPayload>,
    label: string
  ): boolean => {
    const sent = ctrl.sendSetup({
      cloudThreshold: cloudSetup?.cloudThreshold ?? 5,
      cloudPlannerAsk: cloudSetup?.cloudPlannerAsk ?? true,
      allowRemoteExtractor: cloudSetup?.allowRemoteExtractor ?? false,
      askBeforeEverySigning: cloudSetup?.askBeforeEverySigning ?? false,
      ...payload,
    });
    if (sent) {
      pendingModelSecretActionRef.current = { action, label };
      showSaveBanner(`${action === "save" ? "Saving" : "Deleting"} ${label}...`, 10000);
      return true;
    }
    showSaveBanner("The access layer is not connected. Start it (or reconnect), then try again.", 3200);
    return false;
  };

  useEffect(() => {
    if (workspaceMode !== "settings") return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (showWalletOverlay) return;
      event.preventDefault();
      if (pendingPolicySave) {
        closeAfterPolicySaveRef.current = false;
        setPendingPolicySave(null);
        return;
      }
      if (showUnsavedSettingsDialog) {
        setShowUnsavedSettingsDialog(false);
        return;
      }
      if (showLogsModal) {
        setShowLogsModal(false);
        return;
      }
      requestCloseSettings();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [
    workspaceMode,
    showWalletOverlay,
    pendingPolicySave,
    showUnsavedSettingsDialog,
    showLogsModal,
    requestCloseSettings,
  ]);

  const confirmSavePolicy = () => {
    if (!pendingPolicySave) return;
    const bundle = pendingPolicySave;
    setPendingPolicySave(null);
    sendSettingsBundle(bundle, closeAfterPolicySaveRef.current);
  };

  const handleResetPolicy = () => {
    const liveTokens = tokensFromCloudSetup(
      state.connection.cloudSetup,
      state.wallet.chainId
    );
    if (liveTokens) {
      setTokens(liveTokens);
    }
    setPendingPolicySave(null);
    showSaveBanner(
      liveTokens
        ? "Policy reset to current backend settings."
        : "No backend policy loaded; kept current limits.",
      2600
    );
  };

  const bridgeReady =
    state.connection.bridgeStatus === "connected" ||
    state.connection.bridgeStatus === "awaiting_wallet";

  const renderSettingsPickers = (sections: ComposerSection[]) => (
    <ComposerPanel
      mode="settings"
      sections={sections}
      text={state.composer.text}
      pastes={state.composer.pastes}
      docs={state.composer.docs}
      reader={simpleDraft.reader ?? state.composer.reader}
      preview={simpleDraft.preview ?? state.composer.preview}
      askBeforeEvery={state.composer.askBeforeEvery}
      cloudReaderAvailable={state.connection.cloudReaderAvailable}
      rpcOptions={state.connection.rpcOptions}
      selectedRpc={simpleDraft.rpc ?? state.composer.rpc}
      rpcVerify={simpleDraft.rpcVerify ?? state.composer.rpcVerify}
      torOn={torOn}
      heliosProblem={cloudSetup?.helios?.ok === false ? cloudSetup.helios.detail : undefined}
      walletChainId={state.wallet.chainId}
      modelOptions={state.connection.modelOptions}
      selectedModel={simpleDraft.model ?? state.composer.model}
      selectedCloudModel={simpleDraft.cloudModel ?? state.composer.cloudModel}
      exchangeOptions={state.connection.exchangeOptions}
      selectedExchange={simpleDraft.exchange ?? state.composer.exchange}
      searchOptions={state.connection.searchOptions}
      selectedSearch={simpleDraft.search ?? state.composer.search}
      error={state.composer.error}
      disabledReason={composerDisabledReason}
      runActive={state.run.active}
      canStop={state.run.active}
      stopRequested={state.run.stopRequested}
      onTextChange={(text) =>
        dispatch({ type: "SET_COMPOSER_TEXT", text })
      }
      onAcceptPaste={(text, start, end) =>
        dispatch({ type: "ACCEPT_PASTE", text, start, end })
      }
      onRemovePaste={(id) =>
        dispatch({ type: "REMOVE_PASTE", id })
      }
      onReaderChange={(reader) => editDraft({ reader })}
      onPreviewChange={(preview) => editDraft({ preview })}
      onRpcChange={(rpc) => editDraft({ rpc })}
      onRpcVerifyChange={(rpcVerify) => editDraft({ rpcVerify })}
      onModelChange={(model) => editDraft({ model })}
      onCloudModelChange={(cloudModel) => editDraft({ cloudModel })}
      onExchangeChange={(exchange) => editDraft({ exchange })}
      onSearchChange={(search) => editDraft({ search })}
      onAddDoc={(doc) => dispatch({ type: "ADD_DOC", doc })}
      onRemoveDoc={(id) => dispatch({ type: "REMOVE_DOC", id })}
      onError={(error) =>
        dispatch({ type: "SET_COMPOSER_ERROR", error })
      }
      onRun={handleRunPrompt}
      onStop={() => ctrl.sendStop()}
    />
  );

  const setupElement = (
    <SetupPanel
      ref={setupSectionRef}
      bridgeReady={bridgeReady}
      runActive={state.run.active}
      setup={settingsView}
      modelOptions={state.connection.modelOptions}
      selectedCloudModel={resolveConfiguredCloudModel(state.composer.cloudModel)}
      torOn={torOn}
      setupNotice={state.connection.setupNotice}
      onListModels={listModels}
      onModelSecretAction={handleModelSecretAction}
    />
  );
  const signingElement = (
    <SigningPanel
      ref={signingSectionRef}
      bridgeReady={bridgeReady}
      runActive={state.run.active}
      setup={settingsView}
    />
  );
  const llamaElement = (
    <LlamaCppPanel
      ref={llamaSectionRef}
      bridgeReady={bridgeReady}
      runActive={state.run.active}
      setup={settingsView}
      modelPicker={renderSettingsPickers(["localModel"])}
    />
  );
  const webSearchElement = (
    <WebSearchPanel
      ref={webSearchSectionRef}
      bridgeReady={bridgeReady}
      runActive={state.run.active}
      searchOptions={state.connection.searchOptions}
      setupNotice={state.connection.setupNotice}
      onSearchKeyAction={handleSearchKeyAction}
    />
  );


  const addTokenElement = (
    <AddTokenPanel
      bridgeReady={bridgeReady}
      runActive={state.run.active}
      walletConnected={Boolean(state.wallet.address)}
      walletName={state.wallet.walletName}
      chainId={state.wallet.chainId}
      setupNotice={state.connection.setupNotice}
      onLookupToken={lookupToken}
      onAddToken={(addToken) =>
        ctrl.sendSetup({
          cloudThreshold: cloudSetup?.cloudThreshold ?? 5,
          cloudPlannerAsk: cloudSetup?.cloudPlannerAsk ?? true,
          allowRemoteExtractor: cloudSetup?.allowRemoteExtractor ?? false,
          askBeforeEverySigning: cloudSetup?.askBeforeEverySigning ?? false,
          addToken,
        })
      }
      onWatchAsset={watchWalletAsset}
    />
  );

  const addressBookElement = (
    <AddressBookPanel
      ref={addressBookSectionRef}
      bridgeReady={bridgeReady}
      runActive={state.run.active}
      setup={settingsView}
      chainId={state.wallet.chainId}
    />
  );
  const blocklistElement = (
    <BlocklistPanel
      ref={blocklistSectionRef}
      bridgeReady={bridgeReady}
      runActive={state.run.active}
      setup={settingsView}
    />
  );
  const toolsElement = (
    <ToolsPanel
      ref={toolsSectionRef}
      setup={settingsView}
      disabled={state.run.active}
    />
  );
  const headerElement = (
    <HeaderBar
      // A new panel each time Settings opens or this tab is shown again, so a wallet picked but not
      // connected is forgotten and the dropdown shows the connected one.
      key={`wallet-panel-${workspaceMode}-${activeCategory}`}
      port={state.connection.port}
      bridgeStatus={state.connection.bridgeStatus}
      statusMessage={state.connection.statusMessage}
      connectors={state.wallet.connectors}
      preferredWalletId={preferredWallet}
      walletName={state.wallet.walletName}
      activeConnectorId={state.wallet.activeConnectorId}
      walletLocked={state.run.active}
      address={state.wallet.address}
      accounts={state.wallet.accounts}
      chainId={state.wallet.chainId}
      connectError={state.wallet.connectError}
      nextStep={nextStep}
      onConnectWallet={(id) => connectAndRemember(id)}
      onDisconnectWallet={() => {
        void ctrl.disconnectWallet();
      }}
      onSelectAccount={(addr) => {
        ctrl.selectAccount(addr);
        handleResetRun();
      }}
      onReconnectBridge={() => ctrl.reconnectSocket()}
      onClose={requestCloseSettings}
      offline={browserOffline && offlineDismissed}
      onShowOfflineInfo={() => setOfflineDismissed(false)}
    />
  );

  return (
    <>
      <NoInternetOverlay
        dismissed={offlineDismissed}
        onOfflineChange={(isOffline) => {
          setBrowserOffline(isOffline);
          if (!isOffline) setOfflineDismissed(false);
        }}
        onContinueOffline={() => setOfflineDismissed(true)}
        onReopen={() => setOfflineDismissed(false)}
      />

      <WalletOverlay
        open={showWalletOverlay}
        onClose={() => setShowWalletOverlay(false)}
        activeAddress={state.wallet.address}
        accounts={state.wallet.accounts}
        walletName={state.wallet.walletName}
        chainId={state.wallet.chainId}
        tokensByChain={state.connection.cloudSetup?.tokens}
        getWalletProvider={() => ctrl.getWalletProvider()}
      />

      <LoginGate
        unlocked={isUnlocked}
        onUnlock={() => {
          if (state.connection.pinVerified) {
            setIsUnlocked(true);
          }
        }}
        connectors={state.wallet.connectors}
        preferredWalletId={preferredWallet}
        settingsReady={state.connection.cloudSetup !== null}
        walletName={state.wallet.walletName}
        address={state.wallet.address}
        chainId={state.wallet.chainId}
        connectError={state.wallet.connectError}
        onConnectWallet={(id) => {
          void connectAndRemember(id);
        }}
        onDisconnectWallet={() => {
          void ctrl.disconnectWallet();
        }}
        bridgeStatus={state.connection.bridgeStatus}
        onReconnectBridge={() => ctrl.reconnectSocket()}
        onCancelSession={() => ctrl.sendLock()}
        pinConfigured={state.connection.pinConfigured}
        pinVerified={state.connection.pinVerified}
        pinPending={state.connection.pinPending}
        pinResult={state.connection.pinResult}
        onSubmitPin={(mode, pin) => ctrl.sendPinAuth(mode, pin)}
        renderWelcome={renderWelcome}
      />

      {isUnlocked ? (
        <div className="kibo-shell">
          <div className="kibo-workspace">
            <aside
              className={
                sidebarExpanded
                  ? "kibo-sidebar"
                  : "kibo-sidebar kibo-sidebar-collapsed"
              }
              aria-label="Workspace navigation"
            >
              <div className="kibo-sidebar-inner">
                <div className="kibo-sidebar-header">
                  <div className="kibo-sidebar-brand" aria-label="Kibo">
                    <div className="kibo-brand-badge kibo-brand-badge-xs">
                      <KiboLogo className="kibo-eth-icon" />
                    </div>
                    <span className="kibo-brand-wordmark kibo-top-strip-wordmark">
                      <span>K</span>
                      <span className="kibo-i">
                        <span className="kibo-i-dot" aria-hidden="true" />
                        {"\u0131"}
                      </span>
                      <span>bo</span>
                    </span>
                  </div>
                  <button
                    type="button"
                    className="kibo-sidebar-toggle"
                    aria-expanded={sidebarExpanded}
                    aria-label={sidebarExpanded ? "Collapse sidebar" : "Expand sidebar"}
                    data-tooltip={sidebarExpanded ? "Collapse sidebar" : "Expand sidebar"}
                    onClick={() => setSidebarExpanded((prev) => !prev)}
                  >
                    {sidebarExpanded ? "→ ←" : "← →"}
                  </button>
                </div>

              <div className="kibo-sidebar-scroll">
                {sidebarExpanded ? (
                  <div className="kibo-sidebar-egress-box">
                    <WhatLeftPanel
                      heading="What's left the system?"
                      phase={state.run.phase}
                      egress={state.run.egress}
                      runRecord={state.run.runRecord}
                      displayNames={state.displayNames}
                    />
                  </div>
                ) : null}
              </div>

              <div className="kibo-sidebar-footer">
                <div className="kibo-sidebar-footer-actions">
                  {state.wallet.address ? (
                    <button
                      type="button"
                      className="kibo-nav-btn kibo-disconnect-btn"
                      data-tooltip="Disconnect wallet"
                      aria-label="Disconnect wallet"
                      onClick={() => {
                        void ctrl.disconnectWallet();
                      }}
                    >
                      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                        <path
                          d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"
                          stroke="currentColor"
                          strokeWidth="2"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                        />
                      </svg>
                      <span className="kibo-nav-label">Disconnect wallet</span>
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className="kibo-nav-btn kibo-lock-btn"
                    data-tooltip="Lock wallet"
                    aria-label="Lock wallet"
                    onClick={() => {
                      ctrl.sendLock();
                      setShowUnsavedSettingsDialog(false);
                      setShowWalletOverlay(false);
                      closeAfterPolicySaveRef.current = false;
                      setWorkspaceMode("chat");
                      setIsUnlocked(false);
                    }}
                  >
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                      <rect
                        x="5"
                        y="11"
                        width="14"
                        height="10"
                        rx="2"
                        stroke="currentColor"
                        strokeWidth="2"
                      />
                      <path
                        d="M8 11V7a4 4 0 1 1 8 0v4"
                        stroke="currentColor"
                        strokeWidth="2"
                        strokeLinecap="round"
                      />
                    </svg>
                    <span className="kibo-nav-label">Lock</span>
                  </button>
                </div>
                <div className="kibo-sidebar-footer-actions">
                  <button
                    type="button"
                    className={
                      workspaceMode === "settings"
                        ? "kibo-nav-btn kibo-settings-footer-btn kibo-nav-btn-active"
                        : "kibo-nav-btn kibo-settings-footer-btn"
                    }
                    data-tooltip="Settings"
                    aria-label="Settings"
                    onClick={() => openSettingsCategory("wallet")}
                  >
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                      <path d="M12 15.5A3.5 3.5 0 0 1 8.5 12 3.5 3.5 0 0 1 12 8.5a3.5 3.5 0 0 1 3.5 3.5 3.5 3.5 0 0 1-3.5 3.5m7.43-2.53c.04-.32.07-.64.07-.97 0-.33-.03-.66-.07-1l2.11-1.63c.19-.15.24-.42.12-.64l-2-3.46c-.12-.22-.39-.31-.61-.22l-2.49 1c-.52-.39-1.06-.73-1.69-.98l-.37-2.65A.506.506 0 0 0 14 2h-4c-.25 0-.46.18-.5.42l-.37 2.65c-.63.25-1.17.59-1.69.98l-2.49-1c-.22-.09-.49 0-.61.22l-2 3.46c-.13.22-.07.49.12.64L4.57 11c-.04.34-.07.67-.07 1 0 .33.03.65.07.97l-2.11 1.66c-.19.15-.25.42-.12.64l2 3.46c.12.22.39.3.61.22l2.49-1.01c.52.4 1.06.74 1.69.99l.37 2.65c.04.24.25.42.5.42h4c.25 0 .46-.18.5-.42l.37-2.65c.63-.26 1.17-.59 1.69-.99l2.49 1.01c.22.08.49 0 .61-.22l2-3.46c.12-.22.07-.49-.12-.64l-2.11-1.66Z" />
                    </svg>
                    <span className="kibo-nav-label">SETTINGS</span>
                  </button>
                  <button
                    type="button"
                    className={
                      showWalletOverlay
                        ? "kibo-nav-btn kibo-settings-footer-btn kibo-nav-btn-active"
                        : "kibo-nav-btn kibo-settings-footer-btn"
                    }
                    data-tooltip="Your Wallet"
                    aria-label="Your Wallet"
                    onClick={() => setShowWalletOverlay(true)}
                  >
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                      <path
                        d="M3 7a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z"
                        stroke="currentColor"
                        strokeWidth="2"
                        strokeLinejoin="round"
                      />
                      <path
                        d="M16 12h5v4h-5a2 2 0 0 1 0-4Z"
                        stroke="currentColor"
                        strokeWidth="2"
                        strokeLinejoin="round"
                      />
                    </svg>
                    <span className="kibo-nav-label">Your Wallet</span>
                  </button>
                </div>
              </div>
            </div>
          </aside>

          <div className="kibo-main">
            {state.run.plannedNodes.length > 0 || state.run.graphEvents.length > 0 ? (
              <div className="kibo-graph-dock">
                <PlanView
                  plannedNodes={state.run.plannedNodes}
                  graphEvents={state.run.graphEvents}
                  compactForSigning={Boolean(state.pending.request)}
                  runFinished={state.run.phase === "done"}
                  displayNames={state.displayNames}
                />
              </div>
            ) : null}

            <div className="kibo-chat-body-split">
              <div className="kibo-chat-right-column">
                <main ref={chatStreamRef} className="kibo-chat-stream">
                  {state.staleTxNotices.length > 0 ? (
                    <div className="warn-card-stack" role="status" aria-live="polite" aria-label="Late wallet transactions">
                      {state.staleTxNotices.map((hash) => (
                        <WarnCard
                          key={hash}
                          title="A wallet transaction was still sent"
                          onDismiss={() => dispatch({ type: "DISMISS_STALE_TX_NOTICE", hash })}
                        >
                          <p>
                            A transaction you approved in your wallet was sent although the run was stopped or had already ended:{" "}
                            <code className="tx-hash" title={hash}>{shortenAddress(hash)}</code>. Sending cannot be undone; it is not part of any current run.
                          </p>
                          <div className="warn-card-actions">
                            {explorerTxUrl(hash, state.wallet.chainId) ? (
                              <a
                                href={explorerTxUrl(hash, state.wallet.chainId)!}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="btn btn-ghost btn-sm"
                              >
                                View on explorer
                              </a>
                            ) : null}
                            <button type="button" className="btn btn-ghost btn-sm" onClick={() => handleCopyStaleHash(hash)}>
                              {copiedStaleHash === hash ? "Copied" : "Copy hash"}
                            </button>
                          </div>
                        </WarnCard>
                      ))}
                    </div>
                  ) : null}

                  {state.notice ? (
                    <WarnCard
                      role="alert"
                      title={
                        state.notice.code === "pin_required"
                          ? "Please log in again"
                          : state.notice.code === "wallet_changed"
                            ? "Your wallet changed"
                            : "Something went wrong"
                      }
                      onDismiss={() => dispatch({ type: "DISMISS_NOTICE" })}
                    >
                      <p>
                        {explainRunError(
                          state.notice.module,
                          state.notice.code,
                          state.notice.message,
                          state.notice.friendlyMessage
                        )}
                      </p>
                      {state.notice.code === "wallet_changed" && retryBlockedByBroadcast ? (
                        <p>
                          Some steps were already sent and will not be repeated:{" "}
                          {broadcastRows.map((r) => `${r.id} ${r.tool}`).join(", ")}. Check your wallet
                          before sending anything again.
                        </p>
                      ) : null}
                      {state.notice.code === "wallet_changed" &&
                      !retryBlockedByBroadcast &&
                      !state.run.active &&
                      composerDisabledReason === null ? (
                        <div className="warn-card-actions">
                          <button
                            type="button"
                            className="btn btn-primary btn-sm"
                            onClick={() => {
                              dispatch({ type: "DISMISS_NOTICE" });
                              handleRetryPrompt();
                            }}
                          >
                            Try again
                          </button>
                        </div>
                      ) : null}
                      {state.notice.code === "pin_required" ? (
                        <div className="warn-card-actions">
                          <button type="button" className="btn btn-primary btn-sm" onClick={handleRelogin}>
                            Re-login
                          </button>
                        </div>
                      ) : null}
                      <details className="warn-card-details">
                        <summary>Details</summary>
                        <p>
                          <code>
                            {state.notice.module}.{state.notice.code}
                          </code>
                          {state.notice.message ? `: ${state.notice.message}` : ""}
                        </p>
                      </details>
                    </WarnCard>
                  ) : null}

                  {state.run.warnings.length > 0 ? (
                    <WarnCard
                      role="status"
                      title={state.run.warnings.length === 1 ? "Heads up" : "A few things to check"}
                      onDismiss={() => dispatch({ type: "CLEAR_RUN_WARNINGS" })}
                    >
                      {state.run.warnings.length === 1 ? (
                        <p>{formatRunWarning(state.run.warnings[0])}</p>
                      ) : (
                        <ul className="warn-card-list">
                          {state.run.warnings.map((code) => (
                            <li key={code}>{formatRunWarning(code)}</li>
                          ))}
                        </ul>
                      )}
                    </WarnCard>
                  ) : null}

                  {!state.run.active && (composerDisabledReason || nextStep.tone !== "ready") && nextStep.tone === "warning" ? (
                    <WarnCard role="status" title={composerDisabledReason ?? nextStep.text}>
                      <div className="warn-card-actions">
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => openSettingsCategory("wallet")}
                        >
                          Open wallet &amp; permissions
                        </button>
                      </div>
                    </WarnCard>
                  ) : !state.run.active && (composerDisabledReason || nextStep.tone !== "ready") ? (
                    <div
                      className="kibo-status-banner kibo-status-banner-info"
                      role="status"
                      aria-live="polite"
                    >
                      <span>{composerDisabledReason ?? nextStep.text}</span>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => openSettingsCategory("wallet")}
                      >
                        Open wallet &amp; permissions
                      </button>
                    </div>
                  ) : null}

                  {state.run.phase === "idle" &&
                  !state.pending.request &&
                  !state.pending.question &&
                  !state.run.error ? (
                    <section className="kibo-welcome-hero">
                      <p className="kibo-welcome-tagline">
                        Consider me your crypto-savvy friend who actually picks up.
                      </p>
                    </section>
                  ) : null}

                  {state.run.requestText || state.run.phase !== "idle" ? (
                    <div className="kibo-user-msg-row">
                      <div className="kibo-user-msg-stack">
                        <div className="kibo-user-bubble-row">
                          {!state.run.active && state.run.requestText && !editingPrompt ? (
                            <button
                              type="button"
                              className="kibo-prompt-retry-btn"
                              data-tooltip="Start over"
                              aria-label="Start over"
                              disabled={composerDisabledReason !== null}
                              onClick={() => handleRetryPrompt()}
                            >
                              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                                <path
                                  d="M3 12a9 9 0 1 0 3-6.7L3 8"
                                  stroke="currentColor"
                                  strokeWidth="2.2"
                                  strokeLinecap="round"
                                  strokeLinejoin="round"
                                />
                                <path
                                  d="M3 3v5h5"
                                  stroke="currentColor"
                                  strokeWidth="2.2"
                                  strokeLinecap="round"
                                  strokeLinejoin="round"
                                />
                              </svg>
                            </button>
                          ) : null}
                          {editingPrompt ? (
                            <InlinePromptEditor
                              initialText={promptEditDraft}
                              initialPastes={promptEditPastes}
                              attachmentsCount={lastSubmittedRef.current?.attachments.length ?? 0}
                              disabledReason={composerDisabledReason}
                              onCancel={cancelPromptEdit}
                              onSend={sendPromptEdit}
                            />
                          ) : (
                            <div className="kibo-user-bubble">
                              {state.run.requestText || "Current request"}
                            </div>
                          )}
                        </div>
                        {state.run.requestText && !editingPrompt ? (
                          <div className="kibo-user-msg-actions">
                            <button
                              type="button"
                              className="kibo-user-msg-action"
                              aria-label={promptCopied ? "Copied" : "Copy prompt"}
                              data-tooltip={promptCopied ? "Copied" : "Copy"}
                              onClick={handleCopyPrompt}
                            >
                              {promptCopied ? (
                                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                                  <path d="M5 12.5l4.5 4.5L19 7.5" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
                                </svg>
                              ) : (
                                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                                  <rect x="8.5" y="8.5" width="11" height="11" rx="2" stroke="currentColor" strokeWidth="2" />
                                  <path d="M15.5 8.5V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v7.5a2 2 0 0 0 2 2h2.5" stroke="currentColor" strokeWidth="2" />
                                </svg>
                              )}
                            </button>
                            <button
                              type="button"
                              className="kibo-user-msg-action"
                              aria-label="Edit prompt"
                              data-tooltip={
                                state.run.active
                                  ? "Wait for this request to finish"
                                  : "Edit"
                              }
                              disabled={state.run.active}
                              onClick={handleEditPrompt}
                            >
                              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                                <path
                                  d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16v4Z"
                                  stroke="currentColor"
                                  strokeWidth="2"
                                  strokeLinejoin="round"
                                />
                                <path d="M13.5 6.5l4 4" stroke="currentColor" strokeWidth="2" />
                              </svg>
                            </button>
                          </div>
                        ) : null}
                      </div>
                      <div className="kibo-avatar-circle" aria-hidden="true">
                        <svg width="18" height="18" viewBox="0 0 24 24" fill="none">
                          <circle cx="12" cy="8" r="4" stroke="currentColor" strokeWidth="2" />
                          <path
                            d="M4 20c0-3.314 3.582-6 8-6s8 2.686 8 6"
                            stroke="currentColor"
                            strokeWidth="2"
                            strokeLinecap="round"
                          />
                        </svg>
                      </div>
                    </div>
                  ) : null}

                  <RunTimeline
                    phase={state.run.phase}
                    lastActivePhase={state.run.lastActivePhase}
                    manifest={state.run.manifest}
                    plannerModel={state.run.plannerModel}
                    complexity={state.run.complexity}
                    stageNote={state.run.stageNote}
                    waitingForAnswer={Boolean(
                      state.pending.question && state.pending.question.input === "text"
                    )}
                    neutralError={state.run.error?.code === "unknown_contact"}
                    stopRequested={state.run.stopRequested}
                    clarifications={state.run.clarifications}
                    displayNames={state.displayNames}
                  />

                  {state.run.planGate ? (
                    <div className="kibo-plan-gate" role="group" aria-label="Plan approval">
                      <p>Nothing runs until you approve this plan.</p>
                      <div className="kibo-plan-gate-actions">
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          onClick={() => {
                            const gate = state.run.planGate;
                            if (!gate) return;
                            ctrl.answerQuestion(gate.id, PLAN_APPROVAL_RUN);
                          }}
                        >
                          Run this plan
                        </button>
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          onClick={() => {
                            const gate = state.run.planGate;
                            if (!gate) return;
                            ctrl.answerQuestion(gate.id, PLAN_APPROVAL_CANCEL);
                          }}
                        >
                          Don&apos;t run
                        </button>
                      </div>
                    </div>
                  ) : null}

                  {state.pending.question ? (
                    <QuestionCard
                      question={state.pending.question}
                      onAnswer={(id, value, text) =>
                        ctrl.answerQuestion(id, value, text)
                      }
                      displayNames={state.displayNames}
                    />
                  ) : null}

                  {state.pending.request ? (
                    <div ref={signingCardRef}>
                      <ApprovalCard
                        key={state.pending.request.id}
                        request={state.pending.request}
                        onApprove={() => ctrl.decideRequest("approved")}
                        onDeny={() => ctrl.decideRequest("denied")}
                        displayNames={state.displayNames}
                      />
                    </div>
                  ) : null}

                  <PreviewCards
                    cards={state.run.previewCards}
                    totals={state.run.previewTotals}
                    isDone={state.run.phase === "done" && state.run.preview}
                  />

                  {state.run.doneMessages.length > 0 ||
                  state.run.error?.code === "unknown_contact" ? (
                    <div className="kibo-assistant-bubbles" aria-live="polite">
                      {state.run.doneMessages.map((msg, idx) => {
                        const sourceLabel = msg.untrusted
                          ? formatAssistantSourceLabel(msg)
                          : null;
                        const bubbleText = renderTimeMarkers(msg.text, msg.receivedAt, nowMs);
                        const bubbleKey = `${msg.step || "msg"}-${idx}-${msg.receivedAt}`;
                        const foldable = isLongAnswer(bubbleText);
                        const bubbleOpen = Boolean(openBubbles[bubbleKey]);
                        return (
                          <div
                            key={`${msg.step || "msg"}-${idx}`}
                            className={
                              msg.untrusted
                                ? "kibo-assistant-bubble kibo-assistant-bubble-sourced"
                                : "kibo-assistant-bubble"
                            }
                          >
                            {msg.untrusted ? (
                              <div className="sourced-output-header">
                                {sourceLabel ? (
                                  <span className="provenance-badge provenance-badge-neutral">{sourceLabel}</span>
                                ) : null}
                                <span className="provenance-badge provenance-badge-danger">
                                  Untrusted
                                </span>
                              </div>
                            ) : null}
                            <div
                              className={
                                foldable && !bubbleOpen
                                  ? "kibo-assistant-bubble-text kibo-bubble-folded"
                                  : "kibo-assistant-bubble-text"
                              }
                            >
                              {bubbleText}
                            </div>
                            {foldable ? (
                              <button
                                type="button"
                                className="kibo-bubble-toggle"
                                aria-expanded={bubbleOpen}
                                onClick={() =>
                                  setOpenBubbles((prev) => ({ ...prev, [bubbleKey]: !prev[bubbleKey] }))
                                }
                              >
                                {bubbleOpen ? "Show less ▲" : "Show full answer ▼"}
                              </button>
                            ) : null}
                            {msg.action?.type === "open_settings" && !msg.untrusted ? (
                              <div className="kibo-bubble-actions">
                                <button
                                  type="button"
                                  className="btn btn-primary btn-sm"
                                  onClick={() => {
                                    setHelpFocus(msg.action!.target ?? null);
                                    openSettingsCategory(msg.action!.category);
                                  }}
                                >
                                  {msg.action.label}
                                </button>
                              </div>
                            ) : null}
                          </div>
                        );
                      })}
                      {state.run.error?.code === "unknown_contact" &&
                      state.run.doneMessages.length === 0 ? (
                        <div className="kibo-assistant-bubble">
                          <div className="kibo-assistant-bubble-text">
                            {explainRunError(
                              state.run.error.module,
                              state.run.error.code,
                              state.run.error.message
                            )}
                          </div>
                        </div>
                      ) : null}
                    </div>
                  ) : null}

                  <ResultPanel
                    phase={state.run.phase}
                    doneRows={state.run.doneRows}
                    error={state.run.error}
                    preview={state.run.preview}
                    chainId={state.wallet.chainId}
                    displayNames={state.displayNames}
                    onOpenCapSettings={() => openSettingsCategory("tokens")}
                    onOpenBlocklistSettings={() => openSettingsCategory("blocklist")}
                    onOpenAiSettings={() => openSettingsCategory("ai")}
                    onOpenSearchSettings={() => openSettingsCategory("search")}
                    onRelogin={handleRelogin}
                    onRetry={
                      !state.run.active && composerDisabledReason === null && !retryBlockedByBroadcast
                        ? () => handleRetryPrompt()
                        : undefined
                    }
                  />
                  {showCloudSuggest ? (
                    <section className="card cloud-suggest-card" role="alert" aria-label="Switch to the cloud model">
                      <p className="cloud-suggest-text">
                        The model on this computer took too long to answer. Switch the planner to the cloud
                        model? Your requests will then be planned by the cloud model chosen in AI Model Engine.
                      </p>
                      <div className="cloud-suggest-actions">
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          onClick={() => {
                            const sent = setPlannerMode("cloud");
                            setCloudSuggestDismissed(state.run.error);
                            // Once the app confirms the switch, the same request runs again on the cloud model.
                            cloudRetryPendingRef.current = sent;
                            setCloudSwitchNote(
                              sent
                                ? "Switching the planner to the cloud model and running your request again..."
                                : "Could not switch the planner: the app is not connected."
                            );
                          }}
                        >
                          Switch to cloud model
                        </button>
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          onClick={() => setCloudSuggestDismissed(state.run.error)}
                        >
                          Dismiss
                        </button>
                      </div>
                    </section>
                  ) : null}
                  {cloudSwitchNote && !state.run.active ? (
                    <p className="cloud-suggest-note" role="status">
                      {cloudSwitchNote}
                    </p>
                  ) : null}
                </main>

                <div className="kibo-composer-slot">
                  {missingApiKeyPrompt ? (
                    (() => {
                      const targetCloud = getTargetCloudSetup(missingApiKeyPrompt.cloudModel);
                      const oaExhausted =
                        targetCloud?.kind === "oa" && targetCloud.activeTickets === 0;
                      const heading = oaExhausted
                        ? "OA chat tickets exhausted"
                        : "API key not set up";
                      const description =
                        oaExhausted
                          ? `All OA chat tickets are exhausted (0 active left) for ${targetCloud.label}. Enter a new ticket code in Settings → AI Model Engine (or configure a cloud API key) before running your prompt.`
                          : targetCloud?.kind === "oa"
                            ? `No tickets file is configured for ${targetCloud.label}. Enter your ticket code in Settings → AI Model Engine (or configure a cloud API key) before running your prompt.`
                            : targetCloud
                              ? `No API key is set up for ${targetCloud.label}. Add your API key in Settings → AI Model Engine before running your prompt.`
                              : "No cloud model API key is set up yet. Add your API key in Settings → AI Model Engine before running your prompt.";
                      return (
                        <WarnCard role="alert" title={heading} onDismiss={() => setMissingApiKeyPrompt(null)}>
                          <p>{description}</p>
                          <div className="warn-card-actions">
                            <button
                              type="button"
                              className="btn btn-primary btn-sm"
                              onClick={() => openSettingsCategory("ai")}
                            >
                              Set up API key
                            </button>
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm"
                              onClick={() => submitPromptNow(missingApiKeyPrompt)}
                            >
                              Run anyway (local)
                            </button>
                          </div>
                        </WarnCard>
                      );
                    })()
                  ) : null}
                  {tavilyMissingKey ? (
                    <WarnCard role="status" title="Web search needs an API key">
                      <p>
                        No API key is set up for {tavilyMissingKey.label}. Requests that don&apos;t search the
                        web still run; add your key in Settings → Web Search to use web search.
                      </p>
                      <div className="warn-card-actions">
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          onClick={() => openSettingsCategory("search")}
                        >
                          Set up API key
                        </button>
                      </div>
                    </WarnCard>
                  ) : null}
                  <ComposerPanel
                    aboveComposer={
                      permit2ExpiryPrompt ? (
                        <Permit2ExpiryPicker
                          defaultSeconds={cloudSetup?.permitExpirySeconds ?? 1800}
                          maxSeconds={PERMIT2_EXPIRY_TECH_LIMIT}
                          onConfirm={(expiry) => submitPromptNow({ ...permit2ExpiryPrompt, permit2Expiry: expiry })}
                          onCancel={() => setPermit2ExpiryPrompt(null)}
                          onOpenSettings={() => openSettingsCategory("signing")}
                        />
                      ) : null
                    }
                    text={state.composer.text}
                    pastes={state.composer.pastes}
                    docs={state.composer.docs}
                    reader={state.composer.reader}
                    preview={state.composer.preview}
                    askBeforeEvery={state.composer.askBeforeEvery}
                    cloudReaderAvailable={state.connection.cloudReaderAvailable}
                    rpcOptions={state.connection.rpcOptions}
                    selectedRpc={state.composer.rpc}
                    rpcVerify={state.composer.rpcVerify}
                    torOn={torOn}
                    heliosProblem={cloudSetup?.helios?.ok === false ? cloudSetup.helios.detail : undefined}
                    walletChainId={state.wallet.chainId}
                    modelOptions={state.connection.modelOptions}
                    selectedModel={state.composer.model}
                    selectedCloudModel={state.composer.cloudModel}
                    exchangeOptions={state.connection.exchangeOptions}
                    selectedExchange={state.composer.exchange}
                    searchOptions={state.connection.searchOptions}
                    selectedSearch={state.composer.search}
                    error={state.composer.error}
                    disabledReason={state.run.active ? "" : composerDisabledReason}
                    runActive={state.run.active}
                    canStop={state.run.active}
                    stopRequested={state.run.stopRequested}
                    onTextChange={(text) =>
                      dispatch({ type: "SET_COMPOSER_TEXT", text })
                    }
                    onAcceptPaste={(text, start, end) =>
                      dispatch({ type: "ACCEPT_PASTE", text, start, end })
                    }
                    onRemovePaste={(id) =>
                      dispatch({ type: "REMOVE_PASTE", id })
                    }
                    onReaderChange={pickReader}
                    onPreviewChange={pickPreview}
                    onRpcChange={pickRpc}
                    onRpcVerifyChange={pickRpcVerify}
                    onModelChange={pickModel}
                    onCloudModelChange={pickCloudModel}
                    onExchangeChange={pickExchange}
                    onSearchChange={pickSearch}
                    onAddDoc={(doc) => dispatch({ type: "ADD_DOC", doc })}
                    onRemoveDoc={(id) => dispatch({ type: "REMOVE_DOC", id })}
                    onError={(error) =>
                      dispatch({ type: "SET_COMPOSER_ERROR", error })
                    }
                    onRun={handleRunPrompt}
                    onStop={() => ctrl.sendStop()}
                    onStartOver={handleResetRun}
                  />
                </div>
              </div>
            </div>
          </div>

          <div
            className="kibo-settings-overlay-backdrop"
            role="dialog"
            aria-modal="true"
            aria-label="Settings"
            hidden={workspaceMode !== "settings"}
            onMouseDown={requestCloseSettings}
          >
              <div
                className="kibo-settings-overlay-modal"
                onMouseDown={(event) => event.stopPropagation()}
              >
                <nav
                  className="kibo-settings-overlay-nav"
                  aria-label="Settings categories"
                >
                  <div className="kibo-settings-overlay-nav-head">
                    <span>SETTINGS</span>
                  </div>
                  <div className="kibo-settings-overlay-nav-list">
                    {SETTINGS_CATEGORIES.map((cat) => (
                      <button
                        key={cat.id}
                        type="button"
                        className={
                          activeCategory === cat.id
                            ? "kibo-settings-overlay-nav-btn kibo-settings-overlay-nav-btn-active"
                            : "kibo-settings-overlay-nav-btn"
                        }
                        onClick={() => setActiveCategory(cat.id)}
                      >
                        {cat.label}
                      </button>
                    ))}
                  </div>
                  <div className="kibo-settings-overlay-nav-footer">
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => setShowLogsModal(true)}
                    >
                      Activity Logs
                    </button>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={handleResetPolicy}
                    >
                      Reset
                    </button>
                  </div>
                </nav>

                <div className="kibo-settings-overlay-body">
                  <button
                    type="button"
                    className="kibo-modal-close-cross kibo-settings-overlay-close"
                    aria-label="Close settings"
                    onClick={requestCloseSettings}
                  >
                    ✕
                  </button>
                  <div className="kibo-settings-scroll">
                    <SettingsCenter
                      activeCategory={activeCategory}
                      onSelectCategory={setActiveCategory}
                      hideCategoryTabs
                      tokens={tokens}
                      onUpdateToken={handleUpdateToken}
                      addTokenSlot={addTokenElement}
                      onRemoveToken={handleRemoveToken}
                      removeTokenDisabled={
                        !bridgeReady || state.run.active || state.wallet.chainId === null
                      }
                      showLogsModal={showLogsModal}
                      onShowLogsModalChange={setShowLogsModal}
                      logs={state.logs}
                      displayNames={state.displayNames}
                      saveBanner={saveBanner}
                      pinConfigured={state.connection.pinConfigured}
                      pinResetDraft={pinResetDraft}
                      onPinResetDraftChange={(patch) => {
                        setPinResetDraft((prev) => ({ ...prev, ...patch }));
                        setPolicySaveStatus(null);
                      }}
                      onSubmitPinReset={() => handleSaveSettings(false)}
                      setupSlot={
                        <>
                          {setupElement}
                          {llamaElement}
                        </>
                      }
                      signingSlot={signingElement}
                      toolsSlot={toolsElement}
                      helpSlot={
                        <HelpCenter
                          onOpenCategory={setActiveCategory}
                          active={workspaceMode === "settings" && activeCategory === "help"}
                          focusId={helpFocus}
                          onFocused={() => setHelpFocus(null)}
                        />
                      }
                      llamaSlot={
                        <>
                          <PlannerModeSwitch
                            sections={["planner"]}
                            setup={settingsView}
                            disabled={state.run.active}
                            onChange={(plannerMode) => {
                              editDraft({ plannerMode });
                              return true;
                            }}
                            preview={simpleDraft.preview ?? state.composer.preview}
                            onPreviewChange={(preview) => editDraft({ preview })}
                            cloudThreshold={simpleDraft.cloudThreshold}
                            onCloudThresholdChange={(cloudThreshold) => editDraft({ cloudThreshold })}
                            cloudPlannerAsk={simpleDraft.cloudPlannerAsk}
                            onCloudPlannerAskChange={(cloudPlannerAsk) => editDraft({ cloudPlannerAsk })}
                          />
                          <section className="card setup-card settings-reader-card" aria-label="Document model">
                            {renderSettingsPickers(["reader"])}
                          </section>
                        </>
                      }
                      webSearchSlot={
                        <>
                          {renderSettingsPickers(["search"])}
                          {webSearchElement}
                        </>
                      }
                      addressBookSlot={addressBookElement}
                      blocklistSlot={blocklistElement}
                      walletSlot={
                        <>
                          {headerElement}
                          <TxTrackingPanel
                            setup={settingsView}
                            disabled={state.run.active}
                            onChange={(source) => {
                              editDraft({ receiptSource: source });
                              return true;
                            }}
                          />
                        </>
                      }
                      providersSlot={
                        <>
                        <NetworkToggle
                          chainId={state.wallet.chainId}
                          walletConnected={Boolean(state.wallet.address)}
                          disabled={state.run.active}
                          onSwitch={(chainId) => ctrl.switchNetwork(chainId)}
                        />
                        <PlannerModeSwitch
                          sections={["execution"]}
                          setup={settingsView}
                          disabled={state.run.active}
                          onChange={(plannerMode) => {
                            editDraft({ plannerMode });
                            return true;
                          }}
                          preview={simpleDraft.preview ?? state.composer.preview}
                          previewDisabled={state.run.active}
                          onPreviewChange={(preview) => editDraft({ preview })}
                        />
                        <NetworkPanel
                          setup={settingsView}
                          disabled={state.run.active}
                          onChange={(change) => {
                            editDraft(change);
                            return true;
                          }}
                        />
                        {renderSettingsPickers(["rpc", "exchange"])}
                        </>
                      }
                    />
                  </div>
                  <div className="kibo-settings-save-footer">
                    {/* A save error shows once, in the banner at the top of Settings (not here as well). */}
                    <button
                      type="button"
                      className="btn btn-primary kibo-settings-save-btn"
                      disabled={policySaveStatus?.phase === "saving"}
                      onClick={() => handleSaveSettings(false)}
                    >
                      {policySaveStatus?.phase === "saving" ? "Saving..." : "Save"}
                    </button>
                  </div>
                </div>
              </div>
              {showUnsavedSettingsDialog ? (
                <div
                  className="kibo-policy-confirm-backdrop"
                  onMouseDown={(event) => {
                    event.stopPropagation();
                    setShowUnsavedSettingsDialog(false);
                  }}
                >
                  <section
                    className="kibo-policy-confirm-box kibo-policy-confirm-modal kibo-policy-confirm-warn"
                    role="alertdialog"
                    aria-modal="true"
                    aria-label="Unsaved changes"
                    onMouseDown={(event) => event.stopPropagation()}
                  >
                    <div className="kibo-policy-confirm-head kibo-settings-unsaved-head">
                      <strong>Unsaved changes</strong>
                      <button
                        type="button"
                        className="kibo-modal-close-cross"
                        aria-label="Stay in settings"
                        onClick={() => setShowUnsavedSettingsDialog(false)}
                      >
                        ✕
                      </button>
                    </div>
                    <p className="kibo-policy-confirm-note">These changes are not saved yet:</p>
                    <ul className="kibo-policy-confirm-list">
                      {unsavedList.map((c) => (
                        <li key={c.label} className={c.loosened ? "kibo-policy-change-loosened" : ""}>
                          {c.label}
                        </li>
                      ))}
                    </ul>
                    {unsavedLoosens ? (
                      <p className="kibo-policy-confirm-note">
                        Saving raises one or more spending or auto-approve limits.
                      </p>
                    ) : null}
                    {policySaveStatus ? (
                      <p
                        className={
                          policySaveStatus.phase === "error"
                            ? "kibo-policy-save-status kibo-policy-save-error"
                            : "kibo-policy-save-status"
                        }
                        role={policySaveStatus.phase === "error" ? "alert" : "status"}
                      >
                        {policySaveStatus.phase === "error"
                          ? `Not saved: ${policySaveStatus.message}`
                          : policySaveStatus.message}
                      </p>
                    ) : null}
                    <div className="kibo-policy-confirm-actions">
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        disabled={policySaveStatus?.phase === "saving"}
                        onClick={handleSaveAndCloseSettings}
                      >
                        {policySaveStatus?.phase === "saving"
                          ? "Saving..."
                          : policySaveStatus?.phase === "error"
                            ? "Try again"
                            : "Save and close"}
                      </button>
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        disabled={policySaveStatus?.phase === "saving"}
                        onClick={handleDiscardAndCloseSettings}
                      >
                        Don&apos;t save and exit
                      </button>
                    </div>
                  </section>
                </div>
              ) : null}
              {pendingPolicySave ? (
                <div
                  className="kibo-policy-confirm-backdrop"
                  onMouseDown={(event) => {
                    event.stopPropagation();
                    closeAfterPolicySaveRef.current = false;
                    setPendingPolicySave(null);
                  }}
                >
                  <section
                    className={
                      pendingPolicySave.hasLoosening
                        ? "kibo-policy-confirm-box kibo-policy-confirm-modal kibo-policy-confirm-warn"
                        : "kibo-policy-confirm-box kibo-policy-confirm-modal"
                    }
                    role="alertdialog"
                    aria-modal="true"
                    aria-label="Confirm policy update"
                    onMouseDown={(event) => event.stopPropagation()}
                  >
                    <div className="kibo-policy-confirm-head">
                      <strong>Confirm settings</strong>
                      {pendingPolicySave.hasLoosening ? (
                        <span className="badge badge-warn">Loosens Limits</span>
                      ) : null}
                    </div>
                    {pendingPolicySave.hasLoosening ? (
                      <p className="kibo-policy-confirm-note">
                        Warning: this update increases one or more spending or auto-approve limits.
                      </p>
                    ) : null}
                    {pendingPolicySave.changes.length > 0 ? (
                      <ul className="kibo-policy-confirm-list">
                        {pendingPolicySave.changes.map((c) => (
                          <li
                            key={c.label}
                            className={c.loosened ? "kibo-policy-change-loosened" : ""}
                          >
                            {c.label}
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="kibo-policy-confirm-note">
                        No token cap or auto-approve limit changes detected.
                      </p>
                    )}
                    <div className="kibo-policy-confirm-actions">
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        onClick={confirmSavePolicy}
                      >
                        Confirm &amp; Save
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        onClick={() => {
                          closeAfterPolicySaveRef.current = false;
                          setPendingPolicySave(null);
                        }}
                      >
                        Cancel
                      </button>
                    </div>
                  </section>
                </div>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}
    </>
  );
}
