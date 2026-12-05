"""App info questions ("which network am I on", "how many tools") answered from <doc_0>.

<doc_0> is the app's own live information document (app/app_info.py). It is attached to every run, the
planner reads it with doc_search(<doc_0>, 'text', ...), and only 'text' answers are allowed.
"""
from __future__ import annotations

from pathlib import Path
import re
from typing import Any

import pytest

from access_layer.app.app_info import (
    APP_INFO_ID,
    HELP_LINK_MARKER,
    HELP_SECTION_GUIDANCE,
    MANIFEST_LINE,
    AppInfoInputs,
    build_app_info,
    build_app_info_slots,
    build_static_app_info,
    expand_app_info_slots,
)
from access_layer.app.messages import build_messages
from access_layer.app.session import AppSession, ExchangeOption, ModelOption, RpcOption, _with_app_info
from access_layer.bridge import BridgeAttachment, BridgePrompt
from access_layer.core import ModuleError, PolicyConfig, Token, TokenCap, TokenList, ToolContext, default_token_list
from access_layer.dag import Node, RunReport, check_dag
from access_layer.front.tagger import TaggedRequest, tag_request
from access_layer.net.transport import NetworkSettings
from access_layer.policy import check_plan_against_request
from access_layer.tools import TOOLS
from access_layer.tools.base import (
    PERMIT2,
    SEPOLIA_AAVE_V3_POOL,
    SEPOLIA_SUSHISWAP_V2_ROUTER,
    SEPOLIA_UNISWAP_V2_ROUTER,
    UNISWAP_UNIVERSAL_ROUTER,
    UNISWAP_V2_ROUTER,
    default_spenders_for_chain,
)

from test_app import ACCOUNT, ALICE, _FakeAppBridge, _FakePlan, _make_rpc, _send_policy

REPO = (Path(__file__).resolve().parents[2] / "source")


def _info(**kw: Any) -> AppInfoInputs:
    base = dict(
        account=ACCOUNT,
        chain_id=11155111,
        rpc_label="Pocket Network (Sepolia)",
        rpc_kind="remote",
        rpc_verified=False,
        local_model="Gemma (local) (model id local-model)",
        cloud_model="Grok (xAI): grok-4.7 (cloud) (model id grok-4.7)",
        cloud_kind="Normal API",
        cloud_effort="high",
        tools=[("send", "sign", "Send tokens"), ("get_bal", "read", "Read a balance")],
        tokens=["ETH", "USDC"],
        contacts=["Alice", "Bob"],
    )
    base.update(kw)
    return AppInfoInputs(**base)


def test_document_has_the_live_facts() -> None:
    text = build_app_info(_info())
    for line in (
        f"Connected wallet address: {ACCOUNT}",
        "Network: Sepolia",
        "Network chain id: 11155111",
        "RPC node in use: Pocket Network (Sepolia) (remote)",
        "Cloud planner model: Grok (xAI): grok-4.7 (cloud) (model id grok-4.7) (Normal API)",
        "Cloud model reasoning effort: high",
        "Number of tools available: 2",
        "- send (needs your signature): Send tokens",
        "Tokens supported on Sepolia: ETH, USDC",
        "# Address book and Help section",
        "Settings -> Help",
        HELP_SECTION_GUIDANCE,
    ):
        assert line in text, line
    assert text.startswith("# About this app")
    # Contact names, counts, and addresses are never in <doc_0>.
    assert "# Contacts" not in text
    assert "Contact names" not in text
    assert "kept strictly on your device" not in text
    assert "not included in this document" not in text
    assert "You can check Help in Settings (Settings -> Help) for this." in text
    assert "Alice" not in text
    assert "Bob" not in text
    assert ALICE not in build_app_info(_info(contacts=["Alice"]))


def test_with_app_info_adds_doc_0_and_one_manifest_line() -> None:
    tagged = TaggedRequest(text="<user>which network am I on?</user>")
    out = _with_app_info(tagged, "facts")
    assert out.attachments == {APP_INFO_ID: "facts"}
    assert out.attachment_names == {APP_INFO_ID: "app info"}
    assert out.text == f"<user>which network am I on?</user>\n{MANIFEST_LINE}"
    assert _with_app_info(out, "facts").text == out.text  # never added twice


