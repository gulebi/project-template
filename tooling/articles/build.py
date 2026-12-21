"""Build bilingual LaTeX articles with TeX4ht and publish website-ready HTML."""
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urlsplit
import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
LANGUAGES = {"ru": "Русский", "en": "English"}


class Resources(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.files = set()
        self.ids = set()
        self.anchors = set()
        self.math = 0
        self.scripts = 0
        self.feed(text)

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if attrs.get("id"):
            self.ids.add(attrs["id"])
        if tag == "math":
            self.math += 1
        if tag == "script":
            self.scripts += 1
        key = "src" if tag in ("img", "mglyph") else "href" if tag == "a" else None
        if not key or not attrs.get(key):
            return
        value = attrs[key]
        url = urlsplit(value)
        if value.startswith("//") or (url.scheme and url.scheme not in ("http", "https", "mailto", "tel")):
            raise ValueError(f"Unsupported URL: {value}")
        if url.scheme or url.netloc:
            return
        if value.startswith("#"):
            self.anchors.add(unquote(value[1:]))
        elif url.path and not value.startswith("/"):
            self.files.add(unquote(url.path))


def article_directory(root):
    config = root / "project.json"
    name = json.loads(config.read_text(encoding="utf-8-sig")).get("articlesDirectory", "docs/articles") if config.exists() else "docs/articles"
    directory = (root / name).resolve()
    if not directory.is_relative_to(root.resolve()) or directory == root.resolve():
        raise ValueError("articlesDirectory must stay inside this project")
    return directory


def tooling(root):
    return root / "tooling/articles"


def discover(root):
    records = []
    for folder in sorted(article_directory(root).iterdir()):
        if not folder.is_dir():
            continue
        sources = [(language, folder / (language + ".tex")) for language in LANGUAGES]
        if not any(source.is_file() for _, source in sources):
            continue
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", folder.name):
            raise ValueError(f"Use an article folder name such as my-project: {folder.name}")
        data = json.loads((folder / "article.json").read_text(encoding="utf-8-sig"))
        if not isinstance(data.get("tags", []), list) or any(not isinstance(tag, str) for tag in data.get("tags", [])):
            raise ValueError(f"{folder.name}: tags must be a list of strings")
        for language, source in sources:
            if not source.is_file():
                continue
            localized = data.get("translations", {}).get(language, {})
            if not isinstance(localized.get("description"), str) or not localized["description"].strip():
                raise ValueError(f"{folder.name}: add a description for {language} in article.json")
            if not isinstance(localized.get("draft", False), bool):
                raise ValueError(f"{folder.name}: draft must be true or false")
            metadata = {key: data[key] for key in ("date", "cover", "tags") if key in data}
            metadata.update(description=localized["description"], draft=localized.get("draft", False))
            records.append({"slug": folder.name, "language": language, "source": source, "metadata": metadata})
    return records


def workdir(root, record):
    return root / "build" / "work" / record["slug"] / record["language"]


def pdfdir(root, record):
    # Discovery resolves source paths; roots may still contain Windows 8.3 aliases.
    root = Path(root).resolve()
    return root / "build/pdf" / record["source"].parent.resolve().relative_to(root)


def run(root, record, command, log):
    environment = os.environ.copy()
    environment["TEXINPUTS"] = os.pathsep.join((tooling(root).as_posix(), root.as_posix(), environment.get("TEXINPUTS", "")))
    # Keep TeX's generated fonts and caches inside this project on Windows/CI.
    for variable, folder in (("TEXMFVAR", "texmf-var"), ("TEXMFCONFIG", "texmf-config"), ("TEXMFCACHE", "texmf-cache")):
        directory = root / "build" / folder
        directory.mkdir(parents=True, exist_ok=True)
        environment[variable] = directory.as_posix()
    environment["ARTICLE_PREVIEW_ASSETS"] = "../../assets/" + record["slug"]
    environment["ARTICLE_CONTENT_ASSETS"] = "/article-assets/" + record["slug"]
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("wb") as stream:
        result = subprocess.run(command, cwd=record["source"].parent, env=environment,
                                stdout=stream, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f"{record['source']}:\n{log.read_text(encoding='utf-8', errors='replace')[-9000:]}\nFull log: {log}")


def compile_html(root, record):
    work = workdir(root, record)
    work.mkdir(parents=True, exist_ok=True)
    filename = record["source"].name
    generated = work / (record["language"] + ".html")
    exports = [Path(str(generated) + suffix) for suffix in (".preview", ".content", ".metadata.json")]
    previous = {path: path.read_bytes() if path.is_file() else None for path in [generated, *exports]}
    try:
        # Missing fresh exports must never be mistaken for a successful build.
        for path in exports:
            path.unlink(missing_ok=True)
        run(root, record, ["make4ht", "-f", "html5", "-B", work.as_posix(),
            "-c", (tooling(root) / "html.cfg").as_posix(), "-e", (tooling(root) / "article.mk4").as_posix(),
            filename, "mathml"], work / "html-build.log")
        if any(not path.is_file() for path in exports):
            raise RuntimeError(f"TeX4ht did not produce the article export. Read {work / 'html-build.log'}")
        log = (work / (record["language"] + ".log")).read_text(encoding="utf-8", errors="replace")
        if "There were undefined references" in log:
            raise ValueError(f"Unresolved LaTeX references in {record['source']}; read {work / 'html-build.log'}")
    except (OSError, RuntimeError, ValueError):
        # A later metadata/style-only rebuild can still use the last good HTML.
        for path, content in previous.items():
            if content is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(content)
        raise
    print(f"HTML: {record['source'].resolve().relative_to(root.resolve())}", flush=True)


def compile_pdf(root, record):
    directory = pdfdir(root, record)
    directory.mkdir(parents=True, exist_ok=True)
    run(root, record, ["latexmk", "-xelatex", "-interaction=nonstopmode", "-halt-on-error",
        "-file-line-error", "-synctex=1", "-outdir=" + directory.as_posix(), record["source"].as_posix()],
        workdir(root, record) / "pdf-build.log")
    print(f"PDF:  {record['source'].resolve().relative_to(root.resolve())}", flush=True)


def fragment(filename):
    text = filename.read_text(encoding="utf-8")
    if not text.startswith("---\n") or "\n---\n" not in text:
        raise ValueError(f"Invalid staticsite export: {filename}")
    return text.split("\n---\n", 1)[1].strip() + "\n"


def asset(root, record, relative):
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Keep assets inside the article folder or assets/: {relative}")
    directories = [record["source"].parent, workdir(root, record)]
    if path.parts and path.parts[0] == "assets":
        directories.append(root)
    for directory in directories:
        candidate = (directory / path).resolve()
        boundary = root / "assets" if directory == root else directory
        if boundary.resolve().is_relative_to(root.resolve()) and candidate.is_relative_to(boundary.resolve()) and candidate.is_file():
            return candidate
    raise FileNotFoundError(f"{record['slug']}: missing asset {relative}")


def relative_url(target, directory):
    return Path(os.path.relpath(target, directory)).as_posix()


def document(root, filename, title, language, body, has_math=False):
    directory = filename.parent
    styles = [root / "build/html/preview.css", root / "build/html/article.css"]
    head = "\n".join(f'<link rel="stylesheet" href="{relative_url(style, directory)}">' for style in styles)
    if has_math:
        for script in ("config.js", "mml-svg.js"):
            url = relative_url(root / "build/html/runtime/mathjax" / script, directory)
            head += f'\n<script defer src="{url}"></script>'
    return f'''<!doctype html>
<html lang="{language}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>{head}</head>
<body><main class="preview-layout">{body}</main></body></html>
'''


def publish(root, records):
    root = Path(root).resolve()
    build = root / "build"
    preview_root, content_root = build / "html", build / "content"
    outputs, available, groups = {}, [], {}
    manifest = {"schemaVersion": 1, "assetBase": "/article-assets/", "styles": ["article.css"],
                "scripts": ["runtime/mathjax/config.js", "runtime/mathjax/mml-svg.js"], "articles": []}
    published = {}
    for record in records:
        generated = workdir(root, record) / (record["language"] + ".html")
        if not Path(str(generated) + ".content").is_file():
            continue
        body = fragment(Path(str(generated) + ".preview"))
        content = fragment(Path(str(generated) + ".content"))
        metadata = {**record["metadata"], **json.loads(Path(str(generated) + ".metadata.json").read_text(encoding="utf-8"))}
        metadata["hasMath"] = Resources(content).math > 0
        parser = Resources(generated.read_text(encoding="utf-8"))
        files = set(parser.files)
        if metadata.get("cover") and not urlsplit(metadata["cover"]).scheme:
            files.add(unquote(metadata["cover"]))
        assets = {name: asset(root, record, name) for name in files}
        slug, language = record["slug"], record["language"]
        for name, source in assets.items():
            outputs[preview_root / "assets" / slug / name] = source
            if not metadata["draft"]:
                outputs[content_root / "assets" / slug / name] = source
        pdf = pdfdir(root, record) / (language + ".pdf")
        available.append({**record, "body": body, "metadata": metadata, "pdf": pdf if pdf.is_file() else None})
        groups.setdefault(slug, []).append(available[-1])
        if not metadata["draft"]:
            meta = dict(metadata)
            if meta.get("cover") and not urlsplit(meta["cover"]).scheme:
                meta["cover"] = "/article-assets/" + slug + "/" + quote(meta["cover"], safe="/")
            meta["content"] = f"articles/{slug}/{language}.html"
            if pdf.is_file():
                meta["pdf"] = f"/article-assets/{slug}/{language}.pdf"
                outputs[content_root / "assets" / slug / (language + ".pdf")] = pdf
            outputs[content_root / meta["content"]] = content
            published.setdefault(slug, {"slug": slug, "translations": {}})["translations"][language] = meta

    for record in available:
        slug, language, meta = record["slug"], record["language"], record["metadata"]
        filename = preview_root / "articles" / slug / (language + ".html")
        index = relative_url(preview_root / "index.html", filename.parent)
        links = [f'<a href="{index}">{"Все статьи" if language == "ru" else "All articles"}</a>']
        for version in groups[slug]:
            code = version["language"]
            current = ' aria-current="page"' if code == language else ""
            links.append(f'<a href="{code}.html" lang="{code}" hreflang="{code}"{current}>{LANGUAGES[code]}</a>')
        if record["pdf"]:
            links.append(f'<a href="{relative_url(record["pdf"], filename.parent)}" download>PDF</a>')
        nav = '<nav class="preview-nav">' + "\n".join(links) + "</nav>"
        header = f'<header class="preview-header"><h1>{html.escape(meta["title"])}</h1><p>{html.escape(meta.get("author", ""))}</p>'
        if meta["draft"]:
            header += '<p class="draft-label">Черновик / Draft</p>'
        body = nav + header + '</header><article class="article-content">' + record["body"] + "</article>"
        outputs[filename] = document(root, filename, meta["title"], language, body, meta["hasMath"])

    rows = []
    for versions in groups.values():
        text = []
        for record in versions:
            meta, slug, language = record["metadata"], record["slug"], record["language"]
            text.append(f'<p><a href="articles/{slug}/{language}.html" lang="{language}"><strong>{html.escape(meta["title"])}</strong> — {LANGUAGES[language]}</a>'
                        + (" (черновик / draft)" if meta["draft"] else "") + f'<br>{html.escape(meta["description"])}</p>')
        rows.append("<li>" + "\n".join(text) + "</li>")
    filename = preview_root / "index.html"
    outputs[filename] = document(root, filename, "Статьи / Articles", "ru", '<h1>Статьи / Articles</h1><ul class="preview-list">' + "".join(rows) + "</ul>")
    manifest["articles"] = list(published.values())
    outputs[content_root / "index.json"] = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    outputs[preview_root / "preview.css"] = tooling(root) / "preview.css"
    for output_root in (preview_root, content_root):
        outputs[output_root / "article.css"] = tooling(root) / "article.css"
        for source in (tooling(root) / "vendor/mathjax").rglob("*"):
            if source.is_file():
                outputs[output_root / "runtime/mathjax" / source.relative_to(tooling(root) / "vendor/mathjax")] = source
    for target, value in outputs.items():
        if not target.resolve().is_relative_to(build.resolve()):
            raise ValueError(f"Unsafe output path: {target}")
        if isinstance(value, Path) and not value.is_file():
            raise FileNotFoundError(value)

    # Replace complete files and keep preview directories stable for Live Preview.
    for target, value in outputs.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(value, Path):
            if target.is_file() and target.stat().st_size == value.stat().st_size and target.stat().st_mtime_ns == value.stat().st_mtime_ns:
                continue
        elif target.is_file() and target.read_text(encoding="utf-8") == value:
            continue
        temporary = target.with_name(target.name + ".next")
        if isinstance(value, Path):
            shutil.copy2(value, temporary)
        else:
            temporary.write_text(value, encoding="utf-8")
        temporary.replace(target)
    for output_root in (preview_root, content_root):
        for filename in output_root.rglob("*"):
            if filename.is_file() and filename not in outputs:
                filename.unlink()
    return len(available), len(published)


def build_project(root=ROOT, selected=None, format="html", compile_sources=True):
    root = Path(root).resolve()
    records = discover(root)
    targets = [record for record in records if selected is None or record["source"].resolve() in selected]
    for command in (["make4ht"] if format != "pdf" else []) + (["latexmk", "xelatex"] if format != "html" else []):
        if not shutil.which(command):
            raise RuntimeError(f"{command} is missing from PATH; install TeX Live and reopen VS Code")
    for record in targets if compile_sources else []:
        if format != "pdf":
            compile_html(root, record)
        if format != "html":
            compile_pdf(root, record)
    if format == "pdf":
        # The writing workflow must not depend on an older HTML export or its assets.
        return len(targets), 0
    return publish(root, records)


def fingerprints(root):
    paths = list(article_directory(root).rglob("*")) + list((root / "assets").rglob("*")) + [tooling(root) / name for name in ("article-style.sty", "article.mk4", "html.cfg", "article.css", "preview.css", "vendor/mathjax/config.js")] + [root / "project.json"]
    return {path: path.stat().st_mtime_ns for path in paths if path.is_file()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", help="Optional ru.tex/en.tex; omit to build all articles")
    parser.add_argument("--format", choices=("html", "pdf", "both"), default="html")
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    selected = {Path(args.source).with_suffix(".tex").resolve()} if args.source else None
    if selected and not selected.issubset({record["source"].resolve() for record in discover(ROOT)}):
        parser.error("Choose a docs/articles/<slug>/ru.tex or en.tex source")
    def rebuild(targets=None, compile_sources=True):
        try:
            count, published = build_project(ROOT, targets, args.format, compile_sources)
            message = f"Built {count} PDF translations." if args.format == "pdf" else f"Built {count} translations; exported {published} articles."
            print(message, flush=True)
            return True
        except (OSError, RuntimeError, ValueError) as error:
            print(f"ERROR: {error}", file=sys.stderr, flush=True)
            return False
    if not rebuild(selected) and not args.watch:
        return 1
    if not args.watch:
        return 0
    previous = fingerprints(ROOT)
    print("Watching LaTeX sources, metadata and styles. Ctrl+C stops.", flush=True)
    while True:
        time.sleep(0.5)
        current = fingerprints(ROOT)
        changed = {path for path in current.keys() | previous.keys() if current.get(path) != previous.get(path)}
        if not changed:
            continue
        previous = current
        common = any(path.name in ("article-style.sty", "article.mk4", "html.cfg", "project.json") or path.is_relative_to(ROOT / "assets") for path in changed)
        source_changes = {path.resolve() for path in changed if path.suffix == ".tex" and path.is_file()}
        images = {next((parent for parent in path.parents if parent.parent == article_directory(ROOT)), None) for path in changed if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".svg", ".webp", ".pdf")}
        if common:
            targets, needed = None, True
        else:
            targets = source_changes | {record["source"].resolve() for record in discover(ROOT) if record["source"].parent in images}
            needed = bool(targets)
        rebuild(selected if selected is not None else targets, needed)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        pass
