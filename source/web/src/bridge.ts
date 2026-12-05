import {
  connect,
  createConfig,
  disconnect,
  getAccount,
  getChainId,
  getConnectorClient,
  getConnections,
  getConnectors,
  watchConnectors,
  http,
  injected,
  reconnect,
  sendTransaction,
  signTypedData,
  switchAccount,
  switchChain,
  waitForTransactionReceipt,
  watchAccount,
  watchChainId,
} from "@wagmi/core";
import { foundry, mainnet, sepolia } from "viem/chains";
import type { EIP1193Provider } from "viem";
import {
  waitForTransactionReceipt as viemWaitForTransactionReceipt,
  watchAsset as viemWatchAsset,
} from "viem/actions";
import {
  buildWalletPreview,
  formatChainName,
  formatDetailValue,
  isPlainRecord,
  normalizeDoneMessages,
  normalizeDoneRows,
  normalizeEgress,
  shortenAddress,
} from "./state";
import type {
  AddTokenSetupPayload,
  AppAction,
  ChainTokenInfo,
  DiscoveredWallet,
  ListedModel,
  LocalModelSetupPayload,
  ModelListResult,
  PendingRequestState,
  PlannedNode,
  PreviewCardState,
  ReaderChoice,
  RemoveTokenSetupPayload,
  RunPhase,
  SummaryPayload,
  TokenLookupResult,
  ToolSetupItem,
  WireAttachment,
} from "./types";
import { PLAN_APPROVAL_CANCEL, PLAN_APPROVAL_RUN, PLAN_APPROVAL_TEXT } from "./types";

export const RECEIPT_WAIT_TIMEOUT_MS = 60_000;
/** How often the page checks for a transaction receipt (wagmi's default is 4 s). */
export const RECEIPT_POLL_MS = 1_000;

const TRANSIENT_RECEIPT_ERROR_NAMES = new Set([
  "BlockNotFoundError",
  "TransactionNotFoundError",
  "TransactionReceiptNotFoundError",
  "HttpRequestError",
  "RpcRequestError",
  "WebSocketRequestError",
  "TimeoutError",
  "InternalRpcError",
  "UnknownRpcError",
  "LimitExceededRpcError",
  "ResourceUnavailableRpcError",
  "ResourceNotFoundRpcError",
]);

function isUserRejectionError(err: {
  name?: unknown;
  message?: unknown;
  shortMessage?: unknown;
  code?: unknown;
}): boolean {
  if (err.name === "UserRejectedRequestError" || err.code === 4001) {
    return true;
  }
  const text = [err.name, err.shortMessage, err.message]
    .filter((v): v is string => typeof v === "string")
    .join(" ");
  return /reject|denied/i.test(text);
}

function checkTransientReceiptError(e: unknown, seen: Set<object>): boolean {
  if (!e || typeof e !== "object") {
    return false;
  }
  if (seen.has(e)) {
    return false;
  }
  seen.add(e);

  const err = e as {
    name?: unknown;
    message?: unknown;
    shortMessage?: unknown;
    code?: unknown;
    cause?: unknown;
  };
  const name = typeof err.name === "string" ? err.name : "";

  if (name === "WaitForTransactionReceiptTimeoutError" || isUserRejectionError(err)) {
    return false;
  }

  if (TRANSIENT_RECEIPT_ERROR_NAMES.has(name)) {
    return true;
  }

  const text = [name, err.shortMessage, err.message]
    .filter((v): v is string => typeof v === "string")
    .join(" ");

  if (
    /\b(block not found|transaction not found|transaction receipt.*not found|timeout|timed out|http|rpc|network|fetch failed|econnreset|econnrefused|etimedout|rate limit|429|502|503|504)\b/i.test(
      text
    )
  ) {
    return true;
  }

  if (err.cause !== undefined) {
    return checkTransientReceiptError(err.cause, seen);
  }
  return false;
}

/**
 * Returns true when an error from waitForTransactionReceipt indicates a transient
 * node/network/not-synced-yet condition that should be retried until the overall deadline.
 */
export function isTransientReceiptError(e: unknown): boolean {
  return checkTransientReceiptError(e, new Set());
}

function formatReceiptErrorSummary(e: unknown): string {
  if (e && typeof e === "object") {
    const err = e as { shortMessage?: unknown; message?: unknown; name?: unknown };
    const msg =
      typeof err.shortMessage === "string" && err.shortMessage.trim()
        ? err.shortMessage.trim()
        : typeof err.message === "string" && err.message.trim()
          ? err.message.trim()
          : typeof err.name === "string" && err.name.trim()
            ? err.name.trim()
            : String(e);
    return msg.slice(0, 200);
  }
  return String(e).slice(0, 200);
}

/**
 * Where the page watches a sent transaction until it is mined:
 * - "wallet": the wallet's own provider (MetaMask's node), so the app sees the receipt when MetaMask
 *   shows "confirmed". Falls back to the public RPC if the wallet provider errors.
 * - "public": the chain's public RPC (wagmi's default transport).
 */
export type ReceiptSource = "wallet" | "public";


type Dispatch = (action: AppAction) => void;
type PromptOutcome = "approved" | "denied" | "cancelled";

/** How long the page waits for a wallet to answer a connect request before giving up. */
const WALLET_CONNECT_TIMEOUT_MS = 60_000;

const VALID_PHASES = new Set<RunPhase>([
  "tagging",
  "planning",
  "checking",
  "running",
  "done",
  "error",
]);

const config = createConfig({
  chains: [foundry, mainnet, sepolia],
  connectors: [injected()],
  multiInjectedProviderDiscovery: true,
  transports: {
    [foundry.id]: http(),
    [mainnet.id]: http(),
    [sepolia.id]: http(),
  },
});

/**
 * The chain the wallet is actually on. `getChainId(config)` only knows the chains configured above, so a wallet
 * on any other network (e.g. Linea Sepolia) was reported as the last known one and a network switch mid-run was
 * missed (FL-078). The connected account's chainId is the wallet's real one; fall back to the config only when
 * no account is connected.
 */
function walletChainId(): number | undefined {
  const acctChain = getAccount(config).chainId;
  return typeof acctChain === "number" && acctChain > 0 ? acctChain : getChainId(config);
}

function readPort(): string {
  if (typeof window === "undefined") {
    return "8765";
  }
  const frag = new URLSearchParams(window.location.hash.slice(1));
  const q = new URLSearchParams(window.location.search);
  const port = frag.get("port") ?? q.get("port") ?? "8765";
  return /^\d{1,5}$/.test(port) ? port : "8765";
}

const initialPort = readPort();

function parseSummaryPayload(display: Record<string, unknown>): SummaryPayload | null {
  const raw = display.summary;
  if (!isPlainRecord(raw)) return null;

  const lines = Array.isArray(raw.lines) ? raw.lines.map((line) => String(line)) : [];
  let lineMath: Record<string, string[]> | undefined;
  if (isPlainRecord(raw.line_math)) {
    const parsedMath: Record<string, string[]> = {};
    for (const [k, v] of Object.entries(raw.line_math)) {
      if (/^\d+$/.test(k) && Array.isArray(v)) {
        const steps = v.map((item) => String(item)).filter((s) => s.length > 0);
        if (steps.length > 0) {
          parsedMath[k] = steps;
        }
      }
    }
    if (Object.keys(parsedMath).length > 0) {
      lineMath = parsedMath;
    }
  }
  const sources: Record<string, string> = {};
  if (isPlainRecord(raw.sources)) {
    for (const [k, v] of Object.entries(raw.sources)) {
      sources[k] = String(v);
    }
  }

  return {
    title: String(raw.title ?? ""),
    lines,
    ...(lineMath ? { lineMath } : {}),
    authorises:
      raw.authorises !== undefined && raw.authorises !== null
        ? String(raw.authorises)
        : undefined,
    sources,
    autoApproved: raw.auto_approved === true,
  };
}

function buildPendingRequest(msg: Record<string, unknown>): PendingRequestState {
  const display = isPlainRecord(msg.display) ? msg.display : {};
  const summary = parseSummaryPayload(display);
  const autoApproved = msg.auto === true;

  const extraDisplay: Array<[string, string]> = [];
  let displayNames: Record<string, string> | undefined;
  if (isPlainRecord(display.display_names)) {
    const map: Record<string, string> = {};
    for (const [addr, label] of Object.entries(display.display_names)) {
      if (typeof label === "string" && label.trim()) {
        map[addr.toLowerCase()] = label.trim();
      }
    }
    if (Object.keys(map).length > 0) {
      displayNames = map;
    }
  }
  for (const [k, v] of Object.entries(display)) {
    if (k === "summary" || k === "display_names") continue;
    let formatted: string;
    if (typeof v === "string") {
      formatted = v;
    } else {
      try {
        formatted = JSON.stringify(v) ?? String(v);
      } catch {
        formatted = String(v);
      }
    }
    extraDisplay.push([k, formatted]);
  }

  const receivedAt = Date.now();
  const kind = String(msg.kind ?? "");
  const tx = isPlainRecord(msg.tx) ? msg.tx : undefined;
  const raw =
    kind === "transaction"
      ? { chain_id: msg.chain_id, to: tx?.to, value: tx?.value, data: tx?.data }
      : { chain_id: msg.chain_id, typed_data: msg.typed_data };

  return {
    id: String(msg.id ?? ""),
    kind,
    chainId: typeof msg.chain_id === "number" ? msg.chain_id : null,
    fallbackSummary: String(msg.summary ?? ""),
    summary,
    extraDisplay,
    ...(displayNames ? { displayNames } : {}),
    walletPreview: buildWalletPreview(
      kind,
      { tx: msg.tx, typedData: msg.typed_data },
      receivedAt
    ),
    rawJson: JSON.stringify(raw, null, 2),
    autoApproved,
    phase: autoApproved ? "awaiting_wallet" : "awaiting_user",
    receivedAt,
  };
}

/** One setup message (page -> app). */
export type SetupPayload = Parameters<BridgeController["sendSetup"]>[0];

/** A Settings panel whose edits are a draft until the single Save at the bottom of Settings. */
export interface SettingsSectionHandle {
  /** The panel's unsaved edits as setup fields, the change labels, or why they cannot be saved. */
  collect: () => { setup?: Partial<SetupPayload>; changes: string[]; error?: string };
  /** Forget the draft (after a save or "Don't save"). */
  reset: () => void;
}

export interface PageDefaultsPayload {
  rpc?: string;
  model?: string;
  cloudModel?: string;
  exchange?: string;
  search?: string;
  rpcVerify?: boolean;
  preview?: boolean;
  /** Who reads documents and web pages: the local or the cloud model. */
  reader?: "local" | "cloud";
  /** The browser wallet chosen in Settings (its announced id, e.g. io.rabby). */
  wallet?: string;
}

