import { useState, type ReactNode } from "react";
import { formatChainName, isSupportedChain, shortenAddress } from "../state";
import type { BridgeConnectionState, DiscoveredWallet } from "../types";
import "./HeaderBar.css";
import { pickWallet, selectableWallets } from "../walletChoice";

export interface HeaderBarProps {
  port: string;
  bridgeStatus: BridgeConnectionState;
  statusMessage: string;
  connectors: DiscoveredWallet[];
  walletName: string;
  /** The connected wallet's id (as listed in `connectors`), if any. */
  activeConnectorId?: string | null;
  address: string | null;
  accounts?: string[];
  chainId: number | null;
  connectError: string | null;
  nextStep: { tone: "info" | "warning" | "ready"; text: string };
  /** Connects (or switches to) a wallet; may resolve when the wallet has answered. */
  onConnectWallet: (connectorId: string) => void | Promise<unknown>;
  /** A request is running: wallet changes wait until it ends. */
  walletLocked?: boolean;
  /** The wallet chosen in Settings, if any. */
  preferredWalletId?: string | null;
  onDisconnectWallet?: () => void;
  onSelectAccount?: (address: string) => void;
  onReconnectBridge: () => void;
  /** Kept for callers; Settings has its own close button, so the panel does not draw one. */
  onClose?: () => void;
  /** True while the browser is offline and the user chose "Continue offline". */
  offline?: boolean;
  /** Reopens the offline explanation overlay when the user clicks the Offline indicator. */
  onShowOfflineInfo?: () => void;
}

type Tone = "ok" | "wait" | "bad" | "off";

function StatusRow({
  label,
  tone,
  value,
  detail,
  action,
}: {
  label: string;
  tone: Tone;
  value: string;
  detail?: string;
  action?: ReactNode;
}) {
  return (
    <div className="wb-row">
      <span className="wb-row-label">{label}</span>
      <span className="wb-row-value">
        <span className={`wb-dot wb-dot-${tone}`} aria-hidden="true" />
        <span className="wb-row-text">{value}</span>
        {detail ? <span className="wb-row-detail">{detail}</span> : null}
      </span>
      {action ? <span className="wb-row-action">{action}</span> : null}
    </div>
  );
}

