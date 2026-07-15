"""Configuration for the EEG acquisition/visualization app.

A single dataclass holds everything the pipeline needs so the firmware and the
host agree on sample rate, channel count, and the counts->volts scaling.
"""
from __future__ import annotations

from dataclasses import dataclass

# ADS1115 full-scale voltage for each PGA gain setting (volts, single-sided).
# LSB (volts/count) = full_scale / 32768.  Must match ADC_GAIN in the firmware.
ADS1115_FULL_SCALE = {
    "GAIN_TWOTHIRDS": 6.144,
    "GAIN_ONE": 4.096,
    "GAIN_TWO": 2.048,
    "GAIN_FOUR": 1.024,   # firmware default (31.25 uV/LSB)
    "GAIN_EIGHT": 0.512,
    "GAIN_SIXTEEN": 0.256,
}


@dataclass
class Config:
    # --- transport ---
    port: str | None = None          # e.g. "COM5" or "/dev/ttyACM0"; None with --simulate
    baud: int = 500000               # must match SERIAL_BAUD in the firmware
                                     # (exact divisor on 16 MHz AVR; avoid 460800 there)

    # --- acquisition (must match the firmware) ---
    fs: int = 250                    # per-channel sampling rate (Hz)
    num_channels: int = 1
    adc_gain: str = "GAIN_FOUR"      # PGA setting used by the firmware

    # --- analog front-end ---
    # Total voltage gain of the external analog amplifier chain, used to refer the
    # displayed signal back to the electrode input (input-referred microvolts).
    # Set this to match your front-end's measured gain.
    analog_gain: float = 1800.0

    # --- filtering ---
    bandpass: tuple[float, float] = (0.5, 40.0)   # Hz
    notch_freq: float = 50.0         # mains frequency: 50 (EU/Africa) or 60 (US)
    notch_q: float = 30.0

    # --- display ---
    window_seconds: float = 5.0      # visible time window per channel

    def volts_per_count(self) -> float:
        """ADC least-significant-bit size in volts for the configured gain."""
        return ADS1115_FULL_SCALE[self.adc_gain] / 32768.0

    def counts_to_microvolts(self, counts):
        """Convert raw int16 ADC counts to input-referred microvolts."""
        volts_at_adc = counts * self.volts_per_count()
        return (volts_at_adc / self.analog_gain) * 1e6

    @property
    def buffer_length(self) -> int:
        return int(self.fs * self.window_seconds)
