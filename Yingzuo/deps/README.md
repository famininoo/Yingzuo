# 映作 · Windows 生成环境

先从映作启动器的离线入口播放和剪辑《晨铃》。这一步用普通 Python、Pillow、FFmpeg 和 ffprobe 即可。想生成自己的镜头时，再准备下面这套独立环境。

## 选一档

| 方案 | 输出与用途 | 所需模型编号 | 独立任务 |
| --- | --- | --- | --- |
| draft | 640 × 384，看构图和对白 | dit、text、video、audio、turbo | 单次小样，默认 6 步 |
| film | 1920 × 1080，建议先测这一档 | 前五件和 lift | 一次完成 6 + 3 步，1920 × 1088 解码后居中裁高 |
| uhd | 3840 × 2160，额外验证后使用 | 前六件和 hyper | 一次完成两阶段并使用 2 倍视频解码器 |

首轮以 Windows x64、Python 3.13、ComfyUI 0.45.3、单张 16 GB 显卡的环境为目标。测试机器为 RTX 5070 Ti。其他显卡、驱动、系统和显存配置尚未独立验证。通过静态检查表示文件和接口可识别，实际效果要打开生成片段审看。

三个档位均支持 24 帧每秒、3 至 8 秒、3 张图片参考、2 份角色声音参考和可选首末帧。输入秒数换算为 73、90、107、124、141、158、175 或 192 帧。例如 3.1 秒对应 73 帧，实际约 3.04 秒。选中独立小样可以复用种子、提示词和图片，再用正式方案重新采样。小样和正式结果可能不同。

## 安装契约

