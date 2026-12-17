# Android Hello World

本项目由[人人Codex平台](https://renrencodex.com)开发，采用 [Apache License 2.0](LICENSE)（`Apache-2.0`）。分发时请保留[项目署名](NOTICE)。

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

默认使用 gRPC 和 WebP，传输画面为 360 × 800，最高 15 FPS。隐藏预览标签页后暂停接收画面，回到前台自动恢复。带宽紧张时，停止当前服务后执行 `python3 preview/device.py --quality low`，将画面降为 288 × 640。模拟器分辨率和网页手机框大小保持不变。

需要长按、滑动、拖拽或 H.264 视频时，先停止当前服务，在同一目录执行 `python3 preview/scrcpy.py`，再执行 `python3 preview/device.py --engine scrcpy`。也可以加上 `--quality low`。详见[引擎与画质选择](hello-world/README.md#43-服务器启动预览)和[实测结果](hello-world/README.md#预览性能和回归测试)。

如果开发平台提供私有端口转发，也可以直接转发服务器的 `127.0.0.1:8766`，用本地浏览器打开平台生成的地址。

## 许可证与分发署名

分发源码、APK 或衍生作品时，请遵守 [Apache License 2.0 第 4 条](https://www.apache.org/licenses/LICENSE-2.0.html#redistribution)，向接收者提供[许可证副本](LICENSE)，并保留 [NOTICE](NOTICE) 中与所分发内容相关的署名。

> 本项目由[人人Codex平台](https://renrencodex.com)开发。

分发衍生作品时，可将署名放在随附的 `NOTICE` 文件、源码、文档或通常展示第三方声明的界面中。修改过的文件须显著标明已修改。分发衍生作品的源码时，还须保留适用的版权、专利、商标和署名声明。

本仓库构建的 APK 已在 `assets/` 中包含 `LICENSE` 和 `NOTICE`。第三方组件仍适用各自的许可证。