export interface BridgeController {
  init: () => () => void;
  /** Connects (or switches to) a wallet; true once it is the active wallet. */
  connectWallet: (connectorId: string) => Promise<boolean>;
  disconnectWallet: () => Promise<void>;
  /** After a restore: make the saved wallet active if it came back, and keep only one wallet connected. */
  settleRestoredWallets: (preferredId: string | null) => Promise<void>;
  /** Return the connected wallet's EIP-1193 provider (for in-page balance reads via the wallet). */
  getWalletProvider: () => Promise<EIP1193Provider | null>;
  /** Ask the wallet to switch to Anvil, Sepolia or Mainnet (adds the network if missing). Returns an error message or null. */
  switchNetwork: (chainId: number) => Promise<string | null>;
  /** Models a provider offers now (target: oa, gemini, openai, xai, anthropic). apiKey: a pasted key, not saved. */
  listModels: (target: string, apiKey?: string) => Promise<ModelListResult>;
  /** Look up an ERC-20 token contract on the given chain through the app's configured RPC node. */
  lookupToken: (chainId: number, address: string) => Promise<TokenLookupResult>;
  /** Ask the connected wallet to track an ERC-20 token (EIP-747 wallet_watchAsset). Returns an error message or null. */
  watchWalletAsset: (asset: {
    address: string;
    symbol: string;
    decimals: number;
  }) => Promise<string | null>;
  selectAccount: (address: string) => void;
  reconnectSocket: () => void;
  sendPrompt: (
    text: string,
    attachments: WireAttachment[],
    reader?: ReaderChoice,
    preview?: boolean,
    rpc?: string | null,
    model?: string | null,
    cloudModel?: string | null,
    rpcVerify?: boolean,
    askBeforeEvery?: boolean,
    exchange?: string | null,
    displayText?: string,
    search?: string | null,
    permit2Expiry?: number
  ) => void;
  sendSetup: (payload: {
    cloudThreshold: number;
    cloudPlannerAsk: boolean;
    allowRemoteExtractor: boolean;
    askBeforeEverySigning: boolean;
    cloudModel?: string;
    model?: string;
    baseUrl?: string;
    timeoutSeconds?: number;
    apiKey?: string;
    clearApiKey?: boolean;
    search?: string;
    searchApiKey?: string;
    clearSearchApiKey?: boolean;
    ticketCode?: string;
    clearTicketCode?: boolean;
    provider?: string;
    localModel?: LocalModelSetupPayload;
    permitExpirySeconds?: number;
    permitExpiryMode?: "default" | "ask";
    plannerMode?: "local" | "cloud";
    receiptSource?: ReceiptSource;
    networkMode?: "tor" | "direct";
    ownIpFallback?: "ask" | "never";
    reasoningEffort?: string;
    policyCaps?: Record<string, { per_request: string; per_recipient: string }>;
    autoApproveLimit?: Record<string, string>;
    addressBook?: Record<string, string>;
    addressBookChainId?: number;
    blocklist?: string[];
    addToken?: AddTokenSetupPayload;
    removeToken?: RemoveTokenSetupPayload;
    enabledTools?: string[];
  }) => boolean;
  sendPinAuth: (mode: "existing" | "setup", pin: string) => boolean;
  sendVerifyPin: (pin: string) => boolean;
  sendChangePin: (oldPin: string, newPin: string) => boolean;
  /** Remember composer choices in the app's settings file (RPC node, models, exchange, search, switches). */
  sendDefaults: (defaults: PageDefaultsPayload) => boolean;
  sendLock: () => void;
  sendStop: () => void;
  resetRun: () => void;
  answerQuestion: (id: string, value: string, text?: string) => void;
  decideRequest: (decision: "approved" | "denied") => void;
}

