"""Generate ComfyUI API graphs without importing Comfy, torch or user files."""
from pathlib import Path
import json
import re

HERE = Path(__file__).resolve().parent.parent
MODES = {
    "draft": {"width": 640, "height": 384, "steps": 6, "vram": 12, "dims": (640, 384)},
    "film": {"width": 1920, "height": 1088, "steps": 9, "vram": 16, "dims": (1920, 1080)},
    "uhd": {"width": 1920, "height": 1088, "steps": 9, "vram": 16, "dims": (3840, 2160)},
}
LOCK = {x["id"]: x for x in json.loads((HERE / "model-lock.json").read_text("utf-8"))}


def weights(mode):
    return ("dit", "text", "video", "audio", "turbo") + (
        ("lift",) if mode == "film" else ("lift", "hyper") if mode == "uhd" else ())


def card(path):
    path = Path(path).resolve(strict=True)
    c = json.loads(path.read_text("utf-8-sig"))
    allowed = {"id", "seed", "frames", "images", "audio_refs", "first", "last", "prompt"}
    if set(c) - allowed:
        raise ValueError(f"未知镜头字段：{', '.join(sorted(set(c) - allowed))}")
    if not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_-]{0,37}", c.get("id", "")):
        raise ValueError("id 必须是 1–38 位英文、数字、_ 或 -")
    if type(c.get("seed")) is not int or not 0 <= c["seed"] < 2**53:
        raise ValueError("seed 必须是 0 到 2^53−1 的整数")
    if type(c.get("frames")) is not int or c["frames"] not in (73, 90, 107, 124, 141, 158, 175, 192):
        raise ValueError("frames 取 73/90/107/124/141/158/175/192，首试 124；24 fps")
    if not isinstance(c.get("prompt"), str) or not c["prompt"].strip() or len(c["prompt"]) > 18000:
        raise ValueError("prompt 需为非空字符串，不超过 18000 字符")
    root = path.parent
    def media(value, exts, max_mb):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("素材文件名不能为空")
        f = (root / value).resolve(strict=True)
        if Path(value).is_absolute() or not f.is_relative_to(root) or not f.is_file() or f.suffix.lower() not in exts:
            raise ValueError(f"只接受该镜头目录内的相对路径及 {exts}")
        if not 0 < f.stat().st_size < max_mb * 1024**2:
            raise ValueError(f"素材过大或空文件：{f.name}")
        return str(f)
    imgs = c.get("images", [])
    auds = c.get("audio_refs", [])
    if not isinstance(imgs, list) or len(imgs) > 3 or not isinstance(auds, list) or len(auds) > 2:
        raise ValueError("首试最多 3 张参考图和 2 个试听用参考声")
    for key, value, exts, max_mb in [
        ("images", imgs, (".jpg", ".jpeg", ".png", ".webp"), 20),
        ("audio_refs", auds, (".wav", ".flac", ".mp3", ".m4a"), 25),
        ("first", [c.get("first")] if c.get("first") else [], (".jpg", ".jpeg", ".png", ".webp"), 20),
        ("last", [c.get("last")] if c.get("last") else [], (".jpg", ".jpeg", ".png", ".webp"), 20),
    ]:
        values = [media(x, exts, max_mb) for x in value]
        c[key] = (values[0] if values else "") if key in ("first", "last") else values
    return c


