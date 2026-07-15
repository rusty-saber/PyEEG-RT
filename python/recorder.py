"""Recording and offline reload.

CSV recording always works (stdlib). EDF export (the standard clinical EEG
format) is optional and only imported if the user requests a .edf file, so
`pyedflib` is not a hard dependency.
"""
from __future__ import annotations

import csv
import os
import queue
import threading

import numpy as np

from config import Config


class Recorder:
    """Records raw microvolt samples. The output format is chosen from the file
    extension: `.edf` -> EDF (buffered in RAM, written on close); anything else
    -> CSV streamed to disk row by row.

    EDF is buffered because the format needs the whole signal up front; at
    250 Hz x 8 ch that is ~1 MB/min of RAM, fine for typical sessions.
    """

    def __init__(self, path: str, cfg: Config):
        self.path = path
        self.cfg = cfg
        self.is_edf = os.path.splitext(path)[1].lower() == ".edf"
        self._n = 0
        if self.is_edf:
            self._rows: list[list[float]] = []
            self._fh = None
        else:
            self._fh = open(path, "w", newline="")
            self._writer = csv.writer(self._fh)
            header = ["t_seconds"] + [f"ch{c}_uV" for c in range(cfg.num_channels)]
            self._writer.writerow(header)

    def write(self, microvolts) -> None:
        if self.is_edf:
            self._rows.append([float(v) for v in microvolts])
        else:
            t = self._n / self.cfg.fs
            self._writer.writerow([f"{t:.6f}"] + [f"{v:.4f}" for v in microvolts])
        self._n += 1

    def close(self) -> None:
        if self.is_edf:
            if self._rows:
                data = np.asarray(self._rows, dtype=np.float64).T  # (channels, n)
                export_edf(self.path, data, self.cfg)
            self._rows = []
        elif self._fh is not None:
            self._fh.close()
            self._fh = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class AsyncRecorder:
    """Wraps a Recorder so disk I/O runs on its own thread.

    The acquisition thread only does a non-blocking enqueue, so a slow disk can
    never stall serial reading (which would drop samples). Same write/close
    interface as Recorder, so it is a drop-in replacement.
    """

    def __init__(self, recorder: "Recorder", max_queue: int = 200_000):
        self._rec = recorder
        self._q: queue.Queue = queue.Queue(maxsize=max_queue)
        self._stop = threading.Event()
        self.dropped_writes = 0            # samples lost if the queue ever fills
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def write(self, microvolts) -> None:
        try:
            self._q.put_nowait(microvolts)
        except queue.Full:
            self.dropped_writes += 1       # extreme backpressure; don't block the reader

    def _run(self) -> None:
        # This thread is the ONLY one that ever touches the wrapped recorder,
        # including its close(), so there is no cross-thread race on the writer.
        while not (self._stop.is_set() and self._q.empty()):
            try:
                item = self._q.get(timeout=0.1)
            except queue.Empty:
                continue
            self._rec.write(item)
        self._rec.close()

    def close(self) -> None:
        self._stop.set()                    # writer drains the queue, then closes _rec
        self._thread.join(timeout=10)
        if self._thread.is_alive():
            print("WARNING: recorder writer did not finish within 10s; "
                  "the file may be incomplete.")
        if self.dropped_writes:
            print(f"WARNING: recorder dropped {self.dropped_writes} samples "
                  "(write queue saturated).")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def load_csv(path: str):
    """Load a recording written by Recorder. Returns (t, data[num_channels, n])."""
    arr = np.genfromtxt(path, delimiter=",", names=True)
    t = arr["t_seconds"]
    channel_names = [n for n in arr.dtype.names if n != "t_seconds"]
    data = np.vstack([arr[n] for n in channel_names])
    return t, data


def export_edf(path: str, data: np.ndarray, cfg: Config) -> None:
    """Write recorded microvolt data to an EDF file (requires pyedflib)."""
    import pyedflib  # optional dependency

    data = np.atleast_2d(np.asarray(data, dtype=np.float64))
    n_ch = data.shape[0]
    writer = pyedflib.EdfWriter(path, n_ch, file_type=pyedflib.FILETYPE_EDFPLUS)
    try:
        headers = []
        for c in range(n_ch):
            pmin = float(np.min(data[c]))
            pmax = float(np.max(data[c]))
            if pmax <= pmin:                 # flat channel: EDF needs max > min
                pmin, pmax = pmin - 1.0, pmax + 1.0
            headers.append({
                "label": f"EEG ch{c}",
                "dimension": "uV",
                "sample_frequency": cfg.fs,
                "physical_max": pmax,
                "physical_min": pmin,
                "digital_max": 32767,
                "digital_min": -32768,
                "transducer": "",
                "prefilter": f"BP:{cfg.bandpass[0]}-{cfg.bandpass[1]}Hz",
            })
        writer.setSignalHeaders(headers)
        writer.writeSamples(list(data))
    finally:
        writer.close()
