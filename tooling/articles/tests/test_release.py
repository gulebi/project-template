"""Offline release protocol and atomic-publication checks; no GitHub account needed."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import release


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        content = self.root / "build/content"
        (content / "assets/example/images").mkdir(parents=True)
        (content / "articles/example").mkdir(parents=True)
        (content / "assets/example/images/board.png").write_bytes(b"example PNG bytes")
        body = "<p>Text &amp; math</p><img src='/article-assets/example/images/board.png' alt='A board' /><math><msub><mi>R</mi><mn>2</mn></msub></math>"
        (content / "articles/example/en.html").write_text(body, encoding="utf-8")
        index = {"articles": [{"slug": "example", "translations": {"en": {"title": "Example", "author": "Author",
            "description": "A sample", "tags": [], "hasMath": True, "draft": False,
            "cover": "/article-assets/example/images/board.png", "content": "articles/example/en.html"}}}]}
        (content / "index.json").write_text(json.dumps(index), encoding="utf-8")

    def pack(self):
        return release.pack(self.root, "test-v1", "owner/articles", "a" * 40)

    def test_content_addressed_assets_and_pinned_html(self):
        manifest = self.pack()
        item = manifest["articles"][0]["translations"]["en"]
        self.assertEqual(len(manifest["assets"]), 2)
        self.assertTrue(item["cover"].startswith("sha256-"))
        body = (self.root / "build/release" / item["content"]).read_text(encoding="utf-8")
        self.assertIn("/article-assets/test-v1/" + item["cover"], body)
        self.assertIn("<msub><mi>R</mi><mn>2</mn></msub>", body)
        self.assertIn("&amp;", body)
        self.assertNotIn("runtime", manifest["assets"])
        self.assertEqual(release.verify(self.root / "build/release"), manifest)

    def test_missing_asset_stops_packaging(self):
        (self.root / "build/content/assets/example/images/board.png").unlink()
        with self.assertRaisesRegex(ValueError, "Missing release asset"):
            self.pack()

    def test_corrupted_package_is_rejected(self):
        manifest = self.pack()
        name = next(iter(manifest["assets"]))
        (self.root / "build/release" / name).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "integrity"):
            release.verify(self.root / "build/release")

    def test_optional_tags_default_to_empty_and_bad_metadata_is_not_published(self):
        index_path = self.root / "build/content/index.json"
        index = json.loads(index_path.read_text(encoding="utf-8"))
        item = index["articles"][0]["translations"]["en"]
        del item["tags"]
        index_path.write_text(json.dumps(index), encoding="utf-8")
        self.assertEqual(self.pack()["articles"][0]["translations"]["en"]["tags"], [])
        previous = (self.root / "build/release/articles-release.json").read_bytes()
        item["date"] = "not a date"
        index_path.write_text(json.dumps(index), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "date"):
            self.pack()
        self.assertEqual((self.root / "build/release/articles-release.json").read_bytes(), previous)

    def test_publish_exposes_release_only_after_all_uploads(self):
        manifest = self.pack()
        calls = []
        def api(path, token, data=None, method="GET", content_type="application/json"):
            calls.append((path, method, data))
            if method == "POST" and path.endswith("/releases"):
                self.assertTrue(json.loads(data)["draft"])
                return {"id": 7, "html_url": "https://github.com/owner/articles/releases/tag/test-v1"}
            if path.startswith("/upload/"):
                return {"size": len(data), "state": "uploaded", "digest": "sha256:" + release.sha256(data)}
            return {}
        with patch.object(release, "github", side_effect=api):
            release.publish(self.root / "build/release", "test-token")
        self.assertEqual(len([call for call in calls if call[0].startswith("/upload/")]), len(manifest["assets"]) + 1)
        self.assertEqual(calls[-1][1], "PATCH")
        self.assertEqual(json.loads(calls[-1][2]), {"draft": False, "make_latest": "true"})

    def test_failed_upload_leaves_previous_published_release_untouched(self):
        self.pack()
        calls = []
        def api(path, token, data=None, method="GET", content_type="application/json"):
            calls.append((path, method))
            if method == "POST" and path.endswith("/releases"): return {"id": 7, "html_url": "url"}
            if path.startswith("/upload/"): raise RuntimeError("upload failed")
        with patch.object(release, "github", side_effect=api):
            with self.assertRaisesRegex(RuntimeError, "upload failed"):
                release.publish(self.root / "build/release", "test-token")
        self.assertEqual(calls[-1], ("/repos/owner/articles/releases/7", "DELETE"))
        self.assertFalse(any(method == "PATCH" for _, method in calls))


if __name__ == "__main__": unittest.main()