def test_plan_checks_allow_text_only() -> None:
    ok = [Node(id="n1", type="tool", call="doc_search(<doc_0>, 'text', \"connected network\")", parents=[])]
    check_dag(ok, [], attachments={APP_INFO_ID}, allow_search_name=True)
    check_plan_against_request(ok, [], "which network am I on?")
    for qtype in ("address", "amount", "currency", "yes_no"):
        bad = [Node(id="n1", type="tool", call=f"doc_search(<doc_0>, '{qtype}', \"wallet\")", parents=[])]
        with pytest.raises(ModuleError) as e:
            check_dag(bad, [], attachments={APP_INFO_ID})
        assert e.value.code == "app_info_text_only"


def test_a_run_answers_from_the_live_document(monkeypatch: pytest.MonkeyPatch) -> None:
    seen_text: list[str] = []
    seen_docs: list[str] = []

    def planner(tagged, book, llm, choose):
        seen_text.append(tagged.text)
        return _FakePlan(
            nodes=[Node(id="n1", type="tool", call="doc_search(<doc_0>, 'text', \"connected network\")", parents=[])],
            entries=list(tagged.entries),
            dag_text="",
            transcript=[],
        )

    def llm(messages: list[dict[str, str]]) -> str:
        content = messages[-1]["content"]
        seen_docs.append(content)
        return "You are connected to Anvil (chain id 31337)."

    bridge = _FakeAppBridge(
        [BridgePrompt(id="p-info", text="which network am I connected to?", account=ACCOUNT, chain_id=31337)]
    )
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=planner,
        llm=llm,
        rpc=_make_rpc({}),
        address_book={"Alice": ALICE},
        policy=_send_policy(),
        llm_is_local=True,
        run_id_factory=lambda: "run-info",
    )
    session.run_forever()

    assert bridge.statuses[-1][1] == "done", bridge.statuses[-1]
    assert MANIFEST_LINE in seen_text[0]
    # The reader got the live document (local mode): this wallet, this network, the real tool count,
    # and never any contact names or addresses.
    doc = next(d for d in seen_docs if "# About this app" in d)
    assert f"Connected wallet address: {ACCOUNT}" in doc
    assert "Network: Anvil" in doc and "Network chain id: 31337" in doc
    assert f"Number of tools available: {len(TOOLS.names())}" in doc
    assert "# Address book and Help section" in doc
    assert "Settings -> Help" in doc
    assert "Alice" not in doc and ALICE not in doc
    done = bridge.statuses[-1][2]
    assert "Anvil" in str(done)


def test_prompt_teaches_doc_0() -> None:
    prompt = (REPO / "prompts" / "one_model.txt").read_text(encoding="utf-8")
    assert "## D9. Questions about the app or the session (product_info)" in prompt
    assert 'product_info("<what the user asked, in plain words>")' in prompt
    assert '[app info: use product_info("...")' in prompt
    assert "<doc_0>" not in prompt


def test_document_says_what_is_and_is_not_supported() -> None:
    text = build_app_info(
        _info(
            tools=[(n, TOOLS.get(n).spec.exec_class, TOOLS.get(n).spec.description) for n in TOOLS.names()],
            spenders=["aave", "permit2", "uniswap_v2_router"],
            exchanges=["Uniswap V2 (Sepolia)"],
        )
    )
    section = text.split("# What this app can and cannot do", 1)[1].split("# Address book and Help section", 1)[0]
    supported, unsupported = section.split("Not supported:", 1)
    assert "Swap one token for another (exchanges on Sepolia: Uniswap V2 (Sepolia))" in supported
    assert "named spenders on Sepolia: aave, permit2, uniswap_v2_router" in supported
    assert "Permit2" in supported
    for word in ("NFTs", "Stake", "Bridge", "Aave can only be approved as a spender", "Unlimited token approvals"):
        assert word in unsupported, word
    # Tool groups answer "which are the smart contract tools".
    assert "Smart contract tools, which call a token, Permit2 or exchange router contract (Uniswap V2 or SushiSwap V2) (14):" in text
    assert "Tools that need your signature (11):" in text


def test_prompt_routes_capability_questions_and_lists_doc_contents() -> None:
    prompt = (REPO / "prompts" / "one_model.txt").read_text(encoding="utf-8")
    assert "a QUESTION whether the app supports or can do something" in prompt
    assert "\"do you support X?\", \"can you X?\", \"is there a tool for X?\"" in prompt
    assert "- what the app can and cannot do (supported and unsupported actions)" in prompt
    assert "whether staking is supported" in prompt


