"""Help topics the app info document can link to: Settings -> Help sections and answers.

A product_info (or legacy doc_search on <doc_0>) answer from the app info document may carry ``[[OPEN_HELP:<id>]]``; the page then opens
Help at that section or answer. The ids and questions mirror ``web/src/helpContent.ts`` (kept in sync by
tests/pytest/test_help_links.py): update both together. Lives in core so tools and the app share it.
"""
from __future__ import annotations

# (section id, section title, ((answer id, question), ...))
HELP_SECTIONS: tuple[tuple[str, str, tuple[tuple[str, str], ...]], ...] = (
    ("start", "Getting started", (
        ("what-is", "What does this app do?"),
        ("start-app", "How do I start the app?"),
        ("pin", "What is the PIN and when do I set it?"),
        ("connect-wallet", "How do I connect my wallet?"),
        ("networks", "Which networks can I use, and how do I switch?"),
        ("anvil-wallet", "How do I add Anvil to my wallet?"),
        ("first-request", "What should I try first?"),
    )),
    ("requests", "Writing requests", (
        ("what-can-i-ask", "What can I ask it to do?"),
        ("limits", "What are the limits on a request?"),
        ("attachments", "How are attached files and pasted text used?"),
        ("questions", "Why does it ask me a question before running?"),
        ("stop", "How do I stop a running request?"),
        ("edit-request", "Can I change a request I already sent?"),
        ("lock", "How do I lock the app when I step away?"),
    )),
    ("approve", "Plans, approvals and signing", (
        ("flow", "What happens after I send a request?"),
        ("badges", "What do the labels on the approval card mean?"),
        ("auto-approve", "Why did a step go to my wallet without an Approve click?"),
        ("preview", "How do I see a plan without signing anything?"),
        ("safety-refusals", "Why did the app stop with \"For your safety\"?"),
        ("list-approvals", "Why doesn't \"list my approvals\" show everything?"),
        ("permit-expiry", "How long are permits valid?"),
    )),
    ("contacts", "Address book and contacts", (
        ("add-contact", "How do I add a contact?"),
        ("edit-contact", "How do I change or remove a contact?"),
        ("per-network", "Why are my contacts different on Sepolia and Anvil?"),
        ("use-contact", "How do I use a contact in a request?"),
        ("contacts-private", "Why won't the assistant list my contacts?"),
        ("ens", "Can I use .eth names?"),
    )),
    ("blocklist", "Blocklist", (
        ("block-address", "How do I block an address?"),
        ("blocklist-when", "When does the blocklist stop a request?"),
    )),
    ("limits", "Spending limits and tokens", (
        ("caps", "What are the spending limits?"),
        ("over-cap", "It stopped saying the amount is over my limit. What now?"),
        ("swaps", "How do swaps work, and what protects the price?"),
        ("tokens", "Which tokens are supported?"),
        ("add-token", "How do I add another token?"),
    )),
    ("ai", "AI models", (
        ("local-cloud", "Local or cloud planner: which is used?"),
        ("what-model-sees", "What does the AI model see?"),
        ("local-model-setup", "How do I run the local model?"),
        ("api-keys", "Where do I put an API key, and where is it stored?"),
        ("oa-chat", "What is OA chat?"),
        ("doc-reader", "Who reads my documents: local or cloud?"),
    )),
    ("search", "Web search", (
        ("providers", "Which search engines can I use?"),
        ("searxng", "How do I set up SearXNG?"),
        ("search-private", "Does a search reveal my contacts or balance?"),
    )),
    ("privacy", "Privacy and network", (
        ("keys", "Does the app ever see my private key or seed phrase?"),
        ("tor", "Tor or my own IP?"),
        ("install-tor", "How do I install and start Tor?"),
        ("what-left", "How do I see what was sent over the internet?"),
        ("helios", "What is \"Verify with Helios\"?"),
        ("tracking", "How is a sent transaction tracked?"),
    )),
    ("trouble", "Troubleshooting", (
        ("bridge", "The page says \"Cannot reach the local bridge\"."),
        ("wallet-missing", "My wallet isn't in the list."),
        ("wallet-silent", "I pressed Connect but nothing opened."),
        ("stuck-tx", "My transaction is stuck, or the wallet's transaction number is wrong."),
        ("no-funds", "It says I don't have enough balance or ETH for the fee."),
        ("wrong-network", "It says my wallet is on a different network."),
        ("anvil-tokens", "Token transfers or swaps fail on Anvil."),
        ("offline", "The page says there is no internet."),
        ("model-400", "It says the model refused the request (HTTP 400)."),
        ("model-runaway", "It says the model kept writing without finishing."),
        ("model-down", "It says it couldn't reach the AI model."),
        ("settings-encrypted", "Why doesn't editing app_settings.json change anything?"),
        ("pin-change", "How do I change my PIN?"),
        ("pin-locked", "I typed the wrong PIN too many times."),
        ("pin-forgot", "I forgot my PIN."),
        ("save-fails", "Settings won't save."),
        ("logs", "Where can I see more detail about an error?"),
    )),
)

HELP_TOPIC_IDS: frozenset[str] = frozenset(
    [sid for sid, _t, _items in HELP_SECTIONS]
    + [iid for _sid, _t, items in HELP_SECTIONS for iid, _q in items]
    + ["messages"]
)
