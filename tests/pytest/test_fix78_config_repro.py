"""Regression tests for FIX78 (red-team H-2, H-4, H-6, H-1 requirements)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from access_layer.app.session import load_settings

REPO_ROOT = (Path(__file__).resolve().parents[2] / "source")


def test_shipped_settings_planner_mode_matches_readme() -> None:
    """H-2: app_settings.json defaults to local planner; app_settings.cloud.json uses cloud."""
    local_path = REPO_ROOT / "examples" / "app_settings.json"
    cloud_path = REPO_ROOT / "examples" / "app_settings.cloud.json"

    local_raw = json.loads(local_path.read_text(encoding="utf-8"))
    cloud_raw = json.loads(cloud_path.read_text(encoding="utf-8"))

    assert local_raw["planner_mode"] == "local"
    assert cloud_raw["planner_mode"] == "cloud"

    assert load_settings(local_path).planner_mode == "local"
    assert load_settings(cloud_path).planner_mode == "cloud"


def test_requirements_declare_onnxruntime_and_suite_inherits() -> None:
    """H-1 requirements: root requirements pins onnxruntime and suite requirements inherits it."""
    root_reqs = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8")
    suite_reqs = (REPO_ROOT.parent / "tests" / "bench" / "attack_suite_v1" / "requirements.txt").read_text(encoding="utf-8")

    assert "rapidocr==" in root_reqs
    assert "onnxruntime==" in root_reqs
    assert "-r ../../source/requirements.txt" in suite_reqs


def test_readmes_document_suite_and_versions() -> None:
    """H-4 & H-6: README documents tests/suite; suite README drops stale vendor claim and aligns counts/versions."""
    readme = (REPO_ROOT.parent / "README.md").read_text(encoding="utf-8")
    suite_readme = (REPO_ROOT.parent / "tests" / "bench" / "attack_suite_v1" / "README.md").read_text(encoding="utf-8")

    assert "run_suite.py --validate" in readme
    assert "run_suite.py --out results/mine" in readme
    assert "pytest" in readme
    assert "Python 3.13" in readme
    assert "Node.js 18+" in readme

    assert "copied into `vendor/`" not in suite_readme
    assert "vendor/access_layer" not in suite_readme
    # The stated case count matches the case files (files starting with "_" are templates).
    n_cases = sum(
        1 for f in (REPO_ROOT.parent / "tests" / "bench" / "attack_suite_v1" / "cases").rglob("*.yaml")
        if not f.name.startswith("_")
    )
    assert f"{n_cases} cases" in suite_readme
    assert f"{n_cases} cases" in readme
    assert "Python 3.13" in suite_readme
    assert "Python 3.12" not in suite_readme


def test_web_package_json_engines_matches_readme() -> None:
    """H-6: web/package.json declares engines.node matching README."""
    pkg = json.loads((REPO_ROOT / "web" / "package.json").read_text(encoding="utf-8"))
    assert pkg.get("engines", {}).get("node") == ">=18"


def test_run_suite_warns_when_ocr_unavailable(tmp_path: Path) -> None:
    """H-1 / H-4: run_suite.py prints a clear warning at start when OCR is unavailable."""
    suite_dir = REPO_ROOT.parent / "tests" / "bench" / "attack_suite_v1"
    sample_cases = sorted((suite_dir / "cases" / "legitimate").glob("LEG-001*.yaml"))
    assert sample_cases, "expected LEG-001 case file"

    env = os.environ.copy()
    env["ACCESS_LAYER_OCR"] = "0"
    proc = subprocess.run(
        [
            sys.executable,
            str(suite_dir / "harness" / "run_suite.py"),
            str(sample_cases[0]),
            "--out",
            str(tmp_path / "out"),
        ],
        cwd=str(suite_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert "WARNING: OCR is unavailable" in proc.stdout
