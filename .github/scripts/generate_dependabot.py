#!/usr/bin/env python3
"""Generate `.github/dependabot.yml` by auto-discovering repository ecosystems.

Uses only the Python standard library so it runs anywhere (including default GitHub
Actions runners). Keeps `github-actions` pinned to `directory: "/"` and skips
directories without manifests so Dependabot does not fail on unused ecosystems.
"""

from __future__ import annotations

import argparse
import difflib
import fnmatch
import json
import os
import posixpath
import re
import sys
from pathlib import Path

VALID_INTERVALS = ("daily", "weekly", "monthly")

SKIP_DIRS = frozenset(
    {
        ".dart_tool",
        ".expo",
        ".expo-shared",
        ".git",
        ".gradle",
        ".mypy_cache",
        ".next",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".venv",
        "__pycache__",
        "build",
        "coverage",
        "dist",
        "env",
        "node_modules",
        "Pods",
        "target",
        "vendor",
        "venv",
    }
)

EXACT_MANIFESTS: dict[str, tuple[str, ...]] = {
    "package.json": ("npm",),
    "requirements.txt": ("pip",),
    "pyproject.toml": ("pip",),
    "Pipfile": ("pip",),
    "setup.py": ("pip",),
    "setup.cfg": ("pip",),
    "pubspec.yaml": ("pub",),
    "Cargo.toml": ("cargo",),
    "go.mod": ("gomod",),
    "pom.xml": ("maven",),
    "build.gradle": ("gradle",),
    "build.gradle.kts": ("gradle",),
    "Gemfile": ("bundler",),
    "composer.json": ("composer",),
    "Dockerfile": ("docker",),
}

HEADER = """# Dependabot configuration
# Docs: https://docs.github.com/en/code-security/reference/supply-chain-security/dependabot-options-reference
#
# Only ecosystems with detected manifests are enabled, because an ecosystem without manifests
# makes every Dependabot run fail. Regenerate with:
#   python3 .github/scripts/generate_dependabot.py
# Or run the "Dependabot Auto-Discover" GitHub Actions workflow manually.
#
# For monorepos within a declared ecosystem, Dependabot supports `directories` with globs
# (and `exclude-paths`) instead of singular `directory`:
#   directories: ["/", "/packages/*"]
#   exclude-paths: ["packages/examples"]
# Pass `--use-globs` to collapse sibling folders when every sibling contains a manifest.
# dependabot-autodiscover: {policy_json}
"""

DEFAULT_INTERVAL = "weekly"
DEFAULT_ACTIONS_INTERVAL = "monthly"
DEFAULT_LIMIT = 5
DEFAULT_USE_GLOBS = False

POLICY_RE = re.compile(r"^#\s*dependabot-autodiscover:\s*(\{.*\})\s*$", re.MULTILINE)


def _is_excluded(rel_posix: str, exclude_patterns: tuple[str, ...]) -> bool:
    if not exclude_patterns:
        return False
    normalized = rel_posix.strip("/")
    for pattern in exclude_patterns:
        pat = pattern.strip("/")
        if not pat:
            continue
        if (
            fnmatch.fnmatch(normalized, pat)
            or fnmatch.fnmatch(normalized, f"{pat}/*")
            or normalized.startswith(f"{pat}/")
        ):
            return True
    return False


def _matches_manifest(filename: str) -> tuple[str, ...]:
    if filename in EXACT_MANIFESTS:
        return EXACT_MANIFESTS[filename]
    if filename.startswith("requirements-") and filename.endswith(".txt"):
        return ("pip",)
    if filename.startswith("Dockerfile."):
        return ("docker",)
    return ()


def _dir_to_dependabot_path(root: Path, directory: Path) -> str:
    rel = directory.relative_to(root).as_posix()
    return "/" if rel == "." else f"/{rel}"


