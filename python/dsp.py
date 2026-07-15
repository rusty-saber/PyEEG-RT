"""Digital signal processing for the EEG stream.

`StreamingFilter` applies a causal band-pass + mains notch in real time, keeping
per-channel filter state (`zi`) across calls so it can be fed sample-by-sample or
in small blocks without discontinuities. Use `offline_bandpass` (zero-phase
`filtfilt`) only on fully recorded data, never in the live path.
"""
from __future__ import annotations

import numpy as np
from scipy import signal

from config import Config

# numpy renamed trapz -> trapezoid in 2.0 and removed the old name in 2.4, while
# 1.x only has trapz. Prefer the new name, fall back to the old one.
try:
    from numpy import trapezoid as _trapz
except ImportError:  # numpy < 2.0
    from numpy import trapz as _trapz


def design_sos(cfg: Config) -> np.ndarray:
    """Build the combined band-pass + notch as one second-order-sections array."""
    nyq = cfg.fs / 2.0
    low = max(cfg.bandpass[0] / nyq, 1e-4)
    high = min(cfg.bandpass[1] / nyq, 0.999)
    bp = signal.butter(4, [low, high], btype="bandpass", output="sos")

    # IIR notch at the mains frequency, converted to sos and stacked on the bp.
    b, a = signal.iirnotch(cfg.notch_freq, cfg.notch_q, cfg.fs)
    notch = signal.tf2sos(b, a)
    return np.vstack([bp, notch])


class StreamingFilter:
    def __init__(self, cfg: Config):
        self.num_channels = cfg.num_channels
        self.sos = design_sos(cfg)
        zi0 = signal.sosfilt_zi(self.sos)              # (n_sections, 2)
        # One independent state per channel.
        self._zi = [zi0.copy() for _ in range(self.num_channels)]

    def process(self, block: np.ndarray) -> np.ndarray:
        """Filter a block shaped (num_channels, n); returns the same shape.

        Filter state is preserved between calls, so streaming a signal in chunks
        yields the same result as filtering it all at once.
        """
        block = np.atleast_2d(np.asarray(block, dtype=np.float64))
        out = np.empty_like(block)
        for ch in range(self.num_channels):
            out[ch], self._zi[ch] = signal.sosfilt(
                self.sos, block[ch], zi=self._zi[ch]
            )
        return out


def offline_bandpass(data: np.ndarray, cfg: Config) -> np.ndarray:
    """Zero-phase band-pass + notch for recorded data (offline analysis only)."""
    sos = design_sos(cfg)
    data = np.atleast_2d(np.asarray(data, dtype=np.float64))
    return np.vstack([signal.sosfiltfilt(sos, row) for row in data])


def band_power(data: np.ndarray, fs: int, band: tuple[float, float]) -> float:
    """Average power in a frequency band via Welch's method (for the FFT check)."""
    data = np.asarray(data, dtype=np.float64).ravel()
    f, pxx = signal.welch(data, fs=fs, nperseg=min(len(data), 256))
    mask = (f >= band[0]) & (f <= band[1])
    if not np.any(mask):
        return 0.0
    return float(_trapz(pxx[mask], f[mask]))
