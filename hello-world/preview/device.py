#!/usr/bin/env python3
"""Run the Hello World app in a headless emulator and control it in a browser."""

import argparse
import asyncio
import json
import os
import struct
import time
from contextlib import aclosing, suppress
from pathlib import Path

from aiohttp import WSMsgType, web

try:
    from emulator_rpc import Emulator
except ImportError:
    Emulator = None


PROJECT = Path(__file__).resolve().parent.parent
PREVIEW_DIR = PROJECT / "preview"
SDK = Path(os.environ.get("ANDROID_HOME", Path.home() / "Android" / "Sdk"))
ADB = SDK / "platform-tools" / "adb"
EMULATOR = SDK / "emulator" / "emulator"
AVDMANAGER = SDK / "cmdline-tools" / "latest" / "bin" / "avdmanager"
AVD_NAME = "hello_world_api36"
IMAGE_PACKAGE = "system-images;android-36;default;x86_64"
APK = PROJECT / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"
WATCHED = (
    PROJECT / "app" / "src" / "main",
    PROJECT / "app" / "build.gradle.kts",
    PROJECT / "gradle" / "libs.versions.toml",
)
PACKAGE = "com.example.helloworld"
DEVICE_ERRORS = (OSError, RuntimeError, TimeoutError)


async def run(*args, timeout=30, input_text=None, binary=False, log=None):
    process = await asyncio.create_subprocess_exec(
        *args, cwd=PROJECT, stdin=asyncio.subprocess.PIPE if input_text else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE if binary else asyncio.subprocess.STDOUT)
    try:
        data, error = await asyncio.wait_for(
            process.communicate(input_text.encode() if input_text else None), timeout)
    except (TimeoutError, asyncio.CancelledError):
        with suppress(ProcessLookupError):
            process.kill()
        await process.wait()
        raise
    if log:
        Path(log).write_bytes(data)
    if process.returncode:
        message = (error if binary else data).decode(errors="replace").strip()
        raise RuntimeError(message[-1600:] or f"{args[0]} 退出码 {process.returncode}")
    return data if binary else data.decode(errors="replace")


async def adb(serial, *args, **options):
    return await run(ADB, "-s", serial, *args, **options)


def snapshot():
    files = []
    for path in WATCHED:
        paths = path.rglob("*") if path.is_dir() else (path,)
        for item in paths:
            if item.is_file():
                try:
                    stat = item.stat()
                except FileNotFoundError:
                    continue
                files.append((str(item), stat.st_mtime_ns, stat.st_size))
    return tuple(sorted(files))


async def existing_serial():
    devices = await run(ADB, "devices", timeout=10)
    for line in devices.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2 or parts[1] != "device" or not parts[0].startswith("emulator-"):
            continue
        serial = parts[0]
        try:
            name = await adb(serial, "emu", "avd", "name", timeout=5)
        except DEVICE_ERRORS:
            continue
        if AVD_NAME in name.splitlines():
            return serial


async def build_and_launch(serial):
    await run(PROJECT / "gradlew", "--no-daemon", "assembleDebug",
              timeout=360, log="/tmp/hello-world-device-build.log")
    if not APK.is_file():
        raise RuntimeError("Gradle 已完成，但找不到调试 APK")
    await adb(serial, "install", "-r", APK, timeout=120)
    await adb(serial, "shell", "am", "force-stop", PACKAGE)
    await launch(serial)


async def launch(serial):
    await adb(serial, "shell", "am", "start", "-W", "-n", PACKAGE + "/.MainActivity")


async def app_in_foreground(serial):
    activities = await adb(serial, "shell", "dumpsys", "activity", "activities", timeout=10)
    top = next((line for line in activities.splitlines() if "topResumedActivity=" in line), None)
    return top is None or PACKAGE + "/" in top


