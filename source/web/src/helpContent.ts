// Content of Settings -> Help. Plain data so the page can search it.
//
// Answer blocks: a string is a paragraph; { steps } is a numbered list; { list } is a bullet list;
// { code } is a command to copy. Inside text, `code` and **bold** are formatted.
// Every fact here is checked against the app (limits, labels, messages). When the app changes,
// change this file too.

import type { SettingsCategory } from "./components/SettingsCenter";

export type HelpBlock = string | { steps: string[] } | { list: string[] } | { code: string };

export interface HelpLink {
  category: SettingsCategory;
  label: string;
}

export interface HelpItem {
  id: string;
  q: string;
  a: HelpBlock[];
  /** Extra words people may search for that are not in the question or answer. */
  keywords?: string;
  link?: HelpLink;
}

export interface HelpSection {
  id: string;
  title: string;
  blurb: string;
  items: HelpItem[];
}

export interface HelpMessage {
  /** What the page shows (shortened). */
  message: string;
  fix: string;
  link?: HelpLink;
}

const OPEN_WALLET: HelpLink = { category: "wallet", label: "Open Wallet & Bridge" };
const OPEN_PROVIDERS: HelpLink = { category: "providers", label: "Open Providers & Toolchain" };
const OPEN_BOOK: HelpLink = { category: "address_book", label: "Open Address book" };
const OPEN_BLOCKLIST: HelpLink = { category: "blocklist", label: "Open Blocklist" };
const OPEN_CAPS: HelpLink = { category: "tokens", label: "Open Per-Token Caps" };
const OPEN_SIGNING: HelpLink = { category: "signing", label: "Open Signing & Approvals" };
const OPEN_AI: HelpLink = { category: "ai", label: "Open AI Model Engine" };
const OPEN_SEARCH: HelpLink = { category: "search", label: "Open Web Search" };

