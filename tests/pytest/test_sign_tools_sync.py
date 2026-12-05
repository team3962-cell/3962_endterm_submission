"""Verify runner._SIGN_TOOLS includes every registered exec_class='sign' tool."""

from access_layer.runner.run import _SIGN_TOOLS
from access_layer.tools import TOOLS


def test_sign_tools_matches_registry():
    registered_sign_tools = {
        name for name in TOOLS.names() if getattr(TOOLS.get(name), "exec_class", None) == "sign"
    }
    missing = registered_sign_tools - _SIGN_TOOLS
    assert not missing, f"Registered sign tools missing from _SIGN_TOOLS: {sorted(missing)}"
