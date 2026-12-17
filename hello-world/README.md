# Hello World Android 开发文档

本文说明如何在 **Linux x86_64（以 Ubuntu 26.04 为例）** 上安装开发环境、构建项目、运行模拟器，以及通过浏览器预览和操作 App。项目也可以用 Android Studio 打开；下文的命令行流程不依赖图形界面。

## 1. 项目概况

这是一个 Kotlin + Jetpack Compose 的单模块 Android App。启动后显示 “Hello, World!” 和“点击我”按钮；点击按钮会增加计数并弹出显示点击次数的对话框。

| 项目配置 | 当前值 | 配置位置 |
| --- | --- | --- |
| 应用 ID | `com.example.helloworld` | `app/build.gradle.kts` |
| 最低 Android 版本 | API 24 | `app/build.gradle.kts` |
| 编译和目标版本 | API 36 | `app/build.gradle.kts` |
| Java 工具链 | JDK 17 | `app/build.gradle.kts` |
| Gradle | 9.1.0，项目 Wrapper 自动下载 | `gradle/wrapper/gradle-wrapper.properties` |
| Android Gradle Plugin / Kotlin | 9.0.1 / 2.3.20 | `gradle/libs.versions.toml` |
| 浏览器交互预览 | `http://127.0.0.1:8766/` | `preview/device.py` |

这些版本是当前项目的配置，不需要安装全局 Gradle。项目使用的 Compose 和其他依赖版本以 `gradle/libs.versions.toml` 为准。

主要文件：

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
    └── device.html                                               # 带手机框的交互页面
```

`ui/main/` 和 `Navigation*.kt` 中还有模板生成的示例代码；当前启动路径是 `MainActivity` → `HelloWorldScreen()`。修改实际首页时应编辑 `MainActivity.kt`。

## 2. 首次安装开发环境

### 2.1 主机条件与基础软件

本项目的交互预览使用 Android 36 的 x86_64 模拟器。主机需要 x86_64 架构、可用的 KVM，以及足够的内存和磁盘空间。本环境用约 8 GiB 内存运行；SDK、虚拟设备和 Gradle 缓存合计占用数 GiB，首次构建会比后续增量构建慢。[Android 官方的模拟器加速说明](https://developer.android.com/studio/run/emulator-acceleration)介绍了虚拟化要求。

在 Ubuntu 上安装 JDK、Python、下载工具及这台无桌面主机实际需要的模拟器共享库：

```bash
sudo apt-get update
sudo apt-get install -y openjdk-17-jdk-headless python3 curl unzip \
  libx11-xcb1 libpulse0 libdrm2 libxi6 libxkbfile1
