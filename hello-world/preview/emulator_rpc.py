"""Local, authenticated Android Emulator display and touch RPCs."""

import asyncio
import io
import os
import subprocess
from functools import cache
from pathlib import Path

import grpc
from google.protobuf import descriptor_pb2, message_factory
from PIL import Image


SERVICE = "/android.emulation.control.EmulatorController/"


@cache
def protocol(sdk):
    # Use the installed emulator's schema without generating source files.
    data = subprocess.check_output([
        "protoc", "-I", str(sdk / "emulator/lib"), "-I", "/usr/include",
        "--include_imports", "--descriptor_set_out=/dev/stdout", "emulator_controller.proto",
    ], timeout=10)
    files = descriptor_pb2.FileDescriptorSet.FromString(data).file
    types = message_factory.GetMessages(files)
    return {name: types["android.emulation.control." + name] for name in
            ("ImageFormat", "Image", "DisplayConfigurations", "TouchEvent")}


def endpoint(avd, serial):
    # Select the same running AVD as ADB, even if other emulators are active.
    home = Path(os.environ.get("ANDROID_EMULATOR_HOME",
                               os.environ.get("ANDROID_USER_HOME", Path.home() / ".android")))
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
    for directory in (runtime / "avd/running", home / "avd/running"):
        for path in directory.glob("pid_*.ini"):
            try:
                pid = int(path.stem.removeprefix("pid_"))
                if not Path(f"/proc/{pid}").exists() or path.stat().st_uid != os.getuid():
                    continue
                info = dict(line.split("=", 1) for line in path.read_text().splitlines()
                            if "=" in line)
                if info["avd.name"] == avd and "emulator-" + info["port.serial"] == serial:
                    if info.get("grpc.token"):
                        return int(info["grpc.port"]), info["grpc.token"]
            except (OSError, KeyError, ValueError):
                continue
    raise RuntimeError("未找到该模拟器的本地 gRPC 连接信息")


def png(size, pixels):
    # Let the emulator render the next frame while the host compresses this one.
    image = Image.frombytes("RGB", size, pixels)
    buffer = io.BytesIO()
    image.save(buffer, "PNG", compress_level=2)
    return buffer.getvalue()


class Emulator:
    def __init__(self, sdk, avd, serial):
        self.sdk, self.avd, self.serial = sdk, avd, serial
        self.touch_available = True

    async def frames(self):
        types = await asyncio.to_thread(protocol, self.sdk)
        port, token = endpoint(self.avd, self.serial)
        self.metadata = (("authorization", "Bearer " + token),)
        async with grpc.aio.insecure_channel(
            f"127.0.0.1:{port}", options=(("grpc.enable_http_proxy", 0),)
        ) as channel:
            displays = channel.unary_unary(
                SERVICE + "getDisplayConfigurations",
                response_deserializer=types["DisplayConfigurations"].FromString)
            config = await displays(b"", metadata=self.metadata, timeout=2)
            self.panel = next((d for d in config.displays if d.display == 0), None)
            if not self.panel or not self.panel.width or not self.panel.height:
                raise RuntimeError("无法确定模拟器屏幕尺寸")
            self.send = channel.unary_unary(SERVICE + "sendTouch")
            self.touch_event = types["TouchEvent"]
            image_format = types["ImageFormat"]
            request = image_format(width=540, height=1200,
                                   format=image_format.RGB888).SerializeToString()
            decode = types["Image"].FromString
            subscribe = channel.unary_stream(SERVICE + "streamScreenshot", response_deserializer=decode)
            current = channel.unary_unary(SERVICE + "getScreenshot", response_deserializer=decode)
            stream = subscribe(request, metadata=self.metadata)
            # A static screen may not trigger the first stream event for seconds.
            frame = await current(request, metadata=self.metadata, timeout=3)
            previous = None
            timestamp = 0
            while frame is not grpc.aio.EOF:
                pixels = frame.image
                if pixels and frame.timestampUs >= timestamp and pixels != previous:
                    previous = pixels
                    timestamp = frame.timestampUs
                    size = frame.format.width, frame.format.height
                    yield await asyncio.to_thread(png, size, pixels)
                frame = await stream.read()
            raise RuntimeError("模拟器已停止推送画面")

    async def tap(self, x, y):
        # Input uses native panel pixels, not the scaled screenshot dimensions.
        contact = self.touch_event()
        finger = contact.touches.add(x=round(x * (self.panel.width - 1)),
                                     y=round(y * (self.panel.height - 1)), pressure=800)
        try:
            try:
                await self.send(contact.SerializeToString(), metadata=self.metadata, timeout=1)
            finally:
                finger.pressure = 0
                await self.send(contact.SerializeToString(), metadata=self.metadata, timeout=1)
        except grpc.RpcError as exc:
            self.touch_available = False
            raise RuntimeError("模拟器触摸接口不可用") from exc
