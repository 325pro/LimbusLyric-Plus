#!/usr/bin/env python3
"""Direct launcher for WuxianLyric (无限歌词) v3.0.0."""

from __future__ import annotations

import sys
from pathlib import Path

_DESKTOP_DIR = Path(__file__).resolve().parent
if str(_DESKTOP_DIR) not in sys.path:
    sys.path.insert(0, str(_DESKTOP_DIR))

from wuxian_lyric.app import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
