"""Install or run the pinned scrcpy server. Wire format follows scrcpy v3.3.4."""

import asyncio
import hashlib
import os
import secrets
import struct
import tempfile
import urllib.request
from contextlib import suppress
from pathlib import Path

from frames import MAX_FPS, PROFILES


VERSION = "3.3.4"
SHA256 = "8588238c9a5a00aa542906b6ec7e6d5541d9ffb9b5d0f6e1bc0e365e2303079e"
CACHE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
SERVER = CACHE / "hello-world-preview" / f"scrcpy-server-v{VERSION}"
URL = f"https://github.com/Genymobile/scrcpy/releases/download/v{VERSION}/{SERVER.name}"

CONFIG = 1 << 63
KEY = 1 << 62
ACTIONS = {"down": 0, "up": 1, "move": 2, "cancel": 3}


def installed():
    return SERVER.is_file() and hashlib.sha256(SERVER.read_bytes()).hexdigest() == SHA256


def install():
    if not installed():
        with urllib.request.urlopen(URL, timeout=30) as response:
            data = response.read(1024 * 1024)
        if hashlib.sha256(data).hexdigest() != SHA256:
            raise RuntimeError("scrcpy-server SHA256 校验失败")
        SERVER.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=SERVER.parent) as directory:
            tmp = Path(directory) / SERVER.name
            tmp.write_bytes(data)
            tmp.replace(SERVER)
    print(f"scrcpy-server {VERSION} 校验通过 {SERVER}")


def video_format(config):
    """Read the visible size from the H.264 SPS. scrcpy sends the stream header only once."""
    units = config.split(b"\x00\x00\x01")
    sps = next((n[1:] for n in units if n and n[0] & 31 == 7), b"")
    if not 4 <= len(sps) <= 65536:
        raise RuntimeError("H.264 SPS 无效")
    # Remove emulation prevention bytes, then read unsigned Exp-Golomb fields.
    rbsp = sps[3:].replace(b"\x00\x00\x03", b"\x00\x00")
    bits = "".join(f"{byte:08b}" for byte in rbsp)
    offset = 0

    def read(count=1):
        nonlocal offset
        offset += count
        if offset > len(bits):
            raise ValueError("H.264 SPS 数据不完整")
        return int(bits[offset-count:offset], 2)

    def ue():
        zeros = bits.index("1", offset) - offset
        if zeros > 31:
            raise ValueError("H.264 SPS 字段过长")
        return read(2 * zeros + 1) - 1

    ue()  # seq_parameter_set_id
    chroma = 1
    if sps[0] in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135):
        chroma = ue()
        if chroma == 3:
            read()  # separate_colour_plane_flag
        ue()  # bit_depth_luma_minus8
        ue()  # bit_depth_chroma_minus8
        read()
        if read():  # seq_scaling_matrix_present_flag
            for i in range(12 if chroma == 3 else 8):
                if read():
                    scale = 8
                    for _ in range(16 if i < 6 else 64):
                        if not scale:
                            break
                        code = ue()
                        delta = (code + 1) // 2 if code & 1 else -(code // 2)
                        scale = (scale + delta) % 256
    ue()  # log2_max_frame_num_minus4
    order = ue()
    if order == 0:
        ue()
    elif order == 1:
        read()
        ue()
        ue()
        for _ in range(ue()):
            ue()
    ue()  # max_num_ref_frames
    read()
    width = (ue() + 1) * 16
    height = (ue() + 1) * 16
    fields = 2 - read()  # frame_mbs_only_flag
    if fields == 2:
        read()
    read()  # direct_8x8_inference_flag
    if read():  # frame_cropping_flag
        width -= (ue() + ue()) * (2 if chroma in (1, 2) else 1)
        height -= (ue() + ue()) * (2 if chroma == 1 else 1)
    height *= fields
    if not (0 < width <= 1200 and 0 < height <= 1200):
        raise RuntimeError("H.264 视频尺寸无效")
    return "avc1." + sps[:3].hex(), width, height


def touch_packet(action, x, y, width, height):
    # TYPE_INJECT_TOUCH_EVENT, one generic finger in encoded video coordinates.
    return struct.pack(">BBqiiHHHII", 2, ACTIONS[action], -2,
                       round(x * (width - 1)), round(y * (height - 1)), width, height,
                       65535 if action in ("down", "move") else 0, 0, 0)


