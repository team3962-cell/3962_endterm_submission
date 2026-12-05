import type { TxResult,
  AppAction,
  AppState,
  DocAttachment,
  DoneMessage,
  DoneRow,
  EgressRecord,
  EgressSummary,
  ExchangeOption,
  NodeProgress,
  PasteRange,
  PendingRequestState,
  PlannedNode,
  ProviderOption,
  RunPhase,
  SearchOption,
  StepKind,
  WalletPreviewField,
  WireAttachment,
} from "./types";

export const EXPECTED_CHAIN_ID = 31337;
// Chains the app has RPC options and contract tables for: local Anvil, Sepolia and Ethereum mainnet.
export const SUPPORTED_CHAIN_IDS: readonly number[] = [31337, 11155111, 1];

export function isSupportedChain(chainId: number | null): boolean {
  return chainId !== null && SUPPORTED_CHAIN_IDS.includes(chainId);
}
export const MAX_PROMPT_CHARS = 4000;
export const PROMPT_CHAR_WARN_THRESHOLD = 3500;
export const MAX_ATTACHMENTS = 2;
export const MAX_DOC_BYTES = 15 * 1024 * 1024; // scans and phone photos are often 2-12 MB
const MAX_LOG_LINES = 200;

const READ_TOOLS = new Set([
  "ask_user",
  "allowance",
  "get_permit2_allowance",
  "get_permit2_expiry_time",
  "list_approvals",
  "get_bal",
  "get_exchange_Rate",
  "get_exchange_rate",
  "check_registry",
  "doc_search",
  "product_info",
  "websearch",
]);

const COMPUTE_TOOLS = new Set(["math"]);

const SIGN_TOOLS = new Set([
  "send",
  "swap",
  "swap_and_send",
  "approve",
  "permit",
  "transferfrom",
  "revoke_allowance",
  "approve_permit2",
  "sign_permit2_permit",
  "set_permit2_allowance",
  "permit2_transferfrom",
]);

let nextDocInternalId = 1;

export function createInitialState(): AppState {
  return {
    connection: {
      port: "8765",
      bridgeStatus: "disconnected",
      statusMessage: "Starting...",
      cloudReaderAvailable: false,
      rpcOptions: [],
      rpcDefault: null,
      modelOptions: [],
      modelDefault: null,
      cloudModelDefault: null,
      exchangeOptions: [],
      exchangeDefault: null,
      searchOptions: [],
      searchDefault: null,
      askBeforeEverySigning: false,
      cloudSetup: null,
      setupNotice: null,
      defaultsNotice: null,
      pinConfigured: null,
      pinVerified: false,
      pinPending: false,
      pinResult: null,
    },
    wallet: {
      connectors: [],
      activeConnectorId: null,
      walletName: "",
      address: null,
      accounts: [],
      chainId: null,
      connectError: null,
    },
    composer: {
      text: "",
      pastes: [],
      nextPasteNum: 1,
      docs: [],
      reader: "local",
      preview: false,
      askBeforeEvery: false,
      rpc: null,
      rpcVerify: true,
      model: null,
      cloudModel: null,
      exchange: null,
      search: null,
      error: null,
    },
    run: emptyRunState(),
    pending: {
      question: null,
      request: null,
    },
    notice: null,
    staleTxNotices: [],
    logs: [],
    displayNames: {},
  };
}

function emptyRunState(): AppState["run"] {
  return {
    active: false,
    runId: null,
    phase: "idle",
    lastActivePhase: null,
    manifest: [],
    warnings: [],
    plannerModel: null,
    complexity: null,
    stageNote: null,
    plannedNodes: [],
    nodeStatuses: {},
    graphEvents: [],
    planGate: null,
    doneRows: [],
    doneMessages: [],
    error: null,
    egress: null,
    stopRequested: false,
    requestText: "",
    clarificationRound: null,
    clarifications: [],
    preview: false,
    previewCards: [],
    previewTotals: [],
    runRecord: null,
  };
}

function isRequestActiveInWallet(req: PendingRequestState | null): boolean {
  return req !== null && (req.phase === "awaiting_wallet" || req.phase === "awaiting_receipt");
}

export function chainDisplayName(chainId: number): string {
  if (chainId === 31337) return "Anvil";
  if (chainId === 11155111) return "Sepolia";
  if (chainId === 1) return "Mainnet";
  if (chainId === 17000) return "Holesky";
  return `Chain ${chainId}`;
}

export function isRpcOptionAvailable(
  opt: ProviderOption,
  walletChainId: number | null
): boolean {
  if (walletChainId === null || opt.chain_id == null) {
    return true;
  }
  return opt.chain_id === walletChainId;
}

export function isExchangeOptionAvailable(
  opt: ExchangeOption,
  walletChainId: number | null
): boolean {
  if (walletChainId === null || opt.chain_id == null) {
    return true;
  }
  if (opt.chain_id === 1 && walletChainId === 31337) {
    return true;
  }
  return opt.chain_id === walletChainId;
}

export function isSearchOptionAvailable(opt: SearchOption): boolean {
  return opt.available !== false;
}

export function pickAvailableRpcId(
  rpcOptions: ProviderOption[],
  preferredId: string | null,
  fallbackDefault: string | null,
  walletChainId: number | null
): string | null {
  const available = rpcOptions.filter((o) => isRpcOptionAvailable(o, walletChainId));
  const pool = available.length > 0 ? available : rpcOptions;
  const poolIds = new Set(pool.map((o) => o.id));
  if (preferredId && poolIds.has(preferredId)) {
    return preferredId;
  }
  if (fallbackDefault && poolIds.has(fallbackDefault)) {
    return fallbackDefault;
  }
  return pool[0]?.id ?? null;
}

function pickAvailableExchangeId(
  exchangeOptions: ExchangeOption[],
  preferredId: string | null,
  fallbackDefault: string | null,
  walletChainId: number | null
): string | null {
  const available = exchangeOptions.filter((o) => isExchangeOptionAvailable(o, walletChainId));
  const pool = available.length > 0 ? available : exchangeOptions;
  const poolIds = new Set(pool.map((o) => o.id));
  if (preferredId && poolIds.has(preferredId)) {
    return preferredId;
  }
  if (fallbackDefault && poolIds.has(fallbackDefault)) {
    return fallbackDefault;
  }
  return pool[0]?.id ?? null;
}

function pickAvailableSearchId(
  searchOptions: SearchOption[],
  preferredId: string | null,
  fallbackDefault: string | null
): string | null {
  if (
    preferredId &&
    searchOptions.some(
      (o) => o.id === preferredId && (isSearchOptionAvailable(o) || o.kind === "tavily")
    )
  ) {
    return preferredId;
  }
  const available = searchOptions.filter(isSearchOptionAvailable);
  const pool = available.length > 0 ? available : searchOptions;
  const poolIds = new Set(pool.map((o) => o.id));
  if (preferredId && poolIds.has(preferredId)) {
    return preferredId;
  }
  if (fallbackDefault && poolIds.has(fallbackDefault)) {
    return fallbackDefault;
  }
  return pool[0]?.id ?? null;
}

export function isPlainRecord(val: unknown): val is Record<string, unknown> {
  return Boolean(val && typeof val === "object" && !Array.isArray(val));
}

