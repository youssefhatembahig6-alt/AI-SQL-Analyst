"""Generate the Colab notebook from its readable Python source.

`colab/service_b_qwen_ngrok.py` is the single source of truth — it reviews and
diffs like normal code. This turns it into `colab/service_b_qwen_ngrok.ipynb` so it
can be opened directly in VS Code or uploaded to Colab, with no copy-pasting out of
triple-quoted strings.

    myenv\\Scripts\\python.exe scripts/build_notebook.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "colab" / "service_b_qwen_ngrok.py"
TARGET = ROOT / "colab" / "service_b_qwen_ngrok.ipynb"

SEPARATOR = "# " + "=" * 77


def _cell(kind: str, source: str) -> dict:
    lines = source.rstrip().split("\n")
    payload = [line + "\n" for line in lines[:-1]] + [lines[-1]]
    if kind == "markdown":
        return {"cell_type": "markdown", "metadata": {}, "source": payload}
    return {
        "cell_type": "code",
        "execution_count": None,
        "metadata": {},
        "outputs": [],
        "source": payload,
    }


def build() -> list[dict]:
    text = SOURCE.read_text(encoding="utf-8")
    blocks = text.split(SEPARATOR)
    cells: list[dict] = []

    header = blocks[0].strip().strip('"')
    cells.append(
        _cell(
            "markdown",
            "# Service B — Qwen2.5-7B-Instruct\n\n"
            "OpenAI-compatible endpoint for the AI SQL Analyst backend.\n\n"
            "**Runtime → Change runtime type → T4 GPU** before running anything.\n\n"
            "Generated from `colab/service_b_qwen_ngrok.py` — edit that file and "
            "re-run `scripts/build_notebook.py` rather than editing this notebook.\n\n"
            "---\n\n```\n" + header.strip() + "\n```",
        )
    )

    # Each section is: a comment header, then optionally a triple-quoted code body.
    for i in range(1, len(blocks) - 1, 2):
        comment = blocks[i]
        body = blocks[i + 1] if i + 1 < len(blocks) else ""

        title_match = re.search(r"#\s*(CELL [^\n]*|ALTERNATIVE[^\n]*)", comment)
        title = title_match.group(1).strip() if title_match else "Notes"

        notes = "\n".join(
            line.lstrip("# ").rstrip()
            for line in comment.strip().split("\n")
            if line.strip().startswith("#")
        )
        notes = re.sub(r"^\s*" + re.escape(title) + r"\s*", "", notes).strip()
        cells.append(_cell("markdown", f"## {title}\n\n{notes}" if notes else f"## {title}"))

        code_match = re.search(r'"""(.*?)"""', body, re.DOTALL)
        if code_match:
            code = code_match.group(1).strip("\n")
            if code.strip():
                cells.append(_cell("code", code))

    return cells


def main() -> int:
    if not SOURCE.is_file():
        print(f"FAIL  Source not found: {SOURCE}")
        return 1

    notebook = {
        "cells": build(),
        "metadata": {
            "accelerator": "GPU",
            "colab": {"provenance": [], "gpuType": "T4"},
            "kernelspec": {"display_name": "Python 3", "name": "python3"},
            "language_info": {"name": "python"},
        },
        "nbformat": 4,
        "nbformat_minor": 0,
    }

    TARGET.write_text(json.dumps(notebook, indent=1) + "\n", encoding="utf-8")
    code_cells = sum(1 for c in notebook["cells"] if c["cell_type"] == "code")
    print(f"OK    Wrote {TARGET.relative_to(ROOT)}")
    print(f"      {len(notebook['cells'])} cells ({code_cells} code, "
          f"{len(notebook['cells']) - code_cells} markdown)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