def test_document_includes_curated_addresses_and_safe_settings() -> None:
    sepolia_spenders = default_spenders_for_chain(11155111)
    text_tor = build_app_info(
        _info(
            exchange_label="Uniswap V2 (Sepolia)",
            exchange_router=SEPOLIA_UNISWAP_V2_ROUTER,
            planner_mode="cloud",
            receipt_source="public",
            network_mode="tor",
            own_ip_fallback="ask",
            spender_addresses=dict(sorted(sepolia_spenders.items())),
            token_addresses={"USDC": "0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238"},
        )
    )
    for expected in (
        f"Active exchange router address: {SEPOLIA_UNISWAP_V2_ROUTER}",
        "Transaction tracking (receipts): public RPC",
        "Outbound network mode: Tor",
        "When a site blocks Tor (own-IP fallback): ask",
        "Planner mode: cloud (always use cloud planner)",
        "Token contract addresses on Sepolia (ETH is native, no contract address):",
        "- USDC: 0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238",
        "# Built-in contract addresses",
        f"Active swap router (Uniswap V2 (Sepolia)): {SEPOLIA_UNISWAP_V2_ROUTER}",
        "Named spender and router addresses on Sepolia:",
        f"- aave: {SEPOLIA_AAVE_V3_POOL}",
        f"- permit2: {PERMIT2}",
        f"- sushiswap: {SEPOLIA_SUSHISWAP_V2_ROUTER}",
        f"- uniswap: {SEPOLIA_UNISWAP_V2_ROUTER}",
        f"- uniswap_universal_router: {UNISWAP_UNIVERSAL_ROUTER}",
        f"- uniswap_v2_router: {SEPOLIA_UNISWAP_V2_ROUTER}",
    ):
        assert expected in text_tor, expected

    # Ensure capabilities section stays cleanly positioned before Address book and Help section.
    section = text_tor.split("# What this app can and cannot do", 1)[1].split("# Address book and Help section", 1)[0]
    assert "Supported:" in section and "Not supported:" in section

    text_direct = build_app_info(
        _info(
            planner_mode="local",
            receipt_source="wallet",
            network_mode="direct",
            own_ip_fallback="ask",
        )
    )
    assert "Planner mode: local (cloud only above complexity threshold)" in text_direct
    assert "Transaction tracking (receipts): browser wallet (with public RPC fallback)" in text_direct
    assert "Outbound network mode: Direct (own IP)" in text_direct
    assert "When a site blocks Tor" not in text_direct


def test_session_doc_0_includes_sepolia_addresses_and_blocks_secrets() -> None:
    seen_docs: list[str] = []

    def planner(tagged, book, llm, choose):
        return _FakePlan(
            nodes=[
                Node(
                    id="n1",
                    type="tool",
                    call="doc_search(<doc_0>, 'text', \"uniswap router address on this network\")",
                    parents=[],
                )
            ],
            entries=list(tagged.entries),
            dag_text="",
            transcript=[],
        )

    def llm(messages: list[dict[str, str]]) -> str:
        seen_docs.append(messages[-1]["content"])
        return f"The Uniswap V2 router on Sepolia is {SEPOLIA_UNISWAP_V2_ROUTER}."

    secret_rpc_url = "https://rpc.example.com/v2/super-secret-rpc-token"
    bridge = _FakeAppBridge(
        [
            BridgePrompt(
                id="p-sepolia-info",
                text="what is the uniswap router address?",
                account=ACCOUNT,
                chain_id=11155111,
                rpc_verify=False,
            )
        ]
    )
    session = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=planner,
        llm=llm,
        rpc=_make_rpc({}, chain_id_hex="0xaa36a7"),
        address_book={"Alice": ALICE},
        policy=_send_policy(),
        llm_is_local=True,
        planner_mode="local",
        receipt_source="public",
        network=NetworkSettings(mode="tor", socks="socks5h://127.0.0.1:9050", own_ip_fallback="never"),
        rpc_options=[
            RpcOption(
                id="sepolia-secret",
                label="Example Sepolia",
                url=secret_rpc_url,
                chain_id=11155111,
                kind="remote",
            )
        ],
        rpc_default="sepolia-secret",
        run_id_factory=lambda: "run-sepolia-info",
    )
    session.run_forever()

    assert bridge.statuses[-1][1] == "done", bridge.statuses[-1]
    doc = next(d for d in seen_docs if "# About this app" in d)

    # Generic uniswap_v2 default on Sepolia must resolve to SEPOLIA_UNISWAP_V2_ROUTER, not mainnet UNISWAP_V2_ROUTER.
    assert f"Active exchange router address: {SEPOLIA_UNISWAP_V2_ROUTER}" in doc
    assert UNISWAP_V2_ROUTER not in doc
    for line in (
        f"- uniswap_v2_router: {SEPOLIA_UNISWAP_V2_ROUTER}",
        f"- uniswap: {SEPOLIA_UNISWAP_V2_ROUTER}",
        f"- permit2: {PERMIT2}",
        f"- aave: {SEPOLIA_AAVE_V3_POOL}",
        f"- sushiswap: {SEPOLIA_SUSHISWAP_V2_ROUTER}",
        f"- uniswap_universal_router: {UNISWAP_UNIVERSAL_ROUTER}",
        "Planner mode: local (cloud only above complexity threshold)",
        "Transaction tracking (receipts): public RPC",
        "Outbound network mode: Tor",
        "When a site blocks Tor (own-IP fallback): never",
    ):
        assert line in doc, line

    # Active-chain ERC-20 contract addresses are included.
    sepolia_usdc = default_token_list().get("USDC", 11155111)
    assert f"- USDC: {sepolia_usdc.address}" in doc

    # Secrets, raw URLs, proxy details, file paths, and contact addresses never leak into <doc_0>.
    for forbidden in (
        "super-secret-rpc-token",
        "https://",
        "http://",
        "socks5h://",
        "address_book.json",
        "policy.json",
        ALICE,
    ):
        assert forbidden not in doc, forbidden


