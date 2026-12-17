"""Shared preview quality profiles and on-demand still image encoding."""

import asyncio
import io
from contextlib import aclosing, suppress
from dataclasses import dataclass, field

from PIL import Image, features


MAX_FPS = 15
INTERVAL = 1 / MAX_FPS
WEBP = features.check("webp")


@dataclass(frozen=True)
class Quality:
    max_size: int
    webp_quality: int
    video_bit_rate: int


PROFILES = {
    "low": Quality(640, 70, 300_000),
    "balanced": Quality(800, 78, 500_000),
    "high": Quality(1200, 85, 1_000_000),
}


@dataclass
class Picture:
    size: tuple[int, int]
    pixels: bytes
    # ADB taps use the original screenshot size before downscaling.
    native_size: tuple[int, int] | None = None
    _encodings: dict = field(default_factory=dict, init=False, compare=False, repr=False)

    @classmethod
    def from_adb(cls, data, max_size):
        with Image.open(io.BytesIO(data), formats=["PNG"]) as image:
            native_size = image.size
            image.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
            return cls(image.size, image.convert("RGB").tobytes(), native_size)

    def _encode(self, codec, quality):
        image = Image.frombytes("RGB", self.size, self.pixels)
        buffer = io.BytesIO()
        if codec == "webp":
            image.save(buffer, "WEBP", quality=quality, method=2)
        else:
            image.save(buffer, "PNG", compress_level=6)
        return buffer.getvalue()

    async def encode(self, codec, quality):
        # Readers share the work. A disconnected viewer must not cancel another's frame.
        key = (codec, quality)
        if key not in self._encodings:
            self._encodings[key] = asyncio.create_task(asyncio.to_thread(self._encode, codec, quality))
        return await asyncio.shield(self._encodings[key])


async def latest_frames(source):
    """Drain a fast screenshot stream, always delivering its last change after a burst."""
    ready = asyncio.Event()
    latest = None

    async def collect():
        nonlocal latest
        try:
            async with aclosing(source):
                async for frame in source:
                    latest = frame
                    ready.set()
        finally:
            ready.set()

    task = asyncio.create_task(collect())
    loop = asyncio.get_running_loop()
    next_frame = 0
    try:
        while True:
            await ready.wait()
            if latest is None:
                return
            delay = next_frame - loop.time()
            if delay > 0:
                await asyncio.sleep(delay)
            frame, latest = latest, None
            ready.clear()
            next_frame = loop.time() + INTERVAL
            yield frame
            if task.done() and latest is None:
                return
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
