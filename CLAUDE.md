# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

All Python commands run **from the `python/` directory** — modules use flat
imports (`from config import Config`), so there is no installable package and
running from the repo root will fail on imports.

```bash
cd python
pip install -r requirements.txt

# Full test suite (11 tests, no hardware/GUI needed)
python tests/test_pipeline.py        # plain-assert runner, prints PASS/FAIL per test
python -m pytest tests/              # same tests under pytest

# Single test — no CLI selector in the fallback runner; use pytest:
python -m pytest tests/test_pipeline.py::test_streaming_matches_batch

# Smoke-run the whole pipeline without hardware or a GUI
python main.py --simulate --headless --duration 5
python main.py --simulate --channels 8 --fs 250     # with the GUI
```

Firmware (`firmware/eeg_acquisition.ino`) is built/flashed with the Arduino IDE
or `arduino-cli`; it needs the `Adafruit_ADS1X15` library.

`tests/test_pipeline.py` is dual-mode by design: `_run_all()` collects every
global named `test_*`, and test functions take no required args (note
`test_record_reload_roundtrip(tmp_path=None)`). Keep new tests parameter-free
so both runners work.

## Architecture

Read `docs/ARCHITECTURE.md` for the data-flow diagram and frame spec. The
points below are the ones that constrain how you change the code.

**Source-agnostic pipeline.** `SerialReader` (hardware) and `Emulator`
(`--simulate`) are interchangeable: both expose `start()`/`stop()` and push
frames through the identical callback `on_frame(seq, counts: list[int])`, where
`counts` are raw int16 ADC counts. `Pipeline.on_frame` in `main.py` is the sole
consumer — it converts to µV, filters, fills both ring buffers, enqueues to the
recorder, and updates the rate/drop stats. Any new data source must implement
that same contract; nothing downstream may learn which source is active.

**The wire format lives in two languages.** `python/protocol.py` and the frame
assembly in `firmware/eeg_acquisition.ino` (`loop()`) are independent
implementations of the same layout — sync `0xAA 0x55`, `seq` uint8, `int16` per
channel LE, XOR checksum. Changing the frame means editing both, plus
`frame_size()`. The emulator uses `protocol.pack_frame` only indirectly (tests
do); it calls `on_frame` directly, so a protocol change that breaks the wire
format will still pass `--simulate` — verify against firmware or a byte-level
test.

**Three constants must agree across firmware, CLI, and config.** Firmware
`NUM_CHANNELS` / `SAMPLE_RATE_HZ` / `ADC_GAIN` ↔ `--channels` / `--fs` ↔
`Config.adc_gain`. A channel mismatch changes the frame size and silently fails
every checksum, which is why the firmware prints the ASCII boot header
`#EEG,CH=..,FS=..,GAIN=..` and `SerialReader._validate_header` warns on
mismatch. `_read_header` must stop at the first `0xAA` and stash it in
`_prebuffer` — consuming that byte permanently desyncs the reader.

**Threading contract.** Three threads, and the rules are load-bearing:
- Acquisition thread (serial or emulator) owns conversion + filtering + buffer
  writes. It must never touch Qt objects and must never block on disk.
- GUI thread only calls `RingBuffer.snapshot()` and `Pipeline.stats()`.
- `AsyncRecorder`'s writer thread is the **only** thread that ever touches the
  wrapped `Recorder`, including its `close()` — don't add calls into the
  recorder from elsewhere.

**Filtering must stay causal on the live path.** `StreamingFilter` carries
per-channel `zi` state across `process()` calls so chunked streaming equals
whole-signal filtering (`test_streaming_matches_batch` enforces this).
`offline_bandpass` (`sosfiltfilt`) is for replaying recorded files only —
never wire it into `Pipeline.on_frame`.

**Optional dependencies are imported lazily on purpose.** `pyserial`
(`serial_reader`), `pyqtgraph`/`PyQt6` (`visualizer`), and `pyedflib`
(`recorder.export_edf`) are imported inside functions so `--simulate
--headless` and the tests run with only numpy/scipy installed. Don't hoist
these to module level.

**Measured, not assumed, sample rate.** `Pipeline` reports fs over a rolling
`FS_WINDOW` (2 s) of timestamps and trims by wall clock in `stats()` too, so a
stall decays to 0 Hz instead of holding the stale rate. Two tests pin this
behaviour; a lifetime average would break both.

## Hardware constraints worth knowing before changing defaults

- ADS1115 caps at **860 SPS total across all channels**, and each single-shot
  read blocks ~1.2 ms. 1–2 channels at 250 Hz is fine; 4 channels at 250 Hz
  exceeds the chip. The `readChannel()` abstraction exists to make a swap to an
  ADS1299-class AFE straightforward.
- `SERIAL_BAUD = 500000` is an exact divisor on a 16 MHz ATmega328 (0% error).
  Do not switch to 460800 — ~8% error there corrupts bytes, which surface as
  dropped samples.
- `Config.analog_gain` (default 1800) is the external front-end's total gain and
  is what makes the display read input-referred µV; it is site-specific, not a
  constant to tune for aesthetics.
- Samples ≤16-bit is baked in (`int16` on the wire, `"h"` in struct format).
  Supporting a 24-bit AFE is a protocol change, not a config change.
