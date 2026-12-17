"""Run from preview with python3 -m unittest discover -s tests."""

import asyncio
import io
import struct
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import web
from PIL import Image

import device
from frames import Picture
import scrcpy


PORTRAIT = bytes.fromhex("000000016742c0298d68088097a420202020f08846a00000000168ce01a835c8")
LANDSCAPE = bytes.fromhex("000000016742c0298d6804b045a420202020f08846a00000000168ce01a835c8")


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.stream = scrcpy.Scrcpy("adb", "emulator-5554", AsyncMock())
        self.stream.width, self.stream.height = 544, 1200
        self.stream.control = Mock()
        self.stream.video = Mock()
        self.stream.control.drain = AsyncMock()
        self.stream.reader = asyncio.StreamReader()
        self.stream.codec = "avc1.42c029"

    async def test_annex_b(self):
        sps = PORTRAIT
        key = bytes.fromhex("0000016588")
        delta = bytes.fromhex("00000161")

        def feed(flags, data):
            self.stream.reader.feed_data(struct.pack(">QI", flags, len(data)) + data)

        feed(1 << 63, sps)
        feed((1 << 62) | 123, key)
        feed(456, delta)
        self.assertEqual(await self.stream.frame(), (True, bytes.fromhex("400000000000007b") + sps + key))
        self.assertEqual(self.stream.codec, "avc1.42c029")
        self.assertEqual(await self.stream.frame(), (False, struct.pack(">Q", 456) + delta))
        self.stream.reader.feed_data(struct.pack(">QI", 0, 2**32-1))
        with self.assertRaises(RuntimeError):
            await self.stream.frame()

    async def test_rotation_during_touch(self):
        stream = self.stream
        owner = device.Viewer()
        for config, width, height in [(LANDSCAPE, 1200, 544), (PORTRAIT, 544, 1200)]:
            stream.touch(owner, "down", .25, .75)
            stream.reader.feed_data(struct.pack(">QI", scrcpy.CONFIG, len(config)) + config)
            stream.reader.feed_data(struct.pack(">QI", scrcpy.KEY, 1) + b"K")
            await stream.frame()
            self.assertIsNone(stream.owner)
            self.assertEqual(stream.control.write.call_args.args[0][1], 3)
            self.assertEqual((stream.width, stream.height), (width, height))
            stream.touch(owner, "down", 1, 1)
            packet = stream.control.write.call_args.args[0]
            self.assertEqual(struct.unpack_from(">iiHH", packet, 10),
                             (width - 1, height - 1, width, height))
            stream.release(owner)

    def test_cropped_and_invalid_sps(self):
        cropped = bytes.fromhex("0000016742c0298d68088097ef40")
        self.assertEqual(scrcpy.video_format(cropped), ("avc1.42c029", 540, 1200))
        for invalid in (b"", b"\x00\x00\x01\x67\x42\xc0\x29\x8d"):
            with self.assertRaises((RuntimeError, ValueError)):
                scrcpy.video_format(invalid)

    async def test_fallback_without_video_acks(self):
        p = device.Preview("scrcpy")
        viewer = device.Viewer()
        p.clients.add(viewer)
        for i in range(6):
            viewer.video(self.stream, i == 0, b"video")
        self.assertEqual(viewer.pending, 6)
        await p.receive(viewer, "timeout")
        self.assertTrue(p.switch.is_set())
        p.update("切换到 PNG")
        p.update("App 已运行", Picture((1, 1), b"rgb"))
        self.assertEqual(viewer.queue.get_nowait()["epoch"], 1)
        self.assertIs(viewer.queued_image, p.frame)
        await p.receive(viewer, "ack:0")
        self.assertEqual(viewer.pending, 1)
        with patch.object(p, "tap") as tap:
            await p.receive(viewer, '{"epoch":0,"x":0.5,"y":0.5}')
            tap.assert_not_awaited()
        await p.receive(viewer, "ack:1")
        self.assertEqual(viewer.pending, 0)

    async def test_control_and_disconnect(self):
        p = device.Preview("scrcpy")
        p.video = self.stream
        p.status.update(ready=True)
        a, b = device.Viewer(), device.Viewer()
        await p.receive(a, '{"action":"down","x":1,"y":0.5}')
        with self.assertRaises(web.HTTPBadGateway):
            await p.tap({"x": .5, "y": .5})
        await p.receive(b, '{"action":"up","x":0,"y":0}')
        await p.receive(a, '{"action":"move","x":0.25,"y":0.25}')
        self.stream.release(a)
        self.stream.release(a)
        packets = [struct.unpack(">BBqiiHHHII", call.args[0])
                   for call in self.stream.control.write.call_args_list]
        self.assertEqual(packets[0], (2, 0, -2, 543, 600, 544, 1200, 65535, 0, 0))
        self.assertEqual([m[1] for m in packets], [0, 2, 3])
        self.assertEqual(packets[-1][3:5], (136, 300))
        self.assertIsNone(self.stream.owner)
        for data in ('[]', '{"x":1.01,"y":1}', '{"x":0,"y":NaN}', '{"action":[],"x":0,"y":0}'):
            with self.assertRaises(web.HTTPBadRequest):
                await p.receive(a, data)

    async def test_backpressure(self):
        p = device.Preview("scrcpy")
        p.video = self.stream
        viewer = device.Viewer()
        viewer.video(self.stream, False, b"ignore")
        self.assertTrue(viewer.queue.empty())
        viewer.video(self.stream, True, b"key")
        for i in range(20):
            viewer.video(self.stream, False, b"delta")
        self.assertTrue(viewer.wait_key)
        self.assertEqual(viewer.pending, 6)
        self.assertEqual(viewer.queue.qsize(), 7)  # config + 6 frames
        for i in range(6):
            await p.receive(viewer, "ack")
        self.stream.control.write.assert_called_once_with(b"\x11")
        viewer.video(self.stream, False, b"ignore")
        self.assertEqual(viewer.pending, 0)
        viewer.video(self.stream, True, b"key2")
        self.assertEqual(viewer.pending, 1)
        await self.stream.close()

    async def test_fallback(self):
        p = device.Preview("scrcpy")
        p.capture_images = AsyncMock()
        with patch.object(scrcpy.Scrcpy, "start", side_effect=TimeoutError), \
             patch.object(scrcpy.Scrcpy, "close") as close:
            await p.produce(True)
            close.assert_awaited_once()
        p.capture_images.assert_awaited_once()
        self.assertIn("超时", p.status["fallback_reason"])
        self.assertIsNone(p.video)

    async def test_adb_and_legacy_stream(self):
        p = device.Preview()
        p.serial = "emulator-5554"
        viewer = device.Viewer("客户端使用 PNG 接口")
        p.clients.add(viewer)
        buffer = io.BytesIO()
        Image.new("RGB", (1080, 2400), "white").save(buffer, "PNG")
        ws = AsyncMock()
        messages = asyncio.Queue()
        ws.send_bytes.side_effect = messages.put_nowait
        with patch.object(device, "Emulator", None), patch.object(device, "adb", return_value=buffer.getvalue()) as adb:
            writer = asyncio.create_task(viewer.write(ws))
            task = asyncio.create_task(p.capture())
            try:
                png = await asyncio.wait_for(messages.get(), 3)
                with Image.open(io.BytesIO(png)) as im:
                    self.assertEqual((im.format, im.size), ("PNG", (360, 800)))
                self.assertEqual(p.status["transport"], "adb")
                self.assertIn("gRPC", p.status["fallback_reason"])
                await p.receive(viewer, '{"x":0.5,"y":0.5}')
                adb.assert_awaited_with(p.serial, "shell", "input", "tap", "540", "1200", timeout=8)
                await device.cancel(task)
                p.update("App 已运行", Picture((1, 1), b"abc"))
                await asyncio.wait_for(messages.get(), 1)
                for i in range(3):
                    p.update("App 已运行", Picture((1, 1), bytes([i]) * 3))
                self.assertEqual(viewer.pending, 2)
                await p.receive(viewer, "ack")
                final = await asyncio.wait_for(messages.get(), 1)
                with Image.open(io.BytesIO(final)) as im:
                    self.assertEqual(im.getpixel((0, 0)), (2, 2, 2))
                self.assertTrue(messages.empty())
            finally:
                await device.cancel(task)
                await device.cancel(writer)
