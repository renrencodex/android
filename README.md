# Android Hello World

本项目在 **Ubuntu Server 26.04 LTS（x86_64，无桌面环境）** 上开发。服务器负责构建 APK、运行无窗口模拟器和提供预览服务。你可以在自己的电脑上通过浏览器操作 App。

首次部署请按 [开发文档](hello-world/README.md) 安装命令行工具和 SDK。只构建 APK 时无需 KVM 或模拟器。另见 [应用源码](hello-world/) 和 [开发约定](AGENTS.md)。

## 快速预览

**在服务器终端**进入项目目录并启动服务。旧版用户先按[开发文档第 4.1 节](hello-world/README.md#41-服务器安装预览依赖)安装预览依赖，重启服务后刷新一次浏览器。新版服务已在运行时，直接进行下一步。

```bash
cd "$HOME/workspace/android/hello-world"
python3 preview/device.py
```

**在本地电脑**另开一个终端，把 `dev@server.example.com` 换成自己的 SSH 用户名和服务器地址。执行后保持连接。

```bash
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8766:127.0.0.1:8766 dev@server.example.com
```

在**本地电脑的浏览器**打开 [http://127.0.0.1:8766/](http://127.0.0.1:8766/)，点击“点击我”即可看到计数对话框。修改服务器上的界面代码后，服务会自动构建、安装并刷新画面。

默认使用 gRPC。需要长按、滑动、拖拽或希望节省带宽时，先停止当前服务，在同一目录执行 `python3 preview/scrcpy.py`，再执行 `python3 preview/device.py --engine scrcpy`。在浏览器刷新所有预览标签页。详见[引擎选择与回退](hello-world/README.md#43-服务器启动预览)和[实测结果](hello-world/README.md#6-日常开发与验证)。

如果开发平台提供私有端口转发，也可以直接转发服务器的 `127.0.0.1:8766`，用本地浏览器打开平台生成的地址。
