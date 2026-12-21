"""Synchronize shared template files, preserving each project's own content.

Python standard library only. Local mode never uses GitHub or credentials.
GitHub modes are invoked explicitly by the prepared manual Actions workflows.
"""
from pathlib import Path, PurePosixPath
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError
from urllib.parse import quote
from datetime import datetime, timezone
import argparse
import base64
import hashlib
import json
import os
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ".template/manifest.json"
LOCK = ".template/lock.json"
LIMIT = 8 * 1024 * 1024
TOTAL_LIMIT = 64 * 1024 * 1024
FIXED = {MANIFEST, ".editorconfig", ".gitattributes", ".vscode/settings.json",
         ".vscode/tasks.json", ".vscode/extensions.json"}
BLOCKS = {
    "README.md": ("<!-- template:guide:start -->", "<!-- template:guide:end -->"),
    "README_RU.md": ("<!-- template:guide:start -->", "<!-- template:guide:end -->"),
    ".gitignore": ("# >>> engineering-project-template", "# <<< engineering-project-template"),
}


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def digest(data):
    if data is None:
        return None
    # Checkout line endings must not create spurious Windows/Linux conflicts.
    try:
        if b"\0" not in data:
            data = data.decode("utf-8").replace("\r\n", "\n").encode("utf-8")
    except UnicodeDecodeError:
        pass
    return hashlib.sha256(data).hexdigest()


def valid_path(name):
    if not isinstance(name, str) or not name or "\\" in name or ":" in name:
        raise ValueError(f"Invalid template path: {name!r}")
    parts = PurePosixPath(name).parts
    if name.startswith("/") or any(p in ("", ".", "..", ".git", "__pycache__") or p.startswith(".env") for p in name.split("/")):
        raise ValueError(f"Invalid template path: {name!r}")
    if not parts or name.endswith((".pyc", ".pyo")):
        raise ValueError(f"Invalid template path: {name!r}")
    return name


def allowed(name, block=False):
    valid_path(name)
    if block:
        return name in BLOCKS
    return name in FIXED or name.startswith(("tooling/", ".github/workflows/"))


def local_path(root, name):
    valid_path(name)
    root = Path(root).resolve()
    path = root / name
    for component in (path, *path.parents):
        if component == root:
            break
        if component.is_symlink() or (hasattr(component, "is_junction") and component.is_junction()):
            raise ValueError(f"Refusing linked path: {name}")
    if not path.resolve().is_relative_to(root) or path.resolve() == root:
        raise ValueError(f"Path escapes project: {name}")
    return path


class LocalSnapshot:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.revision = "local"

    def read(self, name):
        path = local_path(self.root, name)
        if not path.exists():
            return None
        if not path.is_file() or path.stat().st_size > LIMIT:
            raise ValueError(f"Not a regular file under 8 MiB: {name}")
        return path.read_bytes()

    def files(self, prefix):
        directory = local_path(self.root, prefix.rstrip("/"))
        if not directory.exists():
            return []
        result = []
        for path in directory.rglob("*"):
            if "__pycache__" in path.parts or path.suffix in (".pyc", ".pyo"):
                continue
            if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
                raise ValueError(f"Refusing linked template file: {path}")
            if path.is_file():
                result.append(path.relative_to(self.root).as_posix())
        return sorted(result)


def spec(name, start=None, end=None):
    if (start is None) != (end is None):
        raise ValueError(f"Incomplete block markers: {name}")
    if not allowed(name, start is not None):
        raise ValueError(f"Protected project path requested by template: {name}")
    if start is not None and (start, end) != BLOCKS[name]:
        raise ValueError(f"Unsupported managed block: {name}")
    return {"start": start, "end": end} if start is not None else {}


def specifications(snapshot):
    raw = snapshot.read(MANIFEST)
    if raw is None:
        raise ValueError("Template manifest is missing")
    manifest = json.loads(raw)
    if manifest.get("schemaVersion") != 1:
        raise ValueError("Unsupported template manifest version")
    result = {}
    def add(name, details):
        if name in result:
            raise ValueError(f"Duplicate managed path: {name}")
        result[name] = details
    for name in manifest.get("files", []):
        add(name, spec(name))
    for tree in manifest.get("trees", []):
        if tree not in ("tooling/", ".github/workflows/"):
            raise ValueError(f"Protected template tree: {tree}")
        for name in snapshot.files(tree):
            add(name, spec(name))
    for block in manifest.get("blocks", []):
        name = block["path"]
        add(name, spec(name, block["start"], block["end"]))
    if MANIFEST not in result:
        raise ValueError("Manifest must manage itself")
    if len(result) > 1000:
        raise ValueError("Template exceeds 1000 managed files")
    return result


