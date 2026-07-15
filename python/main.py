"""Entry point for the EEG acquisition/visualization app.

Wires a data source (real serial or --simulate emulator) -> counts->uV scaling ->
streaming filter -> raw & filtered ring buffers -> recorder + PyQtGraph plot.

Examples:
    python main.py --simulate --channels 2 --fs 250
    python main.py --port COM5 --fs 250 --record session.csv
    python main.py --simulate --headless --duration 5   # no GUI (for tests/CI)
"""
from __future__ import annotations

import argparse
import threading
import time
from collections import deque

import numpy as np

from config import Config
from dsp import StreamingFilter
from recorder import AsyncRecorder, Recorder
from ring_buffer import RingBuffer


class Pipeline:
    """Shared state + the per-frame callback the data source calls."""

    FS_WINDOW = 2.0   # seconds; effective-fs is measured over this rolling window

    def __init__(self, cfg: Config, recorder=None):
        self.cfg = cfg
        self.raw = RingBuffer(cfg.num_channels, cfg.buffer_length)
        self.filtered = RingBuffer(cfg.num_channels, cfg.buffer_length)
        self.filter = StreamingFilter(cfg)
        self.recorder = recorder

        self._total = 0
        self._dropped = 0
        self._expected_seq: int | None = None
        self._ts: deque = deque()          # recent sample timestamps (rolling fs)
        self._lock = threading.Lock()

    def on_frame(self, seq: int, counts: list) -> None:
        uv = self.cfg.counts_to_microvolts(np.asarray(counts, dtype=np.float64))
        # Streaming filter expects (num_channels, n); here n == 1.
        filt = self.filter.process(uv.reshape(-1, 1)).ravel()

        self.raw.append(uv)
        self.filtered.append(filt)
        if self.recorder is not None:
            self.recorder.write(uv)        # non-blocking (AsyncRecorder)

        with self._lock:
            now = time.perf_counter()
            self._total += 1
            self._ts.append(now)
            cutoff = now - self.FS_WINDOW   # keep only the last FS_WINDOW seconds
            while len(self._ts) > 1 and self._ts[0] < cutoff:
                self._ts.popleft()
            if self._expected_seq is not None:
                gap = (seq - self._expected_seq) & 0xFF
                self._dropped += gap
            self._expected_seq = (seq + 1) & 0xFF

    def stats(self) -> dict:
        with self._lock:
            # Trim by wall-clock time so a full stall (no new samples) decays the
            # window to empty and reports 0 Hz, not the stale pre-stall rate.
            now = time.perf_counter()
            cutoff = now - self.FS_WINDOW
            while self._ts and self._ts[0] < cutoff:
                self._ts.popleft()
            if len(self._ts) >= 2:
                span = self._ts[-1] - self._ts[0]
                fs = (len(self._ts) - 1) / span if span > 0 else 0.0
            else:
                fs = 0.0
            return {"fs": fs, "dropped": self._dropped, "total": self._total}


def build_config(args) -> Config:
    cfg = Config(
        port=args.port,
        fs=args.fs,
        num_channels=args.channels,
        notch_freq=args.mains,
    )
    if args.baud:
        cfg.baud = args.baud
    return cfg


def make_source(args, cfg: Config, pipeline: Pipeline):
    if args.simulate:
        from emulator import Emulator
        return Emulator(cfg, pipeline.on_frame)
    if not cfg.port:
        from serial_reader import list_ports
        ports = list_ports()
        raise SystemExit(
            "No --port given and not --simulate. Available ports: "
            + (", ".join(ports) if ports else "none detected")
        )
    from serial_reader import SerialReader
    return SerialReader(cfg.port, cfg.baud, cfg.num_channels, pipeline.on_frame,
                        expected_fs=cfg.fs, expected_gain=cfg.adc_gain)


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="EEG acquisition and visualization")
    p.add_argument("--port", help="serial port (e.g. COM5, /dev/ttyACM0)")
    p.add_argument("--baud", type=int, help="override baud rate")
    p.add_argument("--simulate", action="store_true",
                   help="use the synthetic EEG emulator instead of hardware")
    p.add_argument("--fs", type=int, default=250, help="sampling rate (Hz)")
    p.add_argument("--channels", type=int, default=1, help="number of channels")
    p.add_argument("--mains", type=float, default=50.0,
                   help="mains notch frequency: 50 or 60")
    p.add_argument("--record",
                   help="record raw microvolts to this path; .edf writes EDF, "
                        "any other extension writes CSV")
    p.add_argument("--headless", action="store_true",
                   help="run without the GUI (for tests); use with --duration")
    p.add_argument("--duration", type=float, default=0.0,
                   help="seconds to run in --headless mode (0 = until Ctrl-C)")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    cfg = build_config(args)

    recorder = AsyncRecorder(Recorder(args.record, cfg)) if args.record else None
    pipeline = Pipeline(cfg, recorder)
    source = make_source(args, cfg, pipeline)

    source.start()
    try:
        if args.headless:
            if args.duration > 0:
                time.sleep(args.duration)
            else:
                while True:
                    time.sleep(0.5)
            s = pipeline.stats()
            print(f"effective fs: {s['fs']:.1f} Hz | dropped: {s['dropped']} "
                  f"| samples: {s['total']}")
        else:
            from visualizer import Visualizer
            Visualizer(cfg, pipeline.raw, pipeline.filtered, pipeline.stats).run()
    except KeyboardInterrupt:
        pass
    finally:
        source.stop()
        if recorder is not None:
            recorder.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