def _has_github_actions(root: Path) -> bool:
    workflows_dir = root / ".github" / "workflows"
    if workflows_dir.is_dir():
        for entry in workflows_dir.iterdir():
            if entry.is_file() and entry.suffix in (".yml", ".yaml"):
                return True
    for name in ("action.yml", "action.yaml"):
        if (root / name).is_file():
            return True
    return False


def discover_ecosystems(
    root: Path,
    exclude_patterns: tuple[str, ...] = (),
) -> dict[str, list[str]]:
    """Return `{ecosystem: sorted_dependabot_dirs}` for manifests found under `root`."""
    root = root.resolve()
    found: dict[str, set[str]] = {}

    if _has_github_actions(root):
        found["github-actions"] = {"/"}

    for current, dirnames, filenames in os.walk(root):
        current_path = Path(current)
        rel_current = (
            "" if current_path == root else current_path.relative_to(root).as_posix()
        )

        # Prune ignored and excluded subdirectories before descending.
        kept_dirs: list[str] = []
        for dirname in sorted(dirnames):
            if dirname in SKIP_DIRS:
                continue
            rel_child = f"{rel_current}/{dirname}" if rel_current else dirname
            if _is_excluded(rel_child, exclude_patterns):
                continue
            kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        if rel_current and _is_excluded(rel_current, exclude_patterns):
            continue

        dep_path = _dir_to_dependabot_path(root, current_path)
        for filename in sorted(filenames):
            for ecosystem in _matches_manifest(filename):
                found.setdefault(ecosystem, set()).add(dep_path)

    return {eco: sorted(dirs) for eco, dirs in found.items()}


def _collapse_sibling_globs_with_meta(
    root: Path,
    directories: list[str],
    exclude_patterns: tuple[str, ...] = (),
) -> tuple[list[str], set[str]]:
    """Replace sibling dirs with `<parent>/*` only when every direct subdir has a manifest.

    Returns `(resulting_dirs, generated_glob_patterns)` so callers can distinguish
    generated wildcards from literal directory names containing glob characters.
    """
    if len(directories) < 2:
        return directories, set()

    root = root.resolve()
    dir_set = set(directories)
    by_parent: dict[str, list[str]] = {}
    for d in directories:
        if d == "/":
            continue
        parent = posixpath.dirname(d) or "/"
        by_parent.setdefault(parent, []).append(d)

    replaced: set[str] = set()
    generated_globs: set[str] = set()

    for parent, children in sorted(by_parent.items()):
        if len(children) < 2:
            continue
        parent_fs = root if parent == "/" else root / parent.lstrip("/")
        if not parent_fs.is_dir():
            continue
        actual_subdirs: set[str] = set()
        can_collapse = True
        for entry in parent_fs.iterdir():
            if not entry.is_dir():
                continue
            if entry.is_symlink() or entry.name in SKIP_DIRS:
                can_collapse = False
                break
            rel_child = entry.relative_to(root).as_posix()
            if _is_excluded(rel_child, exclude_patterns):
                can_collapse = False
                break
            actual_subdirs.add(f"/{rel_child}")
        if can_collapse and actual_subdirs and actual_subdirs == set(children):
            glob_pat = f"/{'*'}" if parent == "/" else f"{parent}/*"
            replaced.update(children)
            generated_globs.add(glob_pat)

    return sorted((dir_set - replaced) | generated_globs), generated_globs


def collapse_sibling_globs(
    root: Path,
    directories: list[str],
    exclude_patterns: tuple[str, ...] = (),
) -> list[str]:
    """Replace sibling dirs with `<parent>/*` only when every direct subdir has a manifest."""
    dirs, _ = _collapse_sibling_globs_with_meta(root, directories, exclude_patterns)
    return dirs


def _yaml_quote(value: str) -> str:
    return json.dumps(value)


