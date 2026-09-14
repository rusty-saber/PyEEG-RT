# PyEEG-RT

**Real-time EEG acquisition and visualization in Python.**

![PyEEG-RT 8-channel real-time view](docs/scope.png)

PyEEG-RT turns a low-cost Arduino + ADS1115 front-end into a real-time EEG
workstation: firmware streams samples over a compact binary protocol, and a
Python host filters, plots, and records them live. It ships with a hardware-free
simulator, so you can run and develop the entire pipeline with nothing plugged
in.

---

## Features

- **Real-time multi-channel acquisition** — 1 to N channels, sampled at a fixed,
  timer-paced rate (no blocking delays).
- **Binary framed protocol** — compact `int16` frames with a sync word, a
  sequence counter (**dropped-sample detection**), and an XOR checksum
  (**frame-integrity checking**).
- **Boot handshake** — the firmware announces its channel count / sample rate /
  gain, and the host warns on any mismatch before data flows.
- **Real DSP** — causal streaming band-pass (0.5–40 Hz) + mains notch (50/60 Hz)
  with per-channel filter state; toggle raw vs. filtered live.
- **Live visualization** — PyQtGraph multi-channel scrolling plot with a measured
  (rolling-window) sample-rate and dropped-sample readout.
- **Recording** — asynchronous CSV logging (disk I/O off the acquisition thread)
  and optional EDF export in the standard clinical format.
- **Runs without hardware** — `--simulate` drives the full stack with a synthetic
  EEG signal for demos, development, and CI.
- **Tested** — a suite covering the protocol, DSP, handshake, recording, and the
  rate meter.

## Requirements

**Software:** Python 3.10+. `pip install -r python/requirements.txt` (numpy,
scipy, pyserial; pyqtgraph + PyQt6 for the GUI; pyedflib for EDF).

**Hardware (for real acquisition):** an Arduino-compatible board, a Texas
Instruments **ADS1115** 16-bit ADC (I²C), and any EEG-grade analog front-end
(instrumentation amplifier + band-limiting filter) between the electrodes and the
ADC. PyEEG-RT is front-end agnostic — set your chain's total gain in
`python/config.py` (`analog_gain`) so the display reads input-referred microvolts.

> **Sampling ceiling:** the ADS1115 tops out at 860 samples/sec *total*, shared
> across channels — comfortable for 1–2 differential channels at ≤250 Hz. For
> higher channel counts, target a dedicated EEG AFE (e.g. TI ADS1299); the
> firmware's channel abstraction is designed to make that swap straightforward.
>
> **Safety:** never connect scalp electrodes while the host laptop is on mains
> power without proper medical-grade isolation.

## Quick start

```bash
cd python
pip install -r requirements.txt

# 1) No hardware — see the whole pipeline run on synthetic EEG
python main.py --simulate --channels 8 --fs 250

# 2) Real hardware — flash firmware/eeg_acquisition.ino, then:
python main.py --port COM5 --fs 250 --record session.csv
```

GUI keys: **F** raw/filtered · **R** re-fit amplitude · **Q** quit.

## CLI reference

| flag | meaning |
|------|---------|
| `--simulate` | use the synthetic EEG source instead of hardware |
| `--port` | serial port (e.g. `COM5`, `/dev/ttyACM0`) |
| `--fs` | per-channel sample rate (Hz); must match the firmware |
| `--channels` | number of channels; must match the firmware |
| `--mains` | notch frequency: `50` or `60` |
| `--record PATH` | record to `PATH`; `.edf` writes EDF, else CSV |
| `--headless` | run without the GUI (with `--duration`) |
| `--duration` | seconds to run in headless mode |

## Project layout

```
PyEEG-RT/
  firmware/eeg_acquisition.ino   Arduino firmware (ADS1115 -> binary serial)
  python/                        real-time host application (see python/README.md)
  docs/ARCHITECTURE.md           design + data-flow diagram
  docs/presentation.html         one-page overview (simple)
  docs/presentation-academic.html  one-page overview (technical-report style)
```

## Testing

```bash
cd python && python tests/test_pipeline.py     # or: python -m pytest tests/
```

## Roadmap

- Wider sample format (int24/int32) to support 24-bit AFEs like the ADS1299.
- Per-channel band-power features for downstream classification / neurofeedback.
- Optional streaming output (LSL / OSC) for integration with other tools.

## Architecture

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the data flow, module
responsibilities, the binary frame specification, the threading model, and the
DSP design.

## Team

PyEEG-RT was built by:

- Saber Rzama
- Imane Mahaimeur
- Mohamed Eddabbah
- Rachid Benbrik

## License

Released under the [MIT License](LICENSE) — © 2026 Saber Rzama.
