"""Thread-safe fixed-size ring buffer for multi-channel samples.

The serial/emulator thread appends; the GUI thread snapshots. A lock guards the
small critical sections (index math + copies), which is more than fast enough at
EEG sample rates.
"""
from __future__ import annotations

import threading

import numpy as np


class RingBuffer:
    def __init__(self, num_channels: int, length: int):
        self.num_channels = num_channels
        self.length = length
        self._buf = np.zeros((num_channels, length), dtype=np.float64)
        self._count = 0                      # total samples ever written
        self._lock = threading.Lock()

    def append(self, sample) -> None:
        """Append one sample vector (one value per channel)."""
        with self._lock:
            self._buf = np.roll(self._buf, -1, axis=1)
            self._buf[:, -1] = sample
            self._count += 1

    def snapshot(self) -> np.ndarray:
        """Return a copy of the current buffer, shape (num_channels, length)."""
        with self._lock:
            return self._buf.copy()

    @property
    def total_written(self) -> int:
        with self._lock:
            return self._count
