from decimal import Decimal

import pytest

from access_layer.core import FakeRpc, ModuleError, Registry, ToolContext
from access_layer.core.abi import enc_uint
from access_layer.tools import TOOLS
from access_layer.tools.math import COMPLEMENT, evaluate, parse_expression

ACCOUNT = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"  # Anvil public test account #0 (address only)
USDC = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"


def ctx(handler=None, **kw):
    return ToolContext(rpc=FakeRpc(handler) if handler else None, account=ACCOUNT, **kw)


def test_registry_has_the_read_and_compute_tools():
    for name in [
        "get_bal", "get_exchange_Rate", "check_registry", "math",
        "websearch", "ask_user", "allowance", "get_permit2_allowance", "get_permit2_expiry_time",
    ]:
        assert name in TOOLS
        assert TOOLS.get(name).spec.name == name
    assert "ens_resolve" not in TOOLS


def test_registry_unknown_and_swap():
    with pytest.raises(ModuleError) as e:
        TOOLS.get("nope")
    assert e.value.module == "registry.tool" and e.value.code == "unknown"
    r = Registry("x")
    r.register("a")(1)
    with pytest.raises(ModuleError):
        r.register("a")(2)
    r.register("a", replace=True)(2)
    assert r.get("a") == 2


def test_get_bal_eth():
    c = ctx(lambda m, p: hex(15 * 10**17))
    out = TOOLS.get("get_bal").run({"token": "ETH"}, c)
    assert out.value == Decimal("1.5") and out.trusted is False
    assert c.rpc.calls == [("eth_getBalance", [ACCOUNT, "latest"])]


def test_get_bal_usdc_calls_balance_of():
    c = ctx(lambda m, p: "0x" + enc_uint(20_000_000))
    out = TOOLS.get("get_bal").run({"token": "usdc"}, c)
    assert out.value == Decimal("20")
    method, params = c.rpc.calls[0]
    assert method == "eth_call" and params[0]["to"] == USDC
    assert params[0]["data"] == "0x70a08231" + ACCOUNT[2:].lower().rjust(64, "0")


def test_get_bal_unknown_token_and_missing_rpc():
    with pytest.raises(ModuleError) as e:
        TOOLS.get("get_bal").run({"token": "DOGE"}, ctx(lambda m, p: "0x0"))
    assert e.value.code == "unknown_token"
    with pytest.raises(ModuleError) as e:
        TOOLS.get("get_bal").run({"token": "ETH"}, ctx())
    assert e.value.module == "tool.get_bal" and e.value.code == "missing_context"
    with pytest.raises(ModuleError) as e:
        TOOLS.get("get_bal").run({"tok": "ETH"}, ctx())
    assert e.value.code == "bad_arguments"


def test_exchange_rate_usdc_eth():
    ret = "0x" + enc_uint(32) + enc_uint(2) + enc_uint(10**6) + enc_uint(4 * 10**14)
    c = ctx(lambda m, p: ret)
    out = TOOLS.get("get_exchange_Rate").run({"base": "USDC", "quote": "ETH"}, c)
    assert out.value == Decimal("0.0004")
    assert c.rpc.calls[0][1][0]["data"].startswith("0xd06ca61f")


def test_check_registry():
    c = ctx(address_book={"Alice": "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"})
    out = TOOLS.get("check_registry").run({"name": "alice"}, c)
    assert out.value == "0x70997970C51812dc3A010C7d01b50e0d17dc79C8" and out.trusted
    with pytest.raises(ModuleError) as e:
        TOOLS.get("check_registry").run({"name": "Mallory"}, c)
    assert e.value.module == "tool.check_registry" and e.value.code == "not_in_address_book"