export function reducer(state: AppState, action: AppAction): AppState {
  switch (action.type) {
    case "INIT_CONNECTION":
      return {
        ...state,
        connection: {
          ...state.connection,
          port: action.port,
          bridgeStatus: "disconnected",
          statusMessage: action.statusMessage,
          cloudReaderAvailable: false,
          pinVerified: false,
        },
      };

    case "SET_BRIDGE_STATUS": {
      const disconnected = action.status === "disconnected";
      return {
        ...state,
        connection: {
          ...state.connection,
          bridgeStatus: action.status,
          statusMessage: action.message,
          cloudReaderAvailable: disconnected ? false : state.connection.cloudReaderAvailable,
          cloudSetup: disconnected ? null : state.connection.cloudSetup,
          pinVerified: disconnected ? false : state.connection.pinVerified,
          pinPending: disconnected ? false : state.connection.pinPending,
        },
        composer: disconnected
          ? { ...state.composer, reader: "local" }
          : state.composer,
        run: disconnected
          ? { ...state.run, active: false, runId: null, stopRequested: false }
          : state.run,
        pending: disconnected
          ? { question: null, request: null }
          : state.pending,
        notice:
          disconnected && state.notice?.code === "pin_required"
            ? null
            : state.notice,
      };
    }

    case "SESSION_LOCKED":
      return {
        ...state,
        connection: {
          ...state.connection,
          pinVerified: false,
          pinPending: false,
          cloudSetup: null,
          cloudReaderAvailable: false,
        },
        composer: { ...state.composer, reader: "local" },
        run: { ...state.run, active: false, runId: null, stopRequested: false },
        pending: { question: null, request: null },
        notice: state.notice?.code === "pin_required" ? null : state.notice,
      };

    case "SET_CLOUD_READER_AVAILABLE":
      return {
        ...state,
        connection: {
          ...state.connection,
          cloudReaderAvailable: action.available,
        },
        composer: action.available
          ? state.composer
          : { ...state.composer, reader: "local" },
      };

    case "SET_ASK_BEFORE_EVERY_SIGNING":
      return {
        ...state,
        connection: {
          ...state.connection,
          askBeforeEverySigning: action.value,
        },
        composer: {
          ...state.composer,
          askBeforeEvery: action.value,
        },
      };

    case "SET_CLOUD_SETUP": {
      const shouldSyncAskBeforeEvery =
        state.connection.cloudSetup === null ||
        action.setup.askBeforeEverySigning !== state.connection.askBeforeEverySigning;
      return {
        ...state,
        connection: {
          ...state.connection,
          cloudSetup: action.setup,
          askBeforeEverySigning: action.setup.askBeforeEverySigning,
        },
        composer: shouldSyncAskBeforeEvery
          ? {
              ...state.composer,
              askBeforeEvery: action.setup.askBeforeEverySigning,
            }
          : state.composer,
      };
    }

    case "DEFAULTS_RESULT":
      return {
        ...state,
        connection: { ...state.connection, defaultsNotice: { ok: action.ok, message: action.message } },
      };

    case "SETUP_RESULT":
      return {
        ...state,
        connection: {
          ...state.connection,
          setupNotice: {
            ok: action.ok,
            message: action.message,
            ...(action.code ? { code: action.code } : {}),
          },
        },
      };

    case "SET_PIN_CONFIGURED":
      return {
        ...state,
        connection: {
          ...state.connection,
          pinConfigured: action.configured,
        },
      };

    case "PIN_SUBMITTED":
      return {
        ...state,
        connection: {
          ...state.connection,
          pinPending: true,
        },
      };

    case "PIN_RESULT":
      return {
        ...state,
        connection: {
          ...state.connection,
          pinPending: false,
          pinVerified: action.ok ? true : state.connection.pinVerified,
          pinConfigured:
            action.configured !== undefined ? action.configured : state.connection.pinConfigured,
          pinResult: {
            seq: (state.connection.pinResult?.seq ?? 0) + 1,
            ok: action.ok,
            message: action.message,
          },
        },
        notice: action.ok && state.notice?.code === "pin_required" ? null : state.notice,
      };

    case "SET_PROVIDER_OPTIONS": {
      const rpcOptions = action.rpcOptions ?? state.connection.rpcOptions;
      const rpcDefault =
        action.rpcDefault !== undefined ? action.rpcDefault : state.connection.rpcDefault;
      const modelOptions = action.modelOptions ?? state.connection.modelOptions;
      const modelDefault =
        action.modelDefault !== undefined ? action.modelDefault : state.connection.modelDefault;
      const cloudModelDefault =
        action.cloudModelDefault !== undefined
          ? action.cloudModelDefault
          : state.connection.cloudModelDefault;
      const exchangeOptions = action.exchangeOptions ?? state.connection.exchangeOptions;
      const exchangeDefault =
        action.exchangeDefault !== undefined
          ? action.exchangeDefault
          : state.connection.exchangeDefault;
      const searchOptions = action.searchOptions ?? state.connection.searchOptions;
      const searchDefault =
        action.searchDefault !== undefined
          ? action.searchDefault
          : state.connection.searchDefault;

      const localIds = new Set(modelOptions.filter((o) => o.kind === "local").map((o) => o.id));
      const cloudIds = new Set(modelOptions.filter((o) => o.kind === "cloud" || o.kind === "oa").map((o) => o.id));

      const nextRpc =
        rpcOptions.length > 0
          ? pickAvailableRpcId(
              rpcOptions,
              state.composer.rpc,
              rpcDefault,
              state.wallet.chainId
            )
          : state.composer.rpc;
      const nextModel =
        modelOptions.length > 0
          ? state.composer.model && localIds.has(state.composer.model)
            ? state.composer.model
            : modelDefault ?? modelOptions.find((o) => o.kind === "local")?.id ?? null
          : state.composer.model;
      const nextCloudModel =
        modelOptions.length > 0
          ? state.composer.cloudModel && cloudIds.has(state.composer.cloudModel)
            ? state.composer.cloudModel
            : cloudModelDefault ??
              modelOptions.find((o) => o.kind === "cloud" || o.kind === "oa")?.id ??
              null
          : state.composer.cloudModel;
      const nextExchange =
        exchangeOptions.length > 0
          ? pickAvailableExchangeId(
              exchangeOptions,
              state.composer.exchange,
              exchangeDefault,
              state.wallet.chainId
            )
          : state.composer.exchange;
      // A default search that needs an API key (Tavily) falls back to another engine until it has one. When the
      // key arrives (Settings -> Web Search), the default becomes available: switch to it.
      const defaultWasUnavailable =
        searchDefault !== null &&
        state.connection.searchOptions.some((o) => o.id === searchDefault && !isSearchOptionAvailable(o));
      const defaultNowAvailable =
        searchDefault !== null && searchOptions.some((o) => o.id === searchDefault && isSearchOptionAvailable(o));
      const nextSearch =
        defaultWasUnavailable && defaultNowAvailable
          ? searchDefault
          : pickAvailableSearchId(searchOptions, state.composer.search, searchDefault);

      return {
        ...state,
        connection: {
          ...state.connection,
          rpcOptions,
          rpcDefault,
          modelOptions,
          modelDefault,
          cloudModelDefault,
          exchangeOptions,
          exchangeDefault,
          searchOptions,
          searchDefault,
        },
        composer: {
          ...state.composer,
          rpc: nextRpc,
          model: nextModel,
          cloudModel: nextCloudModel,
          exchange: nextExchange,
          search: nextSearch,
        },
      };
    }

    case "SET_CONNECTORS":
      return {
        ...state,
        wallet: {
          ...state.wallet,
          connectors: action.connectors,
        },
      };

    case "SET_WALLET": {
      const nextRpc =
        state.connection.rpcOptions.length > 0
          ? pickAvailableRpcId(
              state.connection.rpcOptions,
              state.composer.rpc,
              state.connection.rpcDefault,
              action.chainId
            )
          : state.composer.rpc;
      const nextExchange =
        state.connection.exchangeOptions.length > 0
          ? pickAvailableExchangeId(
              state.connection.exchangeOptions,
              state.composer.exchange,
              state.connection.exchangeDefault,
              action.chainId
            )
          : state.composer.exchange;
      return {
        ...state,
        wallet: {
          ...state.wallet,
          address: action.address,
          accounts:
            action.accounts !== undefined
              ? action.accounts
              : action.address === null
                ? []
                : state.wallet.accounts,
          chainId: action.chainId,
          walletName: action.walletName !== undefined ? action.walletName : state.wallet.walletName,
          activeConnectorId:
            action.activeConnectorId !== undefined
              ? action.activeConnectorId
              : action.address === null
                ? null
                : state.wallet.activeConnectorId,
          connectError: null,
        },
        composer:
          nextRpc !== state.composer.rpc || nextExchange !== state.composer.exchange
            ? { ...state.composer, rpc: nextRpc, exchange: nextExchange }
            : state.composer,
      };
    }

    case "SET_WALLET_ERROR":
      return {
        ...state,
        wallet: {
          ...state.wallet,
          connectError: action.error,
        },
      };

    case "SET_COMPOSER_TEXT": {
      const edited = applyComposerTextEdit(
        state.composer.text,
        action.text,
        state.composer.pastes
      );
      return {
        ...state,
        composer: {
          ...state.composer,
          text: edited.text,
          pastes: edited.pastes,
          error: null,
        },
      };
    }

    case "ACCEPT_PASTE": {
      const id = String(state.composer.nextPasteNum);
      const inserted = insertPasteRange(
        state.composer.text,
        state.composer.pastes,
        id,
        action.text,
        action.start,
        action.end
      );
      return {
        ...state,
        composer: {
          ...state.composer,
          text: inserted.text,
          pastes: inserted.pastes,
          nextPasteNum: state.composer.nextPasteNum + 1,
          error: null,
        },
      };
    }

    case "REMOVE_PASTE": {
      const removed = removePasteRange(
        state.composer.text,
        state.composer.pastes,
        action.id
      );
      return {
        ...state,
        composer: {
          ...state.composer,
          text: removed.text,
          pastes: removed.pastes,
          error: null,
        },
      };
    }

    case "SET_COMPOSER_READER":
      return {
        ...state,
        composer: {
          ...state.composer,
          reader: state.connection.cloudReaderAvailable && action.reader === "cloud" ? "cloud" : "local",
          error: null,
        },
      };

    case "SET_COMPOSER_PREVIEW":
      return {
        ...state,
        composer: {
          ...state.composer,
          preview: action.preview,
        },
      };

    case "SET_COMPOSER_ASK_BEFORE_EVERY":
      return {
        ...state,
        composer: {
          ...state.composer,
          askBeforeEvery: action.askBeforeEvery,
        },
      };

    case "SET_COMPOSER_RPC":
      return {
        ...state,
        composer: {
          ...state.composer,
          rpc: action.rpc,
        },
      };

    case "SET_COMPOSER_RPC_VERIFY":
      return {
        ...state,
        composer: {
          ...state.composer,
          rpcVerify: action.rpcVerify,
        },
      };

    case "SET_COMPOSER_MODEL":
      return {
        ...state,
        composer: {
          ...state.composer,
          model: action.model,
        },
      };

    case "SET_COMPOSER_CLOUD_MODEL":
      return {
        ...state,
        composer: {
          ...state.composer,
          cloudModel: action.cloudModel,
        },
      };

    case "SET_COMPOSER_EXCHANGE":
      return {
        ...state,
        composer: {
          ...state.composer,
          exchange: action.exchange,
        },
      };

    case "SET_COMPOSER_SEARCH":
      return {
        ...state,
        composer: {
          ...state.composer,
          search: action.search,
        },
      };

    case "ADD_DOC": {
      if (state.composer.docs.length >= MAX_ATTACHMENTS) {
        return {
          ...state,
          composer: {
            ...state.composer,
            error: `At most ${MAX_ATTACHMENTS} attached files are allowed.`,
          },
        };
      }
      const newDoc: DocAttachment = {
        ...action.doc,
        id: `doc-${nextDocInternalId++}`,
        label: "",
      };
      const docs = [...state.composer.docs, newDoc].map((d, idx) => ({
        ...d,
        label: `Document ${idx + 1}`,
      }));
      return {
        ...state,
        composer: {
          ...state.composer,
          docs,
          error: null,
        },
      };
    }

    case "REMOVE_DOC":
      return {
        ...state,
        composer: {
          ...state.composer,
          docs: state.composer.docs
            .filter((d) => d.id !== action.id)
            .map((d, idx) => ({
              ...d,
              label: `Document ${idx + 1}`,
            })),
          error: null,
        },
      };

    case "SET_COMPOSER_ERROR":
      return {
        ...state,
        composer: {
          ...state.composer,
          error: action.error,
        },
      };

    case "RUN_SUBMITTED":
      return {
        ...state,
        composer: {
          ...state.composer,
          text: "",
          pastes: [],
          error: null,
        },
        run: {
          ...emptyRunState(),
          active: true,
          phase: "submitting",
          lastActivePhase: "submitting",
          requestText:
            action.requestText ?? (state.composer.text.trim() || state.run.requestText),
          preview: state.composer.preview,
        },
        pending: {
          question: null,
          request: null,
        },
        notice: null,
      };

    case "STOP_REQUESTED":
      return {
        ...state,
        run: {
          ...state.run,
          stopRequested: true,
        },
      };

    case "STATUS_RECEIVED": {
      const terminal = action.phase === "done" || action.phase === "error";
      const nextNodeStatuses = action.nodeProgress
        ? {
            ...state.run.nodeStatuses,
            [action.nodeProgress.id]: action.nodeProgress,
          }
        : { ...state.run.nodeStatuses };
      let nextGraphEvents =
        action.plannedNodes !== undefined
          ? []
          : action.nodeProgress
            ? [...state.run.graphEvents, action.nodeProgress]
            : state.run.graphEvents;
      if (Array.isArray(action.doneRows) && action.doneRows.length > 0) {
        const backfilled: NodeProgress[] = [];
        for (const row of action.doneRows) {
          const existing = nextNodeStatuses[row.id];
          if (!existing || existing.status !== row.status) {
            const entry: NodeProgress = {
              id: row.id,
              status: row.status,
              ...(row.output !== undefined
                ? { output: row.output }
                : existing?.output !== undefined
                  ? { output: existing.output }
                  : {}),
              ...(row.source !== undefined
                ? { source: row.source }
                : existing?.source !== undefined
                  ? { source: existing.source }
                  : {}),
              ...(row.error !== undefined
                ? { error: row.error }
                : existing?.error !== undefined
                  ? { error: existing.error }
                  : {}),
              receivedAt: row.receivedAt || existing?.receivedAt || Date.now(),
            };
            nextNodeStatuses[row.id] = entry;
            backfilled.push(entry);
          }
        }
        if (backfilled.length > 0) {
          nextGraphEvents = [...nextGraphEvents, ...backfilled];
        }
      }
      const trackLastPhase: RunPhase | null =
        action.phase !== "error" && action.phase !== "done"
          ? action.phase
          : state.run.lastActivePhase;
      const nextWarnings =
        action.warnings && action.warnings.length > 0
          ? Array.from(new Set([...state.run.warnings, ...action.warnings]))
          : state.run.warnings;

      return {
        ...state,
        displayNames:
          action.displayNames && Object.keys(action.displayNames).length > 0
            ? { ...state.displayNames, ...action.displayNames }
            : state.displayNames,
        composer:
          action.phase === "done"
            ? {
                ...state.composer,
                docs: [],
              }
            : state.composer,
        run: {
          active: !terminal,
          runId: terminal ? null : action.runId || state.run.runId,
          phase: action.phase,
          lastActivePhase: trackLastPhase,
          manifest: action.manifest !== undefined ? action.manifest : state.run.manifest,
          warnings: nextWarnings,
          plannerModel:
            action.plannerModel !== undefined ? action.plannerModel : state.run.plannerModel,
          complexity:
            action.complexity !== undefined ? action.complexity : state.run.complexity,
          // A note belongs to the status that sent it; the next status clears it.
          stageNote: terminal ? null : action.note ?? null,
          plannedNodes:
            action.plannedNodes !== undefined ? action.plannedNodes : state.run.plannedNodes,
          nodeStatuses: nextNodeStatuses,
          graphEvents: nextGraphEvents,
          planGate: terminal || action.plannedNodes !== undefined ? null : state.run.planGate,
          doneRows: action.doneRows !== undefined ? action.doneRows : state.run.doneRows,
          doneMessages:
            action.doneMessages !== undefined ? action.doneMessages : state.run.doneMessages,
          error: action.error !== undefined ? action.error : state.run.error,
          egress: action.egress !== undefined ? action.egress : state.run.egress,
          stopRequested: terminal ? false : state.run.stopRequested,
          requestText: state.run.requestText,
          clarificationRound:
            action.clarificationRound !== undefined
              ? action.clarificationRound
              : state.run.clarificationRound,
          clarifications: state.run.clarifications,
          preview: action.preview === true ? true : state.run.preview,
          previewCards: state.run.previewCards,
          previewTotals: state.run.previewTotals,
          runRecord: action.runRecord !== undefined ? action.runRecord : state.run.runRecord,
        },
        pending: terminal
          ? {
              question: null,
              request: null,
            }
          : state.pending,
      };
    }

    case "RUN_RECORD_RECEIVED":
      return {
        ...state,
        run: {
          ...state.run,
          runRecord: action.runRecord,
        },
      };

    case "QUESTION_RECEIVED":
      return {
        ...state,
        pending: {
          ...state.pending,
          question: action.question,
        },
      };

    case "PLAN_GATE":
      return {
        ...state,
        run: {
          ...state.run,
          planGate: action.question,
        },
      };

    case "QUESTION_CLEARED":
      return {
        ...state,
        run: {
          ...state.run,
          planGate: null,
        },
        pending: {
          ...state.pending,
          question: null,
        },
      };

    case "CLARIFICATION_ANSWERED": {
      const qText = state.pending.question?.text ?? "";
      return {
        ...state,
        run: {
          ...state.run,
          clarifications: qText
            ? [...state.run.clarifications, { question: qText, answer: action.answer }]
            : state.run.clarifications,
        },
        pending: {
          ...state.pending,
          question: null,
        },
      };
    }

    case "PREVIEW_CARD_RECEIVED": {
      const nextCards = [...state.run.previewCards, action.card].sort((a, b) => a.step - b.step);
      return {
        ...state,
        run: {
          ...state.run,
          preview: true,
          previewCards: nextCards,
        },
      };
    }

    case "PREVIEW_TOTALS_RECEIVED":
      return {
        ...state,
        run: {
          ...state.run,
          preview: true,
          previewTotals: action.lines,
        },
      };

    case "REQUEST_RECEIVED":
      return {
        ...state,
        displayNames:
          action.request.displayNames && Object.keys(action.request.displayNames).length > 0
            ? { ...state.displayNames, ...action.request.displayNames }
            : state.displayNames,
        pending: {
          ...state.pending,
          request: action.request,
        },
      };

    case "REQUEST_HANDED_TO_WALLET":
      return {
        ...state,
        pending: {
          ...state.pending,
          request: state.pending.request
            ? { ...state.pending.request, phase: "awaiting_wallet" }
            : null,
        },
      };

    case "REQUEST_WALLET_SETTLED":
      return {
        ...state,
        pending: {
          ...state.pending,
          request: state.pending.request
            ? { ...state.pending.request, phase: "awaiting_receipt" }
            : null,
        },
      };

    case "REQUEST_MINED":
      return {
        ...state,
        pending: {
          ...state.pending,
          request: state.pending.request
            ? { ...state.pending.request, phase: "mined" }
            : null,
        },
      };

    case "REQUEST_REJECTED":
      return {
        ...state,
        pending: {
          ...state.pending,
          request: state.pending.request
            ? { ...state.pending.request, phase: "rejected" }
            : null,
        },
      };

    case "REQUEST_CLEARED":
      return {
        ...state,
        pending: {
          ...state.pending,
          request: null,
        },
      };

    case "NOTICE_RECEIVED": {
      const endSub =
        action.endSubmitting && state.run.runId === null && state.run.phase === "submitting";
      return {
        ...state,
        notice: action.notice,
        composer: state.composer,
        run: endSub
          ? {
              ...state.run,
              active: false,
              phase: "idle",
              lastActivePhase: null,
              stopRequested: false,
            }
          : state.run,
      };
    }

    case "DISMISS_NOTICE":
      return {
        ...state,
        notice: null,
      };

    case "CLEAR_RUN_WARNINGS":
      return {
        ...state,
        run: {
          ...state.run,
          warnings: [],
        },
      };

    case "STALE_TX_NOTICE": {
      const hash = action.hash.trim();
      if (!hash || state.staleTxNotices.includes(hash)) return state;
      return {
        ...state,
        staleTxNotices: [hash, ...state.staleTxNotices],
      };
    }

    case "DISMISS_STALE_TX_NOTICE":
      return {
        ...state,
        staleTxNotices: state.staleTxNotices.filter((h) => h !== action.hash),
      };

    case "RESET_RUN":
      return {
        ...state,
        composer: {
          ...state.composer,
          text: "",
          pastes: [],
          nextPasteNum: 1,
          docs: [],
          error: null,
        },
        run: emptyRunState(),
        pending: {
          question: null,
          request: null,
        },
        notice: null,
      };

    case "LOG":
      return {
        ...state,
        logs: [action.entry, ...state.logs].slice(0, MAX_LOG_LINES),
      };

    default:
      return state;
  }
}

