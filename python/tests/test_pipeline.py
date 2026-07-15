"""Software-only verification for the EEG pipeline.

Runs without hardware or a GUI. Executable two ways:
    python -m pytest tests/            # if pytest is available
    python tests/test_pipeline.py      # plain-assert fallback runner
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config
from dsp import StreamingFilter, offline_bandpass, band_power
from protocol import pack_frame, parse_frame, frame_size, SYNC
from recorder import Recorder, load_csv


def test_protocol_roundtrip():
    seq, samples = 42, [-1234, 5678]
    frame = pack_frame(seq, samples)
    assert frame[:2] == SYNC
    assert len(frame) == frame_size(len(samples))
    out = parse_frame(frame[2:], len(samples))
    assert out == (seq, samples)


def test_protocol_rejects_bad_checksum():
    frame = bytearray(pack_frame(7, [100]))
    frame[-1] ^= 0xFF  # corrupt checksum
    assert parse_frame(bytes(frame[2:]), 1) is None


def test_streaming_filter_attenuates_mains():
    cfg = Config(fs=250, num_channels=1, notch_freq=50.0)
    t = np.arange(0, 4, 1 / cfg.fs)
    target = np.sin(2 * np.pi * 10 * t)   # 10 Hz -> in band
    mains = np.sin(2 * np.pi * 50 * t)    # 50 Hz -> should be crushed
    sig = (target + mains).reshape(1, -1)

    filt = StreamingFilter(cfg)
    # Feed in small chunks to prove state is carried across calls.
    out = np.hstack([filt.process(sig[:, i:i + 10]) for i in range(0, sig.shape[1], 10)])

    settle = cfg.fs  # ignore filter transient (first second)
    p50_in = band_power(sig[0, settle:], cfg.fs, (48, 52))
    p50_out = band_power(out[0, settle:], cfg.fs, (48, 52))
    atten_db = 10 * np.log10(p50_in / max(p50_out, 1e-20))
    assert atten_db > 20, f"50 Hz attenuation only {atten_db:.1f} dB"

    # And the 10 Hz component must survive.
    p10_out = band_power(out[0, settle:], cfg.fs, (8, 12))
    assert p10_out > 0.05, f"10 Hz band lost (power {p10_out:.4f})"


def test_streaming_matches_batch():
    """Chunked streaming must equal filtering the whole signal at once."""
    cfg = Config(fs=250, num_channels=1)
    x = np.random.RandomState(0).randn(1, 500)
    whole = StreamingFilter(cfg).process(x)
    f = StreamingFilter(cfg)
    chunked = np.hstack([f.process(x[:, i:i + 7]) for i in range(0, 500, 7)])
    assert np.allclose(whole, chunked, atol=1e-9)


def test_record_reload_roundtrip(tmp_path=None):
    import tempfile
    cfg = Config(fs=250, num_channels=2)
    path = os.path.join(tempfile.gettempdir(), "_eeg_rec_test.csv")
    rec = Recorder(path, cfg)
    n = 500
    for i in range(n):
        rec.write([float(i), float(-i)])
    rec.close()

    t, data = load_csv(path)
    assert data.shape == (2, n)
    assert abs(t[-1] - (n - 1) / cfg.fs) < 1e-6
    assert data[0, 10] == 10.0 and data[1, 10] == -10.0
    os.remove(path)


def test_parse_header():
    from serial_reader import parse_header
    f = parse_header("#EEG,CH=2,FS=250,GAIN=GAIN_FOUR")
    assert f == {"CH": "2", "FS": "250", "GAIN": "GAIN_FOUR"}
    assert parse_header("garbage") is None


def test_read_header_then_frame_byte():
    """The handshake reader must return the header and hand the first binary
    byte (0xAA) back via _prebuffer without consuming frame data."""
    from serial_reader import SerialReader

    class FakeSerial:
        def __init__(self, data):
            self.data = bytearray(data)
        def read(self, n=1):
            if not self.data:
                return b""
            out = bytes(self.data[:1])
            del self.data[:1]
            return out

    # Case 1: header line arrives first; reader returns on the newline, leaving
    # the binary bytes still queued in the serial buffer for _run.
    stream = b"#EEG,CH=1,FS=250,GAIN=GAIN_FOUR\n" + b"\xAA\x55rest"
    r = SerialReader("x", 0, 1, lambda s, c: None, expected_fs=250,
                     expected_gain="GAIN_FOUR")
    r._serial = FakeSerial(stream)
    header = r._read_header(timeout=1.0)
    assert header == "#EEG,CH=1,FS=250,GAIN=GAIN_FOUR"
    assert r._prebuffer == b""               # nothing consumed past the header
    assert bytes(r._serial.data[:2]) == b"\xAA\x55"   # frame bytes untouched
    r._validate_header(header)               # matches -> no raise

    # Case 2: binary starts immediately (missed/absent header). The reader must
    # stop at the 0xAA and stash it so _run doesn't lose the first sync byte.
    r2 = SerialReader("x", 0, 1, lambda s, c: None)
    r2._serial = FakeSerial(b"\xAA\x55\x00\x00\x00")
    assert r2._read_header(timeout=1.0) is None
    assert r2._prebuffer == b"\xAA"


def test_edf_record_roundtrip():
    """CSV vs EDF chosen by extension; EDF only checked if pyedflib present."""
    import tempfile
    from recorder import Recorder
    try:
        import pyedflib  # noqa: F401
    except ImportError:
        print("SKIP  test_edf_record_roundtrip (pyedflib not installed)")
        return
    cfg = Config(fs=250, num_channels=2)
    path = os.path.join(tempfile.gettempdir(), "_eeg_rec_test.edf")
    with Recorder(path, cfg) as rec:
        assert rec.is_edf
        for i in range(500):
            rec.write([float(i % 50), float(-(i % 50))])
    assert os.path.exists(path) and os.path.getsize(path) > 0
    f = pyedflib.EdfReader(path)
    try:
        assert f.signals_in_file == 2
        assert f.getNSamples()[0] == 500
    finally:
        f.close()
    os.remove(path)


def test_async_recorder_no_loss():
    """AsyncRecorder must persist every sample under normal load and reload."""
    import tempfile
    from recorder import Recorder, AsyncRecorder, load_csv
    cfg = Config(fs=250, num_channels=2)
    path = os.path.join(tempfile.gettempdir(), "_eeg_async_test.csv")
    rec = AsyncRecorder(Recorder(path, cfg))
    n = 2000
    for i in range(n):
        rec.write([float(i), float(-i)])
    rec.close()                              # drains the queue, then closes file
    assert rec.dropped_writes == 0
    t, data = load_csv(path)
    assert data.shape == (2, n)
    assert data[0, -1] == float(n - 1) and data[1, -1] == float(-(n - 1))
    os.remove(path)


def test_rolling_fs_window():
    """Effective fs reflects the recent window, not a lifetime average."""
    import main
    cfg = Config(fs=250, num_channels=1)
    pipe = main.Pipeline(cfg)
    # Simulate a long idle gap, then a burst; a lifetime average would be tiny,
    # a rolling window should report the burst's rate.
    base = 1000.0
    seq = 0
    fake_now = [base]
    import time as _t
    orig = _t.perf_counter
    _t.perf_counter = lambda: fake_now[0]
    try:
        # 10 samples 1 ms apart "now" (recent burst at ~1000 Hz)
        for i in range(10):
            fake_now[0] = base + 100.0 + i * 0.001   # long after base
            pipe.on_frame(seq, [0]); seq = (seq + 1) & 0xFF
        fs = pipe.stats()["fs"]
    finally:
        _t.perf_counter = orig
    assert 500 < fs < 2000, f"rolling fs off: {fs:.1f}"


def test_rolling_fs_decays_on_stall():
    """A full stall (no new samples) must decay the reported fs to 0, not hold
    the stale pre-stall rate."""
    import main
    import time as _t
    cfg = Config(fs=250, num_channels=1)
    pipe = main.Pipeline(cfg)
    fake = [1000.0]
    orig = _t.perf_counter
    _t.perf_counter = lambda: fake[0]
    try:
        for i in range(12):
            fake[0] = 1000.0 + i * 0.004      # ~250 Hz burst
            pipe.on_frame(i, [0])
        fs_live = pipe.stats()["fs"]
        fake[0] = 1000.0 + 6.0                # 6 s later, no new samples
        fs_stall = pipe.stats()["fs"]
    finally:
        _t.perf_counter = orig
    assert fs_live > 100, f"live fs unexpectedly low: {fs_live:.1f}"
    assert fs_stall == 0.0, f"stall should read 0 Hz, got {fs_stall:.1f}"


def _run_all():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for fn in fns:
        try:
            fn()
            print(f"PASS  {fn.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"FAIL  {fn.__name__}: {e}")
        except Exception as e:  # noqa
            failed += 1
            print(f"ERROR {fn.__name__}: {type(e).__name__}: {e}")
    print(f"\n{len(fns) - failed}/{len(fns)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(_run_all())