/** Wallet & Bridge settings: connection status, the active account and wallet actions. */
export function HeaderBar({
  port,
  bridgeStatus,
  statusMessage,
  connectors,
  walletName,
  activeConnectorId = null,
  address,
  accounts = [],
  chainId,
  connectError,
  onConnectWallet,
  preferredWalletId = null,
  onDisconnectWallet,
  onSelectAccount,
  onReconnectBridge,
  offline = false,
  onShowOfflineInfo,
  walletLocked = false,
}: HeaderBarProps) {
  const [copied, setCopied] = useState(false);
  // The wallet picked in the dropdown but not connected yet. Not kept: closing Settings or leaving
  // this tab remounts the panel, so the dropdown shows the connected wallet again.
  const [picked, setPicked] = useState<string | null>(null);
  const [connecting, setConnecting] = useState<string | null>(null);

  const handleCopyAddress = () => {
    if (!address || !navigator.clipboard) return;
    void navigator.clipboard.writeText(address).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    });
  };

  const bridgeTone: Tone =
    bridgeStatus === "connected"
      ? "ok"
      : bridgeStatus === "connecting" || bridgeStatus === "awaiting_wallet"
        ? "wait"
        : "bad";
  const bridgeText =
    bridgeStatus === "connected"
      ? "Connected"
      : bridgeStatus === "awaiting_wallet"
        ? "Waiting for wallet"
        : bridgeStatus === "connecting"
          ? "Connecting…"
          : "Disconnected";

  const wrongChain = address !== null && chainId !== null && !isSupportedChain(chainId);
  const primary = pickWallet(connectors, preferredWalletId) ?? undefined;
  const walletOptions = selectableWallets(connectors);
  const activeId = address ? (walletOptions.find((w) => w.id === activeConnectorId)?.id ?? null) : null;
  const shownWallet =
    (picked && walletOptions.some((w) => w.id === picked) ? picked : null) ?? activeId ?? primary?.id ?? "";
  const shownIsConnected = address !== null && shownWallet === activeId;

  const connectShown = () => {
    if (!shownWallet || shownIsConnected || connecting !== null || walletLocked) return;
    setConnecting(shownWallet);
    void Promise.resolve(onConnectWallet(shownWallet)).finally(() => {
      setConnecting(null);
      setPicked(null);
    });
  };

  return (
    <section className="card wb-card" aria-label="Wallet and bridge">
      {offline ? (
        <div className="wb-offline-bar">
          <button
            type="button"
            className="wb-offline-indicator"
            onClick={onShowOfflineInfo}
            title="You are offline. Local models, Anvil, and your wallet still work. Click for details."
            aria-label="Offline — click for offline details"
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path d="M2 2l20 20" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
              <path
                d="M8.53 16.11a6 6 0 0 1 6.95 0"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
              <path
                d="M5 12.55a10.94 10.94 0 0 1 5.17-2.39"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
              <path
                d="M14.2 10.22a10.94 10.94 0 0 1 4.8 2.33"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
              <circle cx="12" cy="20" r="1.2" fill="currentColor" />
            </svg>
            <span>Offline</span>
          </button>
        </div>
      ) : null}
      <div className="wb-status">
        <StatusRow label="Bridge" tone={bridgeTone} value={bridgeText} detail={`127.0.0.1:${port}`} />
        <StatusRow
          label="Wallet"
          tone={address ? "ok" : "off"}
          value={address ? walletName || "Wallet" : "Not connected"}
          detail={address ? shortenAddress(address) : undefined}
          action={
            address ? (
              <button
                type="button"
                className="wb-link-btn"
                title={address}
                aria-label={`Copy full address ${address}`}
                onClick={handleCopyAddress}
              >
                {copied ? "Copied" : "Copy"}
              </button>
            ) : undefined
          }
        />
        <StatusRow
          label="Network"
          tone={chainId === null ? "off" : wrongChain ? "bad" : "ok"}
          value={chainId === null ? "Unknown" : formatChainName(chainId)}
          detail={wrongChain ? "not supported" : undefined}
        />
      </div>

      {(() => {
        const actions = (
          <div className="wb-actions">
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => window.location.reload()}>
              Reload page
            </button>
            {bridgeStatus === "disconnected" ? (
              <button type="button" className="btn btn-secondary btn-sm" onClick={onReconnectBridge}>
                Reconnect bridge
              </button>
            ) : null}
            {address && onDisconnectWallet ? (
              <button type="button" className="btn btn-danger btn-sm" onClick={onDisconnectWallet}>
                Disconnect wallet
              </button>
            ) : null}
          </div>
        );

        const hasAccountSelect = Boolean(address && accounts.length > 0 && onSelectAccount);

        const walletPicker =
          walletOptions.length > 0 ? (
            <div className="wb-field">
              <label className="wb-field-label" htmlFor="wallet-choice-select">
                Browser wallet
              </label>
              <div className="wb-wallet-row">
                <select
                  id="wallet-choice-select"
                  className="wb-select wb-wallet-select"
                  value={shownWallet}
                  disabled={connecting !== null || walletLocked}
                  onChange={(e) => setPicked(e.target.value)}
                >
                  {walletOptions.map((w) => (
                    <option key={w.id} value={w.id}>
                      {w.id === activeId ? `${w.name} (connected)` : w.name}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className="btn btn-primary wb-wallet-connect"
                  disabled={shownIsConnected || connecting !== null || walletLocked}
                  onClick={connectShown}
                >
                  {connecting !== null ? "Connecting…" : shownIsConnected ? "Connected" : "Connect"}
                </button>
              </div>
              <span className="wb-field-note">
                {walletLocked
                  ? "Wait for the current request to finish before changing wallets."
                  : `${walletOptions.length === 1 ? "1 wallet" : `${walletOptions.length} wallets`} found in this browser. Pick one and press Connect; your wallet asks you to approve, and the one you connect is used next time. Added a wallet extension just now? Reload this page.`}
              </span>
            </div>
          ) : null;

        return (
          <>
            {walletPicker}
            {hasAccountSelect ? (
              <div className="wb-field">
                <label className="wb-field-label" htmlFor="wallet-account-select">
                  Active account
                </label>
                <div className="wb-account-row">
                  <select
                    id="wallet-account-select"
                    className="wb-select"
                    value={address ?? ""}
                    disabled={accounts.length <= 1}
                    onChange={(e) => onSelectAccount?.(e.target.value)}
                  >
                    {accounts.map((acct, idx) => (
                      <option key={acct} value={acct} title={acct}>
                        Account {idx + 1} · {shortenAddress(acct)}
                      </option>
                    ))}
                  </select>
                  {actions}
                </div>
                {accounts.length <= 1 ? (
                  <span className="wb-field-note">
                    Only one account is shared with this app. Allow more accounts in your wallet to switch here.
                  </span>
                ) : null}
              </div>
            ) : null}

            {connectors.length === 0 ? (
              <p className="wb-field-note">No browser wallet found yet. Open your wallet extension, then click Reload page.</p>
            ) : null}

            {connectError ? (
              <p className="inline-error" role="alert">
                {connectError}
              </p>
            ) : null}

            {statusMessage && bridgeStatus !== "connected" ? <p className="wb-field-note">{statusMessage}</p> : null}

            {!hasAccountSelect ? actions : null}
          </>
        );
      })()}
    </section>
  );
}