export function getNextStepHint(state: AppState): {
  tone: "info" | "warning" | "ready";
  text: string;
} {
  if (!state.wallet.address) {
    return {
      tone: "info",
      text: "Connect a wallet below to begin.",
    };
  }
  if (state.connection.bridgeStatus !== "connected") {
    return {
      tone: "warning",
      text: `Start the app (waiting for local bridge on 127.0.0.1:${state.connection.port}).`,
    };
  }
  if (!isSupportedChain(state.wallet.chainId)) {
    return {
      tone: "warning",
      text: `Switch your wallet to the local test chain (Anvil), the Sepolia test network or Ethereum mainnet (currently on ${formatChainName(state.wallet.chainId)}).`,
    };
  }
  if (state.run.active) {
    return {
      tone: "info",
      text: "Run in progress. Watch the timeline, questions, and approval card below.",
    };
  }
  return {
    tone: "ready",
    text: "Ready.",
  };
}

export function getComposerDisabledReason(state: AppState): string | null {
  if (isRequestActiveInWallet(state.pending.request)) {
    return "A wallet request is still open";
  }
  if (!state.wallet.address) {
    return "Connect a wallet first.";
  }
  if (state.connection.bridgeStatus !== "connected") {
    return "Bridge is not connected. Start the app or click Reconnect bridge.";
  }
  if (state.run.active) {
    return "A run is active. Wait for it to finish or click Stop.";
  }
  return null;
}

export function shortenAddress(address: string): string {
  if (address.length <= 12) return address;
  return `${address.slice(0, 6)}…${address.slice(-4)}`;
}

const STANDALONE_ETH_ADDR_RE = /(?<![0-9a-fA-F])0x[0-9a-fA-F]{40}(?![0-9a-fA-F])/g;

/**
 * Format a single 0x address using the exact-match lowercase map sent by Python's DisplayNames.
 * Known address -> "Alice (0x7099…79C8)" (or full address when `full: true`);
 * Unknown address -> "0x7099…79C8" (or full address when `full: true`).
 */
export function formatAddressWithName(
  address: string,
  displayNames?: Record<string, string>,
  opts?: { full?: boolean }
): string {
  const trimmed = address.trim();
  if (!/^0x[0-9a-fA-F]{40}$/.test(trimmed)) return address;
  const shown = opts?.full ? trimmed : shortenAddress(trimmed);
  const name = displayNames?.[trimmed.toLowerCase()];
  return name ? `${name} (${shown})` : shown;
}

/**
 * Place known display names next to standalone 0x addresses in arbitrary UI text,
 * using only the exact-match map sent by Python's DisplayNames.
 * Unknown addresses are left untouched (or shortened if `shortenUnknown: true`);
 * addresses already preceded by "<Name> (" are not double-labelled.
 */
export function annotateAddressesWithNames(
  text: string,
  displayNames?: Record<string, string>,
  opts?: { full?: boolean; shortenUnknown?: boolean }
): string {
  if (!text || !text.includes("0x")) return text;
  return text.replace(STANDALONE_ETH_ADDR_RE, (addr, offset: number) => {
    const name = displayNames?.[addr.toLowerCase()];
    if (!name) {
      return opts?.shortenUnknown ? shortenAddress(addr) : addr;
    }
    const before = text.slice(0, offset).trimEnd();
    if (before.endsWith(`${name} (`) || before.endsWith(`${name}(`) || before.endsWith(`${name} —`)) {
      return addr;
    }
    const shown = opts?.full ? addr : shortenAddress(addr);
    return `${name} (${shown})`;
  });
}

export function explorerTxUrl(hash: string, chainId: number | null): string | null {
  if (!/^0x[0-9a-fA-F]{64}$/.test(hash.trim())) return null;
  if (chainId === 1) return `https://etherscan.io/tx/${hash.trim()}`;
  if (chainId === 11155111) return `https://sepolia.etherscan.io/tx/${hash.trim()}`;
  if (chainId === 17000) return `https://holesky.etherscan.io/tx/${hash.trim()}`;
  return null;
}

export function explorerTokenUrl(address: string, chainId: number | null): string | null {
  const trimmed = address.trim();
  if (!/^0x[0-9a-fA-F]{40}$/.test(trimmed)) return null;
  if (chainId === 1) return `https://etherscan.io/token/${trimmed}`;
  if (chainId === 11155111) return `https://sepolia.etherscan.io/token/${trimmed}`;
  return null;
}

export function explainTokenError(code?: string, message?: string): string {
  switch (code) {
    case "bad_address":
      return "Enter a valid 0x token contract address (40 hex characters).";
    case "unknown_chain":
      return "No RPC node is configured for this network, so tokens cannot be looked up here.";
    case "no_contract":
      return "No contract was found at that address on this network. Check the address and selected network.";
    case "not_erc20":
      return "That contract does not appear to be an ERC-20 token (its symbol or decimals could not be read).";
    case "bad_symbol":
      return "This token's symbol is invalid (it must be 1 to 11 characters using letters, numbers, or . _ + -).";
    case "bad_decimals":
      return "This token reports an unsupported decimals value (must be between 0 and 36).";
    case "token_exists":
      return "This token address is already added on this network.";
    case "symbol_taken":
      return "Another token on this network already uses this symbol.";
    case "too_many_tokens":
      return "You have reached the limit of 50 added tokens on this network. Remove one before adding another.";
    case "token_changed":
      return "The token details returned by the contract changed since you looked it up. Look it up again before adding.";
    case "builtin_token":
      return "Built-in tokens cannot be removed.";
    case "rpc_error":
      return "Could not reach the RPC node to read this token contract. Check your connection and try again.";
    case "timeout":
      return "The token lookup timed out. Check your RPC connection and try again.";
    case "disconnected":
      return "The bridge is not connected. Start the app and try again.";
    case "pin_required":
      return "Unlock the app with your PIN before changing tokens.";
    case "busy":
      return "Tokens cannot be changed while a run is active.";
    default:
      return message?.trim() || "Could not complete the token request.";
  }
}

export function formatChainName(chainId: number | null): string {
  if (chainId === null) return "unknown network";
  if (chainId === 31337) return "local test chain (Anvil)";
  if (chainId === 1) return "Ethereum mainnet";
  if (chainId === 11155111) return "Sepolia test network";
  if (chainId === 17000) return "Holesky test network";
  return `network ${chainId}`;
}

export const PASTE_OPEN_TAG = "<paste>";
export const PASTE_CLOSE_TAG = "</paste>";
export const PASTE_DISPLAY_TAG = "@pasted";
export const PASTE_DISPLAY_PREFIX = "@pasted ";
const LITERAL_PASTE_TAG_RE = /<\s*\/?\s*paste(?:(?=\s|\/|>)[^>]*)?>/i;

export function extractPasteInnerText(span: string): string {
  if (span.startsWith(PASTE_DISPLAY_PREFIX)) {
    return span.slice(PASTE_DISPLAY_PREFIX.length);
  }
  return span;
}

/**
 * Update recorded paste ranges after a plain-text edit from `oldText` to `newText`.
 * Finds the common prefix and common suffix to isolate the replaced span and shifts,
 * shrinks, or drops affected ranges while keeping the list ordered and non-overlapping.
 */
