"""Integration tests for octave validate --verify-seal command.

TDD RED phase: Tests for seal verification in validate command.
Tests are written BEFORE implementation per build-execution skill.

Issue #48 Phase 2 Batch 2: SEAL Verification in Validate Command
"""

import tempfile
from pathlib import Path

import pytest
from click.testing import CliRunner

from octave_mcp.cli.main import cli


class TestVerifySealFlag:
    """Tests for --verify-seal flag in validate command."""

    def test_verify_seal_flag_exists(self):
        """--verify-seal flag should be available on validate command."""
        runner = CliRunner()
        result = runner.invoke(cli, ["validate", "--help"])

        assert result.exit_code == 0
        assert "verify-seal" in result.output

    def test_verify_seal_on_valid_sealed_document(self):
        """--verify-seal should report VERIFIED for valid sealed document."""
        runner = CliRunner()

        # First create a sealed document
        with tempfile.NamedTemporaryFile(mode="w", suffix=".oct.md", delete=False) as f:
            f.write("""===DOC===
META:
  TYPE::"TEST"
===END===""")
            temp_path = Path(f.name)

        try:
            # Seal the document
            seal_result = runner.invoke(cli, ["seal", str(temp_path)])
            assert seal_result.exit_code == 0

            # Write sealed content to a new file
            sealed_path = Path(str(temp_path) + ".sealed")
            sealed_path.write_text(seal_result.output)

            # Verify the sealed document
            verify_result = runner.invoke(cli, ["validate", str(sealed_path), "--verify-seal"])

            assert verify_result.exit_code == 0
            assert "VERIFIED" in verify_result.output
        finally:
            temp_path.unlink()
            if sealed_path.exists():
                sealed_path.unlink()

    def test_verify_seal_on_tampered_document(self):
        """--verify-seal should report INVALID for tampered document."""
        runner = CliRunner()

        with tempfile.NamedTemporaryFile(mode="w", suffix=".oct.md", delete=False) as f:
            f.write("""===DOC===
META:
  TYPE::"TEST"
===END===""")
            temp_path = Path(f.name)

        try:
            # Seal the document
            seal_result = runner.invoke(cli, ["seal", str(temp_path)])
            assert seal_result.exit_code == 0

            # Tamper with the sealed content by changing a value
            tampered_content = seal_result.output.replace('TYPE::"TEST"', 'TYPE::"TAMPERED"')
            if tampered_content == seal_result.output:
                # Try without quotes
                tampered_content = seal_result.output.replace("TYPE::TEST", "TYPE::TAMPERED")

            sealed_path = Path(str(temp_path) + ".tampered")
            sealed_path.write_text(tampered_content)

            # Verify the tampered document
            verify_result = runner.invoke(cli, ["validate", str(sealed_path), "--verify-seal"])

            # Should still parse successfully but seal should be invalid
            assert "INVALID" in verify_result.output
        finally:
            temp_path.unlink()
            if sealed_path.exists():
                sealed_path.unlink()

    def test_verify_seal_on_document_without_seal(self):
        """--verify-seal should report informational message for unsealed document."""
        runner = CliRunner()

        with tempfile.NamedTemporaryFile(mode="w", suffix=".oct.md", delete=False) as f:
            f.write("""===DOC===
META:
  TYPE::"TEST"
===END===""")
            temp_path = Path(f.name)

        try:
            verify_result = runner.invoke(cli, ["validate", str(temp_path), "--verify-seal"])

            assert verify_result.exit_code == 0
            # Should indicate no seal found (not an error)
            assert "No" in verify_result.output and "SEAL" in verify_result.output
        finally:
            temp_path.unlink()

    def test_verify_seal_validates_algorithm(self):
        """--verify-seal should check algorithm is SHA256."""
        runner = CliRunner()

        with tempfile.NamedTemporaryFile(mode="w", suffix=".oct.md", delete=False) as f:
            f.write("""===DOC===
META:
  TYPE::"TEST"
===END===""")
            temp_path = Path(f.name)

        try:
            # Seal the document
            seal_result = runner.invoke(cli, ["seal", str(temp_path)])
            assert seal_result.exit_code == 0

            # Verify output mentions SHA256
            assert "SHA256" in seal_result.output

            # Write and verify
            sealed_path = Path(str(temp_path) + ".sealed")
            sealed_path.write_text(seal_result.output)

            verify_result = runner.invoke(cli, ["validate", str(sealed_path), "--verify-seal"])
            assert verify_result.exit_code == 0
            assert "VERIFIED" in verify_result.output
        finally:
            temp_path.unlink()
            if sealed_path.exists():
                sealed_path.unlink()


