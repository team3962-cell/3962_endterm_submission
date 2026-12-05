export type BridgeConnectionState =
  | "disconnected"
  | "connecting"
  | "awaiting_wallet"
  | "connected";

export interface DiscoveredWallet {
  id: string;
  name: string;
}

export interface DocAttachment {
  id: string;
  label: string;
  localName: string;
  mime: string;
  sizeBytes: number;
  dataB64: string;
}

export type WireAttachment = { kind: "doc"; mime: string; data_b64: string; name?: string };

export type ReaderChoice = "local" | "cloud";

export interface ProviderOption {
  id: string;
  label: string;
  kind?: "local" | "remote";
  chain_id?: number | null;
  /** false: the node does not serve recent eth_getProof, so Helios cannot verify it. */
  helios?: boolean;
  /** false: the host doesn't work over Tor (skips Tor attempts, asks once per prompt). */
  tor?: boolean;
}

export interface ModelOption {
  id: string;
  label: string;
  kind: "local" | "cloud" | "oa";
  /** false: the host doesn't work over Tor (skips Tor attempts, asks once per prompt). */
  tor?: boolean;
}

export interface ExchangeOption {
  id: string;
  label: string;
  chain_id?: number | null;
}

export interface SearchOption {
  id: string;
  label: string;
  kind?: "duckduckgo" | "searxng" | "tavily" | string;
  available: boolean;
  reason?: string | null;
  hasKey?: boolean;
  keySource?: "saved" | "keystore" | "env" | "none" | string;
}

export type RunPhase =
  | "idle"
  | "submitting"
  | "tagging"
  | "planning"
  | "checking"
  | "running"
  | "done"
  | "error";

export type StepKind = "read" | "compute" | "condition" | "sign" | "tool";

export interface PlannedNode {
  id: string;
  type: string;
  call: string;
  parents: string[];
}

export interface NodeProgress {
  id: string;
  status: string;
  output?: string;
  source?: string;
  error?: string;
  receivedAt: number;
}

export interface DoneRow {
  id: string;
  tool: string;
  status: string;
  autoApproved: boolean;
  approval?: string;
  output?: string;
  source?: string;
  error?: string;
  friendlyError?: string;
  txHash?: string;
  /** A sent transaction or signature, read from the step's structured output. */
  tx?: TxResult;
  receivedAt: number;
}

export interface TxResult {
  state: "confirmed" | "reverted" | "pending" | "signed";
  hash?: string;
  from?: string;
  to?: string;
  block?: number;
  gasUsed?: number;
}

export interface DoneMessageAction {
  type: "open_settings";
  category: "help";
  label: string;
  /** Help section or answer to open (ids from helpContent.ts), if the answer linked one. */
  target?: string;
}

export interface DoneMessage {
  kind: "action" | "answer";
  step: string;
  text: string;
  source: "web" | "document" | string | null;
  untrusted: boolean;
  receivedAt: number;
  action?: DoneMessageAction;
}

export interface RunError {
  module: string;
  code: string;
  message: string;
  friendlyMessage?: string;
  hash?: string;
  /** The model on this computer timed out and a cloud model is set up: offer to switch the planner. */
  suggestCloud?: boolean;
}

export interface PasteRange {
  id: string;
  start: number;
  end: number;
}

export const PLAN_APPROVAL_TEXT = "Run this plan?";
export const PLAN_APPROVAL_RUN = "Run this plan";
export const PLAN_APPROVAL_CANCEL = "Don't run";

export interface QuestionState {
  id: string;
  text: string;
  options: string[];
  input?: "text";
  receivedAt: number;
}

export interface ClarificationTurn {
  question: string;
  answer: string;
}

export interface SummaryPayload {
  title: string;
  lines: string[];
  lineMath?: Record<string, string[]>;
  authorises?: string;
  sources: Record<string, string>;
  autoApproved: boolean;
}

export interface WalletPreviewField {
  field: string;
  rawValue: string;
  explanation?: string;
  isTxData?: boolean;
  byteLength?: number;
}

export interface PendingRequestState {
  id: string;
  kind: string;
  chainId: number | null;
  fallbackSummary: string;
  summary: SummaryPayload | null;
  extraDisplay: Array<[string, string]>;
  displayNames?: Record<string, string>;
  walletPreview: WalletPreviewField[];
  rawJson: string;
  autoApproved: boolean;
  phase: "awaiting_user" | "awaiting_wallet" | "awaiting_receipt" | "mined" | "rejected";
  receivedAt: number;
}

export interface PreviewCardState {
  id: string;
  step: number;
  kind: string;
  chainId: number | null;
  fallbackSummary: string;
  summary: SummaryPayload | null;
  extraDisplay: Array<[string, string]>;
  displayNames?: Record<string, string>;
  walletPreview: WalletPreviewField[];
  rawJson: string;
  receivedAt: number;
}

