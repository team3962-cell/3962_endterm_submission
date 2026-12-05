import type { DiscoveredWallet } from "./types";

/**
 * Which browser wallet the page connects to when several are installed.
 *
 * Wallets announce themselves to the page (EIP-6963); without a choice the page took the first one,
 * so with Rabby and MetaMask both installed you could not pick. The choice is saved with the other
 * remembered choices in the app's settings file (page_defaults.wallet), not in browser storage.
 */

/** The wallets the browser announced (named ones), or the generic browser wallet if that is all. */
export function selectableWallets(connectors: DiscoveredWallet[]): DiscoveredWallet[] {
  const named = connectors.filter((c) => c.id !== "injected");
  return named.length > 0 ? named : connectors;
}

/** The wallet to connect to: the chosen one when it is installed, otherwise the first one found. */
export function pickWallet(connectors: DiscoveredWallet[], preferredId: string | null | undefined): DiscoveredWallet | null {
  const options = selectableWallets(connectors);
  return (preferredId ? options.find((c) => c.id === preferredId) : undefined) ?? options[0] ?? null;
}