export function updatePasteRangesForEdit(
  oldText: string,
  newText: string,
  pastes: PasteRange[]
): PasteRange[] {
  if (pastes.length === 0 || oldText === newText) {
    return pastes;
  }

  const oldLen = oldText.length;
  const newLen = newText.length;

  let prefix = 0;
  while (prefix < oldLen && prefix < newLen && oldText[prefix] === newText[prefix]) {
    prefix += 1;
  }

  const maxSuffix = Math.min(oldLen - prefix, newLen - prefix);
  let suffix = 0;
  while (
    suffix < maxSuffix &&
    oldText[oldLen - 1 - suffix] === newText[newLen - 1 - suffix]
  ) {
    suffix += 1;
  }

  const editStart = prefix;
  const editEndOld = oldLen - suffix;
  const editEndNew = newLen - suffix;
  const delta = editEndNew - editEndOld;

  const updated: PasteRange[] = [];
  let prevEnd = 0;

  for (const paste of pastes) {
    const start = Math.max(0, Math.min(paste.start, oldLen));
    const end = Math.max(start, Math.min(paste.end, oldLen));
    if (end <= start) {
      // Empty drop: skip any zero-length range.
      continue;
    }

    let nextStart: number;
    let nextEnd: number;

    if (editEndOld <= start) {
      // Edit before: the replaced span ends at or before `start`, so shift both ends by delta.
      nextStart = start + delta;
      nextEnd = end + delta;
    } else if (editStart >= end) {
      // Edit after: the replaced span starts at or after `end`, so this range is unchanged.
      nextStart = start;
      nextEnd = end;
    } else if (editStart <= start && editEndOld >= end) {
      // Empty drop: the replaced span covers the entire pasted range, leaving nothing.
      continue;
    } else if (editStart >= start && editEndOld <= end) {
      // Edit inside: the replaced span sits inside `[start, end]`, so adjust `end` by delta.
      nextStart = start;
      nextEnd = end + delta;
    } else if (editStart < start) {
      // Crossing left boundary: `editStart < start < editEndOld < end`. Shrink the left edge
      // to `editEndNew` so only the untouched tail `[editEndOld, end)` remains marked as pasted.
      nextStart = editEndNew;
      nextEnd = end + delta;
    } else {
      // Crossing right boundary: `start < editStart < end < editEndOld`. Shrink the right edge
      // to `editStart` so only the untouched head `[start, editStart)` remains marked as pasted.
      nextStart = start;
      nextEnd = editStart;
    }

    nextStart = Math.max(prevEnd, Math.min(nextStart, newLen));
    nextEnd = Math.max(nextStart, Math.min(nextEnd, newLen));
    if (nextEnd <= nextStart) {
      // Empty drop: discard any range whose updated length reached zero.
      continue;
    }

    updated.push({ id: paste.id, start: nextStart, end: nextEnd });
    prevEnd = nextEnd;
  }

  return updated;
}

/**
 * Update recorded `@pasted ...` ranges after a plain-text edit from `oldText` to `newText`.
 * If any `@pasted ` prefix is edited or deleted (or its pasted text is emptied),
 * the rest of that tag and its pasted content are removed together.
 */
export function applyComposerTextEdit(
  oldText: string,
  newText: string,
  pastes: PasteRange[]
): { text: string; pastes: PasteRange[] } {
  if (pastes.length === 0 || oldText === newText) {
    return { text: newText, pastes };
  }

  const oldLen = oldText.length;
  const newLen = newText.length;

  let prefix = 0;
  while (prefix < oldLen && prefix < newLen && oldText[prefix] === newText[prefix]) {
    prefix += 1;
  }

  const maxSuffix = Math.min(oldLen - prefix, newLen - prefix);
  let suffix = 0;
  while (
    suffix < maxSuffix &&
    oldText[oldLen - 1 - suffix] === newText[newLen - 1 - suffix]
  ) {
    suffix += 1;
  }

  const editStart = prefix;
  const editEndOld = oldLen - suffix;
  const editEndNew = newLen - suffix;
  const delta = editEndNew - editEndOld;

  const pendingSurvivors: PasteRange[] = [];
  const deletions: Array<[number, number]> = [];
  let prevEnd = 0;

  for (const paste of pastes) {
    const start = Math.max(0, Math.min(paste.start, oldLen));
    const end = Math.max(start, Math.min(paste.end, oldLen));
    if (end <= start) {
      continue;
    }

    let nextStart: number;
    let nextEnd: number;

    if (
      editEndOld === editStart &&
      delta > 0 &&
      editStart > start &&
      editStart <= start + PASTE_DISPLAY_PREFIX.length &&
      end + delta <= newLen &&
      newText.slice(start + delta, end + delta) === oldText.slice(start, end)
    ) {
      nextStart = start + delta;
      nextEnd = end + delta;
    } else if (editEndOld <= start) {
      nextStart = start + delta;
      nextEnd = end + delta;
    } else if (editStart >= end) {
      nextStart = start;
      nextEnd = end;
    } else if (editStart <= start && editEndOld >= end) {
      continue;
    } else if (editStart >= start && editEndOld <= end) {
      nextStart = start;
      nextEnd = end + delta;
    } else if (editStart < start) {
      nextStart = editEndNew;
      nextEnd = end + delta;
    } else {
      nextStart = start;
      nextEnd = editStart;
    }

    nextStart = Math.max(prevEnd, Math.min(nextStart, newLen));
    nextEnd = Math.max(nextStart, Math.min(nextEnd, newLen));
    prevEnd = nextEnd;
    if (nextEnd <= nextStart) {
      continue;
    }

    const span = newText.slice(nextStart, nextEnd);
    const valid =
      span.startsWith(PASTE_DISPLAY_PREFIX) &&
      span.length > PASTE_DISPLAY_PREFIX.length;

    if (valid) {
      pendingSurvivors.push({ id: paste.id, start: nextStart, end: nextEnd });
    } else {
      const delStart =
        editStart <= start && editEndNew > editStart
          ? Math.max(nextStart, editEndNew)
          : nextStart;
      if (nextEnd > delStart) {
        deletions.push([delStart, nextEnd]);
      }
    }
  }

  if (deletions.length === 0) {
    return { text: newText, pastes: pendingSurvivors };
  }

  let finalText = "";
  let cursor = 0;
  for (const [delStart, delEnd] of deletions) {
    if (delStart > cursor) {
      finalText += newText.slice(cursor, delStart);
    }
    cursor = Math.max(cursor, delEnd);
  }
  if (cursor < newText.length) {
    finalText += newText.slice(cursor);
  }

  const shiftedPastes = pendingSurvivors.map((paste) => {
    let shift = 0;
    for (const [delStart, delEnd] of deletions) {
      if (delEnd <= paste.start) {
        shift += delEnd - delStart;
      }
    }
    return {
      id: paste.id,
      start: paste.start - shift,
      end: paste.end - shift,
    };
  });

  return { text: finalText, pastes: shiftedPastes };
}

/**
 * Insert accepted cleaned paste text wrapped as `@pasted <text>` at `[start, end)` and record its
 * sorted range. Pasting inside, over or right next to existing pasted text joins it all into one
 * pasted block (one marker, one <paste> tag on the wire); pasted blocks are never nested.
 */
export function insertPasteRange(
  oldText: string,
  pastes: PasteRange[],
  id: string,
  inserted: string,
  start: number,
  end: number
): { text: string; pastes: PasteRange[] } {
  const selStart = Math.max(0, Math.min(start, end, oldText.length));
  const selEnd = Math.max(selStart, Math.min(Math.max(start, end), oldText.length));

  // Pasted blocks the selection is inside of, overlaps or touches. A paste there joins them into
  // ONE pasted block (one marker, one <paste> tag when sent): pasted text is never nested.
  const hits = pastes.filter((b) => b.end > b.start && b.start <= selEnd && b.end >= selStart);
  const regionStart = Math.min(selStart, ...hits.map((b) => b.start));
  const regionEnd = Math.max(selEnd, ...hits.map((b) => b.end));

  // Copy oldText[a, b) without the "@pasted " markers of the joined blocks.
  const markerSpans = hits
    .filter((b) => oldText.slice(b.start, b.end).startsWith(PASTE_DISPLAY_PREFIX))
    .map((b) => [b.start, Math.min(b.start + PASTE_DISPLAY_PREFIX.length, b.end)] as const);
  const keep = (a: number, b: number): string => {
    let out = "";
    for (let i = a; i < b; i += 1) {
      if (!markerSpans.some(([ms, me]) => i >= ms && i < me)) out += oldText[i];
    }
    return out;
  };
  const body = keep(regionStart, selStart) + inserted + keep(selEnd, regionEnd);
  const wrapped = body ? `${PASTE_DISPLAY_PREFIX}${body}` : "";
  const nextText = oldText.slice(0, regionStart) + wrapped + oldText.slice(regionEnd);
  const delta = wrapped.length - (regionEnd - regionStart);
  const joined: PasteRange = {
    // Joining keeps the first block's id so its chip stays the same.
    id: hits.length > 0 ? [...hits].sort((a, b) => a.start - b.start)[0].id : id,
    start: regionStart,
    end: regionStart + wrapped.length,
  };

  const nextPastes: PasteRange[] = [];
  let placed = false;
  for (const paste of [...pastes].sort((a, b) => a.start - b.start)) {
    if (hits.includes(paste)) continue;
    if (paste.end <= regionStart) {
      nextPastes.push(paste);
    } else if (paste.start >= regionEnd) {
      if (!placed) {
        if (joined.end > joined.start) nextPastes.push(joined);
        placed = true;
      }
      nextPastes.push({ id: paste.id, start: paste.start + delta, end: paste.end + delta });
    }
    // A range strictly inside the replaced selection is gone with it.
  }
  if (!placed && joined.end > joined.start) nextPastes.push(joined);
  return { text: nextText, pastes: nextPastes };
}

/**
 * Remove a paste chip by deleting its span from `text` and dropping/shifting ranges.
 */
export function removePasteRange(
  text: string,
  pastes: PasteRange[],
  id: string
): { text: string; pastes: PasteRange[] } {
  const target = pastes.find((p) => p.id === id);
  if (!target) {
    return { text, pastes };
  }
  const start = Math.max(0, Math.min(target.start, text.length));
  const end = Math.max(start, Math.min(target.end, text.length));
  const removedLen = end - start;
  const nextText = text.slice(0, start) + text.slice(end);
  const nextPastes: PasteRange[] = [];
  for (const paste of pastes) {
    if (paste.id === id) continue;
    if (paste.start >= end) {
      nextPastes.push({
        id: paste.id,
        start: paste.start - removedLen,
        end: paste.end - removedLen,
      });
    } else {
      nextPastes.push(paste);
    }
  }
  return { text: nextText, pastes: nextPastes };
}

export function hasLiteralPasteTag(text: string): boolean {
  return LITERAL_PASTE_TAG_RE.test(text);
}

function replacePasteSpans(
  text: string,
  pastes: PasteRange[],
  formatInner: (inner: string) => string
): string {
  const ordered = [...pastes].sort((a, b) => a.start - b.start);
  let out = text;
  for (let i = ordered.length - 1; i >= 0; i -= 1) {
    const paste = ordered[i];
    const start = Math.max(0, Math.min(paste.start, out.length));
    const end = Math.max(start, Math.min(paste.end, out.length));
    if (end > start) {
      const inner = extractPasteInnerText(out.slice(start, end));
      out = out.slice(0, start) + formatInner(inner) + out.slice(end);
    }
  }
  return out;
}

/**
 * Build the wire request text by wrapping each recorded paste's inner text in
 * `<paste>...</paste>`, working from the last range to the first so earlier offsets stay valid.
 */
export function buildWireTextWithPastes(text: string, pastes: PasteRange[]): string {
  return replacePasteSpans(text, pastes, (inner) =>
    inner.length > 0 ? PASTE_OPEN_TAG + inner + PASTE_CLOSE_TAG : ""
  );
}

/**
 * Reconstruct editor text and `PasteRange` spans from a submitted `wireText` containing `<paste>...</paste>`.
 */
