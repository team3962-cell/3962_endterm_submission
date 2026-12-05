import { useState } from "react";
import { WarnCard } from "./WarnCard";

const NETWORKS: ReadonlyArray<{ chainId: number; label: string; hint: string }> = [
  { chainId: 31337, label: "Anvil", hint: "Local Anvil test chain (127.0.0.1:8545)" },
  { chainId: 11155111, label: "Sepolia", hint: "Sepolia testnet" },
  { chainId: 1, label: "Mainnet", hint: "Ethereum mainnet: real ETH, real money" },
];

export interface NetworkToggleProps {
  chainId: number | null;
  /** No wallet connected: the switch is shown but cannot be used. */
  walletConnected: boolean;
  disabled: boolean;
  onSwitch: (chainId: number) => Promise<string | null>;
}

/**
 * Anvil / Sepolia / Mainnet switch (Settings -> Providers & Toolchain). It switches the wallet's network at once
 * (MetaMask keeps it), so it is not part of Save; the RPC node and exchange follow the wallet's chain.
 */
export function NetworkToggle({ chainId, walletConnected, disabled, onSwitch }: NetworkToggleProps) {
  const [pending, setPending] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const locked = disabled || !walletConnected || pending !== null;

  const pick = (target: number) => {
    if (locked || target === chainId) return;
    setPending(target);
    setError(null);
    void onSwitch(target).then((msg) => {
      setPending(null);
      setError(msg);
    });
  };

  return (
    <section className="card setup-card planner-mode-card" aria-labelledby="chain-toggle-title">
      <div className="planner-mode-group">
        <div className="planner-mode-group-inline">
          <h3 id="chain-toggle-title" className="planner-mode-title">
            Chain:
          </h3>
          <div className="planner-mode-switch planner-mode-switch-3" role="radiogroup" aria-labelledby="chain-toggle-title">
            {NETWORKS.map((n) => {
              const active = chainId === n.chainId;
              return (
                <button
                  key={n.chainId}
                  type="button"
                  role="radio"
                  aria-checked={active}
                  className={active ? "planner-mode-btn is-active" : "planner-mode-btn"}
                  disabled={locked && !active}
                  title={n.hint}
                  onClick={() => pick(n.chainId)}
                >
                  {pending === n.chainId ? "Switching..." : n.label}
                </button>
              );
            })}
          </div>
        </div>
        {error ? (
          <WarnCard role="status" title="Could not switch the chain" onDismiss={() => setError(null)}>
            {error}
          </WarnCard>
        ) : null}
      </div>
    </section>
  );
}
