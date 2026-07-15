# PyEEG-RT — Architecture

## Overview

PyEEG-RT is a two-part system: **firmware** on an Arduino digitizes EEG and
streams it as a compact binary protocol; a **Python host** parses that stream,
converts it to microvolts, filters it, and drives a live plot and recorder.
Everything downstream of the data source is source-agnostic — a synthetic
emulator implements the same interface as the serial reader, so the full host
runs with no hardware.

## Data flow

```mermaid
flowchart LR
    subgraph HW["Arduino firmware"]
        ADC["ADS1115<br/>differential read"] --> FW["frame builder<br/>sync + seq + int16 + checksum"]
    end
    FW -->|"USB serial<br/>(binary frames)"| SRC

    subgraph HOST["Python host"]
        SRC{"data source"}
        SER["serial_reader<br/>sync / checksum / seq"] --> SRC
        EMU["emulator<br/>synthetic EEG"] --> SRC
        SRC --> CONV["counts to uV<br/>config.py"]
        CONV --> FILT["StreamingFilter<br/>bandpass + notch"]
        CONV --> RAWB["raw ring buffer"]
        FILT --> FILTB["filtered ring buffer"]
        CONV --> REC["AsyncRecorder<br/>CSV / EDF"]
        RAWB --> VIZ["visualizer<br/>PyQtGraph"]
        FILTB --> VIZ
    end

    REC --> FILE[("session.csv / .edf")]
    VIZ --> SCREEN["live plot"]
```

The `data source` is either `serial_reader` (real hardware) or `emulator`
(`--simulate`). Both deliver frames through the identical callback
`on_frame(seq, counts)`, so nothing downstream knows or cares which is active.

## Modules

| module | responsibility |
|--------|----------------|
| `protocol.py` | Binary frame codec: `pack_frame` / `parse_frame` / `frame_size`. Single source of truth for the wire format, shared by firmware, reader, and emulator. |
| `serial_reader.py` | Threaded serial reader. Reads the boot handshake, then syncs to the frame protocol, verifies checksums, tracks dropped samples via the sequence counter. |
| `emulator.py` | Synthetic EEG source (alpha + beta rhythms, mains interference, noise) driving the same callback for hardware-free runs. |
| `config.py` | Central configuration dataclass and the counts→microvolts scaling (ADC LSB × analog-chain gain). |
| `dsp.py` | `StreamingFilter` (causal band-pass + notch, per-channel state) plus offline `filtfilt` and `band_power` helpers. |
| `ring_buffer.py` | Thread-safe fixed-length per-channel buffer holding the visible window. |
| `recorder.py` | `Recorder` (CSV stream / EDF buffered) wrapped by `AsyncRecorder` to keep disk I/O off the acquisition thread. |
| `visualizer.py` | PyQtGraph multi-channel scrolling plot; locked/linked time axes; live rate + dropped readout. |
| `main.py` | `Pipeline` (the `on_frame` callback + stats) and the CLI that wires everything together. |

## Binary frame specification

Little-endian; `N` = number of channels.

| offset | bytes | field |
|--------|-------|-------|
| 0 | 2 | sync word `0xAA 0x55` |
| 2 | 1 | `seq` — increments per frame, wraps at 256 (used to detect drops) |
| 3 | 2·N | one `int16` sample per channel |
| 3+2N | 1 | `checksum` — XOR of the `seq` byte and every sample byte |

**Boot handshake:** at startup the firmware prints one ASCII line,
`#EEG,CH=<n>,FS=<hz>,GAIN=<name>`, which the host reads and validates against its
own settings. On mismatch it warns loudly — a wrong channel count changes the
frame size, so without this it would silently fail every checksum.

**Resynchronization:** the reader scans for the sync word, so leading noise, a
half-received frame at a buffer boundary, or a corrupted frame simply causes a
resync on the next valid `0xAA 0x55` — no permanent desync.

## Threading model

Three concerns run independently so none blocks another:

1. **Acquisition thread** — owns the serial port (or emulator clock). For each
   frame it converts to µV, runs the streaming filter, writes both ring buffers,
   and enqueues the sample for recording. Never touches the GUI.
2. **GUI thread** — a PyQtGraph timer (~30 FPS) snapshots the ring buffers and
   redraws. Read-only w.r.t. acquisition; buffers are lock-guarded.
3. **Recorder thread** — `AsyncRecorder` drains a queue to disk, so a slow write
   can never stall acquisition (which would drop samples).

## DSP design

Filtering is **causal and stateful** for real-time correctness: a Butterworth
band-pass and a mains notch are combined into one second-order-sections (SOS)
filter, and `scipy.signal.sosfilt` runs with per-channel `zi` state carried
across calls. Streaming the signal in chunks therefore yields the same result as
filtering it whole (verified in the test suite). Zero-phase `filtfilt` is
reserved for offline replay of recordings, never the live path.

## Sample-rate measurement

The displayed "effective fs" is measured over a rolling 2-second window of sample
timestamps, not a lifetime average — so a real mid-session rate drop shows up
immediately instead of being smoothed away.
