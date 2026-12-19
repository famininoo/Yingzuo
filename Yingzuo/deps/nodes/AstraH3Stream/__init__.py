"""Astra Video Starter's bounded local AV exporter.

Uses the public ComfyUI MiniMax H3 decode(output_buffer=...) contract.
Original wrapper; uses the installed VAE unchanged and no remote service.
"""
import contextlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import wave

import torch
from torch.nn.functional import pixel_shuffle
import folder_paths
import comfy.model_management as mm

HIDE = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class SerialFrames:
    """Minimal write-only target for H3's finalized contiguous frame spans."""

    def __init__(self, shape, writer, crop):
        self.shape = tuple(map(int, shape))
        self.pos = 0
        self.pending = None
        self.writer = writer
        self.crop = crop
        if len(self.shape) != 5 or self.shape[0] != 1 or self.shape[1] not in (3, 12):
            raise ValueError("Expected one stream with native RGB or RGB-phase H3 projection")

    def __getitem__(self, index):
        if not isinstance(index, tuple):
            index = (index,)
        i = index + (slice(None),) * (5 - len(index))
        if len(i) != 5 or i[0] not in (slice(None), slice(0, 1)) or any(i[k] != slice(None) for k in (1, 3, 4)):
            raise RuntimeError("Unexpected BCTHW slicing; use pinned ComfyUI")
        if not isinstance(i[2], slice):
            raise RuntimeError("H3 decoder did not emit a contiguous span")
        start, stop, step = i[2].indices(self.shape[2])
        if start != self.pos or step != 1 or stop <= start or self.pending is not None:
            raise RuntimeError("Out-of-order H3 decoder output")
        self.pending = stop
        return self

    def copy_(self, x):
        stop = self.pending if self.pending is not None else self.shape[2]
        if tuple(x.shape) != (*self.shape[:2], stop - self.pos, *self.shape[3:]):
            raise RuntimeError(f"Unexpected H3 pixels shape {tuple(x.shape)}")
        for j in range(x.shape[2]):
            mm.throw_exception_if_processing_interrupted()
            rgb = x[:, :, j]
            if self.shape[1] == 12:
                rgb = pixel_shuffle(rgb, 2)
            native_h = rgb.shape[-2]
            offset = (native_h - self.crop) // 2
            rgb = rgb[0, :, offset:offset + self.crop]
            frame = ((rgb.clamp(0, 1) * 255).round().to(torch.uint8)
                     .permute(1, 2, 0).contiguous().cpu().numpy())
            self.writer.write(frame.tobytes())
        self.pos = stop
        self.pending = None
        return self


def audio_to_wave(path, audio):
    rate = int(audio["sample_rate"])
    s = audio["waveform"].detach().float().cpu()
    if s.ndim != 3 or s.shape[0] != 1 or s.shape[1] not in (1, 2) or s.shape[2] < 64 or rate not in (16000, 24000, 32000, 44100, 48000):
        raise ValueError("Unsupported H3 audio shape or samplerate")
    if not torch.isfinite(s).all():
        raise ValueError("Non-finite audio")
    pcm = (s[0].clamp(-1, 1.) * 32767).round().transpose(0, 1).contiguous().short().numpy()
    with wave.open(str(path), "wb") as w:
        w.setparams((int(s.shape[1]), 2, rate, 0, "NONE", "not compressed"))
        w.writeframes(pcm.astype("<i2", copy=False).tobytes())
    return {"native_sample_rate": rate, "native_audio_seconds": s.shape[2] / rate}


