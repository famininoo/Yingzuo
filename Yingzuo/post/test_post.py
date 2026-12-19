"""Run python -B -m unittest post.test_post -v from the distribution root."""
import copy
import tempfile
import unittest
from pathlib import Path
import zipfile

from . import create_project, demo, load, save, render, collect, relink
from .model import child, asset_path, digest, frames, probe, problems


class EditTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "剪辑 测试"
        self.folder = demo(self.root)
        self.doc = load(self.folder)
        self.key = self.doc["clips"][0]["asset"]
        self.movie = asset_path(self.folder, self.key, self.doc["media"][self.key])

    def test_independent_occurrences(self):
        p = self.root / "双段"
        d = create_project(p, "回切", [
            dict(name="黑场", end=25),
            dict(name="一", path=self.movie, start=3, end=81, speed=2),
            dict(name="二", path=self.movie, start=3, end=63, speed=3)])
        self.assertEqual(len(d["media"]), 1)
        self.assertEqual(frames(d), 84)
        before = copy.deepcopy(d["clips"][1])
        d["clips"][2]["start"] = 4
        d["clips"].insert(0, d["clips"].pop())
        save(p, d)
        self.assertEqual(load(p)["clips"][2], before)
        target = render(p, self.root / "剪辑.mp4", height=540)
        streams = probe(target)["streams"]
        self.assertEqual(int(streams[0]["nb_frames"]), 84)
        self.assertEqual(streams[1]["duration_ts"], 84 * 2000)

    def test_move_and_repair(self):
        (self.folder / "private.txt").write_text("not a media source")
        z = collect(self.folder, self.root / "test.zip")
        new = self.root / "换位置"
        with zipfile.ZipFile(z) as package:
            self.assertEqual(sorted(package.namelist()), ["edit.json", "media/" + self.movie.name])
            package.extractall(new)
        self.folder.rename(self.root / "旧位置")
        doc = load(new)
        target = asset_path(new, self.key, doc["media"][self.key])
        copy_path = self.root / "copy.mp4"
        target.rename(copy_path)
        self.assertIn("山顶气象站", problems(new, doc)[self.key])
        target.write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "山顶气象站"):
            render(new, self.root / "bad.mp4")
        with self.assertRaisesRegex(ValueError, "不同"):
            relink(new, doc, self.key, z)
        relink(new, doc, self.key, copy_path)
        self.assertEqual(problems(new, doc), {})
        movie = render(new, self.root / "ok.mp4")
        self.assertEqual(probe(movie)["streams"][0]["height"], 1080)
        self.assertEqual(digest(target), self.key)

    def test_guards(self):
        with self.assertRaises(ValueError):
            child(self.root, "../outside")
        with self.assertRaises(ValueError):
            child(self.root, "x\\y")
        stale = copy.deepcopy(self.doc)
        save(self.folder, self.doc)
        with self.assertRaisesRegex(ValueError, "另一窗口"):
            save(self.folder, stale)
        self.doc["captions"][0]["end"] = 108
        with self.assertRaisesRegex(ValueError, "重叠"):
            save(self.folder, self.doc)
        self.assertEqual(load(self.folder)["captions"][0]["end"], 65)

    def test_demo_is_idempotent(self):
        self.doc["captions"][0]["text"] = "重新开始"
        save(self.folder, self.doc)
        self.assertEqual(load(demo(self.root)), self.doc)


if __name__ == "__main__":
    unittest.main()