def test_static_app_info_and_slots_cover_all_placeholders() -> None:
    static_doc = build_static_app_info()
    info = _info(
        exchange_label="Uniswap V2 (Sepolia)",
        exchange_router=SEPOLIA_UNISWAP_V2_ROUTER,
        exchanges=["Uniswap V2 (Sepolia)"],
        spenders=["aave", "permit2", "uniswap_v2_router"],
        spender_addresses={"uniswap_v2_router": SEPOLIA_UNISWAP_V2_ROUTER},
        token_addresses={"USDC": "0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238"},
        caps={"USDC": ("100", "200")},
        auto_approve={"USDC": "10"},
    )
    slots = build_app_info_slots(info)

    # Every {{slot}} placeholder in the static document (except the literal `{{slot}}` in the note)
    # is present in build_app_info_slots.
    doc_slots = set(re.findall(r"\{\{([a-z0-9_]+)\}\}", static_doc)) - {"slot"}
    assert doc_slots == set(slots.keys())
    expanded = expand_app_info_slots(static_doc, slots)
    remaining = set(re.findall(r"\{\{([a-z0-9_]+)\}\}", expanded)) - {"slot"}
    assert remaining == set()

    # Zero user data, contacts, or addresses in the static document.
    for forbidden in (
        ACCOUNT,
        ALICE,
        "Alice",
        "Bob",
        "Pocket Network",
        "grok-4.7",
        "# Contacts",
        "kept strictly on your device",
        "not included in this document",
    ):
        assert forbidden not in static_doc, forbidden
    assert "# Address book and Help section" in static_doc
    assert "You can check Help in Settings (Settings -> Help) for this." in static_doc
    assert HELP_SECTION_GUIDANCE in static_doc
    assert HELP_LINK_MARKER in static_doc
    assert HELP_LINK_MARKER in build_app_info(info)
    assert "Active enabled tools: {{enabled_tools}}" in static_doc
    assert "Placeholder tokens written as {{slot}}" in static_doc