java -version
javac -version
python3 --version
```

如果当前账户已经是 `root`，执行上面的 `apt-get` 命令时去掉 `sudo`。安装完成后，`java` 和 `javac` 应显示版本 17。

如果机器同时安装了多个 JDK，可显式选择 Ubuntu 的 JDK 17：

```bash
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
export PATH="$JAVA_HOME/bin:$PATH"
```

检查硬件加速设备：

```bash
ls -l /dev/kvm
test -r /dev/kvm && test -w /dev/kvm && echo 'KVM 可用'
```

普通 Linux 用户如果无权访问 `/dev/kvm`，可加入 `kvm` 组并重新登录：

```bash
sudo usermod -aG kvm "$USER"
```

在虚拟机或容器中，还需要宿主机提供嵌套虚拟化或透传 `/dev/kvm`；仅安装软件包不能代替硬件支持。

### 2.2 安装 Android CLI

本项目使用 [Android CLI](https://developer.android.com/tools/agents/android-cli) 管理 SDK。Linux x86_64 安装命令：

```bash
curl -fsSL https://dl.google.com/android/cli/latest/linux_x86_64/install.sh | bash
export PATH="$HOME/.local/bin:$PATH"
android --version
android init
```

将 `export PATH=...` 加入自己的 `~/.bashrc`，以便新终端也能找到 `android`。`android init` 用于初始化 Android CLI 的开发辅助资源；同一台机器通常只需运行一次。若 CLI 已安装，直接检查 `android --version` 和 `android info` 即可。

### 2.3 安装本项目需要的 Android SDK 包

下面的包名与项目的 API 36 配置、`preview/device.py` 中的模拟器镜像要求对应。Android CLI 的包管理用法见 [官方 SDK 工具文档](https://developer.android.com/tools/sdkmanager)。

```bash
android sdk install cmdline-tools/latest
android sdk install platform-tools
android sdk install build-tools/36.0.0
android sdk install platforms/android-36
android sdk install emulator
android sdk install system-images/android-36/default/x86_64
android info
android sdk list
```

安装时按提示接受 Android SDK 许可。如果构建提示许可未接受，可执行：

```bash
"$HOME/Android/Sdk/cmdline-tools/latest/bin/sdkmanager" --licenses
```

当前机器的 SDK 位于 `/root/Android/Sdk`；普通用户默认路径通常是 `$HOME/Android/Sdk`。如果 SDK 在其他位置，应设置 `ANDROID_HOME`，并让项目的 `local.properties` 指向同一目录：

```bash
export ANDROID_HOME="$HOME/Android/Sdk"
export PATH="$HOME/.local/bin:$ANDROID_HOME/platform-tools:$PATH"
cd hello-world
printf 'sdk.dir=%s\n' "$ANDROID_HOME" > local.properties
```

如果使用本项目提供的 ZIP，可先在 ZIP 所在目录执行 `unzip hello-world-android-studio.zip`，再 `cd hello-world`。上面代码中的 `cd hello-world` 指从源码包的上一级目录进入项目；若已经在项目目录，就不用重复执行。`local.properties` 是本机配置，已被 `.gitignore` 排除，不要把其他机器的绝对路径提交到项目中。可将两个 `export` 命令加入 `~/.bashrc`。

最后检查模拟器程序及 KVM：

```bash
"$ANDROID_HOME/emulator/emulator" -version
"$ANDROID_HOME/emulator/emulator" -accel-check
```

在当前机器上，`-accel-check` 输出 `KVM ... is installed and usable`。

### 2.4 可选：安装 Android Studio

如果在有图形桌面的 Linux 电脑上开发，可从 [Android Studio 官方安装页](https://developer.android.com/studio/install)下载 Linux 压缩包，按官方说明解压并运行 `android-studio/bin/studio`，在首次启动向导中选择本项目使用的 Android SDK。然后在 IDE 中打开 `hello-world/`，等待 Gradle 同步，选择 `app` 在设备或模拟器上运行。

当前无桌面服务器使用前述 CLI 流程即可。若要在同一台电脑上同时运行 Android Studio 和模拟器，请先核对官方安装页的图形界面、内存和磁盘要求。项目已移除 Compose `@Preview` 静态预览；IDE 中应运行 App 查看交互界面。

## 3. 构建 APK

从 `hello-world/` 项目目录执行：

```bash
./gradlew assembleDebug
```

构建成功后，调试 APK 在：

```text
app/build/outputs/apk/debug/app-debug.apk
```

首次构建会下载 Gradle 和 Maven 依赖，需要网络。`assembleDebug` 只证明 Android 工具链和代码能构建；实际交互仍要在模拟器或设备上验证。

## 4. 在浏览器中运行真实 App

从项目目录启动唯一的浏览器预览服务：

```bash
python3 preview/device.py
```

首次启动时，服务会创建名为 `hello_world_api36` 的 Pixel 6 虚拟设备，使用 Android 36 默认 x86_64 镜像；然后等待开机、执行 `assembleDebug`、安装 APK 并启动 App。浏览器访问：

```text
http://127.0.0.1:8766/
```

页面显示的是模拟器实时截图。点击手机画面时，网页把点击坐标发给服务，再由 ADB 点击模拟器，所以按钮和对话框是真实 App 的交互。启动期间页面会显示构建或开机状态；可用以下命令检查：

```bash
curl -fsS http://127.0.0.1:8766/api/status
adb devices
```

状态中 `ready: true`、`error` 为空，且 `width`、`height` 大于 0 时即可交互。浏览器会自动获取新画面，不用手动刷新。服务监视 `app/src/main/`、`app/build.gradle.kts` 和 `gradle/libs.versions.toml`；这些文件变化后，会重新构建、安装和启动 App，运行中的计数等页面状态会重置。修改 `preview/device.py` 后需要重启 Python 服务；修改 `preview/device.html` 后刷新浏览器页面即可。

服务默认只监听 `127.0.0.1`。如果在另一台机器的浏览器上访问，可通过 SSH 转发端口：

```bash
ssh -L 8766:127.0.0.1:8766 用户名@开发机地址
```

然后在本机浏览器打开 `http://127.0.0.1:8766/`。`/api/tap` 能控制模拟器，保持服务在回环地址上，通过可信的端口转发访问。终端按 `Ctrl+C` 停止预览服务；若模拟器由该服务启动，服务退出时也会停止它。