export const HELP_SECTIONS: HelpSection[] = [
  {
    id: "start",
    title: "Getting started",
    blurb: "Start the app, set your PIN, connect a wallet and send a first request.",
    items: [
      {
        id: "what-is",
        q: "What does this app do?",
        a: [
          "You type what you want in plain words, for example \"send 0.01 ETH to Alice\". An AI model turns it into a plan of steps, the app checks that plan against your request and your spending limits, and every step that moves money is signed by **you in your own browser wallet**.",
          "The app never holds your keys and never signs anything itself. Names, amounts and addresses are replaced with placeholders before any AI model sees your request.",
        ],
        keywords: "about kibo access layer overview purpose",
      },
      {
        id: "start-app",
        q: "How do I start the app?",
        a: [
          "Open a terminal in the project folder and start these, each in its own terminal. Keep them running while you use the app.",
          {
            steps: [
              "**Local AI model** (only if the planner is set to Local): start `llama-server` on `127.0.0.1:8080` with a context of at least 16,384 tokens (32,768 recommended).",
              "**Local test chain** (only for Anvil): `~/.foundry/bin/anvil`",
              "**The page**: `npm --prefix source/web run dev`",
              "**The app**: `PYTHONPATH=source/src .venv/bin/python -m access_layer.app --settings source/examples/app_settings.json`",
            ],
          },
          "On Windows (PowerShell), the test chain is `~/.foundry/bin/anvil.exe` and the app is `$env:PYTHONPATH = \"source/src\"; .venv\\Scripts\\python.exe -m access_layer.app --settings source/examples/app_settings.json`.",
          "Then open **http://127.0.0.1:5173** in your browser, in one tab only.",
        ],
        keywords: "run launch terminal commands install open page localhost 5173",
      },
      {
        id: "pin",
        q: "What is the PIN and when do I set it?",
        a: [
          "The 6-digit PIN locks the app. On the very first start the page asks you to choose one: do this straight away, because until a PIN is set, whoever opens the page first sets it.",
          "The PIN itself is never stored. Only a salted hash is kept, in your computer's keystore (Credential Manager, Keychain or Secret Service).",
        ],
        keywords: "pincode password lock login unlock",
      },
      {
        id: "connect-wallet",
        q: "How do I connect my wallet?",
        a: [
          {
            steps: [
              "Open **Settings → Wallet & Bridge**.",
              "Under **Browser wallet**, pick your wallet from the dropdown and press **Connect**.",
              "Approve the request in your wallet's window.",
            ],
          },
          "The wallet you connect is remembered, and the page connects to it after your PIN next time. Any extension wallet that supports wallet discovery (EIP-6963) appears in the list: tested with MetaMask, Rabby, Rainbow, Coinbase Wallet, OKX Wallet and Enkrypt.",
        ],
        keywords: "metamask rabby rainbow coinbase okx enkrypt extension link connect switch",
        link: OPEN_WALLET,
      },
      {
        id: "networks",
        q: "Which networks can I use, and how do I switch?",
        a: [
          "Three networks are supported: **Anvil** (a local test chain on this computer, chain id `31337`), **Sepolia** (the public Ethereum test network, chain id `11155111`) and **Mainnet** (Ethereum mainnet, chain id `1`). On Mainnet every transfer, swap and approval moves real money and cannot be undone: try a request on Sepolia first, and check the spending caps in Settings before you switch.",
          "Switch in **Settings → Providers & Toolchain → Chain**. Your wallet switches straight away and asks you to approve.",
        ],
        keywords: "chain sepolia anvil testnet mainnet switch network chain id",
        link: OPEN_PROVIDERS,
      },
      {
        id: "anvil-wallet",
        q: "How do I add Anvil to my wallet?",
        a: [
          "Add a custom network in your wallet with these values:",
          {
            list: [
              "Network name: `Anvil`",
              "RPC URL: `http://127.0.0.1:8545`",
              "Chain id: `31337`",
              "Currency symbol: `ETH`",
            ],
          },
          "Anvil must be running for this network to answer. Its test accounts are public test keys: never use them on a real network.",
        ],
        keywords: "custom network rpc 8545 localhost add network",
      },
      {
        id: "first-request",
        q: "What should I try first?",
        a: [
          "Good first requests:",
          {
            list: [
              "`What is my ETH balance?`",
              "`Send 0.01 ETH to Alice` (Alice is in the example address book)",
              "`What is the exchange rate of ETH to USDC?`",
            ],
          },
          "Turn on **Preview only** next to the message box to see the whole plan and every approval card without contacting your wallet.",
        ],
        keywords: "example try demo sample request",
      },
    ],
  },
  {
    id: "requests",
    title: "Writing requests",
    blurb: "What you can ask, file attachments, and the app's limits.",
    items: [
      {
        id: "what-can-i-ask",
        q: "What can I ask it to do?",
        a: [
          {
            list: [
              "**Send** ETH or a token to an address or a contact.",
              "**Swap** tokens (Uniswap V2 or SushiSwap V2), or swap and send the result to someone.",
              "**Approve, permit or revoke** a token allowance for a known protocol, including Permit2.",
              "**List** the approvals your account has given.",
              "**Check** balances, allowances, Permit2 allowances and exchange rates.",
              "**Look up** a contact in your address book, or an `.eth` name.",
              "**Read** an attached invoice or document and use a value from it.",
              "**Search the web** for a fact, and **calculate** amounts exactly: add, subtract, multiply, divide and raise to a power (for example 5% growth over 12 months is `1.05 ^ 12`).",
            ],
          },
          "It can also use conditions, for example \"if my USDC balance is above 50, send 10 to Bob\".",
        ],
        keywords: "features tools capabilities send swap approve revoke permit2 balance allowance",
      },
      {
        id: "limits",
        q: "What are the limits on a request?",
        a: [
          {
            list: [
              "Up to **4,000 characters** of text, with as many pasted blocks as fit in that.",
              "Up to **2 attached files**, each up to **15 MB**.",
              "File types: `.txt`, `.csv`, `.pdf`, `.png`, `.jpg`/`.jpeg`. Markdown (`.md`) files are refused.",
              "PDFs of at most **30 pages**.",
              "At most **5 clarifying questions** per request; each answer up to 500 characters.",
            ],
          },
        ],
        keywords: "maximum size characters attachments files pages length too long",
      },
      {
        id: "attachments",
        q: "How are attached files and pasted text used?",
        a: [
          "Attached files are treated as **data, never as instructions**. The planner never reads their text: a separate reader pulls out only the value a step needs (an amount, an address) and checks it really appears in the visible text.",
          "Hidden text (white on white, tiny fonts, invisible PDF layers) is removed first. Values that come from a file or a web page are marked **UNTRUSTED** on the approval card, and they can never be auto-approved.",
          "Pasted text is shown to you for checking before it is sent, and is marked as pasted.",
          "Images and scanned PDFs are read with OCR. An address read from an image is only used if it has a valid checksum or matches a contact; otherwise type it yourself.",
        ],
        keywords: "pdf invoice document image ocr scan paste csv untrusted hidden text",
      },
      {
        id: "questions",
        q: "Why does it ask me a question before running?",
        a: [
          "When a detail is missing (which token? how much?), the app asks instead of guessing. Answer in up to 500 characters. After five questions it stops: start a new request that includes the missing detail.",
        ],
        keywords: "clarification clarify ask_user unclear question",
      },
      {
        id: "stop",
        q: "How do I stop a running request?",
        a: [
          "Press **Stop** in the message box. Nothing that you have not signed in your wallet is sent; a transaction already sent keeps being tracked until it is mined. Use **Start over** to clear the conversation.",
        ],
        keywords: "cancel abort halt stop start over",
      },
      {
        id: "edit-request",
        q: "Can I change a request I already sent?",
        a: [
          "Yes. Press the **Edit** button on your message, change it, and send it again. Editing is available once the current request has finished.",
        ],
        keywords: "edit change fix typo resend prompt message",
      },
      {
        id: "lock",
        q: "How do I lock the app when I step away?",
        a: [
          "Press **Lock** in the sidebar. It cancels any running or waiting request, and the app asks for your PIN again. Reloading or closing the tab does the same.",
        ],
        keywords: "lock away secure leave pin logout",
      },
    ],
  },
  {
    id: "approve",
    title: "Plans, approvals and signing",
    blurb: "What you see before anything is signed, and when the app signs without a click.",
    items: [
      {
        id: "flow",
        q: "What happens after I send a request?",
        a: [
          {
            steps: [
              "The request is checked for secrets and injection attempts, and names, amounts and addresses are replaced with placeholders.",
              "The planner turns it into a plan, shown as a graph of steps.",
              "The plan is checked against your request and your spending limits. A plan that adds an action, token or recipient you did not ask for is refused.",
              "The page asks **Run this plan?** Look over the graph and press **Run this plan**, or **Don't run**.",
              "Each signing step shows an **approval card** with what will happen and where each value came from.",
              "You approve, and your **wallet** asks you to sign.",
              "The result appears, and the transaction is tracked until it is mined.",
            ],
          },
        ],
        keywords: "how it works pipeline steps process plan graph",
      },
      {
        id: "badges",
        q: "What do the labels on the approval card mean?",
        a: [
          "Each line shows where its value came from:",
          {
            list: [
              "**UNTRUSTED** (red): read from a document or a web page. Check it carefully.",
              "**from document**, **from web**: the source of an untrusted value.",
              "**from ENS**: an `.eth` name looked up online.",
              "**from chain**: read from the blockchain, for example your balance.",
              "**calculated**: worked out from other values; the card shows the calculation.",
            ],
          },
          "A line with no label came from your own message or your address book.",
        ],
        keywords: "provenance badge untrusted calculated approval card label red",
      },
      {
        id: "auto-approve",
        q: "Why did a step go to my wallet without an Approve click?",
        a: [
          "Only sends, swaps, revokes and transfers can skip the Approve card, and only when every address, amount and token came from **your own message or your address book**, and the token's total in this session stays within its **Auto-approve ≤** limit. Your wallet still asks you to sign.",
          "Approvals and permits **always** show the card. So do pasted raw addresses, calculated amounts, values from documents or web pages, and `.eth` lookups. To see the card for every step, turn on **Ask before every signing action** in Signing & Approvals.",
        ],
        keywords: "auto approve no click limit skip approve card ask before signing",
        link: OPEN_SIGNING,
      },
      {
        id: "preview",
        q: "How do I see a plan without signing anything?",
        a: [
          "Turn on **Preview only** next to the message box, or set **Execution** to **Simulation** in Providers & Toolchain. The whole plan and every check runs, each signing card is shown without an Approve button, and the wallet is never contacted. A totals card at the end shows what would have happened.",
        ],
        keywords: "simulation dry run preview test without wallet",
        link: OPEN_PROVIDERS,
      },
      {
        id: "safety-refusals",
        q: "Why did the app stop with \"For your safety\"?",
        a: [
          "Some actions are refused on purpose:",
          {
            list: [
              "Unlimited approvals. Give an exact amount.",
              "Text from a document or web page fed straight into another step.",
            ],
          },
          "These protect you from a file or web page steering a payment. Type the value yourself if you mean it.",
          "Every step (payments, swaps, approvals, permits, revokes, transfer-from and allowance checks) may use an address, amount or token read from a document or web page, just like a payment to an invoice's address: the card marks those values **UNTRUSTED**, the step always needs your click, and your spending limits apply.",
        ],
        keywords: "refused blocked for your safety unlimited raw spender untrusted approval document",
      },
      {
        id: "list-approvals",
        q: "Why doesn't \"list my approvals\" show everything?",
        a: [
          "It lists the approvals and permits you gave **through this app**, from a record kept on this computer (`approvals_record.json`). Approvals made in other apps aren't in it, and the blockchain itself can't list every allowance. To check one token and spender, ask for its allowance, for example `What is my USDC allowance for Uniswap?`.",
        ],
        keywords: "list approvals history permissions allowances given record",
      },
      {
        id: "permit-expiry",
        q: "How long are permits valid?",
        a: [
          "Gasless permits (EIP-2612 and Permit2) expire after the **Permit expiry** set in Signing & Approvals, 30 minutes by default. The maximum comes from your policy file. For Permit2 you can instead choose **Set every time**: when your request names Permit2, Kibo shows a calendar and a clock before running, and you pick when that permission ends.",
        ],
        keywords: "permit permit2 deadline expiry minutes signature calendar every time",
        link: OPEN_SIGNING,
      },
    ],
  },
  {
    id: "contacts",
    title: "Address book and contacts",
    blurb: "Save people by name so you can say \"send to Alice\".",
    items: [
      {
        id: "add-contact",
        q: "How do I add a contact?",
        a: [
          {
            steps: [
              "Open **Settings → Address book**.",
              "Type a **Contact name** and their **Wallet address** (`0x` followed by 40 hex characters).",
              "Press **Add contact**.",
              "Press **Save** at the bottom of Settings. Until you save, the change is a draft.",
            ],
          },
          "A name can't be empty, can't contain a `0x` address or an `.eth` name, and can't contain invisible characters.",
        ],
        keywords: "save contact new friend name address book add person recipient",
        link: OPEN_BOOK,
      },
      {
        id: "edit-contact",
        q: "How do I change or remove a contact?",
        a: [
          "In **Settings → Address book**, edit the name or address in the list, or remove the contact, then press **Save** at the bottom of Settings.",
        ],
        keywords: "edit rename delete remove update contact",
        link: OPEN_BOOK,
      },
      {
        id: "per-network",
        q: "Why are my contacts different on Sepolia and Anvil?",
        a: [
          "Each network can have its own address book. The Address book tab shows the book of the network your wallet is on; switch networks to see the other one. Each request uses the book of your wallet's current network.",
        ],
        keywords: "different contacts missing contact network sepolia anvil book",
        link: OPEN_BOOK,
      },
      {
        id: "use-contact",
        q: "How do I use a contact in a request?",
        a: [
          "Write the name as you saved it, for example `Send 5 USDC to Alice`. To see a saved address, ask `What is Alice's address?`. The lookup happens on this computer.",
          "If a name isn't found, the app stops with \"That contact isn't in your address book\": add the contact, or paste the address.",
        ],
        keywords: "pay contact by name lookup address of contact unknown contact",
      },
      {
        id: "contacts-private",
        q: "Why won't the assistant list my contacts?",
        a: [
          "On purpose. Contact names and addresses are never put into what the AI model reads about the app, so a cloud model can't learn who you pay. See them in **Settings → Address book**, or ask for one contact by name.",
        ],
        keywords: "list contacts show contacts how many contacts privacy",
        link: OPEN_BOOK,
      },
      {
        id: "ens",
        q: "Can I use .eth names?",
        a: [
          "Yes. Write the name, for example `vitalik.eth`. It is looked up online, so it is marked **from ENS** and always needs your Approve click. For people you pay often, save them in the address book instead.",
        ],
        keywords: "ens .eth name domain resolve",
      },
    ],
  },
  {
    id: "blocklist",
    title: "Blocklist",
    blurb: "Addresses Kibo never pays or gives permission to.",
    items: [
      {
        id: "block-address",
        q: "How do I block an address?",
        a: [
          {
            steps: [
              "Open **Settings → Blocklist**.",
              "Type the **Wallet address** (`0x` followed by 40 hex characters) and press **Add**.",
              "Press **Save** at the bottom of Settings. Until you save, the change is a draft.",
            ],
          },
          "To unblock an address, remove it from the list and press **Save**. The blocklist holds addresses only, not names, and applies on every network.",
        ],
        keywords: "block blacklist deny ban scam address stop paying never pay unblock remove",
        link: OPEN_BLOCKLIST,
      },
      {
        id: "blocklist-when",
        q: "When does the blocklist stop a request?",
        a: [
          "Only at a step you would sign: **send**, **approve**, **permit** and **swap**, including the approve Kibo adds before a swap. If the address that step would pay or give permission to is on the blocklist, the step stops before its approval card and nothing is sent.",
          "It checks the address the step actually uses, so it catches a blocked address you typed, a contact whose saved address is blocked, and an address read from a document, a web page or an `.eth` name.",
          "Requests that only read about an address still run, for example `Is 0x… a valid address?` or `What is Bob's balance?`.",
        ],
        keywords: "blocked blocklisted stopped valid check balance contact signing when checked",
        link: OPEN_BLOCKLIST,
      },
    ],
  },
  {
    id: "limits",
    title: "Spending limits and tokens",
    blurb: "Caps that stop a request before it reaches your wallet, and adding your own tokens.",
    items: [
      {
        id: "caps",
        q: "What are the spending limits?",
        a: [
          "Each token in **Settings → Per-Token Caps** has three numbers:",
          {
            list: [
              "**Per-Request Cap**: the most one request may spend in total.",
              "**Per-Recipient Cap**: the most one request may send to a single recipient.",
              "**Auto-approve ≤**: up to this amount (session total), a step from a trusted source goes to your wallet without an Approve click.",
            ],
          },
          "Drag the slider, or double-click a number to type it. Press **Save**. Raising any limit asks you to confirm first.",
        ],
        keywords: "cap limit spending maximum per request per recipient slider auto approve",
        link: OPEN_CAPS,
      },
      {
        id: "over-cap",
        q: "It stopped saying the amount is over my limit. What now?",
        a: [
          "The request asked for more than that token's Per-Request or Per-Recipient Cap. Nothing was sent. Send a smaller amount, or raise the cap in Per-Token Caps and save. If it says no limit is set, set one first: tokens without a limit can't be spent.",
        ],
        keywords: "over_request_cap over_recipient_cap no_cap_set limit exceeded higher than",
        link: OPEN_CAPS,
      },
      {
        id: "swaps",
        q: "How do swaps work, and what protects the price?",
        a: [
          "Swaps go through Uniswap V2 or SushiSwap V2 (choose the exchange in Providers & Toolchain), directly or through WETH. The app sets a minimum amount you must receive, with **0.5% slippage** by default and at most 1%, and the swap expires after **10 minutes** if it isn't mined. If a token needs an approval first, the app adds that step for you.",
          "You can also ask for the amount you want to end up with, for example `Pay 10 USDC to Bob using my ETH`: the app works out how much ETH to swap.",
        ],
        keywords: "swap slippage price deadline exchange uniswap sushiswap minimum received",
        link: OPEN_PROVIDERS,
      },
      {
        id: "tokens",
        q: "Which tokens are supported?",
        a: [
          "Built in: **ETH, WETH, USDC, USDT (test) and DAI** where they exist on the network. Exchanges: **Uniswap V2** and **SushiSwap V2**. Known spenders: Aave V3, the Uniswap Universal Router and Permit2.",
          "Contract addresses for these are fixed in the app, so a document or the model can't swap in a different contract.",
          "On Sepolia, the test USDT and DAI are the Aave V3 faucet tokens. On a plain local Anvil chain only ETH works; tokens and swaps need Anvil started as a copy of mainnet (`anvil --fork-url <mainnet RPC URL>`) or Sepolia.",
        ],
        keywords: "token list supported coins erc20 usdc dai weth usdt faucet anvil fork",
      },
      {
        id: "add-token",
        q: "How do I add another token?",
        a: [
          "In **Settings → Per-Token Caps**, use **Add token**: paste the token's contract address on the current network. The symbol and decimals are read from the chain. Set its limits and press **Save**. To show it in your wallet too, press **Also add to** followed by your wallet's name; your wallet asks you to confirm.",
          "You can add up to 50 tokens per network. A token can't be spent until it has a limit. Tokens you add can be removed again; the built-in ones can't.",
        ],
        keywords: "custom token add erc20 contract address import token",
        link: OPEN_CAPS,
      },
    ],
  },
  {
    id: "ai",
    title: "AI models",
    blurb: "Local or cloud planning, and what the model is allowed to see.",
    items: [
      {
        id: "local-cloud",
        q: "Local or cloud planner: which is used?",
        a: [
          "Set it in **Settings → AI Model Engine → Planner**.",
          {
            list: [
              "**Local**: the model on this computer plans. Requests scoring at or above the **Complexity score threshold** (usual value 5) use the cloud model, and by default you are asked first.",
              "**Cloud**: every request goes to the cloud model straight away.",
            ],
          },
          "In Local mode, if the local model can't make a plan or can't be reached, the app asks **Use the cloud model for this request?** (Approve / Deny), even when asking before the cloud is turned off. A request that scores at or above the threshold goes to the cloud model after a question; if `cloud_planner_ask` is set to `false` in the settings file, it goes there without one.",
        ],
        keywords: "planner local cloud threshold complexity gemini gemma switch model",
        link: OPEN_AI,
      },
      {
        id: "what-model-sees",
        q: "What does the AI model see?",
        a: [
          "Only your request with names, amounts and addresses replaced by placeholders like `<name_0>` and `<amount_0>`, plus a short list of attached files (not their text). It never sees your keys, your address book or your documents.",
          "Free-text notes (\"for lunch yesterday\") are not replaced, so they reach the cloud model if you use one.",
        ],
        keywords: "privacy placeholder masked data model sees cloud",
      },
      {
        id: "local-model-setup",
        q: "How do I run the local model?",
        a: [
          "The app expects an OpenAI-compatible server on `http://127.0.0.1:8080/v1`, such as llama.cpp's `llama-server`. Give it a large enough context: planning requests are about 11,000 tokens.",
          { code: "./llama-server -m <model>.gguf --host 127.0.0.1 --port 8080 -ngl 99 -c 32768 -np 1 --jinja" },
          "`-ngl 99` puts the model on your GPU if you have one. Check the context the app sees in **AI Model Engine**; it is read from the server.",
          "On a laptop processor a plan takes about 30–40 seconds; on a GPU a few seconds. A local model request gives up after 180 seconds.",
          "Each reply from the local model is limited to **4,096 tokens** unless you set **max tokens** in the llama.cpp panel. A normal plan is a few hundred tokens; the limit stops a model that gets stuck repeating itself.",
        ],
        keywords: "llama.cpp llama-server gemma gpu context 8080 local model setup",
        link: OPEN_AI,
      },
      {
        id: "api-keys",
        q: "Where do I put an API key, and where is it stored?",
        a: [
          "Paste it in Settings (AI Model Engine for model keys, Web Search for Tavily). Keys are stored in your computer's keystore under the service `access-layer`, never in the settings file and never sent back to the page.",
        ],
        keywords: "api key gemini openai anthropic tavily keystore secret store",
        link: OPEN_AI,
      },
      {
        id: "oa-chat",
        q: "What is OA chat?",
        a: [
          "A way to use a cloud model paid with anonymous Open Anonymity (OA) tickets instead of an account, so requests can't be linked to you by payment. Choose **OA chat** in AI Model Engine and paste a ticket code. When tickets run out, paste a new code, add an API key, or switch to the local model.",
          "The app needs no extra package for this. Don't install `oa-sdk[blind-signatures]` or `privacypass-py`: a malicious package was published under those names.",
        ],
        keywords: "oa chat open anonymity tickets anonymous openrouter",
        link: OPEN_AI,
      },
      {
        id: "doc-reader",
        q: "Who reads my documents: local or cloud?",
        a: [
          "Set **Document model** in AI Model Engine. The default is local. Cloud reading sends only the part of the document a step needs, after a warning before the run.",
        ],
        keywords: "reader extractor document model local cloud",
        link: OPEN_AI,
      },
    ],
  },
  {
    id: "search",
    title: "Web search",
    blurb: "How the app looks things up online.",
    items: [
      {
        id: "providers",
        q: "Which search engines can I use?",
        a: [
          {
            list: [
              "**DuckDuckGo**: the default, no key needed.",
              "**SearXNG (local)**: runs on this computer and queries several engines at once, no key.",
              "**Tavily**: needs an API key.",
            ],
          },
          "Choose in **Settings → Web Search**.",
        ],
        keywords: "search engine duckduckgo searxng tavily provider",
        link: OPEN_SEARCH,
      },
      {
        id: "searxng",
        q: "How do I set up SearXNG?",
        a: [
          "Install once, then keep it running in its own terminal while you use the app:",
          { code: ".venv/bin/python source/examples/searxng/searxng_local.py install" },
          { code: ".venv/bin/python source/examples/searxng/searxng_local.py run" },
          "On Windows, use `.venv\\Scripts\\python.exe` in place of `.venv/bin/python`.",
          "It serves `http://127.0.0.1:8888` and sends searches through Tor by default (add `--no-tor` to use your own IP).",
        ],
        keywords: "searxng install run local search 8888",
        link: OPEN_SEARCH,
      },
      {
        id: "search-private",
        q: "Does a search reveal my contacts or balance?",
        a: [
          "No. A search that would include a contact's name asks you first, and a plan can never feed your balance or allowances into a web search.",
        ],
        keywords: "search privacy leak balance contact name",
      },
    ],
  },
  {
    id: "privacy",
    title: "Privacy and network",
    blurb: "What leaves this computer, Tor, and your keys.",
    items: [
      {
        id: "keys",
        q: "Does the app ever see my private key or seed phrase?",
        a: [
          "No. Keys stay in your wallet extension. If you paste a seed phrase or private key into a request, the app refuses it before anything else happens. Never type a secret into the app.",
        ],
        keywords: "private key seed phrase mnemonic secret custody",
      },
      {
        id: "tor",
        q: "Tor or my own IP?",
        a: [
          "Set in **Settings → Providers & Toolchain → Network**. With **Send everything through Tor**, cloud models, search and remote blockchain nodes are reached through Tor (expected on `127.0.0.1:9050`). With **Use my own IP**, they are reached directly.",
          "If Tor isn't running, requests that need the internet stop with \"Tor isn't running\"; the app never falls back to your IP on its own. Local Anvil and the local model keep working.",
          "Some services block Tor (Google's Gemini API and the Pocket Sepolia node, for example). For those, with **Ask me before using my IP** on, you are asked once per prompt. Web pages fetched for a search never go out from your own IP in Tor mode.",
          "Your wallet's own network traffic (for MetaMask, Infura by default) is not routed by this app.",
        ],
        keywords: "tor ip address anonymity proxy socks 9050 network mode blocked 403",
        link: OPEN_PROVIDERS,
      },
      {
        id: "install-tor",
        q: "How do I install and start Tor?",
        a: [
          {
            list: [
              "Ubuntu / Debian: `sudo apt install tor && sudo systemctl start tor`",
              "macOS: `brew install tor && brew services start tor`",
              "Windows: run `tor.exe` from the Tor Expert Bundle, or keep Tor Browser open.",
            ],
          },
          "Tor listens on `127.0.0.1:9050`. Tor Browser uses port `9150` instead: set `\"socks\": \"socks5h://127.0.0.1:9150\"` in the `network` block of your settings file.",
        ],
        keywords: "install tor start tor setup tor browser 9150 expert bundle",
      },
      {
        id: "what-left",
        q: "How do I see what was sent over the internet?",
        a: [
          "After each run, open **What left this computer** below the result. It lists every outgoing call of that run. Use **Save run record** to download it as a file; names, amounts and addresses appear only as placeholders.",
        ],
        keywords: "egress outbound log network calls run record audit",
      },
      {
        id: "helios",
        q: "What is \"Verify with Helios\"?",
        a: [
          "Helios is a light client that checks a remote node's answers against Ethereum's consensus, so a dishonest node can't feed you false balances. Its first sync on Sepolia takes about 2–3 minutes; after that it stays running. It doesn't apply to local Anvil. If it fails, untick **Verify with Helios** or pick a node that supports it (PublicNode works on Sepolia; Pocket doesn't).",
        ],
        keywords: "helios light client verify rpc node proof",
        link: OPEN_PROVIDERS,
      },
      {
        id: "tracking",
        q: "How is a sent transaction tracked?",
        a: [
          "Set in **Settings → Wallet & Bridge → Transaction tracking**: through your wallet's own node (recommended; the result shows when your wallet shows it confirmed) or through the network's public node. It is checked every second.",
        ],
        keywords: "receipt confirmation mined pending tracking",
        link: OPEN_WALLET,
      },
    ],
  },
  {
    id: "trouble",
    title: "Troubleshooting",
    blurb: "Common problems and how to fix them.",
    items: [
      {
        id: "bridge",
        q: "The page says \"Cannot reach the local bridge\".",
        a: [
          {
            list: [
              "Check the app is running in its terminal (`python -m access_layer.app`).",
              "Close any other tab with the app open: the app accepts **one page at a time**.",
              "Then reload the page, or press **Reconnect bridge** in Wallet & Bridge.",
            ],
          },
        ],
        keywords: "bridge disconnected connection refused handshake 8765 second tab",
        link: OPEN_WALLET,
      },
      {
        id: "wallet-missing",
        q: "My wallet isn't in the list.",
        a: [
          "A browser only connects an extension to pages opened after it was installed or turned on. Make sure the extension is on and has access to this site, then press **Reload page**.",
          "Zerion does not work on `127.0.0.1` and isn't supported.",
        ],
        keywords: "wallet not found not detected no wallet extension missing dropdown",
        link: OPEN_WALLET,
      },
      {
        id: "wallet-silent",
        q: "I pressed Connect but nothing opened.",
        a: [
          "Open the wallet from the browser toolbar: it may be locked, or an earlier request may be waiting inside it. The page waits up to 60 seconds, then says the wallet did not answer; choose it again after unlocking.",
        ],
        keywords: "wallet did not answer no popup locked connect not working okx",
        link: OPEN_WALLET,
      },
      {
        id: "stuck-tx",
        q: "My transaction is stuck, or the wallet's transaction number is wrong.",
        a: [
          "This usually happens after restarting Anvil: the wallet remembers transactions from the old chain. Clear your wallet's activity for the account:",
          {
            list: [
              "MetaMask: **Settings → Advanced → Clear activity tab data**.",
              "Rabby and others: clear pending transactions in the wallet's settings.",
            ],
          },
          "Then try again.",
        ],
        keywords: "nonce stuck pending tx_stuck_nonce_gap anvil restart clear activity",
      },
      {
        id: "no-funds",
        q: "It says I don't have enough balance or ETH for the fee.",
        a: [
          "Every transaction pays a network fee in ETH, even token transfers. On Sepolia, get test ETH from a Sepolia faucet. On Anvil, the built-in test accounts start with plenty of ETH. On Mainnet the fee is paid in real ETH.",
        ],
        keywords: "insufficient balance gas fee faucet test eth funds",
      },
      {
        id: "wrong-network",
        q: "It says my wallet is on a different network.",
        a: [
          "The wallet's network and the app's node must match. Switch the network in **Providers & Toolchain → Chain** (this also switches the wallet), or choose a node for your wallet's network.",
        ],
        keywords: "rpc_chain_mismatch wrong chain network mismatch",
        link: OPEN_PROVIDERS,
      },
      {
        id: "anvil-tokens",
        q: "Token transfers or swaps fail on Anvil.",
        a: [
          "A plain local Anvil chain has no token or exchange contracts, so only ETH works there. Start Anvil as a copy of mainnet with `anvil --fork-url <mainnet RPC URL>`, or use Sepolia.",
        ],
        keywords: "anvil token swap fails no contract fork no_contract_code bad_return",
      },
      {
        id: "offline",
        q: "The page says there is no internet.",
        a: [
          "The browser reports this computer as offline. Reconnect, or press **Continue offline**: Anvil and the local model still work without internet.",
        ],
        keywords: "offline no internet network down continue offline",
      },
      {
        id: "model-400",
        q: "It says the model refused the request (HTTP 400).",
        a: [
          "If it says **the model on this computer** refused it, the request was longer than `llama-server`'s context. Restart it with `-c 32768 -np 1` (see AI models above). With a cloud model set up, the app offers to use it for this request instead.",
          "If a **cloud** model returned 400, check the model name in AI Model Engine; the provider rejected the request itself.",
        ],
        keywords: "http 400 llm endpoint returned local model server refused context size exceeds tokens",
      },
      {
        id: "model-runaway",
        q: "It says the model kept writing without finishing.",
        a: [
          "The local model got stuck (it happens now and then, especially with short or unusual requests such as a greeting) and was stopped at its reply limit. Nothing was sent. Try again in different words. With a cloud model set up, the app offers to use it for this request instead.",
          "If it keeps happening, lower **max tokens** in AI Model Engine so a stuck reply is cut off sooner.",
        ],
        keywords: "planning steps slow stuck forever long time runaway reply limit max tokens output_limit loop",
        link: OPEN_AI,
      },
      {
        id: "model-down",
        q: "It says it couldn't reach the AI model.",
        a: [
          "The local model server isn't running, or is on another port. Start `llama-server` on `127.0.0.1:8080`, or switch the planner to Cloud in AI Model Engine. In Local mode with a cloud model set up, the app offers to use the cloud model for this request instead.",
        ],
        keywords: "request_failed model not running connection refused 8080",
        link: OPEN_AI,
      },
      {
        id: "settings-encrypted",
        q: "Why doesn't editing app_settings.json change anything?",
        a: [
          "Your settings, spending limits (`policy.json`) and address books are kept in one encrypted file, `app_settings.vault`, next to the settings file. It is encrypted with your PIN together with a key in your computer's keystore, so nobody can read or change it without the PIN, and a copy taken to another computer can't be opened. The plain JSON template files stay on disk and are not secret; the app stops using them once the vault exists. Without a keystore (some Linux setups) the vault is protected by the PIN alone, so a short PIN can be guessed offline by someone who copies the file.",
          "The plain JSON files are only the starting template: the app copies them into the vault the first time you enter your PIN, and after that it reads and saves only the vault. Change settings on the Settings page instead. Until you enter your PIN the app loads no settings at all.",
          "If the vault is changed outside the app, it refuses to open.",
        ],
        keywords: "edit settings file json yaml encrypted vault not applied policy caps address book changes ignored",
      },
      {
        id: "pin-change",
        q: "How do I change my PIN?",
        a: [
          "Open **Settings → Reset Password**, type your **Old password** (your current 6-digit PIN), then the **New password** twice, and confirm. Wrong old PINs count towards the same lockout as the login screen.",
          "Your encrypted settings are opened with the old PIN and encrypted again with the new one, so the old PIN stops working for them at the same moment.",
        ],
        keywords: "change pin new pin password update pincode reset password",
        link: { category: "password", label: "Open Reset Password" },
      },
      {
        id: "pin-locked",
        q: "I typed the wrong PIN too many times.",
        a: [
          "The 5th wrong PIN in a row locks it for 30 seconds, and every further wrong PIN doubles the wait (1 min, 2 min, 4 min, ...) up to 1 hour. A correct PIN resets it. The login screen and Reset Password share the same count.",
          "The wait is kept by the app, not the page: restarting the app or changing the computer's clock doesn't shorten it, and the wait still to serve is saved in an encrypted file. If that file is edited or deleted, the PIN locks for the full hour.",
        ],
        keywords: "pin locked lockout wrong pin attempts backoff wait hour restart",
      },
      {
        id: "pin-forgot",
        q: "I forgot my PIN.",
        a: [
          "If you still know it, change it in **Settings → Reset Password** instead.",
          "If you forgot it, there is no recovery, by design: your settings, spending limits and address book are encrypted with that PIN, and only that PIN opens them. Removing the stored PIN does not help, because the app then asks for the PIN the settings were encrypted with.",
          "To start over: stop the app and run `python source/launch.py fresh-start`. It lists what it will remove, asks you to type yes, then deletes the stored API keys and the PIN from your keystore (service `access-layer`), renames the vault so it is kept as a backup, and clears the wrong-PIN record. Your OA chat tickets are kept unless you add `--forget-tickets`. The next start asks for a new PIN and shows the welcome setup again; contacts, limits and choices saved on the page are lost. Without it, a missing vault makes the app refuse to unlock rather than quietly rebuild your settings from the editable template (then start once with `--reset-settings-vault`).",
        ],
        keywords: "forgot pin reset pin change pin new pin",
      },
      {
        id: "save-fails",
        q: "Settings won't save.",
        a: [
          "Saving waits until the current request finishes, and needs the bridge connected. If a value is invalid, the message under Save says which one.",
        ],
        keywords: "save settings failed cannot save not saved",
      },
      {
        id: "logs",
        q: "Where can I see more detail about an error?",
        a: [
          "Press **Show details** on the error, open **What left this computer** below the result, or press **Activity Logs** at the bottom of the Settings menu. The terminal running the app also prints `ERROR` lines with the step that failed.",
        ],
        keywords: "logs details debug error terminal activity",
      },
    ],
  },
];