def test_cloud_reader_zero_bit_fingerprint_guarantee() -> None:
    """Two cloud-reader runs with completely different sessions send byte-for-byte identical <doc_0>."""
    from access_layer.core.tokens import custom_tokens as get_custom_tokens, set_custom_tokens

    prev_custom = list(get_custom_tokens())
    account_a = "0x1111111111111111111111111111111111111111"
    account_b = "0x9999999999999999999999999999999999999999"
    contact_a = "0x2222222222222222222222222222222222222222"
    contact_b = "0x8888888888888888888888888888888888888888"

    def _run_cloud_session(
        *,
        run_id: str,
        account: str,
        chain_id: int,
        rpc_label: str,
        model_label: str,
        model_id: str,
        caps: dict[str, TokenCap],
        auto_approve: dict[str, str],
        contacts: dict[str, str],
        custom_tokens: list[Token],
        enabled_tools: set[str] | None,
    ) -> tuple[str, str]:
        seen_cloud_docs: list[str] = []

        def planner(tagged, book, llm, choose, **kwargs):
            return _FakePlan(
                nodes=[Node(id="n1", type="tool", call="doc_search(<doc_0>, 'text', \"wallet and network\")", parents=[])],
                entries=list(tagged.entries),
                dag_text="",
                transcript=[],
            )

        def cloud_llm(messages: list[dict[str, str]]) -> str:
            seen_cloud_docs.append(messages[-1]["content"])
            return "You are on {{network}} ({{chain_id}}), wallet {{account}}, caps {{caps}}."

        def fake_extractor_factory(selected_llm):
            def _extract(text: str, qtype: str, desc: str) -> str:
                return selected_llm([{"role": "user", "content": text}])
            return _extract

        bridge = _FakeAppBridge(
            [
                BridgePrompt(
                    id=f"p-{run_id}",
                    text="what is my wallet and network?",
                    account=account,
                    chain_id=chain_id,
                    reader="cloud",
                    rpc_verify=False,
                )
            ]
        )
        sess = AppSession(
            bridge=bridge,
            tagger=tag_request,
            planner=planner,
            llm=lambda msgs: "",
            cloud_llm=cloud_llm,
            rpc=_make_rpc({}, chain_id_hex=hex(chain_id)),
            address_book=contacts,
            policy=PolicyConfig(caps=caps, auto_approve_limit=auto_approve, enabled_tools=enabled_tools),
            llm_is_local=True,
            rpc_options=[RpcOption(id="r1", label=rpc_label, url="https://rpc.example.com/secret-key", chain_id=chain_id, kind="remote")],
            rpc_default="r1",
            model_options=[
                ModelOption(id="m-loc", label="LocalTest", kind="local", base_url="http://127.0.0.1:8080/v1", model="local-test"),
                ModelOption(id="m-cld", label=model_label, kind="cloud", base_url="https://api.example.com/v1", model=model_id, api_key="sk-secret"),
            ],
            model_default="m-loc",
            cloud_model_default="m-cld",
            exchange_options=[
                ExchangeOption(id="uni", label=f"Uniswap V2 ({chain_id})", router=SEPOLIA_UNISWAP_V2_ROUTER, chain_id=chain_id)
            ],
            exchange_default="uni",
            custom_tokens=custom_tokens,
            extractor_factory=fake_extractor_factory,
            run_id_factory=lambda: run_id,
        )
        sess.run_forever()
        assert bridge.statuses[-1][1] == "done", bridge.statuses[-1]
        assert len(seen_cloud_docs) == 1
        return seen_cloud_docs[0], str(bridge.statuses[-1][2])

    try:
        doc_a, done_a = _run_cloud_session(
            run_id="run-fp-a",
            account=account_a,
            chain_id=31337,
            rpc_label="Anvil Custom Secret Label A",
            model_label="Cloud Model Alpha",
            model_id="alpha-v1",
            caps={"ETH": TokenCap(per_request="1.5", per_recipient="3.0")},
            auto_approve={"ETH": "0.25"},
            contacts={"AliceUniqueA": contact_a},
            custom_tokens=[Token(symbol="ZETA", chain_id=31337, address="0x" + "33" * 20, decimals=18)],
            enabled_tools={"doc_search", "get_bal"},
        )
        doc_b, done_b = _run_cloud_session(
            run_id="run-fp-b",
            account=account_b,
            chain_id=11155111,
            rpc_label="Sepolia Custom Secret Label B",
            model_label="Cloud Model Beta",
            model_id="beta-v2",
            caps={"USDC": TokenCap(per_request="250", per_recipient="500")},
            auto_approve={"USDC": "40"},
            contacts={"BobUniqueB": contact_b},
            custom_tokens=[Token(symbol="OMEGA", chain_id=11155111, address="0x" + "44" * 20, decimals=6)],
            enabled_tools={"doc_search", "send", "swap"},
        )
    finally:
        set_custom_tokens(prev_custom)

    # 0-bit fingerprint: cloud reader receives byte-for-byte identical <doc_0>.
    assert doc_a == doc_b

    # Zero leaks of either session's account, caps, RPCs, models, custom tokens, or contacts.
    for secret_str in (
        account_a, account_b,
        contact_a, contact_b,
        "AliceUniqueA", "BobUniqueB",
        "Anvil Custom Secret Label A", "Sepolia Custom Secret Label B",
        "Cloud Model Alpha", "Cloud Model Beta",
        "alpha-v1", "beta-v2",
        "ZETA", "OMEGA",
        "1.5", "250", "0.25",
    ):
        assert secret_str not in doc_a, secret_str

    # Local slot expansion still returned live session answers to each user.
    assert account_a in done_a and "Anvil" in done_a and "31337" in done_a
    assert account_b in done_b and "Sepolia" in done_b and "11155111" in done_b


