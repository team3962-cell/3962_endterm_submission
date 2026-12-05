import type { CloudSetupState } from "../types";

export interface NetworkPanelProps {
  setup: CloudSetupState | null;
  disabled: boolean;
  onChange: (change: {
    networkMode?: "tor" | "direct";
    ownIpFallback?: "ask" | "never";
  }) => boolean;
}

/** Outbound network routing (Tor vs own IP) and fallback policy. Saves at once. */
export function NetworkPanel({ setup, disabled, onChange }: NetworkPanelProps) {
  const net = setup?.network;
  const mode: "tor" | "direct" = net?.mode === "direct" ? "direct" : "tor";
  const ownIpFallback: "ask" | "never" = net?.ownIpFallback === "never" ? "never" : "ask";
  const isDisabled = disabled || !setup;

  const options: { value: "tor" | "direct"; label: string }[] = [
    { value: "tor", label: "Send everything through Tor" },
    { value: "direct", label: "Use my own IP" },
  ];

  const torStatusText =
    net?.torOk === true
      ? `Tor: ${net.torDetail || "connected (exit IP is a Tor exit)"}`
      : net?.torOk === false
        ? net.torDetail && net.torDetail.includes("PySocks")
          ? `Tor: ${net.torDetail}`
          : `Tor: ${net.torDetail ?? ""} — start Tor (for example \`sudo systemctl start tor\`, or keep Tor Browser open and use port 9150)`
        : "Tor: checking…";

  return (
    <section className="card setup-card planner-mode-card" aria-labelledby="network-panel-title">
      <h3 id="network-panel-title" className="planner-mode-title">
        Network
      </h3>
      <div className="planner-mode-switch" role="radiogroup" aria-labelledby="network-panel-title">
        {options.map((o) => (
          <button
            key={o.value}
            type="button"
            role="radio"
            aria-checked={mode === o.value}
            className={mode === o.value ? "planner-mode-btn is-active" : "planner-mode-btn"}
            disabled={isDisabled}
            onClick={() => {
              if (o.value !== mode) onChange({ networkMode: o.value });
            }}
          >
            {o.label}
          </button>
        ))}
      </div>
      {mode === "tor" ? (
        <>
          <p className="setup-note">{torStatusText}</p>
          <label className="setup-field" htmlFor="network-own-ip-fallback">
            <span>When a site blocks Tor</span>
            <select
              id="network-own-ip-fallback"
              name="networkOwnIpFallback"
              value={ownIpFallback}
              disabled={isDisabled}
              onChange={(e) =>
                onChange({ ownIpFallback: e.target.value === "never" ? "never" : "ask" })
              }
            >
              <option value="ask">
                Ask me before using my IP for a prompt (recommended)
              </option>
              <option value="never">Never use my IP (the step fails)</option>
            </select>
          </label>
        </>
      ) : null}
      <p className="setup-note">
        Your wallet is not routed by this app: signing, broadcasting and, with transaction tracking
        set to your wallet, receipts go through your wallet&apos;s own node (for MetaMask, Infura by
        default) from your browser. For full IP privacy, point your wallet at a custom RPC that goes
        through Tor, or use a Tor-routed browser profile. The local model and Anvil stay on this computer and
        never use Tor. Tor adds a few seconds to each cloud, search and RPC request.
      </p>
    </section>
  );
}
