# Windows 安装与自检

[返回首页](../README.md) · [准备模型](../Yingzuo/deps/README.md) · [素材和工程](workflow.md)

## 只剪已有视频

找到含 `Start.cmd`、`Setup.cmd` 和 `launch.py` 的 `Yingzuo` 文件夹。请完整解压到你能写入的目录，在这里打开 PowerShell。中文和空格都可以使用。

1. 使用标准 Windows x64 [Python](https://www.python.org/downloads/windows/)，在终端执行 `python --version`，确认版本为 3.10 或更新。工作台与模型引擎可以用不同的 Python 环境。
2. 准备完整的 [FFmpeg 和 ffprobe](https://ffmpeg.org/download.html)。可以新建 `bin`，把 `ffmpeg.exe` 和 `ffprobe.exe` 一起放进去。也可以让命令行直接找到它们。
3. 双击 `Setup.cmd`。它在当前文件夹创建虚拟环境并通过 pip 安装 [requirements.txt](../Yingzuo/requirements.txt)。首次安装依赖需要网络，剪辑《晨铃》无需连接生成服务。
4. 双击 `Start.cmd`。浏览器默认使用本机回环地址。仅在浏览器没有自动打开时，手动访问终端里打印的 [启动页](http://127.0.0.1:18665/)。
5. 点“进入离线体验”。第一次打开会创建《晨铃》后期工程。再次进入时会保留之前保存的修改。

## 用命令检查

~~~powershell
.\.venv\Scripts\python.exe -m pip check
.\Start.cmd --check
~~~

`--check` 检查后期和当前生成档位。没有安装模型或没有启动 ComfyUI 时，完整检查会返回非零状态。只想剪片时，检查 `basic.errors` 是否为空，再从正常启动页进入离线体验即可。

需要检查 FFmpeg 是否有匹配的功能时，以下命令假设两个程序放在 `bin` 下。已用 PATH 安装时省略 `.\bin\` 即可。

~~~powershell
.\bin\ffmpeg.exe -hide_banner -encoders | Select-String 'libx264|aac'
.\bin\ffmpeg.exe -hide_banner -filters | Select-String ' ass |zscale|alimiter'
.\bin\ffprobe.exe -version
~~~

## 接入本机引擎

按[模型和节点的安装步骤](../Yingzuo/deps/README.md)准备独立环境。启动页里的“引擎设置”可直接选择目录、引擎端口和预检档位。预检档位决定核对哪几件模型，具体尺寸可在创作时另选。

- 引擎目录应含 `main.py` 和 `folder_paths.py`。使用便携包时，也可选其上一层含 `ComfyUI` 子文件夹的目录。
- 端口应与引擎窗口实际显示的数字相同，通常是 8188。生成机和工作台需在同一台电脑上。
- 在启动引擎的终端配置 `ASTRA_FFMPEG` 或可用的 PATH。否则最后写视频时可能找不到 FFmpeg。
- 先保存作品并安全停止已开的工作区，再切换模式。通过检查后点“连接引擎并进入”。打开试拍卡只会准备输入。

## 排错与恢复

| 现象 | 先核对什么 |
| --- | --- |
| 启动脚本找不到 Python | 在新开的 PowerShell 中运行 `python --version`。检查 PATH 和当前使用的解释器，再运行 `Setup.cmd`。 |
| 找不到 FFmpeg 或 ffprobe | 核对安装目录内的 `bin` 和系统 PATH。放入配套的两个程序，需包含前述编码器和过滤器。 |
| 已有服务占用端口 | 保留已有程序。可以临时使用下方列出的其他端口启动独立副本。 |
| 生成依赖检查报错 | 打开“本机检查结果”，查看缺少的具体文件名和节点。目录存在但未加载时，检查引擎控制台的导入提示。 |
| 关闭启动器后原网页还可打开 | 先保存修改、等任务结束。若是强行关窗，原进程可能仍在。先核对运行窗口及归属，避免第二个实例同时写同一工程。 |
| 新位置打开工程缺少媒体 | 应把整个工程包解压，检查 `edit.json` 同级的 `media` 文件夹。重新连接需要相同内容的原件。 |

~~~powershell
.\Start.cmd --entry 19665 --studio 19666 --editor 19667
~~~

上面的端口只用于本次运行。默认端口依次为 18665、18666、18667。启动器只管理本次打开的工作台和后期台。已有进程和外部引擎由你单独管理。

## 备份与卸载

需要继续剪辑时，先“打包工程”并在另一处打开验证。备份 `workspace\studio` 和 `workspace\post-projects` 中需要的内容，并保留外部引擎生成目录里的原片。确认任务结束、备份可用后再移除程序目录和其中的虚拟环境。单独安装的 Python、FFmpeg、模型与引擎保持原样。