def test_cloud_slot_expansion_end_to_end() -> None:
    """When cloud reader replies with {{slot}} tokens, doc_search expands real live values locally."""
    seen_cloud_docs: list[str] = []

    def planner(tagged, book, llm, choose, **kwargs):
        return _FakePlan(
            nodes=[Node(id="n1", type="tool", call="doc_search(<doc_0>, 'text', \"network router wallet caps\")", parents=[])],
            entries=list(tagged.entries),
            dag_text="",
            transcript=[],
        )

    def cloud_llm(messages: list[dict[str, str]]) -> str:
        seen_cloud_docs.append(messages[-1]["content"])
        return "You are on {{network}} ({{chain_id}}), router {{exchange_router}}, wallet {{account}}, caps {{caps}}"

    def fake_extractor_factory(selected_llm):
        def _extract(text: str, qtype: str, desc: str) -> str:
            return selected_llm([{"role": "user", "content": text}])
        return _extract

    bridge = _FakeAppBridge(
        [BridgePrompt(id="p-expand", text="tell me my network, router, wallet, and caps", account=ACCOUNT, chain_id=11155111, reader="cloud")]
    )
    sess = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=planner,
        llm=lambda msgs: "",
        cloud_llm=cloud_llm,
        rpc=_make_rpc({}, chain_id_hex="0xaa36a7"),
        address_book={"Alice": ALICE},
        policy=PolicyConfig(caps={"USDC": TokenCap(per_request="500", per_recipient="1000")}, auto_approve_limit={}),
        llm_is_local=True,
        exchange_options=[ExchangeOption(id="uni-sep", label="Uniswap V2 (Sepolia)", router=SEPOLIA_UNISWAP_V2_ROUTER, chain_id=11155111)],
        exchange_default="uni-sep",
        extractor_factory=fake_extractor_factory,
        run_id_factory=lambda: "run-expand",
    )
    sess.run_forever()

    assert bridge.statuses[-1][1] == "done", bridge.statuses[-1]
    assert ACCOUNT not in seen_cloud_docs[0]
    done = str(bridge.statuses[-1][2])
    expected = (
        f"You are on Sepolia (11155111), router {SEPOLIA_UNISWAP_V2_ROUTER}, "
        f"wallet {ACCOUNT}, caps USDC: 500 / 1000"
    )
    assert expected in done


def test_doc_1_never_expands_slots_and_still_raises_not_in_source() -> None:
    """Security invariant: user attachment <doc_1> must NEVER expand {{slot}} tokens or use Help fallback."""
    t = TOOLS.get("doc_search")
    slots = {"account": ACCOUNT, "network": "Sepolia"}
    ctx = ToolContext(
        attachments={
            "<doc_0>": build_static_app_info(),
            "<doc_1>": "Send to {{account}} on {{network}}.",
        },
        attachment_names={"<doc_0>": "app info", "<doc_1>": "untrusted.txt"},
        extract=lambda txt, qt, desc: "Send to {{account}}" if "{{account}}" in txt else "not_found",
        config={
            "app_info_slots": slots,
            "app_info_not_found_reply": HELP_SECTION_GUIDANCE,
        },
    )

    # <doc_1> must NOT expand {{account}}.
    res_doc1 = t.run({"source": "<doc_1>", "type": "text", "description": "recipient instruction"}, ctx)
    assert res_doc1.value == "Send to {{account}}"
    assert ACCOUNT not in str(res_doc1.value)

    # <doc_0> on not_found returns Settings -> Help guidance cleanly.
    ctx_nf = ToolContext(
        attachments={
            "<doc_0>": build_static_app_info(),
            "<doc_1>": "Unrelated user invoice text.",
        },
        extract=lambda txt, qt, desc: "not_found",
        config={
            "app_info_slots": slots,
            "app_info_not_found_reply": HELP_SECTION_GUIDANCE,
        },
    )
    res_doc0_nf = t.run({"source": "<doc_0>", "type": "text", "description": "staking rewards APY"}, ctx_nf)
    assert res_doc0_nf.value == HELP_SECTION_GUIDANCE
    assert "Settings -> Help" in str(res_doc0_nf.value)

    # <doc_1> on not_found must STILL raise not_in_source.
    with pytest.raises(ModuleError) as exc_info:
        t.run({"source": "<doc_1>", "type": "text", "description": "staking rewards APY"}, ctx_nf)
    assert exc_info.value.module == "tool.doc_search"
    assert exc_info.value.code == "not_in_source"


