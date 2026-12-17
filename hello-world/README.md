# 在 Ubuntu Server 上开发 Hello World

开发环境为 **Ubuntu Server 26.04 LTS（x86_64，无桌面环境）**。服务器通过命令行构建 APK，在无窗口模拟器中运行 App。浏览器只在本地电脑上使用，服务器无需安装桌面、浏览器或图形化开发工具。

| 目标 | 需要的步骤 |
| --- | --- |
| 生成调试 APK | [安装构建工具](#2-在服务器上安装构建工具)，然后[构建 APK](#3-获取源码并构建-apk)，无需模拟器或 KVM |
| 在本地浏览器操作 App | 构建后[配置无窗口模拟器和端口转发](#4-在本地浏览器操作服务器上的-app) |
| 把 APK 下载到本地或安装到手机 | 构建后直接看[下载与安装](#5-下载-apk-和安装到手机) |

下文默认在**服务器的 Bash 终端**执行命令。标有**本地电脑**的命令在你使用浏览器的电脑上执行。示例中的 `dev@server.example.com` 需要换成实际的 SSH 用户名和服务器地址。

## 1. 项目概况

这是一个用 Kotlin 和 Jetpack Compose 编写的单模块 Android App。启动后显示“Hello, World!”和“点击我”按钮。点击按钮会增加计数并弹出对话框。

| 项目配置 | 当前值 | 配置位置 |
| --- | --- | --- |
| 应用 ID | `com.example.helloworld` | `app/build.gradle.kts` |
| 最低 Android 版本 | API 24 | `app/build.gradle.kts` |
| 编译和目标版本 | API 36 | `app/build.gradle.kts` |
| Java 工具链 | JDK 17 | `app/build.gradle.kts` |
| Gradle | 9.1.0，项目 Wrapper 自动下载 | `gradle/wrapper/gradle-wrapper.properties` |
| Android Gradle Plugin / Kotlin | 9.0.1 / 2.3.20 | `gradle/libs.versions.toml` |
| 服务器预览监听地址 | `127.0.0.1:8766` | `preview/device.py` |

这些版本是当前项目的配置，不需要安装全局 Gradle。项目使用的 Compose 和其他依赖版本以 `gradle/libs.versions.toml` 为准。

### 主要文件

```text
hello-world/
├── app/src/main/kotlin/com/example/helloworld/MainActivity.kt  # 启动页、按钮和对话框
├── app/src/main/res/values/strings.xml                         # 界面文案
├── app/src/main/kotlin/com/example/helloworld/ui/theme/          # Compose 主题
├── app/build.gradle.kts                                          # App、SDK 和依赖配置
├── gradle/libs.versions.toml                                     # 依赖版本
├── gradlew                                                       # Gradle Wrapper
└── preview/
    ├── device.py                                                 # 无界面模拟器与 HTTP 服务
    ├── device.html                                               # 带手机框的交互页面
    ├── emulator_rpc.py                                           # 模拟器 gRPC 画面与点击
    ├── scrcpy.py                                                 # scrcpy-server 安装、视频与触摸
    └── tests/                                                    # 协议测试与浏览器实测
```

`ui/main/` 和 `Navigation*.kt` 中还有模板生成的示例代码。当前启动路径是 `MainActivity` → `HelloWorldScreen()`。修改实际首页时应编辑 `MainActivity.kt`。

## 2. 在服务器上安装构建工具

### 2.1 安装基础软件

在**本地电脑**执行以下命令登录服务器。已经打开服务器终端或使用开发平台终端时，跳过这一步。

```bash
ssh dev@server.example.com
```

在**服务器**上使用同一个开发账户安装 Android 工具、构建和启动预览。安装系统软件包需要管理员权限。如果已经以 `root` 登录，省略文中命令的 `sudo`。

```bash
uname -m
sudo apt-get update
sudo apt-get install -y ca-certificates curl git unzip openjdk-17-jdk-headless
```

确认 `uname -m` 输出 `x86_64`。下文的 JDK 路径、CLI 安装包和模拟器镜像都对应这个架构。

### 2.2 配置 Bash 和 Android CLI

在服务器上执行下面三行，并把它们加入当前账户的 `~/.bashrc`，让后续 SSH 会话也能找到工具。已有 SDK 时，将 `ANDROID_HOME` 改为实际目录。

```bash
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
export ANDROID_HOME="$HOME/Android/Sdk"
export PATH="$HOME/.local/bin:$JAVA_HOME/bin:$ANDROID_HOME/platform-tools:$PATH"
```

安装 [Android CLI](https://developer.android.com/tools/agents/android-cli) 并初始化。已完成 `android init` 的账户可跳过这一步。

```bash
curl -fsSL https://dl.google.com/android/cli/latest/linux_x86_64/install.sh | bash
android init
```

检查 Java 和 CLI。两个 Java 版本应为 17，`android info` 中的 `sdk` 应与 `ANDROID_HOME` 一致。本工作区的 SDK 路径是 `/root/Android/Sdk`。

```bash
java -version
javac -version
android --version
android info
```

### 2.3 安装 Android SDK

`android init` 用于初始化 CLI 环境。项目指定的 API 36 和构建工具需要单独安装。安装时按终端提示阅读并接受所需许可。

```bash
android sdk install platforms/android-36
android sdk install build-tools/36.0.0
android sdk install platform-tools
android sdk list
adb version
```

`platform-tools` 提供 ADB，供模拟器和真机调试使用。如果只需要生成 APK，完成下一节即可。

## 3. 获取源码并构建 APK

首次在新服务器上获取源码时执行以下命令。已有仓库时跳过克隆。

```bash
mkdir -p "$HOME/workspace"
git clone https://github.com/renrencodex/android.git "$HOME/workspace/android"
```

进入包含 `gradlew` 的项目目录。本工作区的完整路径为 `/root/workspace/android/hello-world`。

```bash
cd "$HOME/workspace/android/hello-world"
if [ ! -f local.properties ]; then
  printf 'sdk.dir=%s\n' "$ANDROID_HOME" > local.properties
fi
./gradlew assembleDebug
ls -lh app/build/outputs/apk/debug/app-debug.apk
```

如果已有 `local.properties`，检查其中的 `sdk.dir` 是否与 `ANDROID_HOME` 指向同一目录。该文件仅用于当前机器，Git 已忽略它。

首次构建时，Gradle Wrapper 会下载 Gradle 和项目依赖。服务器需要能够访问 Gradle 分发站点、Google Maven 和 Maven Central 等仓库。看到 `BUILD SUCCESSFUL` 后，调试包位于项目目录下的 **`app/build/outputs/apk/debug/app-debug.apk`**。

## 4. 在本地浏览器操作服务器上的 App

```text
本地电脑                                      Ubuntu Server
浏览器 ←─ WebSocket 经 SSH 端口转发 ─→ device.py ←─ gRPC 或 scrcpy ─→ 无窗口模拟器
```

### 4.1 服务器安装预览依赖

服务器用 `aiohttp` 在同一端口提供网页、WebSocket 和 HTTP 接口。gRPC 负责从模拟器接收画面和发送触摸事件，Pillow 负责压缩画面。首次配置或从旧版预览升级时，在服务器上安装以下依赖。

```bash
sudo apt-get install -y python3 python3-aiohttp python3-grpcio python3-protobuf \
  protobuf-compiler libprotobuf-dev python3-pil libx11-xcb1 libpulse0 libdrm2 libxi6 libxkbfile1
python3 -c 'import aiohttp, grpc, google.protobuf, PIL'
protoc --version
```

如果 SDK 已包含下列三个包，跳过安装步骤。服务会读取 SDK 自带的 `emulator_controller.proto`，用 `protoc` 在内存中加载与当前模拟器匹配的接口。

```bash
android sdk install cmdline-tools/latest
android sdk install emulator
android sdk install system-images/android-36/default/x86_64
python3 --version
android sdk list
```

脚本用 `cmdline-tools/latest/bin/avdmanager` 创建虚拟设备。请安装上面指定的 `default/x86_64` 镜像。

**可选的 scrcpy 预览**支持长按、单指滑动和拖拽。使用前在项目目录运行一次安装命令。

```bash
cd "$HOME/workspace/android/hello-world"
python3 preview/scrcpy.py
```

脚本从 [Genymobile 官方发布页](https://github.com/Genymobile/scrcpy/releases/tag/v3.3.4)下载 `scrcpy-server-v3.3.4`，校验 SHA256 后保存到 `${XDG_CACHE_HOME:-$HOME/.cache}/hello-world-preview/`。已通过校验时可离线使用。服务启动时也会校验文件。版本和[通信协议](https://github.com/Genymobile/scrcpy/blob/v3.3.4/doc/develop.md)配套，升级时需要一起验证。无需安装桌面客户端、FFmpeg 或额外的 Android App。

### 4.2 服务器检查 KVM

```bash
ls -l /dev/kvm
id -nG
"$ANDROID_HOME/emulator/emulator" -accel-check
```

看到 `KVM (version 12) is installed and usable.` 或类似输出，说明当前账户可以使用加速。脚本给模拟器分配 2 个虚拟 CPU 和 2048 MiB 内存，服务器还要留出 Gradle 构建所需的内存和磁盘空间。本工作区所在服务器约有 8 GiB 内存。

- 如果 `/dev/kvm` 属于 `kvm` 组且当前账户没有读写权限，执行 `sudo usermod -aG kvm "$USER"`。退出后重新登录，重新检查加速。
- 如果没有 `/dev/kvm`，检查主机虚拟化设置和 KVM 内核模块。云主机需确认实例支持嵌套虚拟化，容器需由宿主机提供设备访问权限。参见 [Android 模拟器加速说明](https://developer.android.com/studio/run/emulator-acceleration)。
- 如果服务器无法提供 KVM，可以按第 5 节下载 APK 到本地，在真机上验证。

### 4.3 服务器启动预览

```bash
cd "$HOME/workspace/android/hello-world"
python3 preview/device.py
```

保持这个终端运行。首次启动时，服务自动创建名为 `hello_world_api36` 的 Pixel 6 虚拟设备，使用 `-no-window -no-audio -gpu swiftshader` 启动模拟器。它会等 Android 开机，再构建、安装并启动 App。已有同名模拟器在线时会直接复用。

**选择预览引擎**时，先按 `Ctrl+C` 停止当前服务，再选择一条命令启动。不要同时用多个服务操作同一个模拟器。

| 命令 | 行为 |
| --- | --- |
| `python3 preview/device.py --engine auto` | 与省略参数相同。依据本机实测，当前默认优先 gRPC |
| `python3 preview/device.py --engine grpc` | 使用经过认证的模拟器 gRPC 画面和点击接口，浏览器接收 PNG |
| `python3 preview/device.py --engine scrcpy` | 通过 ADB 在目标模拟器运行 scrcpy-server，转发 H.264 视频并注入单指触摸。需要完成第 4.1 节的可选安装 |

scrcpy 使用模拟器的编码器，视频长边上限 1200 像素、最高 30 FPS、目标码率 2 Mbps，关闭音频和剪贴板同步。Python 直接转发编码数据。浏览器用 [WebCodecs](https://developer.mozilla.org/en-US/docs/Web/API/VideoDecoder) 解码，需使用支持 H.264 的浏览器，通过本机回环地址或 HTTPS 访问。控制事件按视频实际尺寸换算。浏览器里按住鼠标左键或用手指拖动即可滑动。

scrcpy 启动失败、首帧超时（5 秒）、视频流中断或浏览器无法解码时，服务切换到 gRPC。gRPC 也不可用时改用 ADB 截图和点击。PNG 模式仅支持点击。所有标签页共享一套采集任务，旧版页面或需要 PNG 的浏览器连接时会一起切到 PNG。关闭这些连接后会重新尝试 scrcpy。

另开一个**服务器终端**检查状态。服务已在运行时可以直接从这里开始。

```bash
adb devices
curl -fsS http://127.0.0.1:8766/api/status
```

`adb devices` 应列出状态为 `device` 的模拟器。等到 `ready` 为 `true`、`error` 为空且 `width` 和 `height` 大于 0 后，可以在服务器上保存当前画面。`engine` 是启动参数，`preferred` 是首选引擎，`transport` 是实际传输方式，`fallback_reason` 是回退原因。默认 Pixel 6 屏幕为 1080 × 2400，gRPC 传输 540 × 1200 的 PNG，本机 scrcpy 编码尺寸为 544 × 1200。

```bash
curl -fsS http://127.0.0.1:8766/api/frame -o /tmp/hello-world-frame.png
```

如果取图返回 `503 Screen not ready`，请检查上面的状态接口。模拟器开机或 App 重建完成后再取图。

### 4.4 本地电脑建立 SSH 隧道

在**本地电脑**另开终端执行以下命令。需要能通过 SSH 登录服务器，且服务器允许本地端口转发。

```bash
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8766:127.0.0.1:8766 dev@server.example.com
```

登录成功后这个终端通常没有输出，保持它打开。第一个 `127.0.0.1:8766` 是本地电脑的监听地址，第二个是服务器上的预览地址。使用托管开发环境时，也可以用平台的私有端口转发功能连接服务器的 `127.0.0.1:8766`，按平台给出的地址访问。

在**本地电脑的浏览器**打开 [http://127.0.0.1:8766/](http://127.0.0.1:8766/)。看到手机框后点击“点击我”，检查对话框中的次数。点击“确定”后再次点击按钮，计数应增加。

预览服务默认只监听服务器回环地址。只需转发 8766 端口。服务从运行中的虚拟设备读取本机 gRPC 端口和认证信息，浏览器不会接触模拟器凭据。通过开发平台代理访问时，代理需支持 WebSocket。

### 4.5 停止预览

在本地隧道终端按 `Ctrl+C` 可以断开转发。要停止服务，在运行 `device.py` 的服务器终端按 `Ctrl+C`。服务退出时会停止由它启动的模拟器，保留启动前已在运行的模拟器。

## 5. 下载 APK 和安装到手机

在**本地电脑**运行 `scp`，把调试 APK 下载到当前目录。远程路径相对于 SSH 登录账户的主目录，若使用了其他工作目录，请相应调整。

```bash
scp dev@server.example.com:workspace/android/hello-world/app/build/outputs/apk/debug/app-debug.apk .
```

手机通过 USB 连接本地电脑时，在手机上开启 USB 调试并允许该电脑调试。如果本地电脑已安装 [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools)，可在下载目录执行以下命令。

```bash
adb devices
adb install -r app-debug.apk
adb shell am start -n com.example.helloworld/.MainActivity
```

在连接手机的电脑上运行 ADB。若列出多台设备，给安装和启动命令加上 `-s 设备序列号`，例如 `adb -s 设备序列号 install -r app-debug.apk`。服务器上的 ADB 默认看不到插在本地电脑上的 USB 设备。

## 6. 日常开发与验证

在服务器上保持 `python3 preview/device.py` 运行，并在本地浏览器保留预览页。界面变化后，按下面的方式验证。

1. 在服务器上修改 `MainActivity.kt` 中的 Compose 界面、`strings.xml` 中的文案或 `ui/theme/` 下的主题。
2. 服务监视 `app/src/main/`、`app/build.gradle.kts` 和 `gradle/libs.versions.toml`。保存后它会重新构建、安装并启动 App，点击计数随重启清零。
3. 确认 `/api/status` 已就绪且没有错误，检查 `/api/frame` 画面，并在本地浏览器中验证对话框和计数。服务会推送变化后的画面，无需手动刷新。网络中断后，页面会自动重连并显示最新画面。

如果修改的是预览程序本身，改动 `preview/` 下的 Python 文件后重启服务，改动 `preview/device.html` 后刷新浏览器页面。从旧版升级后请刷新所有已打开的预览页面，以切换到新版协议。

在服务器的项目目录执行 `./gradlew testDebugUnitTest` 可运行 JVM 单元测试。现有 `app/src/test/` 和 `app/src/androidTest/` 中的测试主要覆盖模板代码，首页按钮和对话框仍需通过模拟器或真机验证。

### 预览接口

| 请求 | 用途 |
| --- | --- |
| `GET /` | 加载带手机框的 `preview/device.html` |
| `GET /api/status` | 查看构建、设备和截图状态 |
| `GET /api/frame` | 获取当前画面的 PNG。scrcpy 模式按需通过 ADB 取原始分辨率截图，不持续采集第二路画面 |
| `POST /api/tap` | 接收归一化点击坐标，例如 `{"x":0.5,"y":0.5}`，成功时返回 HTTP 204 |
| `WebSocket /api/video` | 接收 H.264 或回退后的 PNG。新版页面按下文的 `epoch` 确认数据包。scrcpy 模式发送如 `{"epoch":1,"action":"down","x":0.5,"y":0.5}` 的单指事件，支持 `down`、`move`、`up`、`cancel` |
| `WebSocket /api/stream` | 服务端推送 PNG 二进制帧和 JSON 状态。浏览器处理一帧后回复文本 `ack`，点击时发送与 `/api/tap` 相同的 JSON。每个连接最多有两帧等待确认，跟不上时跳过中间帧 |

视频开始时服务发送含 `codec`、`width`、`height` 的 JSON。视频包前 8 字节为大端整数，位 62 标识关键帧，低 62 位为微秒时间戳。其后是 Annex B 编码数据，关键帧包含 SPS 和 PPS。每个连接最多有 6 个视频包等待确认，积压时从新关键帧恢复。静止画面可能长时间没有新包。浏览器可发送 `reset` 请求关键帧，发送 `unsupported`、`timeout` 或 `decode` 请求回退。

状态和视频配置消息带有当前连接的画面序号 `epoch`。例如收到 `epoch` 为 1 的配置后，浏览器对这一批数据包回复 `ack:1`，发送操作时也带上相同序号。尚未收到序号时可回复 `ack`。重建、切换引擎和视频尺寸变化时，服务清空待发队列并更新序号，忽略带旧序号的确认和操作。横竖屏切换时，服务从 H.264 的 SPS 重新读取画面尺寸并取消之前的触摸。

浏览器检测到解码积压时先请求一次关键帧。如果还没显示新画面就再次积压，则切换到 PNG。等待画面的 5 秒期限不会因为重置解码器而延长。

### 预览性能和回归测试

本机 Ubuntu Server 上使用同一个 API 36 模拟器、同一份调试 APK 和无头 Chromium 158，经回环地址测试。每种引擎先预热，然后打开和关闭对话框 20 轮。两组均完成 40 次点击。实际远程访问还会受网络和本地浏览器影响。

| 指标 | gRPC | scrcpy |
| --- | ---: | ---: |
| 首次画面变化 P50 / P95 | 254 / 322 ms | 278 / 448 ms |
| 对话框背景变化 P50 / P95 | 386 / 468 ms | 596 / 991 ms |
| 交互阶段耗时 | 25.74 s | 34.89 s |
| 视频或 PNG 二进制传输量 | 17.15 MB | 3.45 MB |
| 交互期间平均接收帧率（含点击间隔） | 22.8 FPS | 23.7 FPS |
| Python / 模拟器平均 CPU 占用（单核为 100%） | 34% / 439% | 1% / 467% |
| 交互结束时 Python / 模拟器常驻内存 | 88 / 3407 MiB | 83 / 3409 MiB |

scrcpy 在这组测试中减少了约 80% 的传输量。首次响应中位数未达到降低 20% 的目标，P95 和对话框切换也更慢，因此 `auto` 保留 gRPC。脚本按浏览器点击到按钮区域像素变化、背景亮度越过阈值的时间统计，接收帧率包含重复帧。

**复测步骤**在 `hello-world/` 下执行。常规开发无需安装测试用的 Node.js 和浏览器。以下浏览器测试使用 Node.js 24、npm 和项目锁定的无头 Chromium，只在此项目的本地预览服务运行。

```bash
(cd preview && python3 -m unittest discover -s tests -v)
npm ci --prefix preview/tests --ignore-scripts
export PORT=8766
adb devices
export ANDROID_SERIAL=emulator-5554  # 换成实际的 hello_world_api36 模拟器
```

在另一终端按第 4.3 节启动服务，先用 `--engine grpc`，再停止并改用 `--engine scrcpy`。每次等服务就绪后，在测试终端运行对应的测试。测试会操作真实模拟器并改变计数，请关闭其他预览标签页，确保开始时显示首页。

```bash
# 启动 gRPC 后
node preview/tests/benchmark.mjs grpc

# 切换为 scrcpy 后
node preview/tests/benchmark.mjs scrcpy
node preview/tests/interaction.mjs
```

如需同时统计 CPU 和常驻内存，使用 `ps -eo pid,args` 确认进程号，在每次运行基准测试前设置环境变量 `PREVIEW_PID` 和 `EMULATOR_PID`，分别指向本次运行的 Python 服务和 QEMU。交互测试检查拖动、取消、断线释放和横竖屏点击，临时锁定模拟器方向后恢复原设置。测试还会模拟浏览器不支持解码、能力检测无响应、解码失败、超时以及短暂和持续积压。

## 7. 常见问题

| 现象 | 检查与处理 |
| --- | --- |
| 新开 SSH 终端后找不到 `android` 或 `adb` | 确认登录的是安装工具的账户，检查第 2.2 节的环境变量。运行 `source ~/.bashrc`，再用 `command -v android` 和 `command -v adb` 检查。 |
| Gradle 或预览脚本找不到 SDK | 核对 `android info sdk`、`ANDROID_HOME` 和 `local.properties` 中的 `sdk.dir`。脚本读取 `ANDROID_HOME`，未设置时使用 `$HOME/Android/Sdk`。 |
| 缺少 API 36、镜像或工具 | 用 `android sdk list` 核对第 2.3 和 4.1 节的包名，安装缺少的包并处理许可提示。 |
| 无窗口模拟器报告缺少 `.so` | 检查第 4.1 节的系统共享库是否装全，并查看 `/tmp/hello-world-emulator.log`。 |
| 画面响应慢，`transport` 为 `adb` | gRPC 暂不可用时服务会通过 ADB 截图和点击。检查第 4.1 节的依赖、SDK 路径和账户是否与模拟器一致。安装缺失的 Python 包后重启服务。 |
| 指定 scrcpy 后仍为 `grpc` | 查看 `fallback_reason`。缺少服务端时执行 `python3 preview/scrcpy.py` 后重启服务。关闭旧标签页，使用支持 H.264 的浏览器通过 SSH 隧道或 HTTPS 访问。浏览器回退后可刷新重试。 |
| 状态正常但浏览器一直显示正在重连 | 检查浏览器是否能连接 `/api/video`，以及反向代理能否转发 WebSocket。可用第 4.4 节的 SSH 隧道直接验证。 |
| 模拟器启动超时或构建失败 | 按第 4.2 节检查 KVM。运行 `adb devices`，查看 `/tmp/hello-world-emulator.log` 和 `/tmp/hello-world-device-build.log`。首次下载依赖耗时较长时，先手动运行 `./gradlew assembleDebug`，成功后重启预览服务。 |
| 本地浏览器无法访问 | 先在服务器执行第 4.3 节的状态检查，再在本地终端执行同一条 `curl` 命令。如果只有本地失败，检查隧道是否仍连接以及 SSH 是否允许转发。 |
| 本地 8766 端口被占用 | 将 `-L` 的参数改为 `127.0.0.1:18766:127.0.0.1:8766`，在本地打开 `http://127.0.0.1:18766/`。 |
| 服务器 8766 端口被占用 | 先检查是否已有预览服务。若被其他程序占用，用 `python3 preview/device.py --port 8767` 启动，并把服务器检查命令的端口和 SSH 转发的目标端口改为 8767。 |
| 华为手机提示“出境易暂不支持此应用” | 需在目标手机上单独核对容器的安装限制。服务器构建和模拟器验证只能确认 APK 在当前测试环境中的表现。 |