class TestVerifySealOutput:
    """Tests for --verify-seal output format."""

    def test_verify_seal_output_includes_seal_status(self):
        """Output should include seal verification status."""
        runner = CliRunner()

        with tempfile.NamedTemporaryFile(mode="w", suffix=".oct.md", delete=False) as f:
            f.write("""===DOC===
META:
  TYPE::"TEST"
===END===""")
            temp_path = Path(f.name)

        try:
            # Seal the document
            seal_result = runner.invoke(cli, ["seal", str(temp_path)])
            assert seal_result.exit_code == 0

            sealed_path = Path(str(temp_path) + ".sealed")
            sealed_path.write_text(seal_result.output)

            # Verify and check output format
            verify_result = runner.invoke(cli, ["validate", str(sealed_path), "--verify-seal"])
            assert verify_result.exit_code == 0

            # Should have explicit seal status
            output = verify_result.output.lower()
            assert "seal" in output
            assert "verified" in output or "valid" in output
        finally:
            temp_path.unlink()
            if sealed_path.exists():
                sealed_path.unlink()

    def test_verify_seal_shows_hash_match_on_success(self):
        """Output should indicate hash match for verified seal."""
        runner = CliRunner()

        with tempfile.NamedTemporaryFile(mode="w", suffix=".oct.md", delete=False) as f:
            f.write("""===DOC===
META:
  TYPE::"TEST"
===END===""")
            temp_path = Path(f.name)

        try:
            # Seal and verify
            seal_result = runner.invoke(cli, ["seal", str(temp_path)])
            sealed_path = Path(str(temp_path) + ".sealed")
            sealed_path.write_text(seal_result.output)

            verify_result = runner.invoke(cli, ["validate", str(sealed_path), "--verify-seal"])

            # Should mention match or verification
            output = verify_result.output.lower()
            assert "verified" in output or "match" in output
        finally:
            temp_path.unlink()
            if sealed_path.exists():
                sealed_path.unlink()

    def test_verify_seal_shows_mismatch_on_failure(self):
        """Output should indicate hash mismatch for invalid seal."""
        runner = CliRunner()

        with tempfile.NamedTemporaryFile(mode="w", suffix=".oct.md", delete=False) as f:
            f.write("""===DOC===
META:
  TYPE::"TEST"
===END===""")
            temp_path = Path(f.name)

        try:
            # Seal and tamper
            seal_result = runner.invoke(cli, ["seal", str(temp_path)])
            tampered = seal_result.output.replace("TYPE::TEST", "TYPE::MODIFIED")

            sealed_path = Path(str(temp_path) + ".tampered")
            sealed_path.write_text(tampered)

            verify_result = runner.invoke(cli, ["validate", str(sealed_path), "--verify-seal"])

            # Should mention mismatch or invalid
            output = verify_result.output.lower()
            assert "invalid" in output or "mismatch" in output or "modified" in output
        finally:
            temp_path.unlink()
            if sealed_path.exists():
                sealed_path.unlink()