def block_range(data, details):
    text = (data or b"").decode("utf-8").replace("\r\n", "\n")
    start, end = details["start"], details["end"]
    if start not in text and end not in text:
        return text, None
    if text.count(start) != 1 or text.count(end) != 1:
        raise ValueError("Missing or duplicate template block markers")
    a, b = text.index(start), text.index(end) + len(end)
    if a >= b or (a and text[a - 1] != "\n") or (b < len(text) and text[b] != "\n"):
        raise ValueError("Malformed template block markers")
    return text, (a, b)


def unit(data, details):
    if not details:
        return data
    text, bounds = block_range(data, details)
    return text[bounds[0]:bounds[1]].encode("utf-8") if bounds else None


def combine(current, incoming, details):
    if not details:
        return incoming
    text, bounds = block_range(current, details)
    replacement = (incoming or b"").decode("utf-8")
    if bounds:
        return (text[:bounds[0]] + replacement + text[bounds[1]:]).encode("utf-8")
    return (text.rstrip("\n") + "\n\n" + replacement + "\n").lstrip("\n").encode("utf-8")


def baseline(snapshot, repository=None, revision=None):
    entries = {}
    size = 0
    for name, details in specifications(snapshot).items():
        raw = snapshot.read(name)
        value = unit(raw, details)
        if value is None:
            raise ValueError(f"Managed template file/block is missing: {name}")
        size += len(value)
        if size > TOTAL_LIMIT:
            raise ValueError("Template exceeds 64 MiB")
        entries[name] = {**details, "sha256": digest(value)}
    return {"schemaVersion": 1, "repository": repository, "revision": revision, "entries": entries}


def plan(source, target, repository=None, revision=None, initial=None):
    incoming = baseline(source, repository, revision)
    raw_lock = target.read(LOCK)
    old = json.loads(raw_lock) if raw_lock else {"schemaVersion": 1, "entries": {}}
    if old.get("schemaVersion") != 1:
        raise ValueError("Unsupported project lock version")
    if old.get("repository") and repository and old["repository"].lower() != repository.lower():
        raise ValueError("Project is linked to a different template")
    if initial is not None and not old.get("revision"):
        # GitHub-generated repositories have an independent initial commit. Its
        # actual files are the baseline even when the template's seed lock is old.
        old = baseline(initial, repository)
    changes, originals, conflicts, preserved = {}, {}, [], []
    for name in sorted(old["entries"].keys() | incoming["entries"].keys()):
        before = old["entries"].get(name)
        after = incoming["entries"].get(name)
        details = after or before
        details = spec(name, details.get("start"), details.get("end"))
        if before and after and {k: before.get(k) for k in ("start", "end")} != {k: after.get(k) for k in ("start", "end")}:
            raise ValueError(f"Managed file changed type: {name}")
        current_raw = target.read(name)
        current = unit(current_raw, details)
        value = unit(source.read(name), details) if after else None
        if after and digest(value) != after["sha256"]:
            raise ValueError(f"Template changed during planning: {name}")
        current_hash, base_hash, new_hash = digest(current), before["sha256"] if before else None, digest(value)
        if current_hash == new_hash:
            continue
        if current_hash == base_hash:
            changes[name], originals[name] = combine(current_raw, value, details), current_raw
        elif new_hash == base_hash:
            preserved.append(name)
        else:
            conflicts.append(name)
    lock = encode(incoming)
    if digest(raw_lock) != digest(lock):
        changes[LOCK], originals[LOCK] = lock, raw_lock
    return {"changes": changes, "originals": originals, "conflicts": conflicts, "preserved": preserved,
            "repository": repository, "revision": revision}


def report(result):
    return {key: value for key, value in result.items() if key not in ("changes", "originals")} | {
        "changes": [{"path": name, "operation": "delete" if data is None else "write"} for name, data in sorted(result["changes"].items())]}


