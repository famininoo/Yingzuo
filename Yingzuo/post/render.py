"""CPU-only renderer. One source decoder at a time, one continuous H.264 encode."""
from pathlib import Path
import subprocess
import tempfile
import wave

from .model import (SAMPLES, FPS, ROLES, SAFE_INPUT, asset_path, duration, executable,
                    frames, load, probe, problems, require, run, validate)


def ffmpeg():
    return [executable("ffmpeg"), "-hide_banner", "-v", "error", "-nostdin", "-xerror",
            "-filter_threads", "2", "-filter_complex_threads", "2"]


def source(folder, doc, key):
    return ["-threads", "3", *SAFE_INPUT, "-i", str(asset_path(folder, key, doc["media"][key]))]


def health(doc, folder):
    validate(doc)
    faults = problems(folder, doc)
    require(not faults, "；".join(faults.values()))


def mix(folder, doc, out):
    """48 kHz stereo. Place all sources by sample index, then limit with latency compensation."""
    total = frames(doc) * SAMPLES
    args = ffmpeg()
    filters = [f"anullsrc=r=48000:cl=stereo,atrim=end_sample={total}[base]"]
    streams = []
    inputs = []

    def add(key, name, offset, length, at, speed=1, gain=0, fade_in=0, fade_out=0, end=None):
        if length <= 0:
            return
        ix = len(streams)
        inputs.append(name)
        args.extend(source(folder, doc, key))
        stop = end if end is not None else offset + length * speed
        chain = [f"[{ix}:a:0]aresample=48000", "aformat=sample_fmts=fltp:channel_layouts=stereo",
                 f"atrim=start_sample={offset}:end_sample={stop}", "asetpts=PTS-STARTPTS"]
        if speed >= 2:
            chain += ["atempo=2"]
            if speed == 3:
                chain += ["atempo=1.5"]
        chain += [f"apad=whole_len={length}", f"atrim=end_sample={length}", f"volume={float(gain)}dB"]
        if fade_in:
            chain += [f"afade=t=in:ss=0:ns={min(fade_in, length)}"]
        if fade_out:
            n = min(fade_out, length)
            chain += [f"afade=t=out:ss={length-n}:ns={n}"]
        chain += [f"adelay={at}S:all=1[s{ix}]"]
        filters.append(",".join(chain))
        streams.append(f"[s{ix}]")

    solo = any(t["solo"] and t["asset"] for t in doc["tracks"].values())
    if not solo:
        at = 0
        for clip in doc["clips"]:
            size = duration(clip) * SAMPLES
            key = clip["asset"]
            if key and clip["original"] and doc["media"][key]["audio"]:
                add(key, clip["name"], clip["start"] * SAMPLES, size, at, clip["speed"],
                    end=clip["end"] * SAMPLES)
            at += size
    for role, track in doc["tracks"].items():
        key = track["asset"]
        if not key or track["mute"] or (solo and not track["solo"]):
            continue
        size = min(frames(doc) - track["at"], doc["media"][key]["frames"] - track["offset"])
        add(key, ROLES[role], track["offset"] * SAMPLES, size * SAMPLES, track["at"] * SAMPLES,
            gain=track["gain"], fade_in=track["fadeIn"] * SAMPLES, fade_out=track["fadeOut"] * SAMPLES)
    filters.append("[base]" + "".join(streams) +
                   f"amix=inputs={len(streams)+1}:duration=first:normalize=0,"
                   "alimiter=limit=0.79:attack=5:release=60:level=0:latency=1,"
                   f"apad=whole_len={total},atrim=end_sample={total}[mix]")
    args += ["-filter_complex", ";".join(filters), "-map", "[mix]", "-c:a", "pcm_s16le",
             "-ar", "48000", "-ac", "2", str(out)]
    run(args, "混音 " + " / ".join(inputs))
    with wave.open(str(out)) as wav:
        require(wav.getnframes() == total, "混音样本数异常")


ASS = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
ScaledBorderAndShadow: yes
WrapStyle: 2
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,Microsoft YaHei,65,&H00F8FBFC,&H00FFFFFF,&H10111111,&H80101010,0,0,0,0,100,100,0,0,1,2.5,1,2,90,90,72,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def subtitle_file(doc, path):
    def timecode(frame):
        # Floor, not round. The boundary must be visible on the requested frame.
        t = frame * 100 // FPS
        return f"{t // 360000}:{t // 6000 % 60:02}:{t // 100 % 60:02}.{t % 100:02}"

    contents = [ASS]
    for cue in doc["captions"]:
        lines = cue["text"].strip().translate(str.maketrans("\\{}", "＼｛｝")).splitlines()
        text = r"\N".join(lines)
        pos = r"{\an8}" if cue.get("position") == "top" else ""
        contents.append(f"Dialogue: 0,{timecode(cue['start'])},{timecode(cue['end'])},Main,,0,0,0,,{pos}{text}\n")
    path.write_text("".join(contents), encoding="utf-8")


