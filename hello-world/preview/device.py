#!/usr/bin/env python3
"""Run the Hello World app in a headless emulator and control it in a browser."""

import argparse
import asyncio
import json
import os
import time
from contextlib import aclosing, suppress
from pathlib import Path

from aiohttp import WSMsgType, web

from frames import INTERVAL, MAX_FPS, PROFILES, WEBP, Picture, latest_frames
from scrcpy import ACTIONS, Scrcpy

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
DEFAULT_ENGINE = "grpc"
CLIENT_FALLBACKS = {
    "unsupported": "浏览器不支持 H.264 解码",
    "timeout": "浏览器首帧超时",
    "decode": "浏览器解码失败",
}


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
        # The AVD console can identify a booting emulator even while ADB is offline.
        if len(parts) < 2 or not parts[0].startswith("emulator-") or parts[1] not in ("device", "offline"):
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


def coordinates(payload):
    if not isinstance(payload, dict):
        raise web.HTTPBadRequest()
    try:
        x, y = float(payload["x"]), float(payload["y"])
    except (KeyError, ValueError, TypeError, OverflowError):
        raise web.HTTPBadRequest()
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise web.HTTPBadRequest()
    return x, y


class Viewer:
    """Bound unacknowledged frames independently for each browser."""

    def __init__(self, image_reason="", *, codec="png", quality=PROFILES["balanced"]):
        self.image_codec = codec
        self.quality = quality
        self.queued_image = None
        self.image_reason = image_reason
        self.queue = asyncio.Queue()
        self.epoch = 0
        self.pending = 0
        self.last_image = None
        self.wait_key = True
        self.codec = None

    def status(self, text):
        # Discard packets belonging to the old decoder, even if it never ACKs.
        self.epoch += 1
        self.pending = 0
        while not self.queue.empty():
            self.queue.get_nowait()
        self.wait_key = True
        self.codec = self.last_image = self.queued_image = None
        self.queue.put_nowait({"status": text, "epoch": self.epoch})

    def image(self, frame):
        # Queue only a notification. While waiting to encode, replace stale pixels.
        if self.queued_image is not None:
            self.queued_image = frame
        elif self.pending < 2 and self.last_image is not frame:
            self.pending += 1
            self.queued_image = frame
            self.queue.put_nowait(None)

    def video(self, stream, key, packet):
        if self.pending >= 6:
            # Delta frames depend on preceding frames. Resume only from an IDR.
            self.wait_key = True
            return
        if self.wait_key and not key:
            return
        if self.wait_key or self.codec != stream.codec:
            self.wait_key = False
            self.codec = stream.codec
            self.queue.put_nowait(dict(codec=self.codec, width=stream.width, height=stream.height,
                                       epoch=self.epoch))
        self.pending += 1
        self.queue.put_nowait(packet)

    async def write(self, ws):
        loop = asyncio.get_running_loop()
        next_encode = next_send = 0
        try:
            while True:
                data = await self.queue.get()
                if data is None:
                    epoch = self.epoch
                    if next_encode > loop.time():
                        await asyncio.sleep(next_encode - loop.time())
                    if epoch != self.epoch:
                        continue
                    self.last_image, self.queued_image = self.queued_image, None
                    next_encode = loop.time() + INTERVAL
                    data = await self.last_image.encode(self.image_codec, self.quality.webp_quality)
                    if next_send > loop.time():
                        await asyncio.sleep(next_send - loop.time())
                    if epoch != self.epoch:
                        continue
                    next_send = loop.time() + INTERVAL
                if isinstance(data, bytes):
                    await ws.send_bytes(data)
                else:
                    await ws.send_json(data)
        except ConnectionError:
            pass
        finally:
            await ws.close()