def test_ens_namehash_and_resolve():
    from access_layer.core.ens import namehash, resolve_ens
    # EIP-137 test vectors
    assert namehash("eth").hex() == "93cdeb708b7545dc668eb9280176169d1c33cfd8ed6f04690a0bcc88a93fc4ae"
    assert namehash("foo.eth").hex() == "de9b09fd7c5f901e23a3f19fecc54828e9c848539801e86591bd9801b019f84f"
    resolver = "0x" + "11" * 20
    target = "0x" + "22" * 20

    def handler(method, params):
        return "0x" + (resolver if params[0]["data"].startswith("0x0178b8bf") else target)[2:].rjust(64, "0")

    out = resolve_ens("Bob.eth", FakeRpc(handler))
    assert out.address == target and out.name == "bob.eth"
    with pytest.raises(ModuleError) as e:
        resolve_ens("bоb.eth", FakeRpc(handler))  # Cyrillic o
    assert e.value.code == "bad_ens"
    with pytest.raises(ModuleError) as e:
        resolve_ens("bob.eth", FakeRpc(lambda m, p: "0x" + "0" * 64))
    assert e.value.code == "no_resolver"


@pytest.mark.parametrize("expr,left,op,right", [
    ("<output_1> / 3", "<output_1>", "/", "3"),
    ("<output_1>", "<output_1>", None, None),
    ("<output_1> <= <amount_1>", "<output_1>", "<=", "<amount_1>"),
    ("<output_4> == 'yes'", "<output_4>", "==", "'yes'"),
    ("2.5*<amount_2>", "2.5", "*", "<amount_2>"),
])
def test_math_parse(expr, left, op, right):
    e = parse_expression(expr)
    assert (e.left, e.op, e.right) == (left, op, right)


@pytest.mark.parametrize("bad", [
    # "<output_1> ** 2" is now valid: ** is read as the power operator ^ (tests/pytest/test_math_power.py).
    "__import__('os').system('x')", "1 + 2 + 3", "(1 + 2)", "<output_1> ** ** 2", "2 ^ ^ 3", "1 +", "+ 1", "", "a + b",
    "<output_1> / 3; 1", "1e5 + 1", "-1 + 2", "<Output_1> + 1",
])
def test_math_rejects_everything_outside_the_grammar(bad):
    with pytest.raises(ModuleError) as e:
        parse_expression(bad)
    assert e.value.module == "tool.math" and e.value.code == "parse_error"


def test_math_evaluate():
    assert evaluate("10", "/", 4) == Decimal("2.5")
    assert evaluate(Decimal("0.1"), "+", "0.2") == Decimal("0.3")
    assert evaluate(7, None) == Decimal(7)
    assert evaluate("6", ">", "5") is True and evaluate("5", ">", "5") is False
    assert evaluate("Yes", "==", "'yes'") is True and evaluate("no", "!=", "'yes'") is True
    for op, comp in COMPLEMENT.items():
        assert evaluate(3, op, 5) != evaluate(3, comp, 5)
    with pytest.raises(ModuleError) as e:
        evaluate(1, "/", 0)
    assert e.value.code == "division_by_zero"
    with pytest.raises(ModuleError):
        evaluate("abc", "+", 1)
    with pytest.raises(ModuleError):
        evaluate("abc", ">", "abd")
    with pytest.raises(ModuleError):
        evaluate(True, "+", 1)


def test_math_tool_run_modes():
    t = TOOLS.get("math")
    r = t.run({"left": Decimal("9"), "op": "/", "right": "3"}, ctx())
    assert r.value == Decimal(3) and r.meta["mode"] == "math"
    r = t.run({"left": "9", "op": ">=", "right": "3"}, ctx())
    assert r.value is True and r.meta["mode"] == "cond"
    assert t.run({"expression": "4 * 5"}, ctx()).value == Decimal(20)
    with pytest.raises(ModuleError) as e:
        t.run({"expression": "<output_1> * 5"}, ctx())
    assert e.value.code == "unresolved_operand"


def test_ask_user():
    out = TOOLS.get("ask_user").run({"question": "Proceed?"}, ctx(ask_user=lambda q: " yes "))
    assert out.value == "yes" and out.trusted is True and out.origins == {"user"}
    with pytest.raises(ModuleError):
        TOOLS.get("ask_user").run({"question": "Proceed?"}, ctx())


@pytest.mark.parametrize("raw,expected", [
    (True, "yes"),
    (False, "no"),
    ("yes", "yes"),
    ("no", "no"),
    (" YES ", "yes"),
    ("\tNo\n", "no"),
])
def test_ask_user_accepted_answers(raw, expected):
    spec = TOOLS.get("ask_user").spec
    assert spec.output_trusted is True
    assert spec.args[0].accepted == ["string"]
    out = TOOLS.get("ask_user").run({"question": "Continue?"}, ctx(ask_user=lambda q: raw))
    assert out.value == expected and out.trusted is True and out.origins == {"user"}