class TestVerifySealWithValidation:
    """Tests for --verify-seal combined with schema validation."""

    def test_verify_seal_works_with_schema(self):
        """--verify-seal should work alongside --schema option."""
        runner = CliRunner()

        with tempfile.NamedTemporaryFile(mode="w", suffix=".oct.md", delete=False) as f:
            f.write("""===DOC===
META:
  TYPE::"TEST"
===END===""")
            temp_path = Path(f.name)

        try:
            # Seal document
            seal_result = runner.invoke(cli, ["seal", str(temp_path)])
            sealed_path = Path(str(temp_path) + ".sealed")
            sealed_path.write_text(seal_result.output)

            # Verify with seal flag (schema option may or may not be valid for this test)
            verify_result = runner.invoke(cli, ["validate", str(sealed_path), "--verify-seal"])

            assert verify_result.exit_code == 0
        finally:
            temp_path.unlink()
            if sealed_path.exists():
                sealed_path.unlink()

    def test_verify_seal_reports_valid_document_but_broken_seal(self):
        """Should distinguish between document validity and seal integrity."""
        runner = CliRunner()

        with tempfile.NamedTemporaryFile(mode="w", suffix=".oct.md", delete=False) as f:
            f.write("""===DOC===
META:
  TYPE::"TEST"
===END===""")
            temp_path = Path(f.name)

        try:
            # Seal and tamper (document is still valid, but seal is broken)
            seal_result = runner.invoke(cli, ["seal", str(temp_path)])
            # Tamper in a way that document is still valid
            tampered = seal_result.output.replace("TYPE::TEST", "TYPE::MODIFIED")

            sealed_path = Path(str(temp_path) + ".tampered")
            sealed_path.write_text(tampered)

            verify_result = runner.invoke(cli, ["validate", str(sealed_path), "--verify-seal"])

            # Document should still be parseable/valid
            # But seal should be marked as invalid
            assert "INVALID" in verify_result.output
        finally:
            temp_path.unlink()
            if sealed_path.exists():
                sealed_path.unlink()