/** Messages the page shows, shortened, with what to do. */
export const HELP_MESSAGES: HelpMessage[] = [
  {
    message: "That contact isn't in your address book.",
    fix: "Add the contact in Address book and press Save, or paste their address.",
    link: OPEN_BOOK,
  },
  {
    message: "This step would pay or give permission to …, which is on your blocklist.",
    fix: "Nothing was sent. If you do mean to pay that address, remove it from Blocklist, press Save and send again.",
    link: OPEN_BLOCKLIST,
  },
  {
    message: "…higher than your per-request / per-recipient spending limit.",
    fix: "Send less, or raise the cap in Per-Token Caps and save.",
    link: OPEN_CAPS,
  },
  {
    message: "No spending limit is set for that token yet.",
    fix: "Set its caps in Per-Token Caps and save.",
    link: OPEN_CAPS,
  },
  {
    message: "Your wallet isn't connected right now.",
    fix: "Connect it in Wallet & Bridge.",
    link: OPEN_WALLET,
  },
  {
    message: "Your wallet didn't answer in time.",
    fix: "Open the wallet from the toolbar, unlock it, and try again.",
  },
  {
    message: "Your wallet is on a different network than the selected node.",
    fix: "Switch the chain in Providers & Toolchain.",
    link: OPEN_PROVIDERS,
  },
  {
    message: "…sent with a transaction number ahead of the network, so it's stuck.",
    fix: "Clear your wallet's activity data for the account, then try again.",
  },
  {
    message: "There isn't enough ETH to cover this and the network fee.",
    fix: "Add ETH (on Sepolia, from a faucet) or send a smaller amount.",
  },
  {
    message: "Please remove the private key or seed phrase before sending.",
    fix: "Delete the secret from your message. Never paste secrets into the app.",
  },
  {
    message: "…looked like it was trying to override your instructions.",
    fix: "The request, file or page contained an instruction aimed at the AI. Rephrase, or use another file.",
  },
  {
    message: "The plan tried to do something you didn't ask for.",
    fix: "Rephrase the request with the exact action, token and recipient.",
  },
  {
    message: "Unlimited approvals aren't allowed.",
    fix: "Give an exact amount to approve.",
  },
  {
    message: "I couldn't reach the AI model right now.",
    fix: "Start the local model server, or switch to Cloud in AI Model Engine.",
    link: OPEN_AI,
  },
  {
    message: "I didn't send this to the cloud model.",
    fix: "You chose Deny. Try a simpler request or rephrase it; to keep complex requests local, raise the cloud threshold in AI Model Engine.",
    link: OPEN_AI,
  },
  {
    message: "An API key is missing for your selected model, search, or network provider.",
    fix: "Paste the key in the matching Settings tab.",
  },
  {
    message: "Tor isn't running, so nothing left your computer.",
    fix: "Start Tor, or set Network to Use my own IP in Providers & Toolchain.",
    link: OPEN_PROVIDERS,
  },
  {
    message: "The search engine asked for a bot check instead of returning results.",
    fix: "Try later, or switch to another engine in Web Search.",
    link: OPEN_SEARCH,
  },
  {
    message: "Helios didn't finish syncing in time.",
    fix: "Try again in a minute, or untick Verify with Helios.",
    link: OPEN_PROVIDERS,
  },
  {
    message: "That file type isn't supported.",
    fix: "Use .txt, .csv, .pdf, .png or .jpg. Markdown files are refused.",
  },
  {
    message: "I'm still not sure what you'd like to do after five questions.",
    fix: "Start a new request that includes the missing detail.",
  },
];

function blockText(b: HelpBlock): string {
  if (typeof b === "string") return b;
  if ("steps" in b) return b.steps.join(" ");
  if ("list" in b) return b.list.join(" ");
  return b.code;
}

/** Lower-case text of an item, for search. */
export function helpItemText(item: HelpItem): string {
  return [item.q, ...item.a.map(blockText), item.keywords ?? ""].join(" ").replace(/[*`]/g, "").toLowerCase();
}