export interface AppState {
  connection: {
    port: string;
    bridgeStatus: BridgeConnectionState;
    statusMessage: string;
    cloudReaderAvailable: boolean;
    rpcOptions: ProviderOption[];
    rpcDefault: string | null;
    modelOptions: ModelOption[];
    modelDefault: string | null;
    cloudModelDefault: string | null;
    exchangeOptions: ExchangeOption[];
    exchangeDefault: string | null;
    searchOptions: SearchOption[];
    searchDefault: string | null;
    askBeforeEverySigning: boolean;
    cloudSetup: CloudSetupState | null;
    setupNotice: { ok: boolean; message: string; code?: string } | null;
    /** The app's answer to the last remembered-choices (defaults) message. */
    defaultsNotice: { ok: boolean; message: string } | null;
    pinConfigured: boolean | null;
    pinVerified: boolean;
    pinPending: boolean;
    pinResult: { seq: number; ok: boolean; message: string } | null;
  };
  wallet: {
    connectors: DiscoveredWallet[];
    activeConnectorId: string | null;
    walletName: string;
    address: string | null;
    accounts: string[];
    chainId: number | null;
    connectError: string | null;
  };
  composer: {
    text: string;
    pastes: PasteRange[];
    nextPasteNum: number;
    docs: DocAttachment[];
    reader: ReaderChoice;
    preview: boolean;
    askBeforeEvery: boolean;
    rpc: string | null;
    rpcVerify: boolean;
    model: string | null;
    cloudModel: string | null;
    exchange: string | null;
    search: string | null;
    error: string | null;
  };
  run: {
    active: boolean;
    runId: string | null;
    phase: RunPhase;
    lastActivePhase: RunPhase | null;
    manifest: string[];
    warnings: string[];
    plannerModel: string | null;
    complexity: number | null;
    /** A short line on what the current stage is waiting for (e.g. Helios syncing); null when none. */
    stageNote: string | null;
    plannedNodes: PlannedNode[];
    nodeStatuses: Record<string, NodeProgress>;
    graphEvents: NodeProgress[];
    planGate: QuestionState | null;
    doneRows: DoneRow[];
    doneMessages: DoneMessage[];
    error: RunError | null;
    egress: EgressSummary | null;
    stopRequested: boolean;
    requestText: string;
    clarificationRound: number | null;
    clarifications: ClarificationTurn[];
    preview: boolean;
    previewCards: PreviewCardState[];
    previewTotals: string[];
    runRecord?: Record<string, unknown> | null;
  };
  pending: {
    question: QuestionState | null;
    request: PendingRequestState | null;
  };
  notice: RunError | null;
  staleTxNotices: string[];
  logs: string[];
  /** Exact-match lowercase-address -> human display name map sent by Python DisplayNames. */
  displayNames: Record<string, string>;
}

export interface OaTicketInfo {
  /** Unspent tickets in the local tickets file. */
  active: number;
  /** Tickets spent within the last window (one key lease, 20 minutes). */
  spentRecent: number;
  spentTotal: number;
  windowSeconds: number;
  /** Unix seconds when the live key lease ends; absent when no key is live. */
  keyExpiresAt?: number;
  /** Tickets one key lease cost for this model. */
  keyCost?: number;
}

export interface CloudSetupModel {
  id: string;
  label: string;
  kind: "local" | "cloud" | "oa";
  baseUrl: string;
  model: string;
  timeoutSeconds: number;
  keySet: boolean;
  /** OA chat only: number of active unspent tickets in the local tickets file, if known. */
  activeTickets?: number | null;
  /** OA chat only: ticket counts and the current key lease (a key bought with tickets lasts ~20 min). */
  tickets?: OaTicketInfo;
  /** Normal API only: the reasoning_effort sent with each call (null = the provider's default). */
  reasoningEffort?: string | null;
  /** reasoning_effort values this model accepts ([] = none). */
  efforts?: string[];
  /** false: the host doesn't work over Tor. */
  tor?: boolean;
}

/** One model a provider offers now, from its own models endpoint (see app/model_catalog.py). */
export interface ListedModel {
  id: string;
  label: string | null;
  created: number | null;
  /** OA chat only: the OpenRouter vendor prefix (google, anthropic, openai, x-ai, ...). */
  vendor?: string;
  /** Normal API without a key: from the provider's docs ("docs"); with a key the live list has no source. */
  source?: string;
  /** Docs list only: chat, image, embedding, ... */
  category?: string;
  /** Docs list only: stable, preview, legacy, deprecated, or "" (the page gives none). */
  status?: string;
  /** Normal API: reasoning_effort values this model accepts ([] = none). */
  efforts?: string[];
  tickets?: number;
}

export interface ModelListResult {
  ok: boolean;
  models: ListedModel[];
  message: string;
}

