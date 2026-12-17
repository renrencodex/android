#!/usr/bin/env python3
"""Run the Hello World app in a headless emulator and control it in a browser."""

import argparse
import hashlib
import json
import math
import os
import signal
import struct
import subprocess
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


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
state = {"status": "正在启动", "error": "", "ready": False, "frame_version": 0,
         "width": 0, "height": 0, "frame": None, "serial": None}
state_lock = threading.Lock()
stop_event = threading.Event()
emulator_process = None


def update(**changes):
    with state_lock:
        previous_status = state["status"]
        state.update(changes)
    if "status" in changes and changes["status"] != previous_status:
        print(changes["status"], flush=True)


def run(command, *, timeout=30, input_text=None):
    result = subprocess.run(command, input=input_text, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=timeout, check=False)
    if result.returncode:
        raise RuntimeError(f"{' '.join(map(str, command))}: {result.stdout.strip()[-1200:]}")
    return result.stdout


def adb(serial, *args, timeout=30):
    return run([str(ADB), "-s", serial, *args], timeout=timeout)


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


def existing_serial():
    try:
        devices = run([str(ADB), "devices"], timeout=10)
    except (RuntimeError, subprocess.TimeoutExpired):
        return None
    for line in devices.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2 or parts[1] != "device" or not parts[0].startswith("emulator-"):
            continue
        serial = parts[0]
        try:
            result = subprocess.run([str(ADB), "-s", serial, "emu", "avd", "name"],
                                    text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    timeout=5, check=False)
        except subprocess.TimeoutExpired:
            continue
        if AVD_NAME in result.stdout.splitlines():
            return serial
    return None


def ensure_avd():
    names = run([str(EMULATOR), "-list-avds"])
    if AVD_NAME in names.splitlines():
        return
    update(status="正在创建 Android 虚拟设备")
    run([str(AVDMANAGER), "create", "avd", "-n", AVD_NAME, "-k", IMAGE_PACKAGE,
         "-d", "pixel_6"], timeout=90, input_text="no\n")


def start_emulator():
    global emulator_process
    serial = existing_serial()
    if serial:
        update(status="正在等待 Android 模拟器开机")
    else:
        ensure_avd()
        update(status="正在启动 Android 模拟器")
        log = open("/tmp/hello-world-emulator.log", "ab", buffering=0)
        try:
            emulator_process = subprocess.Popen(
                [str(EMULATOR), "-avd", AVD_NAME, "-no-window", "-gpu", "swiftshader",
                 "-memory", "2048", "-cores", "2", "-no-audio", "-no-boot-anim"],
                stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
            )
        finally:
            log.close()
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline and not stop_event.is_set():
        if emulator_process and emulator_process.poll() is not None:
            raise RuntimeError("模拟器提前退出；查看 /tmp/hello-world-emulator.log")
        serial = serial or existing_serial()
        if serial:
            try:
                if adb(serial, "shell", "getprop", "sys.boot_completed", timeout=8).strip() == "1":
                    update(serial=serial, status="Android 模拟器已启动")
                    return serial
            except (RuntimeError, subprocess.TimeoutExpired):
                serial = None
        time.sleep(2)
    raise RuntimeError("等待模拟器启动超时；查看 /tmp/hello-world-emulator.log")


def build_and_launch(serial):
    update(status="正在构建并安装 App", ready=False, error="", frame=None,
           width=0, height=0, frame_version=time.time_ns())
    try:
        result = subprocess.run([str(PROJECT / "gradlew"), "--no-daemon", "assembleDebug"],
                                cwd=PROJECT, text=True, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=360, check=False)
        Path("/tmp/hello-world-device-build.log").write_text(result.stdout)
        if result.returncode:
            raise RuntimeError(result.stdout.strip()[-1600:])
        if not APK.is_file():
            raise RuntimeError("Gradle 已完成，但找不到调试 APK")
        adb(serial, "install", "-r", str(APK), timeout=120)
        adb(serial, "shell", "am", "force-stop", "com.example.helloworld")
        adb(serial, "shell", "am", "start", "-n", "com.example.helloworld/.MainActivity")
        update(status="App 已运行", ready=True)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        update(status="构建或安装失败", error=str(exc)[-1600:], ready=False)


