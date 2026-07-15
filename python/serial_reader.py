"""Threaded serial reader: syncs to the 0xAA55 frame protocol, verifies each
frame, tracks dropped samples via the sequence counter, and hands raw int16
counts to a callback. `pyserial` is imported lazily so the rest of the package
(and the --simulate path) works without it installed.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

from protocol import SYNC, frame_size, parse_frame

# Callback signature: (seq: int, counts: list[int]) -> None
FrameCallback = Callable[[int, list], None]


def list_ports() -> list[str]:
    """Return available serial port device names (empty if pyserial missing)."""
    try:
        from serial.tools import list_ports as _lp
    except ImportError:
        return []
    return [p.device for p in _lp.comports()]


def parse_header(text: str) -> dict | None:
    """Parse a firmware boot header like '#EEG,CH=1,FS=250,GAIN=GAIN_FOUR'."""
    if not text.startswith("#EEG"):
        return None
    fields: dict[str, str] = {}
    for part in text[len("#EEG"):].strip(",").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            fields[k.strip().upper()] = v.strip()
    return fields


class SerialReader:
    def __init__(self, port: str, baud: int, num_channels: int,
                 on_frame: FrameCallback, expected_fs: int | None = None,
                 expected_gain: str | None = None):
        self.port = port
        self.baud = baud
        self.num_channels = num_channels
        self.on_frame = on_frame
        self.expected_fs = expected_fs
        self.expected_gain = expected_gain
        self._frame_len = frame_size(num_channels)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._serial = None
        self._prebuffer = b""   # a byte consumed during handshake, fed back to _run

    def start(self) -> None:
        import serial  # lazy: only needed for real hardware
        self._serial = serial.Serial(self.port, self.baud, timeout=1)
        header = self._read_header()
        if header:
            self._validate_header(header)
        else:
            print("NOTE: no #EEG boot header seen (board may already be "
                  "streaming); cannot verify channels/fs/gain match.")
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _read_header(self, timeout: float = 2.0) -> str | None:
        """Read the ASCII boot header the firmware prints once at startup.

        Stops as soon as binary frames begin (0xAA) so we never eat frame data;
        any non-header byte seen is stashed in `_prebuffer` for the read loop.
        """
        end = time.time() + timeout
        line = bytearray()
        while time.time() < end:
            b = self._serial.read(1)
            if not b:
                continue
            byte = b[0]
            if byte == 0xAA:                 # binary stream started
                self._prebuffer = b
                return None
            if byte in (0x0A, 0x0D):         # LF / CR ends a line
                text = bytes(line).decode("ascii", "ignore").strip()
                if text.startswith("#EEG"):
                    return text
                line.clear()
            elif 32 <= byte < 127:           # printable ASCII
                line.append(byte)
            else:                            # non-ASCII => already mid-binary
                return None
        return None

    def _validate_header(self, text: str) -> None:
        fields = parse_header(text)
        if not fields:
            return
        problems = []
        if "CH" in fields and int(fields["CH"]) != self.num_channels:
            problems.append(f"channels firmware={fields['CH']} host={self.num_channels}")
        if self.expected_fs and "FS" in fields and int(fields["FS"]) != self.expected_fs:
            problems.append(f"fs firmware={fields['FS']} host={self.expected_fs}")
        if (self.expected_gain and "GAIN" in fields
                and fields["GAIN"] != self.expected_gain):
            problems.append(f"gain firmware={fields['GAIN']} host={self.expected_gain}")
        if problems:
            print("WARNING: firmware/host mismatch -> " + "; ".join(problems))
            print("  Match --channels/--fs (and config gain) to the firmware, "
                  "or frames will fail checksum and be dropped.")
        else:
            print(f"handshake OK: {text}")

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        if self._serial is not None:
            self._serial.close()
            self._serial = None

    def _run(self) -> None:
        buf = bytearray(self._prebuffer)   # replay any byte read during handshake
        self._prebuffer = b""
        ser = self._serial
        while not self._stop.is_set():
            chunk = ser.read(max(1, ser.in_waiting or 1))
            if not chunk:
                continue
            buf.extend(chunk)
            self._drain(buf)

    def _drain(self, buf: bytearray) -> None:
        """Extract every complete, checksum-valid frame currently in `buf`."""
        while True:
            i = buf.find(SYNC)
            if i < 0:
                # No sync yet; keep only the last byte (a split 0xAA).
                if len(buf) > 1:
                    del buf[:-1]
                return
            if len(buf) - i < self._frame_len:
                del buf[:i]        # drop leading garbage, wait for more bytes
                return
            body = bytes(buf[i + len(SYNC):i + self._frame_len])
            parsed = parse_frame(body, self.num_channels)
            if parsed is None:
                # Bad checksum / false sync: skip one byte and resync.
                del buf[:i + 1]
                continue
            seq, counts = parsed
            del buf[:i + self._frame_len]
            self.on_frame(seq, counts)
