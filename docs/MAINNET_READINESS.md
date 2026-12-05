# Ethereum mainnet readiness

Kibo now offers **Mainnet (chain 1)** next to Anvil (31337) and Sepolia (11155111). This note lists what
was changed so the app runs on mainnet, and what still assumes a test network or is unsafe with real money.

Checked on chain through PublicNode mainnet (`eth_getCode`, no key): WETH, USDC, USDT, DAI,
Uniswap V2 Router02, SushiSwap V2 Router02, Aave V3 Pool, Uniswap Universal Router, Permit2 and the ENS
registry all have code at the addresses the app uses. `eth_getProof` works at `latest` on that node, and the
Nimbus mainnet beacon API answers (`/eth/v1/beacon/genesis`). Nothing was signed or sent on mainnet, and
Helios was not started against mainnet.

## Fixed in this change

| Area | What changed | Where |
|---|---|---|
| Network switch (Settings) | Three-way Anvil / Sepolia / Mainnet switch, same `planner-mode-switch` style | `source/web/src/components/NetworkToggle.tsx:7`, `source/web/src/styles.css` (`.planner-mode-switch-3`) |
| Welcome setup | Network step has a third `kibo-onboard-option` card, "Mainnet / Real money", with a three-column grid | `source/web/src/components/WelcomeWizard.tsx:5,99`, `styles.css` (`.kibo-onboard-options-3`) |
| Wallet switch | `switchNetwork` accepts chain 1 and has its own error text | `source/web/src/bridge.ts:2360` |
| Supported chains | Page treats chain 1 as supported (no "switch your wallet" block) | `source/web/src/state.ts:24`, `source/web/src/App.tsx:565` |
| Mainnet address book | Chain 1 never falls back to the default book (Anvil's public test-key accounts, which anyone can drain on mainnet). Without a `"1"` entry mainnet starts with an empty book | `source/src/access_layer/app/session.py:2353` |
| Auto-approve | No step is auto-approved on chain 1: caps and auto-approve limits are one table for all networks and are sized for test ETH (0.05 ETH / 50 USDC by default) | `source/src/access_layer/policy/auto_approve.py:154` |
| App info / help text | "Testnet only" wording updated; network type says "Ethereum mainnet (real money)"; faucet hints say faucets are Sepolia only | `source/src/access_layer/app/app_info.py:57,222,382,450,574`, `source/web/src/helpContent.ts` |
| Error text | `no_contract_code` names Mainnet as a place where approve and swap work | `source/src/access_layer/tools/base.py:188` |
| Node names | `ethereum-rpc.publicnode.com` shown as PublicNode | `source/src/access_layer/app/display_names.py` |
| Built-in mainnet defaults | Settings or a settings vault with no chain-1 entries still get a Mainnet node, Mainnet exchanges and (with `allow_http`) a Helios consensus node | `source/src/access_layer/app/session.py` `_with_mainnet_defaults` |
| Wrong-network node | A request whose page-selected node is for another network uses the wallet network's node; the page corrects its picker on send | `app/session.py` `_rpc_option_for_chain`, `web/src/App.tsx` `submitPromptNow` |
| Settings (local file only, **not committed**) | Mainnet RPC options (PublicNode, Ankr, dRPC), Helios consensus RPC for chain 1, `address_books["1"]`, and the Uniswap V2 / SushiSwap V2 exchange options moved from chain 31337 to chain 1 (chain 1 also serves the Anvil fork, `session.py:1605`) | `source/examples/app_settings.json` |

Already correct for chain 1 before this change (no edit needed): built-in mainnet token list
(`core/tokens.py` `_MAINNET`, USDC permit domain "USD Coin" v2, USDT reset-to-zero), mainnet spender table
(`tools/base.py` `DEFAULT_SPENDERS_BY_CHAIN[1]`), Helios network name (`app/helios.py:42`), Etherscan links
(`app/display_names.py` `_EXPLORER_TX_BASE`, `web/src/state.ts` `explorerTxUrl`), ENS registry (same address on
mainnet), wallet-side token list (`web/src/components/WalletOverlay.tsx`), EIP-1559 fee estimate from the node
(`dag/preview_state.py`), and chain-id checks on permits and RPC (`policy/_verify.py`, `runner/run.py`).

## Still open: blocks or weakens real mainnet use

(Item 1 was fixed after the first pass; it is kept for reference.)

1. **Mainnet node entries are built-in defaults.** A settings file (or encrypted settings vault) with
   `rpc_options` but no chain-1 entry gets PublicNode (Mainnet), its Anvil routers moved to chain 1, and,
   where `helios.allow_http` is on, the Nimbus mainnet consensus node (`app/session.py`
   `_with_mainnet_defaults`). Entries in the settings themselves always win. Ankr and dRPC mainnet are only in
   the local settings file; add them to the shipped settings if they should be offered by default.
2. **Caps are not per network.** `PolicyConfig` (`source/src/access_layer/core/policy_config.py:63`) has one
   `caps` / `auto_approve_limit` table for every chain, loaded once (`app/session.py:2354`). The default policy
   (1 ETH / 500 USDC per request) was sized for test funds; on mainnet that is real money. Auto-approve is now
   off on mainnet, but caps still need a per-chain table (or a mainnet policy file) before real use.
3. **Helios on mainnet is not hardened.** The consensus RPC is a public Nimbus beacon API over plain HTTP
   (`helios.allow_http: true`) and `checkpoint["1"]` is `null`, so Helios trusts whatever checkpoint that
   endpoint hands it. For real money use an HTTPS consensus endpoint and pin a recent finalized checkpoint.
   Helios has not been run against mainnet here. Verification is also off by default (`page_defaults.rpc_verify`).
4. **No MEV protection.** Swaps go through Uniswap/SushiSwap V2 via the public mempool with a 50 bps default
   and 100 bps max slippage (`policy.json`, `core/policy_config.py:68`) and a 600 s deadline
   (`tools/base.py:50`). That is fine on Sepolia; on mainnet these swaps can be sandwiched up to the slippage
   bound. A private-mempool RPC in the wallet, or a tighter default, is advised.
5. **Universal Router address is the old deployment.** `UNISWAP_UNIVERSAL_ROUTER` (`tools/base.py:47`) is the
   v1.2 router; it has code on mainnet, and Kibo only approves it as a spender, but Uniswap's current router is
   a different address. Check before approving it with real tokens.
6. **Untested on real funds.** The attack suite (`tests/bench/attack_suite_v1`) and planner bench (`tests/bench`) ran on
   Anvil and Sepolia only. No mainnet transaction has been signed end to end (wallet receipt, Helios receipt
   check, Etherscan link) with this build.
7. **Tor reachability not checked.** PublicNode mainnet was checked without Tor; whether it blocks Tor exits
   (as Pocket does on Sepolia) is unknown. Ankr and dRPC mainnet need API keys and were not checked.
8. **Other networks still use the Anvil test-key book.** Any chain without an `address_books` entry other than
   mainnet (e.g. Holesky) still falls back to `address_book.json` (`app/session.py` `_address_book_for`). Only
   Anvil, Sepolia and Mainnet are selectable, so this is reachable only by switching networks in the wallet.
9. **Minor.** `EXPECTED_CHAIN_ID = 31337` (`web/src/state.ts:22`) is an unused leftover; the fee floor
   `MIN_MAX_FEE_PER_GAS_WEI = 3 gwei` (`dag/preview_state.py:82`) was tuned on Sepolia and only raises the
   whole-balance reserve, which is safe on mainnet.
