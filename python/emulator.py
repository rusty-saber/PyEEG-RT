"""Synthetic EEG source for the --simulate path.

Generates an EEG-like signal (alpha + beta rhythms), adds mains interference and
broadband noise, scales it through the analog gain, and quantizes to int16 ADC
counts -- then delivers frames through the SAME callback the SerialReader uses,
so the whole pipeline is exercised end-to-end without any hardware.
"""
from __future__ import annotations

import threading
import time

import numpy as np

from config import Config
from serial_reader import FrameCallback


class Emulator:
    def __init__(self, config: Config, on_frame: FrameCallback):
        self.cfg = config
        self.on_frame = on_frame
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._seq = 0
        self._n = 0  # global sample index (for a continuous phase)

    def _sample_microvolts(self, ch: int) -> float:
        """One input-referred microvolt sample for a channel at index self._n."""
        t = self._n / self.cfg.fs
        # Slight per-channel detuning so channels look distinct.
        alpha = 20.0 * np.sin(2 * np.pi * (10 + ch) * t)      # ~10 Hz alpha, 20 uV
        beta = 6.0 * np.sin(2 * np.pi * (20 + 2 * ch) * t)    # ~20 Hz beta, 6 uV
        mains = 15.0 * np.sin(2 * np.pi * self.cfg.notch_freq * t)  # interference
        noise = np.random.normal(0.0, 4.0)
        return alpha + beta + mains + noise

    def _counts_for(self, ch: int) -> int:
        """Convert the synthetic microvolt sample to quantized int16 ADC counts."""
        uv = self._sample_microvolts(ch)
        volts_at_adc = (uv * 1e-6) * self.cfg.analog_gain
        counts = volts_at_adc / self.cfg.volts_per_count()
        return int(np.clip(round(counts), -32768, 32767))

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)

    def _run(self) -> None:
        period = 1.0 / self.cfg.fs
        next_t = time.perf_counter()
        while not self._stop.is_set():
            counts = [self._counts_for(ch) for ch in range(self.cfg.num_channels)]
            self.on_frame(self._seq, counts)
            self._seq = (self._seq + 1) & 0xFF
            self._n += 1
            next_t += period
            sleep = next_t - time.perf_counter()
            if sleep > 0:
                time.sleep(sleep)
            else:
                next_t = time.perf_counter()  # fell behind; resync clock
