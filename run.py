#!/usr/bin/env python3
"""One-command launcher for ScamGraph (Windows and Linux).

Usage:
    python run.py
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_DIR = ROOT / ".venv"
REQ_FILE = ROOT / "requirements.txt"
WORLD_FILE = ROOT / "world" / "observations.jsonl"


def venv_python() -> Path:
    if os.name == "nt":
        return VENV_DIR / "Scripts" / "python.exe"
    return VENV_DIR / "bin" / "python"


def ensure_venv() -> Path:
    py = venv_python()
    if not py.exists():
        print("[ScamGraph] Creating virtual environment at .venv ...")
        subprocess.check_call([sys.executable, "-m", "venv", str(VENV_DIR)])
    return py


def ensure_packages(py: Path) -> None:
    check_code = (
        "import fastapi, uvicorn, networkx, reportlab, pytest, httpx, multipart"
    )
    probe = subprocess.run(
        [str(py), "-c", check_code],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if probe.returncode != 0:
        print("[ScamGraph] Installing pinned dependencies from requirements.txt ...")
        subprocess.check_call(
            [str(py), "-m", "pip", "install", "--quiet", "-r", str(REQ_FILE)]
        )


def ensure_world(py: Path) -> None:
    if not WORLD_FILE.exists():
        print("[ScamGraph] Generating synthetic world ...")
        subprocess.check_call([str(py), str(ROOT / "world" / "generate.py")])


def main() -> None:
    os.chdir(ROOT)
    py = ensure_venv()
    ensure_packages(py)
    ensure_world(py)

    host = os.environ.get("SCAMGRAPH_HOST", "127.0.0.1")
    port = os.environ.get("SCAMGRAPH_PORT", "8000")
    url = f"http://{host}:{port}"
    print("=" * 60)
    print(f"ScamGraph UI & API ready at: {url}")
    print("All data is synthetic (.example domains, TEST-NET IPs, +91-00000-NNNNN).")
    print("Press Ctrl+C to stop.")
    print("=" * 60)

    cmd = [
        str(py),
        "-m",
        "uvicorn",
        "scamgraph.api:app",
        "--host",
        host,
        "--port",
        str(port),
    ]
    raise SystemExit(subprocess.call(cmd))


if __name__ == "__main__":
    main()
