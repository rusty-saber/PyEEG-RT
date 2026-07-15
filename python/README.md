# PyEEG-RT — Python host

Real-time EEG acquisition, filtering, visualization, and recording. Reads the
binary sample stream from the PyEEG-RT firmware
(`../firmware/eeg_acquisition.ino`), applies band-pass + mains-notch filtering,
plots multiple channels live with PyQtGraph, and records to CSV/EDF. A built-in
emulator lets the entire pipeline run with no hardware attached.

## Install

```bash
pip install -r requirements.txt
```

`numpy`, `scipy`, `pyserial` are the core; `pyqtgraph` + `PyQt6` power the GUI;
`pyedflib` is only needed for EDF export.

## Run

```bash
# No hardware: synthetic EEG through the full pipeline
python main.py --simulate --channels 2 --fs 250

# Real hardware
python main.py --port COM5 --fs 250 --record session.csv

# Headless (tests/CI): no GUI, print the measured rate after N seconds
python main.py --simulate --headless --duration 5
```

GUI keys: **F** toggle raw/filtered · **R** re-fit amplitude · **Q** quit.
The status bar shows the *measured* effective sample rate (rolling 2 s window)
and the dropped-sample count, so acquisition rate is observed, not assumed.

## Configuration

`--fs`, `--channels`, and the firmware's `SAMPLE_RATE_HZ` / `NUM_CHANNELS` /
`ADC_GAIN` **must match** — the firmware announces its settings in a boot header
and the host warns on any mismatch. The counts→microvolts conversion in
`config.py` (`volts_per_count` × `analog_gain`) must match the ADC PGA setting
and your analog chain's gain. Use `--mains 60` in 60 Hz regions.

## Layout

| file | role |
|------|------|
| `protocol.py` | binary frame codec (shared by reader, emulator, firmware) |
| `serial_reader.py` | threaded serial reader; sync, checksum, dropped-sample tracking, boot handshake |
| `emulator.py` | synthetic EEG source for `--simulate` |
| `ring_buffer.py` | thread-safe per-channel ring buffer |
| `dsp.py` | streaming band-pass + notch (causal); offline `filtfilt` for replay |
| `recorder.py` | async CSV recording + reload; optional EDF export |
| `visualizer.py` | PyQtGraph multi-channel real-time plot |
| `config.py` | central config + counts→microvolts scaling |
| `main.py` | wiring + CLI |

## Tests

```bash
python tests/test_pipeline.py       # or: python -m pytest tests/
```

Covers the frame protocol + checksum, the mains notch (>20 dB attenuation),
streaming-vs-batch filter equivalence, the boot handshake, async recording, the
rolling sample-rate meter, and the record→reload round-trip.