/** A local (llama.cpp) model option and the sampling the app sends with each call. */
export interface LocalSetupModel {
  id: string;
  label: string;
  baseUrl: string;
  model: string;
  /** null = the default (0). */
  temperature: number | null;
  effectiveTemperature: number | null;
  topP: number | null;
  maxTokens: number | null;
  repeatPenalty: number | null;
  /** Context size llama-server was started with (-c), read from its /props; null if unknown. */
  nCtx: number | null;
}

export interface LocalModelSetupPayload {
  id: string;
  baseUrl: string;
  temperature: number | null;
  topP: number | null;
  maxTokens: number | null;
  repeatPenalty: number | null;
}

export interface ChainTokenInfo {
  symbol: string;
  address: string | null;
  decimals: number;
  name: string;
  builtin: boolean;
}

export interface LookedUpToken {
  chainId: number;
  address: string;
  symbol: string;
  name: string;
  decimals: number;
}

export interface TokenLookupResult {
  ok: boolean;
  token?: LookedUpToken;
  code?: string;
  message: string;
}

export interface AddTokenSetupPayload {
  chainId: number;
  address: string;
  symbol: string;
  decimals: number;
}

export interface RemoveTokenSetupPayload {
  chainId: number;
  address: string;
}

export interface ToolSetupItem {
  name: string;
  kind: string;
  description: string;
  enabled: boolean;
}

export interface CloudSetupState {
  cloudThreshold: number;
  cloudPlannerAsk: boolean;
  /** "local": local model, cloud only at the complexity threshold. "cloud": always the cloud model. */
  plannerMode?: "local" | "cloud";
  /** Where sent transactions are watched until mined: the wallet's provider or the public RPC. */
  receiptSource?: "wallet" | "public";
  network?: { mode: "tor" | "direct"; ownIpFallback: "ask" | "never"; socks: string; torOk?: boolean; torDetail?: string };
  /** Whether the Helios binary can run on this computer (checked by the app at start-up). */
  helios?: { ok: boolean; detail: string };
  /** Remembered composer switches from the settings file (page_defaults). */
  pageDefaults?: { rpcVerify?: boolean; preview?: boolean; reader?: "local" | "cloud"; wallet?: string };
  allowRemoteExtractor: boolean;
  askBeforeEverySigning: boolean;
  models: CloudSetupModel[];
  localModels?: LocalSetupModel[];
  /** How long permits and Permit2 allowances the app builds stay valid (policy.permit_expiry_seconds). */
  permitExpirySeconds?: number;
  /** Permit2 expiry: "default" uses permitExpirySeconds; "ask" asks for a date and time on each Permit2 request. */
  permitExpiryMode?: "default" | "ask";
  /** Upper limit for permitExpirySeconds (policy.max_permit_deadline_seconds). */
  maxPermitDeadlineSeconds?: number;
  policyCaps?: Record<string, { perRequest: string; perRecipient: string }>;
  autoApproveLimit?: Record<string, string>;
  addressBook?: Record<string, string>;
  /** Per-network address books by chain id ("31337", "11155111"); other networks use addressBook. */
  addressBooks?: Record<string, Record<string, string>>;
  /** Settings -> Blocklist: 0x addresses; a signing step (send, approve, permit, swap) that would pay or give permission to one is stopped; reading about one is allowed. */
  blocklist?: string[];
  /** Known tokens per chain id ("1", "31337", "11155111"): built-in + user-added. */
  tokens?: Record<string, ChainTokenInfo[]>;
  /** Planner tools and whether each is enabled (Settings -> Tools). */
  tools?: ToolSetupItem[];
}

export type EgressKind =
  | "cloud_model"
  | "search"
  | "web_page"
  | "rpc"
  | "consensus_rpc"
  | "oa_station"
  | "dns"
  | "wallet_rpc"
  | "wallet_broadcast";

export interface EgressRecord {
  kind: EgressKind | string;
  host: string;
  purpose: string;
  sent: string;
  label?: string;
  truncated?: boolean;
  original_length?: number;
  unencrypted?: boolean;
  unlinkable?: boolean;
  provider?: string;
  source?: "access_layer" | "wallet" | string;
  disclosed?: string;
  route?: "tor" | "own_ip";
}

export interface EgressSigningStep {
  id: string;
  tool: string;
  approval: string;
}

export interface EgressSummary {
  records: EgressRecord[];
  local_model_calls: number;
  rpc_label?: string;
  rpc_verified?: boolean;
  model_label?: string;
  cloud_model_label?: string;
  exchange_label?: string;
  search_label?: string;
  signing_steps?: EgressSigningStep[];
  run_record?: Record<string, unknown>;
}