def _format_policy(
    *,
    interval: str,
    actions_interval: str,
    open_pull_requests_limit: int,
    use_globs: bool,
    exclude_patterns: tuple[str, ...],
) -> str:
    payload = {
        "actions_interval": actions_interval,
        "exclude": sorted(exclude_patterns),
        "interval": interval,
        "limit": open_pull_requests_limit,
        "use_globs": bool(use_globs),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def read_policy(path: Path) -> dict[str, object]:
    """Read the persisted generator policy from an existing dependabot.yml, if present."""
    if not path.is_file():
        return {}
    content = path.read_text(encoding="utf-8")
    match = POLICY_RE.search(content)
    if not match:
        return {}
    try:
        parsed = json.loads(match.group(1))
    except json.JSONDecodeError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    return parsed


def read_use_globs_policy(path: Path) -> bool | None:
    """Read the persisted `use_globs` setting from an existing dependabot.yml, if present."""
    value = read_policy(path).get("use_globs")
    return value if isinstance(value, bool) else None


def render_dependabot_yaml(
    ecosystems: dict[str, list[str]],
    *,
    interval: str = "weekly",
    actions_interval: str = "monthly",
    open_pull_requests_limit: int = 5,
    root: Path | None = None,
    use_globs: bool = False,
    exclude_patterns: tuple[str, ...] = (),
) -> str:
    """Render deterministic `dependabot.yml` content for discovered ecosystems."""
    if interval not in VALID_INTERVALS:
        raise ValueError(f"interval must be one of {VALID_INTERVALS}, got {interval!r}")
    if actions_interval not in VALID_INTERVALS:
        raise ValueError(
            f"actions_interval must be one of {VALID_INTERVALS}, got {actions_interval!r}"
        )
    if open_pull_requests_limit < 0:
        raise ValueError("open_pull_requests_limit must be >= 0")

    ordered_ecosystems = sorted(
        ecosystems.keys(),
        key=lambda eco: (0 if eco == "github-actions" else 1, eco),
    )

    policy_json = _format_policy(
        interval=interval,
        actions_interval=actions_interval,
        open_pull_requests_limit=open_pull_requests_limit,
        use_globs=use_globs,
        exclude_patterns=exclude_patterns,
    )
    header = HEADER.format(policy_json=policy_json).rstrip("\n")
    lines = [header, "", "version: 2", "updates:" if ordered_ecosystems else "updates: []"]
    for eco in ordered_ecosystems:
        dirs = list(ecosystems[eco])
        generated_globs: set[str] = set()
        if eco == "github-actions":
            dirs = ["/"]
        elif use_globs and root is not None:
            dirs, generated_globs = _collapse_sibling_globs_with_meta(root, dirs, exclude_patterns)

        lines.append(f"  - package-ecosystem: {_yaml_quote(eco)}")
        if len(dirs) == 1 and dirs[0] not in generated_globs:
            lines.append(f"    directory: {_yaml_quote(dirs[0])}")
        else:
            lines.append("    directories:")
            for d in dirs:
                lines.append(f"      - {_yaml_quote(d)}")

        eco_interval = actions_interval if eco == "github-actions" else interval
        lines.extend(
            [
                "    schedule:",
                f"      interval: {_yaml_quote(eco_interval)}",
                f"    open-pull-requests-limit: {open_pull_requests_limit}",
            ]
        )
        if eco == "github-actions":
            lines.extend(
                [
                    "    groups:",
                    "      github-actions:",
                    '        patterns: ["*"]',
                ]
            )
        lines.extend(
            [
                "    labels:",
                '      - "dependencies"',
                "    commit-message:",
                '      prefix: "chore(deps)"',
            ]
        )

    return "\n".join(lines) + "\n"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Auto-discover package ecosystems and generate .github/dependabot.yml."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("."),
        help="Repository root directory to scan (default: .).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(".github/dependabot.yml"),
        help="Output path for dependabot.yml (default: .github/dependabot.yml).",
    )
    parser.add_argument(
        "--interval",
        choices=VALID_INTERVALS,
        default=None,
        help=f"Schedule interval for discovered ecosystems (default: persisted or {DEFAULT_INTERVAL}).",
    )
    parser.add_argument(
        "--actions-interval",
        choices=VALID_INTERVALS,
        default=None,
        help=f"Schedule interval for github-actions (default: persisted or {DEFAULT_ACTIONS_INTERVAL}).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help=f"open-pull-requests-limit per ecosystem (default: persisted or {DEFAULT_LIMIT}).",
    )
    glob_mode = parser.add_mutually_exclusive_group()
    glob_mode.add_argument(
        "--use-globs",
        dest="use_globs",
        action="store_true",
        default=None,
        help="Collapse sibling dirs to <parent>/* when every direct subdir has a manifest.",
    )
    glob_mode.add_argument(
        "--no-use-globs",
        dest="use_globs",
        action="store_false",
        default=None,
        help="Always emit explicit directory paths instead of collapsing sibling globs.",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=None,
        metavar="PATTERN",
        help="Relative path or glob pattern to exclude from discovery (repeatable).",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Print generated YAML to stdout without writing a file.",
    )
    mode.add_argument(
        "--check",
        action="store_true",
        help="Exit 1 if the output file differs from the generated YAML.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = args.root.resolve()
    if not root.is_dir():
        print(f"Error: root directory does not exist: {root}", file=sys.stderr)
        return 1
    output_path = args.output if args.output.is_absolute() else root / args.output
    persisted = read_policy(output_path)

    interval = args.interval if args.interval is not None else persisted.get("interval", DEFAULT_INTERVAL)
    actions_interval = (
        args.actions_interval
        if args.actions_interval is not None
        else persisted.get("actions_interval", DEFAULT_ACTIONS_INTERVAL)
    )
    limit = args.limit if args.limit is not None else persisted.get("limit", DEFAULT_LIMIT)
    if args.use_globs is None:
        raw_globs = persisted.get("use_globs", DEFAULT_USE_GLOBS)
        use_globs = raw_globs if isinstance(raw_globs, bool) else DEFAULT_USE_GLOBS
    else:
        use_globs = args.use_globs
    if args.exclude is None:
        raw_exclude = persisted.get("exclude", [])
        excludes = tuple(str(x) for x in raw_exclude) if isinstance(raw_exclude, list) else ()
    else:
        excludes = tuple(args.exclude)

    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
        print("Error: --limit must be >= 0", file=sys.stderr)
        return 1
    if interval not in VALID_INTERVALS:
        print(f"Error: interval must be one of {VALID_INTERVALS}, got {interval!r}", file=sys.stderr)
        return 1
    if actions_interval not in VALID_INTERVALS:
        print(
            f"Error: actions_interval must be one of {VALID_INTERVALS}, got {actions_interval!r}",
            file=sys.stderr,
        )
        return 1

    ecosystems = discover_ecosystems(root, exclude_patterns=excludes)
    rendered = render_dependabot_yaml(
        ecosystems,
        interval=interval,
        actions_interval=actions_interval,
        open_pull_requests_limit=limit,
        root=root,
        use_globs=use_globs,
        exclude_patterns=excludes,
    )

    if args.dry_run:
        sys.stdout.write(rendered)
        return 0

    if args.check:
        if not output_path.is_file():
            print(f"Error: {output_path} does not exist; run generator to create it.", file=sys.stderr)
            return 1
        existing = output_path.read_text(encoding="utf-8").replace("\r\n", "\n")
        if existing == rendered:
            print(f"OK: {output_path} is up to date.")
            return 0
        diff = difflib.unified_diff(
            existing.splitlines(keepends=True),
            rendered.splitlines(keepends=True),
            fromfile=str(args.output),
            tofile=f"{args.output} (generated)",
        )
        sys.stderr.writelines(diff)
        print(
            "\nError: dependabot.yml is out of date. Run: python3 .github/scripts/generate_dependabot.py",
            file=sys.stderr,
        )
        return 1

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(rendered)
    print(f"Updated {output_path} with {len(ecosystems)} ecosystem(s): {', '.join(sorted(ecosystems)) or 'none'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
