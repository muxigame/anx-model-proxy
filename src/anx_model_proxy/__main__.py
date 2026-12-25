"""Entry point: ``python -m anx_model_proxy [--transport http --host 127.0.0.1 --port 8411]``."""
from __future__ import annotations

import sys

from mcpkit import Service, main

from . import __version__
from .server import build_server


def cli(argv: list[str] | None = None) -> int:
    return main(
        __file__,
        build_server,
        version=__version__,
        argv=argv,
        description="Agent Nexus plugin: multi-account Codex / Claude Code / Gemini reverse proxy pool",
    )


if __name__ == "__main__":
    sys.exit(cli())