export type AppAction =
  | { type: "INIT_CONNECTION"; port: string; statusMessage: string }
  | { type: "SET_BRIDGE_STATUS"; status: BridgeConnectionState; message: string }
  | { type: "SESSION_LOCKED" }
  | { type: "SET_CLOUD_READER_AVAILABLE"; available: boolean }
  | { type: "SET_ASK_BEFORE_EVERY_SIGNING"; value: boolean }
  | { type: "SET_CLOUD_SETUP"; setup: CloudSetupState }
  | { type: "SETUP_RESULT"; ok: boolean; message: string; code?: string }
  | { type: "DEFAULTS_RESULT"; ok: boolean; message: string }
  | { type: "SET_PIN_CONFIGURED"; configured: boolean }
  | { type: "PIN_SUBMITTED" }
  | { type: "PIN_RESULT"; ok: boolean; message: string; configured?: boolean }
  | {
      type: "SET_PROVIDER_OPTIONS";
      rpcOptions?: ProviderOption[];
      rpcDefault?: string | null;
      modelOptions?: ModelOption[];
      modelDefault?: string | null;
      cloudModelDefault?: string | null;
      exchangeOptions?: ExchangeOption[];
      exchangeDefault?: string | null;
      searchOptions?: SearchOption[];
      searchDefault?: string | null;
    }
  | { type: "SET_CONNECTORS"; connectors: DiscoveredWallet[] }
  | {
      type: "SET_WALLET";
      address: string | null;
      accounts?: string[];
      chainId: number | null;
      walletName?: string;
      activeConnectorId?: string | null;
    }
  | { type: "SET_WALLET_ERROR"; error: string | null }
  | { type: "SET_COMPOSER_TEXT"; text: string }
  | { type: "ACCEPT_PASTE"; text: string; start: number; end: number }
  | { type: "REMOVE_PASTE"; id: string }
  | { type: "SET_COMPOSER_READER"; reader: ReaderChoice }
  | { type: "SET_COMPOSER_PREVIEW"; preview: boolean }
  | { type: "SET_COMPOSER_ASK_BEFORE_EVERY"; askBeforeEvery: boolean }
  | { type: "SET_COMPOSER_RPC"; rpc: string }
  | { type: "SET_COMPOSER_RPC_VERIFY"; rpcVerify: boolean }
  | { type: "SET_COMPOSER_MODEL"; model: string }
  | { type: "SET_COMPOSER_CLOUD_MODEL"; cloudModel: string }
  | { type: "SET_COMPOSER_EXCHANGE"; exchange: string }
  | { type: "SET_COMPOSER_SEARCH"; search: string }
  | { type: "ADD_DOC"; doc: Omit<DocAttachment, "id" | "label"> }
  | { type: "REMOVE_DOC"; id: string }
  | { type: "SET_COMPOSER_ERROR"; error: string | null }
  | { type: "RUN_SUBMITTED"; requestText?: string }
  | { type: "STOP_REQUESTED" }
  | {
      type: "STATUS_RECEIVED";
      runId: string;
      phase: RunPhase;
      note?: string;
      manifest?: string[];
      warnings?: string[];
      plannerModel?: string;
      complexity?: number;
      plannedNodes?: PlannedNode[];
      nodeProgress?: NodeProgress;
      doneRows?: DoneRow[];
      doneMessages?: DoneMessage[];
      error?: RunError;
      egress?: EgressSummary;
      clarificationRound?: number;
      preview?: boolean;
      runRecord?: Record<string, unknown>;
      displayNames?: Record<string, string>;
    }
  | { type: "RUN_RECORD_RECEIVED"; runId: string; runRecord: Record<string, unknown> }
  | { type: "QUESTION_RECEIVED"; question: QuestionState }
  | { type: "PLAN_GATE"; question: QuestionState }
  | { type: "QUESTION_CLEARED" }
  | { type: "CLARIFICATION_ANSWERED"; answer: string }
  | { type: "PREVIEW_CARD_RECEIVED"; card: PreviewCardState }
  | { type: "PREVIEW_TOTALS_RECEIVED"; lines: string[] }
  | { type: "REQUEST_RECEIVED"; request: PendingRequestState }
  | { type: "REQUEST_HANDED_TO_WALLET" }
  | { type: "REQUEST_WALLET_SETTLED" }
  | { type: "REQUEST_MINED" }
  | { type: "REQUEST_REJECTED" }
  | { type: "REQUEST_CLEARED" }
  | { type: "NOTICE_RECEIVED"; notice: RunError; endSubmitting?: boolean }
  | { type: "DISMISS_NOTICE" }
  | { type: "CLEAR_RUN_WARNINGS" }
  | { type: "STALE_TX_NOTICE"; hash: string }
  | { type: "DISMISS_STALE_TX_NOTICE"; hash: string }
  | { type: "RESET_RUN" }
  | { type: "LOG"; entry: string };