def decode(folder, doc, clip, width, height, clean):
    target = f"{width}:{height}"
    count = duration(clip)
    args = ffmpeg()
    if not clip["asset"]:
        args += ["-f", "lavfi", "-i", f"color=black:s={width}x{height}:r=24"]
        vf = ["format=yuv420p"]
    else:
        args += source(folder, doc, clip["asset"])
        vf = [f"trim=start_frame={clip['start']}:end_frame={clip['end']}"]
        if clip["speed"] > 1:
            vf += [f"select='not(mod(n,{clip['speed']}))'"]
        vf += ["settb=1/24", "setpts=N"]
        if clip["reframe"] and not clean:
            z = clip["zoom"] / 100
            vw = 2 * round(width * z / 2)
            vh = 2 * round(height * z / 2)
            vf += [f"scale={vw}:{vh}:force_original_aspect_ratio=increase:force_divisible_by=2",
                   f"crop={target}:(iw-ow)*{clip['x'] / 100}:(ih-oh)*{clip['y'] / 100}"]
        else:
            vf += [f"scale={target}:force_original_aspect_ratio=decrease:force_divisible_by=2",
                   f"pad={target}:(ow-iw)/2:(oh-ih)/2"]
        if clip["light"] and not clean:
            vf.append(f"eq=brightness={clip['exposure'] / 100}")
        vf += ["setsar=1", "format=yuv420p"]
    return args + ["-map", "0:v:0", "-an", "-vf", ",".join(vf), "-frames:v", str(count),
                   "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads", "2", "-f", "rawvideo", "pipe:1"]


def encode(folder, doc, work, height, clean):
    width = height * 16 // 9
    args = ffmpeg() + ["-f", "rawvideo", "-pixel_format", "yuv420p", "-video_size", f"{width}x{height}",
                       "-framerate", "24", "-i", "pipe:0", "-i", "mix.wav", "-map", "0:v:0", "-map", "1:a:0"]
    if not clean and doc["subtitles"] and doc["captions"]:
        subtitle_file(doc, work / "titles.ass")
        args += ["-vf", "ass=titles.ass"]
    args += ["-c:v", "libx264", "-threads", "5", "-preset", "veryfast", "-crf", "18",
             "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "film.mp4"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with open(work / "encode.log", "wb") as log:
        with subprocess.Popen(args, cwd=work, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                              stderr=log, creationflags=flags) as encoder:
            try:
                for index, clip in enumerate(doc["clips"], 1):
                    decoder = decode(folder, doc, clip, width, height, clean)
                    size = 0
                    with tempfile.TemporaryFile(dir=work) as errors, subprocess.Popen(
                            decoder, stdout=subprocess.PIPE, stderr=errors, creationflags=flags) as reader:
                        try:
                            for chunk in iter(lambda: reader.stdout.read(1024 * 1024), b""):
                                encoder.stdin.write(chunk)
                                size += len(chunk)
                        except BaseException:
                            if reader.poll() is None:
                                reader.kill()
                            raise
                        code = reader.wait()
                        errors.seek(0)
                        reason = errors.read().decode("utf-8", "replace")[-450:]
                        require(code == 0 and size == duration(clip) * width * height * 3 // 2,
                                f"第 {index} 段「{clip['name']}」解码失败或帧数不符。{reason}")
            except BrokenPipeError:
                pass
            finally:
                try:
                    encoder.stdin.close()
                except BrokenPipeError:
                    pass
    require(encoder.returncode == 0, "视频编码失败。" +
            (work / "encode.log").read_text(encoding="utf-8", errors="replace")[-700:])


def render(folder, target, *, height=1080, clean=False, audio=False, doc=None):
    folder, target = Path(folder).resolve(), Path(target).resolve()
    doc = doc or load(folder)
    health(doc, folder)
    require(height in (540, 1080), "仅支持 540p 和 1080p")
    require(target.suffix.lower() == (".wav" if audio else ".mp4"), "请检查输出文件扩展名")
    require(not target.exists(), "该文件已存在，请换个文件名")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        work = Path(tmp)
        mix(folder, doc, work / "mix.wav")
        if audio:
            (work / "mix.wav").rename(target)
        else:
            encode(folder, doc, work, height, clean)
            output = work / "film.mp4"
            streams = probe(output)["streams"]
            v, a = streams[0], streams[1]
            require(int(v["nb_frames"]) == frames(doc) and v["avg_frame_rate"] == "24/1"
                    and v["height"] == height and v["width"] == height * 16 // 9, "导出视频的帧数或尺寸异常")
            require(a["sample_rate"] == "48000" and abs(float(a["duration"]) - frames(doc) / FPS) < 0.002,
                    "导出音频和视频时长不符")
            output.rename(target)
    return target
