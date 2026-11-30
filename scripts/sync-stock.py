#!/usr/bin/env python3
"""Stage pinned, local submodules into an isolated writable build tree."""

import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parents[1]
DEPENDENCIES_FILE = REPO / "configs/dependencies.json"
GIT_ENV = dict(
    os.environ, GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="file"
)


def run(*args):
    """Run a local Git command without network fallback or optional writes."""
    return subprocess.check_output(args, text=True, env=GIT_ENV).strip()


def repository(name):
    """Return the canonical submodule object store, falling back to its checkout."""
    git_dir = REPO / ".git" / "modules" / name
    if git_dir.is_dir():
        return git_dir

    checkout = REPO / "deps" / name
    if (checkout / ".git").exists():
        return checkout
    raise ValueError(f"Dependency is not initialized: {name}")


def git_command(source, *args):
    """Build a Git command for either a worktree or a submodule object store."""
    if source.is_relative_to(REPO / ".git" / "modules"):
        return ("git", f"--git-dir={source}", *args)
    return ("git", "-C", str(source), *args)


def submodules():
    """Read path and URL pairs from the repository's declared git submodules."""
    output = run(
        "git",
        "-C",
        str(REPO),
        "config",
        "-f",
        ".gitmodules",
        "--get-regexp",
        r"^submodule\..*\.(path|url)$",
    )
    modules = {}
    for line in output.splitlines():
        key, value = line.split(maxsplit=1)
        match = re.fullmatch(r"submodule\.([^.]+)\.(path|url)", key)
        if not match:
            raise ValueError(f"Invalid .gitmodules entry: {key}")
        name, field = match.groups()
        if field in modules.setdefault(name, {}):
            raise ValueError(f"Duplicate .gitmodules field: {key}")
        modules[name][field] = value
    return modules


def require_full_history(source, revision):
    if run(*git_command(source, "rev-parse", "--is-shallow-repository")) != "false":
        raise ValueError(
            "SukiSU versioning requires full tag history; run --fetch-history first."
        )
    run(*git_command(source, "rev-list", "--count", revision))


def validate(records, check_history=True):
    """Check manifest, gitlinks, module URLs, and pinned local object stores."""
    modules = submodules()
    names, paths = set(), set()
    for record in records:
        try:
            name, path, revision, url = (
                record[key] for key in ("name", "path", "revision", "repository")
            )
        except (KeyError, TypeError) as error:
            raise ValueError(f"Incomplete dependency record: {record}") from error

        if (
            not isinstance(name, str)
            or not isinstance(url, str)
            or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name)
            or not re.fullmatch(r"[0-9a-f]{40}", revision)
            or not isinstance(path, str)
            or pathlib.PurePosixPath(path).is_absolute()
            or any(part in ("", ".", "..") for part in path.split("/"))
            or path.split("/")[0] in ("reference", "source-lock.json")
            or name in names
            or path in paths
        ):
            raise ValueError(f"Invalid or duplicate dependency: {record}")
        names.add(name)
        paths.add(path)

        sparse = record.get("sparse_paths", [])
        if not isinstance(record.get("full_history", False), bool):
            raise ValueError(f"Invalid history requirement: {name}")
        if not isinstance(sparse, list) or any(
            not isinstance(entry, str)
            or pathlib.PurePosixPath(entry).is_absolute()
            or any(part in ("", ".", "..", ".git") for part in entry.split("/"))
            for entry in sparse
        ):
            raise ValueError(f"Invalid sparse paths: {name}")
        ref = record.get("upstream_ref")
        if name == "sukisu" and (
            not isinstance(ref, str)
            or not re.fullmatch(r"refs/tags/v[0-9]+(?:\.[0-9]+)+", ref)
        ):
            raise ValueError("SukiSU must be pinned to a release tag.")

        module = modules.get(name)
        if module != {"path": f"deps/{name}", "url": url}:
            raise ValueError(f".gitmodules entry does not match manifest: {name}")
        source = repository(name)
        link = run("git", "-C", str(REPO), "ls-files", "--stage", "--", f"deps/{name}")
        if link.split()[:3] != ["160000", revision, "0"]:
            raise ValueError(f"Dependency gitlink mismatch: {name}")

        try:
            run(*git_command(source, "cat-file", "-e", f"{revision}^{{commit}}"))
        except subprocess.CalledProcessError as error:
            raise ValueError(f"Dependency revision is unavailable: {name}") from error
        if name == "sukisu" and check_history:
            tagged = run(*git_command(source, "rev-parse", f"{ref}^{{commit}}"))
            if tagged != revision:
                raise ValueError("SukiSU release tag does not match pinned revision.")
        if record.get("full_history") and check_history:
            require_full_history(source, record["revision"])

        checkout = REPO / "deps" / name
        if (checkout / ".git").exists():
            dirty = run(
                "git",
                "-C",
                str(checkout),
                "status",
                "--porcelain",
                "--untracked-files=all",
            )
            if dirty:
                print(
                    f"Dependency worktree has local changes and is excluded from "
                    f"staging: {name}.",
                    file=sys.stderr,
                    flush=True,
                )

    if names != set(modules):
        missing = sorted(set(modules) - names)
        undeclared = sorted(names - set(modules))
        raise ValueError(
            f"Submodule manifest mismatch: unused={missing}, unknown={undeclared}"
        )


