"""Run from the directory containing post, using python -m post."""
import argparse
import json
from pathlib import Path
import sys

from . import collect, create_project, demo, frames, load, relink, render
from .model import child, problems


def main():
    parser = argparse.ArgumentParser(description="映作 · 后期台")
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("serve", "import", "demo"):
        p = sub.add_parser(name)
        p.add_argument("--root", type=Path, default=Path("post-projects"))
        if name == "serve":
            p.add_argument("--port", type=int, default=18868)
            p.add_argument("--open", action="store_true")
            p.add_argument("--no-demo", action="store_true")
        if name == "import":
            p.add_argument("--manifest", required=True, type=Path)
    for name in ("render", "check", "pack", "relink"):
        p = sub.add_parser(name)
        p.add_argument("project", type=Path)
        if name in ("render", "pack"):
            p.add_argument("output", type=Path)
        if name == "render":
            p.add_argument("--clean", action="store_true")
            p.add_argument("--audio", action="store_true")
            p.add_argument("--preview", action="store_true")
        if name == "relink":
            p.add_argument("key")
            p.add_argument("source", type=Path)
    args = parser.parse_args()
    action = args.action
    if action == "import":
        manifest = json.loads(args.manifest.read_text(encoding="utf-8-sig"))
        path = child(args.root, manifest["folder"])
        create_project(path, manifest["title"], manifest["shots"], manifest.get("captions"), manifest.get("tracks"))
        print(path)
    elif action == "demo":
        print(demo(args.root))
    elif action == "serve":
        from .server import serve
        if not args.no_demo:
            try:
                demo(args.root)
            except (ValueError, OSError) as exc:
                print("示例未安装。", exc, file=sys.stderr)
        serve(args.root, args.port, getattr(args, "open"))
    elif action == "pack":
        print(collect(args.project, args.output))
    elif action == "render":
        print(render(args.project, args.output, height=540 if args.preview else 1080, clean=args.clean, audio=args.audio))
    elif action == "relink":
        relink(args.project, load(args.project), args.key, args.source)
        print("已重新连接原件")
    elif action == "check":
        doc = load(args.project)
        issues = problems(args.project, doc)
        print(json.dumps(dict(frames=frames(doc), issues=issues), ensure_ascii=False))
        if issues:
            sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.exit(str(exc))
