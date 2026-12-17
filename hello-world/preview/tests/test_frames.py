"""Image compression, pacing and backwards compatibility for the preview."""
import asyncio
import io
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

import device
from frames import INTERVAL, PROFILES, WEBP, Picture, latest_frames


def picture(color=0):
    return Picture((90, 200), bytes([color]) * (90 * 200 * 3))


class PictureTests(unittest.IsolatedAsyncioTestCase):
    async def test_burst_keeps_last_even_if_screen_goes_idle(self):
        burst = asyncio.Event()
        closed = asyncio.Event()

        async def source():
            try:
                yield 0
                await burst.wait()
                for i in range(1, 100):
                    yield i
                await asyncio.Event().wait()
            finally:
                closed.set()

        frames = latest_frames(source())
        try:
            self.assertEqual(await anext(frames), 0)
            start = asyncio.get_running_loop().time()
            burst.set()
            self.assertEqual(await asyncio.wait_for(anext(frames), 1), 99)
            self.assertGreaterEqual(asyncio.get_running_loop().time() - start, INTERVAL - .001)
        finally:
            await frames.aclose()
        self.assertTrue(closed.is_set())

    async def test_capture_error_reaches_fallback_after_last_frame(self):
        async def source():
            yield 1
            raise RuntimeError("capture lost")

        frames = latest_frames(source())
        self.assertEqual(await anext(frames), 1)
        with self.assertRaisesRegex(RuntimeError, "capture lost"):
            await asyncio.wait_for(anext(frames), 1)

    async def test_engine_change_discards_image_still_encoding(self):
        viewer = device.Viewer()
        started, finish = asyncio.Event(), asyncio.Event()

        async def delayed(*args):
            started.set()
            await finish.wait()
            return b"old"

        stale = picture()
        stale.encode = delayed
        ws = AsyncMock()
        sent = asyncio.Event()
        ws.send_json.side_effect = lambda data: sent.set()
        writer = asyncio.create_task(viewer.write(ws))
        try:
            viewer.image(stale)
            await asyncio.wait_for(started.wait(), 1)
            viewer.status("画面已切换")
            finish.set()
            await asyncio.wait_for(sent.wait(), 1)
            ws.send_bytes.assert_not_awaited()
            self.assertEqual(viewer.pending, 0)
        finally:
            await device.cancel(writer)

    async def test_send_pacing_deduplication_and_latest_pixels(self):
        preview = device.Preview()
        viewer = device.Viewer()
        preview.clients.add(viewer)
        sent = asyncio.Queue()
        ws = AsyncMock()
        ws.send_bytes.side_effect = lambda data: sent.put_nowait((asyncio.get_running_loop().time(), data))
        writer = asyncio.create_task(viewer.write(ws))
        try:
            preview.update("ready", picture(1))
            first, _ = await asyncio.wait_for(sent.get(), 1)
            await preview.receive(viewer, "ack")
            preview.update("ready", picture(1))
            self.assertEqual(viewer.pending, 0)
            for i in range(2, 100):
                preview.update("ready", picture(i))
            second, data = await asyncio.wait_for(sent.get(), 1)
            self.assertGreaterEqual(second - first, INTERVAL - .001)
            with Image.open(io.BytesIO(data)) as image:
                self.assertEqual(image.getpixel((0, 0)), (99, 99, 99))
            self.assertEqual(viewer.pending, 1)
        finally:
            await device.cancel(writer)

    @unittest.skipUnless(WEBP, "Pillow lacks WebP support")
    async def test_encoding_shared_by_viewers(self):
        frame = picture()
        with patch.object(frame, "_encode", wraps=frame._encode) as encode:
            first, second = await asyncio.gather(frame.encode("webp", 78), frame.encode("webp", 78))
            self.assertEqual(first, second)
            self.assertEqual(encode.call_count, 1)

    def test_adb_profiles_preserve_orientation(self):
        for native in ((1080, 2400), (2400, 1080)):
            data = io.BytesIO()
            Image.new("RGB", native).save(data, "PNG")
            for name, width, height in [("low", 288, 640), ("balanced", 360, 800), ("high", 540, 1200)]:
                frame = Picture.from_adb(data.getvalue(), PROFILES[name].max_size)
                self.assertEqual(frame.size, (width, height) if native[0] == 1080 else (height, width))
                self.assertEqual(frame.native_size, native)


class FormatTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.preview = device.Preview()
        self.preview.update("ready", picture())
        app = web.Application()
        app.add_routes([web.get("/api/video", self.preview.stream),
                        web.get("/api/stream", self.preview.stream),
                        web.get("/api/frame", self.preview.http_frame),
                        web.get("/api/status", self.preview.http_status)])
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_webp_opt_in_and_legacy_png(self):
        for url, codec in [("/api/video?image=webp", "WEBP" if WEBP else "PNG"),
                           ("/api/video", "PNG"), ("/api/stream?image=webp", "PNG")]:
            async with self.client.ws_connect(url) as ws:
                data = await ws.receive_bytes(timeout=2)
                with Image.open(io.BytesIO(data)) as im:
                    self.assertEqual((im.format, im.size), (codec, (90, 200)))
                response = await self.client.get("/api/status")
                status = await response.json()
                self.assertEqual(status["quality"], "balanced")
                self.assertEqual(status["max_fps"], 15)
                self.assertEqual(status["video_bit_rate"], 500000)
                self.assertIn(codec.lower(), status["codec"])
        frame = await self.client.get("/api/frame")
        self.assertEqual(frame.content_type, "image/png")
        self.assertTrue((await frame.read()).startswith(b"\x89PNG"))

    async def test_no_webp_support(self):
        with patch.object(device, "WEBP", False):
            async with self.client.ws_connect("/api/video?image=webp") as ws:
                self.assertTrue((await ws.receive_bytes(timeout=2)).startswith(b"\x89PNG"))