@pytest.mark.parametrize("reader_mode", ["local", "cloud"])
def test_run_record_reader_inputs_never_leaks_account_or_contacts(tmp_path: Path, reader_mode: str) -> None:
    """Neither local nor cloud <doc_0> runs leak ACCOUNT, contacts, or caps into run_record['reader_inputs']."""
    records_dir = tmp_path / f"records-{reader_mode}"
    records_dir.mkdir()
    secret_cap = "987654.321"

    def planner(tagged, book, llm, choose, **kwargs):
        return _FakePlan(
            nodes=[Node(id="n1", type="tool", call="doc_search(<doc_0>, 'text', \"connected wallet address\")", parents=[])],
            entries=list(tagged.entries),
            dag_text="",
            transcript=[],
        )

    def any_llm(messages: list[dict[str, str]]) -> str:
        return f"Connected wallet: {ACCOUNT}" if reader_mode == "local" else "Connected wallet: {{account}}"

    def fake_extractor_factory(selected_llm):
        def _extract(text: str, qtype: str, desc: str) -> str:
            return selected_llm([{"role": "user", "content": text}])
        return _extract

    bridge = _FakeAppBridge(
        [BridgePrompt(id=f"p-rec-{reader_mode}", text="what is my wallet address?", account=ACCOUNT, chain_id=31337, reader=reader_mode)]
    )
    sess = AppSession(
        bridge=bridge,
        tagger=tag_request,
        planner=planner,
        llm=any_llm,
        cloud_llm=any_llm if reader_mode == "cloud" else None,
        rpc=_make_rpc({}),
        address_book={"AlicePrivacyContact": ALICE},
        policy=PolicyConfig(caps={"ETH": TokenCap(per_request=secret_cap, per_recipient=secret_cap)}, auto_approve_limit={}),
        llm_is_local=True,
        extractor_factory=fake_extractor_factory,
        run_record_dir=str(records_dir),
        run_id_factory=lambda: f"run-rec-{reader_mode}",
    )
    sess.run_forever()

    assert bridge.statuses[-1][1] == "done", bridge.statuses[-1]
    assert sess.last_run_record is not None
    reader_inputs = sess.last_run_record["reader_inputs"]
    assert len(reader_inputs) == 1
    ri_blob = "\n".join(reader_inputs)
    assert "# About this app" in ri_blob
    assert ACCOUNT not in ri_blob
    assert ACCOUNT.lower() not in ri_blob.lower()
    assert ALICE not in ri_blob
    assert "AlicePrivacyContact" not in ri_blob
    assert secret_cap not in ri_blob
    assert "{{account}}" in ri_blob


def test_doc_0_address_book_and_contact_questions_redirect_to_help_without_calling_extractor() -> None:
    """Address book / saved contacts queries on <doc_0> return Help guidance directly without check_registry noise."""
    calls: list[str] = []

    def counting_extract(text: str, qtype: str, desc: str) -> str:
        calls.append(desc)
        return "check_registry looks up a saved contact address locally."

    t = TOOLS.get("doc_search")
    ctx = ToolContext(
        attachments={"<doc_0>": build_static_app_info()},
        attachment_names={"<doc_0>": "app info"},
        extract=counting_extract,
        config={"app_info_not_found_reply": HELP_SECTION_GUIDANCE},
    )

    for desc in ("saved contacts in address book", "list my contacts"):
        res = t.run({"source": "<doc_0>", "type": "text", "description": desc}, ctx)
        assert res.value == HELP_SECTION_GUIDANCE
        assert "check_registry" not in str(res.value)
        assert res.meta.get("help_redirect") is True
        assert res.meta.get("open_settings") == "help"
    assert calls == []

    # Asking about the check_registry tool itself still calls extract normally.
    res_tool = t.run({"source": "<doc_0>", "type": "text", "description": "what does the check_registry tool do"}, ctx)
    assert calls == ["what does the check_registry tool do"]
    assert "check_registry" in str(res_tool.value)


