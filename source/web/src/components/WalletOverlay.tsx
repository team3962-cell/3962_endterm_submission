import { useCallback, useEffect, useMemo, useState } from "react";
import {
  createPublicClient,
  custom,
  erc20Abi,
  formatUnits,
  http,
  isAddress,
  type Address,
  type Chain,
  type EIP1193Provider,
} from "viem";
import { foundry, mainnet, sepolia } from "viem/chains";
import { formatChainName } from "../state";
import type { ChainTokenInfo } from "../types";
import "./WalletOverlay.css";

export interface WalletOverlayProps {
  open: boolean;
  onClose: () => void;
  activeAddress: string | null;
  accounts: string[];
  walletName: string;
  chainId: number | null;
  tokensByChain?: Record<string, ChainTokenInfo[]>;
  getWalletProvider?: () => Promise<EIP1193Provider | null>;
}

interface KnownErc20Token {
  symbol: string;
  name: string;
  address: Address;
  decimals: number;
}

const MAINNET_ERC20_TOKENS: readonly KnownErc20Token[] = [
  {
    symbol: "WETH",
    name: "Wrapped Ether",
    address: "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2",
    decimals: 18,
  },
  {
    symbol: "USDC",
    name: "USD Coin",
    address: "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
    decimals: 6,
  },
  {
    symbol: "USDT",
    name: "Tether USD",
    address: "0xdAC17F958D2ee523a2206206994597C13D831ec7",
    decimals: 6,
  },
  {
    symbol: "DAI",
    name: "Dai",
    address: "0x6B175474E89094C44Da98b954EedeAC495271d0F",
    decimals: 18,
  },
];

const SEPOLIA_ERC20_TOKENS: readonly KnownErc20Token[] = [
  {
    symbol: "WETH",
    name: "Wrapped Ether",
    address: "0xfFf9976782d46CC05630D1f6eBAb18b2324d6B14",
    decimals: 18,
  },
  {
    symbol: "USDC",
    name: "USD Coin",
    address: "0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238",
    decimals: 6,
  },
  {
    symbol: "USDT",
    name: "Tether USD",
    address: "0xaA8E23Fb1079EA71e0a56F48a2aA51851D8433D0",
    decimals: 6,
  },
  {
    symbol: "DAI",
    name: "Dai",
    address: "0xFF34B3d4Aee8ddCd6F9AFFFB6Fe49bD371b8a357",
    decimals: 18,
  },
];

const KNOWN_TOKENS_BY_CHAIN: Record<number, readonly KnownErc20Token[]> = {
  [mainnet.id]: MAINNET_ERC20_TOKENS,
  [foundry.id]: MAINNET_ERC20_TOKENS,
  [sepolia.id]: SEPOLIA_ERC20_TOKENS,
};

type ReadChainId = typeof foundry.id | typeof mainnet.id | typeof sepolia.id;

const CHAIN_BY_ID: Record<ReadChainId, Chain> = {
  [foundry.id]: foundry,
  [mainnet.id]: mainnet,
  [sepolia.id]: sepolia,
};

function toReadChainId(chainId: number | null): ReadChainId | null {
  if (chainId === foundry.id || chainId === mainnet.id || chainId === sepolia.id) {
    return chainId;
  }
  return null;
}

function formatTokenAmount(raw: bigint, decimals: number): string {
  if (raw === 0n) return "0";
  const full = formatUnits(raw, decimals);
  const [intPart, fracPart] = full.split(".");
  if (!fracPart) return intPart;
  const trimmed = fracPart.slice(0, 6).replace(/0+$/, "");
  if (!trimmed) {
    return intPart === "0" ? "< 0.000001" : intPart;
  }
  return `${intPart}.${trimmed}`;
}

function formatReadError(err: unknown): string {
  if (err && typeof err === "object") {
    const e = err as { shortMessage?: unknown; message?: unknown };
    if (typeof e.shortMessage === "string" && e.shortMessage.trim()) {
      return e.shortMessage.trim();
    }
    if (typeof e.message === "string" && e.message.trim()) {
      return e.message.trim().slice(0, 160);
    }
  }
  return "Could not load balances from RPC.";
}

interface TokenBalanceRow {
  symbol: string;
  name: string;
  formatted: string | null;
  error: string | null;
}

interface AccountBalanceState {
  loading: boolean;
  error: string | null;
  native: { symbol: string; formatted: string } | null;
  tokens: TokenBalanceRow[];
}