export function createBridgeController(dispatch: Dispatch): BridgeController {
  const port = initialPort;
  let ws: WebSocket | null = null;
  let walletName = "";
  let selectedAddress: string | null = null;
  let busy = false;
  let activeId: string | null = null;
  let activeSeq = 0;
  let cancelPrompt: (() => void) | null = null;
  let resolvePromptDecision: ((outcome: PromptOutcome) => void) | null = null;

  let activeRunId: string | null = null;
  let activeQuestionId: string | null = null;
  let awaitingRunStart = false;
  let disposed = false;
  let retryTimer: number | null = null;
  let autoRetryCount = 0;
  let promptSeq = 0;
  const abandonedRunIds = new Set<string>();
  // The prompt the page is waiting on. The bridge tags every status with the prompt it answers, so
  // a run the user cleared before it reported its id (or one from before a reconnect) is told apart
  // from the current request: it is stopped and ignored instead of taking over the screen.
  let currentPromptId: string | null = null;
  // FIX81: the prompt that was running or starting when the page locked. Its final status still reaches the
  // chat (for example "stopped"), so the request bubble does not stay without a status after unlocking.
  let lockedPromptId: string | null = null;
  const abandonedPromptIds = new Set<string>();
  // Stop pressed before the run reported its id: stop that run as soon as its first status arrives.
  let stopWhenRunStarts: string | null = null;
  // A new prompt sent while a cleared run is still stopping waits for it (the bridge runs one at a time).
  let deferredPrompt: Record<string, unknown> | null = null;
  let deferredTimer: number | null = null;

  function clearDeferredPrompt() {
    deferredPrompt = null;
    if (deferredTimer !== null) {
      window.clearTimeout(deferredTimer);
      deferredTimer = null;
    }
  }

  function staleRunsPending(): boolean {
    return abandonedPromptIds.size > 0 || abandonedRunIds.size > 0;
  }

  function flushDeferredPrompt(force = false) {
    if (!deferredPrompt || (!force && staleRunsPending())) return;
    const payload = deferredPrompt;
    clearDeferredPrompt();
    if (force) {
      // The cleared run never reported back in time: forget it so it cannot be mistaken for this one.
      abandonedPromptIds.clear();
      abandonedRunIds.clear();
    }
    if (ws && ws.readyState === WebSocket.OPEN) {
      logLine(`sending prompt ${String(payload.id)} now that the cleared request has stopped`);
      send(payload);
    }
  }
  const pendingModelLists = new Map<string, (result: ModelListResult) => void>();
  let modelListSeq = 0;
  const pendingTokenLookups = new Map<string, (result: TokenLookupResult) => void>();
  let tokenLookupSeq = 0;

  function logLine(text: string) {
    dispatch({
      type: "LOG",
      entry: `${new Date().toISOString()} ${text}`,
    });
  }

  function abandonActiveRequest(reason: string) {
    const cancelledId = activeId;
    const cancelFn = cancelPrompt;
    activeSeq++;
    activeId = null;
    busy = false;
    cancelPrompt = null;
    resolvePromptDecision = null;
    if (cancelledId) {
      logLine(`abandoned request ${cancelledId} (${reason})`);
    }
    dispatch({ type: "REQUEST_CLEARED" });
    if (cancelFn) cancelFn();
  }

  // Saved in the app's settings file (receipt_source); the app sends it with the unlocked hello.
  let receiptSource: ReceiptSource = "wallet";

  async function waitForReceipt(hash: `0x${string}`, chainId: (typeof config.chains)[number]["id"]) {
    const deadline = Date.now() + RECEIPT_WAIT_TIMEOUT_MS;
    const remainingMs = () => deadline - Date.now();

    const runWithTransientRetry = async <T>(
      label: string,
      attempt: (timeout: number) => Promise<T>
    ): Promise<T> => {
      let lastError: unknown;
      while (true) {
        const rem = remainingMs();
        if (rem <= 0) {
          throw lastError ?? new Error("Timed out waiting for transaction receipt");
        }
        try {
          return await attempt(rem);
        } catch (e) {
          lastError = e;
          if (!isTransientReceiptError(e)) {
            throw e;
          }
          const afterErrRem = remainingMs();
          if (afterErrRem <= 0) {
            throw e;
          }
          logLine(
            `${label} receipt wait hit transient error for ${hash}; retrying (${formatReceiptErrorSummary(e)})`
          );
          await new Promise<void>((resolve) =>
            setTimeout(resolve, Math.min(RECEIPT_POLL_MS, afterErrRem))
          );
          if (remainingMs() <= 0) {
            throw e;
          }
        }
      }
    };

    const viaPublic = () =>
      runWithTransientRetry("public RPC", (timeout) =>
        waitForTransactionReceipt(config, {
          hash,
          chainId,
          timeout,
          pollingInterval: RECEIPT_POLL_MS,
          retryCount: 20,
          retryDelay: RECEIPT_POLL_MS,
        })
      );

    if (receiptSource !== "wallet") {
      return viaPublic();
    }

    try {
      // The wallet's own provider knows the transaction it just sent, so the receipt shows up here
      // when the wallet shows "confirmed" (a public RPC may not see the pending transaction yet).
      const client = await getConnectorClient(config, { chainId });
      return await runWithTransientRetry("wallet provider", (timeout) =>
        viemWaitForTransactionReceipt(client, {
          hash,
          timeout,
          pollingInterval: RECEIPT_POLL_MS,
          retryCount: 20,
          retryDelay: RECEIPT_POLL_MS,
        })
      );
    } catch (e) {
      const name = (e as { name?: string }).name ?? "";
      if (name === "WaitForTransactionReceiptTimeoutError" || remainingMs() <= 0) {
        throw e;
      }
      logLine(
        `wallet provider could not watch ${hash}; using the public RPC (${formatReceiptErrorSummary(e)})`
      );
      return viaPublic();
    }
  }

  function send(obj: Record<string, unknown>) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ v: 1, ...obj }));
    }
  }

  /** A connect you started is in progress: the after-reload wallet tidy-up must not undo it. */
  let userConnectInFlight = 0;
  /** The wallet the user most recently asked to connect, and a counter that tells attempts apart. */
  let latestConnectTarget: string | null = null;
  let connectAttempt = 0;

  /** One wallet at a time: drop every connection the wallet library holds except `keepUid`. */
  async function dropOtherWallets(keepUid: string) {
    for (const other of getConnections(config)) {
      if (other.connector.uid === keepUid) continue;
      try {
        await disconnect(config, { connector: other.connector });
      } catch {
        // Already gone.
      }
    }
  }

  function syncConnectors() {
    const list: DiscoveredWallet[] = getConnectors(config).map((c) => ({
      id: c.id,
      name: c.name,
    }));
    dispatch({ type: "SET_CONNECTORS", connectors: list });
  }

  function getActiveAccountInfo() {
    const acct = getAccount(config);
    const accounts: string[] = Array.isArray(acct.addresses)
      ? [...acct.addresses]
      : acct.address
        ? [acct.address]
        : [];
    const matchedSelected = selectedAddress
      ? accounts.find((a) => a.toLowerCase() === selectedAddress!.toLowerCase()) ?? null
      : null;
    const address = matchedSelected ?? acct.address ?? accounts[0] ?? null;
    if (matchedSelected === null && selectedAddress !== null) {
      selectedAddress = address;
    }
    return { address, accounts, connector: acct.connector };
  }

  function sendHello(addressOverride?: string | null, chainIdOverride?: number | null) {
    const { address: activeAddr } = getActiveAccountInfo();
    const address = addressOverride !== undefined ? addressOverride : activeAddr;
    const cid = chainIdOverride !== undefined ? chainIdOverride : walletChainId();
    if (!address) {
      walletName = "";
      send({ type: "hello", address: null });
      dispatch({
        type: "SET_BRIDGE_STATUS",
        status: "awaiting_wallet",
        message: "Bridge socket open; connect a wallet to continue.",
      });
      return;
    }
    if (typeof cid !== "number" || cid <= 0) {
      dispatch({
        type: "SET_BRIDGE_STATUS",
        status: "awaiting_wallet",
        message: "Waiting for a valid wallet chain ID...",
      });
      return;
    }
    send({ type: "hello", address, chainId: cid, wallet: walletName });
    dispatch({
      type: "SET_BRIDGE_STATUS",
      status: "connected",
      message: `Connected (${shortenAddress(address)} on ${formatChainName(cid)})`,
    });
  }

  function handleStatus(msg: Record<string, unknown>) {
    const rawPhase = typeof msg.phase === "string" ? msg.phase : "";
    if (!VALID_PHASES.has(rawPhase as RunPhase)) {
      logLine(`ignored unknown status phase: ${rawPhase || "(missing)"}`);
      return;
    }
    const phase = rawPhase as RunPhase;
    const runId = typeof msg.run === "string" ? msg.run : "";
    const promptId = typeof msg.prompt === "string" ? msg.prompt : null;
    if (
      promptId !== null &&
      promptId === lockedPromptId &&
      promptId !== currentPromptId &&
      (rawPhase === "done" || rawPhase === "error")
    ) {
      // FIX81: the run that the lock stopped ended; show its final status on its request bubble.
      lockedPromptId = null;
      const lockedDetail = isPlainRecord(msg.detail) ? msg.detail : {};
      dispatch({
        type: "STATUS_RECEIVED",
        runId,
        phase,
        ...(phase === "error"
          ? {
              error: {
                module: typeof lockedDetail.module === "string" ? lockedDetail.module : "bridge",
                code: typeof lockedDetail.code === "string" ? lockedDetail.code : "stopped",
                message: typeof lockedDetail.message === "string" ? lockedDetail.message : "",
                ...(typeof lockedDetail.friendly_message === "string" && lockedDetail.friendly_message.trim()
                  ? { friendlyMessage: lockedDetail.friendly_message.trim() }
                  : {}),
              },
            }
          : {}),
      });
      flushDeferredPrompt();
      return;
    }
    if (promptId !== null && promptId !== currentPromptId) {
      // A run for a prompt the page no longer waits on (cleared, or from before a reconnect).
      if (phase === "done" || phase === "error") {
        abandonedPromptIds.delete(promptId);
        if (runId) abandonedRunIds.delete(runId);
        logLine(`stale run ${runId || "?"} for prompt ${promptId} ended (${phase}); ignored`);
        flushDeferredPrompt();
      } else if (runId && !abandonedRunIds.has(runId)) {
        abandonedRunIds.add(runId);
        abandonedPromptIds.delete(promptId);
        send({ type: "stop", id: runId });
        logLine(`stopped stale run ${runId} for prompt ${promptId}`);
      }
      return;
    }
    const detail = isPlainRecord(msg.detail) ? msg.detail : {};
    let statusDisplayNames: Record<string, string> | undefined;
    if (isPlainRecord(detail.display_names)) {
      const map: Record<string, string> = {};
      for (const [addr, label] of Object.entries(detail.display_names)) {
        if (typeof label === "string" && label.trim()) {
          map[addr.toLowerCase()] = label.trim();
        }
      }
      if (Object.keys(map).length > 0) {
        statusDisplayNames = map;
      }
    }
    const egress = normalizeEgress(detail.egress);
    const runRecord = isPlainRecord(detail.run_record)
      ? (detail.run_record as Record<string, unknown>)
      : egress?.run_record;
    const warnings = Array.isArray(detail.warnings)
      ? detail.warnings.filter(
          (item): item is string => typeof item === "string" && item.length > 0
        )
      : undefined;

    if (runId && abandonedRunIds.has(runId)) {
      if (phase === "done" || phase === "error") {
        abandonedRunIds.delete(runId);
        flushDeferredPrompt();
      }
      logLine(`ignored status (${phase}) for abandoned run ${runId}`);
      return;
    }

    if (phase === "error") {
      const mod = typeof detail.module === "string" ? detail.module : "error";
      const code = typeof detail.code === "string" ? detail.code : "error";
      const message = typeof detail.message === "string" ? detail.message : "";
      const friendlyMessage =
        typeof detail.friendly_message === "string" && detail.friendly_message.trim()
          ? detail.friendly_message.trim()
          : undefined;
      const hash =
        typeof detail.hash === "string" && detail.hash.trim()
          ? detail.hash.trim()
          : undefined;
      const doneMessages = Array.isArray(detail.messages)
        ? normalizeDoneMessages(detail.messages, Date.now())
        : undefined;
      const runError = {
        module: mod,
        code,
        message,
        ...(friendlyMessage ? { friendlyMessage } : {}),
        ...(hash ? { hash } : {}),
        ...(detail.suggest_cloud === true ? { suggestCloud: true } : {}),
      };

      if (runId === "") {
        awaitingRunStart = false;
        logLine(`prompt rejected (${mod}.${code}): ${message}`);
        dispatch({
          type: "NOTICE_RECEIVED",
          notice: runError,
          endSubmitting: activeRunId === null,
        });
        return;
      }

      if (runId !== activeRunId) {
        if (activeRunId === null && awaitingRunStart) {
          awaitingRunStart = false;
          if (warnings && warnings.length > 0) {
            for (const w of warnings) {
              logLine(`warning (${phase}): ${w}`);
            }
          }
          activeRunId = null;
          activeQuestionId = null;
          abandonActiveRequest("run error");
          dispatch({
            type: "STATUS_RECEIVED",
            runId,
            phase,
            warnings,
            error: runError,
            egress,
            ...(doneMessages ? { doneMessages } : {}),
            ...(runRecord ? { runRecord } : {}),
          });
          return;
        }
        logLine(`stray error for ${runId} (${mod}.${code}): ${message}`);
        dispatch({
          type: "NOTICE_RECEIVED",
          notice: runError,
          endSubmitting: false,
        });
        return;
      }

      awaitingRunStart = false;

      if (warnings && warnings.length > 0) {
        for (const w of warnings) {
          logLine(`warning (${phase}): ${w}`);
        }
      }
      activeRunId = null;
      activeQuestionId = null;
      abandonActiveRequest("run error");
      dispatch({
        type: "STATUS_RECEIVED",
        runId,
        phase,
        warnings,
        error: runError,
        egress,
        ...(doneMessages ? { doneMessages } : {}),
        ...(runRecord ? { runRecord } : {}),
      });
      return;
    }

    if (runId) {
      awaitingRunStart = false;
      activeRunId = runId;
      if (stopWhenRunStarts !== null && stopWhenRunStarts === currentPromptId && phase !== "done") {
        stopWhenRunStarts = null;
        send({ type: "stop", id: runId });
        logLine(`stop sent for run ${runId} (pressed before it started)`);
      }
    }
    if (warnings && warnings.length > 0) {
      for (const w of warnings) {
        logLine(`warning (${phase}): ${w}`);
      }
    }

    if (phase === "tagging") {
      const manifest = Array.isArray(detail.manifest)
        ? detail.manifest.map((item) => String(item))
        : undefined;
      const note = typeof detail.note === "string" && detail.note.trim() ? detail.note.trim().slice(0, 300) : undefined;
      dispatch({
        type: "STATUS_RECEIVED",
        runId,
        phase,
        manifest,
        warnings,
        ...(note ? { note } : {}),
        ...(statusDisplayNames ? { displayNames: statusDisplayNames } : {}),
      });
      return;
    }

    if (phase === "planning") {
      const plannerModel =
        typeof detail.model === "string" ? detail.model : undefined;
      const complexity =
        typeof detail.complexity === "number" && Number.isFinite(detail.complexity)
          ? detail.complexity
          : undefined;
      const clarificationRound =
        typeof detail.clarification_round === "number" &&
        Number.isInteger(detail.clarification_round) &&
        detail.clarification_round >= 1 &&
        detail.clarification_round <= 5
          ? detail.clarification_round
          : undefined;
      let plannedNodes: PlannedNode[] | undefined;
      if (Array.isArray(detail.nodes)) {
        plannedNodes = [];
        for (const item of detail.nodes) {
          if (!isPlainRecord(item)) continue;
          plannedNodes.push({
            id: String(item.id ?? ""),
            type: String(item.type ?? ""),
            call: String(item.call ?? ""),
            parents: Array.isArray(item.parents)
              ? item.parents.map((p) => String(p))
              : [],
          });
        }
      }
      const preview = detail.preview === true ? true : undefined;
      dispatch({
        type: "STATUS_RECEIVED",
        runId,
        phase,
        warnings,
        plannerModel,
        complexity,
        plannedNodes,
        clarificationRound,
        preview,
      });
      return;
    }

    if (phase === "running") {
      const receivedAt = Date.now();
      const nodeProgress =
        typeof detail.id === "string" && detail.id
          ? {
              receivedAt,
              id: detail.id,
              status: String(detail.status ?? ""),
              output:
                detail.output !== undefined
                  ? formatDetailValue(detail.output)
                  : undefined,
              source:
                typeof detail.source === "string" && detail.source
                  ? detail.source
                  : undefined,
              error:
                detail.error !== undefined
                  ? formatDetailValue(detail.error)
                  : undefined,
            }
          : undefined;
      dispatch({ type: "STATUS_RECEIVED", runId, phase, warnings, nodeProgress });
      return;
    }

    if (phase === "done") {
      const now = Date.now();
      const doneRows = Array.isArray(detail.rows)
        ? normalizeDoneRows(detail.rows, now)
        : undefined;
      const doneMessages = Array.isArray(detail.messages)
        ? normalizeDoneMessages(detail.messages, now)
        : undefined;
      const preview = detail.preview === true ? true : undefined;
      activeRunId = null;
      activeQuestionId = null;
      abandonActiveRequest("run done");
      dispatch({
        type: "STATUS_RECEIVED",
        runId,
        phase,
        warnings,
        doneRows,
        doneMessages,
        egress,
        preview,
        ...(runRecord ? { runRecord } : {}),
        ...(statusDisplayNames ? { displayNames: statusDisplayNames } : {}),
      });
      return;
    }

    dispatch({
      type: "STATUS_RECEIVED",
      runId,
      phase,
      warnings,
      ...(runRecord ? { runRecord } : {}),
      ...(statusDisplayNames ? { displayNames: statusDisplayNames } : {}),
    });
  }

  function runIdOfWireId(wireId: string): string {
    const idx = wireId.indexOf(":");
    return idx > 0 ? wireId.slice(0, idx) : "";
  }

  function handleQuestion(msg: Record<string, unknown>) {
    const qid = typeof msg.id === "string" ? msg.id : "";
    const text = typeof msg.text === "string" ? msg.text : "";
    const options = Array.isArray(msg.options) ? msg.options.map((o) => String(o)) : [];
    const input = msg.input === "text" ? "text" : undefined;
    if (!qid || !text || options.length === 0) return;

    const qRunId = runIdOfWireId(qid);
    if (qRunId && abandonedRunIds.has(qRunId)) {
      send({ type: "stop", id: qRunId });
      logLine(`ignored question ${qid} for stopped/cleared run ${qRunId}`);
      return;
    }

    activeQuestionId = qid;
    if (
      text === PLAN_APPROVAL_TEXT &&
      options.length === 2 &&
      options[0] === PLAN_APPROVAL_RUN &&
      options[1] === PLAN_APPROVAL_CANCEL
    ) {
      dispatch({
        type: "PLAN_GATE",
        question: {
          id: qid,
          text,
          options,
          receivedAt: Date.now(),
        },
      });
      return;
    }
    dispatch({
      type: "QUESTION_RECEIVED",
      question: {
        id: qid,
        text,
        options,
        ...(input ? { input } : {}),
        receivedAt: Date.now(),
      },
    });
  }

  function waitForPromptDecision(): Promise<PromptOutcome> {
    return new Promise((resolve) => {
      let settled = false;
      const finish = (outcome: PromptOutcome) => {
        if (settled) return;
        settled = true;
        resolvePromptDecision = null;
        cancelPrompt = null;
        resolve(outcome);
      };
      resolvePromptDecision = (outcome: PromptOutcome) => finish(outcome);
      cancelPrompt = () => finish("cancelled");
    });
  }

  function handlePreviewCard(msg: Record<string, unknown>) {
    const base = buildPendingRequest(msg);
    const step =
      typeof msg.step === "number" && Number.isFinite(msg.step) ? msg.step : 0;
    const card: PreviewCardState = {
      id: base.id,
      step,
      kind: base.kind,
      chainId: base.chainId,
      fallbackSummary: base.fallbackSummary,
      summary: base.summary,
      extraDisplay: base.extraDisplay,
      ...(base.displayNames ? { displayNames: base.displayNames } : {}),
      walletPreview: base.walletPreview,
      rawJson: base.rawJson,
      receivedAt: base.receivedAt,
    };
    dispatch({ type: "PREVIEW_CARD_RECEIVED", card });
  }

  async function handleRequest(msg: Record<string, unknown>) {
    if (msg.type === "preview_card") {
      throw new Error("preview_card must never reach wallet request handler");
    }
    const id = typeof msg.id === "string" ? msg.id : "";
    if (!id) return;

    const reqRunId = runIdOfWireId(id);
    if (reqRunId && abandonedRunIds.has(reqRunId)) {
      send({ type: "stop", id: reqRunId });
      logLine(`ignored signing request ${id} for stopped/cleared run ${reqRunId}`);
      return;
    }

    if (busy) {
      send({ type: "result", id, status: "error", error: "page busy" });
      return;
    }

    const seq = ++activeSeq;
    const isCurrent = () => activeSeq === seq && activeId === id;
    busy = true;
    activeId = id;
    let txHash: string | undefined;
    let keepTerminalCard = false;

    try {
      const pending = buildPendingRequest(msg);
      dispatch({ type: "REQUEST_RECEIVED", request: pending });

      if (!pending.autoApproved) {
        const outcome = await waitForPromptDecision();
        if (outcome === "cancelled") return;
        if (!isCurrent()) {
          logLine(`ignored late prompt decision for abandoned request ${id}`);
          return;
        }
        if (outcome === "denied") {
          dispatch({ type: "REQUEST_CLEARED" });
          send({ type: "result", id, status: "rejected", error: "user denied" });
          return;
        }
        dispatch({ type: "REQUEST_HANDED_TO_WALLET" });
      }

      if (!isCurrent()) {
        logLine(`ignored abandoned request ${id} before wallet call`);
        return;
      }

      const currentAcct = getAccount(config);
      if (currentAcct.connector && typeof currentAcct.connector.getChainId !== "function") {
        try {
          await reconnect(config);
        } catch {
          // Proceed to getChainId / wallet call so any error is reported cleanly
        }
        if (!isCurrent()) {
          logLine(`ignored abandoned request ${id} after wallet reconnect`);
          return;
        }
      }

      // Compare the wallet's REAL chain (FL-078), and also the chain wagmi will sign on: both must be the
      // requested one, so a wallet on a network wagmi doesn't know can never pass as the last known chain.
      const realChainId = walletChainId();
      const chainId = getChainId(config);
      if (realChainId !== msg.chain_id || chainId !== msg.chain_id) {
        send({
          type: "result",
          id,
          status: "error",
          error: `wallet chain ${realChainId} != requested ${String(msg.chain_id ?? "unknown")}`,
        });
        return;
      }

      // Compare the active wallet account with the run's bound account (FIX75 / C-3) right before signing.
      const expectedAccount = typeof msg.account === "string" ? msg.account.trim().toLowerCase() : "";
      const { address: activeAddress } = getActiveAccountInfo();
      if (!activeAddress || !expectedAccount || activeAddress.toLowerCase() !== expectedAccount) {
        send({
          type: "result",
          id,
          status: "error",
          error: "wallet account changed",
        });
        return;
      }

      if (msg.kind === "transaction") {
        send({ type: "wallet_pending", id });
        const tx = isPlainRecord(msg.tx) ? msg.tx : {};
        const to = typeof tx.to === "string" ? (tx.to as `0x${string}`) : undefined;
        const valueRaw = typeof tx.value === "string" || typeof tx.value === "number" ? tx.value : undefined;
        const dataRaw = typeof tx.data === "string" ? tx.data : undefined;

        const sentHash = await sendTransaction(config, {
          account: activeAddress as `0x${string}`,
          to,
          value: valueRaw ? BigInt(valueRaw) : 0n,
          data: dataRaw && dataRaw !== "0x" ? (dataRaw as `0x${string}`) : undefined,
          chainId,
        });
        if (!isCurrent()) {
          logLine(`Transaction ${sentHash} was sent before you stopped the run; watching its receipt...`);
          dispatch({ type: "STALE_TX_NOTICE", hash: sentHash });
          void waitForReceipt(sentHash, chainId).then(
            (r) => {
              const outcome = r.status === "success" ? "confirmed" : "reverted";
              logLine(
                `Transaction ${sentHash} (${outcome}, block ${r.blockNumber.toString()}) — sent before you stopped the run`
              );
            },
            (err) => {
              logLine(
                `Transaction ${sentHash} (sent before you stopped the run): receipt check ended (${formatReceiptErrorSummary(err)})`
              );
            }
          );
          return;
        }
        txHash = sentHash;
        logLine(`sent ${txHash}`);
        dispatch({ type: "REQUEST_WALLET_SETTLED" });

        const r = await waitForReceipt(txHash as `0x${string}`, chainId);
        if (!isCurrent()) {
          const outcome = r.status === "success" ? "confirmed" : "reverted";
          logLine(
            `Transaction ${txHash} (${outcome}, block ${r.blockNumber.toString()}) — sent before you stopped the run`
          );
          dispatch({ type: "STALE_TX_NOTICE", hash: txHash });
          return;
        }
        if (r.status === "success") {
          keepTerminalCard = true;
          dispatch({ type: "REQUEST_MINED" });
        }
        const blockNum =
          typeof r.blockNumber === "bigint" &&
          r.blockNumber >= 0n &&
          r.blockNumber <= BigInt(Number.MAX_SAFE_INTEGER)
            ? Number(r.blockNumber)
            : undefined;
        const blockHash =
          typeof r.blockHash === "string" && /^0x[0-9a-fA-F]{64}$/.test(r.blockHash)
            ? r.blockHash
            : undefined;
        send({
          type: "result",
          id,
          status: r.status === "success" ? "success" : "reverted",
          hash: txHash,
          ...(blockNum !== undefined ? { block_number: blockNum } : {}),
          ...(blockHash !== undefined ? { block_hash: blockHash } : {}),
          receipt: {
            status: r.status,
            blockNumber: r.blockNumber.toString(),
            ...(blockHash !== undefined ? { blockHash } : {}),
            gasUsed: r.gasUsed.toString(),
            to: r.to,
            from: r.from,
          },
        });
      } else if (msg.kind === "typed_data") {
        send({ type: "wallet_pending", id });
        const td = isPlainRecord(msg.typed_data) ? msg.typed_data : {};
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        const signature = await signTypedData(config, {
          account: activeAddress as `0x${string}`,
          domain: td.domain,
          types: td.types,
          primaryType: td.primaryType,
          message: td.message,
        } as any);
        if (!isCurrent()) {
          logLine(`ignored late signature for abandoned request ${id}`);
          return;
        }
        keepTerminalCard = true;
        dispatch({ type: "REQUEST_MINED" });
        send({ type: "result", id, status: "success", signature });
      } else {
        send({ type: "result", id, status: "error", error: "unknown kind" });
      }
    } catch (e) {
      const err = e as { name?: string; message?: string; shortMessage?: string };
      const reason = String(err.shortMessage ?? err.message ?? e).trim() || String(e);
      if (!isCurrent()) {
        if (txHash) {
          logLine(
            `Transaction ${txHash} was sent before you stopped the run; receipt check ended: ${reason.slice(0, 200)}`
          );
          dispatch({ type: "STALE_TX_NOTICE", hash: txHash });
        } else {
          logLine(
            `ignored late wallet result for abandoned request ${id}: ${reason.slice(0, 200)}`
          );
        }
        return;
      }
      if (txHash) {
        logLine(
          `receipt wait ended without final receipt for ${txHash}: ${reason.slice(0, 200)}`
        );
        send({
          type: "result",
          id,
          status: "pending",
          hash: txHash,
        });
      } else {
        const rejected = /reject|denied/i.test(`${err.name ?? ""} ${err.shortMessage ?? ""} ${err.message ?? ""}`);
        if (rejected) {
          keepTerminalCard = true;
          dispatch({ type: "REQUEST_REJECTED" });
        }
        send({
          type: "result",
          id,
          status: rejected ? "rejected" : "error",
          error: reason.slice(0, 500),
        });
      }
    } finally {
      if (isCurrent()) {
        if (!keepTerminalCard) {
          dispatch({ type: "REQUEST_CLEARED" });
        }
        busy = false;
        activeId = null;
        cancelPrompt = null;
        resolvePromptDecision = null;
      }
    }
  }

  function openSocket() {
    if (ws && ws.readyState === WebSocket.OPEN) {
      sendHello();
      return;
    }
    if (ws && ws.readyState === WebSocket.CONNECTING) {
      return;
    }

    dispatch({
      type: "SET_BRIDGE_STATUS",
      status: "connecting",
      message: `Connecting to bridge on 127.0.0.1:${port}...`,
    });

    const sock = new WebSocket(`ws://127.0.0.1:${port}/`);
    ws = sock;
    let opened = false;

    sock.onopen = () => {
      if (ws !== sock) return;
      opened = true;
      autoRetryCount = 0;
      if (retryTimer !== null) {
        window.clearTimeout(retryTimer);
        retryTimer = null;
      }
      sendHello();
    };

    sock.onclose = () => {
      if (ws !== sock) return;
      ws = null;
      activeRunId = null;
      activeQuestionId = null;
      awaitingRunStart = false;
      // The bridge cancels a run when the page disconnects; anything it reports later is stale.
      currentPromptId = null;
      clearDeferredPrompt();
      abandonActiveRequest("bridge disconnected");
      if (pendingTokenLookups.size > 0) {
        const resolvers = Array.from(pendingTokenLookups.values());
        pendingTokenLookups.clear();
        for (const resolve of resolvers) {
          resolve({
            ok: false,
            code: "disconnected",
            message: "The bridge disconnected.",
          });
        }
      }
      if (!opened && !disposed && autoRetryCount < 2) {
        const delayMs = autoRetryCount === 0 ? 150 : 400;
        autoRetryCount += 1;
        if (retryTimer !== null) {
          window.clearTimeout(retryTimer);
        }
        retryTimer = window.setTimeout(() => {
          retryTimer = null;
          if (!disposed) {
            openSocket();
          }
        }, delayMs);
        return;
      }
      dispatch({
        type: "SET_BRIDGE_STATUS",
        status: "disconnected",
        message: "Bridge disconnected.",
      });
    };

    sock.onmessage = (ev) => {
      if (ws !== sock) return;
      let parsed: unknown;
      try {
        parsed = JSON.parse(String(ev.data));
      } catch {
        return;
      }
      if (!isPlainRecord(parsed) || parsed.v !== 1) return;

      if (parsed.type === "ping") {
        send({ type: "pong" });
        return;
      }

      if (parsed.type === "model_list") {
        const rid = typeof parsed.request_id === "string" ? parsed.request_id : "";
        const resolve = pendingModelLists.get(rid);
        if (!resolve) return;
        pendingModelLists.delete(rid);
        const models: ListedModel[] = Array.isArray(parsed.models)
          ? parsed.models
              .filter((m: unknown): m is Record<string, unknown> => isPlainRecord(m) && typeof m.id === "string")
              .map((m: Record<string, unknown>) => ({
                id: m.id as string,
                label: typeof m.label === "string" ? m.label : null,
                created: typeof m.created === "number" ? m.created : null,
                ...(typeof m.vendor === "string" ? { vendor: m.vendor } : {}),
                ...(typeof m.source === "string" ? { source: m.source } : {}),
                ...(typeof m.category === "string" ? { category: m.category } : {}),
                ...(typeof m.status === "string" ? { status: m.status } : {}),
                ...(Array.isArray(m.efforts)
                  ? { efforts: (m.efforts as unknown[]).filter((e): e is string => typeof e === "string") }
                  : {}),
                ...(typeof m.tickets === "number" ? { tickets: m.tickets } : {}),
              }))
          : [];
        resolve({
          ok: parsed.ok === true,
          models,
          message: typeof parsed.message === "string" ? parsed.message : "",
        });
        return;
      }

      if (parsed.type === "token_info") {
        const rid = typeof parsed.request_id === "string" ? parsed.request_id : "";
        const resolve = pendingTokenLookups.get(rid);
        if (!resolve) return;
        pendingTokenLookups.delete(rid);
        const ok = parsed.ok === true;
        const code =
          typeof parsed.code === "string" && parsed.code.trim()
            ? parsed.code.trim()
            : undefined;
        const message = typeof parsed.message === "string" ? parsed.message : "";
        if (ok && isPlainRecord(parsed.token)) {
          const t = parsed.token;
          if (
            typeof t.chain_id === "number" &&
            typeof t.address === "string" &&
            typeof t.symbol === "string" &&
            typeof t.decimals === "number"
          ) {
            resolve({
              ok: true,
              token: {
                chainId: t.chain_id,
                address: t.address,
                symbol: t.symbol,
                name: typeof t.name === "string" && t.name.trim() ? t.name.trim() : t.symbol,
                decimals: t.decimals,
              },
              message,
            });
            return;
          }
        }
        resolve({
          ok: false,
          ...(code ? { code } : {}),
          message: message || "Could not look up that token.",
        });
        return;
      }

      if (parsed.type === "setup_result") {
        const ok = parsed.ok === true;
        const code =
          typeof parsed.code === "string" && parsed.code.trim()
            ? parsed.code.trim()
            : undefined;
        const message = typeof parsed.message === "string" ? parsed.message : ok ? "Saved." : "Setup failed.";
        dispatch({
          type: "LOG",
          entry: `${new Date().toISOString()} setup ${ok ? "saved" : "rejected"}${code ? ` (${code})` : ""}: ${message}`,
        });
        dispatch({ type: "SETUP_RESULT", ok, message, ...(code ? { code } : {}) });
        return;
      }

      if (parsed.type === "defaults_result") {
        const ok = parsed.ok === true;
        const message = typeof parsed.message === "string" ? parsed.message : "";
        dispatch({
          type: "LOG",
          entry: `${new Date().toISOString()} choices ${ok ? "remembered" : "not remembered"}${message ? `: ${message}` : ""}`,
        });
        dispatch({ type: "DEFAULTS_RESULT", ok, message });
        return;
      }

      if (parsed.type === "pin_result") {
        const ok = parsed.ok === true;
        const message =
          typeof parsed.message === "string" ? parsed.message : ok ? "Pincode verified." : "Pincode rejected.";
        const configured =
          typeof parsed.pin_configured === "boolean" ? parsed.pin_configured : undefined;
        dispatch({
          type: "LOG",
          entry: `${new Date().toISOString()} pincode ${ok ? "accepted" : "rejected"}`,
        });
        dispatch({
          type: "PIN_RESULT",
          ok,
          message,
          ...(configured !== undefined ? { configured } : {}),
        });
        return;
      }

      if (parsed.type === "hello") {
        if (parsed.locked === true) {
          dispatch({ type: "SESSION_LOCKED" });
        }
        if (typeof parsed.pin_configured === "boolean") {
          dispatch({
            type: "SET_PIN_CONFIGURED",
            configured: parsed.pin_configured,
          });
        }
        if (typeof parsed.cloud_reader_available === "boolean") {
          dispatch({
            type: "SET_CLOUD_READER_AVAILABLE",
            available: parsed.cloud_reader_available,
          });
        }
        if (typeof parsed.ask_before_every_signing === "boolean") {
          dispatch({
            type: "SET_ASK_BEFORE_EVERY_SIGNING",
            value: parsed.ask_before_every_signing,
          });
        }
        if (isPlainRecord(parsed.cloud_setup)) {
          const setup = parsed.cloud_setup;
          const models = Array.isArray(setup.models)
            ? setup.models.flatMap((item) => {
                if (
                  !isPlainRecord(item) ||
                  typeof item.id !== "string" ||
                  typeof item.label !== "string" ||
                  (item.kind !== "cloud" && item.kind !== "oa") ||
                  typeof item.base_url !== "string" ||
                  typeof item.model !== "string" ||
                  typeof item.timeout_seconds !== "number"
                ) {
                  return [];
                }
                const kind = item.kind === "oa" ? ("oa" as const) : ("cloud" as const);
                return [
                  {
                    id: item.id,
                    label: item.label,
                    kind,
                    baseUrl: item.base_url,
                    model: item.model,
                    timeoutSeconds: item.timeout_seconds,
                    keySet: item.key_set === true,
                    activeTickets: typeof item.active_tickets === "number" ? item.active_tickets : null,
                    ...(isPlainRecord(item.tickets) && typeof item.tickets.active === "number"
                      ? {
                          tickets: {
                            active: item.tickets.active,
                            spentRecent: typeof item.tickets.spent_recent === "number" ? item.tickets.spent_recent : 0,
                            spentTotal: typeof item.tickets.spent_total === "number" ? item.tickets.spent_total : 0,
                            windowSeconds:
                              typeof item.tickets.window_seconds === "number" ? item.tickets.window_seconds : 1200,
                            ...(typeof item.tickets.key_expires_at === "number"
                              ? { keyExpiresAt: item.tickets.key_expires_at }
                              : {}),
                            ...(typeof item.tickets.key_cost === "number" ? { keyCost: item.tickets.key_cost } : {}),
                          },
                        }
                      : {}),
                    reasoningEffort: typeof item.reasoning_effort === "string" ? item.reasoning_effort : null,
                    efforts: Array.isArray(item.efforts)
                      ? item.efforts.filter((e: unknown): e is string => typeof e === "string")
                      : [],
                    ...(item.tor === false ? { tor: false } : {}),
                  },
                ];
              })
            : [];
          if (
            typeof setup.cloud_threshold === "number" &&
            typeof setup.cloud_planner_ask === "boolean" &&
            typeof setup.allow_remote_extractor === "boolean" &&
            typeof setup.ask_before_every_signing === "boolean"
          ) {
            let policyCaps: Record<string, { perRequest: string; perRecipient: string }> | undefined;
            if (isPlainRecord(setup.policy_caps)) {
              policyCaps = {};
              for (const [sym, rawVal] of Object.entries(setup.policy_caps)) {
                if (
                  isPlainRecord(rawVal) &&
                  typeof rawVal.per_request === "string" &&
                  typeof rawVal.per_recipient === "string"
                ) {
                  policyCaps[sym.toUpperCase()] = {
                    perRequest: rawVal.per_request,
                    perRecipient: rawVal.per_recipient,
                  };
                }
              }
            }
            let autoApproveLimit: Record<string, string> | undefined;
            if (isPlainRecord(setup.auto_approve_limit)) {
              autoApproveLimit = {};
              for (const [sym, rawVal] of Object.entries(setup.auto_approve_limit)) {
                if (typeof rawVal === "string") {
                  autoApproveLimit[sym.toUpperCase()] = rawVal;
                }
              }
            }
            let addressBooks: Record<string, Record<string, string>> | undefined;
            if (isPlainRecord(setup.address_books)) {
              addressBooks = {};
              for (const [cid, rawBook] of Object.entries(setup.address_books)) {
                if (!/^\d+$/.test(cid) || !isPlainRecord(rawBook)) continue;
                const book: Record<string, string> = {};
                for (const [name, rawVal] of Object.entries(rawBook)) {
                  if (typeof rawVal === "string") book[name] = rawVal;
                }
                addressBooks[cid] = book;
              }
            }
            let addressBook: Record<string, string> | undefined;
            if (isPlainRecord(setup.address_book)) {
              addressBook = {};
              for (const [name, rawVal] of Object.entries(setup.address_book)) {
                if (typeof rawVal === "string") {
                  addressBook[name] = rawVal;
                }
              }
            }
            let blocklist: string[] | undefined;
            if (Array.isArray(setup.blocklist)) {
              blocklist = setup.blocklist.filter((a: unknown): a is string => typeof a === "string");
            }
            let tokens: Record<string, ChainTokenInfo[]> | undefined;
            if (isPlainRecord(setup.tokens)) {
              tokens = {};
              for (const [cid, rawList] of Object.entries(setup.tokens)) {
                if (!/^\d+$/.test(cid) || !Array.isArray(rawList)) continue;
                const list: ChainTokenInfo[] = [];
                for (const item of rawList) {
                  if (
                    !isPlainRecord(item) ||
                    typeof item.symbol !== "string" ||
                    typeof item.decimals !== "number"
                  ) {
                    continue;
                  }
                  const addr =
                    typeof item.address === "string" && item.address.trim()
                      ? item.address.trim()
                      : null;
                  list.push({
                    symbol: item.symbol,
                    address: addr,
                    decimals: item.decimals,
                    name:
                      typeof item.name === "string" && item.name.trim()
                        ? item.name.trim()
                        : item.symbol,
                    builtin: item.builtin === true,
                  });
                }
                tokens[cid] = list;
              }
            }
            const numOrNull = (v: unknown): number | null =>
              typeof v === "number" && Number.isFinite(v) ? v : null;
            const localModels = Array.isArray(setup.local_models)
              ? setup.local_models.flatMap((item) => {
                  if (
                    !isPlainRecord(item) ||
                    typeof item.id !== "string" ||
                    typeof item.label !== "string" ||
                    typeof item.base_url !== "string" ||
                    typeof item.model !== "string"
                  ) {
                    return [];
                  }
                  return [
                    {
                      id: item.id,
                      label: item.label,
                      baseUrl: item.base_url,
                      model: item.model,
                      temperature: numOrNull(item.temperature),
                      effectiveTemperature: numOrNull(item.effective_temperature),
                      topP: numOrNull(item.top_p),
                      maxTokens: numOrNull(item.max_tokens),
                      repeatPenalty: numOrNull(item.repeat_penalty),
                      nCtx: numOrNull(item.n_ctx),
                    },
                  ];
                })
              : undefined;
            if (setup.receipt_source === "wallet" || setup.receipt_source === "public") {
              receiptSource = setup.receipt_source;
            }
            const rawNetwork = setup.network;
            const network =
              isPlainRecord(rawNetwork) &&
              (rawNetwork.mode === "tor" || rawNetwork.mode === "direct")
                ? {
                    mode: rawNetwork.mode as "tor" | "direct",
                    ownIpFallback: (rawNetwork.own_ip_fallback === "never" ? "never" : "ask") as "ask" | "never",
                    socks: typeof rawNetwork.socks === "string" ? rawNetwork.socks : "",
                    ...(typeof rawNetwork.tor_ok === "boolean" ? { torOk: rawNetwork.tor_ok } : {}),
                    ...(typeof rawNetwork.tor_detail === "string" ? { torDetail: rawNetwork.tor_detail } : {}),
                  }
                : undefined;
            const tools: ToolSetupItem[] | undefined = Array.isArray(setup.tools)
              ? setup.tools
                  .filter((t): t is Record<string, unknown> => isPlainRecord(t) && typeof t.name === "string")
                  .map((t) => ({
                    name: String(t.name),
                    kind: typeof t.kind === "string" ? t.kind : "",
                    description: typeof t.description === "string" ? t.description : "",
                    enabled: t.enabled !== false,
                  }))
              : undefined;
            dispatch({
              type: "SET_CLOUD_SETUP",
              setup: {
                cloudThreshold: setup.cloud_threshold,
                cloudPlannerAsk: setup.cloud_planner_ask,
                ...(setup.planner_mode === "local" || setup.planner_mode === "cloud"
                  ? { plannerMode: setup.planner_mode as "local" | "cloud" }
                  : {}),
                receiptSource: receiptSource,
                ...(network ? { network } : {}),
                ...(isPlainRecord(setup.helios) && typeof setup.helios.ok === "boolean"
                  ? {
                      helios: {
                        ok: setup.helios.ok,
                        detail: typeof setup.helios.detail === "string" ? setup.helios.detail : "",
                      },
                    }
                  : {}),
                allowRemoteExtractor: setup.allow_remote_extractor,
                askBeforeEverySigning: setup.ask_before_every_signing,
                models,
                localModels,
                ...(typeof setup.permit_expiry_seconds === "number"
                  ? { permitExpirySeconds: setup.permit_expiry_seconds }
                  : {}),
                ...(typeof setup.max_permit_deadline_seconds === "number"
                  ? { maxPermitDeadlineSeconds: setup.max_permit_deadline_seconds }
                  : {}),
                ...(setup.permit_expiry_mode === "ask" || setup.permit_expiry_mode === "default"
                  ? { permitExpiryMode: setup.permit_expiry_mode }
                  : {}),
                policyCaps,
                autoApproveLimit,
                addressBook,
                ...(addressBooks ? { addressBooks } : {}),
                ...(blocklist ? { blocklist } : {}),
                ...(tokens ? { tokens } : {}),
                ...(tools ? { tools } : {}),
                ...(isPlainRecord(setup.page_defaults)
                  ? {
                      pageDefaults: {
                        ...(typeof setup.page_defaults.rpc_verify === "boolean"
                          ? { rpcVerify: setup.page_defaults.rpc_verify }
                          : {}),
                        ...(typeof setup.page_defaults.preview === "boolean"
                          ? { preview: setup.page_defaults.preview }
                          : {}),
                        ...(setup.page_defaults.reader === "local" || setup.page_defaults.reader === "cloud"
                          ? { reader: setup.page_defaults.reader as "local" | "cloud" }
                          : {}),
                        ...(typeof setup.page_defaults.wallet === "string" &&
                        /^[A-Za-z0-9._-]{1,80}$/.test(setup.page_defaults.wallet)
                          ? { wallet: setup.page_defaults.wallet }
                          : {}),
                      },
                    }
                  : {}),
              },
            });
          }
        }
        const rpcOptions = Array.isArray(parsed.rpc_options)
          ? parsed.rpc_options
              .filter((o): o is Record<string, unknown> => isPlainRecord(o) && typeof o.id === "string" && typeof o.label === "string")
              .map((o) => ({
                id: String(o.id),
                label: String(o.label),
                ...(o.kind === "remote" || o.kind === "local" ? { kind: o.kind as "local" | "remote" } : {}),
                ...(typeof o.chain_id === "number" && Number.isFinite(o.chain_id)
                  ? { chain_id: o.chain_id }
                  : o.chain_id === null
                    ? { chain_id: null }
                    : {}),
                ...(o.helios === false ? { helios: false } : {}),
                ...(o.tor === false ? { tor: false } : {}),
              }))
          : undefined;
        const modelOptions = Array.isArray(parsed.model_options)
          ? parsed.model_options
              .filter(
                (o): o is Record<string, unknown> =>
                  isPlainRecord(o) &&
                  typeof o.id === "string" &&
                  typeof o.label === "string" &&
                  (o.kind === "local" || o.kind === "cloud" || o.kind === "oa")
              )
              .map((o) => ({
                id: String(o.id),
                label: String(o.label),
                kind:
                  o.kind === "oa"
                    ? ("oa" as const)
                    : o.kind === "cloud"
                      ? ("cloud" as const)
                      : ("local" as const),
                ...(o.tor === false ? { tor: false } : {}),
              }))
          : undefined;
        const rpcDefault = typeof parsed.rpc_default === "string" ? parsed.rpc_default : undefined;
        const modelDefault = typeof parsed.model_default === "string" ? parsed.model_default : undefined;
        const cloudModelDefault =
          typeof parsed.cloud_model_default === "string" ? parsed.cloud_model_default : undefined;
        const exchangeOptions = Array.isArray(parsed.exchange_options)
          ? parsed.exchange_options
              .filter(
                (o): o is Record<string, unknown> =>
                  isPlainRecord(o) && typeof o.id === "string" && typeof o.label === "string"
              )
              .map((o) => ({
                id: String(o.id),
                label: String(o.label),
                ...(typeof o.chain_id === "number" && Number.isFinite(o.chain_id)
                  ? { chain_id: o.chain_id }
                  : o.chain_id === null
                    ? { chain_id: null }
                    : {}),
              }))
          : undefined;
        const exchangeDefault =
          typeof parsed.exchange_default === "string" ? parsed.exchange_default : undefined;
        const searchOptions = Array.isArray(parsed.search_options)
          ? parsed.search_options
              .filter(
                (o): o is Record<string, unknown> =>
                  isPlainRecord(o) && typeof o.id === "string" && typeof o.label === "string"
              )
              .map((o) => ({
                id: String(o.id),
                label: String(o.label),
                ...(typeof o.kind === "string" ? { kind: o.kind } : {}),
                available: o.available !== false,
                ...(typeof o.has_key === "boolean" ? { hasKey: o.has_key } : {}),
                ...(typeof o.key_source === "string" ? { keySource: o.key_source } : {}),
                ...(typeof o.reason === "string" && o.reason.trim()
                  ? { reason: o.reason.trim() }
                  : { reason: null }),
              }))
          : undefined;
        const searchDefault =
          typeof parsed.search_default === "string" ? parsed.search_default : undefined;
        if (
          rpcOptions ||
          modelOptions ||
          exchangeOptions ||
          searchOptions ||
          rpcDefault !== undefined ||
          modelDefault !== undefined ||
          cloudModelDefault !== undefined ||
          exchangeDefault !== undefined ||
          searchDefault !== undefined
        ) {
          dispatch({
            type: "SET_PROVIDER_OPTIONS",
            ...(rpcOptions ? { rpcOptions } : {}),
            ...(rpcDefault !== undefined ? { rpcDefault } : {}),
            ...(modelOptions ? { modelOptions } : {}),
            ...(modelDefault !== undefined ? { modelDefault } : {}),
            ...(cloudModelDefault !== undefined ? { cloudModelDefault } : {}),
            ...(exchangeOptions ? { exchangeOptions } : {}),
            ...(exchangeDefault !== undefined ? { exchangeDefault } : {}),
            ...(searchOptions ? { searchOptions } : {}),
            ...(searchDefault !== undefined ? { searchDefault } : {}),
          });
        }
        return;
      }

      if (parsed.type === "cancel" && typeof parsed.id === "string") {
        if (parsed.id === activeQuestionId) {
          activeQuestionId = null;
          dispatch({ type: "QUESTION_CLEARED" });
          logLine(`cancelled ${parsed.id}`);
          return;
        }
        if (parsed.id === activeId) {
          abandonActiveRequest("cancelled");
        }
        return;
      }

      if (parsed.type === "status") {
        handleStatus(parsed);
        return;
      }
      if (parsed.type === "question" && typeof parsed.id === "string") {
        handleQuestion(parsed);
        return;
      }
      if (parsed.type === "preview_card" && typeof parsed.id === "string") {
        handlePreviewCard(parsed);
        return;
      }
      if (parsed.type === "preview_totals") {
        const lines = Array.isArray(parsed.lines)
          ? parsed.lines.map((line) => String(line))
          : [];
        dispatch({ type: "PREVIEW_TOTALS_RECEIVED", lines });
        return;
      }
      if (parsed.type === "run_record") {
        const runId = typeof parsed.run === "string" ? parsed.run : "";
        const runRecord = isPlainRecord(parsed.record) ? (parsed.record as Record<string, unknown>) : null;
        if (runRecord) {
          dispatch({ type: "RUN_RECORD_RECEIVED", runId, runRecord });
        }
        return;
      }
      if (parsed.type === "request" && typeof parsed.id === "string") {
        void handleRequest(parsed);
      }
    };
  }

  return {
    init() {
      disposed = false;
      autoRetryCount = 0;
      dispatch({
        type: "INIT_CONNECTION",
        port,
        statusMessage: "Connecting to local bridge...",
      });
      syncConnectors();

      const acct = getActiveAccountInfo();
      const cid = walletChainId();
      if (acct.address) {
        walletName = acct.connector?.name ?? walletName;
        dispatch({
          type: "SET_WALLET",
          address: acct.address,
          accounts: acct.accounts,
          chainId: typeof cid === "number" ? cid : null,
          walletName,
          activeConnectorId: acct.connector?.id ?? null,
        });
      }
      void reconnect(config)
        .catch(() => [])
        .finally(() => {
          if (disposed) return;
          syncConnectors();
          const rehydrated = getActiveAccountInfo();
          const rehydratedCid = walletChainId();
          if (rehydrated.address) {
            walletName = rehydrated.connector?.name ?? walletName;
            dispatch({
              type: "SET_WALLET",
              address: rehydrated.address,
              accounts: rehydrated.accounts,
              chainId: typeof rehydratedCid === "number" ? rehydratedCid : null,
              walletName,
              activeConnectorId: rehydrated.connector?.id ?? null,
            });
            if (ws && ws.readyState === WebSocket.OPEN) {
              sendHello(rehydrated.address, typeof rehydratedCid === "number" ? rehydratedCid : null);
            }
          }
        });
      openSocket();

      const t1 = window.setTimeout(syncConnectors, 500);
      const t2 = window.setTimeout(syncConnectors, 1500);

      const unwatchAccount = watchAccount(config, {
        onChange(next, prev) {
          const nextAddresses = Array.isArray(next.addresses)
            ? [...next.addresses]
            : next.address
              ? [next.address]
              : [];
          const prevAddresses = Array.isArray(prev.addresses)
            ? [...prev.addresses]
            : prev.address
              ? [prev.address]
              : [];
          const addressesChanged =
            nextAddresses.length !== prevAddresses.length ||
            nextAddresses.some((a, i) => a !== prevAddresses[i]);

          // A different wallet with the same account address is still a different signer: show it.
          const walletChanged = next.connector?.uid !== prev.connector?.uid;
          if (
            next.address !== prev.address ||
            next.chainId !== prev.chainId ||
            addressesChanged ||
            walletChanged
          ) {
            const currentChain = walletChainId();
            if (next.address !== prev.address) {
              selectedAddress = next.address ?? null;
            }
            const active = getActiveAccountInfo();
            if (next.connector?.name) {
              walletName = next.connector.name;
            }
            dispatch({
              type: "SET_WALLET",
              address: active.address,
              accounts: active.accounts,
              chainId: typeof currentChain === "number" ? currentChain : null,
              walletName,
              activeConnectorId: next.connector?.id ?? null,
            });
            if (ws && ws.readyState === WebSocket.OPEN) {
              if (!active.address) {
                sendHello(null, null);
              } else {
                sendHello(active.address, typeof currentChain === "number" ? currentChain : null);
              }
              logLine(`account changed ${active.address ?? "disconnected"} chain ${currentChain}`);
            } else if (!active.address) {
              walletName = "";
            }
          }
        },
      });

      const unwatchChain = watchChainId(config, {
        onChange(chainId, prev) {
          if (chainId !== prev) {
            const nextAcct = getActiveAccountInfo();
            dispatch({
              type: "SET_WALLET",
              address: nextAcct.address,
              accounts: nextAcct.accounts,
              chainId,
            });
            if (ws && ws.readyState === WebSocket.OPEN) {
              sendHello(nextAcct.address, chainId);
              logLine(`chain changed ${chainId}`);
            }
          }
        },
      });

      // Wallets announce themselves one by one (EIP-6963), some after the page has started: keep the
      // list in step instead of only reading it at start-up (a late MetaMask was missing otherwise).
      const unwatchConnectors = watchConnectors(config, {
        onChange() {
          if (!disposed) syncConnectors();
        },
      });

      // Coming back to this tab (for example after turning a wallet extension on or off) asks every
      // wallet to announce itself again, so the list is current without pressing Refresh.
      const recheckWallets = () => {
        if (disposed || document.visibilityState === "hidden") return;
        try {
          window.dispatchEvent(new Event("eip6963:requestProvider"));
        } catch {
          // The current list is still read below.
        }
        syncConnectors();
      };
      window.addEventListener("focus", recheckWallets);
      document.addEventListener("visibilitychange", recheckWallets);

      return () => {
        disposed = true;
        unwatchConnectors();
        window.removeEventListener("focus", recheckWallets);
        document.removeEventListener("visibilitychange", recheckWallets);
        if (retryTimer !== null) {
          window.clearTimeout(retryTimer);
          retryTimer = null;
        }
        window.clearTimeout(t1);
        window.clearTimeout(t2);
        unwatchAccount();
        unwatchChain();
        if (ws) {
          const sock = ws;
          ws = null;
          sock.close();
        }
      };
    },

    async connectWallet(connectorId: string) {
      const list = getConnectors(config);
      const connector = list.find((c) => c.id === connectorId);
      if (!connector) {
        dispatch({
          type: "SET_WALLET_ERROR",
          error: "That wallet is no longer available. Turn its extension on, then reload this page.",
        });
        return false;
      }
      dispatch({ type: "SET_WALLET_ERROR", error: null });
      latestConnectTarget = connectorId;
      connectAttempt += 1;
      const thisAttempt = connectAttempt;
      userConnectInFlight += 1;
      try {
        let accounts: string[];
        let chainId: number;
        const existing = getConnections(config).find((c) => c.connector.id === connectorId);
        if (existing) {
          // Already connected (for example restored after a reload, or used earlier): make it the
          // active wallet instead of asking it again, which the wallet library refuses.
          if (getAccount(config).connector?.uid !== existing.connector.uid) {
            await switchAccount(config, { connector: existing.connector });
          }
          accounts = [...existing.accounts];
          chainId = existing.chainId;
        } else {
          // Some wallets never answer when locked or when an earlier request is still open in them;
          // stop waiting after a while so another wallet can be chosen.
          let timer = 0;
          const pending = connect(config, { connector });
          const timeout = new Promise<never>((_, reject) => {
            timer = window.setTimeout(
              () => {
                // The wallet's own request is still open. If it is approved later, that wallet would
                // silently become the one that signs (unnoticed when it shares the account address),
                // so drop that late connection unless the user has chosen this wallet again since.
                void pending
                  .then(() => {
                    const choseItAgain = latestConnectTarget === connectorId && connectAttempt > thisAttempt;
                    return choseItAgain ? undefined : disconnect(config, { connector });
                  })
                  .catch(() => undefined);
                reject(
                  new Error(
                    `${connector.name} did not answer. Open it from the browser toolbar (it may be locked or have a request waiting), then choose it again.`,
                  ),
                );
              },
              WALLET_CONNECT_TIMEOUT_MS,
            );
          });
          try {
            const result = await Promise.race([pending, timeout]);
            accounts = [...result.accounts];
            chainId = result.chainId;
          } finally {
            window.clearTimeout(timer);
          }
        }
        await dropOtherWallets(connector.uid);
        walletName = connector.name;
        const addr = accounts[0] ?? null;
        selectedAddress = addr;
        dispatch({
          type: "SET_WALLET",
          address: addr,
          accounts,
          chainId,
          walletName,
          activeConnectorId: connector.id,
        });
        logLine(`connected ${connector.name} ${addr ?? ""} chain ${chainId}`);
        openSocket();
        return true;
      } catch (e) {
        const raw = (e as Error).message || "Wallet connection failed.";
        // Show the wallet's own reason without the wallet library's version footer.
        const msg = raw.split(/\n|Version: /)[0].trim() || "Wallet connection failed.";
        dispatch({ type: "SET_WALLET_ERROR", error: msg });
        logLine(`connect failed: ${msg}`);
        return false;
      } finally {
        userConnectInFlight -= 1;
      }
    },

    async settleRestoredWallets(preferredId: string | null) {
      if (userConnectInFlight > 0) return;
      const connections = getConnections(config);
      if (connections.length === 0) return;
      const currentUid = getAccount(config).connector?.uid ?? null;
      const preferred = preferredId ? connections.find((c) => c.connector.id === preferredId) : undefined;
      if (connections.length === 1 && (!preferred || preferred.connector.uid === currentUid)) return;
      try {
        // The saved wallet came back on its own (already approved): use it, without a popup.
        if (preferred && preferred.connector.uid !== currentUid) {
          await switchAccount(config, { connector: preferred.connector });
        }
        const keepUid = preferred?.connector.uid ?? currentUid;
        if (keepUid) await dropOtherWallets(keepUid);
      } catch (e) {
        logLine(`wallet restore notice: ${(e as Error).message || "could not settle wallets"}`);
      }
      const info = getActiveAccountInfo();
      const cid = walletChainId();
      walletName = info.connector?.name ?? walletName;
      dispatch({
        type: "SET_WALLET",
        address: info.address,
        accounts: info.accounts,
        chainId: typeof cid === "number" ? cid : null,
        walletName: info.address ? walletName : "",
        activeConnectorId: info.address ? (info.connector?.id ?? null) : null,
      });
      if (ws && ws.readyState === WebSocket.OPEN) {
        sendHello(info.address, typeof cid === "number" ? cid : null);
      }
      logLine(`using ${info.address ? walletName : "no wallet"} after restore`);
    },

    listModels(target: string, apiKey?: string) {
      return new Promise<ModelListResult>((resolve) => {
        if (!ws || ws.readyState !== WebSocket.OPEN) {
          resolve({ ok: false, models: [], message: "The bridge is not connected." });
          return;
        }
        modelListSeq += 1;
        const rid = `models-${modelListSeq}`;
        const timer = window.setTimeout(() => {
          if (pendingModelLists.delete(rid)) {
            resolve({ ok: false, models: [], message: "The model list did not arrive. Restart the app with this build." });
          }
        }, 25000);
        pendingModelLists.set(rid, (result) => {
          window.clearTimeout(timer);
          resolve(result);
        });
        send({
          type: "list_models",
          request_id: rid,
          target,
          ...(apiKey && apiKey.trim() ? { api_key: apiKey.trim() } : {}),
        });
      });
    },

    lookupToken(chainId: number, address: string) {
      return new Promise<TokenLookupResult>((resolve) => {
        if (!ws || ws.readyState !== WebSocket.OPEN) {
          resolve({
            ok: false,
            code: "disconnected",
            message: "The bridge is not connected.",
          });
          return;
        }
        tokenLookupSeq += 1;
        const rid = `tok-${tokenLookupSeq}`;
        const timer = window.setTimeout(() => {
          if (pendingTokenLookups.delete(rid)) {
            resolve({
              ok: false,
              code: "timeout",
              message: "The token lookup timed out.",
            });
          }
        }, 30000);
        pendingTokenLookups.set(rid, (result) => {
          window.clearTimeout(timer);
          resolve(result);
        });
        send({
          type: "token_lookup",
          request_id: rid,
          chain_id: chainId,
          address: address.trim(),
        });
      });
    },

    async getWalletProvider() {
      const acct = getAccount(config);
      if (acct.connector && typeof acct.connector.getProvider === "function") {
        try {
          const prov = await acct.connector.getProvider();
          if (
            prov &&
            typeof prov === "object" &&
            typeof (prov as { request?: unknown }).request === "function"
          ) {
            return prov as EIP1193Provider;
          }
        } catch {
          // Fall through to window.ethereum fallback
        }
      }
      if (typeof window !== "undefined") {
        const eth = (window as unknown as { ethereum?: unknown }).ethereum;
        if (
          eth &&
          typeof eth === "object" &&
          typeof (eth as { request?: unknown }).request === "function"
        ) {
          return eth as EIP1193Provider;
        }
      }
      return null;
    },

    async watchWalletAsset(asset: { address: string; symbol: string; decimals: number }) {
      if (!getAccount(config).isConnected) {
        return "Connect a wallet first.";
      }
      try {
        const client = await getConnectorClient(config);
        const added = await viemWatchAsset(client, {
          type: "ERC20",
          options: {
            address: asset.address,
            symbol: asset.symbol,
            decimals: asset.decimals,
          },
        });
        if (!added) {
          return "The wallet did not add the token.";
        }
        logLine(`added ${asset.symbol} to wallet`);
        return null;
      } catch (e) {
        const err = e as {
          name?: unknown;
          shortMessage?: unknown;
          message?: unknown;
          code?: unknown;
        };
        if (isUserRejectionError(err)) {
          return "Cancelled in the wallet.";
        }
        const msg =
          typeof err.shortMessage === "string" && err.shortMessage.trim()
            ? err.shortMessage.trim()
            : typeof err.message === "string" && err.message.trim()
              ? err.message.trim()
              : "Could not add this token to the wallet.";
        logLine(`wallet_watchAsset failed: ${msg.slice(0, 200)}`);
        return msg.slice(0, 200);
      }
    },

    async switchNetwork(chainId: number) {
      if (chainId !== foundry.id && chainId !== sepolia.id && chainId !== mainnet.id) {
        return `That network (${formatChainName(chainId)}) isn't supported yet.`;
      }
      if (!getAccount(config).isConnected) {
        return "Connect a wallet first.";
      }
      if (walletChainId() === chainId) {
        return null;
      }
      try {
        // wagmi asks the wallet to switch and, when the wallet does not know the network yet
        // (Anvil in a fresh MetaMask), offers to add it from the chain definition.
        await switchChain(config, { chainId });
        logLine(`switched network to ${formatChainName(chainId)}`);
        return null;
      } catch (e) {
        const msg = (e as Error).message || "The wallet did not switch networks.";
        logLine(`switch network failed: ${msg}`);
        if (/reject|denied|cancel/i.test(msg)) {
          return "The switch was cancelled in the wallet.";
        }
        return chainId === foundry.id
          ? "Could not switch to Anvil. Is anvil running on 127.0.0.1:8545?"
          : chainId === mainnet.id
            ? "Could not switch to Ethereum mainnet in the wallet."
            : "Could not switch to Sepolia in the wallet.";
      }
    },

    async disconnectWallet() {
      // Every connection, not only the active one: the wallet library otherwise makes the next
      // connected wallet active while the page shows no wallet.
      for (const c of getConnections(config)) {
        try {
          await disconnect(config, { connector: c.connector });
        } catch (e) {
          logLine(`disconnect notice: ${(e as Error).message || "disconnected locally"}`);
        }
      }
      if (getAccount(config).connector) {
        try {
          await disconnect(config);
        } catch {
          // Disconnected locally.
        }
      }
      walletName = "";
      selectedAddress = null;
      dispatch({
        type: "SET_WALLET",
        address: null,
        accounts: [],
        chainId: null,
        walletName: "",
        activeConnectorId: null,
      });
      dispatch({ type: "SET_WALLET_ERROR", error: null });
      if (ws && ws.readyState === WebSocket.OPEN) {
        sendHello(null, null);
      }
      logLine("disconnected wallet");
    },

    selectAccount(address: string) {
      const acct = getAccount(config);
      const accounts: string[] = Array.isArray(acct.addresses)
        ? [...acct.addresses]
        : acct.address
          ? [acct.address]
          : [];
      const matched = accounts.find((a) => a.toLowerCase() === address.toLowerCase());
      if (!matched) return;
      selectedAddress = matched;
      const cid = walletChainId();
      const chainId = typeof cid === "number" ? cid : null;
      dispatch({
        type: "SET_WALLET",
        address: matched,
        accounts,
        chainId,
        walletName: acct.connector?.name ?? walletName,
        activeConnectorId: acct.connector?.id ?? null,
      });
      if (ws && ws.readyState === WebSocket.OPEN) {
        sendHello(matched, chainId);
      }
      logLine(`switched account ${matched}`);
    },

    reconnectSocket() {
      autoRetryCount = 0;
      if (retryTimer !== null) {
        window.clearTimeout(retryTimer);
        retryTimer = null;
      }
      openSocket();
    },

    sendPrompt(
      text: string,
      attachments: WireAttachment[],
      reader: ReaderChoice = "local",
      preview = false,
      rpc?: string | null,
      model?: string | null,
      cloudModel?: string | null,
      rpcVerify?: boolean,
      askBeforeEvery?: boolean,
      exchange?: string | null,
      displayText?: string,
      search?: string | null,
      permit2Expiry?: number
    ) {
      const acct = getActiveAccountInfo();
      const cid = walletChainId();
      if (
        busy ||
        !ws ||
        ws.readyState !== WebSocket.OPEN ||
        !acct.address ||
        typeof cid !== "number" ||
        cid <= 0
      ) {
        return;
      }
      dispatch({ type: "RUN_SUBMITTED", requestText: displayText });
      activeRunId = null;
      awaitingRunStart = true;
      const newPromptId = `p-${++promptSeq}`;
      currentPromptId = newPromptId;
      const payload: Record<string, unknown> = {
        type: "prompt",
        id: newPromptId,
        text,
        reader: reader === "cloud" ? "cloud" : "local",
      };
      if (typeof rpc === "string" && rpc.trim()) {
        payload.rpc = rpc.trim();
      }
      if (typeof rpcVerify === "boolean") {
        payload.rpc_verify = rpcVerify;
      }
      if (typeof model === "string" && model.trim()) {
        payload.model = model.trim();
      }
      if (typeof cloudModel === "string" && cloudModel.trim()) {
        payload.cloud_model = cloudModel.trim();
      }
      if (typeof exchange === "string" && exchange.trim()) {
        payload.exchange = exchange.trim();
      }
      if (typeof search === "string" && search.trim()) {
        payload.search = search.trim();
      }
      if (preview === true) {
        payload.preview = true;
      }
      if (typeof askBeforeEvery === "boolean") {
        payload.ask_before_every = askBeforeEvery;
      }
      if (typeof permit2Expiry === "number" && Number.isInteger(permit2Expiry) && permit2Expiry > 0) {
        payload.permit2_expiry = permit2Expiry;
      }
      if (attachments.length > 0) {
        payload.attachments = attachments;
      }
      if (staleRunsPending()) {
        clearDeferredPrompt();
        deferredPrompt = payload;
        logLine(`prompt ${newPromptId} waits for the cleared request to stop`);
        deferredTimer = window.setTimeout(() => {
          deferredTimer = null;
          flushDeferredPrompt(true);
        }, 15000);
        return;
      }
      send(payload);
    },

    sendSetup(payload: {
      cloudThreshold: number;
      cloudPlannerAsk: boolean;
      allowRemoteExtractor: boolean;
      askBeforeEverySigning: boolean;
      cloudModel?: string;
      model?: string;
      baseUrl?: string;
      timeoutSeconds?: number;
      apiKey?: string;
      clearApiKey?: boolean;
      search?: string;
      searchApiKey?: string;
      clearSearchApiKey?: boolean;
      ticketCode?: string;
      clearTicketCode?: boolean;
      provider?: string;
      localModel?: LocalModelSetupPayload;
      permitExpirySeconds?: number;
      permitExpiryMode?: "default" | "ask";
      plannerMode?: "local" | "cloud";
      receiptSource?: ReceiptSource;
      networkMode?: "tor" | "direct";
      ownIpFallback?: "ask" | "never";
      reasoningEffort?: string;
      policyCaps?: Record<string, { per_request: string; per_recipient: string }>;
      autoApproveLimit?: Record<string, string>;
      addressBook?: Record<string, string>;
      addressBookChainId?: number;
      blocklist?: string[];
      addToken?: AddTokenSetupPayload;
      removeToken?: RemoveTokenSetupPayload;
      enabledTools?: string[];
    }): boolean {
      if (!ws || ws.readyState !== WebSocket.OPEN) return false;
      const body: Record<string, unknown> = {
        type: "setup",
        cloud_threshold: payload.cloudThreshold,
        cloud_planner_ask: payload.cloudPlannerAsk,
        allow_remote_extractor: payload.allowRemoteExtractor,
        ask_before_every_signing: payload.askBeforeEverySigning,
      };
      if (payload.plannerMode) body.planner_mode = payload.plannerMode;
      if (payload.receiptSource) {
        body.receipt_source = payload.receiptSource;
        receiptSource = payload.receiptSource;
      }
      if (payload.networkMode) body.network_mode = payload.networkMode;
      if (payload.ownIpFallback) body.own_ip_fallback = payload.ownIpFallback;
      if (payload.cloudModel) body.cloud_model = payload.cloudModel;
      if (payload.model) body.model = payload.model;
      if (payload.baseUrl) body.base_url = payload.baseUrl;
      if (typeof payload.timeoutSeconds === "number") body.timeout_seconds = payload.timeoutSeconds;
      if (payload.apiKey && payload.apiKey.trim()) body.api_key = payload.apiKey.trim();
      if (payload.clearApiKey) body.clear_api_key = true;
      if (payload.search) body.search = payload.search;
      if (payload.searchApiKey && payload.searchApiKey.trim()) {
        body.search_api_key = payload.searchApiKey.trim();
      }
      if (payload.clearSearchApiKey) body.clear_search_api_key = true;
      if (payload.ticketCode && payload.ticketCode.trim()) body.ticket_code = payload.ticketCode.trim();
      if (payload.clearTicketCode) body.clear_ticket_code = true;
      if (payload.provider) body.provider = payload.provider;
      if (typeof payload.permitExpirySeconds === "number") body.permit_expiry_seconds = payload.permitExpirySeconds;
      if (payload.permitExpiryMode) body.permit_expiry_mode = payload.permitExpiryMode;
      if (typeof payload.reasoningEffort === "string") body.reasoning_effort = payload.reasoningEffort;
      if (payload.localModel) {
        body.local_model = {
          id: payload.localModel.id,
          base_url: payload.localModel.baseUrl,
          temperature: payload.localModel.temperature,
          top_p: payload.localModel.topP,
          max_tokens: payload.localModel.maxTokens,
          repeat_penalty: payload.localModel.repeatPenalty,
        };
      }
      if (payload.policyCaps) body.policy_caps = payload.policyCaps;
      if (payload.autoApproveLimit) body.auto_approve_limit = payload.autoApproveLimit;
      if (payload.addressBook !== undefined) body.address_book = payload.addressBook;
      if (typeof payload.addressBookChainId === "number") body.address_book_chain_id = payload.addressBookChainId;
      if (payload.blocklist !== undefined) body.blocklist = payload.blocklist;
      if (payload.addToken) {
        body.add_token = {
          chain_id: payload.addToken.chainId,
          address: payload.addToken.address,
          symbol: payload.addToken.symbol,
          decimals: payload.addToken.decimals,
        };
      }
      if (payload.removeToken) {
        body.remove_token = {
          chain_id: payload.removeToken.chainId,
          address: payload.removeToken.address,
        };
      }
      if (payload.enabledTools !== undefined) body.enabled_tools = payload.enabledTools;
      send(body);
      return true;
    },

    sendDefaults(defaults: PageDefaultsPayload): boolean {
      if (!ws || ws.readyState !== WebSocket.OPEN) return false;
      const body: Record<string, unknown> = { type: "defaults" };
      if (defaults.rpc) body.rpc = defaults.rpc;
      if (defaults.model) body.model = defaults.model;
      if (defaults.cloudModel) body.cloud_model = defaults.cloudModel;
      if (defaults.exchange) body.exchange = defaults.exchange;
      if (defaults.search) body.search = defaults.search;
      if (typeof defaults.rpcVerify === "boolean") body.rpc_verify = defaults.rpcVerify;
      if (typeof defaults.preview === "boolean") body.preview = defaults.preview;
      if (defaults.reader === "local" || defaults.reader === "cloud") body.reader = defaults.reader;
      if (typeof defaults.wallet === "string" && /^[A-Za-z0-9._-]{1,80}$/.test(defaults.wallet)) body.wallet = defaults.wallet;
      if (Object.keys(body).length === 1) return true;
      send(body);
      return true;
    },

    sendPinAuth(mode: "existing" | "setup", pin: string): boolean {
      if (!ws || ws.readyState !== WebSocket.OPEN) return false;
      dispatch({ type: "PIN_SUBMITTED" });
      send({ type: "pin_auth", mode, pin });
      return true;
    },

    sendVerifyPin(pin: string): boolean {
      if (!ws || ws.readyState !== WebSocket.OPEN) return false;
      send({ type: "pin_auth", mode: "existing", pin });
      return true;
    },

    sendChangePin(oldPin: string, newPin: string): boolean {
      if (!ws || ws.readyState !== WebSocket.OPEN) return false;
      send({ type: "pin_auth", mode: "change", old_pin: oldPin, new_pin: newPin });
      return true;
    },

    sendLock() {
      if (ws && ws.readyState === WebSocket.OPEN) {
        send({ type: "lock" });
      }
      lockedPromptId = activeRunId !== null || awaitingRunStart ? currentPromptId : null;
      activeRunId = null;
      activeQuestionId = null;
      awaitingRunStart = false;
      currentPromptId = null;
      clearDeferredPrompt();
      abandonActiveRequest("session locked");
      dispatch({ type: "SESSION_LOCKED" });
    },

    sendStop() {
      if (activeRunId) {
        send({ type: "stop", id: activeRunId });
        dispatch({ type: "STOP_REQUESTED" });
        return;
      }
      if (awaitingRunStart && currentPromptId) {
        stopWhenRunStarts = currentPromptId;
        send({ type: "stop", id: currentPromptId });
        logLine(`stop requested for prompt ${currentPromptId} before its run started`);
        dispatch({ type: "STOP_REQUESTED" });
      }
    },

    resetRun() {
      if (activeRunId) {
        abandonedRunIds.add(activeRunId);
        send({ type: "stop", id: activeRunId });
        logLine(`start over; stopped run ${activeRunId}`);
      } else if (awaitingRunStart && currentPromptId) {
        // Send stop immediately with the prompt id (backend matches queued/starting prompts),
        // and keep abandonedPromptIds so any late status is also stopped and ignored.
        abandonedPromptIds.add(currentPromptId);
        send({ type: "stop", id: currentPromptId });
        logLine(`start over; stopped prompt ${currentPromptId} before its run started`);
      }
      currentPromptId = null;
      clearDeferredPrompt();
      activeRunId = null;
      activeQuestionId = null;
      awaitingRunStart = false;
      abandonActiveRequest("start over");
      dispatch({ type: "RESET_RUN" });
    },

    answerQuestion(id: string, value: string, text?: string) {
      if (!activeQuestionId || id !== activeQuestionId) return;
      if (value === "__text__") {
        const trimmed = typeof text === "string" ? text.trim() : "";
        if (!trimmed || trimmed.length > 500) return;
        send({ type: "answer", id, value: "__text__", text: trimmed });
        activeQuestionId = null;
        dispatch({ type: "CLARIFICATION_ANSWERED", answer: trimmed });
      } else {
        send({ type: "answer", id, value });
        activeQuestionId = null;
        dispatch({ type: "QUESTION_CLEARED" });
      }
    },

    decideRequest(decision: "approved" | "denied") {
      if (resolvePromptDecision) {
        resolvePromptDecision(decision);
      }
    },
  };
}
