from atomecho.audio_out import AudioOut


class FakeBuf:
    """Mimics the sounddevice raw callback buffer (supports slice assignment)."""
    def __init__(self, n):
        self.data = bytearray(n)

    def __setitem__(self, sl, value):
        self.data[sl] = value


def test_ring_buffer_drop_oldest():
    a = AudioOut(device=None, buffer_ms=20)  # cap = 640 bytes
    a.write(b"\x01" * 640)
    a.write(b"\x02" * 640)  # overflows: oldest dropped
    out = FakeBuf(640)
    a._callback(out, 320, None, None)
    assert bytes(out.data) == b"\x02" * 640


def test_underflow_pads_silence():
    a = AudioOut(device=None, buffer_ms=100)
    a.write(b"\x07" * 100)
    out = FakeBuf(640)
    a._callback(out, 320, None, None)
    assert bytes(out.data[:100]) == b"\x07" * 100
    assert bytes(out.data[100:]) == b"\x00" * 540