class Scrcpy:
    def __init__(self, adb_path, serial, adb, quality=PROFILES["balanced"]):
        self.quality = quality
        self.adb_path, self.serial, self.adb = adb_path, serial, adb
        self.scid = f"{secrets.randbits(31):08x}"
        self.jar = f"/data/local/tmp/hello-preview-{self.scid}.jar"
        self.process = self.port = self.video = self.control = None
        self.owner = None
        self.config = None
        self.reset_timer = None

    async def start(self):
        if not installed():
            raise RuntimeError("请运行 python3 preview/scrcpy.py 安装或修复 scrcpy-server")
        await self.adb(self.serial, "push", SERVER, self.jar)
        self.port = int(await self.adb(self.serial, "forward", "tcp:0",
                                       f"localabstract:scrcpy_{self.scid}"))
        # A dedicated PTY also tears down app_process on an interrupted handshake.
        self.process = await asyncio.create_subprocess_exec(
            self.adb_path, "-s", self.serial, "shell", "-tt", f"CLASSPATH={self.jar}",
            "app_process", "/", "com.genymobile.scrcpy.Server", VERSION,
            f"scid={self.scid}", "tunnel_forward=true", "send_device_meta=false",
            "video_codec=h264", f"max_size={self.quality.max_size}", f"max_fps={MAX_FPS}",
            f"video_bit_rate={self.quality.video_bit_rate}",
            # The emulator raises low VBR targets. Use CBR and don't repeat idle frames.
            "video_codec_options=repeat-previous-frame-after:long=0,bitrate-mode=2",
            "audio=false", "clipboard_autosync=false", "cleanup=false", "log_level=warn",
            stdin=asyncio.subprocess.DEVNULL)
        # ADB accepts connections even before the Android socket is listening.
        while self.process.returncode is None:
            reader, self.video = await asyncio.open_connection("127.0.0.1", self.port)
            try:
                if await reader.read(1) == b"\0":
                    break
            except ConnectionError:
                pass
            self.video.close()
            await asyncio.sleep(0.05)
        else:
            raise RuntimeError("scrcpy-server 启动失败")
        self.reader = reader
        _, self.control = await asyncio.open_connection("127.0.0.1", self.port)
        await self.remove_forward()
        codec, self.width, self.height = struct.unpack(">4sII", await reader.readexactly(12))
        if codec != b"h264" or not (0 < self.width <= 1200 and 0 < self.height <= 1200):
            raise RuntimeError("scrcpy 视频头无效")
        # Like scrcpy's own cleanup helper, unlink after the VM has loaded the jar.
        await self.remove_jar()

    async def remove_jar(self):
        if self.jar:
            await self.adb(self.serial, "shell", "rm", "-f", self.jar, timeout=3)
            self.jar = None

    async def remove_forward(self):
        if self.port:
            await self.adb(self.serial, "forward", "--remove", f"tcp:{self.port}", timeout=3)
            self.port = None

    async def frame(self):
        while True:
            flags, size = struct.unpack(">QI", await self.reader.readexactly(12))
            if not 0 < size <= 4 * 1024 * 1024:
                raise RuntimeError("scrcpy 视频包大小无效")
            data = await self.reader.readexactly(size)
            if flags & CONFIG:
                codec, width, height = video_format(data)
                if (width, height) != (self.width, self.height):
                    self.width, self.height = width, height
                    self.release(self.owner)
                self.config = data
                self.codec = codec
                continue
            key = bool(flags & KEY)
            if key:
                if self.reset_timer:
                    self.reset_timer.cancel()
                    self.reset_timer = None
                if not self.config:
                    raise RuntimeError("H.264 缺少编码参数")
                data = self.config + data
            # Preserve scrcpy's 64-bit key flag and PTS. WebSocket frames carry size.
            return key, struct.pack(">Q", flags) + data

    def reset_video(self):
        if not self.reset_timer:
            self.control.write(b"\x11")  # TYPE_RESET_VIDEO
            # A static screen may stay silent, but a reset must produce an IDR.
            self.reset_timer = asyncio.get_running_loop().call_later(5, self.video.close)

    def touch(self, owner, action, x, y):
        if action == "down":
            if self.owner is not None:
                raise RuntimeError("已有触摸操作")
            self.owner = owner
        elif self.owner is not owner:
            return
        self.last = x, y
        self.control.write(touch_packet(action, x, y, self.width, self.height))
        if action in ("up", "cancel"):
            self.owner = None

    def release(self, owner):
        if self.owner is owner and owner is not None:
            self.touch(owner, "cancel", *self.last)

    async def close(self):
        if self.reset_timer:
            self.reset_timer.cancel()
        if self.control:
            with suppress(OSError):
                self.release(self.owner)
                await self.control.drain()
            self.control.close()
        if self.video:
            self.video.close()
        if self.process and self.process.returncode is None:
            try:
                await asyncio.wait_for(self.process.wait(), 1)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    self.process.kill()
                await self.process.wait()
        with suppress(OSError, RuntimeError):
            await self.remove_forward()
        with suppress(OSError, RuntimeError):
            await self.remove_jar()


if __name__ == "__main__":
    install()