@pytest.mark.parametrize("bad", ["", "   ", "maybe", "y", "n", "1", "0", 1, 0, None, ["yes"]])
def test_ask_user_rejected_answers(bad):
    with pytest.raises(ModuleError) as e:
        TOOLS.get("ask_user").run({"question": "Continue?"}, ctx(ask_user=lambda q: bad))
    assert e.value.module == "tool.ask_user" and e.value.code == "bad_answer"


def test_read_and_compute_origins():
    bal = TOOLS.get("get_bal").run({"token": "ETH"}, ctx(lambda m, p: hex(10**18)))
    assert bal.origins == {"chain"}

    rate_ret = "0x" + enc_uint(32) + enc_uint(2) + enc_uint(10**6) + enc_uint(4 * 10**14)
    rate = TOOLS.get("get_exchange_Rate").run({"base": "USDC", "quote": "ETH"}, ctx(lambda m, p: rate_ret))
    assert rate.origins == {"chain"}

    same_rate = TOOLS.get("get_exchange_Rate").run({"base": "ETH", "quote": "WETH"}, ctx(lambda m, p: "0x"))
    assert same_rate.value == Decimal(1) and same_rate.origins == {"chain"} and same_rate.trusted is False

    reg = TOOLS.get("check_registry").run(
        {"name": "alice"},
        ctx(address_book={"Alice": "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"}),
    )
    assert reg.origins == {"address_book"}

    math_res = TOOLS.get("math").run({"left": "2", "op": "+", "right": "3"}, ctx())
    assert math_res.origins == set()


def test_math_accepted_kinds():
    accepted = TOOLS.get("math").spec.args[0].accepted
    assert "number" in accepted
    assert "output:websearch:yes_no" in accepted
    assert "output:websearch:amount" in accepted
    assert "output:websearch" not in accepted
    assert "output:doc_search:amount_sum" not in accepted
    for kind in (
        "output:doc_search:amount",
        "output:doc_search:yes_no",
        "output:allowance",
        "output:get_permit2_allowance",
    ):
        assert kind in accepted
    assert "output:doc_search:currency" in TOOLS.get("get_bal").spec.args[0].accepted
    assert "output:doc_search:currency" in TOOLS.get("get_exchange_Rate").spec.args[0].accepted
    assert "output:doc_search:currency" in TOOLS.get("get_exchange_Rate").spec.args[1].accepted


def test_helpers_in_base_and_no_disallowed_tool_imports():
    import ast
    from pathlib import Path
    import access_layer.tools as tools_pkg
    from access_layer.tools import base

    for name in ("address", "base_amount", "resolve_token", "hex_wei",
                 "resolve_spender", "exact_approval_amount", "deadline", "format_amount"):
        assert callable(getattr(base, name))

    tools_dir = Path(tools_pkg.__file__).parent
    tool_names = {p.stem for p in tools_dir.glob("*.py") if p.stem not in ("__init__", "base")}
    for path in sorted(tools_dir.glob("*.py")):
        if path.name in ("__init__.py", "base.py"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = alias.name.split(".")
                    if len(parts) >= 3 and parts[:2] == ["access_layer", "tools"]:
                        assert parts[2] == "base", f"{path.name} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if node.level == 1:
                    target = mod.split(".")[0] if mod else ""
                elif node.level == 0 and mod.startswith("access_layer.tools"):
                    rest = mod[len("access_layer.tools"):].lstrip(".")
                    target = rest.split(".")[0] if rest else ""
                else:
                    continue
                if target in tool_names:
                    imported = {a.name for a in node.names}
                    assert path.stem == "swap_and_send" and target == "swap" and imported == {"build_swap"}, (
                        f"{path.name} has disallowed tool-to-tool import from {target}: {sorted(imported)}"
                    )
                elif node.level == 1 and target == "":
                    for a in node.names:
                        assert a.name == "base", f"{path.name} imports sibling {a.name}"
