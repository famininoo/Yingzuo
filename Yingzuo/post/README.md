# 映作 · 后期台

便携版建议通过映作根目录的 Start.cmd 进入。直接双击 post 内的「启动后期.cmd」会开启独立后期台，使用不同的项目目录。只监听本机，素材和导出都留在本机。第一次启动会建立《晨铃》练习工程，后续启动保留你的修改。

~~~powershell
python -B -X utf8 -m post serve --root post-projects --port 18868 --open
~~~

需要 Python 3.10 以上的标准库和 FFmpeg、FFprobe。使用包含 libx264、AAC、ass、alimiter 的完整构建。可将两个工具放进 PATH，或分别指定环境变量 YINGZUO_FFMPEG、YINGZUO_FFPROBE 为可执行文件的完整路径。字幕使用系统字体 Microsoft YaHei，请先检查中文字形。没有模型也能使用。端口已占用时先检查已开的后期台，独立运行可用 --port 指定空闲端口。

## 先从《晨铃》开始

打开 [后期台](http://127.0.0.1:18868/?project=morning-bell)。改一句字幕，点击「合成预览」看 540p 效果，再点击「导出 1080p」。导出前会先保存。交付区可以下载成片、干净版和工程包。剪辑中的播放器会标明当前是原片还是哪一版合成，原片不直接显示字幕和画面效果。合成后再点击时间线定位。未保存时离开页面会提示。

- 剪辑按 24 帧/秒计算，源帧从 0 开始，范围包含入点、排除出点。24 到 48 得到 24 帧。「再用一次」可对同一原片分别裁切。2 倍和 3 倍速从入点开始每隔 2 或 3 帧取 1 帧，末段向上取整。加黑场默认放片头，可前移、后移。重新取景时铺满画面再按百分比定位，曝光控件调整亮度。导出干净画面会一并关闭字幕、取景、曝光。
- 保留原声时用 atempo 随画面变速，尽量保持音调，末尾按目标时长截断或补静音。可取消勾选并换用独立混音。对白 DX、环境 AMB、拟音 FX、音乐 MX 各支持一份音频、入点、成片起点、增益和淡入淡出。静音优先于独听，独听会抑制原片声。混音统一 48 kHz 双声道，加延迟补偿限幅。字幕与四轨固定在成片帧号，调整画面顺序后请复核。字幕重叠或超出成片长度时，先修改对应起止帧。
- 仅支持恒定 24 fps 的 MP4、MOV、MKV、WebM。建议短片使用 H.264 MP4，浏览器不能直接播放的格式先合成预览。外部音频可用 WAV、FLAC、MP3、M4A、AAC、OGG。网页单次导入不超过 4 GB。独立音轨导入或换片前会保存已有修改。撤销限当前编辑会话，切换工程或导入新媒体后重建历史。当前设计用于短场景，长片或大量片段可能超过系统命令行长度。
- 后期工程单独保存为 edit.json 和 media 文件夹。每次导出建立新文件，不覆盖旧版。打包只收集时间线使用的源文件、镜头卡和编辑设置，原片会整份带走，分享前检查授权和隐私。将 ZIP 解压为 post-projects 下一个新文件夹，确保 edit.json 直接位于该文件夹中，刷新页面切换工程。文件缺失或内容变化时点击「重新连接」，选择与导入时 SHA-256 相同的原件。请只打开可信工程。

## 接入与验证

以下命令均从 post 的上级目录运行。命令中的路径和工程名是示例。

~~~powershell
python -B -m post demo --root post-projects
python -B -m post import --root post-projects --manifest manifest.json
python -B -m post check post-projects/morning-bell
python -B -m post render post-projects/morning-bell review.mp4
python -B -m post render post-projects/morning-bell plain.mp4 --clean
python -B -m post render post-projects/morning-bell mix.wav --audio
python -B -m post pack post-projects/morning-bell project.zip
python -B -m post relink post-projects/morning-bell <素材哈希> <原件路径>
python -B -m unittest post.test_post -v
~~~

manifest.json 以 UTF-8 编码，素材路径相对于执行命令的目录，或传入绝对路径。镜头卡 card 由上游按需筛选，仅传递需要携带的资料，请勿写入绝对路径、密钥或个人资料。示例文件可单独练习导入。

~~~json
{
  "folder": "take-001",
  "title": "山顶清晨",
  "shots": [
    {"id":"shot-1","name":"钟声","path":"post/example/bell.mp4","start":0,"end":164,"card":{"kind":"procedural"}}
  ],
  "captions": [{"start":21,"end":65,"text":"山顶气象站","position":"bottom"}]
}
~~~

也可调用 post.create_project(folder, title, shots, captions=None, tracks=None)。folder 必须是新目录，shots 中省略 start 和 end 会使用整段。无 path 的片段产生黑场，speed 支持 1、2、3，original 控制原声。tracks 是按 DX、AMB、FX、MX 命名的对象，每条包含 path，可附 gain、fadeIn、fadeOut、offset、at、solo、mute。工程创建后打开 /?project=take-001。输出统一 H.264、AAC、24 fps、1920 × 1080，--preview 可用 960 × 540。

example/bell.mp4 为《晨铃》公开代码示例去除原字幕轨的版本，画音流直接复制。原例已经混合声音，分轨可以另行导入。示例许可原文见 example/LICENSE.txt。工作台里的 H3 试拍卡见 [第一阵风](../workbench/web/pilot.json)。这张卡用于工作台拍摄。外部软件、系统字体和模型请按各自许可获取。停止时在服务终端按 Ctrl+C。删除应用前先保留工程目录与所需导出文件。