1. 为生成引擎单独解压一套 [ComfyUI Windows 便携环境](https://docs.comfy.org/installation/comfyui_portable_windows)。在新目录内核对 [0.45.3 的源码版本](https://github.com/Comfy-Org/ComfyUI/releases/tag/v0.45.3)，版本锁记录的 commit 为 `71096d1af6c9d1c34fc42094ec4ec59768104786`。如要调整版本，请仅在新目录中使用对应修订并配套安装其依赖，保留兼容的 GPU 运行库。
2. 在映作目录运行 `Setup.cmd` 准备工作台环境。以下命令从同一目录的 PowerShell 运行。例子假设独立引擎解压在 `runtime`。也可以将变量改为自己的引擎和 Python 路径。
3. 先看 [节点来源和版本](nodes-lock.json)。使用 Git for Windows 做安装计划。未加 `--fetch` 时不联网、不写节点目录。

```powershell
$studio = '.\.venv\Scripts\python.exe'
$engine = '.\runtime\ComfyUI'
$python = '.\runtime\python_embeded\python.exe'
& $studio -B -X utf8 -m deps.install_nodes --root $engine --profile film
```

确认要安装这些第三方项目并接受各自适用条款后，执行下方命令。它从清单列出的仓库获取固定修订，跳过同名目录，不更新已有节点，不下载模型。若网络或 Git 不允许直接获取固定 commit，也可以从清单中的各仓库分别克隆并检出对应 commit，目录名按 `folder` 放入 `custom_nodes`。

```powershell
& $studio -B -X utf8 -m deps.install_nodes --root $engine --profile film --fetch
& $python -s -m pip install -r "$engine\custom_nodes\ComfyUI-KJNodes\requirements.txt"
```

已手动安装各第三方插件时，只用下一行安装随附的输出节点。它也会验证本地文件，不覆盖已有不同版本。此操作无需互联网。

```powershell
& $studio -B -X utf8 -m deps --root $engine --install-output
```

| 需要的项目 | 用途 | 交付方式 |
| --- | --- | --- |
| minimax-h3-audio-T8 | 显存策略、模型加载，可选高清解码 | 用户获取源码 |
| ComfyUI-MiniMax-H3-Turbo | 加速权重加载和配套查表 | 用户获取源码，须包含 `h3_silu_temb_grid.safetensors` |
| ComfyUI-KJNodes | 分块、低显存注意力和阶段释放 | 用户获取源码，依赖装在引擎环境 |
| comfyui-SelfLift | film 与 uhd 的单任务分阶段采样 | 用户获取源码，仅用原版 `SelfLiftH3Sampler` |
| AstraH3Stream | 按帧写入有声视频，约束模型加载顺序 | 随附本地脚本，见 [启动包说明](Starter-LICENSE.txt) |

4. 阅读 [模型清单](model-lock.json)，按方案选择需要的编号，核对清单中的来源、名称、大小和使用条件后自行获取。所有 `local` 路径从引擎根目录计算。草稿的五件约 40.85 GB，正式六件约 41.54 GB，含 UHD 的七件约 46.79 GB，另需运行库、临时文件和输出空间。现有模型也可通过引擎自己的 `extra_model_paths.yaml` 连接。预检读取配置中的标准目录名，优先核对默认目录。
5. 进入映作启动页，点“引擎设置”，选择本机 ComfyUI 文件夹，填写实际引擎端口并选择预检档位。点“保存并检查”即可保存在本地。引擎尚未启动时会提示未连接，启动后再点“重新检查”。请使用与这个引擎实际内置输入输出目录一致的位置。自定义输入、输出目录重定向尚未验证。
6. 引擎环境需能找到带 zscale、libx264 和 AAC 的 FFmpeg。工作台还需要 ffprobe 和 ASS。可在打开引擎前设置 `ASTRA_FFMPEG`。下例使用本机已有的 FFmpeg。若已把程序放入映作的 `bin`，改用 `(Resolve-Path '.\bin\ffmpeg.exe').Path`。

```powershell
$env:ASTRA_FFMPEG = (Get-Command ffmpeg.exe).Source
& $python -s -B -X utf8 "$engine\main.py" --listen 127.0.0.1 --port 8188 --disable-auto-launch --offline --disable-assets
```

这里的 `--offline` 是 ComfyUI 的外部服务限制，本机生成接口仍可用。测试机器另有兼容的 SageAttention，使用了 `--use-sage-attention`。仅在引擎已经安装兼容实现时添加。首测使用独立的引擎实例，保持它的控制台打开。

## 先检查，再试拍

```powershell
& $studio -B -X utf8 -m deps --root $engine --profile film --offline
& $studio -B -X utf8 -m deps --root $engine --profile film --url http://127.0.0.1:8188
```

第一行只核对文件。第二行还读取本机 `/object_info` 核对节点和输入，按需添加 `--verify-hashes` 顺序读取全部所需模型。普通检查只核对权重名称及大小，另对输出脚本和 Turbo 配套文件做完整 SHA256 检查。两种检查均不提交生成。

双击 `Start.cmd`，连接引擎进入工作台，在“我的作品”打开 H3 试拍卡《第一阵风》。选独立小样或 1080p，先检查输入，再决定是否点击生成。点击生成才会使用本机显卡。用自己的参考图时，按画面中的人物顺序核对 Picture 与 Audio 的对应关系。

## 已知限制

- 同任务高清路径不依赖旧工作台的 RH 输出节点、Impact 排序器、Motion Context 插件、私有采样断点或作者修改的引擎代码。保留固定首末帧、局部重拍和候选对照。跨任务声画断点与完整 AV 续接未纳入这套安装路径。
- 清单记录了来源与检查时点。SelfLift 再分发授权未核实。可选 hyper 权重授权也需另核。包中不含这些依赖、模型和第三方运行时。清单不能替代各来源的最新许可和用户自行核对。
- 若预检提示 Turbo 查表缺失，请在独立安装中补齐原修订的插件，文件应为 5,510,600 字节。若节点目录存在而未载入，请看引擎控制台的导入错误，特别检查 KJNodes 的 Python 依赖和 T8 的完整目录。
- 预检无法知道另一个进程实际继承的环境变量。若输出阶段提示 FFmpeg 不可用，确认在启动引擎的同一个控制台内设置了 `ASTRA_FFMPEG`。
- 只在全部任务结束后关闭本地服务。工作台保存项目、参考和任务记录。生成视频还可能位于外部引擎的 output 目录。需要移动工程时，先送往后期并使用带素材的工程收集功能。

