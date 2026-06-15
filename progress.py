"""A minimal CLI progress bar for long-running runs (rendering + LLM calls).

Writes to stderr so it never pollutes stdout (important for `--json`). When
stderr is a TTY it animates a single in-place line (spinner + bar + percent +
label) from a daemon thread, so the user sees motion even while a blocking call
(a headless page render or an LLM request) is in flight. When stderr is not a
TTY it falls back to plain milestone lines, and when disabled it is a no-op.

The percentage is honest, not faked: the caller advances it across known
pipeline phases (ingest -> extract -> match -> log), and the ingest phase
reports real per-page progress as pages are fetched/rendered.
"""

from __future__ import annotations

import shutil
import sys
import threading
import time
from typing import Optional, TextIO

SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
FILL = "█"
EMPTY = "░"


class ProgressBar:
    """Animated stderr progress bar. Disabled (no-op) when ``enabled`` is False."""

    def __init__(
        self,
        enabled: bool = True,
        stream: Optional[TextIO] = None,
        width: int = 24,
        interval: float = 0.1,
    ) -> None:
        self._stream: TextIO = stream or sys.stderr
        self._enabled = enabled
        self._animated = enabled and self._stream.isatty()
        self._width = width
        self._interval = interval

        self._fraction = 0.0
        self._label = ""
        self._spin = 0
        self._last_len = 0

        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """Begin animating (TTY only). Safe to call when disabled."""
        if self._animated:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def update(self, fraction: float, label: str) -> None:
        """Set the current completion fraction (0-1) and status label."""
        if not self._enabled:
            return
        with self._lock:
            self._fraction = max(0.0, min(1.0, fraction))
            self._label = label
        if not self._animated:
            self._print_plain()

    def stop(self, clear: bool = True) -> None:
        """Stop animating and either clear the line or leave it in place."""
        if not self._enabled:
            return
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=0.5)
        if self._animated:
            if clear:
                self._stream.write("\r" + " " * self._last_len + "\r")
            else:
                self._stream.write("\n")
            self._stream.flush()

    # -- internals ----------------------------------------------------------

    def _run(self) -> None:
        while not self._stop.is_set():
            self._draw()
            time.sleep(self._interval)

    def _draw(self) -> None:
        cols = shutil.get_terminal_size((80, 20)).columns
        with self._lock:
            frac, label = self._fraction, self._label
            spin = SPINNER[self._spin % len(SPINNER)]
            self._spin += 1
        bar_w = max(8, min(self._width, cols - 40))
        filled = int(frac * bar_w)
        bar = FILL * filled + EMPTY * (bar_w - filled)
        line = f"{spin} [{bar}] {int(frac * 100):3d}%  {label}"
        line = line[: cols - 1]
        pad = max(0, self._last_len - len(line))
        self._stream.write("\r" + line + " " * pad)
        self._stream.flush()
        self._last_len = len(line)

    def _print_plain(self) -> None:
        with self._lock:
            pct, label = int(self._fraction * 100), self._label
        self._stream.write(f"... {pct:3d}%  {label}\n")
        self._stream.flush()