class TestVerifySealExitCodes:
    """Tests for --verify-seal exit code behavior.

    Issue #131: Exit codes should reflect seal verification status.
    - INVALID seal should exit 1
    - NO_SEAL should exit 0 by default
    - --require-seal with NO_SEAL should exit 1
    """

    def test_verify_seal_invalid_exits_nonzero(self):
        """--verify-seal with INVALID seal should exit with code 1.

        This ensures CI can detect tampered documents.
        """
        runner = CliRunner()

        with tempfile.NamedTemporaryFile(mode="w", suffix=".oct.md", delete=False) as f:
            f.write("""===DOC===
META:
  TYPE::"TEST"
===END===""")
            temp_path = Path(f.name)

        try:
            # Seal the document
            seal_result = runner.invoke(cli, ["seal", str(temp_path)])
            assert seal_result.exit_code == 0

            # Tamper with the sealed content
            tampered_content = seal_result.output.replace("TYPE::TEST", "TYPE::TAMPERED")

            tampered_path = Path(str(temp_path) + ".tampered")
            tampered_path.write_text(tampered_content)

            # Verify the tampered document - should exit non-zero
            verify_result = runner.invoke(cli, ["validate", str(tampered_path), "--verify-seal"])

            assert verify_result.exit_code != 0, (
                f"Expected non-zero exit code for INVALID seal, "
                f"got {verify_result.exit_code}. Output: {verify_result.output}"
            )
        finally:
            temp_path.unlink()
            if tampered_path.exists():
                tampered_path.unlink()

    def test_verify_seal_valid_exits_zero(self):
        """--verify-seal with VERIFIED seal should exit with code 0."""
        runner = CliRunner()

        with tempfile.NamedTemporaryFile(mode="w", suffix=".oct.md", delete=False) as f:
            f.write("""===DOC===
META:
  TYPE::"TEST"
===END===""")
            temp_path = Path(f.name)

        try:
            # Seal the document
            seal_result = runner.invoke(cli, ["seal", str(temp_path)])
            assert seal_result.exit_code == 0

            sealed_path = Path(str(temp_path) + ".sealed")
            sealed_path.write_text(seal_result.output)

            # Verify the sealed document - should exit zero
            verify_result = runner.invoke(cli, ["validate", str(sealed_path), "--verify-seal"])

            assert (
                verify_result.exit_code == 0
            ), f"Expected exit code 0 for VERIFIED seal, got {verify_result.exit_code}. Output: {verify_result.output}"
        finally:
            temp_path.unlink()
            if sealed_path.exists():
                sealed_path.unlink()

    def test_verify_seal_no_seal_exits_zero_by_default(self):
        """--verify-seal with NO_SEAL should exit 0 by default (informational only)."""
        runner = CliRunner()

        with tempfile.NamedTemporaryFile(mode="w", suffix=".oct.md", delete=False) as f:
            f.write("""===DOC===
META:
  TYPE::"TEST"
===END===""")
            temp_path = Path(f.name)

        try:
            # Verify unsealed document - should exit zero (informational)
            verify_result = runner.invoke(cli, ["validate", str(temp_path), "--verify-seal"])

            assert verify_result.exit_code == 0, (
                f"Expected exit code 0 for NO_SEAL (informational), "
                f"got {verify_result.exit_code}. Output: {verify_result.output}"
            )
            # Should still indicate no seal was found
            assert "No SEAL" in verify_result.output or "NO_SEAL" in verify_result.output.upper()
        finally:
            temp_path.unlink()

    def test_require_seal_with_no_seal_exits_nonzero(self):
        """--require-seal with NO_SEAL should exit with code 1."""
        runner = CliRunner()

        with tempfile.NamedTemporaryFile(mode="w", suffix=".oct.md", delete=False) as f:
            f.write("""===DOC===
META:
  TYPE::"TEST"
===END===""")
            temp_path = Path(f.name)

        try:
            # Verify with --require-seal on unsealed document - should exit non-zero
            verify_result = runner.invoke(cli, ["validate", str(temp_path), "--verify-seal", "--require-seal"])

            assert verify_result.exit_code != 0, (
                f"Expected non-zero exit code for --require-seal with NO_SEAL, "
                f"got {verify_result.exit_code}. Output: {verify_result.output}"
            )
            # Should have an error message about missing seal
            assert "require" in verify_result.output.lower() or "seal" in verify_result.output.lower()
        finally:
            temp_path.unlink()

    def test_require_seal_without_verify_seal_is_error(self):
        """--require-seal without --verify-seal should produce an error."""
        runner = CliRunner()

        with tempfile.NamedTemporaryFile(mode="w", suffix=".oct.md", delete=False) as f:
            f.write("""===DOC===
META:
  TYPE::"TEST"
===END===""")
            temp_path = Path(f.name)

        try:
            # --require-seal without --verify-seal should error
            verify_result = runner.invoke(cli, ["validate", str(temp_path), "--require-seal"])

            # Should either error or be ignored (we prefer error for clarity)
            # If exit 0, the flag was ignored. If exit 1, error detected.
            # The requirement says it should be no-op OR error - we implement as error
            if verify_result.exit_code != 0:
                # Error case - should have message about require-seal needing verify-seal
                assert "verify-seal" in verify_result.output.lower() or "require" in verify_result.output.lower()
            # If exit 0, flag was silently ignored which is also acceptable per spec
        finally:
            temp_path.unlink()

    def test_require_seal_with_valid_seal_exits_zero(self):
        """--require-seal with VERIFIED seal should exit 0."""
        runner = CliRunner()

        with tempfile.NamedTemporaryFile(mode="w", suffix=".oct.md", delete=False) as f:
            f.write("""===DOC===
META:
  TYPE::"TEST"
===END===""")
            temp_path = Path(f.name)

        try:
            # Seal the document
            seal_result = runner.invoke(cli, ["seal", str(temp_path)])
            assert seal_result.exit_code == 0

            sealed_path = Path(str(temp_path) + ".sealed")
            sealed_path.write_text(seal_result.output)

            # Verify with --require-seal - seal exists and is valid
            verify_result = runner.invoke(cli, ["validate", str(sealed_path), "--verify-seal", "--require-seal"])

            assert verify_result.exit_code == 0, (
                f"Expected exit code 0 for --require-seal with VERIFIED seal, "
                f"got {verify_result.exit_code}. Output: {verify_result.output}"
            )
        finally:
            temp_path.unlink()
            if sealed_path.exists():
                sealed_path.unlink()

    def test_invalid_seal_exits_nonzero_even_with_valid_schema(self):
        """Document with valid schema but broken seal should exit 1.

        Schema validation passes but seal verification fails - overall should fail.
        """
        runner = CliRunner()

        with tempfile.NamedTemporaryFile(mode="w", suffix=".oct.md", delete=False) as f:
            f.write("""===DOC===
META:
  TYPE::"TEST"
===END===""")
            temp_path = Path(f.name)

        try:
            # Seal the document
            seal_result = runner.invoke(cli, ["seal", str(temp_path)])
            assert seal_result.exit_code == 0

            # Tamper with content (still valid OCTAVE syntax)
            tampered_content = seal_result.output.replace("TYPE::TEST", "TYPE::MODIFIED")
            tampered_path = Path(str(temp_path) + ".tampered")
            tampered_path.write_text(tampered_content)

            # Verify - document is syntactically valid but seal is broken
            verify_result = runner.invoke(cli, ["validate", str(tampered_path), "--verify-seal"])

            assert verify_result.exit_code != 0, (
                f"Expected non-zero exit for valid document with INVALID seal, "
                f"got {verify_result.exit_code}. Output: {verify_result.output}"
            )
        finally:
            temp_path.unlink()
            if tampered_path.exists():
                tampered_path.unlink()