### 预览服务接口

| 路径 | 用途 |
| --- | --- |
| `GET /` | 手机框页面，即 `preview/device.html` |
| `GET /api/status` | 构建、设备和截图状态 |
| `GET /api/frame` | 当前模拟器画面的 PNG |
| `POST /api/tap` | 接收 `{"x":0.5,"y":0.5}` 形式的归一化点击坐标 |

遇到 `503 Screen not ready` 时先看 `/api/status`；启动或重建期间暂时没有截图是正常的。

## 5. 在 Android 设备上安装

连接支持 ADB 的 Android 设备并开启 USB 调试，或使用已启动的模拟器：

```bash
adb devices
./gradlew assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
adb shell am start -n com.example.helloworld/.MainActivity
```

如果连接了多台设备，在 `adb` 命令中加入 `-s 设备序列号`，例如 `adb -s emulator-5554 install -r ...`。构建得到的是调试 APK；它不代表已完成发布签名或目标手机的兼容性认证。

Android Studio 的安装与运行入口见第 2.4 节；在 IDE 和命令行之间切换时，保持 JDK 17 与 Android SDK 路径一致。

## 6. 日常开发与验证

1. 修改 `MainActivity.kt` 中的 Compose 界面和交互；文案改在 `strings.xml`，主题改在 `ui/theme/`。
2. 保持 `python3 preview/device.py` 运行，等待自动构建和安装。
3. 访问 `/api/status` 确认无错误，在浏览器手机框中点击按钮，确认对话框和计数符合预期。
4. 需要交付 APK 时再执行 `./gradlew assembleDebug`，使用最新的 `app-debug.apk`。

模板自带的单元测试和设备测试位于 `app/src/test/` 与 `app/src/androidTest/`，主要针对模板代码；它们目前不覆盖 `HelloWorldScreen()` 的按钮对话框。修改交互后仍需做上述模拟器检查。

## 7. 常见问题

| 现象 | 检查与处理 |
| --- | --- |
| `android: command not found` | 把 `$HOME/.local/bin` 加入 `PATH`，重新打开终端；运行 `command -v android`。 |
| 找不到 SDK 或 API 36 | 运行 `android info` 检查 SDK 路径；安装 `platforms/android-36` 和 `build-tools/36.0.0`；核对 `ANDROID_HOME` 与 `local.properties`。 |
| SDK 许可错误 | 执行上文的 `sdkmanager --licenses`，接受所需许可。 |
| 模拟器报告缺少 `.so` 库 | 安装第 2.1 节列出的系统包；当前无桌面 Ubuntu 环境曾缺少 `libpulse.so.0`、`libdrm.so.2`、`libXi.so.6` 和 `libxkbfile.so.1`。 |
| KVM 不可用或模拟器开机极慢 | 检查 `/dev/kvm`、`emulator -accel-check`、用户 `kvm` 组，以及宿主机虚拟化设置。 |
| 预览长时间停在构建或提示失败 | 查看 `GET /api/status`、`/tmp/hello-world-device-build.log` 和 `/tmp/hello-world-emulator.log`；确认 `adb devices` 能看到模拟器。 |
| 代码改了但画面没变 | 确认改动在服务监视的路径中，等待构建完成；若改的是 `preview/device.py`，重启服务。 |
| 端口 8766 已占用 | 停止先前的 `preview/device.py` 进程，或用 `python3 preview/device.py --port 其他端口`。 |
| 华为设备的出境易提示“暂不支持此应用” | 这是先前在目标容器上看到的限制；模拟器构建成功不能证明出境易支持安装。应在目标设备与容器中单独确认兼容要求。 |

项目没有静态图片预览服务；浏览器开发入口只有 `preview/device.py` 的 8766 端口。