export function parseWireTextToComposer(wireText: string): { text: string; pastes: PasteRange[] } {
  if (!wireText || !wireText.includes(PASTE_OPEN_TAG)) {
    return { text: wireText, pastes: [] };
  }
  const pastes: PasteRange[] = [];
  let text = "";
  let pos = 0;
  let seq = 1;
  while (pos < wireText.length) {
    const openIdx = wireText.indexOf(PASTE_OPEN_TAG, pos);
    if (openIdx === -1) {
      text += wireText.slice(pos);
      break;
    }
    text += wireText.slice(pos, openIdx);
    const innerStart = openIdx + PASTE_OPEN_TAG.length;
    const closeIdx = wireText.indexOf(PASTE_CLOSE_TAG, innerStart);
    if (closeIdx === -1) {
      text += wireText.slice(openIdx);
      break;
    }
    const inner = wireText.slice(innerStart, closeIdx);
    if (inner.length > 0) {
      const start = text.length;
      text += `${PASTE_DISPLAY_PREFIX}${inner}`;
      pastes.push({ id: `paste-${seq++}`, start, end: text.length });
    }
    pos = closeIdx + PASTE_CLOSE_TAG.length;
  }
  return { text, pastes };
}

/**
 * Build the user-visible request text with `@pasted (...)` wrappers stripped to inner text.
 */
export function buildDisplayTextWithPastes(text: string, pastes: PasteRange[]): string {
  return replacePasteSpans(text, pastes, (inner) => inner);
}

// Every format (Cf) and control (Cc) character except tab and newline.
const INVISIBLE_AND_CONTROL_RE = /(?![\t\n])[\p{Cf}\p{Cc}\uFFFC]/gu;
const PASTE_TAG_RE = /<\s*\/?\s*paste(?:(?=\s|\/|>)[^>]*)?>/gi;

export function cleanPastedText(raw: string): string {
  const normalizedNewlines = raw.replace(/\r\n/g, "\n");
  const stripped = normalizedNewlines.replace(INVISIBLE_AND_CONTROL_RE, "");
  // Loop so nested constructs like <<paste>paste> cannot re-form a tag after one pass.
  let withoutPasteTags = stripped;
  while (true) {
    const next = withoutPasteTags.replace(PASTE_TAG_RE, "");
    if (next === withoutPasteTags) break;
    withoutPasteTags = next;
  }
  const collapsedSpaces = withoutPasteTags.replace(/[ \t]+/g, " ");
  const trimmedLines = collapsedSpaces
    .split("\n")
    .map((line) => line.trim())
    .join("\n");
  return trimmedLines.replace(/\n{3,}/g, "\n\n");
}

export function buildDocAttachments(
  docs: AppState["composer"]["docs"]
): WireAttachment[] {
  return docs.map((d) => ({
    kind: "doc",
    mime: d.mime,
    data_b64: d.dataB64,
  }));
}

export function nodeSortKey(id: string): [number, number, string] {
  const m = /^n(\d+)(\.approve)?$/.exec(id);
  if (!m) return [Number.MAX_SAFE_INTEGER, 0, id];
  return [Number(m[1]), m[2] ? 1 : 0, id];
}

export function compareNodeIds(a: string, b: string): number {
  const [numA, subA, rawA] = nodeSortKey(a);
  const [numB, subB, rawB] = nodeSortKey(b);
  if (numA !== numB) return numA - numB;
  if (subA !== subB) return subA - subB;
  return rawA.localeCompare(rawB);
}

export function extractToolName(call: string): string {
  const m = /^([A-Za-z_][A-Za-z0-9_]*)\s*\(/.exec(call.trim());
  return m ? m[1] : "";
}

export function getStepKind(nodeType: string, call: string): StepKind {
  if (nodeType === "cond") return "condition";
  if (nodeType === "math") return "compute";
  const tool = extractToolName(call);
  if (READ_TOOLS.has(tool)) return "read";
  if (COMPUTE_TOOLS.has(tool)) return "compute";
  if (SIGN_TOOLS.has(tool)) return "sign";
  return "tool";
}

export function mergePlanSteps(
  plannedNodes: PlannedNode[],
  nodeStatuses: Record<string, NodeProgress>
): Array<{
  id: string;
  type: string;
  call: string;
  parents: string[];
  kind: StepKind;
  progress?: NodeProgress;
}> {
  const byId = new Map<
    string,
    {
      id: string;
      type: string;
      call: string;
      parents: string[];
      kind: StepKind;
      progress?: NodeProgress;
    }
  >();

  for (const n of plannedNodes) {
    byId.set(n.id, {
      id: n.id,
      type: n.type,
      call: n.call,
      parents: n.parents,
      kind: getStepKind(n.type, n.call),
      progress: nodeStatuses[n.id],
    });
  }

  for (const [id, progress] of Object.entries(nodeStatuses)) {
    if (!byId.has(id)) {
      const isApprove = id.endsWith(".approve");
      byId.set(id, {
        id,
        type: "tool",
        call: isApprove ? "approve(auto-inserted allowance)" : id,
        parents: [],
        kind: isApprove ? "sign" : "tool",
        progress,
      });
    }
  }

  return Array.from(byId.values()).sort((a, b) => compareNodeIds(a.id, b.id));
}

export function normalizeNodeStatus(rawStatus: string | undefined): {
  category: "waiting" | "running" | "done" | "skipped" | "failed";
  label: string;
} {
  if (!rawStatus || rawStatus === "waiting") {
    return { category: "waiting", label: "Waiting" };
  }
  if (rawStatus === "running") {
    return { category: "running", label: "Running" };
  }
  if (rawStatus === "submitted") {
    return { category: "running", label: "Sent" };
  }
  if (rawStatus === "pending") {
    return { category: "running", label: "Sent, waiting" };
  }
  if (rawStatus === "confirmed") {
    return { category: "done", label: "Confirmed" };
  }
  if (rawStatus === "signed") {
    return { category: "done", label: "Signed" };
  }
  if (rawStatus === "ok" || rawStatus === "done" || rawStatus === "preview") {
    return {
      category: "done",
      label: rawStatus === "preview" ? "Previewed" : "Done",
    };
  }
  if (rawStatus === "true" || rawStatus === "false") {
    return { category: "done", label: rawStatus === "true" ? "Yes" : "No" };
  }
  if (rawStatus === "skipped" || rawStatus === "stray") {
    return {
      category: "skipped",
      label: "Skipped",
    };
  }
  if (rawStatus === "denied" || rawStatus === "rejected") {
    return { category: "failed", label: "Rejected by you" };
  }
  if (rawStatus === "refused") {
    return { category: "failed", label: "Refused by policy" };
  }
  if (rawStatus === "reverted" || rawStatus === "failed" || rawStatus === "error") {
    return {
      category: "failed",
      label: rawStatus === "reverted" ? "Reverted" : "Failed",
    };
  }
  return { category: "running", label: rawStatus };
}

export function getLineProvenanceBadges(text: string): {
  isUntrusted: boolean;
  badges: string[];
} {
  const hasUntrusted = text.includes("[UNTRUSTED]");
  const hasCalculated =
    text.includes("[CALCULATED]") || /\bcalculated from your\b/i.test(text);
  const badges: string[] = [];
  if (/\bfrom(?: a)? document\b/i.test(text)) badges.push("from document");
  if (/\bfrom a web page\b/i.test(text)) badges.push("from web");
  if (/\bfrom an ENS lookup\b/i.test(text)) badges.push("from ENS");
  if (/\bread from the chain\b/i.test(text)) badges.push("from chain");
  if (hasCalculated) badges.push("calculated");
  if (hasUntrusted) badges.push("UNTRUSTED");

  const isUntrusted =
    hasUntrusted ||
    badges.includes("from document") ||
    badges.includes("from web");

  return { isUntrusted, badges };
}

export function stripLineProvenanceBrackets(text: string): string {
  const { isUntrusted, badges } = getLineProvenanceBadges(text);
  if (isUntrusted) {
    return text;
  }
  let out = text;
  for (const badge of badges) {
    if (badge === "UNTRUSTED") continue;
    const escaped = badge.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const re = new RegExp(`\\s*\\[${escaped}\\]`, "gi");
    out = out.replace(re, "");
  }
  return out.trimEnd();
}

/** A preview step's stand-in output ("status: preview, step: n1, would: ...") as plain text, else null. */
export function formatPreviewOutput(output: string | undefined): string | null {
  if (typeof output !== "string") return null;
  const m = /^\s*status:\s*preview\b[\s\S]*?\bwould:\s*([\s\S]+)$/.exec(output);
  if (!m) return null;
  const text = m[1].trim();
  return text ? text : null;
}

export function formatOutputSourceBadge(source: string | undefined): string | null {
  if (source === "document") return "from document";
  if (source === "web") return "from the web";
  return source ? `from ${source}` : null;
}

export function formatRunWarning(code: string): string {
  if (code === "reader_cloud") {
    return "Documents and web pages for this request were read by the cloud model.";
  }
  if (code === "extractor_not_local") {
    return "Your model is not running on this computer. Text from your documents and from web pages will be sent to it.";
  }
  if (code === "hidden_text_ignored") {
    return "This document or image contains hidden or hard-to-see text. That hidden text was ignored.";
  }
  if (code === "unclear_text_ignored") {
    return "Some text in this document could not be confirmed as visible and was ignored. If a value is missing, type it yourself.";
  }
  if (code === "secret_removed") {
    return "A private key or seed phrase found in an attached document or web page was masked before processing.";
  }
  if (code === "suspicious_text_removed") {
    return "Potentially suspicious formatting or hidden tags in the input or source were removed before processing.";
  }
  return `Warning: ${code}`;
}

const TIME_MARKER_RE = /<:(days_until|date_from_now|ago):(-?[0-9]{1,15})>/g;
const NEVER_SET_DAYS = 3650;
const DOES_NOT_EXPIRE_DAYS = 36500;

const TIME_MARKER_DATE_FORMAT = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

function formatMarkerDate(ms: number): string | null {
  if (!Number.isFinite(ms) || Math.abs(ms) > 8.64e15) return null;
  return TIME_MARKER_DATE_FORMAT.format(new Date(ms));
}

function formatMarkerUnits(magnitudeSeconds: number): string | null {
  const days = Math.floor(magnitudeSeconds / 86400);
  if (days >= 1) return `${days} ${days === 1 ? "day" : "days"}`;
  const hours = Math.floor(magnitudeSeconds / 3600);
  if (hours >= 1) return `${hours} ${hours === 1 ? "hour" : "hours"}`;
  const minutes = Math.floor(magnitudeSeconds / 60);
  if (minutes >= 1) return `${minutes} ${minutes === 1 ? "minute" : "minutes"}`;
  return null;
}

/**
 * Format an elapsed duration in seconds (now minus event time) as a readable relative label.
 * Positive values are in the past ("just now", "2 minutes ago", "3 hours ago", "5 days ago");
 * negative values are in the future ("in less than a minute", "in 5 minutes", ...). Pure.
 */
export function formatRelativeTime(elapsedSeconds: number): string {
  if (!Number.isFinite(elapsedSeconds)) return "just now";
  const sec = Math.trunc(elapsedSeconds);
  if (sec < 0) {
    const ahead = Math.abs(sec);
    if (ahead < 60) return "in less than a minute";
    const units = formatMarkerUnits(ahead);
    return units ? `in ${units}` : "in less than a minute";
  }
  if (sec < 60) return "just now";
  const units = formatMarkerUnits(sec);
  return units ? `${units} ago` : "just now";
}

/**
 * Replace well-formed `<:days_until:SECONDS>` / `<:date_from_now:SECONDS>` / `<:ago:SECONDS>`
 * markers with plain text. `baseMs` is the time the page received the message that carried `text`;
 * `nowMs` (optional, defaults to `baseMs`) is the current time for refreshing relative labels.
 * Pure; returns text only.
 */
export function renderTimeMarkers(text: string, baseMs: number, nowMs?: number): string {
  return text.replace(TIME_MARKER_RE, (whole: string, kind: string, secs: string) => {
    const seconds = Number(secs) || 0;
    if (kind === "ago") {
      const eventMs = baseMs - seconds * 1000;
      const date = formatMarkerDate(eventMs);
      if (date === null) return whole;
      const effectiveNowMs = nowMs !== undefined && Number.isFinite(nowMs) ? nowMs : baseMs;
      const elapsedSeconds = Math.floor((effectiveNowMs - eventMs) / 1000);
      return `${formatRelativeTime(elapsedSeconds)} (${date})`;
    }
    if (seconds > DOES_NOT_EXPIRE_DAYS * 86400) return "does not expire";
    const date = formatMarkerDate(baseMs + seconds * 1000);
    if (date === null) return whole;
    if (kind === "date_from_now") {
      return seconds <= 0 ? `expired on ${date}` : date;
    }
    const magnitude = Math.abs(seconds);
    const units = formatMarkerUnits(magnitude);
    if (seconds <= 0) {
      if (magnitude > NEVER_SET_DAYS * 86400) return "expired (never set)";
      return units === null
        ? `expired less than a minute ago (${date})`
        : `expired ${units} ago (${date})`;
    }
    return units === null ? `in less than a minute (${date})` : `in ${units} (${date})`;
  });
}

const EXPLAINED_TIMESTAMP_FIELDS = new Set(["deadline", "expiration", "sigDeadline"]);
const DOMAIN_PREVIEW_KEYS = ["name", "verifyingContract", "chainId"] as const;

/**
 * Explain a Unix-seconds string/number field as local date/time + relative offset (or "already past").
 */
export function formatUnixSecondsExplanation(
  rawValue: string,
  baseMs: number
): string | null {
  if (!/^\d+$/.test(rawValue)) return null;
  const targetSeconds = Number(rawValue);
  if (!Number.isFinite(targetSeconds)) return null;

  const date = formatMarkerDate(targetSeconds * 1000);
  const deltaSeconds = targetSeconds - Math.floor(baseMs / 1000);
  if (deltaSeconds <= 0) {
    return date !== null ? `${date} (already past)` : "already past";
  }
  if (date === null) return null;
  const units = formatMarkerUnits(deltaSeconds);
  return units === null ? `${date} (in less than a minute)` : `${date} (in ${units})`;
}

function formatPlainValue(val: unknown): string {
  if (typeof val === "string") return val;
  if (typeof val === "number" || typeof val === "boolean" || typeof val === "bigint") {
    return String(val);
  }
  if (val === null) return "null";
  if (val === undefined) return "";
  if (Array.isArray(val)) {
    return val.map((item) => formatPlainValue(item)).filter(Boolean).join(", ");
  }
  if (isPlainRecord(val)) {
    const parts: string[] = [];
    for (const [k, v] of Object.entries(val)) {
      const rendered = formatPlainValue(v);
      parts.push(rendered ? `${k}: ${rendered}` : k);
    }
    return parts.join(", ");
  }
  try {
    return JSON.stringify(val) ?? String(val);
  } catch {
    return String(val);
  }
}

function formatRawPreviewValue(val: unknown): string {
  return formatPlainValue(val);
}

function hexDataByteLength(data: string): number {
  const trimmed = data.trim();
  const hex =
    trimmed.startsWith("0x") || trimmed.startsWith("0X") ? trimmed.slice(2) : trimmed;
  if (!hex || !/^[0-9a-fA-F]+$/.test(hex)) return 0;
  return Math.floor(hex.length / 2);
}

/**
 * Build the plain-text "What your wallet will show" rows directly from the raw signing payload.
 */
export function buildWalletPreview(
  kind: string,
  payload: { tx?: unknown; typedData?: unknown },
  baseMs: number
): WalletPreviewField[] {
  if (kind === "transaction") {
    const tx = isPlainRecord(payload.tx) ? payload.tx : {};
    const toVal =
      tx.to !== undefined && tx.to !== null ? formatRawPreviewValue(tx.to) : "(none)";
    const valueVal =
      tx.value !== undefined && tx.value !== null
        ? formatRawPreviewValue(tx.value)
        : "0x0";
    const dataVal = typeof tx.data === "string" ? tx.data : "0x";
    return [
      { field: "to", rawValue: toVal },
      { field: "value", rawValue: valueVal },
      {
        field: "data",
        rawValue: dataVal,
        isTxData: true,
        byteLength: hexDataByteLength(dataVal),
      },
    ];
  }

  if (kind === "typed_data") {
    const td = isPlainRecord(payload.typedData) ? payload.typedData : {};
    const rows: WalletPreviewField[] = [];
    const explain = (leafName: string, rawValue: string): string | undefined => {
      if (!EXPLAINED_TIMESTAMP_FIELDS.has(leafName)) return undefined;
      return formatUnixSecondsExplanation(rawValue, baseMs) ?? undefined;
    };

    if (isPlainRecord(td.message)) {
      for (const [key, val] of Object.entries(td.message)) {
        if (isPlainRecord(val)) {
          const nested = Object.entries(val);
          if (nested.length === 0) {
            rows.push({ field: key, rawValue: "{}" });
          } else {
            for (const [subKey, subVal] of nested) {
              const rawValue = formatRawPreviewValue(subVal);
              rows.push({
                field: `${key}.${subKey}`,
                rawValue,
                explanation: explain(subKey, rawValue),
              });
            }
          }
        } else {
          const rawValue = formatRawPreviewValue(val);
          rows.push({
            field: key,
            rawValue,
            explanation: explain(key, rawValue),
          });
        }
      }
    }

    if (isPlainRecord(td.domain)) {
      for (const domainKey of DOMAIN_PREVIEW_KEYS) {
        const val = td.domain[domainKey];
        if (val !== undefined && val !== null) {
          rows.push({
            field: `domain.${domainKey}`,
            rawValue: formatRawPreviewValue(val),
          });
        }
      }
    }

    return rows;
  }

  return [];
}

export function formatDetailValue(val: unknown): string {
  if (val === null || val === undefined) return "";
  if (typeof val === "string") return val;
  return formatPlainValue(val);
}

export interface SigningOutputSummary {
  isSigning: boolean;
  headline: string;
  rawPretty: string;
}

export function formatSigningOutputSummary(rawOutput: string): SigningOutputSummary | null {
  const trimmed = rawOutput.trim();
  if (!trimmed.startsWith("{")) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return null;
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return null;
  }
  const obj = parsed as Record<string, unknown>;
  const receipt =
    obj.receipt && typeof obj.receipt === "object" && !Array.isArray(obj.receipt)
      ? (obj.receipt as Record<string, unknown>)
      : null;
  const hasSignature = typeof obj.signature === "string" && obj.signature.length > 0;
  const hasHash = typeof obj.hash === "string" && obj.hash.length > 0;

  if (!receipt && !hasSignature && !hasHash) {
    return null;
  }

  let headline = "";
  if (receipt) {
    const blockNum = receipt.blockNumber;
    const gasUsed = receipt.gasUsed;
    const status = String((receipt && receipt.status) ?? obj.status ?? "").toLowerCase();
    if (status === "reverted" || status === "0x0") {
      headline = blockNum !== undefined && blockNum !== null
        ? `Reverted in block ${String(blockNum)}.`
        : "Reverted.";
    } else if (blockNum !== undefined && blockNum !== null && gasUsed !== undefined && gasUsed !== null) {
      headline = `Confirmed in block ${String(blockNum)}. Gas used ${String(gasUsed)}.`;
    } else if (blockNum !== undefined && blockNum !== null) {
      headline = `Confirmed in block ${String(blockNum)}.`;
    } else if (gasUsed !== undefined && gasUsed !== null) {
      headline = `Confirmed. Gas used ${String(gasUsed)}.`;
    } else {
      headline = "Confirmed.";
    }
  } else if (hasSignature) {
    headline = "Signed (nothing sent on chain).";
  } else {
    headline = "Sent, waiting for confirmation.";
  }

  return {
    isSigning: true,
    headline,
    rawPretty: JSON.stringify(obj, null, 2),
  };
}