def manage_device():
    try:
        serial = start_emulator()
        previous = snapshot()
        build_and_launch(serial)
        while not stop_event.wait(1):
            current = snapshot()
            if current != previous:
                previous = current
                time.sleep(0.5)
                build_and_launch(serial)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        update(status="模拟器启动失败", error=str(exc)[-1600:], ready=False)


def app_in_foreground(serial):
    activities = adb(serial, "shell", "dumpsys", "activity", "activities", timeout=10)
    top = next((line for line in activities.splitlines() if "topResumedActivity=" in line), None)
    return top is None or "com.example.helloworld/" in top


def capture_screen():
    last_digest = None
    next_foreground_check = 0
    while not stop_event.wait(0.7):
        with state_lock:
            serial = state["serial"]
            ready = state["ready"]
        if not serial or not ready:
            last_digest = None
            next_foreground_check = 0
            continue
        try:
            if time.monotonic() >= next_foreground_check:
                if not app_in_foreground(serial):
                    update(status="正在重新打开 App", error="", frame=None,
                           width=0, height=0, frame_version=time.time_ns())
                    adb(serial, "shell", "am", "start", "-n", "com.example.helloworld/.MainActivity")
                    last_digest = None
                    next_foreground_check = time.monotonic() + 1
                    continue
                next_foreground_check = time.monotonic() + 3
            result = subprocess.run([str(ADB), "-s", serial, "exec-out", "screencap", "-p"],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    timeout=12, check=False)
            frame = result.stdout
            if result.returncode or len(frame) < 24 or not frame.startswith(b"\x89PNG\r\n\x1a\n"):
                raise RuntimeError(result.stderr.decode(errors="replace")[-400:] or "截图数据无效")
            digest = hashlib.sha256(frame).digest()
            if digest != last_digest:
                width, height = struct.unpack(">II", frame[16:24])
                if not width or not height:
                    raise RuntimeError("截图尺寸无效")
                update(frame=frame, width=width, height=height,
                       frame_version=time.time_ns(), status="App 已运行", error="")
                last_digest = digest
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            last_digest = None
            update(status="屏幕采集失败", error=str(exc)[-400:], frame=None,
                   frame_version=time.time_ns())


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(PREVIEW_DIR), **kwargs)

    def do_GET(self):
        if self.path == "/":
            self.path = "/device.html"
        if self.path.startswith("/api/status"):
            with state_lock:
                body = json.dumps({key: value for key, value in state.items()
                                   if key not in ("frame", "serial")}, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/api/frame"):
            with state_lock:
                frame = state["frame"]
            if frame is None:
                self.send_error(503, "Screen not ready")
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(frame)))
            self.end_headers()
            self.wfile.write(frame)
            return
        super().do_GET()

    def do_POST(self):
        if self.path != "/api/tap" or self.headers.get("Content-Type") != "application/json":
            self.send_error(404)
            return
        origin = self.headers.get("Origin")
        host = self.headers.get("Host")
        if origin and origin not in (f"http://{host}", f"https://{host}"):
            self.send_error(403)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 128:
                raise ValueError("Invalid body length")
            payload = json.loads(self.rfile.read(length))
            x, y = float(payload["x"]), float(payload["y"])
            if not (math.isfinite(x) and math.isfinite(y) and 0 <= x <= 1 and 0 <= y <= 1):
                raise ValueError("Coordinates must be between 0 and 1")
            with state_lock:
                serial, ready = state["serial"], state["ready"]
                width, height = state["width"], state["height"]
            if not serial or not ready or not width or not height:
                self.send_error(503, "Device not ready")
                return
            adb(serial, "shell", "input", "tap", str(round(x * (width - 1))),
                str(round(y * (height - 1))), timeout=8)
            self.send_response(204)
            self.end_headers()
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            self.send_error(400, "Invalid tap coordinates")
        except (RuntimeError, subprocess.TimeoutExpired):
            self.send_error(502, "ADB tap failed")

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)

    def stop_on_signal(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop_on_signal)
    threading.Thread(target=manage_device, daemon=True).start()
    threading.Thread(target=capture_screen, daemon=True).start()
    print(f"浏览器打开 http://{args.host}:{args.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        server.server_close()
        if emulator_process and emulator_process.poll() is None:
            emulator_process.terminate()


if __name__ == "__main__":
    main()
