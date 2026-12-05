import type { ReceiptSource } from "../bridge";
import type { CloudSetupState } from "../types";

export interface TxTrackingPanelProps {
  setup: CloudSetupState | null;
  disabled: boolean;
  onChange: (source: ReceiptSource) => boolean;
}

/** Where the page watches a sent transaction until it is mined. Saved in the settings file. */
export function TxTrackingPanel({ setup, disabled, onChange }: TxTrackingPanelProps) {
  const source: ReceiptSource = setup?.receiptSource === "public" ? "public" : "wallet";
  return (
    <section className="card setup-card" aria-labelledby="tx-tracking-panel-title">
      <h2 id="tx-tracking-panel-title" className="kibo-static-card-title">
        Transaction tracking
      </h2>
      <label className="setup-field" htmlFor="tx-tracking-select">
        <span>Watch sent transactions through</span>
        <select
          id="tx-tracking-select"
          name="txTrackingSource"
          value={source}
          disabled={disabled || !setup}
          onChange={(e) => onChange(e.target.value === "public" ? "public" : "wallet")}
        >
          <option value="wallet">Your wallet&apos;s own node (recommended)</option>
          <option value="public">Public RPC for the network</option>
        </select>
      </label>
      <p className="setup-note">
        After you approve in your wallet, the app waits for the transaction to be mined. Watching through your
        wallet&apos;s own node shows the result as soon as your wallet shows it confirmed; a public RPC may see it
        later. If the wallet&apos;s node fails, the public RPC is used. Checked every second.
      </p>
    </section>
  );
}