export function extractTxHash(val: unknown): string | undefined {
  if (typeof val === "string") {
    return /^0x[0-9a-fA-F]{64}$/.test(val) ? val : undefined;
  }
  if (val && typeof val === "object" && !Array.isArray(val)) {
    const rec = val as Record<string, unknown>;
    if (typeof rec.hash === "string" && /^0x[0-9a-fA-F]{64}$/.test(rec.hash)) {
      return rec.hash;
    }
    if (
      typeof rec.transactionHash === "string" &&
      /^0x[0-9a-fA-F]{64}$/.test(rec.transactionHash)
    ) {
      return rec.transactionHash;
    }
  }
  return undefined;
}

function toInt(value: unknown): number | undefined {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim()) {
    const v = value.trim();
    const n = v.startsWith("0x") ? parseInt(v, 16) : Number(v);
    return Number.isFinite(n) ? n : undefined;
  }
  return undefined;
}

function addr(value: unknown): string | undefined {
  return typeof value === "string" && /^0x[0-9a-fA-F]{40}$/.test(value.trim()) ? value.trim() : undefined;
}

/** A transaction or signature from a step's structured output (null for any other output). */
export function extractTxResult(output: unknown): TxResult | null {
  if (!output || typeof output !== "object" || Array.isArray(output)) return null;
  const obj = output as Record<string, unknown>;
  const receipt =
    obj.receipt && typeof obj.receipt === "object" && !Array.isArray(obj.receipt)
      ? (obj.receipt as Record<string, unknown>)
      : null;
  const hash = typeof obj.hash === "string" && obj.hash.trim() ? obj.hash.trim() : undefined;
  const hasSignature = typeof obj.signature === "string" && obj.signature.length > 0;
  if (!receipt && !hash && !hasSignature) return null;
  const status = String((receipt && receipt.status) ?? obj.status ?? "").toLowerCase();
  const state: TxResult["state"] =
    status === "reverted" || status === "0x0"
      ? "reverted"
      : hasSignature && !hash
        ? "signed"
        : hash && (receipt || status === "success")
          ? "confirmed"
          : "pending";
  const from = addr(receipt?.from) ?? addr(obj.from) ?? addr(obj.account);
  const to = addr(receipt?.to) ?? addr(obj.to);
  const block = toInt(receipt?.blockNumber ?? obj.block_number);
  const gasUsed = toInt(receipt?.gasUsed);
  return {
    state,
    ...(hash ? { hash } : {}),
    ...(from ? { from } : {}),
    ...(to ? { to } : {}),
    ...(block !== undefined ? { block } : {}),
    ...(gasUsed !== undefined ? { gasUsed } : {}),
  };
}

/** The same details from an output that arrived already flattened to "key: value, ..." text. */
export function extractTxFromText(text: unknown): TxResult | null {
  if (typeof text !== "string") return null;
  const hash = /(?:^|[\s,])hash:\s*(0x[0-9a-fA-F]{64})/.exec(text)?.[1];
  if (!hash) {
    if (/(?:^|[\s,])signature:\s*0x[0-9a-fA-F]+/.test(text)) {
      return { state: "signed" };
    }
    return null;
  }
  const pick = (re: RegExp) => re.exec(text)?.[1];
  const status = (pick(/receipt:\s*status:\s*(\w+)/) ?? pick(/(?:^|[\s,])status:\s*(\w+)/) ?? "").toLowerCase();
  const from = pick(/(?:^|[\s,])from:\s*(0x[0-9a-fA-F]{40})\b/);
  const to = pick(/(?:^|[\s,])to:\s*(0x[0-9a-fA-F]{40})\b/);
  const block = toInt(pick(/blockNumber:\s*(0x[0-9a-fA-F]+|\d+)/) ?? pick(/block_number:\s*(\d+)/));
  const gasUsed = toInt(pick(/gasUsed:\s*(0x[0-9a-fA-F]+|\d+)/));
  return {
    state: status === "reverted" || status === "0x0" ? "reverted" : status === "success" || block !== undefined ? "confirmed" : "pending",
    hash,
    ...(from ? { from } : {}),
    ...(to ? { to } : {}),
    ...(block !== undefined ? { block } : {}),
    ...(gasUsed !== undefined ? { gasUsed } : {}),
  };
}

const SIGNING_TOOLS = new Set([
  "send",
  "swap",
  "swap_and_send",
  "approve",
  "approve (reset allowance to zero)",
  "permit",
  "approve_permit2",
  "sign_permit2_permit",
  "transferfrom",
  "revoke_allowance",
  "reset_allowance",
  "set_permit2_allowance",
  "permit2_transferfrom",
]);

export function isSigningTool(tool: string): boolean {
  const norm = tool.trim().toLowerCase();
  return SIGNING_TOOLS.has(norm) || norm.startsWith("approve (");
}

