"""Offline tests of merge decisions, protected content and GitHub delivery."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
import base64
import json
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sync


class TemplateMerge(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.source, self.target = self.directory / "template", self.directory / "project"
        self.source.mkdir()
        for name in ("README.md", "README_RU.md"):
            start, end = sync.BLOCKS[name]
            self.write(self.source, name, f"Template title\n\n{start}\nShared guide v1\n{end}\n")
        start, end = sync.BLOCKS[".gitignore"]
        self.write(self.source, ".gitignore", f"# Local ignores\n{start}\n/build/\n{end}\n")
        self.write(self.source, "tooling/articles/build.py", "version = 1\n")
        self.write(self.source, ".github/workflows/publish.yml", "name: Original\n")
        self.write(self.source, sync.MANIFEST, sync.encode({
            "schemaVersion": 1, "files": [sync.MANIFEST],
            "trees": ["tooling/", ".github/workflows/"],
            "blocks": [{"path": name, "start": markers[0], "end": markers[1]} for name, markers in sync.BLOCKS.items()]}))
        self.write(self.source, sync.LOCK, sync.encode(sync.baseline(sync.LocalSnapshot(self.source))))
        shutil.copytree(self.source, self.target)
        self.write(self.target, "firmware/src/main.c", "// My firmware\n")
        self.write(self.target, "hardware/pcb/board.kicad_pcb", "(kicad_pcb)\n")
        self.write(self.target, "project.json", '{"name":"My project"}\n')
        self.write(self.target, "LICENSE", "Project-specific license\n")

    @staticmethod
    def write(root, name, content):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode() if isinstance(content, str) else content)

    def plan(self, **kwargs):
        return sync.plan(sync.LocalSnapshot(self.source), sync.LocalSnapshot(self.target), **kwargs)

    def test_update_add_delete_and_keep_project_content(self):
        self.write(self.source, "tooling/articles/build.py", "version = 2\n")
        self.write(self.source, "tooling/articles/new.py", "new = True\n")
        (self.source / ".github/workflows/publish.yml").unlink()
        result = self.plan()
        self.assertFalse(result["conflicts"])
        self.assertIsNone(result["changes"][".github/workflows/publish.yml"])
        sync.apply_local(self.target, result)
        self.assertEqual((self.target / "tooling/articles/build.py").read_text(), "version = 2\n")
        self.assertFalse((self.target / ".github/workflows/publish.yml").exists())
        for name in ("firmware/src/main.c", "hardware/pcb/board.kicad_pcb", "project.json", "LICENSE"):
            self.assertTrue((self.target / name).exists())
        self.assertTrue(list((self.target / "build/template-sync").glob("*/before.json")))
        self.assertFalse(self.plan()["changes"], "Repeated sync must be idempotent")

    def test_both_sides_edited_means_no_partial_writes(self):
        self.write(self.source, "tooling/articles/build.py", "upstream = True\n")
        self.write(self.target, "tooling/articles/build.py", "local = True\n")
        self.write(self.source, "tooling/new.py", "new = True\n")
        result = self.plan()
        self.assertEqual(result["conflicts"], ["tooling/articles/build.py"])
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            sync.apply_local(self.target, result)
        self.assertFalse((self.target / "tooling/new.py").exists())
        self.assertEqual((self.target / "tooling/articles/build.py").read_text(), "local = True\n")

    def test_local_customization_survives_unchanged_upstream(self):
        self.write(self.target, "tooling/articles/build.py", "custom = True\n")
        result = self.plan()
        self.assertIn("tooling/articles/build.py", result["preserved"])
        self.assertNotIn("tooling/articles/build.py", result["changes"])

    def test_readme_and_gitignore_keep_project_sections(self):
        for name in sync.BLOCKS:
            target = self.target / name
            target.write_text("Project-specific introduction\n" + target.read_text() + "\nProject-specific ending\n")
            source = self.source / name
            source.write_text(source.read_text().replace("Shared guide v1", "Shared guide v2").replace("/build/", "/build/\n/cache/"))
        sync.apply_local(self.target, self.plan())
        for name in sync.BLOCKS:
            text = (self.target / name).read_text()
            self.assertTrue(text.startswith("Project-specific introduction"))
            self.assertTrue(text.endswith("Project-specific ending\n"))
        self.assertIn("Shared guide v2", (self.target / "README.md").read_text())

    def test_crlf_checkout_is_not_a_conflict(self):
        path = self.target / "tooling/articles/build.py"
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        self.write(self.source, "tooling/articles/build.py", "version = 2\n")
        result = self.plan()
        self.assertFalse(result["conflicts"])
        self.assertEqual(result["changes"]["tooling/articles/build.py"], b"version = 2\n")

    def test_conflicting_new_file_is_not_overwritten(self):
        self.write(self.source, "tooling/new.py", "source\n")
        self.write(self.target, "tooling/new.py", "project\n")
        self.assertIn("tooling/new.py", self.plan()["conflicts"])

    def test_local_deletion_is_preserved_until_upstream_also_changes(self):
        (self.target / "tooling/articles/build.py").unlink()
        self.assertIn("tooling/articles/build.py", self.plan()["preserved"])
        self.write(self.source, "tooling/articles/build.py", "changed\n")
        self.assertIn("tooling/articles/build.py", self.plan()["conflicts"])

    def test_manifest_cannot_claim_project_files(self):
        for name in ("firmware/src/main.c", "docs/articles/example/en.tex", "LICENSE", "project.json", ".env.local", "../outside", "tooling/../firmware/main.c"):
            with self.subTest(name=name):
                data = {"schemaVersion": 1, "files": [sync.MANIFEST, name]}
                self.write(self.source, sync.MANIFEST, sync.encode(data))
                with self.assertRaises(ValueError):
                    self.plan()

    def test_duplicate_or_malformed_block_is_rejected(self):
        path = self.target / "README.md"
        path.write_text(path.read_text() + sync.BLOCKS["README.md"][0])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.plan()

    def test_changed_file_after_planning_is_not_overwritten(self):
        self.write(self.source, "tooling/articles/build.py", "version = 2\n")
        result = self.plan()
        self.write(self.target, "tooling/articles/build.py", "another edit\n")
        with self.assertRaisesRegex(ValueError, "changed during"):
            sync.apply_local(self.target, result)
        self.assertEqual((self.target / "tooling/articles/build.py").read_text(), "another edit\n")

    def test_failed_write_rolls_back_preceding_changes(self):
        self.write(self.source, "tooling/articles/build.py", "version = 2\n")
        self.write(self.source, "tooling/new.py", "new\n")
        original = (self.target / "tooling/articles/build.py").read_bytes()
        replace = Path.replace
        def failing_replace(path, destination):
            if Path(destination).name == "new.py":
                raise OSError("Simulated disk error")
            return replace(path, destination)
        with patch.object(Path, "replace", failing_replace), self.assertRaisesRegex(OSError, "disk error"):
            sync.apply_local(self.target, self.plan())
        self.assertEqual((self.target / "tooling/articles/build.py").read_bytes(), original)

    def test_generated_repository_uses_initial_contents_as_baseline(self):
        self.write(self.source, "tooling/articles/build.py", "version = 2\n")
        # The seed lock predates the template's current version.
        initial = self.directory / "initial"
        shutil.copytree(self.source, initial)
        self.write(self.target, "tooling/articles/build.py", "version = 2\n")
        self.write(self.source, "tooling/articles/build.py", "version = 3\n")
        result = self.plan(repository="owner/template", revision="abc123", initial=sync.LocalSnapshot(initial))
        self.assertFalse(result["conflicts"])
        self.assertEqual(result["changes"]["tooling/articles/build.py"], b"version = 3\n")

    def test_foreign_template_cannot_replace_link(self):
        lock = json.loads((self.target / sync.LOCK).read_bytes())
        lock["repository"] = "owner/original"
        self.write(self.target, sync.LOCK, sync.encode(lock))
        with self.assertRaisesRegex(ValueError, "different template"):
            self.plan(repository="owner/other")

    def test_linked_paths_rejected_when_supported(self):
        outside = self.directory / "outside.py"
        outside.write_text("private\n")
        path = self.source / "tooling/linked.py"
        try:
            path.symlink_to(outside)
        except OSError:
            self.skipTest("Windows does not grant symlink creation here")
        with self.assertRaisesRegex(ValueError, "linked"):
            self.plan()


class GitHubDelivery(unittest.TestCase):
    def setUp(self):
        self.api = Mock()
        self.target = Mock(base="/repos/owner/project", repository="owner/project", revision="a" * 40, tree="base-tree")
        self.target.entry.return_value = {"mode": "100644"}
        self.result = {"conflicts": [], "changes": {"tooling/build.py": b"new", sync.LOCK: b"{}"},
                       "repository": "owner/template", "revision": "b" * 40}
        self.calls = []
        def request(method, path, data=None, **kwargs):
            self.calls.append((method, path, data))
            if path.endswith("/git/blobs"):
                return {"sha": "blob"}
            if path.endswith("/git/trees"):
                return {"sha": "new-tree"}
            if path.endswith("/git/commits"):
                return {"sha": "new-commit"}
            if method == "GET" and "/git/ref/" in path:
                return None
            if method == "GET" and "/pulls?" in path:
                return []
            if path.endswith("/pulls"):
                return {"html_url": "https://github.com/owner/project/pull/1"}
            return {}
        self.api.request.side_effect = request

    def test_plan_and_conflicts_do_not_write_to_github(self):
        self.assertIsNone(sync.deliver(self.api, self.target, self.result, "main", "plan"))
        self.api.request.assert_not_called()
        self.result["conflicts"] = ["tooling/build.py"]
        with self.assertRaises(ValueError):
            sync.deliver(self.api, self.target, self.result, "main", "commit")
        self.api.request.assert_not_called()

    def test_commit_uses_base_tree_parent_and_non_force_update(self):
        sync.deliver(self.api, self.target, self.result, "master", "commit")
        tree = next(data for method, path, data in self.calls if path.endswith("/git/trees"))
        self.assertEqual(tree["base_tree"], "base-tree")
        self.assertEqual({entry["path"] for entry in tree["tree"]}, set(self.result["changes"]))
        commit = next(data for method, path, data in self.calls if path.endswith("/git/commits"))
        self.assertEqual(commit["parents"], ["a" * 40])
        self.assertEqual(self.calls[-1], ("PATCH", "/repos/owner/project/git/refs/heads/master", {"sha": "new-commit", "force": False}))

    def test_pr_updates_separate_branch_and_keeps_default_branch(self):
        url = sync.deliver(self.api, self.target, self.result, "main", "pull-request")
        self.assertTrue(url.endswith("/pull/1"))
        self.assertFalse(any(method == "PATCH" for method, _, _ in self.calls))
        body = next(data for method, path, data in self.calls if path.endswith("/pulls"))
        self.assertEqual(body["base"], "main")
        self.assertTrue(body["head"].startswith("template-sync/"))

    def test_concurrent_default_branch_update_is_not_forced(self):
        original = self.api.request.side_effect
        def reject(method, path, data=None, **kwargs):
            if method == "PATCH":
                raise RuntimeError("GitHub: HTTP 422")
            return original(method, path, data, **kwargs)
        self.api.request.side_effect = reject
        with self.assertRaisesRegex(RuntimeError, "422"):
            sync.deliver(self.api, self.target, self.result, "main", "commit")
        self.assertEqual(sum(method == "PATCH" for method, _, _ in self.calls), 0)

    def test_existing_modified_sync_branch_is_left_untouched(self):
        original = self.api.request.side_effect
        def modified(method, path, data=None, **kwargs):
            if method == "GET" and "/git/ref/" in path:
                return {"object": {"sha": "other-commit"}}
            if path.endswith("/git/commits/other-commit"):
                return {"tree": {"sha": "independent-tree"}}
            return original(method, path, data, **kwargs)
        self.api.request.side_effect = modified
        with self.assertRaisesRegex(ValueError, "independent changes"):
            sync.deliver(self.api, self.target, self.result, "main", "pull-request")
        self.assertFalse(any(path.endswith("/pulls") for _, path, _ in self.calls))

    def test_broadcast_requires_actual_template(self):
        self.api.request.side_effect = None
        self.api.request.return_value = {"is_template": False}
        with self.assertRaisesRegex(ValueError, "Template repository"):
            sync.sync_all(self.api, "owner/template")
        self.api.request.assert_called_once_with("GET", "/repos/owner/template")

    def test_broadcast_continues_after_one_project_fails(self):
        self.api.request.side_effect = None
        self.api.request.return_value = {"is_template": True, "default_branch": "main", "owner": {"login": "owner", "type": "User"}}
        snapshot = Mock(revision="b" * 40)
        snapshot.read.return_value = sync.encode({"schemaVersion": 1, "autoDiscover": False, "repositories": ["owner/first", "owner/second"]})
        with patch.object(sync, "GitSnapshot", return_value=snapshot), patch.object(sync, "linked", return_value=True), patch.object(sync, "sync_repository", side_effect=[ValueError("Conflict"), {"target": "owner/second"}]):
            result = sync.sync_all(self.api, "owner/template")
        self.assertTrue(result["failed"])
        self.assertIn("error", result["results"][0])
        self.assertEqual(result["results"][1]["target"], "owner/second")

    def test_blob_api_supports_files_larger_than_contents_api_limit(self):
        data = b"x" * (1024 * 1024 + 1)
        self.api.request.side_effect = None
        self.api.request.side_effect = [
            {"sha": "commit", "commit": {"tree": {"sha": "tree"}}},
            {"tree": [{"path": "file.js", "type": "blob", "mode": "100644", "sha": "blob", "size": len(data)}]},
            {"encoding": "base64", "size": len(data), "content": base64.b64encode(data).decode()},
        ]
        snapshot = sync.GitSnapshot(self.api, "owner/template", "main")
        self.assertEqual(snapshot.read("file.js"), data)


if __name__ == "__main__":
    unittest.main()