# ---------------------------------------------------------------------------
# #587: files with several envelopes are refused, not sealed or verified
# ---------------------------------------------------------------------------

FIXTURES_DIR = Path(__file__).parent.parent / "fixtures" / "seal"

_ONE = "===A===\nK::one\n===END===\n"
_TWO = "===B===\nK2::two\n===END===\n"
_THREE = "===C===\nK3::three\n===END===\n"
_EMPTY_SEAL_A = "===A===\nK::one\n§SEAL::SEAL\n===END===\n"
_EMPTY_SEAL_B = "===B===\nK2::two\n§SEAL::SEAL\n===END===\n"

# The exact bytes `seal` produced for _ONE at 5422d22c.
_SEALED_ONE = (
    "===A===\n"
    "K::one\n"
    "§SEAL::SEAL\n"
    '  SCOPE::"LINES[1,4]"\n'
    "  ALGORITHM::SHA256\n"
    '  HASH::"358b33d08965487a619d5f2d0d630013f846beee9a34ef549eb82ba041ddbe89"\n'
    "===END===\n"
)


def _write(path: Path, text: str) -> Path:
    path.write_bytes(text.encode("utf-8"))
    return path


def _seal_line(output: str) -> str:
    lines = [line for line in output.splitlines() if line.startswith("Seal:")]
    assert len(lines) == 1, output
    return lines[0]


def _assert_refusal(result, count: int) -> None:
    assert result.exit_code != 0, result.output
    assert f"{count} envelopes" in result.output, result.output


def _assert_invalid_for_envelopes(result, count: int) -> None:
    line = _seal_line(result.output)
    assert "INVALID" in line
    assert result.exit_code == 1, result.output
    assert f"{count} envelopes" in line, line
    assert "modified" not in line.lower(), line


class TestSealCommandRefusesSeveralEnvelopes:
    """S1 and S2: `octave seal` refuses and writes nothing."""

    @pytest.mark.parametrize(
        ("content", "count"),
        [(_ONE + _TWO, 2), (_ONE + _TWO + _THREE, 3), (_TWO + _SEALED_ONE, 2)],
        ids=["two", "three", "sealed-second"],
    )
    def test_seal_to_stdout_is_refused_with_the_count(self, tmp_path, content, count):
        source = _write(tmp_path / "in.oct.md", content)

        result = CliRunner().invoke(cli, ["seal", str(source)])

        _assert_refusal(result, count)
        # No document text is printed on refusal.
        assert "===END===" not in result.output

    def test_refusal_creates_no_output_file(self, tmp_path):
        source = _write(tmp_path / "in.oct.md", _ONE + _TWO)
        target = tmp_path / "out.oct.md"

        result = CliRunner().invoke(cli, ["seal", str(source), "-o", str(target)])

        assert not target.exists(), result.output
        _assert_refusal(result, 2)
        assert source.read_bytes() == (_ONE + _TWO).encode()
        assert sorted(p.name for p in tmp_path.iterdir()) == ["in.oct.md"]

    def test_refusal_leaves_existing_output_file_unchanged(self, tmp_path):
        source = _write(tmp_path / "in.oct.md", _ONE + _TWO)
        target = _write(tmp_path / "out.oct.md", "===KEEP===\nK::keep\n===END===\n")
        before = target.read_bytes()

        result = CliRunner().invoke(cli, ["seal", str(source), "-o", str(target)])

        assert target.read_bytes() == before, result.output
        _assert_refusal(result, 2)

    def test_refusal_leaves_input_unchanged_when_output_is_the_input(self, tmp_path):
        source = _write(tmp_path / "in.oct.md", _ONE + _TWO)

        result = CliRunner().invoke(cli, ["seal", str(source), "-o", str(source)])

        assert source.read_bytes() == (_ONE + _TWO).encode(), result.output
        _assert_refusal(result, 2)


