"""Answers from the app info document can open Settings -> Help at one section or answer."""
from __future__ import annotations

import re
from pathlib import Path

from access_layer.app.app_info import build_app_info, build_static_app_info, help_link
from access_layer.app.messages import build_messages
from access_layer.core import ToolContext
from access_layer.core.help_topics import HELP_SECTIONS, HELP_TOPIC_IDS
from access_layer.dag.executor import RunReport
from access_layer.dag.models import Node
from access_layer.front.extractor import MAX_EXTRACT_CHARS
from access_layer.tools import TOOLS

from test_app_info import _info

REPO = (Path(__file__).resolve().parents[2] / "source")


def _ts_topics() -> list[tuple[str, str, list[tuple[str, str]]]]:
    ts = (REPO / "web" / "src" / "helpContent.ts").read_text(encoding="utf-8")
    body = ts[ts.index("export const HELP_SECTIONS") : ts.index("export const HELP_MESSAGES")]
    out: list[tuple[str, str, list[tuple[str, str]]]] = []
    for m in re.finditer(r'^( {4}| {8})id: "([a-z0-9-]+)",\n\s+(title|q): "((?:[^"\\]|\\.)*)"', body, re.M):
        _indent, ident, kind, text = m.groups()
        text = text.replace('\\"', '"')
        if kind == "title":
            out.append((ident, text, []))
        else:
            out[-1][2].append((ident, text))
    return out


def test_python_topics_match_the_help_page():
    py = [(sid, title, list(items)) for sid, title, items in HELP_SECTIONS]
    assert py == _ts_topics(), "update src/access_layer/core/help_topics.py to match web/src/helpContent.ts"


def test_info_document_links_every_topic_and_stays_readable():
    for doc in (build_app_info(_info()), build_static_app_info()):
        for topic in HELP_TOPIC_IDS:
            assert help_link(topic) in doc
        assert len(doc) < MAX_EXTRACT_CHARS  # the reader refuses longer text


def _message(answer: str, meta_extra: dict | None = None) -> dict:
    t = TOOLS.get("doc_search")
    ctx = ToolContext(
        attachments={"<doc_0>": build_static_app_info()},
        attachment_names={"<doc_0>": "app info"},
        extract=lambda txt, qt, desc: answer,
    )
    res = t.run({"source": "<doc_0>", "type": "text", "description": "how do I stop a running request"}, ctx)
    node = Node(id="n1", type="tool", call="doc_search(<doc_0>, 'text', \"how do I stop a running request\")", parents=[])
    report = RunReport(status={"n1": "ok"}, outputs={"n1": res.value}, output_meta={"n1": dict(res.meta)}, order=["n1"])
    return build_messages([node], report, [], {}, wallet_address="0x" + "11" * 20, chain_id=31337)[0]


def test_answer_with_a_topic_marker_opens_that_answer():
    msg = _message("Settings -> Help explains it. [[OPEN_HELP:stop]]")
    assert "[[OPEN_HELP" not in msg["text"]
    assert msg["action"] == {
        "type": "open_settings",
        "category": "help",
        "label": "Show in Help",
        "target": "stop",
    }


def test_unknown_topic_falls_back_to_plain_open_help():
    msg = _message("Settings -> Help explains it. [[OPEN_HELP:not-a-topic]]")
    assert msg["action"] == {"type": "open_settings", "category": "help", "label": "Open Help"}
    assert "[[OPEN_HELP" not in msg["text"]
