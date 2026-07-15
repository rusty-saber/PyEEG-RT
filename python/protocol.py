"""Binary frame protocol shared by the firmware, the serial reader, and the
emulator -- the single source of truth for the on-wire format.

Frame layout (little-endian):
    0xAA 0x55  seq(uint8)  [int16 per channel ...]  checksum(uint8)

checksum = XOR of the seq byte and every sample byte.
"""
from __future__ import annotations

import struct

SYNC = b"\xAA\x55"


def frame_size(num_channels: int) -> int:
    """Total bytes in one frame for the given channel count."""
    return 2 + 1 + 2 * num_channels + 1  # sync + seq + samples + checksum


def _checksum(seq: int, sample_bytes: bytes) -> int:
    c = seq & 0xFF
    for b in sample_bytes:
        c ^= b
    return c & 0xFF


def pack_frame(seq: int, samples) -> bytes:
    """Build one wire frame from a sequence number and iterable of int16 samples.

    Used by the emulator (and by tests) so producer and consumer share one codec.
    """
    sample_bytes = struct.pack("<" + "h" * len(samples), *samples)
    seq &= 0xFF
    return SYNC + bytes([seq]) + sample_bytes + bytes([_checksum(seq, sample_bytes)])


def parse_frame(payload: bytes, num_channels: int):
    """Parse a frame body that starts right after the sync bytes.

    `payload` must be at least (1 + 2*num_channels + 1) bytes. Returns
    (seq, [samples...]) if the checksum is valid, else None.
    """
    need = 1 + 2 * num_channels + 1
    if len(payload) < need:
        return None
    seq = payload[0]
    sample_bytes = payload[1:1 + 2 * num_channels]
    checksum = payload[1 + 2 * num_channels]
    if _checksum(seq, sample_bytes) != checksum:
        return None
    samples = list(struct.unpack("<" + "h" * num_channels, sample_bytes))
    return seq, samples
