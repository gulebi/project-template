"""Package article exports, publish a complete GitHub release, and notify the site.

All commands use the Python standard library. The pack command is fully offline.
"""
from pathlib import Path
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from html.parser import HTMLParser
from datetime import date, datetime, timezone
import argparse
import hashlib
import html
import json
import os
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = "articles-release.json"
TAG = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}\Z")
REPOSITORY = re.compile(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+\Z")
TYPES = {".html": "text/html", ".pdf": "application/pdf", ".png": "image/png",
         ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
         ".gif": "image/gif", ".svg": "image/svg+xml", ".avif": "image/avif"}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def asset_url(tag, name):
    return "/article-assets/" + quote(tag, safe="") + "/" + name


def validate_manifest(manifest):
    """Keep the authoring output within the website's versioned input contract."""
    def require(condition, message):
        if not condition: raise ValueError("Invalid article release: " + message)
    def text(value, limit, empty=False):
        return isinstance(value, str) and len(value) <= limit and (empty or bool(value.strip()))
    require(isinstance(manifest, dict) and manifest.get("schemaVersion") == 1, "schemaVersion")
    require(isinstance(manifest.get("tag"), str) and TAG.fullmatch(manifest["tag"]), "tag")
    repository, commit = manifest.get("repository"), manifest.get("commit")
    require(repository is None or isinstance(repository, str) and REPOSITORY.fullmatch(repository), "repository")
    require(commit is None or isinstance(commit, str) and re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", commit), "commit")
    try: datetime.fromisoformat(manifest["createdAt"])
    except (ValueError, TypeError, KeyError): raise ValueError("Invalid article release: createdAt") from None
    assets, articles = manifest.get("assets"), manifest.get("articles")
    require(isinstance(assets, dict) and len(assets) <= 2000, "assets")
    require(isinstance(articles, list) and len(articles) <= 1000, "articles")
    for name, metadata in assets.items():
        require(isinstance(name, str) and isinstance(metadata, dict), "asset metadata")
        suffix = Path(name).suffix
        require(suffix in TYPES and name == "sha256-" + str(metadata.get("sha256")) + suffix
                and re.fullmatch(r"sha256-[a-f0-9]{64}\.[a-z]+", name), "asset name")
        limit = 1024 * 1024 if suffix == ".html" else 64 * 1024 * 1024
        require(type(metadata.get("size")) is int and 0 < metadata["size"] <= limit
                and metadata.get("contentType") == TYPES[suffix], "asset size or type")
    seen = set()
    for article in articles:
        require(isinstance(article, dict), "article")
        slug = article.get("slug")
        require(text(slug, 80) and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug) and slug not in seen, "slug")
        seen.add(slug)
        translations = article.get("translations")
        require(isinstance(translations, dict) and 0 < len(translations) <= 2, "translations")
        for language, item in translations.items():
            require(language in ("ru", "en") and isinstance(item, dict), "translation language")
            require(text(item.get("title"), 300) and text(item.get("description"), 3000)
                    and text(item.get("author"), 300, empty=True), "title, description or author")
            tags = item.get("tags")
            require(isinstance(tags, list) and len(tags) <= 30 and all(text(tag, 100) for tag in tags), "tags")
            require(type(item.get("hasMath")) is bool and item.get("draft") is not True, "hasMath or draft")
            if "date" in item:
                require(text(item["date"], 10) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", item["date"]), "date")
                try: date.fromisoformat(item["date"])
                except ValueError: raise ValueError("Invalid article release: date") from None
            for key, expected in (("content", "text/html"), ("pdf", "application/pdf"), ("cover", "image/")):
                if key not in item and key != "content": continue
                name = item.get(key)
                require(isinstance(name, str) and name in assets, key + " asset")
                actual = assets[name]["contentType"]
                require(actual.startswith(expected) if key == "cover" else actual == expected, key + " type")


class RewriteAssets(HTMLParser):
    """Rewrite HTML URL attributes; leave MathML and ordinary text unchanged."""
    def __init__(self, text, urls):
        super().__init__(convert_charrefs=False)
        self.parts = []
        self.urls = urls
        self.feed(text)
        self.close()

    def tag(self):
        raw = self.get_starttag_text()
        def rewrite(match):
            original = html.unescape(match[3])
            if original.startswith("/article-assets/"):
                if original not in self.urls:
                    raise ValueError(f"Missing release asset: {original}")
                return match[1] + match[2] + self.urls[original] + match[2]
            return match[0]
        self.parts.append(re.sub(r"(\s(?:src|href)\s*=\s*)(['\"])(.*?)\2", rewrite, raw, flags=re.I | re.S))

    def handle_starttag(self, tag, attrs): self.tag()
    def handle_startendtag(self, tag, attrs): self.tag()
    def handle_endtag(self, tag): self.parts.append("</" + tag + ">")
    def handle_data(self, data): self.parts.append(data)
    def handle_entityref(self, name): self.parts.append("&" + name + ";")
    def handle_charref(self, name): self.parts.append("&#" + name + ";")
    def handle_comment(self, text): self.parts.append("<!--" + text + "-->")


def inside(folder, relative):
    path = (folder / relative).resolve()
    if not path.is_relative_to(folder.resolve()) or not path.is_file():
        raise ValueError(f"Missing file or path outside the content export: {relative}")
    return path


def pack(root=ROOT, tag="preview", repository=None, commit=None, created_at=None):
    root = Path(root).resolve()
    if not TAG.fullmatch(tag): raise ValueError("Invalid release tag")
    if repository and not REPOSITORY.fullmatch(repository): raise ValueError("Use owner/repository")
    if commit and not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", commit): raise ValueError("Invalid source commit")
    content = root / "build/content"
    index = json.loads((content / "index.json").read_text(encoding="utf-8"))
    result = {"schemaVersion": 1, "repository": repository, "tag": tag, "commit": commit,
              "createdAt": created_at or datetime.now(timezone.utc).isoformat(), "articles": [], "assets": {}}
    outputs, names, urls = {}, {}, {}

    def add(data, suffix):
        if suffix not in TYPES: raise ValueError(f"Unsupported article asset: {suffix}")
        limit = 1024 * 1024 if suffix == ".html" else 64 * 1024 * 1024
        if not data or len(data) > limit: raise ValueError(f"Empty or oversized {suffix} file")
        digest = sha256(data)
        name = "sha256-" + digest + suffix
        result["assets"][name] = {"sha256": digest, "size": len(data), "contentType": TYPES[suffix]}
        outputs[name] = data
        return name

    # Browser runtime and styles belong to the website, not to each article release.
    for path in sorted((content / "assets").rglob("*")):
        if not path.is_file(): continue
        path = inside(content, path.relative_to(content))
        relative = path.relative_to(content / "assets").as_posix()
        name = add(path.read_bytes(), path.suffix.lower())
        names[relative] = name
        urls["/article-assets/" + quote(relative, safe="/")] = asset_url(tag, name)
        urls["/article-assets/" + relative] = asset_url(tag, name)

    for article in index["articles"]:
        slug = article["slug"]
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug) or len(slug) > 80:
            raise ValueError(f"Invalid article slug: {slug}")
        translations = {}
        for language, metadata in article["translations"].items():
            if language not in ("ru", "en") or metadata.get("draft"): continue
            source = inside(content, metadata["content"])
            body = "".join(RewriteAssets(source.read_text(encoding="utf-8"), urls).parts)
            item = {key: metadata[key] for key in ("title", "description", "author", "date", "tags", "hasMath") if key in metadata}
            item.setdefault("tags", [])
            item["content"] = add(body.encode("utf-8"), ".html")
            for key in ("cover", "pdf"):
                if not metadata.get(key): continue
                from urllib.parse import unquote
                reference = unquote(metadata[key])
                if not reference.startswith("/article-assets/"):
                    raise ValueError(f"{slug}: {key} must be a local article asset")
                item[key] = names[reference.removeprefix("/article-assets/")]
            translations[language] = item
        if translations: result["articles"].append({"slug": slug, "translations": translations})
    if len(result["assets"]) > 2000: raise ValueError("A release can contain at most 2000 article assets")
    encoded = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if len(encoded) > 1024 * 1024: raise ValueError("The article catalogue exceeds 1 MiB")
    validate_manifest(result)
    outputs[MANIFEST] = encoded
    directory = root / "build/release"
    directory.mkdir(parents=True, exist_ok=True)
    for name, data in outputs.items():
        temporary = directory / (name + ".next")
        temporary.write_bytes(data)
        temporary.replace(directory / name)
    for stale in directory.iterdir():
        if stale.is_file() and stale.name not in outputs: stale.unlink()
    verify(directory)
    return result


def verify(directory):
    directory = Path(directory)
    manifest = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
    validate_manifest(manifest)
    for name, metadata in manifest["assets"].items():
        if not re.fullmatch(r"sha256-[a-f0-9]{64}\.[a-z]+", name): raise ValueError("Invalid release filename")
        data = inside(directory, name).read_bytes()
        if len(data) != metadata["size"] or sha256(data) != metadata["sha256"]:
            raise ValueError(f"Release file failed integrity verification: {name}")
    return manifest


def github(path, token, data=None, method="GET", content_type="application/json"):
    host = "https://uploads.github.com" if path.startswith("/upload/") else "https://api.github.com"
    path = path.removeprefix("/upload")
    headers = {"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2026-03-10", "User-Agent": "latex-article-publisher",
               "Content-Type": content_type}
    request = Request(host + path, data=data, method=method, headers=headers)
    try:
        with urlopen(request, timeout=90) as response:
            raw = response.read()
            return json.loads(raw) if raw else None
    except HTTPError as error:
        raise RuntimeError(f"GitHub {method} failed with HTTP {error.code}") from None


def publish(directory, token):
    manifest = verify(directory)
    repository, tag, commit = manifest["repository"], manifest["tag"], manifest["commit"]
    if not repository or not REPOSITORY.fullmatch(repository) or not commit:
        raise ValueError("Publishing requires the source repository and commit")
    payload = {"tag_name": tag, "target_commitish": commit, "name": "Articles " + manifest["createdAt"],
               "draft": True, "prerelease": False, "body": "Built automatically from commit " + commit + "."}
    created = github(f"/repos/{repository}/releases", token, json.dumps(payload).encode(), "POST")
    release_id = created["id"]
    published = False
    try:
        # A draft becomes visible as latest only after every verified file is uploaded.
        for name in [*manifest["assets"], MANIFEST]:
            data = (Path(directory) / name).read_bytes()
            asset = github(f"/upload/repos/{repository}/releases/{release_id}/assets?name={quote(name)}", token,
                           data, "POST", "application/octet-stream")
            if asset["size"] != len(data) or asset.get("state") != "uploaded":
                raise RuntimeError(f"Incomplete GitHub asset upload: {name}")
            if asset.get("digest") and asset["digest"] != "sha256:" + sha256(data):
                raise RuntimeError(f"GitHub asset digest mismatch: {name}")
        github(f"/repos/{repository}/releases/{release_id}", token,
               json.dumps({"draft": False, "make_latest": "true"}).encode(), "PATCH")
        published = True
    finally:
        if not published:
            github(f"/repos/{repository}/releases/{release_id}", token, method="DELETE")
    return created["html_url"]


def notify(directory, site_url, secret):
    manifest = verify(directory)
    parsed = urlsplit(site_url)
    if (parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1"))) or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        raise ValueError("ARTICLES_SITE_URL must be the canonical HTTPS site origin")
    request = Request(site_url.rstrip("/") + "/api/articles/revalidate",
                      data=json.dumps({"repository": manifest["repository"], "tag": manifest["tag"]}).encode(),
                      headers={"Authorization": "Bearer " + secret, "Content-Type": "application/json"}, method="POST")
    # Never forward the notification secret through a redirect to another origin.
    from urllib.request import HTTPRedirectHandler, build_opener
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl): return None
    with build_opener(NoRedirect).open(request, timeout=30) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("pack", "verify", "publish", "notify"))
    parser.add_argument("--directory", type=Path, default=ROOT / "build/release")
    parser.add_argument("--tag", default="preview")
    parser.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY"))
    parser.add_argument("--commit", default=os.environ.get("GITHUB_SHA"))
    args = parser.parse_args()
    if args.command == "pack":
        result = pack(tag=args.tag, repository=args.repository, commit=args.commit)
        print(f"Packaged {len(result['articles'])} articles and {len(result['assets'])} assets for {result['tag']}")
    elif args.command == "verify":
        print("Verified release " + verify(args.directory)["tag"])
    elif args.command == "publish":
        token = os.environ.get("GITHUB_TOKEN")
        if not token: raise ValueError("Set GITHUB_TOKEN in the publishing job")
        print("Published " + publish(args.directory, token))
    else:
        origin, secret = os.environ.get("ARTICLES_SITE_URL"), os.environ.get("ARTICLES_WEBHOOK_SECRET")
        if not origin or not secret:
            print("Site notification is not configured; the site's timed revalidation still works.")
        else:
            result = notify(args.directory, origin, secret)
            print("Site notification accepted: " + str(result.get("revalidated", False)))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        print("ERROR: " + str(error), file=sys.stderr)
        raise SystemExit(1)