class AstraH3Stream:
    OUTPUT_NODE = True
    RETURN_TYPES = ()
    CATEGORY = "Astra Starter/Output"
    FUNCTION = "save"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "samples": ("LATENT",),
            "vae": ("VAE",),
            "audio": ("AUDIO",),
            "filename_prefix": ("STRING", {"default": "astra_starter/shot"}),
            "frames": ("INT", {"default": 124, "min": 5, "max": 192}),
            "crop_h": ("INT", {"default": 0, "min": 0, "max": 2160}),
        }}

    def save(self, samples, vae, audio, filename_prefix, frames, crop_h):
        exe = os.environ.get("ASTRA_FFMPEG", "") or shutil.which("ffmpeg")
        if not exe:
            raise RuntimeError("FFmpeg unavailable; start ComfyUI through Start.cmd run")
        z = samples["samples"]
        if z.ndim != 5 or z.shape[0] != 1 or z.shape[1] != 24:
            raise ValueError("Select the VIDEO output of LTXVSeparateAVLatent")
        vae.throw_exception_if_invalid()
        inner = vae.first_stage_model
        expected = tuple(map(int, inner.decode_output_shape(z.shape)))
        if expected[2] != frames:
            raise RuntimeError(f"Frame contract mismatch, got {expected[2]} vs {frames}")
        factor = 2 if expected[1] == 12 else 1
        height, width = expected[-2] * factor, expected[-1] * factor
        crop = int(crop_h or height)
        if crop % 2 or not 0 < crop <= height or width % 2 or width > 3840 or height > 2176:
            raise ValueError("Clip exceeds the package's bounded resolution")
        root = Path(folder_paths.get_output_directory()).resolve()
        folder, basename, counter, sub, _ = folder_paths.get_save_image_path(
            filename_prefix, str(root), width, crop)
        folder = Path(folder).resolve()
        if not folder.is_relative_to(root):
            raise ValueError("Output has to stay inside the isolated output root")
        basename = f"{basename}_{counter:05d}"
        final = folder / (basename + ".mp4")
        wav = final.with_suffix(".wav")
        receipt = final.with_suffix(".json")
        if any(p.exists() for p in (final, wav, receipt)):
            raise FileExistsError(basename)

        # Standard frame RGB is sRGB; perform a named transfer + matrix plus legal range.
        vf = ("format=gbrp,zscale=matrixin=gbr:primariesin=709:transferin=iec61966-2-1:"
              "rangein=full:matrix=709:primaries=709:transfer=709:range=limited,format=yuv420p")
        with tempfile.TemporaryDirectory(prefix=".astra-write-", dir=folder) as tmp:
            p = Path(tmp)
            tr = audio_to_wave(p / "source.wav", audio)
            ff = [
                str(exe), "-hide_banner", "-loglevel", "error", "-nostdin",
                "-filter_threads", "2", "-filter_complex_threads", "2",
                "-f", "rawvideo", "-pixel_format", "rgb24", "-video_size", f"{width}x{crop}",
                "-framerate", "24", "-i", "pipe:0", "-i", str(p / "source.wav"),
                "-map", "0:v", "-map", "1:a", "-vf", vf, "-af",
                f"aresample=48000,apad,atrim=end_sample={frames*2000},asetpts=PTS-STARTPTS",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-threads", "4",
                "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                "-color_range", "tv", "-c:a", "aac", "-b:a", "256k",
                "-video_track_timescale", "24000", "-movflags", "+faststart", str(p / "video.mp4"),
            ]
            with (p / "encode.log").open("wb") as err:
                with torch.inference_mode(), mm.cuda_device_context(vae.device):
                    mm.load_models_gpu(
                        [vae.patcher], memory_required=vae.memory_used_decode(
                            (1, z.shape[1], min(int(z.shape[2]), 7), *z.shape[3:]), vae.vae_dtype),
                        force_full_load=vae.disable_offload)
                    proc = subprocess.Popen(ff, stdin=subprocess.PIPE, stderr=err, creationflags=HIDE)
                    try:
                        sink = SerialFrames(expected, proc.stdin, crop)
                        inner.decode(z.to(device=vae.device, dtype=vae.vae_dtype), output_buffer=sink)
                        if sink.pos != frames:
                            raise RuntimeError(f"Incomplete decode {sink.pos}/{frames}")
                        proc.stdin.close()
                        if proc.wait(timeout=180):
                            raise RuntimeError((p / "encode.log").read_text("utf8", errors="replace")[-2000:])
                    except BaseException:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait()
                        with contextlib.suppress(Exception):
                            proc.stdin.close()
                        raise
            report = {"frames": frames, "fps": 24, "width": width, "height": crop,
                      "decode_factor": factor, **tr, "encoder": "H.264 / yuv420p / tagged Rec.709"}
            (p / "report.json").write_text(json.dumps(report, indent=2), "utf8")
            # The video is the publication marker; write it last.
            (p / "report.json").rename(receipt)
            (p / "source.wav").rename(wav)
            (p / "video.mp4").rename(final)
        return {"ui": {"videos": [{"filename": final.name, "subfolder": sub, "type": "output"}]}}


class AstraConditionFirst:
    """The condition/guide must exist before T8 applies its diffusion-model reserve."""
    RETURN_TYPES = ("H3_T8_VRAM_POLICY",)
    FUNCTION = "pass_through"
    CATEGORY = "Astra Starter/Ordering"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"ready": ("CONDITIONING",), "policy": ("H3_T8_VRAM_POLICY",)}}

    def pass_through(self, ready, policy):
        if not ready:
            raise ValueError("Missing H3 text/guide conditioning")
        return (policy,)


NODE_CLASS_MAPPINGS = {"AstraH3Stream": AstraH3Stream, "AstraConditionFirst": AstraConditionFirst}
NODE_DISPLAY_NAME_MAPPINGS = {"AstraH3Stream": "Astra H3 Video + Voice (bounded decode)",
                              "AstraConditionFirst": "Astra H3 Prepare Condition Before Model"}
