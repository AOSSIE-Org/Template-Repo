"""Validation tests for the optional GUAC supply-chain analysis workflow.

Uses only the Python standard library so it runs without extra dependencies.
"""

from pathlib import Path
import re
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "guac-analysis.yml"
DOC_PATH = REPO_ROOT / "docs" / "guac.md"

ALLOWED_SBOM_FORMATS = ("spdx-json", "cyclonedx-json")
SHA_PIN_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+@[0-9a-f]{40}(\s+#.*)?$")
HEX_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
UNSAFE_EXPR_RE = re.compile(r"\$\{\{\s*(inputs|vars|secrets)\.")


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


def is_supported_sbom_format(value: str) -> bool:
    """Match the workflow's allowed SBOM formats."""
    return value in ALLOWED_SBOM_FORMATS


class GuacWorkflowValidationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.workflow_text = WORKFLOW_PATH.read_text(encoding="utf-8")

    def test_workflow_passes_all_policy_checks(self) -> None:
        errors = validate_workflow_text(self.workflow_text)
        self.assertEqual(errors, [], f"unexpected workflow violations: {errors}")

    def test_doc_exists_and_references_workflow_and_env_names(self) -> None:
        doc_text = DOC_PATH.read_text(encoding="utf-8")
        self.assertIn(".github/workflows/guac-analysis.yml", doc_text)
        self.assertIn("GUAC_GQL_ADDR", doc_text)
        self.assertIn("GUAC_CSUB_ADDR", doc_text)
        self.assertIn("GUAC_HEADER_CONTENT", doc_text)
        self.assertIn("GUACONE_LINUX_AMD64_SHA256", doc_text)

    def test_supported_and_invalid_sbom_formats(self) -> None:
        for fmt in ALLOWED_SBOM_FORMATS:
            self.assertIn(f"{fmt})", self.workflow_text)
            self.assertIn(f"- {fmt}", self.workflow_text)
            self.assertTrue(is_supported_sbom_format(fmt), fmt)
        for bad_fmt in ("", "xml", "spdx", "../../etc/passwd", "spdx-json;rm -rf /"):
            self.assertFalse(is_supported_sbom_format(bad_fmt), bad_fmt)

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

    def test_validator_rejects_broad_permissions(self) -> None:
        tampered = self.workflow_text.replace("contents: read", "contents: write")
        errors = validate_workflow_text(tampered)
        self.assertTrue(any("permission" in e for e in errors), errors)


if __name__ == "__main__":
    unittest.main()