class Preview:
    def __init__(self, engine="auto", quality="balanced"):
        self.quality = PROFILES[quality]
        self.preferred = DEFAULT_ENGINE if engine == "auto" else engine
        self.video = None
        self.switch = asyncio.Event()
        self.process = None
        self.serial = None
        self.rpc = None
        self.frame = None
        self.status = dict(status="正在启动", ready=False, error="", width=0, height=0,
                           frame_version=0, transport=None, engine=engine,
                           preferred=self.preferred, fallback_reason="", quality=quality,
                           max_fps=MAX_FPS, video_bit_rate=self.quality.video_bit_rate,
                           webp_quality=self.quality.webp_quality)
        self.clients = set()
        self.tap_lock = asyncio.Lock()
        self.capture_now = asyncio.Event()

    def update(self, status, frame=None, error=""):
        mode = ("grpc" if self.rpc else "adb") if frame else None
        if frame is not None and mode == self.status["transport"] and frame == self.frame:
            return
        width, height = frame.size if frame else (0, 0)
        if status != self.status["status"] or mode != self.status["transport"]:
            print(status, mode or error, flush=True)
        self.frame = frame
        self.status.update(status=status, ready=frame is not None, error=error,
                           width=width, height=height, transport=mode, frame_version=time.time_ns())
        for viewer in self.clients:
            if frame:
                viewer.image(frame)
            else:
                viewer.status(error or status)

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

    def image_reason(self):
        return next((v.image_reason for v in self.clients if v.image_reason), "")

    async def capture(self):
        # One producer per AVD, including while a legacy PNG client is connected.
        while True:
            self.switch.clear()
            reason = self.image_reason() if self.preferred == "scrcpy" else ""
            self.status["fallback_reason"] = reason
            task = asyncio.create_task(self.produce(self.preferred == "scrcpy" and not reason))
            try:
                await self.switch.wait()
                self.update("正在切换预览方式")
            finally:
                await cancel(task)

    async def produce(self, video):
        if video:
            try:
                await self.capture_video()
            except (OSError, RuntimeError, EOFError, ValueError) as exc:
                reason = str(exc) or "scrcpy 视频响应超时"
                self.status["fallback_reason"] = reason
                print(f"scrcpy 不可用，切换到图片预览 ({reason})", flush=True)
                self.update("正在切换到图片预览")
        await self.capture_images()

    async def capture_video(self):
        stream = Scrcpy(ADB, self.serial, adb, self.quality)
        try:
            async with asyncio.timeout(5):
                await stream.start()
                key, packet = await stream.frame()
                if not key:
                    raise RuntimeError("scrcpy 首帧不是关键帧")
            self.video = stream
            self.status.update(status="App 已运行", ready=True, error="", transport="scrcpy",
                               width=stream.width, height=stream.height)
            print("App 已运行 scrcpy", stream.codec, stream.width, stream.height, flush=True)
            while True:
                if (stream.width, stream.height) != (self.status["width"], self.status["height"]):
                    self.status.update(width=stream.width, height=stream.height)
                    for viewer in self.clients:
                        viewer.status("正在调整画面尺寸")
                self.status["frame_version"] = time.time_ns()
                for viewer in self.clients:
                    if not viewer.image_reason:
                        viewer.video(stream, key, packet)
                # Android stops producing packets on a static screen. EOF still signals failure.
                key, packet = await stream.frame()
        finally:
            self.video = None
            if self.status["ready"]:
                self.update("正在断开视频连接")
            await stream.close()

    async def capture_images(self):
        cause = self.status["fallback_reason"]
        while True:
            if Emulator is not None:
                try:
                    rpc = Emulator(SDK, AVD_NAME, self.serial)
                    async with aclosing(latest_frames(rpc.frames(self.quality.max_size))) as frames:
                        async for frame in frames:
                            self.rpc = rpc
                            self.status["fallback_reason"] = cause
                            self.update("App 已运行", frame)
                    raise RuntimeError("模拟器已停止推送画面")
                except Exception as exc:
                    # Different SDK versions can lack a schema, token or streaming RPC.
                    reason = f"gRPC 不可用 ({type(exc).__name__})"
                    print(reason, "切换到 ADB", flush=True)
                    if self.rpc:
                        self.update("正在切换到 ADB")
                finally:
                    self.rpc = None
            else:
                reason = "缺少 gRPC 依赖"
            self.status["fallback_reason"] = "，".join(filter(None, (cause, reason)))

            retry = time.monotonic() + 15
            while time.monotonic() < retry or Emulator is None:
                self.capture_now.clear()
                try:
                    png = await adb(self.serial, "exec-out", "screencap", "-p",
                                    binary=True, timeout=12)
                    frame = await asyncio.to_thread(Picture.from_adb, png, self.quality.max_size)
                    self.update("App 已运行", frame)
                except DEVICE_ERRORS as exc:
                    self.update("屏幕采集失败", error=str(exc) or "屏幕采集超时")
                with suppress(TimeoutError):
                    await asyncio.wait_for(self.capture_now.wait(), timeout=0.7)

    async def tap(self, payload):
        x, y = coordinates(payload)
        async with self.tap_lock:
            if not self.status["ready"]:
                raise web.HTTPServiceUnavailable()
            try:
                if self.video:
                    self.video.touch(self, "down", x, y)
                    self.video.touch(self, "up", x, y)
                    await self.video.control.drain()
                elif self.rpc and self.rpc.touch_available:
                    await self.rpc.tap(x, y)
                else:
                    if self.rpc:
                        width, height = self.rpc.panel.width, self.rpc.panel.height
                    else:
                        width, height = self.frame.native_size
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
        if self.frame:
            frame = await self.frame.encode("png", self.quality.webp_quality)
        elif self.video and self.status["ready"]:
            # The diagnostic PNG is requested rarely. Do not run a second stream.
            try:
                frame = await adb(self.serial, "exec-out", "screencap", "-p",
                                  binary=True, timeout=12)
            except DEVICE_ERRORS as exc:
                raise web.HTTPBadGateway(reason="Screenshot failed") from exc
        else:
            raise web.HTTPServiceUnavailable(reason="Screen not ready")
        return web.Response(body=frame, content_type="image/png")

    async def http_status(self, request):
        codec = None
        if self.status["transport"] == "scrcpy":
            codec = "h264"
        elif self.frame:
            codecs = {client.image_codec for client in self.clients}
            codec = "+".join(sorted(codecs)) if codecs else ("webp" if WEBP else "png")
        return web.json_response({**self.status, "codec": codec})

    async def receive(self, viewer, data):
        if data == "reset" and self.video and not viewer.image_reason:
            viewer.wait_key = True
            self.video.reset_video()
            return
        if data == "ack" or data.startswith("ack:"):
            # Retain plain ACKs from older clients. New clients label in-flight ACKs.
            if not viewer.pending or data not in ("ack", f"ack:{viewer.epoch}"):
                return
            viewer.pending -= 1
            if self.frame:
                viewer.image(self.frame)
            elif self.video and viewer.wait_key and not viewer.pending:
                self.video.reset_video()
            return
        if data in CLIENT_FALLBACKS and not viewer.image_reason:
            if self.preferred == "scrcpy" and not self.image_reason():
                self.switch.set()
            viewer.image_reason = CLIENT_FALLBACKS[data]
            return
        payload = json.loads(data)
        if isinstance(payload, dict) and payload.get("epoch", viewer.epoch) != viewer.epoch:
            return
        if not isinstance(payload, dict) or "action" not in payload:
            await self.tap(payload)
            return
        action = payload["action"]
        if action == "cancel":
            if self.video:
                self.video.release(viewer)
            return
        if (not isinstance(action, str) or action not in ACTIONS or not self.video
                or not self.status["ready"] or viewer.image_reason):
            raise web.HTTPBadRequest()
        self.video.touch(viewer, action, *coordinates(payload))
        await self.video.control.drain()

    async def stream(self, request):
        ws = web.WebSocketResponse(heartbeat=15, max_msg_size=256, compress=False)
        await ws.prepare(request)
        legacy = request.path == "/api/stream"
        webp = WEBP and not legacy and request.query.get("image") == "webp"
        viewer = Viewer("客户端使用 PNG 接口" if legacy else "",
                        codec="webp" if webp else "png", quality=self.quality)
        if legacy and self.preferred == "scrcpy" and not self.image_reason():
            self.switch.set()
        self.clients.add(viewer)
        writer = asyncio.create_task(viewer.write(ws))
        try:
            if self.frame:
                viewer.image(self.frame)
            elif self.video and not legacy and self.status["ready"]:
                self.video.reset_video()
            else:
                viewer.status(self.status["error"] or self.status["status"])
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    break
                try:
                    await self.receive(viewer, msg.data)
                except (ValueError, RuntimeError, web.HTTPException):
                    await ws.send_json({"error": "操作失败，请稍后重试"})
        finally:
            self.clients.discard(viewer)
            if self.video:
                self.video.release(viewer)
            if viewer.image_reason and self.preferred == "scrcpy" and not self.image_reason():
                self.switch.set()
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
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            if not task.done():
                # A parent cancellation during an engine change must still wait for cleanup.
                with suppress(asyncio.CancelledError):
                    await task
                raise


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
    parser.add_argument("--engine", choices=("auto", "grpc", "scrcpy"), default="auto",
                        help=f"自动模式优先 {DEFAULT_ENGINE}")
    parser.add_argument("--quality", choices=PROFILES, default="balanced",
                        help="预览画质，默认 balanced，所有档位最高 15 FPS")
    args = parser.parse_args()
    preview = Preview(args.engine, args.quality)
    app = web.Application(client_max_size=256, middlewares=[local_requests])
    app.add_routes([
        web.get("/", page),
        web.get("/device.html", page),
        web.get("/api/status", preview.http_status),
        web.get("/api/frame", preview.http_frame),
        web.post("/api/tap", preview.http_tap),
        web.get("/api/stream", preview.stream),
        web.get("/api/video", preview.stream),
    ])
    app.cleanup_ctx.append(preview.lifecycle)
    web.run_app(app, host=args.host, port=args.port, shutdown_timeout=2)


if __name__ == "__main__":
    main()
