"""Unit tests for .github/scripts/generate_dependabot.py (stdlib unittest)."""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import generate_dependabot as gd  # noqa: E402


def _touch(base: Path, rel: str, content: str = "") -> Path:
    path = base / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


class GenerateDependabotTests(unittest.TestCase):
    def test_monorepo_example_from_issue_72(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _touch(root, "frontend/package.json", "{}")
            _touch(root, "backend/package.json", "{}")
            _touch(root, "services/api/package.json", "{}")
            _touch(root, "services/worker/package.json", "{}")
            _touch(root, "mobile/pubspec.yaml", "name: mobile\n")
            _touch(root, ".github/workflows/ci.yml", "name: CI\n")

            ecosystems = gd.discover_ecosystems(root)
            self.assertEqual(
                ecosystems,
                {
                    "github-actions": ["/"],
                    "npm": ["/backend", "/frontend", "/services/api", "/services/worker"],
                    "pub": ["/mobile"],
                },
            )

            yaml_text = gd.render_dependabot_yaml(ecosystems, root=root, use_globs=False)
            self.assertIn('  - package-ecosystem: "github-actions"\n    directory: "/"', yaml_text)
            self.assertIn('  - package-ecosystem: "npm"\n    directories:\n', yaml_text)
            self.assertIn('      - "/services/api"\n      - "/services/worker"', yaml_text)
            self.assertIn('  - package-ecosystem: "pub"\n    directory: "/mobile"', yaml_text)

    def test_safe_glob_collapsing_only_when_all_siblings_match(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # services/* should collapse because both subdirs have package.json
            _touch(root, "services/api/package.json", "{}")
            _touch(root, "services/worker/package.json", "{}")
            # apps/* must NOT collapse because apps/docs has no package.json
            _touch(root, "apps/web/package.json", "{}")
            _touch(root, "apps/admin/package.json", "{}")
            _touch(root, "apps/docs/README.md", "# docs")

            ecosystems = gd.discover_ecosystems(root)
            collapsed = gd.collapse_sibling_globs(root, ecosystems["npm"])
            self.assertEqual(collapsed, ["/apps/admin", "/apps/web", "/services/*"])

            yaml_text = gd.render_dependabot_yaml(ecosystems, root=root, use_globs=True)
            self.assertIn('      - "/services/*"', yaml_text)
            self.assertIn('      - "/apps/admin"', yaml_text)
            self.assertIn('      - "/apps/web"', yaml_text)
            self.assertNotIn("/apps/*", yaml_text)

    def test_skips_vendor_and_build_directories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _touch(root, "package.json", "{}")
            _touch(root, "node_modules/pkg/package.json", "{}")
            _touch(root, "dist/package.json", "{}")
            _touch(root, "build/Cargo.toml", "[package]")
            _touch(root, ".next/package.json", "{}")
            _touch(root, "vendor/go.mod", "module vendor")
            _touch(root, ".venv/pyproject.toml", "[project]")
            _touch(root, "__pycache__/requirements.txt", "")

            self.assertEqual(gd.discover_ecosystems(root), {"npm": ["/"]})

    def test_exclude_option_filters_matching_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _touch(root, "packages/core/package.json", "{}")
            _touch(root, "packages/examples/demo/package.json", "{}")
            _touch(root, "packages/examples/package.json", "{}")

            ecosystems = gd.discover_ecosystems(root, exclude_patterns=("packages/examples",))
            self.assertEqual(ecosystems, {"npm": ["/packages/core"]})

    def test_deduplicates_multiple_manifests_in_same_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _touch(root, "backend/requirements.txt", "")
            _touch(root, "backend/requirements-dev.txt", "")
            _touch(root, "backend/pyproject.toml", "")
            _touch(root, "backend/Dockerfile", "FROM python:3.12")
            _touch(root, "backend/Dockerfile.prod", "FROM python:3.12")
            _touch(root, "service-go/go.mod", "module example.com/svc")
            _touch(root, "service-rs/Cargo.toml", "[package]")
            _touch(root, "service-java/pom.xml", "<project/>")
            _touch(root, "service-gradle/build.gradle.kts", "")
            _touch(root, "service-rb/Gemfile", "")
            _touch(root, "service-php/composer.json", "{}")

            ecosystems = gd.discover_ecosystems(root)
            self.assertEqual(ecosystems["pip"], ["/backend"])
            self.assertEqual(ecosystems["docker"], ["/backend"])
            self.assertEqual(ecosystems["gomod"], ["/service-go"])
            self.assertEqual(ecosystems["cargo"], ["/service-rs"])
            self.assertEqual(ecosystems["maven"], ["/service-java"])
            self.assertEqual(ecosystems["gradle"], ["/service-gradle"])
            self.assertEqual(ecosystems["bundler"], ["/service-rb"])
            self.assertEqual(ecosystems["composer"], ["/service-php"])

    def test_github_actions_only_when_no_other_manifests_exist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _touch(root, ".github/workflows/test.yml", "name: test\n")
            ecosystems = gd.discover_ecosystems(root)
            self.assertEqual(ecosystems, {"github-actions": ["/"]})

            yaml_text = gd.render_dependabot_yaml(ecosystems)
            self.assertIn('interval: "monthly"', yaml_text)
            self.assertIn('      github-actions:\n        patterns: ["*"]', yaml_text)
            self.assertNotIn("npm", yaml_text)

    def test_empty_repository_produces_valid_empty_updates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ecosystems = gd.discover_ecosystems(root)
            self.assertEqual(ecosystems, {})
            yaml_text = gd.render_dependabot_yaml(ecosystems)
            self.assertTrue(yaml_text.endswith("version: 2\nupdates: []\n"))

    def test_cli_dry_run_write_and_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _touch(root, ".github/workflows/ci.yml", "name: ci\n")
            _touch(root, "web/package.json", "{}")
            out = root / ".github/dependabot.yml"

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = gd.main(["--root", str(root), "--dry-run"])
            self.assertEqual(rc, 0)
            self.assertIn('directory: "/web"', buf.getvalue())
            self.assertFalse(out.exists())

            # --check fails when file is missing
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = gd.main(["--root", str(root), "--check"])
            self.assertEqual(rc, 1)

            # Write, then --check passes
            with contextlib.redirect_stdout(io.StringIO()):
                rc = gd.main(["--root", str(root)])
            self.assertEqual(rc, 0)
            self.assertTrue(out.is_file())
            with contextlib.redirect_stdout(io.StringIO()):
                rc = gd.main(["--root", str(root), "--check"])
            self.assertEqual(rc, 0)

            # Adding a new manifest causes --check to fail until regenerated
            _touch(root, "api/go.mod", "module example.com/api")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = gd.main(["--root", str(root), "--check"])
            self.assertEqual(rc, 1)
            self.assertIn("gomod", err.getvalue())

    def test_validation_rejects_negative_limit_and_bad_interval(self) -> None:
        with self.assertRaises(ValueError):
            gd.render_dependabot_yaml({}, interval="hourly")
        with self.assertRaises(ValueError):
            gd.render_dependabot_yaml({}, actions_interval="yearly")
        with self.assertRaises(ValueError):
            gd.render_dependabot_yaml({}, open_pull_requests_limit=-1)

    def test_glob_does_not_reintroduce_excluded_or_skipped_siblings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _touch(root, "other/package.json", "{}")
            _touch(root, "services/api/package.json", "{}")
            _touch(root, "services/worker/package.json", "{}")
            _touch(root, "services/examples/package.json", "{}")

            ecosystems = gd.discover_ecosystems(root, exclude_patterns=("services/examples",))
            collapsed = gd.collapse_sibling_globs(
                root, ecosystems["npm"], exclude_patterns=("services/examples",)
            )
            self.assertEqual(collapsed, ["/other", "/services/api", "/services/worker"])
            self.assertNotIn("/services/*", collapsed)

            # A skipped directory (e.g. vendor) next to manifests must also block collapsing.
            _touch(root, "packages/a/package.json", "{}")
            _touch(root, "packages/b/package.json", "{}")
            _touch(root, "packages/vendor/package.json", "{}")
            ecosystems = gd.discover_ecosystems(root)
            collapsed = gd.collapse_sibling_globs(root, ecosystems["npm"])
            self.assertIn("/packages/a", collapsed)
            self.assertIn("/packages/b", collapsed)
            self.assertNotIn("/packages/*", collapsed)

    def test_single_wildcard_path_uses_plural_directories_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _touch(root, "services/api/package.json", "{}")
            _touch(root, "services/worker/package.json", "{}")

            ecosystems = gd.discover_ecosystems(root)
            yaml_text = gd.render_dependabot_yaml(ecosystems, root=root, use_globs=True)
            self.assertIn('  - package-ecosystem: "npm"\n    directories:\n      - "/services/*"', yaml_text)
            self.assertNotIn('directory: "/services/*"', yaml_text)

    def test_persisted_use_globs_policy_passes_default_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _touch(root, "services/api/package.json", "{}")
            _touch(root, "services/worker/package.json", "{}")
            out = root / ".github/dependabot.yml"

            with contextlib.redirect_stdout(io.StringIO()):
                rc = gd.main(["--root", str(root), "--use-globs"])
            self.assertEqual(rc, 0)
            self.assertTrue(gd.read_use_globs_policy(out))
            self.assertIn('directories:\n      - "/services/*"', out.read_text(encoding="utf-8"))

            # Plain --check honors the persisted use_globs=true marker.
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = gd.main(["--root", str(root), "--check"])
            self.assertEqual(rc, 0)

            # Explicit --no-use-globs switches the file back to explicit paths and persists false.
            with contextlib.redirect_stdout(io.StringIO()):
                rc = gd.main(["--root", str(root), "--no-use-globs"])
            self.assertEqual(rc, 0)
            self.assertFalse(gd.read_use_globs_policy(out))
            content = out.read_text(encoding="utf-8")
            self.assertIn('      - "/services/api"\n      - "/services/worker"', content)

    def test_header_exclude_paths_example_has_no_leading_slash(self) -> None:
        yaml_text = gd.render_dependabot_yaml({})
        self.assertIn('exclude-paths: ["packages/examples"]', yaml_text)
        self.assertNotIn('exclude-paths: ["/packages/examples"]', yaml_text)

    def test_literal_wildcard_directory_name_uses_singular_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            yaml_text = gd.render_dependabot_yaml(
                {"npm": ["/packages/web*"]},
                root=root,
                use_globs=False,
            )
            self.assertIn('  - package-ecosystem: "npm"\n    directory: "/packages/web*"', yaml_text)
            self.assertNotIn('directories:\n      - "/packages/web*"', yaml_text)

    def test_persisted_full_policy_survives_plain_check_and_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _touch(root, "a/package.json", "{}")
            _touch(root, "b/package.json", "{}")
            out = root / ".github/dependabot.yml"

            with contextlib.redirect_stdout(io.StringIO()):
                rc = gd.main(
                    [
                        "--root",
                        str(root),
                        "--exclude",
                        "b",
                        "--interval",
                        "daily",
                        "--actions-interval",
                        "weekly",
                        "--limit",
                        "2",
                        "--use-globs",
                    ]
                )
            self.assertEqual(rc, 0)
            policy = gd.read_policy(out)
            self.assertEqual(
                policy,
                {
                    "actions_interval": "weekly",
                    "exclude": ["b"],
                    "interval": "daily",
                    "limit": 2,
                    "use_globs": True,
                },
            )
            content = out.read_text(encoding="utf-8")
            self.assertIn('directory: "/a"', content)
            self.assertNotIn('"/b"', content)
            self.assertIn('interval: "daily"', content)
            self.assertIn("open-pull-requests-limit: 2", content)

            # Plain --check passes using all persisted settings.
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = gd.main(["--root", str(root), "--check"])
            self.assertEqual(rc, 0)

            # Plain update keeps persisted exclusions, intervals, limit, and use_globs.
            with contextlib.redirect_stdout(io.StringIO()):
                rc = gd.main(["--root", str(root)])
            self.assertEqual(rc, 0)
            self.assertEqual(gd.read_policy(out), policy)

            # Explicit CLI flag overrides only that option.
            with contextlib.redirect_stdout(io.StringIO()):
                rc = gd.main(["--root", str(root), "--interval", "monthly"])
            self.assertEqual(rc, 0)
            updated_policy = gd.read_policy(out)
            self.assertEqual(updated_policy["interval"], "monthly")
            self.assertEqual(updated_policy["exclude"], ["b"])
            self.assertEqual(updated_policy["limit"], 2)
            self.assertTrue(updated_policy["use_globs"])

    def test_template_repo_dependabot_yml_matches_generator(self) -> None:
        repo_root = SCRIPTS_DIR.parent.parent
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = gd.main(["--root", str(repo_root), "--check"])
        self.assertEqual(rc, 0, msg=err.getvalue())


if __name__ == "__main__":
    unittest.main()