export function WalletOverlay({
  open,
  onClose,
  activeAddress,
  accounts,
  walletName,
  chainId,
  tokensByChain,
  getWalletProvider,
}: WalletOverlayProps) {
  const [balancesByAccount, setBalancesByAccount] = useState<Record<string, AccountBalanceState>>(
    {}
  );
  const [copiedAddress, setCopiedAddress] = useState<string | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);

  const connectedAccounts = useMemo(() => {
    const list: string[] = [];
    const seen = new Set<string>();
    for (const addr of accounts) {
      const key = addr.toLowerCase();
      if (!seen.has(key)) {
        seen.add(key);
        list.push(addr);
      }
    }
    if (activeAddress && !seen.has(activeAddress.toLowerCase())) {
      list.unshift(activeAddress);
    }
    return list;
  }, [accounts, activeAddress]);

  const accountsKey = useMemo(
    () => connectedAccounts.map((a) => a.toLowerCase()).join(","),
    [connectedAccounts]
  );

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  const fetchAccountBalance = useCallback(
    async (
      rawAddr: string,
      targetChainId: number | null,
      isCancelled: () => boolean
    ) => {
      const key = rawAddr.toLowerCase();
      if (!isAddress(rawAddr)) {
        if (!isCancelled()) {
          setBalancesByAccount((prev) => ({
            ...prev,
            [key]: {
              loading: false,
              error: "Invalid account address.",
              native: null,
              tokens: [],
            },
          }));
        }
        return;
      }

      const readChainId = toReadChainId(targetChainId);
      if (readChainId === null) {
        if (!isCancelled()) {
          setBalancesByAccount((prev) => ({
            ...prev,
            [key]: {
              loading: false,
              error:
                targetChainId === null
                  ? "No active network detected."
                  : `Balance lookup is not configured for ${formatChainName(targetChainId)} (chain ${targetChainId}).`,
              native: null,
              tokens: [],
            },
          }));
        }
        return;
      }

      const setupList = tokensByChain?.[String(readChainId)];
      const chainTokens: readonly KnownErc20Token[] =
        Array.isArray(setupList) && setupList.length > 0
          ? setupList
              .filter(
                (t): t is ChainTokenInfo & { address: Address } =>
                  typeof t.address === "string" && isAddress(t.address)
              )
              .map((t) => ({
                symbol: t.symbol,
                name: t.name || t.symbol,
                address: t.address,
                decimals: t.decimals,
              }))
          : (KNOWN_TOKENS_BY_CHAIN[readChainId] ?? []);

      const chain = CHAIN_BY_ID[readChainId];
      const provider = getWalletProvider ? await getWalletProvider() : null;
      if (isCancelled()) return;

      if (!provider && readChainId !== foundry.id) {
        setBalancesByAccount((prev) => ({
          ...prev,
          [key]: {
            loading: false,
            error: "Connect a wallet to load balances on this network.",
            native: null,
            tokens: [],
          },
        }));
        return;
      }

      const client = createPublicClient({
        chain,
        transport: provider ? custom(provider) : http(),
      });

      try {
        const [nativeBalanceWei, balanceResults, decimalResults] = await Promise.all([
          client.getBalance({ address: rawAddr }),
          Promise.allSettled(
            chainTokens.map((tok) =>
              client.readContract({
                address: tok.address,
                abi: erc20Abi,
                functionName: "balanceOf",
                args: [rawAddr],
              })
            )
          ),
          Promise.allSettled(
            chainTokens.map((tok) =>
              client.readContract({
                address: tok.address,
                abi: erc20Abi,
                functionName: "decimals",
              })
            )
          ),
        ]);

        if (isCancelled()) return;

        const tokenRows: TokenBalanceRow[] = chainTokens.map((tok, idx) => {
          const balEntry = balanceResults[idx];
          const decEntry = decimalResults[idx];
          if (balEntry && balEntry.status === "fulfilled" && typeof balEntry.value === "bigint") {
            const decimals =
              decEntry && decEntry.status === "fulfilled" && typeof decEntry.value === "number"
                ? decEntry.value
                : tok.decimals;
            return {
              symbol: tok.symbol,
              name: tok.name,
              formatted: formatTokenAmount(balEntry.value, decimals),
              error: null,
            };
          }
          return {
            symbol: tok.symbol,
            name: tok.name,
            formatted: null,
            error: "Unavailable",
          };
        });

        setBalancesByAccount((prev) => ({
          ...prev,
          [key]: {
            loading: false,
            error: null,
            native: {
              symbol: chain.nativeCurrency.symbol || "ETH",
              formatted: formatTokenAmount(
                nativeBalanceWei,
                chain.nativeCurrency.decimals ?? 18
              ),
            },
            tokens: tokenRows,
          },
        }));
      } catch (err) {
        if (isCancelled()) return;
        setBalancesByAccount((prev) => ({
          ...prev,
          [key]: {
            loading: false,
            error: formatReadError(err),
            native: null,
            tokens: [],
          },
        }));
      }
    },
    [tokensByChain, getWalletProvider]
  );

  useEffect(() => {
    if (!open) return;
    if (connectedAccounts.length === 0) {
      setBalancesByAccount({});
      return;
    }

    let cancelled = false;
    const isCancelled = () => cancelled;

    const initial: Record<string, AccountBalanceState> = {};
    for (const addr of connectedAccounts) {
      initial[addr.toLowerCase()] = {
        loading: true,
        error: null,
        native: null,
        tokens: [],
      };
    }
    setBalancesByAccount(initial);

    for (const addr of connectedAccounts) {
      void fetchAccountBalance(addr, chainId, isCancelled);
    }

    return () => {
      cancelled = true;
    };
  }, [open, accountsKey, chainId, refreshTick, connectedAccounts, fetchAccountBalance]);

  const handleCopyAddress = (addr: string) => {
    if (!navigator.clipboard) return;
    void navigator.clipboard.writeText(addr).then(() => {
      setCopiedAddress(addr);
      window.setTimeout(() => {
        setCopiedAddress((prev) => (prev === addr ? null : prev));
      }, 1800);
    });
  };

  if (!open) return null;

  const anyLoading = connectedAccounts.some(
    (addr) => balancesByAccount[addr.toLowerCase()]?.loading
  );

  return (
    <div
      className="kibo-wallet-overlay-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="kibo-wallet-overlay-title"
      onMouseDown={onClose}
    >
      <div
        className="kibo-wallet-overlay-modal"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="kibo-wallet-overlay-head">
          <h2 id="kibo-wallet-overlay-title" className="kibo-wallet-overlay-title">
            Know your wallet
          </h2>
          <div className="kibo-wallet-overlay-head-actions">
            {connectedAccounts.length > 0 ? (
              <button
                type="button"
                className="btn btn-secondary btn-sm kibo-wallet-refresh-btn"
                disabled={anyLoading}
                aria-label={anyLoading ? "Refreshing balances" : "Refresh balances"}
                title={anyLoading ? "Refreshing balances..." : "Refresh balances"}
                onClick={() => setRefreshTick((n) => n + 1)}
              >
                <svg
                  className={anyLoading ? "kibo-wallet-refresh-icon spinning" : "kibo-wallet-refresh-icon"}
                  width="15"
                  height="15"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.1"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <path d="M21 12a9 9 0 1 1-2.64-6.36" />
                  <polyline points="21 3 21 9 15 9" />
                </svg>
              </button>
            ) : null}
            <button
              type="button"
              className="kibo-modal-close-cross"
              aria-label="Close wallet overview"
              onClick={onClose}
            >
              ✕
            </button>
          </div>
        </div>

        {connectedAccounts.length === 0 ? (
          <div className="kibo-wallet-overlay-empty">
            <p>Wallet is not connected</p>
          </div>
        ) : (
          <>
            <div className="kibo-wallet-overlay-meta">
              <div className="kibo-wallet-overlay-meta-item">
                <span className="kibo-wallet-overlay-meta-label">Wallet</span>
                <strong>{walletName || "Connected wallet"}</strong>
              </div>
              <div className="kibo-wallet-overlay-meta-item">
                <span className="kibo-wallet-overlay-meta-label">Network</span>
                <strong>
                  {formatChainName(chainId)}
                  {chainId !== null ? ` (Chain ${chainId})` : ""}
                </strong>
              </div>
              <div className="kibo-wallet-overlay-meta-item">
                <span className="kibo-wallet-overlay-meta-label">Accounts</span>
                <strong>{connectedAccounts.length}</strong>
              </div>
            </div>

            <div className="kibo-wallet-overlay-accounts">
              {connectedAccounts.map((addr, idx) => {
                const key = addr.toLowerCase();
                const isActive =
                  activeAddress !== null && activeAddress.toLowerCase() === key;
                const balState = balancesByAccount[key];

                return (
                  <article
                    key={addr}
                    className={
                      isActive
                        ? "kibo-wallet-account-card kibo-wallet-account-card-active"
                        : "kibo-wallet-account-card"
                    }
                  >
                    <div className="kibo-wallet-account-head">
                      <div className="kibo-wallet-account-id">
                        <span className="kibo-wallet-account-index">Account {idx + 1}</span>
                      </div>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        aria-label={`Copy address ${addr}`}
                        onClick={() => handleCopyAddress(addr)}
                      >
                        {copiedAddress === addr ? "Copied" : "Copy address"}
                      </button>
                    </div>

                    <code className="kibo-wallet-account-address">{addr}</code>

                    {!balState || balState.loading ? (
                      <p className="kibo-wallet-account-status">Loading balances...</p>
                    ) : balState.error ? (
                      <p className="kibo-wallet-account-error" role="alert">
                        {balState.error}
                      </p>
                    ) : (
                      <div className="kibo-wallet-balance-grid">
                        {balState.native ? (
                          <div className="kibo-wallet-balance-item">
                            <span className="kibo-wallet-balance-symbol">
                              {balState.native.symbol}
                            </span>
                            <span className="kibo-wallet-balance-amount">
                              {balState.native.formatted}
                            </span>
                          </div>
                        ) : null}
                        {balState.tokens.map((tok) => (
                          <div
                            key={tok.symbol}
                            className="kibo-wallet-balance-item"
                            title={tok.name}
                          >
                            <span className="kibo-wallet-balance-symbol">{tok.symbol}</span>
                            <span
                              className={
                                tok.error
                                  ? "kibo-wallet-balance-amount kibo-wallet-balance-unavail"
                                  : "kibo-wallet-balance-amount"
                              }
                            >
                              {tok.formatted !== null ? tok.formatted : tok.error}
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                  </article>
                );
              })}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