def apply_local(root, result):
    if result["conflicts"]:
        raise ValueError("Conflicting shared files: " + ", ".join(result["conflicts"]))
    snapshot = LocalSnapshot(root)
    for name, original in result["originals"].items():
        if snapshot.read(name) != original:
            raise ValueError(f"File changed during synchronization: {name}")
    if not result["changes"]:
        return
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    backup = local_path(root, "build/template-sync/" + stamp)
    backup.mkdir(parents=True)
    (backup / "before.json").write_bytes(encode({name: base64.b64encode(data).decode() if data is not None else None for name, data in result["originals"].items()}))
    (backup / "plan.json").write_bytes(encode(report(result)))
    written = []
    try:
        for name, data in result["changes"].items():
            path = local_path(root, name)
            if snapshot.read(name) != result["originals"][name]:
                raise ValueError(f"File changed during synchronization: {name}")
            if data is None:
                path.unlink(missing_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                    temp = Path(stream.name)
                    stream.write(data)
                try:
                    temp.replace(path)
                finally:
                    temp.unlink(missing_ok=True)
            written.append(name)
    except Exception:
        for name in reversed(written):
            path, old = local_path(root, name), result["originals"][name]
            if old is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(old)
        raise


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GitHub:
    def __init__(self, token):
        if not token:
            raise ValueError("Set TEMPLATE_SYNC_TOKEN with access to the intended repositories")
        self.token = token
        self.opener = build_opener(NoRedirect())

    def request(self, method, path, data=None, missing=False):
        if not path.startswith("/") or path.startswith("//") or "\n" in path:
            raise ValueError("Invalid GitHub API path")
        request = Request("https://api.github.com" + path, method=method,
                          data=json.dumps(data).encode() if data is not None else None,
                          headers={"Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json",
                                   "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "engineering-project-template",
                                   "Content-Type": "application/json"})
        try:
            with self.opener.open(request, timeout=60) as response:
                raw = response.read(32 * 1024 * 1024 + 1)
                if len(raw) > 32 * 1024 * 1024:
                    raise ValueError("GitHub response exceeds size limit")
                return json.loads(raw) if raw else None
        except HTTPError as error:
            if missing and error.code == 404:
                return None
            # Never print request headers, tokens, or untrusted API response bodies.
            raise RuntimeError(f"GitHub {method} {path}: HTTP {error.code}") from None

    def pages(self, path):
        separator = "&" if "?" in path else "?"
        for page in range(1, 101):
            values = self.request("GET", f"{path}{separator}per_page=100&page={page}")
            yield from values
            if len(values) < 100:
                return
        raise ValueError("GitHub listing exceeds 10,000 entries")


def repository_name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*", value):
        raise ValueError("Use a repository name such as owner/project")
    return value


class GitSnapshot:
    def __init__(self, api, repository, ref):
        self.api, self.repository = api, repository_name(repository)
        self.base = "/repos/" + self.repository
        commit = api.request("GET", self.base + "/commits/" + quote(ref, safe=""))
        self.revision = commit["sha"]
        self.tree = commit["commit"]["tree"]["sha"]
        self.trees, self.blobs = {}, {}

    def tree_items(self, sha):
        if sha not in self.trees:
            response = self.api.request("GET", self.base + "/git/trees/" + sha)
            if response.get("truncated"):
                raise ValueError("Truncated Git tree")
            self.trees[sha] = {item["path"]: item for item in response["tree"]}
        return self.trees[sha]

    def entry(self, name):
        valid_path(name)
        tree = self.tree
        parts = name.split("/")
        for index, part in enumerate(parts):
            entry = self.tree_items(tree).get(part)
            if entry is None:
                return None
            if index == len(parts) - 1:
                return entry
            if entry["type"] != "tree":
                raise ValueError(f"Not a regular directory: {name}")
            tree = entry["sha"]

    def read(self, name):
        entry = self.entry(name)
        if entry is None:
            return None
        if entry["type"] != "blob" or entry["mode"] not in ("100644", "100755") or entry.get("size", 0) > LIMIT:
            raise ValueError(f"Not a regular file under 8 MiB: {name}")
        sha = entry["sha"]
        if sha not in self.blobs:
            blob = self.api.request("GET", self.base + "/git/blobs/" + sha)
            if blob.get("encoding") != "base64" or blob.get("size", 0) > LIMIT:
                raise ValueError(f"Unsupported blob: {name}")
            self.blobs[sha] = base64.b64decode(blob["content"])
            if len(self.blobs[sha]) > LIMIT:
                raise ValueError(f"Oversized blob: {name}")
        return self.blobs[sha]

    def files(self, prefix):
        entry = self.entry(prefix.rstrip("/"))
        if entry is None:
            return []
        if entry["type"] != "tree":
            raise ValueError(f"Not a template directory: {prefix}")
        result = []
        def visit(tree, directory):
            for name, item in self.tree_items(tree).items():
                if name == "__pycache__" or name.endswith((".pyc", ".pyo")):
                    continue
                path = directory + name
                valid_path(path)
                if item["type"] == "tree":
                    visit(item["sha"], path + "/")
                else:
                    result.append(path)
                    if len(result) > 1000:
                        raise ValueError("Too many template files")
        visit(entry["sha"], prefix)
        return sorted(result)


def initial_snapshot(api, target):
    for commit in api.pages(target.base + "/commits?sha=" + target.revision):
        if not commit["parents"]:
            return GitSnapshot(api, target.repository, commit["sha"])
    raise ValueError("Could not establish the initial project baseline")


def deliver(api, target, result, default_branch, delivery):
    if result["conflicts"]:
        raise ValueError("Conflicting shared files: " + ", ".join(result["conflicts"]))
    if delivery == "plan" or not result["changes"]:
        return None
    entries = []
    for name, data in sorted(result["changes"].items()):
        if name != LOCK and not allowed(name, name in BLOCKS):
            raise ValueError(f"Refusing protected path: {name}")
        old = target.entry(name)
        sha = None
        if data is not None:
            sha = api.request("POST", target.base + "/git/blobs", {"content": base64.b64encode(data).decode(), "encoding": "base64"})["sha"]
        entries.append({"path": name, "mode": old["mode"] if old else "100644", "type": "blob", "sha": sha})
    tree = api.request("POST", target.base + "/git/trees", {"base_tree": target.tree, "tree": entries})["sha"]
    title = "Sync shared project template"
    commit = api.request("POST", target.base + "/git/commits", {
        "message": title + "\n\nTemplate: " + str(result["repository"]) + "@" + str(result["revision"]),
        "tree": tree, "parents": [target.revision]})["sha"]
    if delivery == "commit":
        # A concurrent branch update rejects this non-fast-forward write. Never force.
        api.request("PATCH", target.base + "/git/refs/heads/" + quote(default_branch, safe=""), {"sha": commit, "force": False})
        return f"https://github.com/{target.repository}/commit/{commit}"
    branch = "template-sync/" + str(result["revision"])[:12] + "-" + target.revision[:12]
    reference = api.request("GET", target.base + "/git/ref/heads/" + quote(branch, safe=""), missing=True)
    if reference is not None:
        existing = api.request("GET", target.base + "/git/commits/" + reference["object"]["sha"])
        if existing["tree"]["sha"] != tree:
            raise ValueError("Existing sync branch has independent changes; it was left untouched")
    else:
        api.request("POST", target.base + "/git/refs", {"ref": "refs/heads/" + branch, "sha": commit})
    owner = target.repository.split("/")[0]
    prs = api.request("GET", target.base + "/pulls?state=open&head=" + quote(owner + ":" + branch, safe="") + "&base=" + quote(default_branch, safe=""))
    if prs:
        return prs[0]["html_url"]
    paths = "\n".join("- `" + name + "`" for name in sorted(result["changes"]))
    body = f"Updates shared tools/settings from `{result['repository']}@{result['revision']}`.\n\nProject content is preserved.\n\n{paths}"
    return api.request("POST", target.base + "/pulls", {"title": title, "head": branch, "base": default_branch, "body": body})["html_url"]


def sync_repository(api, repository, template=None, ref=None, delivery="plan", source=None):
    repository_name(repository)
    metadata = api.request("GET", "/repos/" + repository)
    if metadata.get("archived") or metadata.get("disabled"):
        raise ValueError("Repository is archived or disabled")
    target = GitSnapshot(api, repository, metadata["default_branch"])
    project = json.loads(target.read("project.json") or b"{}")
    lock = json.loads(target.read(LOCK) or b"{}")
    native = (metadata.get("template_repository") or {}).get("full_name")
    template = template or project.get("template", {}).get("repository") or lock.get("repository") or native
    if not template:
        raise ValueError("Set project.json template.repository or create the project from a GitHub template")
    repository_name(template)
    if template.lower() == repository.lower():
        raise ValueError("Template cannot synchronize itself; use Sync all projects")
    if source is None:
        template_info = api.request("GET", "/repos/" + template)
        ref = ref or project.get("template", {}).get("ref") or template_info["default_branch"]
        source = GitSnapshot(api, template, ref)
    initial = initial_snapshot(api, target) if native and native.lower() == template.lower() and not lock.get("revision") else None
    result = plan(source, target, template, source.revision, initial)
    url = deliver(api, target, result, metadata["default_branch"], delivery)
    return {"target": repository, "delivery": delivery, "url": url, **report(result)}


def linked(api, repository, template, metadata=None, allow_lock=True):
    info = metadata or api.request("GET", "/repos/" + repository)
    if repository.lower() == template.lower() or info.get("archived") or info.get("disabled") or info.get("fork"):
        return False
    native = (info.get("template_repository") or {}).get("full_name", "")
    if native.lower() == template.lower():
        return True
    if not allow_lock:
        return False
    snapshot = GitSnapshot(api, repository, info["default_branch"])
    lock = json.loads(snapshot.read(LOCK) or b"{}")
    return str(lock.get("repository") or "").lower() == template.lower()


def sync_all(api, template, ref=None, delivery="plan"):
    repository_name(template)
    info = api.request("GET", "/repos/" + template)
    if not info.get("is_template"):
        raise ValueError("Sync all projects must run from a repository marked as Template repository")
    source = GitSnapshot(api, template, ref or info["default_branch"])
    config = json.loads(source.read(".template/targets.json") or b"{}")
    if config.get("schemaVersion") != 1:
        raise ValueError("Invalid .template/targets.json")
    targets = set(repository_name(name) for name in config.get("repositories", []))
    failures = []
    if config.get("autoDiscover", True):
        owner = info["owner"]["login"]
        path = "/orgs/" + owner + "/repos" if info["owner"]["type"] == "Organization" else "/user/repos?affiliation=owner"
        for item in api.pages(path):
            if item["owner"]["login"].lower() != owner.lower() or item["full_name"].lower() == template.lower() or item.get("archived") or item.get("disabled") or item.get("fork"):
                continue
            try:
                # Repository lists may omit template_repository; read full metadata.
                if linked(api, item["full_name"], template, allow_lock=False):
                    targets.add(item["full_name"])
            except (ValueError, RuntimeError) as error:
                failures.append({"target": item["full_name"], "error": str(error)})
    results = failures
    for name in sorted(targets):
        try:
            if not linked(api, name, template):
                raise ValueError("Repository is not linked to this template")
            results.append(sync_repository(api, name, template, source.revision, delivery, source=source))
        except (ValueError, RuntimeError) as error:
            results.append({"target": name, "error": str(error)})
    return {"template": template, "revision": source.revision, "results": results,
            "failed": any("error" in item for item in results)}


def save_report(value, path):
    if path:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(encode(value))
    print(json.dumps(value, ensure_ascii=False, indent=2))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write("## Template synchronization\n\n```json\n" + json.dumps(value, ensure_ascii=False, indent=2) + "\n```\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    stamp = sub.add_parser("stamp", help="Refresh the seed baseline before publishing the template")
    stamp.add_argument("--root", type=Path, default=ROOT)
    local = sub.add_parser("local", help="Compare with another local template checkout; no network")
    local.add_argument("--source", type=Path, required=True)
    local.add_argument("--root", type=Path, default=ROOT)
    local.add_argument("--apply", action="store_true")
    local.add_argument("--report")
    for command in ("github", "all"):
        remote = sub.add_parser(command)
        remote.add_argument("--repository" if command == "github" else "--template", required=True)
        if command == "github":
            remote.add_argument("--template")
        remote.add_argument("--ref")
        remote.add_argument("--delivery", choices=("plan", "pull-request", "commit"), default="plan")
        remote.add_argument("--report", default="build/template-sync/report.json")
    args = parser.parse_args()
    if args.command == "stamp":
        root = args.root.resolve()
        path = local_path(root, LOCK)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(encode(baseline(LocalSnapshot(root))))
        print("Refreshed template seed baseline.")
        return 0
    if args.command == "local":
        if args.root.resolve() == args.source.resolve():
            raise ValueError("Choose separate source and destination folders")
        target = LocalSnapshot(args.root)
        old_lock = json.loads(target.read(LOCK) or b"{}")
        result = plan(LocalSnapshot(args.source), target, old_lock.get("repository"), old_lock.get("revision"))
        if args.apply:
            apply_local(args.root, result)
        save_report(report(result), args.report)
        return 1 if result["conflicts"] else 0
    try:
        api = GitHub(os.environ.get("TEMPLATE_SYNC_TOKEN"))
        value = sync_repository(api, args.repository, args.template, args.ref, args.delivery) if args.command == "github" else sync_all(api, args.template, args.ref, args.delivery)
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        save_report({"failed": True, "error": str(error)}, args.report)
        return 1
    save_report(value, args.report)
    return 1 if value.get("failed") or value.get("conflicts") else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
