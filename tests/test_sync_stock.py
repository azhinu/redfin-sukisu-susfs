"""Focused tests for isolated, pinned dependency staging."""

import contextlib
import importlib.util
import io
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock

SCRIPT = (pathlib.Path(__file__).resolve().parents[1] / "scripts").joinpath(
    "sync-stock.py"
)
SPEC = importlib.util.spec_from_file_location("sync_stock", SCRIPT)
sync_stock = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sync_stock)


class SyncStockTest(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.repo = pathlib.Path(self.tempdir.name)
        (self.repo / ".git" / "modules" / "kernel").mkdir(parents=True)
        (self.repo / "deps" / "kernel" / ".git").mkdir(parents=True)
        self.old_repo = sync_stock.REPO
        sync_stock.REPO = self.repo
        self.addCleanup(setattr, sync_stock, "REPO", self.old_repo)

    def test_repository_prefers_object_store_over_dirty_checkout(self):
        self.assertEqual(
            sync_stock.repository("kernel"), self.repo / ".git" / "modules" / "kernel"
        )

    def test_complete_tag_history_is_preserved_and_shallow_input_is_rejected(self):
        source = self.repo / "history"

        def git(*args):
            return subprocess.check_output(
                ["git", "-C", str(source), *args], text=True
            ).strip()

        subprocess.run(["git", "init", "-q", str(source)], check=True)
        for _ in range(2):
            git(
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.invalid",
                "commit",
                "--allow-empty",
                "-qm",
                "Version history",
            )
        git(
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "tag",
            "-a",
            "v3.0.0",
            "-m",
            "Release tag",
        )
        record = {
            "name": "sukisu",
            "path": "sources/sukisu",
            "revision": git("rev-parse", "HEAD"),
            "upstream_ref": "refs/tags/v3.0.0",
            "full_history": True,
        }
        root = (self.repo / "stage").resolve()
        with contextlib.redirect_stdout(io.StringIO()):
            sync_stock.stage(record, root, source=source)
        target = root / record["path"]
        self.assertFalse((target / ".git/shallow").exists())
        self.assertEqual(
            subprocess.check_output(
                ["git", "-C", str(target), "rev-list", "--count", "v3.0.0"], text=True
            ).strip(),
            "2",
        )
        self.assertEqual(
            subprocess.check_output(
                ["git", "-C", str(target), "rev-parse", "v3.0.0"], text=True
            ).strip(),
            git("rev-parse", "v3.0.0"),
        )
        (target / "preserve").write_text("Existing build tree")
        (source / ".git/shallow").write_text(record["revision"] + "\n")
        with self.assertRaisesRegex(ValueError, "full tag history"):
            sync_stock.stage(record, root, source=source)
        self.assertEqual((target / "preserve").read_text(), "Existing build tree")

    def test_partial_source_stages_the_pin_without_copying_local_edits(self):
        source = (self.repo / "source").resolve()
        subprocess.run(["git", "init", "-q", str(source)], check=True)
        (source / "payload").write_text("committed\n")
        subprocess.run(["git", "-C", str(source), "add", "payload"], check=True)
        subprocess.run(
            [
                "git",
                "-C",
                str(source),
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@localhost",
                "commit",
                "-qm",
                "Source",
            ],
            check=True,
        )
        revision = subprocess.check_output(
            ["git", "-C", str(source), "rev-parse", "HEAD"], text=True
        ).strip()
        commit = subprocess.check_output(
            ["git", "-C", str(source), "cat-file", "commit", revision], text=True
        )
        # Simulate an archive-hydrated partial repository with absent history.
        commit = commit.replace("\nauthor ", "\nparent " + "a" * 40 + "\nauthor ", 1)
        revision = subprocess.check_output(
            ["git", "-C", str(source), "hash-object", "-t", "commit", "-w", "--stdin"],
            input=commit,
            text=True,
        ).strip()
        subprocess.run(
            ["git", "-C", str(source), "config", "extensions.partialClone", "origin"],
            check=True,
        )
        (source / "payload").write_text("local edits\n")
        record = {
            "name": "sukisu",
            "path": "sources/sukisu",
            "revision": revision,
            "upstream_ref": "refs/tags/v3.0.0",
        }
        subprocess.run(
            ["git", "-C", str(source), "tag", "v3.0.0", revision], check=True
        )
        root = (self.repo / "stage").resolve()
        with mock.patch.object(
            sync_stock, "repository", return_value=source
        ), contextlib.redirect_stdout(io.StringIO()):
            sync_stock.stage(record, root)
        target = root / record["path"]
        epoch = subprocess.check_output(
            ["git", "-C", str(target), "log", "-1", "--format=%ct"], text=True
        ).strip()
        self.assertTrue(epoch.isdecimal())
        self.assertEqual((target / "payload").read_text(), "committed\n")
        self.assertEqual((source / "payload").read_text(), "local edits\n")
        self.assertEqual(
            (target / ".git/objects/info/alternates").read_text().strip(),
            str(source / ".git/objects"),
        )
        self.assertEqual(
            subprocess.check_output(
                ["git", "-C", str(target), "rev-parse", "refs/tags/v3.0.0"], text=True
            ).strip(),
            revision,
        )

    def test_validate_uses_pinned_object_and_only_warns_about_dirty_checkout(self):
        revision = "a" * 40
        record = {
            "name": "kernel",
            "path": "kernel/google_redbull",
            "revision": revision,
            "repository": "https://example.invalid/kernel.git",
        }
        object_store = self.repo / ".git" / "modules" / "kernel"

        def fake_run(*args):
            if args[3:5] == ("ls-files", "--stage"):
                return f"160000 {revision} 0\tdeps/kernel"
            if "cat-file" in args:
                self.assertEqual(args[1], f"--git-dir={object_store}")
                self.assertEqual(args[-1], f"{revision}^{{commit}}")
                return ""
            if "status" in args:
                self.assertIn(str(self.repo / "deps" / "kernel"), args)
                return " M locally-changed-file"
            self.fail(f"Unexpected command: {args}")

        modules = {"kernel": {"path": "deps/kernel", "url": record["repository"]}}
        stderr = io.StringIO()
        with mock.patch.object(
            sync_stock, "submodules", return_value=modules
        ), mock.patch.object(
            sync_stock, "run", side_effect=fake_run
        ), contextlib.redirect_stderr(
            stderr
        ):
            sync_stock.validate([record])

        self.assertIn(
            "worktree has local changes and is excluded from staging", stderr.getvalue()
        )

    def test_clear_stage_root_removes_manifest_managed_targets(self):
        root = self.repo / "stock"
        target = root / "build"
        target.mkdir(parents=True)
        (target / "stale-file").write_text("stale\n")
        (root / "source-lock.json").write_text("{}\n")

        sync_stock.clear_stage_root([{"path": "build"}], root)

        self.assertFalse(target.exists())
        self.assertFalse((root / "source-lock.json").exists())

    def test_evolution_does_not_duplicate_the_stock_kernel_and_techpacks(self):
        records = [
            {"path": "private/msm-google"},
            {"path": "private/msm-google/techpack/audio"},
            {"path": "sources/sukisu"},
            {"path": "prebuilts/clang"},
        ]
        self.assertEqual(
            sync_stock.records_for_target(records, "evolution"), records[2:]
        )
        self.assertEqual(sync_stock.records_for_target(records, "stock"), records)

    def test_sukisu_branch_is_rejected_before_git_access(self):
        record = {
            "name": "sukisu",
            "path": "sources/sukisu",
            "revision": "a" * 40,
            "repository": "https://example.invalid/sukisu.git",
            "upstream_ref": "refs/heads/main",
        }
        with mock.patch.object(
            sync_stock, "submodules", return_value={}
        ), mock.patch.object(sync_stock, "run") as run:
            with self.assertRaisesRegex(ValueError, "release tag"):
                sync_stock.validate([record])
        run.assert_not_called()

    def test_sparse_paths_cannot_escape_the_checkout(self):
        record = {
            "name": "kernel",
            "path": "private/kernel",
            "revision": "a" * 40,
            "repository": "https://example.invalid/kernel.git",
        }
        with mock.patch.object(sync_stock, "submodules", return_value={}):
            for paths in (["../outside"], ["/absolute"], [".git"], "not-a-list"):
                with self.subTest(paths=paths), self.assertRaisesRegex(
                    ValueError, "sparse"
                ):
                    sync_stock.validate([dict(record, sparse_paths=paths)])

    def test_stage_uses_the_manifest_compiler_directory(self):
        record = {
            "name": "clang",
            "path": "prebuilts/clang",
            "revision": "b" * 40,
            "sparse_paths": ["clang-r574158"],
        }
        with mock.patch.object(
            sync_stock, "repository", return_value=self.repo / "objects"
        ), mock.patch.object(
            sync_stock, "run", return_value=str((self.repo / "objects").resolve())
        ) as run, contextlib.redirect_stdout(
            io.StringIO()
        ):
            sync_stock.stage(record, (self.repo / "stage").resolve())
        self.assertIn(
            mock.call(
                "git",
                "-C",
                str((self.repo / "stage/prebuilts/clang").resolve()),
                "sparse-checkout",
                "set",
                "clang-r574158",
            ),
            run.call_args_list,
        )
        self.assertFalse(
            any(
                "clone" in call.args or "fetch" in call.args
                for call in run.call_args_list
            )
        )
        alternates = self.repo / "stage/prebuilts/clang/.git/objects/info/alternates"
        self.assertEqual(
            alternates.read_text().strip(), str((self.repo / "objects").resolve())
        )


if __name__ == "__main__":
    unittest.main()
