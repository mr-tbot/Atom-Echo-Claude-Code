"""Plays PCM received from the device into the virtual mic output.

s16le mono 16 kHz in, RawOutputStream out (no numpy needed). Ring buffer with a
drop-oldest policy keeps latency bounded if the consumer stalls.
"""

import logging
import threading

log = logging.getLogger("atomecho.audio")

SAMPLE_RATE = 16000
BYTES_PER_SAMPLE = 2
FRAME_SAMPLES = 320  # 20 ms


class AudioOut:
    def __init__(self, device: str | int | None, buffer_ms: int = 400):
        self.device = device
        self.cap_bytes = int(SAMPLE_RATE * BYTES_PER_SAMPLE * buffer_ms / 1000)
        self._buf = bytearray()
        self._lock = threading.Lock()
        self._stream = None
        self.available = True
        self.error = ""

    def _callback(self, outdata, frames, time_info, status):
        need = frames * BYTES_PER_SAMPLE
        with self._lock:
            take = min(need, len(self._buf))
            chunk = bytes(self._buf[:take])
            del self._buf[:take]
        outdata[:take] = chunk
        if take < need:
            outdata[take:need] = b"\x00" * (need - take)

    def start(self) -> bool:
        if self._stream is not None:
            return True
        try:
            import sounddevice as sd
            self._stream = sd.RawOutputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                device=self.device,
                blocksize=FRAME_SAMPLES,
                latency="low",
                callback=self._callback,
            )
            self._stream.start()
            log.info("audio output stream started (device=%s)", self.device)
            return True
        except Exception as e:
            self.available = False
            self.error = str(e)
            self._stream = None
            log.error("audio output unavailable: %s", e)
            return False

    def write(self, pcm: bytes) -> None:
        with self._lock:
            self._buf.extend(pcm)
            if len(self._buf) > self.cap_bytes:
                # drop oldest, keep the mic live rather than laggy
                del self._buf[: len(self._buf) - self.cap_bytes]

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        with self._lock:
            self._buf.clear()
        log.info("audio output stream stopped")
