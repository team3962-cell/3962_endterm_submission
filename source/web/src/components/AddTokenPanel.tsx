import { useEffect, useRef, useState, type FormEvent } from "react";
import { chainDisplayName, explainTokenError, explorerTokenUrl } from "../state";
import type {
  AddTokenSetupPayload,
  LookedUpToken,
  TokenLookupResult,
} from "../types";
import "./AddTokenPanel.css";

export interface AddTokenPanelProps {
  bridgeReady: boolean;
  runActive: boolean;
  walletConnected: boolean;
  /** The connected wallet's name (Rabby, MetaMask, ...), for the "Also add to ..." button. */
  walletName?: string;
  chainId: number | null;
  setupNotice: { ok: boolean; message: string; code?: string } | null;
  onLookupToken: (chainId: number, address: string) => Promise<TokenLookupResult>;
  onAddToken: (payload: AddTokenSetupPayload) => boolean;
  onWatchAsset: (asset: {
    address: string;
    symbol: string;
    decimals: number;
  }) => Promise<string | null>;
}

const ETH_ADDR_RE = /^0x[0-9a-fA-F]{40}$/;

export function AddTokenPanel({
  bridgeReady,
  runActive,
  walletConnected,
  walletName = "",
  chainId,
  setupNotice,
  onLookupToken,
  onAddToken,
  onWatchAsset,
}: AddTokenPanelProps) {
  const [addressInput, setAddressInput] = useState("");
  const [lookingUp, setLookingUp] = useState(false);
  const [adding, setAdding] = useState(false);
  const [lookedUp, setLookedUp] = useState<LookedUpToken | null>(null);
  const [recentlyAdded, setRecentlyAdded] = useState<LookedUpToken | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copiedAddr, setCopiedAddr] = useState(false);
  const [watchingAsset, setWatchingAsset] = useState(false);
  const [watchResult, setWatchResult] = useState<{ ok: boolean; text: string } | null>(null);

  const pendingAddRef = useRef<LookedUpToken | null>(null);
  const lookupGenRef = useRef(0);

  // Clear preview / post-add state if the wallet switches networks or disconnects.
  useEffect(() => {
    lookupGenRef.current += 1;
    pendingAddRef.current = null;
    setLookingUp(false);
    setAdding(false);
    setLookedUp(null);
    setRecentlyAdded(null);
    setError(null);
    setCopiedAddr(false);
    setWatchResult(null);
  }, [chainId, walletConnected]);

  // Listen for setup_result after sending add_token.
  useEffect(() => {
    if (!setupNotice || !pendingAddRef.current) return;
    const target = pendingAddRef.current;
    pendingAddRef.current = null;
    setAdding(false);
    if (setupNotice.ok) {
      setRecentlyAdded(target);
      setLookedUp(null);
      setAddressInput("");
      setError(null);
      setWatchResult(null);
    } else {
      setError(explainTokenError(setupNotice.code, setupNotice.message));
    }
  }, [setupNotice]);

  const canUse = walletConnected && chainId !== null && bridgeReady && !runActive;
  const networkName = chainId !== null ? chainDisplayName(chainId) : null;
  const headingText =
    walletConnected && networkName
      ? `Add a token on ${networkName}`
      : "Add a token";

  const handleLookup = async (event: FormEvent) => {
    event.preventDefault();
    if (!canUse || chainId === null || lookingUp || adding) return;

    const trimmed = addressInput.trim();
    if (!ETH_ADDR_RE.test(trimmed)) {
      setError(explainTokenError("bad_address"));
      setLookedUp(null);
      return;
    }

    const gen = ++lookupGenRef.current;
    setLookingUp(true);
    setError(null);
    setLookedUp(null);
    setRecentlyAdded(null);
    setWatchResult(null);
    setCopiedAddr(false);

    const res = await onLookupToken(chainId, trimmed);
    if (lookupGenRef.current !== gen) return;
    setLookingUp(false);

    if (!res.ok || !res.token) {
      setError(explainTokenError(res.code, res.message));
      return;
    }
    setLookedUp(res.token);
  };

  const handleConfirmAdd = () => {
    if (!lookedUp || !canUse || adding) return;
    const sent = onAddToken({
      chainId: lookedUp.chainId,
      address: lookedUp.address,
      symbol: lookedUp.symbol,
      decimals: lookedUp.decimals,
    });
    if (!sent) {
      setError(explainTokenError("disconnected"));
      return;
    }
    pendingAddRef.current = lookedUp;
    setAdding(true);
    setError(null);
  };

  const handleCancelPreview = () => {
    pendingAddRef.current = null;
    setAdding(false);
    setLookedUp(null);
    setError(null);
    setCopiedAddr(false);
  };

  const handleCopyAddress = (addr: string) => {
    if (!navigator.clipboard) return;
    void navigator.clipboard.writeText(addr).then(() => {
      setCopiedAddr(true);
      window.setTimeout(() => setCopiedAddr(false), 1800);
    });
  };

  const handleWatchAsset = async () => {
    if (!recentlyAdded || watchingAsset || !walletConnected) return;
    setWatchingAsset(true);
    setWatchResult(null);
    const err = await onWatchAsset({
      address: recentlyAdded.address,
      symbol: recentlyAdded.symbol,
      decimals: recentlyAdded.decimals,
    });
    setWatchingAsset(false);
    if (err === null) {
      setWatchResult({ ok: true, text: `${recentlyAdded.symbol} was added to your wallet.` });
    } else {
      setWatchResult({ ok: false, text: err });
    }
  };

  const etherscanUrl = lookedUp ? explorerTokenUrl(lookedUp.address, lookedUp.chainId) : null;

  return (
    <div className="kibo-add-token-panel" aria-label="Add ERC-20 token">
      <div className="kibo-add-token-head">
        <label className="kibo-add-token-title" htmlFor="add-token-contract-address">
          {headingText}
        </label>
      </div>

      {!walletConnected || chainId === null ? (
        <p className="kibo-add-token-note">
          Connect a wallet to add tokens for its network
        </p>
      ) : runActive ? (
        <p className="kibo-add-token-note">
          Tokens cannot be added while a run is active.
        </p>
      ) : !bridgeReady ? (
        <p className="kibo-add-token-note">
          The bridge is not connected. Start the app to add tokens.
        </p>
      ) : null}

      <form className="kibo-add-token-lookup-row" onSubmit={(e) => void handleLookup(e)}>
        <input
          id="add-token-contract-address"
          name="addTokenContractAddress"
          type="text"
          className="kibo-add-token-input mono"
          placeholder="Token contract address (0x…)"
          aria-label="Token contract address (0x…)"
          value={addressInput}
          onChange={(e) => {
            setAddressInput(e.target.value);
            if (error) setError(null);
          }}
          disabled={!canUse || lookingUp || adding}
          maxLength={66}
          autoComplete="off"
          spellCheck={false}
        />
        <button
          type="submit"
          className="btn btn-secondary btn-sm kibo-add-token-lookup-btn"
          disabled={!canUse || lookingUp || adding || addressInput.trim().length === 0}
        >
          {lookingUp ? "Looking up..." : "Look up"}
        </button>
      </form>

      {error ? (
        <div className="kibo-add-token-error" role="alert">
          {error}
        </div>
      ) : null}

      {lookedUp ? (
        <div className="kibo-add-token-confirm" role="region" aria-label="Token details">
          <div className="kibo-add-token-meta">
            <div className="kibo-add-token-meta-row">
              <span className="kibo-add-token-meta-label">Symbol</span>
              <strong className="kibo-add-token-meta-val">{lookedUp.symbol}</strong>
            </div>
            <div className="kibo-add-token-meta-row">
              <span className="kibo-add-token-meta-label">Name</span>
              <span className="kibo-add-token-meta-val">{lookedUp.name}</span>
            </div>
            <div className="kibo-add-token-meta-row">
              <span className="kibo-add-token-meta-label">Decimals</span>
              <span className="kibo-add-token-meta-val">{lookedUp.decimals}</span>
            </div>
            <div className="kibo-add-token-meta-row kibo-add-token-addr-row">
              <span className="kibo-add-token-meta-label">Contract</span>
              <div className="kibo-add-token-addr-wrap">
                <code className="kibo-add-token-addr">{lookedUp.address}</code>
                <div className="kibo-add-token-addr-actions">
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={() => handleCopyAddress(lookedUp.address)}
                  >
                    {copiedAddr ? "Copied" : "Copy"}
                  </button>
                  {etherscanUrl ? (
                    <a
                      href={etherscanUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="btn btn-ghost btn-sm"
                    >
                      View on Etherscan
                    </a>
                  ) : null}
                </div>
              </div>
            </div>
          </div>

          <p className="kibo-add-token-warning" role="note">
            Anyone can create a token with any name. Check this address with the project before adding.
          </p>

          <div className="kibo-add-token-actions">
            <button
              type="button"
              className="btn btn-primary btn-sm"
              disabled={!canUse || adding}
              onClick={handleConfirmAdd}
            >
              {adding ? "Adding..." : "Add token"}
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              disabled={adding}
              onClick={handleCancelPreview}
            >
              Cancel
            </button>
          </div>
        </div>
      ) : null}

      {recentlyAdded ? (
        <div className="kibo-add-token-added" role="status" aria-live="polite">
          <div className="kibo-add-token-added-text">
            <strong>{recentlyAdded.symbol}</strong> ({recentlyAdded.name}) added on{" "}
            {chainDisplayName(recentlyAdded.chainId)}. Set a cap below before using this token.
          </div>
          <div className="kibo-add-token-actions">
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              disabled={watchingAsset || !walletConnected}
              onClick={() => void handleWatchAsset()}
            >
              {watchingAsset ? "Waiting for wallet..." : `Also add to ${walletName || "your wallet"}`}
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => {
                setRecentlyAdded(null);
                setWatchResult(null);
              }}
            >
              Dismiss
            </button>
          </div>
          {watchResult ? (
            <p
              className={
                watchResult.ok
                  ? "kibo-add-token-watch-ok"
                  : "kibo-add-token-watch-err"
              }
            >
              {watchResult.text}
            </p>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
