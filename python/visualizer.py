"""Real-time multi-channel plot using PyQtGraph.

Runs on the GUI thread and, on a timer, snapshots the ring buffers filled by the
acquisition thread. `pyqtgraph`/`PyQt` are imported lazily so headless use of the
rest of the package (tests, --simulate --headless) needs no GUI stack.

Controls:
    F : toggle raw vs filtered
    R : autoscale Y axes
    Q : quit
"""
from __future__ import annotations

from typing import Callable

import numpy as np

from config import Config
from ring_buffer import RingBuffer


class Visualizer:
    def __init__(self, cfg: Config, raw: RingBuffer, filtered: RingBuffer,
                 stats_fn: Callable[[], dict]):
        self.cfg = cfg
        self.raw = raw
        self.filtered = filtered
        self.stats_fn = stats_fn
        self.show_filtered = True

    def run(self, auto_quit_ms: int = 0) -> None:
        """Launch the GUI. `auto_quit_ms` > 0 closes it after N ms (for tests)."""
        import pyqtgraph as pg
        from pyqtgraph.Qt import QtCore

        app = pg.mkQApp("EEG Real-Time Visualizer")
        win = pg.GraphicsLayoutWidget(title="EEG Real-Time Visualizer")
        # Cap total height so many channels (8, 16, ...) still fit on screen;
        # the rows compress rather than running off the bottom.
        row_h = max(60, min(150, 900 // self.cfg.num_channels))
        win.resize(1000, row_h * self.cfg.num_channels + 60)

        t = np.linspace(-self.cfg.window_seconds, 0, self.cfg.buffer_length)
        curves = []
        plots = []
        anchor = None
        for ch in range(self.cfg.num_channels):
            p = win.addPlot(row=ch, col=0)
            p.showGrid(x=True, y=True, alpha=0.3)
            p.setLabel("left", f"ch{ch}", units="uV")
            if ch == self.cfg.num_channels - 1:
                p.setLabel("bottom", "Time", units="s")
            # Lock the time axis and disable mouse pan/zoom so a stray scroll or
            # drag can't desync one channel's axis from the rest.
            p.setXRange(-self.cfg.window_seconds, 0, padding=0)
            p.setMouseEnabled(x=False, y=False)
            p.setMenuEnabled(False)
            p.hideButtons()
            p.enableAutoRange(axis="y")   # Y still tracks the signal amplitude
            if anchor is None:
                anchor = p
            else:
                p.setXLink(anchor)        # all channels share one time axis
            curve = p.plot(t, np.zeros_like(t), pen=pg.intColor(ch, self.cfg.num_channels))
            curves.append(curve)
            plots.append(p)

        status = win.addLabel(row=self.cfg.num_channels, col=0, justify="left")
        win.show()

        def update():
            buf = self.filtered if self.show_filtered else self.raw
            data = buf.snapshot()
            for ch in range(self.cfg.num_channels):
                curves[ch].setData(t, data[ch])
            s = self.stats_fn()
            mode = "filtered" if self.show_filtered else "raw"
            status.setText(
                f"mode: {mode}  |  effective fs: {s['fs']:.1f} Hz "
                f"(target {self.cfg.fs})  |  dropped: {s['dropped']}  "
                f"|  samples: {s['total']}"
            )

        timer = QtCore.QTimer()
        timer.timeout.connect(update)
        timer.start(33)  # ~30 FPS

        # Keyboard controls.
        def keyPressed(ev):
            key = ev.key()
            if key == QtCore.Qt.Key.Key_F:
                self.show_filtered = not self.show_filtered
            elif key == QtCore.Qt.Key.Key_R:
                for p in plots:
                    p.enableAutoRange(axis="y")  # re-fit amplitude; keep X locked
            elif key == QtCore.Qt.Key.Key_Q:
                app.quit()

        win.keyPressEvent = keyPressed

        if auto_quit_ms > 0:
            QtCore.QTimer.singleShot(auto_quit_ms, app.quit)
        pg.exec()