def fetch_history(records):
    """Fetch required version history explicitly, before offline staging."""
    for record in records:
        if not record.get("full_history"):
            continue
        source = repository(record["name"])
        shallow = run(*git_command(source, "rev-parse", "--is-shallow-repository"))
        tag = subprocess.run(
            git_command(source, "rev-parse", "--verify", record["upstream_ref"]),
            capture_output=True,
            env=GIT_ENV,
        )
        if shallow == "false" and tag.returncode == 0:
            continue
        subprocess.run(
            git_command(
                source,
                "fetch",
                "--no-tags",
                "--filter=blob:none",
                *(["--unshallow"] if shallow == "true" else []),
                record["repository"],
                record["upstream_ref"] + ":" + record["upstream_ref"],
            ),
            check=True,
        )


def stage(record, root, source=None):
    """Materialize a pinned Git tree without copying the source worktree."""
    source = repository(record["name"]) if source is None else source
    if record.get("full_history"):
        require_full_history(source, record["revision"])
    target = root / record["path"]
    if target.is_symlink():
        raise ValueError(f"Dependency destination is a symlink: {target}")
    if not target.resolve().is_relative_to(root):
        raise ValueError(f"Dependency destination escapes staging root: {target}")
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)

    # Git disables local clone optimizations for partial repositories. Even
    # --shared can then fetch the full history and all compiler versions.
    # Attach the local object store explicitly and materialize only the pin.
    objects = run(
        *git_command(
            source, "rev-parse", "--path-format=absolute", "--git-path", "objects"
        )
    )
    if not pathlib.Path(objects).is_absolute() or "\n" in objects:
        raise ValueError(f"Invalid dependency object directory: {objects}")
    run("git", "init", "--quiet", str(target))
    alternates = target / ".git/objects/info/alternates"
    alternates.parent.mkdir(parents=True, exist_ok=True)
    alternates.write_text(objects + "\n")
    # Alternates share objects, not the source repository's shallow boundary.
    # Build metadata must not traverse unavailable parents of a pinned snapshot.
    if not record.get("full_history"):
        (target / ".git/shallow").write_text(record["revision"] + "\n")
    run(
        "git", "-C", str(target), "update-ref", "--no-deref", "HEAD", record["revision"]
    )
    ref = record.get("upstream_ref", "")
    if ref.startswith("refs/tags/"):
        tag = run(*git_command(source, "rev-parse", ref))
        run("git", "-C", str(target), "update-ref", ref, tag)
    sparse = record.get("sparse_paths", [])
    if sparse:
        run("git", "-C", str(target), "sparse-checkout", "set", *sparse)
    run("git", "-C", str(target), "checkout", "--force", "--detach", record["revision"])
    print(f"Staged {record['path']}: {record['revision']}.", flush=True)


def clear_stage_root(records, root):
    """Remove manifest-managed staged paths before cloning pinned dependencies."""
    root = root.resolve()
    for record in sorted(
        records, key=lambda item: item["path"].count("/"), reverse=True
    ):
        target = root / record["path"]
        if target.is_symlink():
            raise ValueError(f"Dependency destination is a symlink: {target}")
        if not target.resolve().is_relative_to(root):
            raise ValueError(f"Dependency destination escapes staging root: {target}")
        if target.exists():
            shutil.rmtree(target)
    source_lock = root / "source-lock.json"
    if source_lock.exists():
        source_lock.unlink()


def records_for_target(records, target):
    if target == "evolution":
        # Evolution carries its own kernel and techpacks at its separate pin.
        return [
            record
            for record in records
            if record["path"] != "private/msm-google"
            and not record["path"].startswith("private/msm-google/")
        ]
    return records


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch-history",
        action="store_true",
        help="fetch full upstream tag history required for versioning, then validate",
    )
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="check pinned submodules without writing build files",
    )
    parser.add_argument(
        "--stage-root",
        type=pathlib.Path,
        default=pathlib.Path(os.environ.get("STOCK_ROOT", "/stock")),
        help="disposable writable build root (default: /stock)",
    )
    parser.add_argument(
        "--evolution-source",
        type=pathlib.Path,
        help="stage only the configured Evolution commit from this local object store",
    )
    args = parser.parse_args(argv)

    try:
        records = json.loads(DEPENDENCIES_FILE.read_text())
        if args.fetch_history:
            validate(records, check_history=False)
            fetch_history(records)
        validate(records)
        print(f"Validated {len(records)} pinned local submodules.", flush=True)
        if args.validate_only or args.fetch_history:
            return 0

        root = args.stage_root.resolve()
        if root.is_relative_to(REPO) or REPO.is_relative_to(root):
            raise ValueError(
                f"Staging root must be isolated from the repository: {root}"
            )
        if args.evolution_source is not None:
            config = (REPO / "configs/evolution-kernel.env").read_text()
            revision = re.search(
                r"^EVOLUTION_KERNEL_REVISION=([0-9a-f]{40})$", config, re.M
            )
            if revision is None:
                raise ValueError("Pinned Evolution revision is missing.")
            stage(
                {
                    "name": "evolution-kernel",
                    "path": "private/msm-google-evolution",
                    "revision": revision[1],
                },
                root,
                source=args.evolution_source.resolve(),
            )
            return 0
        root.mkdir(parents=True, exist_ok=True)
        clear_stage_root(records, root)
        # Parent repositories must be staged before nested kernel submodules.
        selected = records_for_target(records, os.environ.get("BUILD_TARGET", "stock"))
        for record in sorted(selected, key=lambda item: item["path"].count("/")):
            stage(record, root)
        (root / "source-lock.json").write_text(json.dumps(records, indent=2) + "\n")
        print("Pinned source staging completed.", flush=True)
        return 0
    except (
        OSError,
        subprocess.CalledProcessError,
        TypeError,
        ValueError,
        json.JSONDecodeError,
    ) as error:
        print(f"Dependency staging failed: {error}.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
