"""Validation tests for the optional GUAC supply-chain analysis workflow.

Uses only the Python standard library so it runs without extra dependencies.
"""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "guac-analysis.yml"
TESTS_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "tests.yml"
DOC_PATH = REPO_ROOT / "docs" / "guac.md"

SHA_PIN_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+@[0-9a-f]{40}(\s+#.*)?$")
HEX_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
UNSAFE_EXPR_RE = re.compile(r"\$\{\{\s*(inputs|vars|secrets)\.")


def find_bash() -> str:
    """Locate bash on Linux/macOS CI or Git Bash on Windows."""
    bash = shutil.which("bash")
    if bash:
        return bash
    for candidate in (
        Path(r"C:\Program Files\Git\bin\bash.exe"),
        Path(r"C:\Program Files (x86)\Git\bin\bash.exe"),
    ):
        if candidate.is_file():
            return str(candidate)
    raise unittest.SkipTest("bash is not available to execute workflow shell blocks")


def extract_step_run_block(text: str, step_name: str) -> str:
    """Extract the literal `run: |` shell script for a named workflow step."""
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        if line.strip() == f"- name: {step_name}":
            step_indent = len(line) - len(line.lstrip(" "))
            for j in range(idx + 1, len(lines)):
                cur = lines[j]
                cur_stripped = cur.strip()
                cur_indent = len(cur) - len(cur.lstrip(" "))
                if cur_stripped and cur_indent <= step_indent:
                    break
                if cur_stripped == "run: |":
                    block_lines: list[str] = []
                    for k in range(j + 1, len(lines)):
                        bline = lines[k]
                        bindent = len(bline) - len(bline.lstrip(" "))
                        if bline.strip() and bindent <= cur_indent:
                            break
                        block_lines.append(bline)
                    return textwrap.dedent("\n".join(block_lines)) + "\n"
    raise AssertionError(f"run: | block not found for step: {step_name}")


def validate_workflow_text(text: str) -> list[str]:
    """Return a list of policy/hygiene violations found in a workflow file."""
    errors: list[str] = []

    if "\r\n" in text:
        errors.append("workflow must use LF line endings")
    if not text.endswith("\n"):
        errors.append("workflow must end with a newline")

    lines = text.splitlines()
    for idx, line in enumerate(lines, start=1):
        if "\t" in line:
            errors.append(f"line {idx}: tab indentation is not allowed")
        if line.rstrip() != line:
            errors.append(f"line {idx}: trailing whitespace")

        stripped = line.strip()
        if stripped.startswith("uses:") or stripped.startswith("- uses:"):
            ref = stripped.split("uses:", 1)[1].strip().strip("\"'")
            if not ref.startswith("./") and not SHA_PIN_RE.match(ref):
                errors.append(f"line {idx}: action is not pinned to a 40-char SHA: {ref}")

    if "permissions:\n  contents: read\n" not in text:
        errors.append("workflow must declare minimal 'permissions: contents: read'")
    for forbidden in ("write-all", "security-events: write", "contents: write", "id-token: write"):
        if forbidden in text:
            errors.append(f"workflow contains unexpected broad permission: {forbidden}")

    if "workflow_dispatch:" not in text or "workflow_call:" not in text:
        errors.append("workflow must support opt-in workflow_dispatch and workflow_call triggers")

    if "if: ${{ vars.GUAC_GQL_ADDR != '' }}" not in text:
        errors.append("ingest job must be gated on vars.GUAC_GQL_ADDR != ''")

    if '[[ "$GUAC_GQL_ADDR" != https://* ]]' not in text:
        errors.append("workflow must reject non-HTTPS GUAC_GQL_ADDR when credentials are set")

    sha_match = re.search(r"^\s*GUACONE_LINUX_AMD64_SHA256:\s*(\S+)\s*$", text, re.MULTILINE)
    if not sha_match or not HEX_SHA256_RE.match(sha_match.group(1)):
        errors.append("GUACONE_LINUX_AMD64_SHA256 must be a 64-char lowercase hex SHA-256")
    if "sha256sum -c -" not in text:
        errors.append("workflow must verify guacone binary with 'sha256sum -c -'")

    if "umask 077" not in text:
        errors.append("workflow must create temporary header file with umask 077")
    if "if: always()" not in text or 'rm -f "$RUNNER_TEMP/guac-headers.txt"' not in text:
        errors.append("workflow must delete temporary header file in an always() step")

    # Ensure inputs/vars/secrets are never interpolated directly inside run: blocks.
    in_run_block = False
    run_indent = 0
    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        indent = len(line) - len(line.lstrip(" "))
        if in_run_block:
            if stripped and indent <= run_indent:
                in_run_block = False
            elif UNSAFE_EXPR_RE.search(line):
                errors.append(f"line {idx}: unsafe expression interpolation inside run block")
        if re.match(r"^\s*(?:-\s*)?run:\s*\|", line):
            in_run_block = True
            run_indent = indent
        elif re.match(r"^\s*(?:-\s*)?run:\s*", line) and UNSAFE_EXPR_RE.search(line):
            errors.append(f"line {idx}: unsafe expression interpolation inside single-line run")

    return errors


class GuacWorkflowValidationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.workflow_text = WORKFLOW_PATH.read_text(encoding="utf-8")

    def test_workflow_passes_all_policy_checks(self) -> None:
        errors = validate_workflow_text(self.workflow_text)
        self.assertEqual(errors, [], f"unexpected workflow violations: {errors}")

    def test_reusable_workflow_declares_optional_header_secret(self) -> None:
        lines = self.workflow_text.splitlines()
        in_call = False
        in_secrets = False
        in_header = False
        found_optional = False
        for line in lines:
            if line == "  workflow_call:":
                in_call = True
                continue
            if in_call and line and not line.startswith("    "):
                break
            if in_call and line == "    secrets:":
                in_secrets = True
                continue
            if in_secrets and line == "      GUAC_HEADER_CONTENT:":
                in_header = True
                continue
            if in_header:
                if line.startswith("        ") and line.strip() == "required: false":
                    found_optional = True
                    break
                if line.strip() and not line.startswith("        "):
                    break
        self.assertTrue(found_optional, "workflow_call must declare optional secret GUAC_HEADER_CONTENT")

    def test_pr_ci_workflow_runs_unittest_discovery(self) -> None:
        ci_text = TESTS_WORKFLOW_PATH.read_text(encoding="utf-8")
        self.assertIn("pull_request:", ci_text)
        self.assertIn("python3 -B -m unittest discover -s .github/tests -v", ci_text)
        self.assertIn("permissions:\n  contents: read\n", ci_text)

    def test_doc_exists_and_documents_security_and_reusable_secrets(self) -> None:
        doc_text = DOC_PATH.read_text(encoding="utf-8")
        self.assertIn(".github/workflows/guac-analysis.yml", doc_text)
        self.assertIn("GUAC_GQL_ADDR", doc_text)
        self.assertIn("GUAC_CSUB_ADDR", doc_text)
        self.assertIn("GUAC_HEADER_CONTENT", doc_text)
        self.assertIn("GUACONE_LINUX_AMD64_SHA256", doc_text)
        self.assertIn("secrets: inherit", doc_text)
        self.assertIn("must not redirect", doc_text)
        self.assertIn("narrowly scoped", doc_text)
        self.assertIn("HTTPHeaderTransport", doc_text)

    def test_format_selector_accepts_supported_and_rejects_invalid_formats(self) -> None:
        bash = find_bash()
        script = extract_step_run_block(self.workflow_text, "Validate SBOM format")

        expected_files = {
            "spdx-json": "sbom.spdx.json",
            "cyclonedx-json": "sbom.cdx.json",
        }
        for fmt, expected_file in expected_files.items():
            with tempfile.NamedTemporaryFile("r+", encoding="utf-8", delete=False) as out:
                out_path = Path(out.name)
            try:
                env = os.environ.copy()
                env["REQUESTED_FORMAT"] = fmt
                env["GITHUB_OUTPUT"] = str(out_path)
                proc = subprocess.run([bash, "-c", script], env=env, capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, f"{fmt} failed: {proc.stderr}")
                outputs = dict(
                    line.split("=", 1)
                    for line in out_path.read_text(encoding="utf-8").splitlines()
                    if "=" in line
                )
                self.assertEqual(outputs.get("sbom_format"), fmt)
                self.assertEqual(outputs.get("sbom_file"), expected_file)
            finally:
                out_path.unlink(missing_ok=True)

        for bad_fmt in ("", "xml", "spdx", "../../etc/passwd", "spdx-json;rm -rf /"):
            with tempfile.NamedTemporaryFile("r+", encoding="utf-8", delete=False) as out:
                out_path = Path(out.name)
            try:
                env = os.environ.copy()
                env["REQUESTED_FORMAT"] = bad_fmt
                env["GITHUB_OUTPUT"] = str(out_path)
                proc = subprocess.run([bash, "-c", script], env=env, capture_output=True, text=True)
                self.assertNotEqual(proc.returncode, 0, f"expected failure for {bad_fmt!r}")
                self.assertEqual(out_path.read_text(encoding="utf-8"), "")
            finally:
                out_path.unlink(missing_ok=True)

    def test_https_guard_blocks_http_only_when_credentials_are_set(self) -> None:
        bash = find_bash()
        full_script = extract_step_run_block(
            self.workflow_text, "Ingest SBOM into configured GUAC GraphQL endpoint"
        )
        guard_script = full_script.split("args=(", 1)[0]

        cases = [
            ("http://guac.example.org/query", "Authorization: Bearer tok", 1),
            ("https://guac.example.org/query", "Authorization: Bearer tok", 0),
            ("http://localhost:8080/query", "", 0),
        ]
        for addr, header, expected_rc in cases:
            env = os.environ.copy()
            env["GUAC_GQL_ADDR"] = addr
            env["GUAC_HEADER_CONTENT"] = header
            proc = subprocess.run([bash, "-c", guard_script], env=env, capture_output=True, text=True)
            self.assertEqual(
                proc.returncode,
                expected_rc,
                f"addr={addr!r}, header_set={bool(header)}: stdout={proc.stdout!r} stderr={proc.stderr!r}",
            )

    def test_validator_rejects_unpinned_action(self) -> None:
        tampered = self.workflow_text.replace(
            "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1",
            "actions/checkout@v7",
        )
        errors = validate_workflow_text(tampered)
        self.assertTrue(any("not pinned" in e for e in errors), errors)

    def test_validator_rejects_script_injection_in_run_block(self) -> None:
        tampered = self.workflow_text.replace(
            'case "$REQUESTED_FORMAT" in',
            'echo "${{ inputs.sbom_format }}"\n          case "$REQUESTED_FORMAT" in',
        )
        errors = validate_workflow_text(tampered)
        self.assertTrue(any("unsafe expression interpolation" in e for e in errors), errors)

    def test_validator_rejects_missing_checksum_verification(self) -> None:
        tampered = self.workflow_text.replace("sha256sum -c -", "true")
        errors = validate_workflow_text(tampered)
        self.assertTrue(any("sha256sum" in e for e in errors), errors)

    def test_validator_rejects_missing_ingestion_gate(self) -> None:
        tampered = self.workflow_text.replace("if: ${{ vars.GUAC_GQL_ADDR != '' }}", "if: true")
        errors = validate_workflow_text(tampered)
        self.assertTrue(any("gated" in e for e in errors), errors)

    def test_validator_rejects_missing_https_guard(self) -> None:
        tampered = self.workflow_text.replace('[[ "$GUAC_GQL_ADDR" != https://* ]]', "false")
        errors = validate_workflow_text(tampered)
        self.assertTrue(any("non-HTTPS" in e for e in errors), errors)

    def test_validator_rejects_broad_permissions(self) -> None:
        tampered = self.workflow_text.replace("contents: read", "contents: write")
        errors = validate_workflow_text(tampered)
        self.assertTrue(any("permission" in e for e in errors), errors)


if __name__ == "__main__":
    unittest.main()