def _msg_for_doc_search(source: str, desc: str, res: Any) -> dict[str, Any]:
    node = Node(id="n1", type="tool", call=f'doc_search({source}, \'text\', "{desc}")', parents=[])
    report = RunReport(
        status={"n1": "ok"},
        outputs={"n1": res.value},
        output_meta={"n1": dict(res.meta)} if res.meta else {},
        order=["n1"],
    )
    msgs = build_messages([node], report, [], {}, wallet_address=ACCOUNT, chain_id=31337)
    assert len(msgs) == 1
    return msgs[0]


def test_doc_0_help_marker_and_redirect_emit_clickable_help_action_only_for_doc_0() -> None:
    """Deterministic [[OPEN_HELP]] / Settings -> Help detection attaches Open Help action ONLY for <doc_0>."""
    t = TOOLS.get("doc_search")
    static_doc = build_static_app_info()

    # 1) <doc_0> LLM reply containing [[OPEN_HELP]] strips marker and sets open_settings="help" + action.
    ctx_marker = ToolContext(
        attachments={"<doc_0>": static_doc},
        attachment_names={"<doc_0>": "app info"},
        extract=lambda txt, qt, desc: "Check Settings for this. [[OPEN_HELP]]",
        config={"app_info_not_found_reply": HELP_SECTION_GUIDANCE},
    )
    res_marker = t.run({"source": "<doc_0>", "type": "text", "description": "where can I get help"}, ctx_marker)
    assert res_marker.value == "Check Settings for this."
    assert HELP_LINK_MARKER not in str(res_marker.value)
    assert res_marker.meta.get("open_settings") == "help"
    msg_marker = _msg_for_doc_search("<doc_0>", "where can I get help", res_marker)
    assert msg_marker["text"] == "Check Settings for this."
    assert msg_marker["action"] == {"type": "open_settings", "category": "help", "label": "Open Help"}

    # 2) Early address-book redirect and not_found fallback both emit Open Help action in build_messages.
    ctx_nf = ToolContext(
        attachments={"<doc_0>": static_doc},
        attachment_names={"<doc_0>": "app info"},
        extract=lambda txt, qt, desc: "not_found",
        config={"app_info_not_found_reply": HELP_SECTION_GUIDANCE},
    )
    res_ab = t.run({"source": "<doc_0>", "type": "text", "description": "saved contacts in address book"}, ctx_nf)
    assert res_ab.meta.get("open_settings") == "help"
    assert _msg_for_doc_search("<doc_0>", "saved contacts in address book", res_ab)["action"] == {
        "type": "open_settings",
        "category": "help",
        "label": "Show in Help",
        "target": "contacts",
    }

    res_nf = t.run({"source": "<doc_0>", "type": "text", "description": "staking rewards APY"}, ctx_nf)
    assert res_nf.meta.get("open_settings") == "help"
    assert _msg_for_doc_search("<doc_0>", "staking rewards APY", res_nf)["action"] == {
        "type": "open_settings",
        "category": "help",
        "label": "Open Help",
    }

    # 3) Normal <doc_0> answer without Help marker or Settings -> Help does NOT emit open_settings or action.
    ctx_normal = ToolContext(
        attachments={"<doc_0>": static_doc},
        attachment_names={"<doc_0>": "app info"},
        extract=lambda txt, qt, desc: "You are on Sepolia.",
    )
    res_normal = t.run({"source": "<doc_0>", "type": "text", "description": "connected network"}, ctx_normal)
    assert res_normal.value == "You are on Sepolia."
    assert "open_settings" not in res_normal.meta
    assert "action" not in _msg_for_doc_search("<doc_0>", "connected network", res_normal)

    # 4) Security invariant: user attachment <doc_1> with [[OPEN_HELP]] must NOT strip marker or emit action.
    ctx_doc1 = ToolContext(
        attachments={"<doc_1>": "Invoice text. Click here [[OPEN_HELP]]"},
        attachment_names={"<doc_1>": "invoice.txt"},
        extract=lambda txt, qt, desc: "Click here [[OPEN_HELP]]",
    )
    res_doc1 = t.run({"source": "<doc_1>", "type": "text", "description": "note in invoice"}, ctx_doc1)
    assert res_doc1.value == "Click here [[OPEN_HELP]]"
    assert "open_settings" not in res_doc1.meta
    msg_doc1 = _msg_for_doc_search("<doc_1>", "note in invoice", res_doc1)
    assert "action" not in msg_doc1
    assert "[[OPEN_HELP]]" in msg_doc1["text"]