export function normalizeDoneRows(rows: unknown[], receivedAt: number): DoneRow[] {
  const out: DoneRow[] = [];
  for (const item of rows) {
    if (!item || typeof item !== "object") continue;
    const r = item as Record<string, unknown>;
    const hasError = r.error !== undefined && r.error !== null;
    const tool = String(r.tool ?? "");
    const source =
      !hasError && typeof r.source === "string" && r.source ? r.source : undefined;
    const canParseTx = !hasError && isSigningTool(tool) && !source;
    const txHash = canParseTx ? extractTxHash(r.output) : undefined;
    const tx = canParseTx ? extractTxResult(r.output) ?? extractTxFromText(r.output) : null;
    out.push({
      id: String(r.id ?? ""),
      tool,
      status: String(r.status ?? ""),
      autoApproved: r.auto_approved === true,
      approval: typeof r.approval === "string" && r.approval ? r.approval : undefined,
      output: !hasError && r.output !== undefined ? formatDetailValue(r.output) : undefined,
      source,
      error: hasError ? formatDetailValue(r.error) : undefined,
      friendlyError:
        hasError && typeof r.friendly_error === "string" && r.friendly_error.trim()
          ? r.friendly_error.trim()
          : undefined,
      txHash,
      ...(tx ? { tx } : {}),
      receivedAt,
    });
  }
  return out;
}

export function normalizeDoneMessages(
  messages: unknown[],
  receivedAt: number
): DoneMessage[] {
  const out: DoneMessage[] = [];
  for (const item of messages) {
    if (!item || typeof item !== "object") continue;
    const r = item as Record<string, unknown>;
    const text = typeof r.text === "string" ? r.text : String(r.text ?? "");
    if (!text.trim()) continue;
    const untrusted = r.untrusted === true;
    let action: DoneMessage["action"];
    if (!untrusted && r.action && typeof r.action === "object") {
      const a = r.action as Record<string, unknown>;
      if (a.type === "open_settings" && a.category === "help") {
        const label =
          typeof a.label === "string" && a.label.trim() ? a.label.trim() : "Open Help";
        const target =
          typeof a.target === "string" && /^[a-z0-9-]{1,40}$/.test(a.target) ? a.target : undefined;
        action = { type: "open_settings", category: "help", label, ...(target ? { target } : {}) };
      }
    }
    out.push({
      kind: r.kind === "action" ? "action" : "answer",
      step: String(r.step ?? ""),
      text,
      source: typeof r.source === "string" && r.source ? r.source : null,
      untrusted,
      receivedAt,
      ...(action ? { action } : {}),
    });
  }
  return out;
}

export function explainRunError(
  moduleName: string,
  code: string,
  message?: string,
  friendlyMessage?: string
): string {
  if (friendlyMessage && friendlyMessage.trim()) {
    return friendlyMessage.trim();
  }
  const key = `${moduleName}:${code}`;
  if (code === "not_connected") {
    return "The wallet or bridge was not connected when the request ran.";
  }
  if (code === "oa_exhausted") {
    return "Your OA chat tickets are exhausted (or the current key ran out of credits). Open Settings → AI Model Engine to paste a new ticket code, configure a cloud API key, or switch to the local model.";
  }
  if (code === "oa_key_rejected") {
    return message?.trim() || "OpenRouter refused the OA chat key, so no more tickets were spent. Try again in a moment, or switch models in Settings → AI Model Engine.";
  }
  if (code === "oa_tickets_missing") {
    return "No OA chat tickets are configured. Open Settings → AI Model Engine to paste a ticket code, configure a cloud API key, or switch to the local model.";
  }
  if (moduleName === "front.llm" && code === "request_failed") {
    if (message && /local model server isn't running at /i.test(message)) {
      return message.trim();
    }
    return "The model on this computer is not running: nothing answered at its address. Start llama.cpp, or switch the Planner to Cloud in Settings → AI Model Engine (with a cloud model set up there).";
  }
  if (moduleName === "tool.websearch" && code === "not_in_page") {
    return "The web search ran, but the results did not answer the question. Nothing was signed or sent. Try rewording it, or pick another search engine in Settings → Web Search.";
  }
  if ((moduleName === "tool.doc_search" || moduleName === "tool.product_info") && code === "not_in_source") {
    return "The document was read, but it does not contain what was asked for. Nothing was signed or sent.";
  }
  if (moduleName === "webfetch.search" && code === "search_unavailable") {
    return message?.trim() || "The selected search engine could not be reached. Pick another one in Settings → Web Search.";
  }
  if (moduleName === "front.llm" && code === "timeout") {
    return "The model on this computer took too long to answer. Try again, raise its timeout, or use a cloud model in Settings → AI Model Engine.";
  }
  if (moduleName === "front.llm" && code === "http_error" && message && /rejected the api key/i.test(message)) {
    return "Your cloud AI provider rejected the API key. Check or replace your key in Settings → AI Model Engine and try again.";
  }
  if (moduleName === "front.llm" && code === "output_limit") {
    return "The model on this computer kept writing without finishing, so it was stopped at its reply limit. Try the request again in different words, or use a cloud model.";
  }
  if (moduleName === "front.llm" && code === "http_error" && message && /^Local model server returned HTTP 400\b/.test(message)) {
    return "The model on this computer refused the request (HTTP 400). This usually means the request is longer than its context size: restart llama-server with -c 32768.";
  }
  if (code === "pin_required") {
    return "Enter your pincode before running a request.";
  }
  if (code === "busy") {
    return "Another run is already in progress on the bridge.";
  }
  if (code === "chain_mismatch") {
    return "Your wallet is on a different chain than the local node. Switch networks and try again.";
  }
  if (code === "rpc_chain_mismatch") {
    return "Your wallet is on a different network than the selected RPC node. Switch networks in your wallet or choose another RPC node from the list.";
  }
  if (code === "rpc_unreachable") {
    return "The selected RPC node did not answer. Choose another RPC node from the list or check that it is running.";
  }
  if (code === "helios_not_installed") {
    return message && message.trim()
      ? message.trim()
      : "Helios is not installed. Install Helios or untick 'Verify with Helios' to use the remote RPC directly.";
  }
  if (code === "helios_not_synced") {
    return message && message.trim()
      ? message.trim()
      : "Helios did not finish syncing in time. Try again or untick 'Verify with Helios'.";
  }
  if (code === "helios_failed") {
    return message && message.trim()
      ? message.trim()
      : "Helios exited unexpectedly before the run could start.";
  }
  if (code === "stopped" || code === "cancelled" || code === "run_cancelled") {
    return "You stopped the run. Nothing more was sent after that; a transaction you had already approved in your wallet still goes through.";
  }
  if (code === "wallet_changed") {
    return "The run was cancelled because your wallet account or network changed mid-run.";
  }
  if (code === "denied" || code === "rejected") {
    return "You rejected this request. Nothing further was sent.";
  }
  if (code === "plan_declined") {
    return "You declined the plan. Nothing was sent.";
  }
  if (code === "angle_bracket_in_input") {
    return "Typed instructions cannot contain < or > characters.";
  }
  if (code === "bad_paste_block") {
    return "A <paste> mark in the request is broken, empty or nested.";
  }
  if (code === "empty_request") {
    return "Please enter a non-empty request before running.";
  }
  if (code === "document_needs_explanation") {
    return "Say what this document is and what you want done with it.";
  }
  if (code === "bad_prompt") {
    return "The request or its attachments were invalid or exceeded the 4,000-character limit.";
  }
  if (code === "request_too_long") {
    return "Your request exceeds the maximum allowed length.";
  }
  if (code === "too_many_attachments") {
    return "At most 2 attached files are allowed.";
  }
  if (code === "attachment_too_large") {
    return "An attached file exceeded the 15 MB size limit.";
  }
  if (code === "empty_attachment") {
    return "An empty file cannot be attached.";
  }
  if (code === "unsupported_attachment_type") {
    return "Unsupported attachment type. Allowed file types are .txt, .csv, .pdf, .png, and .jpg/.jpeg.";
  }
  if (code === "bad_attachment_encoding") {
    return "An attached text file could not be decoded as valid UTF-8.";
  }
  if (code === "unknown_attachment") {
    return "The plan referenced an attachment that was not included with this request.";
  }
  if (code === "pdf_too_many_pages") {
    return "This PDF has more than 30 pages. Attach a shorter document, or type the values yourself.";
  }
  if (code === "pdf_rejected") {
    return "This PDF could not be accepted because it is password-protected, damaged, or too large. Try another file or type the values yourself.";
  }
  if (code === "pdf_unreadable") {
    return "This PDF could not be read. Try exporting it again or type the values yourself.";
  }
  if (code === "pdf_no_visible_text") {
    return "No readable text was found in this PDF, even with OCR. Try a clearer scan or a photo (PNG/JPEG), or type the values yourself.";
  }
  if (code === "redirect_refused") {
    return "The model endpoint attempted an HTTP redirect, which was refused for security.";
  }
  if (code === "needs_explicit_steps") {
    return "The planner requires explicit steps rather than letting a document decide how many actions to take.";
  }
  if (code === "placeholder_in_description") {
    return "The plan used a masked placeholder in a search description instead of plain words. Try rephrasing your request.";
  }
  if (code === "planner_only_amount") {
    return "The plan used an amount written by the model instead of an amount from your request or documents. State the amount explicitly and try again.";
  }
  if (code === "not_in_source") {
    return "A requested value could not be verified in the attached document or web page.";
  }
  if (code === "rendered_mismatch") {
    return "The document's text didn't match what its page actually shows, so nothing was sent. Check the document or type the value yourself.";
  }
  if (code === "rendered_unavailable") {
    return "That PDF page couldn't be checked with OCR, so nothing was sent. Try another file or type the value yourself.";
  }
  if (code === "image_address_unverified") {
    return "That address was read from an image without a valid checksum or matching contact, so nothing was sent. Type or paste the address yourself.";
  }
  if (code === "image_needs_ocr") {
    return "That image couldn't be read because OCR isn't available right now, so nothing was sent. Install the OCR package or type the details yourself.";
  }
  if (code === "image_has_transparency") {
    return "That image has transparency, so what it shows depends on the background. Nothing was sent—save it with a solid background or type the details yourself.";
  }
  if (code === "image_unreadable") {
    return "That image file couldn't be read, so nothing was sent. Try another PNG or JPEG, or type the details yourself.";
  }
  if (code === "image_no_text") {
    return "No readable text was found in that image, so nothing was sent. Check the image or type the details yourself.";
  }
  if (code === "no_evidence") {
    return "The document or web page did not provide enough verified evidence to answer that question.";
  }
  if (
    code === "over_request_cap" ||
    code === "over_request_cap_total" ||
    code === "over_recipient_cap" ||
    code === "no_cap_set"
  ) {
    const clean = message?.trim();
    return clean || "The spending policy blocked this amount.";
  }
  if (code === "insufficient_allowance") {
    return "The token allowance is not high enough for this transfer.";
  }
  if (code === "insufficient_balance") {
    return "Your connected account does not have enough balance for this transaction.";
  }
  if (code === "raw_spender_rejected") {
    return "Approval spenders must be a named protocol from the registry, not a raw address.";
  }
  if (code === "unknown_spender") {
    return "The specified spender or protocol is not in the trusted protocol registry.";
  }
  if (code === "untrusted_from") {
    return "The source address for a transferFrom must come from your instructions or address book, not an untrusted source.";
  }
  if (code === "malformed_address") {
    return "An address in your request is malformed or glued to surrounding text. Separate 0x addresses with spaces.";
  }
  if (code === "secret_in_request") {
    return "Remove the private key or seed phrase before submitting. A secret must never be typed or pasted into a request.";
  }
  if (code === "injection_blocked") {
    if (
      message &&
      (message.includes("(non_english)") ||
        message.includes("(language_detection_failed)") ||
        message === "non_english" ||
        message === "language_detection_failed")
    ) {
      return "This document isn't in English. Only English documents can be read, to keep hidden instructions out.";
    }
    return "The request, document, or web page was blocked by prompt-injection screening checks.";
  }
  if (code === "placeholder_malformed") {
    return "The planner produced a malformed or unknown placeholder reference. Please try again.";
  }
  if (code === "cloud_reader_unavailable") {
    return "Cloud document and web reading was requested, but no cloud model is configured on this computer.";
  }
  if (code === "tx_reverted") {
    return "The transaction was mined but reverted. Nothing was transferred.";
  }
  if (code === "tx_stuck_nonce_gap") {
    return "The wallet sent this transaction with a higher nonce than the chain expects, so it will wait for ever. Clear your wallet's pending or activity data for this account (MetaMask: Settings → Advanced → Clear activity tab data; Rabby and others: clear pending transactions) and try again.";
  }
  if (code === "tx_pending") {
    return "The transaction was sent and is still waiting to be mined. Check your wallet before sending it again.";
  }
  if (code === "tx_not_found") {
    return "The wallet reported a transaction that this chain does not know. Check that the wallet is on the same network as the app.";
  }
  if (code === "tx_failed") {
    const clean = message?.trim();
    if (clean && clean !== "The wallet could not send the transaction.") {
      return `The wallet could not send the transaction: ${clean}`;
    }
    return "The wallet could not send the transaction.";
  }
  if (code === "cloud_declined") {
    return "I didn't send this to the cloud model. Try a simpler request or rephrase it; to keep complex requests local, raise the cloud threshold in Settings.";
  }
  if (code === "cloud_unconfigured") {
    return "This request is at or above the cloud complexity threshold, but no cloud model is configured. Open AI Model settings, add the cloud model and API key, save, and try again.";
  }
  if (code === "missing_api_key") {
    if (message && /search provider|tavily/i.test(message)) {
      return "Web search needs an API key for the selected search provider. Add your key in Settings → Web Search, or switch to DuckDuckGo.";
    }
    return "An API key is missing for the selected model, search, or RPC provider. Open Settings to configure it and try again.";
  }
  if (code === "search_name_declined") {
    return "Nothing was searched or sent: the search would have included your contact's name.";
  }
  if (code === "search_blocked") {
    return "The search engine answered with a bot check instead of results. Try again later, or give the page URL instead of a search.";
  }
  if (code === "unknown_contact") {
    const clean = message?.trim();
    return clean || "That name is not in your address book.";
  }
  if (code === "duplicate_contact" || code === "bad_settings") {
    return "Your address book settings contain duplicate or invalid contact names.";
  }
  if (code === "ens_not_found") {
    const clean = message?.trim();
    return clean || "That ENS name does not point to an address.";
  }
  if (code === "bad_ens") {
    const clean = message?.trim();
    return clean || "That ENS name is invalid or uses non-ASCII characters.";
  }
  if (code === "plan_failed" || code === "too_many_turns") {
    return "The model could not plan this request. Try rephrasing it.";
  }
  if (code === "approval_timeout") {
    return "You did not approve or deny this request in time. Nothing was sent.";
  }
  if (code === "clarification_cancelled") {
    return "Cancelled. Nothing was done.";
  }
  if (code === "clarification_timeout") {
    return "You did not answer the question in time. Nothing was done.";
  }
  if (code === "bad_clarification") {
    return "Your answer must be 1 to 500 characters and cannot contain <paste> or wrapper tags.";
  }
  if (code === "still_unclear") {
    return "The request is still unclear after five questions. Start over and include the missing detail.";
  }
  if (code === "ambiguous_prompt") {
    return "The request is missing required details. Include the missing detail and try again.";
  }
  const unsupportedText =
    "This app only supports send, swap, swap and send, approve, permit, Permit2, transferFrom, revoke allowance, and balance/allowance/rate checks.";
  if (code === "unsupported_action") {
    return unsupportedText;
  }
  if (code === "planner_error") {
    if (message?.startsWith("unsupported_action")) {
      return unsupportedText;
    }
    if (message?.startsWith("needs_explicit_steps")) {
      return "The planner requires explicit steps rather than letting a document decide how many actions to take.";
    }
    if (message?.startsWith("forbidden_flow")) {
      return "This request uses an untrusted value in a way that is not allowed for your safety.";
    }
    if (message?.startsWith("ambiguous_prompt")) {
      return "The request is missing required details. Include the missing detail and try again.";
    }
    const clean = message?.trim();
    return clean || "The request could not be planned.";
  }
  if (code === "wallet_no_answer") {
    return "The wallet did not answer in time. Check the wallet window before trying again.";
  }
  if (key === "front.llm:timeout" || (moduleName === "front.llm" && code === "timeout")) {
    return "The model took too long to answer (more than the configured timeout). Try again, or raise timeout_seconds in the settings file.";
  }
  if (code === "pysocks_missing") {
    return message && message.trim()
      ? message.trim()
      : "PySocks is not installed, so requests cannot go through Tor. Run `.venv/bin/python -m pip install -r source/requirements.txt` (Windows: `.venv\\Scripts\\python.exe -m pip install -r source/requirements.txt`), or switch Settings → Providers & Toolchain → Network to your own IP.";
  }
  if (code === "rpc_behind_wallet") {
    return "Your wallet already saw your transaction, but the app's RPC node is still behind it, so the app waited instead of reading old data. Try again in a moment, or choose another RPC node in Settings → Providers & Toolchain.";
  }
  if (code === "tor_unavailable") {
    return "Tor isn't running, so nothing left this computer. Start Tor, or switch Settings → Providers & Toolchain → Network to your own IP.";
  }
  if (code === "tor_blocked") {
    return message && message.trim()
      ? message.trim()
      : "A site refused the request through Tor and it was not sent from your own IP.";
  }
  if (code === "tor_impossible") {
    return message && message.trim()
      ? message.trim()
      : "That service doesn't work over Tor; you'll be asked when a prompt needs it.";
  }
  if (code === "helios_no_tor") {
    return message && message.trim()
      ? message.trim()
      : "Helios cannot use Tor and was not allowed to use your own IP. Untick Verify with Helios or switch the network to your own IP.";
  }
  if (key === "bridge:timeout" || code === "timeout") {
    return "The approval or question timed out before receiving a response.";
  }
  return "The run could not complete.";
}

