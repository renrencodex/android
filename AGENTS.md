# Android 工作区

## 项目

- `hello-world/` 是 Android App，应用 ID 为 `com.example.helloworld`。
- 启动界面位于 `hello-world/app/src/main/kotlin/com/example/helloworld/MainActivity.kt`。
- 界面文案位于 `hello-world/app/src/main/res/values/strings.xml`。
- 完整的环境安装与开发说明见 `hello-world/README.md`。

## 工具链与构建

- 开发机是无桌面环境的 Ubuntu Server 26.04 LTS（x86_64）。在服务器终端使用 Android CLI、JDK 17 和项目自带的 Gradle Wrapper。本机 SDK 位于 `/root/Android/Sdk`，其他账户按 `$ANDROID_HOME` 定位。
- 在 `hello-world/` 目录执行 `./gradlew assembleDebug`。相对于本工作区，生成的 APK 位于 `hello-world/app/build/outputs/apk/debug/app-debug.apk`。
- 项目使用 `compileSdk = 36` 和 `targetSdk = 36`。当前 Android CLI 模板生成的配置使用 37，但它要求的 `platforms/android-37` 包在此环境中不可用。调整 SDK 版本前，先确认对应包可用，并实际构建验证。
- `hello-world/local.properties` 包含本机 SDK 的绝对路径，不应作为可移植的项目配置。

## 浏览器交互预览

- 在服务器的 `hello-world/` 目录执行 `python3 preview/device.py`。从本地电脑通过 SSH 或开发平台转发服务器的 `127.0.0.1:8766` 到本地同一端口，再用本地浏览器打开 `http://127.0.0.1:8766/`。具体命令见 [开发文档](hello-world/README.md)。
- 交互预览使用 KVM 和 SDK 包 `platform-tools`、`cmdline-tools/latest`、`emulator`、`system-images/android-36/default/x86_64`。预览依赖安装见开发文档第 4.1 节。服务在无窗口的 `hello_world_api36` 模拟器中运行真实 APK。
- 网页通过同端口的 `/api/video?image=webp` WebSocket 接收画面和发送操作。默认 `auto` 优先使用 gRPC，失败时回退到 ADB。图片首选 WebP，保留 `/api/stream` 和 `/api/frame` 的 PNG 兼容性。页面隐藏时断开连接，恢复可见时获取最新画面。
- `--quality` 有 `low`、`balanced`、`high` 三档，默认 `balanced` 的传输长边为 800 像素，所有档位最高 15 FPS。配置集中在 `preview/frames.py`。仅缩放传输画面，保持模拟器原生分辨率、布局密度和触摸坐标准确。图片合并时保留最后一帧，视频积压时从关键帧恢复。
- 验证长按、单指滑动和拖拽时，先执行 `python3 preview/scrcpy.py` 安装已校验的服务端，再用 `python3 preview/device.py --engine scrcpy` 启动。每台模拟器只运行一套持续采集任务。旧版 `/api/stream` 连接或视频解码失败会触发共享回退。排查带宽或延迟时查看 `/api/status` 的 `transport`、`codec`、`quality`、`max_fps`、`video_bit_rate` 和 `fallback_reason`。
- 调整预览传输或交互逻辑后按[开发文档第 6 节](hello-world/README.md#6-日常开发与验证)复测。更改默认引擎前，要求首次画面响应中位数至少降低 20%，高延迟点击和对话框切换无退化，且通过重连、回退及交互测试。
- 修改 App 界面时保持预览服务运行。源代码变化会触发重新构建和安装。完成前须确认 `/api/status` 返回 `ready: true` 且没有错误，查看 `/api/frame`，并在模拟器中验证改动后的交互。
- 浏览器页面位于 `hello-world/preview/device.html`。它会刷新模拟器画面，并显示构建或设备错误。如果 App 离开前台，服务会重新打开它。
- 默认只让交互服务监听服务器回环地址。添加访问控制后才能将它暴露到网络。

## 设备兼容性

- APK 构建成功不代表它兼容 HarmonyOS NEXT 容器。用户的华为手机在打开此 APK 时显示过“出境易暂不支持此应用”。应先按出境易的安装限制处理，并核对具体设备和容器的结果，再决定是否修改 APK。