class Preview:
    def __init__(self):
        self.process = None
        self.serial = None
        self.rpc = None
        self.frame = None
        self.status = dict(status="正在启动", ready=False, error="", width=0, height=0,
                           frame_version=0, transport=None)
        self.clients = set()
        self.tap_lock = asyncio.Lock()
        self.capture_now = asyncio.Event()

    def update(self, status, frame=None, error=""):
        if frame is not None and frame == self.frame:
            return
        width = height = 0
        if frame is not None:
            if not frame.startswith(b"\x89PNG\r\n\x1a\n") or len(frame) < 24:
                raise RuntimeError("截图数据无效")
            width, height = struct.unpack(">II", frame[16:24])
            if not width or not height:
                raise RuntimeError("截图尺寸无效")
        mode = ("grpc" if self.rpc else "adb") if frame else None
        if status != self.status["status"] or mode != self.status["transport"]:
            print(status, mode or error, flush=True)
        self.frame = frame
        self.status.update(status=status, ready=frame is not None, error=error,
                           width=width, height=height, transport=mode, frame_version=time.time_ns())
        for changed in self.clients:
            changed.set()

    async def start_emulator(self):
        serial = await existing_serial()
        if not serial and (not self.process or self.process.returncode is not None):
            if AVD_NAME not in (await run(EMULATOR, "-list-avds")).splitlines():
                self.update("正在创建 Android 虚拟设备")
                await run(AVDMANAGER, "create", "avd", "-n", AVD_NAME, "-k", IMAGE_PACKAGE,
                          "-d", "pixel_6", timeout=90, input_text="no\n")
            self.update("正在启动 Android 模拟器")
            with open("/tmp/hello-world-emulator.log", "ab") as log:
                self.process = await asyncio.create_subprocess_exec(
                    EMULATOR, "-avd", AVD_NAME, "-no-window", "-gpu", "swiftshader",
                    "-memory", "2048", "-cores", "2", "-no-audio", "-no-boot-anim",
                    stdout=log, stderr=asyncio.subprocess.STDOUT, start_new_session=True)
        self.update("正在等待 Android 模拟器开机")
        deadline = time.monotonic() + 240
        while time.monotonic() < deadline:
            if not serial and self.process and self.process.returncode is not None:
                raise RuntimeError("模拟器提前退出，请查看 /tmp/hello-world-emulator.log")
            serial = serial or await existing_serial()
            if serial:
                try:
                    if (await adb(serial, "shell", "getprop", "sys.boot_completed", timeout=8)).strip() == "1":
                        return serial
                except DEVICE_ERRORS:
                    serial = None
            await asyncio.sleep(2)
        raise RuntimeError("等待模拟器启动超时，请查看 /tmp/hello-world-emulator.log")

    async def manage(self):
        while True:
            try:
                self.serial = await self.start_emulator()
                await self.watch()
            except DEVICE_ERRORS as exc:
                self.update("正在重新连接模拟器", error=str(exc) or "设备响应超时")
                await asyncio.sleep(3)

    async def watch(self):
        previous = None
        capture = None
        try:
            while True:
                current = snapshot()
                if current != previous:
                    if previous is not None:
                        await asyncio.sleep(0.5)
                        current = snapshot()
                    previous = current
                    self.update("正在构建并安装 App")
                    await cancel(capture)
                    capture = None
                    try:
                        await build_and_launch(self.serial)
                    except DEVICE_ERRORS as exc:
                        self.update("构建或安装失败", error=str(exc) or "构建或安装超时")
                    else:
                        capture = asyncio.create_task(self.capture())
                    check_at = time.monotonic() + 3
                elif time.monotonic() >= check_at:
                    foreground = await app_in_foreground(self.serial)
                    if capture and not foreground:
                        self.update("正在重新打开 App")
                        await cancel(capture)
                        await launch(self.serial)
                        capture = asyncio.create_task(self.capture())
                    check_at = time.monotonic() + 3
                await asyncio.sleep(1)
        finally:
            await cancel(capture)

    async def capture(self):
        while True:
            if Emulator is not None:
                try:
                    rpc = Emulator(SDK, AVD_NAME, self.serial)
                    async with aclosing(rpc.frames()) as frames:
                        async for frame in frames:
                            self.rpc = rpc
                            self.update("App 已运行", frame)
                except Exception as exc:
                    # Different SDK versions can lack a schema, token or streaming RPC.
                    print(f"gRPC 不可用，切换到 ADB ({type(exc).__name__})", flush=True)
                    if self.rpc:
                        self.update("正在切换到 ADB")
                finally:
                    self.rpc = None

            retry = time.monotonic() + 15
            while time.monotonic() < retry or Emulator is None:
                self.capture_now.clear()
                try:
                    png = await adb(self.serial, "exec-out", "screencap", "-p",
                                    binary=True, timeout=12)
                    self.update("App 已运行", png)
                except DEVICE_ERRORS as exc:
                    self.update("屏幕采集失败", error=str(exc) or "屏幕采集超时")
                with suppress(TimeoutError):
                    await asyncio.wait_for(self.capture_now.wait(), timeout=0.7)

    async def tap(self, payload):
        if not isinstance(payload, dict):
            raise web.HTTPBadRequest()
        try:
            x, y = float(payload["x"]), float(payload["y"])
        except (KeyError, ValueError, TypeError, OverflowError):
            raise web.HTTPBadRequest()
        if not (0 <= x <= 1 and 0 <= y <= 1):
            raise web.HTTPBadRequest()
        async with self.tap_lock:
            if not self.frame:
                raise web.HTTPServiceUnavailable()
            try:
                if self.rpc and self.rpc.touch_available:
                    await self.rpc.tap(x, y)
                else:
                    if self.rpc:
                        width, height = self.rpc.panel.width, self.rpc.panel.height
                    else:
                        width, height = self.status["width"], self.status["height"]
                    await adb(self.serial, "shell", "input", "tap", str(round(x * (width - 1))),
                              str(round(y * (height - 1))), timeout=8)
                    self.capture_now.set()
            except DEVICE_ERRORS as exc:
                # Never replay an ambiguous press. It may have reached Android already.
                raise web.HTTPBadGateway(reason="Tap failed") from exc

    async def http_tap(self, request):
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        try:
            await self.tap(await request.json())
        except ValueError:
            raise web.HTTPBadRequest()
        return web.Response(status=204)

    async def http_frame(self, request):
        if not self.frame:
            raise web.HTTPServiceUnavailable(reason="Screen not ready")
        return web.Response(body=self.frame, content_type="image/png")

    async def http_status(self, request):
        return web.json_response(self.status)

    async def stream(self, request):
        ws = web.WebSocketResponse(heartbeat=15, max_msg_size=256, compress=False)
        await ws.prepare(request)
        changed = asyncio.Event()
        changed.set()
        self.clients.add(changed)
        pending = 0

        async def push():
            nonlocal pending
            last = None
            try:
                while True:
                    await changed.wait()
                    changed.clear()
                    if not self.frame:
                        last = None
                        await ws.send_json({"status": self.status["error"] or self.status["status"]})
                    elif pending < 2 and last != self.status["frame_version"]:
                        # Keep only the newest frame while the client is busy decoding.
                        pending += 1
                        last = self.status["frame_version"]
                        await ws.send_bytes(self.frame)
                        await asyncio.sleep(1 / 30)
            finally:
                await ws.close()

        writer = asyncio.create_task(push())
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    break
                if msg.data == "ack":
                    pending = max(0, pending - 1)
                    changed.set()
                    continue
                try:
                    await self.tap(json.loads(msg.data))
                except (ValueError, web.HTTPException):
                    await ws.send_json({"error": "点击失败，请稍后重试"})
        finally:
            self.clients.discard(changed)
            await cancel(writer)
        return ws

    async def lifecycle(self, app):
        manager = asyncio.create_task(self.manage())
        yield
        await cancel(manager)
        if self.process and self.process.returncode is None:
            self.process.terminate()
            await self.process.wait()


async def cancel(task):
    if task:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


@web.middleware
async def local_requests(request, handler):
    origin = request.headers.get("Origin")
    host = request.headers.get("Host")
    if origin and origin not in (f"http://{host}", f"https://{host}"):
        raise web.HTTPForbidden()
    response = await handler(request)
    response.headers["Cache-Control"] = "no-store"
    return response


async def page(request):
    return web.FileResponse(PREVIEW_DIR / "device.html")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    preview = Preview()
    app = web.Application(client_max_size=256, middlewares=[local_requests])
    app.add_routes([
        web.get("/", page),
        web.get("/device.html", page),
        web.get("/api/status", preview.http_status),
        web.get("/api/frame", preview.http_frame),
        web.post("/api/tap", preview.http_tap),
        web.get("/api/stream", preview.stream),
    ])
    app.cleanup_ctx.append(preview.lifecycle)
    web.run_app(app, host=args.host, port=args.port, shutdown_timeout=2)


if __name__ == "__main__":
    main()