export function normalizeEgress(raw: unknown): EgressSummary | undefined {
  if (!isPlainRecord(raw)) {
    return undefined;
  }
  const records: EgressRecord[] = [];
  if (Array.isArray(raw.records)) {
    for (const item of raw.records) {
      if (!isPlainRecord(item)) continue;
      const kind = typeof item.kind === "string" ? item.kind : "";
      const host = typeof item.host === "string" ? item.host : "";
      const purpose = typeof item.purpose === "string" ? item.purpose : "";
      const sent = typeof item.sent === "string" ? item.sent : "";
      if (!kind || !host) continue;
      const rec: EgressRecord = { kind, host, purpose, sent };
      if (typeof item.label === "string" && item.label.trim()) {
        rec.label = item.label.trim();
      }
      if (typeof item.source === "string" && item.source.trim()) {
        rec.source = item.source.trim();
      }
      if (typeof item.disclosed === "string" && item.disclosed.trim()) {
        rec.disclosed = item.disclosed.trim();
      }
      if (item.route === "tor" || item.route === "own_ip") {
        rec.route = item.route;
      }
      if (item.unencrypted === true) {
        rec.unencrypted = true;
      }
      if (item.unlinkable === true) {
        rec.unlinkable = true;
      }
      if (typeof item.provider === "string" && item.provider.trim()) {
        rec.provider = item.provider.trim();
      }
      if (item.truncated === true) {
        rec.truncated = true;
        if (typeof item.original_length === "number" && Number.isFinite(item.original_length)) {
          rec.original_length = item.original_length;
        }
      }
      records.push(rec);
    }
  }
  const localCalls =
    typeof raw.local_model_calls === "number" &&
    Number.isFinite(raw.local_model_calls) &&
    raw.local_model_calls >= 0
      ? Math.floor(raw.local_model_calls)
      : 0;
  const out: EgressSummary = { records, local_model_calls: localCalls };
  if (isPlainRecord(raw.run_record)) {
    out.run_record = raw.run_record;
  }
  if (typeof raw.rpc_label === "string" && raw.rpc_label.trim()) {
    out.rpc_label = raw.rpc_label.trim();
  }
  if (typeof raw.rpc_verified === "boolean") {
    out.rpc_verified = raw.rpc_verified;
  }
  if (typeof raw.model_label === "string" && raw.model_label.trim()) {
    out.model_label = raw.model_label.trim();
  }
  if (typeof raw.cloud_model_label === "string" && raw.cloud_model_label.trim()) {
    out.cloud_model_label = raw.cloud_model_label.trim();
  }
  if (typeof raw.exchange_label === "string" && raw.exchange_label.trim()) {
    out.exchange_label = raw.exchange_label.trim();
  }
  if (typeof raw.search_label === "string" && raw.search_label.trim()) {
    out.search_label = raw.search_label.trim();
  }
  if (Array.isArray(raw.signing_steps)) {
    const steps = raw.signing_steps
      .filter(
        (s): s is Record<string, unknown> =>
          isPlainRecord(s) &&
          typeof s.id === "string" &&
          typeof s.tool === "string" &&
          typeof s.approval === "string"
      )
      .map((s) => ({ id: s.id as string, tool: s.tool as string, approval: s.approval as string }));
    if (steps.length > 0) {
      out.signing_steps = steps;
    }
  }
  return out;
}

function egressDisplayHost(rec: EgressRecord): string {
  if (rec.kind === "web_page") {
    try {
      return new URL(rec.host).hostname || rec.host;
    } catch {
      return rec.host;
    }
  }
  return rec.host;
}

export function formatEgressKindLabel(kind: string): string {
  if (kind === "cloud_model") return "cloud model";
  if (kind === "search") return "web search";
  if (kind === "web_page") return "web page";
  if (kind === "rpc") return "chain RPC";
  if (kind === "consensus_rpc") return "consensus RPC";
  if (kind === "oa_station") return "OA ticket station";
  if (kind === "dns") return "DNS lookup";
  if (kind === "wallet_broadcast") return "wallet broadcast";
  if (kind === "wallet_rpc") return "wallet RPC";
  return kind;
}

export function formatEgressSummaryLine(
  phase: RunPhase,
  egress: EgressSummary | null
): string {
  if (phase !== "done" && phase !== "error") {
    return "Available when the run finishes.";
  }
  if (!egress || egress.records.length === 0) {
    const calls = egress ? egress.local_model_calls : 0;
    const noun = calls === 1 ? "call" : "calls";
    const modelPart = egress?.model_label ? ` (${egress.model_label})` : "";
    const rpcPart = egress?.rpc_label ? ` RPC: ${egress.rpc_label}.` : "";
    return `Nothing left this computer. Planning ran on this computer's model${modelPart} (${calls} ${noun}).${rpcPart}`;
  }

  const groups: Array<{ kind: string; host: string; label?: string; count: number }> = [];
  const indexByKey = new Map<string, number>();
  for (const rec of egress.records) {
    const summaryHost = egressDisplayHost(rec);
    const key = `${rec.kind}\u0000${summaryHost}\u0000${rec.label ?? ""}`;
    const existingIdx = indexByKey.get(key);
    if (existingIdx !== undefined) {
      groups[existingIdx].count += 1;
    } else {
      indexByKey.set(key, groups.length);
      groups.push({ kind: rec.kind, host: summaryHost, label: rec.label, count: 1 });
    }
  }

  const parts = groups.map((g) => {
    if (g.kind === "cloud_model") {
      return `${g.label ?? "cloud model"} (${g.host})`;
    }
    if (g.kind === "web_page") {
      const noun = g.count === 1 ? "web page" : "web pages";
      return `${g.count} ${noun} (${g.host})`;
    }
    if (g.kind === "search") {
      return `${g.label ?? "web search"} (${g.host})`;
    }
    if (g.kind === "rpc") {
      return `chain RPC (${g.host})`;
    }
    if (g.kind === "consensus_rpc") {
      return `consensus RPC (${g.host})`;
    }
    return `${formatEgressKindLabel(g.kind)} (${g.host})`;
  });

  return `Sent to: ${parts.join(", ")}`;
}

export function unescapeAngleBrackets(text: string): string {
  return text
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;(lt|gt);/g, "&$1;");
}