def api_graph(c, mode, prefix, refs):
    p = MODES[mode]
    file = lambda k: LOCK[k]["filename"]
    g = {}
    def node(key, cls, **ins):
        if key in g:
            raise AssertionError(key)
        g[key] = {"class_type": cls, "inputs": ins}
    def out(k, i=0):
        return [k, i]

    node("policy", "MiniMaxH3VRAMPolicyT8Advanced",
         mode="fixed_total_reserved_exp", fixed_total_reserved_gib=4.0 if mode == "draft" else 6.0,
         external_margin_gib=1.0, maximum_reserved_gib=8.0, clean_before_load=True,
         require_dynamic_vram=True, minimum_current_headroom_mib=512,
         minimum_commit_headroom_gib=4.0, block_when_commit_below_gate=True,
         policy_epoch=int(c["seed"] % 2_147_000_000))
    node("h3", "MiniMaxH3HybridModelLoaderT8Advanced",
quality_base=file("dit"), mode="base_only", weight_dtype="default", vram_policy=out("gate"))
    node("attn", "MiniMaxLowVRAMAttention", model=out("h3"), head_chunks=8)
    node("ffn", "MiniMaxChunkFeedForward", model=out("attn"), chunks=4, seq_threshold=4096)
    node("lora", "MiniMaxH3TurboLoRA", model=out("ffn"), lora_name=file("turbo"), strength=1.0, low_vram=True)
    node("clock", "MiniMaxH3SigmaShift", model=out("lora"), shift_video=12.0, shift_audio=3.0)
    node("text", "CLIPLoader", clip_name=file("text"), type="minimax", device="default")
    node("vvae", "VAELoader", vae_name=file("video"))
    node("avae", "VAELoader", vae_name=file("audio"))
    cond_io = {}
    for i, value in enumerate(refs["images"]):
        key = f"image{i}"
        node(key, "LoadImage", image=value)
        cond_io[f"ref_images.ref_image_{i}"] = out(key)
    for i, value in enumerate(refs["audio_refs"]):
        key = f"voice{i}"
        node(key, "LoadAudio", audio=value)
        cond_io[f"ref_audios.ref_audio_{i}"] = out(key)
    node("cond", "MiniMaxH3ReferenceToVideo", clip=out("text"), vae=out("vvae"), audio_vae=out("avae"),
         width=p["width"], height=p["height"], length=c["frames"], ref_image_size="match",
         prompt=c["prompt"], **cond_io)
    positive = out("cond")
    av = out("cond", 1)
    for name, ix in (("first", 0), ("last", -1)):
        if refs[name]:
            node(name, "LoadImage", image=refs[name])
            node("anchor_" + name, "MiniMaxH3AddGuide",
                 positive=positive, latent=av, vae=out("vvae"), audio_vae=out("avae"),
                 image=out(name), frame_idx=ix)
            positive = out("anchor_" + name)
    node("gate", "AstraConditionFirst", ready=positive, policy=out("policy"))
    node("neg", "ConditioningZeroOut", conditioning=positive)
    node("euler", "KSamplerSelect", sampler_name="euler")
    node("schedule", "BasicScheduler", model=out("clock"), scheduler="beta", steps=p["steps"], denoise=1.0)
    opts = dict(model=out("clock"), positive=positive, negative=out("neg"),
                latent_image=av, sampler=out("euler"), sigmas=out("schedule"), cfg=1.0)
    if mode == "draft":
        node("sample", "SamplerCustom", **opts, add_noise=True, noise_seed=c["seed"])
    else:
        node("sample", "SelfLiftH3Sampler", **opts, vae=out("vvae"), seed=c["seed"], transition_step=6,
             lowres_scale=0.5, rho=0.0, w_min=0.5, w_max=1.0,
             upscaler_model=file("lift"), highres_tiling=False, upscaler_unload=True)
    node("trim_memory", "VRAM_Debug", any_input=out("sample"),
         empty_cache=True, gc_collect=True, unload_all_models=True)
    node("split", "LTXVSeparateAVLatent", av_latent=out("trim_memory"))
    node("speech", "VAEDecodeAudio", samples=out("split", 1), vae=out("avae"))
    decoder = out("vvae")
    if mode == "uhd":
        node("hyper", "MiniMaxH3HyperVAE2xLoaderEXPT8", vae_name=file("hyper"), absolute_path="")
        decoder = out("hyper")
    node("out", "AstraH3Stream", samples=out("split"), vae=decoder, audio=out("speech"),
         filename_prefix=prefix, frames=c["frames"], crop_h=p["dims"][1])
    return g


def validate_layout(graph, objects=None):
    """Static link/cycle check; optionally compare the live object's enums/sockets."""
    visited = set()
    visiting = set()
    failures = []
    def link(k):
        if k in visited:
            return
        if k in visiting:
            raise ValueError(f"循环节点：{k}")
        visiting.add(k)
        n = graph[k]
        info = (objects or {}).get(n["class_type"], {})
        if objects is not None and not info:
            failures.append(f"缺节点 {n['class_type']}")
        accepted = info.get("input", {})
        available = {**accepted.get("required", {}), **accepted.get("optional", {})}
        for i, value in n["inputs"].items():
            if info and i not in available:
                # Autogrow v3 sockets are checked against the exact node schema in server validation.
                if not ("." in i and i.split(".", 1)[0] in ("ref_images", "ref_audios")):
                    failures.append(f"{n['class_type']} 输入不存在：{i}")
            a = available.get(i)
            if isinstance(value, list):
                if len(value) != 2 or type(value[1]) is not int or value[0] not in graph or value[1] < 0:
                    raise ValueError(f"非法连线 {k}.{i} = {value!r}")
                link(value[0])
                if objects:
                    output = objects.get(graph[value[0]]["class_type"], {}).get("output")
                    if output is not None and value[1] >= len(output):
                        failures.append(f"输出槽不存在 {value}")
            if a and isinstance(a[0], list) and not isinstance(value, list) and value not in a[0]:
                failures.append(f"{n['class_type']}.{i} 不接受 {value!r}（模型路径/版本不符）")
        visiting.remove(k)
        visited.add(k)
    link("out")
    if visited != set(graph):
        raise ValueError("有孤立节点：" + str(sorted(set(graph) - visited)))
    return sorted(set(failures))
