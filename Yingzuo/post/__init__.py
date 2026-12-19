"""Local, offline post-production tools for Yingzuo."""
from pathlib import Path
from .model import create_project, load, save, frames, collect, relink
from .render import render


def demo(root):
    path = Path(root) / "morning-bell"
    if not path.exists():
        source = Path(__file__).resolve().parent / "example" / "bell.mp4"
        create_project(path, "晨铃 · 代码示例",
                       [{"name": "山顶气象站", "id": "bell", "path": source,
                         "card": {"type": "procedural", "description": "代码绘制，双轨已混合，非模型生成。"}}],
                       [{"start": 21, "end": 65, "text": "山顶气象站 · 清晨"},
                        {"start": 105, "end": 152, "text": "风来了。"}])
    return path