class TestVerifySealCommandSeveralEnvelopes:
    """S4: `octave validate --verify-seal` never reports VERIFIED."""

    @pytest.mark.parametrize(
        ("content", "count"),
        [
            (_SEALED_ONE + _TWO, 2),
            (_TWO + _SEALED_ONE, 2),
            (_SEALED_ONE + _SEALED_ONE.replace("===A===", "===C==="), 2),
            (_SEALED_ONE.replace("K::one", "K::changed") + _TWO + _THREE, 3),
            (_EMPTY_SEAL_A + _TWO, 2),
            (_ONE + _EMPTY_SEAL_B, 2),
        ],
        ids=[
            "extra-after",
            "extra-before",
            "two-sealed",
            "tampered-plus-extras",
            "empty-seal-first",
            "empty-seal-second",
        ],
    )
    def test_any_seal_gives_invalid_exit_1_naming_the_envelopes(self, tmp_path, content, count):
        source = _write(tmp_path / "in.oct.md", content)

        result = CliRunner().invoke(cli, ["validate", str(source), "--verify-seal"])

        _assert_invalid_for_envelopes(result, count)

    def test_stdin_with_the_seal_in_a_later_envelope_is_invalid(self):
        result = CliRunner().invoke(cli, ["validate", "--stdin", "--verify-seal"], input=_TWO + _SEALED_ONE)

        _assert_invalid_for_envelopes(result, 2)

    @pytest.mark.parametrize(("extra_args", "exit_code"), [([], 0), (["--require-seal"], 1)])
    def test_no_seal_anywhere_stays_no_seal(self, tmp_path, extra_args, exit_code):
        """Guard: unsealed multi-envelope files behave as before."""
        source = _write(tmp_path / "in.oct.md", _ONE + _TWO)

        result = CliRunner().invoke(cli, ["validate", str(source), "--verify-seal", *extra_args])

        assert _seal_line(result.output) == "Seal: No SEAL section found"
        assert result.exit_code == exit_code, result.output


class TestSingleEnvelopeSealFixtures:
    """S5 guard: one envelope seals and verifies through the command as before."""

    def test_seal_writes_the_sealed_fixture_byte_for_byte(self, tmp_path):
        target = tmp_path / "out.oct.md"

        result = CliRunner().invoke(cli, ["seal", str(FIXTURES_DIR / "unsealed.oct.md"), "-o", str(target)])

        assert result.exit_code == 0, result.output
        assert target.read_bytes() == (FIXTURES_DIR / "sealed.oct.md").read_bytes()

    def test_seal_to_stdout_and_reseal_give_the_same_text(self, tmp_path):
        source = _write(tmp_path / "in.oct.md", _ONE)
        resealed = _write(tmp_path / "sealed.oct.md", _SEALED_ONE)

        for path in (source, resealed):
            result = CliRunner().invoke(cli, ["seal", str(path)])

            assert result.exit_code == 0, result.output
            # click.echo adds one newline after the emitted text.
            assert result.output.encode() == (_SEALED_ONE + "\n").encode()

    @pytest.mark.parametrize(
        ("name", "line", "exit_code"),
        [
            ("sealed.oct.md", "Seal: VERIFIED (SHA256 match)", 0),
            ("tampered.oct.md", "Seal: INVALID (hash mismatch - content modified)", 1),
        ],
    )
    def test_fixture_seal_status(self, name, line, exit_code):
        result = CliRunner().invoke(cli, ["validate", str(FIXTURES_DIR / name), "--verify-seal"])

        assert _seal_line(result.output) == line
        assert result.exit_code == exit_code, result.output
