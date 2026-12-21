"""Contract checks for the publisher and the real TeX4ht build outputs."""
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import unquote, urlsplit
import json
import re
import sys
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build


class Links(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.references = []
        self.ids = []
        self.feed(text)

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if attrs.get("id"):
            self.ids.append(attrs["id"])
        for key in ("href", "src"):
            if attrs.get(key):
                self.references.append(attrs[key])


class BuiltArticles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = build.ROOT
        cls.output = cls.root / "build/content"
        manifest = cls.output / "index.json"
        if not manifest.exists():
            raise RuntimeError("Run python tooling/articles/build.py --format both before these checks")
        cls.manifest = json.loads(manifest.read_text(encoding="utf-8"))

    def test_translations_and_drafts(self):
        articles = {article["slug"]: article for article in self.manifest["articles"]}
        for record in build.discover(self.root):
            slug, language = record["slug"], record["language"]
            self.assertTrue((self.root / f"build/html/articles/{slug}/{language}.html").exists())
            versions = articles.get(slug, {}).get("translations", {})
            self.assertEqual(language in versions, not record["metadata"]["draft"])
            if language in versions:
                self.assertTrue(versions[language]["title"].strip())

    def test_fragments_assets_and_link_targets(self):
        for article in self.manifest["articles"]:
            for metadata in article["translations"].values():
                text = (self.output / metadata["content"]).read_text(encoding="utf-8")
                self.assertNotRegex(text.lower(), r"<(?:html|head|body|script|nav)(?:\s|>)")
                self.assertNotIn("\ufffd", text)
                links = Links(text)
                counts = Counter(links.ids)
                self.assertFalse([key for key, count in counts.items() if count > 1])
                extra_assets = [metadata[key] for key in ("cover", "pdf") if metadata.get(key)]
                for reference in links.references + extra_assets:
                    url = urlsplit(reference)
                    if url.scheme:
                        continue
                    if reference.startswith("#"):
                        self.assertIn(unquote(url.fragment), links.ids)
                    else:
                        self.assertTrue(reference.startswith("/article-assets/"), reference)
                        self.assertTrue((self.output / "assets" / unquote(url.path.removeprefix("/article-assets/"))).is_file(), reference)
                if "class='minipage'" in text:
                    self.assertIn("class='article-images'", text)

    def test_mathml_structure_and_metadata_for_any_article(self):
        for article in self.manifest["articles"]:
            for metadata in article["translations"].values():
                text = (self.output / metadata["content"]).read_text(encoding="utf-8")
                expressions = re.findall(r"<math\b.*?</math>", text, re.S)
                self.assertEqual(bool(expressions), metadata["hasMath"])
                for expression in expressions:
                    equation = ET.fromstring(expression)
                    self.assertFalse(equation.findall(".//*[@id]"), "Link targets must survive MathJax replacing MathML")
                    for node in equation.iter():
                        self.assertNotEqual(node.tag, "span")

    def test_all_preview_links_and_local_runtime(self):
        for page in (self.root / "build/html").rglob("*.html"):
            for reference in Links(page.read_text(encoding="utf-8")).references:
                url = urlsplit(reference)
                if url.scheme or not url.path:
                    continue
                self.assertFalse(url.netloc, reference)
                self.assertTrue((page.parent / unquote(url.path)).resolve().is_file(), f"{page}: {reference}")
        runtime = self.output / "runtime/mathjax"
        self.assertGreater((runtime / "mml-svg.js").stat().st_size, 100_000)
        self.assertTrue((runtime / "LICENSE").exists())
        self.assertGreater(len(list((runtime / "fonts/mathjax-newcm-font/svg/dynamic").glob("*.js"))), 20)
        for name in ("config.js", "mml-svg.js"):
            self.assertEqual((runtime / name).read_bytes(), (build.tooling(self.root) / "vendor/mathjax" / name).read_bytes())


class Publisher(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        folder = self.root / "docs/articles/example"
        folder.mkdir(parents=True)
        (folder / "en.tex").write_text("sample", encoding="utf-8")
        self.data = {"translations": {"en": {"description": "A sample", "draft": False}}}
        (folder / "article.json").write_text(json.dumps(self.data), encoding="utf-8")
        build.tooling(self.root).mkdir(parents=True)
        for name in ("article.css", "preview.css"):
            (build.tooling(self.root) / name).write_text("/* example */", encoding="utf-8")
        self.records = build.discover(self.root)
        work = build.workdir(self.root, self.records[0])
        work.mkdir(parents=True)
        (work / "en.html").write_text("<html><body>Example</body></html>", encoding="utf-8")
        for variant in ("content", "preview"):
            (work / ("en.html." + variant)).write_text("---\ntitle: Example\n---\n<p>Example</p>", encoding="utf-8")
        (work / "en.html.metadata.json").write_text(json.dumps({"title": "Example", "author": "Author"}), encoding="utf-8")

    def windows_short_root(self):
        if sys.platform != "win32":
            self.skipTest("Windows 8.3 aliases are only available on Windows")
        import ctypes
        get_short_path = ctypes.windll.kernel32.GetShortPathNameW
        get_short_path.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
        get_short_path.restype = ctypes.c_uint32
        size = get_short_path(str(self.root), None, 0)
        if not size:
            self.skipTest("Windows did not provide a short path for this volume")
        buffer = ctypes.create_unicode_buffer(size)
        if not get_short_path(str(self.root), buffer, size):
            self.fail("Could not read the Windows short path")
        short_root = Path(buffer.value)
        if short_root == self.root.resolve():
            self.skipTest("8.3 aliases are not enabled for the temporary directory")
        self.assertEqual(short_root.resolve(), self.root.resolve())
        return short_root

    def test_pdf_directory_accepts_windows_short_root(self):
        short_root = self.windows_short_root()
        self.assertEqual(build.pdfdir(short_root, self.records[0]),
                         self.root.resolve() / "build/pdf/docs/articles/example")

    def test_publisher_uses_normal_relative_links_with_windows_short_root(self):
        short_root = self.windows_short_root()
        pdf = self.root / "build/pdf/docs/articles/example/en.pdf"
        pdf.parent.mkdir(parents=True)
        pdf.write_bytes(b"sample PDF")
        self.assertEqual(build.publish(short_root, self.records), (1, 1))
        page = self.root / "build/html/articles/example/en.html"
        links = Links(page.read_text(encoding="utf-8")).references
        self.assertIn("../../../pdf/docs/articles/example/en.pdf", links)
        self.assertIn("../../article.css", links)
        self.assertIn("../../index.html", links)
        self.assertEqual(build.publish(short_root, self.records), (1, 1))
        self.assertTrue(page.exists(), "A repeat publication must retain its current outputs")

    def test_no_broken_pdf_link_and_stale_pages_are_removed(self):
        build.publish(self.root, self.records)
        page = self.root / "build/html/articles/example/en.html"
        self.assertNotIn("download>PDF", page.read_text(encoding="utf-8"))
        stale = self.root / "build/content/obsolete.html"
        stale.write_text("Old article", encoding="utf-8")
        pdf = self.root / "build/pdf/docs/articles/example/en.pdf"
        pdf.parent.mkdir(parents=True)
        pdf.write_bytes(b"sample PDF")
        build.publish(self.root, self.records)
        self.assertIn("download>PDF", page.read_text(encoding="utf-8"))
        self.assertFalse(stale.exists())
        self.assertEqual((self.root / "build/content/assets/example/en.pdf").read_bytes(), b"sample PDF")

    def test_compile_failure_keeps_previous_published_page(self):
        build.publish(self.root, self.records)
        page = self.root / "build/html/articles/example/en.html"
        previous = page.read_bytes()
        with patch.object(build.shutil, "which", return_value="tool"), patch.object(build, "compile_html", side_effect=RuntimeError("TeX error")):
            with self.assertRaisesRegex(RuntimeError, "TeX error"):
                build.build_project(self.root)
        self.assertEqual(page.read_bytes(), previous)

    def test_failed_compiler_restores_cache_for_next_metadata_rebuild(self):
        build.publish(self.root, self.records)
        cached = build.workdir(self.root, self.records[0]) / "en.html.content"
        previous = cached.read_bytes()
        with patch.object(build, "run", side_effect=RuntimeError("TeX error")):
            with self.assertRaisesRegex(RuntimeError, "TeX error"):
                build.compile_html(self.root, self.records[0])
        self.assertEqual(cached.read_bytes(), previous)
        self.assertEqual(build.publish(self.root, self.records), (1, 1))

    def test_asset_cannot_escape_article_folder(self):
        with self.assertRaises(ValueError):
            build.asset(self.root, self.records[0], "../../secret.txt")

    def test_pdf_only_editing_does_not_require_or_publish_html(self):
        with patch.object(build.shutil, "which", return_value="tool"), patch.object(build, "compile_pdf") as compile_pdf, patch.object(build, "publish", side_effect=RuntimeError("HTML must not be used")):
            self.assertEqual(build.build_project(self.root, format="pdf"), (1, 0))
        compile_pdf.assert_called_once()


if __name__ == "__main__":
    unittest.main()
