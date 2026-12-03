"""Narrate confirmed observations without delaying photo checks or the final reply."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

from .agent import FUNDUS_PROGRESS
from .llm import LLMClient, LLMUnavailable


class FundusProgress:
    def __init__(self, client: LLMClient, emit: Callable[[str], None]) -> None:
        self._client = client
        self._emit = emit
        self._executor = ThreadPoolExecutor(max_workers=1)
        self._lock = Lock()
        self._latest = 0
        self._closed = False
        self._has_text = False

    def report(self, fact: str) -> None:
        with self._lock:
            self._latest += 1
            self._executor.submit(self._write, fact, self._latest)

    def _write(self, fact: str, sequence: int) -> None:
        with self._lock:
            if self._closed or sequence != self._latest:
                return
        first_piece = True

        def append(text: str) -> None:
            nonlocal first_piece
            with self._lock:
                if self._closed or not text or (first_piece and not text.strip()):
                    return
                if first_piece and self._has_text:
                    self._emit(" ")
                self._emit(text)
                first_piece = False
                self._has_text = True

        try:
            self._client.stream_progress(fact, system=FUNDUS_PROGRESS, on_text=append)
        except LLMUnavailable:
            # The final reply has its own model call and error handling.
            return

    def close(self) -> None:
        with self._lock:
            self._closed = True
        self._executor.shutdown(wait=False, cancel_futures=True)
