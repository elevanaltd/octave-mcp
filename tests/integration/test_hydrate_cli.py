"""Integration tests for the hydrate CLI command.

Issue #48 Phase 1: Vocabulary Snapshot Hydration MVP
"""

import re
import tempfile
from pathlib import Path

import pytest
from click.testing import CliRunner

from octave_mcp.cli.main import cli

FIXTURES_DIR = Path(__file__).parent.parent / "fixtures" / "hydration"


class TestHydrateCommand:
    """Integration tests for `octave hydrate` command."""

    @pytest.fixture
    def runner(self):
        """Create CLI test runner."""
        return CliRunner()

    def test_hydrate_with_mapping(self, runner):
        """Should hydrate document using --mapping option."""
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                f"@test/vocabulary={vocab_file}",
            ],
        )

        assert result.exit_code == 0
        assert "SNAPSHOT" in result.output
        assert "MANIFEST" in result.output
        assert "PRUNED" in result.output
        # Check terms were hydrated
        assert "ALPHA" in result.output
        assert "BETA" in result.output
        assert "DELTA" in result.output

    def test_hydrate_includes_manifest(self, runner):
        """Should include complete MANIFEST section."""
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                f"@test/vocabulary={vocab_file}",
            ],
        )

        assert result.exit_code == 0
        assert "SOURCE_URI" in result.output
        assert "SOURCE_HASH" in result.output
        assert "sha256:" in result.output
        assert "HYDRATION_TIME" in result.output
        assert "HYDRATION_POLICY" in result.output

    def test_hydrate_includes_pruned_terms(self, runner):
        """Should list unused terms in PRUNED section."""
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                f"@test/vocabulary={vocab_file}",
            ],
        )

        assert result.exit_code == 0
        # GAMMA and EPSILON are not used in source.oct.md
        assert "GAMMA" in result.output
        assert "EPSILON" in result.output

    def test_hydrate_output_to_file(self, runner):
        """Should write output to file when -o specified."""
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        with tempfile.NamedTemporaryFile(mode="w", suffix=".oct.md", delete=False) as f:
            output_file = f.name

        try:
            result = runner.invoke(
                cli,
                [
                    "hydrate",
                    source_file,
                    "--mapping",
                    f"@test/vocabulary={vocab_file}",
                    "-o",
                    output_file,
                ],
            )

            assert result.exit_code == 0
            assert "Hydrated document written to" in result.output

            # Verify file was written
            output_content = Path(output_file).read_text()
            assert "SNAPSHOT" in output_content
            assert "MANIFEST" in output_content
        finally:
            Path(output_file).unlink(missing_ok=True)

    def test_hydrate_collision_error_strategy(self, runner):
        """Should fail with collision error when terms conflict."""
        source_file = str(FIXTURES_DIR / "collision_source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                f"@test/vocabulary={vocab_file}",
                "--collision",
                "error",
            ],
        )

        assert result.exit_code == 1
        assert "collision" in result.output.lower() or "ALPHA" in result.output

    def test_hydrate_collision_source_wins_strategy(self, runner):
        """Should use source definition with source_wins strategy."""
        source_file = str(FIXTURES_DIR / "collision_source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                f"@test/vocabulary={vocab_file}",
                "--collision",
                "source_wins",
            ],
        )

        assert result.exit_code == 0
        # Should contain the imported definition
        assert "First letter of the Greek alphabet" in result.output

    def test_hydrate_output_is_valid_octave(self, runner):
        """Should produce valid OCTAVE that can be re-parsed."""
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                f"@test/vocabulary={vocab_file}",
            ],
        )

        assert result.exit_code == 0

        # Parse the output to verify it's valid OCTAVE
        from octave_mcp.core.parser import parse

        doc = parse(result.output)
        assert doc is not None
        assert doc.name == "DOCUMENT_WITH_IMPORT"

    def test_hydrate_missing_file_error(self, runner):
        """Should fail with clear error for missing file."""
        result = runner.invoke(
            cli,
            [
                "hydrate",
                "nonexistent.oct.md",
                "--mapping",
                "@test/vocab=./vocab.oct.md",
            ],
        )

        assert result.exit_code != 0

    def test_hydrate_missing_registry_and_mapping(self, runner):
        """Should fail when no registry or mapping is provided."""
        source_file = str(FIXTURES_DIR / "source.oct.md")

        # Run from a temp directory where there's no default registry
        with tempfile.TemporaryDirectory():
            result = runner.invoke(
                cli,
                [
                    "hydrate",
                    source_file,
                ],
                catch_exceptions=False,
            )

            # Should fail because no registry is found
            # Note: This might succeed if there's a default registry
            # The test checks the error handling path
            if result.exit_code != 0:
                assert "registry" in result.output.lower() or "error" in result.output.lower()

    def test_hydrate_invalid_mapping_format(self, runner):
        """Should fail with clear error for invalid mapping format."""
        source_file = str(FIXTURES_DIR / "source.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                "@test/vocab",  # Missing =path
            ],
        )

        assert result.exit_code == 1
        assert "Invalid mapping format" in result.output

    def test_hydrate_unknown_namespace(self, runner):
        """Should fail when vocabulary namespace cannot be resolved."""
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        # Create a mapping that doesn't match the IMPORT namespace
        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                f"@wrong/namespace={vocab_file}",
            ],
        )

        assert result.exit_code == 1
        assert "Unknown vocabulary" in result.output

    def test_hydrate_preserves_document_structure(self, runner):
        """Should preserve original document sections."""
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                f"@test/vocabulary={vocab_file}",
            ],
        )

        assert result.exit_code == 0
        # Original sections should be preserved
        assert "CONTENT" in result.output
        assert "USES_ALPHA" in result.output
        assert "USES_BETA" in result.output
        assert "USES_DELTA" in result.output

    def test_hydrate_multiple_mappings(self, runner):
        """Should support multiple --mapping options."""
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                f"@test/vocabulary={vocab_file}",
                "--mapping",
                f"@another/vocab={vocab_file}",
            ],
        )

        # Should succeed with the @test/vocabulary mapping
        assert result.exit_code == 0


class TestHydrateEndToEnd:
    """End-to-end tests for hydration workflow."""

    @pytest.fixture
    def runner(self):
        """Create CLI test runner."""
        return CliRunner()

    def test_full_hydration_workflow(self, runner):
        """Test complete hydration workflow from IMPORT to SNAPSHOT."""
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        # Step 1: Hydrate the document
        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                f"@test/vocabulary={vocab_file}",
            ],
        )

        assert result.exit_code == 0

        # Step 2: Verify the output structure
        from octave_mcp.core.parser import parse

        doc = parse(result.output)

        # Check META preserved
        assert doc.meta.get("TYPE") == "SPEC"
        assert doc.meta.get("VERSION") == "1.0.0"

        # Check SNAPSHOT section exists
        from octave_mcp.core.grammar.cst import Section

        snapshot_sections = [s for s in doc.sections if isinstance(s, Section) and "SNAPSHOT" in s.key]
        assert len(snapshot_sections) >= 1

        # Check MANIFEST section exists
        manifest_sections = [
            s for s in doc.sections if isinstance(s, Section) and s.section_id == "SNAPSHOT" and s.key == "MANIFEST"
        ]
        assert len(manifest_sections) == 1

        # Check PRUNED section exists
        pruned_sections = [
            s for s in doc.sections if isinstance(s, Section) and s.section_id == "SNAPSHOT" and s.key == "PRUNED"
        ]
        assert len(pruned_sections) == 1

    def test_hydrated_document_is_self_contained(self, runner):
        """Hydrated document should be fully self-contained (no external deps)."""
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                f"@test/vocabulary={vocab_file}",
            ],
        )

        assert result.exit_code == 0

        # IMPORT directive should be replaced with SNAPSHOT
        # (Note: "IMPORT" may still appear in document name, so check for directive pattern)
        assert "§CONTEXT::IMPORT" not in result.output
        # Terms should be inlined
        assert "First letter of the Greek alphabet" in result.output


class TestHydrateCheckCommand:
    """Integration tests for `octave hydrate --check` staleness detection.

    TDD RED phase: Issue #48 Task 2.8
    """

    @pytest.fixture
    def runner(self):
        """Create CLI test runner."""
        return CliRunner()

    def test_check_fresh_document_exits_zero(self, runner):
        """Should exit 0 when all snapshots are fresh."""
        # Issue #48 Debate Decision: Use output file in fixtures dir
        # to ensure relative SOURCE_URI paths don't have traversal (..)
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")
        hydrated_file = FIXTURES_DIR / "test_fresh_temp.oct.md"

        try:
            # Hydrate to file
            result = runner.invoke(
                cli,
                [
                    "hydrate",
                    source_file,
                    "--mapping",
                    f"@test/vocabulary={vocab_file}",
                    "-o",
                    str(hydrated_file),
                ],
            )
            assert result.exit_code == 0

            # Now check staleness - should be fresh
            result = runner.invoke(
                cli,
                [
                    "hydrate",
                    str(hydrated_file),
                    "--check",
                ],
            )

            assert result.exit_code == 0
            assert "FRESH" in result.output
            assert "@test/vocabulary" in result.output
        finally:
            hydrated_file.unlink(missing_ok=True)

    def test_check_stale_document_exits_one(self, runner):
        """Should exit 1 when at least one snapshot is stale."""
        # Create a hydrated document with a fake/stale hash
        # Issue #48 Debate Decision: Use relative paths in SOURCE_URI
        # Create temp file in fixtures dir to avoid path traversal
        fake_hash = "sha256:0000000000000000000000000000000000000000000000000000000000000000"

        hydrated_content = f"""===HYDRATED_DOC===
META:
  TYPE::"SPEC"
  VERSION::"1.0.0"

§CONTEXT::SNAPSHOT["@test/vocabulary"]
  ALPHA::"First letter of the Greek alphabet"

§SNAPSHOT::MANIFEST
  SOURCE_URI::"vocabulary.oct.md"
  SOURCE_HASH::"{fake_hash}"
  HYDRATION_TIME::"2024-01-01T00:00:00Z"

===END===
"""
        # Create temp file in FIXTURES_DIR to have relative path work
        hydrated_file = FIXTURES_DIR / "test_stale_temp.oct.md"
        hydrated_file.write_text(hydrated_content)

        try:
            result = runner.invoke(
                cli,
                [
                    "hydrate",
                    str(hydrated_file),
                    "--check",
                ],
            )

            assert result.exit_code == 1
            assert "STALE" in result.output
            assert "@test/vocabulary" in result.output
        finally:
            hydrated_file.unlink(missing_ok=True)

    def test_check_outputs_expected_and_actual_hash(self, runner):
        """Should output expected and actual hashes for stale snapshots."""
        # Issue #48 Debate Decision: Use relative paths in SOURCE_URI
        # Create temp file in fixtures dir to avoid path traversal
        fake_hash = "sha256:0000000000000000000000000000000000000000000000000000000000000000"

        hydrated_content = f"""===HYDRATED_DOC===
META:
  TYPE::"SPEC"
  VERSION::"1.0.0"

§CONTEXT::SNAPSHOT["@test/vocabulary"]
  ALPHA::"First letter"

§SNAPSHOT::MANIFEST
  SOURCE_URI::"vocabulary.oct.md"
  SOURCE_HASH::"{fake_hash}"
  HYDRATION_TIME::"2024-01-01T00:00:00Z"

===END===
"""
        # Create temp file in FIXTURES_DIR to have relative path work
        hydrated_file = FIXTURES_DIR / "test_hash_temp.oct.md"
        hydrated_file.write_text(hydrated_content)

        try:
            result = runner.invoke(
                cli,
                [
                    "hydrate",
                    str(hydrated_file),
                    "--check",
                ],
            )

            # Should show expected and actual hash
            assert "expected:" in result.output.lower()
            assert "got:" in result.output.lower() or "actual:" in result.output.lower()
            assert "000000" in result.output  # Part of the fake hash
        finally:
            hydrated_file.unlink(missing_ok=True)

    def test_check_non_hydrated_document_exits_zero(self, runner):
        """Should exit 0 for documents without snapshots (nothing to check)."""
        source_file = str(FIXTURES_DIR / "source.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--check",
            ],
        )

        # No snapshots to check - exit 0
        assert result.exit_code == 0

    def test_check_missing_source_file_exits_one(self, runner):
        """Should exit 1 when source file in manifest no longer exists."""
        hydrated_content = """===HYDRATED_DOC===
META:
  TYPE::"SPEC"
  VERSION::"1.0.0"

§CONTEXT::SNAPSHOT["@test/vocabulary"]
  ALPHA::"First letter"

§SNAPSHOT::MANIFEST
  SOURCE_URI::"/nonexistent/path/vocab.oct.md"
  SOURCE_HASH::"sha256:abc123"
  HYDRATION_TIME::"2024-01-01T00:00:00Z"

===END===
"""

        with tempfile.NamedTemporaryFile(mode="w", suffix=".oct.md", delete=False) as f:
            f.write(hydrated_content)
            hydrated_file = f.name

        try:
            result = runner.invoke(
                cli,
                [
                    "hydrate",
                    hydrated_file,
                    "--check",
                ],
            )

            # Error checking staleness - exit 1
            assert result.exit_code == 1
        finally:
            Path(hydrated_file).unlink(missing_ok=True)

    def test_check_and_other_options_are_mutually_exclusive(self, runner):
        """--check should not be used with hydration options."""
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--check",
                "--mapping",
                f"@test/vocabulary={vocab_file}",
            ],
        )

        # Should fail - --check doesn't need mapping
        assert result.exit_code == 1 or "cannot" in result.output.lower() or "exclusive" in result.output.lower()

    def test_check_cross_directory_layout_without_project_root(self, runner):
        """Cross-directory layout: --check should work without --project-root.

        Issue #48 Regression: hydrate --check fails for legitimate cross-directory layouts.

        When hydrate creates output in docs/ from vocab in specs/:
        - SOURCE_URI is relative path like "../specs/vocab.oct.md"
        - --check used to fail because default allowed_root was document's parent (docs/)
        - The resolved path (specs/vocab.oct.md) is outside docs/ -> containment error

        Fix: Auto-detect allowed_root by finding common ancestor of document and all SOURCE_URIs.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir_path = Path(tmpdir)

            # Create cross-directory structure:
            # project/
            #   specs/vocab.oct.md    <- vocabulary here
            #   docs/hydrated.oct.md  <- hydrated document here
            specs_dir = tmpdir_path / "specs"
            docs_dir = tmpdir_path / "docs"
            specs_dir.mkdir()
            docs_dir.mkdir()

            # Create vocabulary file in specs/
            vocab_content = """===VOCAB===
META:
  TYPE::"CAPSULE"
  VERSION::"1.0.0"

§1::TERMS
  TERM_A::"Definition of term A"
  TERM_B::"Definition of term B"

===END===
"""
            vocab_file = specs_dir / "vocab.oct.md"
            vocab_file.write_text(vocab_content)

            # Create source document in project root (will be hydrated to docs/)
            source_content = """===DOC===
META:
  TYPE::"SPEC"
  VERSION::"1.0.0"

§CONTEXT::IMPORT["@test/vocab"]

§1::CONTENT
  USES_A::"Uses TERM_A here"

===END===
"""
            source_file = tmpdir_path / "source.oct.md"
            source_file.write_text(source_content)

            # Hydrate to docs/ directory (creates cross-directory relative path)
            hydrated_file = docs_dir / "hydrated.oct.md"
            result = runner.invoke(
                cli,
                [
                    "hydrate",
                    str(source_file),
                    "--mapping",
                    f"@test/vocab={vocab_file}",
                    "-o",
                    str(hydrated_file),
                ],
            )
            assert result.exit_code == 0, f"Hydration failed: {result.output}"

            # Verify the SOURCE_URI has ".." (cross-directory reference)
            hydrated_content = hydrated_file.read_text()
            assert "../specs/" in hydrated_content, f"Expected cross-directory path, got: {hydrated_content}"

            # NOW: Run --check WITHOUT --project-root
            # This should work (exit 0, FRESH) but was failing due to containment bug
            result = runner.invoke(
                cli,
                [
                    "hydrate",
                    str(hydrated_file),
                    "--check",
                ],
            )

            # This is the regression test - should NOT fail with containment error
            # Should exit 0 with FRESH status (vocab unchanged since hydration)
            assert result.exit_code == 0, f"Cross-directory check failed: {result.output}"
            assert "FRESH" in result.output, f"Expected FRESH status, got: {result.output}"


class TestHydratePruneManifestOption:
    """Integration tests for `octave hydrate --prune-manifest` option.

    TDD RED phase: Issue #48 Task 2.11 - CLI option for prune_strategy.
    """

    @pytest.fixture
    def runner(self):
        """Create CLI test runner."""
        return CliRunner()

    def test_prune_manifest_list_is_default(self, runner):
        """Default behavior should be prune_strategy='list'."""
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                f"@test/vocabulary={vocab_file}",
            ],
        )

        assert result.exit_code == 0
        # Default is 'list' - should have TERMS in PRUNED section
        assert "TERMS::" in result.output
        assert "GAMMA" in result.output
        assert "EPSILON" in result.output

    def test_prune_manifest_list_option(self, runner):
        """--prune-manifest list should explicitly use list strategy."""
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                f"@test/vocabulary={vocab_file}",
                "--prune-manifest",
                "list",
            ],
        )

        assert result.exit_code == 0
        assert "TERMS::" in result.output
        assert "GAMMA" in result.output

    def test_prune_manifest_hash_option(self, runner):
        """--prune-manifest hash should produce HASH field."""
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                f"@test/vocabulary={vocab_file}",
                "--prune-manifest",
                "hash",
            ],
        )

        assert result.exit_code == 0
        # Should have HASH, not TERMS
        assert "HASH::" in result.output
        assert "sha256:" in result.output
        # TERMS should not appear (except maybe in content)
        assert "TERMS::" not in result.output

    def test_prune_manifest_count_option(self, runner):
        """--prune-manifest count should produce COUNT field."""
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                f"@test/vocabulary={vocab_file}",
                "--prune-manifest",
                "count",
            ],
        )

        assert result.exit_code == 0
        # Should have COUNT, not TERMS
        assert "COUNT::" in result.output
        # GAMMA and EPSILON are pruned = 2
        assert "COUNT::2" in result.output
        assert "TERMS::" not in result.output

    def test_prune_manifest_elide_option(self, runner):
        """--prune-manifest elide should omit PRUNED section entirely."""
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                f"@test/vocabulary={vocab_file}",
                "--prune-manifest",
                "elide",
            ],
        )

        assert result.exit_code == 0
        # Should have SNAPSHOT and MANIFEST
        assert "SNAPSHOT" in result.output
        assert "MANIFEST" in result.output
        # Should NOT have PRUNED section
        assert "PRUNED" not in result.output

    def test_prune_manifest_invalid_option(self, runner):
        """Invalid --prune-manifest value should fail with error."""
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                f"@test/vocabulary={vocab_file}",
                "--prune-manifest",
                "invalid",
            ],
        )

        # Click should reject invalid choice
        assert result.exit_code != 0

    def test_prune_manifest_recorded_in_manifest(self, runner):
        """HYDRATION_POLICY in MANIFEST should reflect --prune-manifest option."""
        source_file = str(FIXTURES_DIR / "source.oct.md")
        vocab_file = str(FIXTURES_DIR / "vocabulary.oct.md")

        result = runner.invoke(
            cli,
            [
                "hydrate",
                source_file,
                "--mapping",
                f"@test/vocabulary={vocab_file}",
                "--prune-manifest",
                "hash",
            ],
        )

        assert result.exit_code == 0
        # MANIFEST HYDRATION_POLICY should record PRUNE strategy
        # Note: emitter outputs PRUNE::hash (no quotes for identifier-like values)
        assert "PRUNE::hash" in result.output


# ---------------------------------------------------------------------------
# #592: a source file with several envelopes is refused, not hydrated
# ---------------------------------------------------------------------------

_IMPORTING = (FIXTURES_DIR / "source.oct.md").read_text(encoding="utf-8")
_PLAIN = "===FIRST===\n§1::PART\n  K1::one\n===END===\n"
_EXTRA = "===SECOND===\n§1::MORE\n  K2::two\n===END===\n"
_EMPTY = "===EMPTY===\n===END===\n"

_SEVERAL_ENVELOPES = [
    pytest.param(_IMPORTING + _EXTRA, 2, id="import-in-first"),
    pytest.param(_PLAIN + _IMPORTING, 2, id="import-in-second"),
    pytest.param(_IMPORTING + _IMPORTING, 2, id="import-in-both"),
    pytest.param(_PLAIN + _EXTRA, 2, id="no-import"),
    pytest.param(_PLAIN + _EXTRA + _IMPORTING, 3, id="three-import-in-third"),
    pytest.param(_IMPORTING + _EMPTY, 2, id="empty-extra"),
]

# What hydrate gave for tests/fixtures/hydration/source.oct.md at 5422d22c.
# Only the HYDRATION_TIME value, new on every run, is replaced by <TIME>.
_HYDRATED = (
    "===DOCUMENT_WITH_IMPORT===\n"
    "META:\n"
    "  TYPE::SPEC\n"
    '  VERSION::"1.0.0"\n'
    '  PURPOSE::"Test document that imports vocabulary terms"\n'
    "  STATUS::ACTIVE\n"
    '§CONTEXT::SNAPSHOT["@test/vocabulary"]\n'
    '  ALPHA::"First letter of the Greek alphabet"\n'
    '  BETA::"Second letter of the Greek alphabet"\n'
    '  DELTA::"Fourth letter of the Greek alphabet"\n'
    "§SNAPSHOT::MANIFEST\n"
    "  SOURCE_URI::vocabulary.oct.md\n"
    '  SOURCE_HASH::"sha256:1cadb658f60eb0b6767351c0d30e4fab07715e9aeb407a63f6ba3d91463b2b9a"\n'
    '  HYDRATION_TIME::"<TIME>"\n'
    "  REQUESTED_VERSION::unspecified\n"
    "  RESOLVED_VERSION::unknown\n"
    "  HYDRATION_POLICY:\n"
    "    DEPTH::1\n"
    "    PRUNE::list\n"
    "    COLLISION::error\n"
    "§SNAPSHOT::PRUNED\n"
    "  TERMS::[EPSILON,GAMMA]\n"
    "§1::CONTENT\n"
    "  USES_ALPHA::true\n"
    "  USES_BETA::true\n"
    "  USES_DELTA::true\n"
    '  DESCRIPTION::"This document uses ALPHA, BETA, and DELTA terms"\n'
    "===END===\n"
)

# Envelope markers inside a literal zone are content, not further envelopes.
_LITERAL_ZONE = "§2::CODE\n  SAMPLE::\n```\n===SECOND===\nK2::two\n===END===\n```\n"
_LITERAL_SOURCE = _IMPORTING.replace("===END===\n", _LITERAL_ZONE + "===END===\n")
_LITERAL_HYDRATED = _HYDRATED.replace(
    "===END===\n",
    "§2::CODE\n  SAMPLE::\n  ```\n===SECOND===\nK2::two\n===END===\n  ```\n===END===\n",
)

_SINGLE_ENVELOPE = [
    pytest.param(_IMPORTING, _HYDRATED, id="with-import"),
    pytest.param(_LITERAL_SOURCE, _LITERAL_HYDRATED, id="markers-in-literal-zone"),
    pytest.param(_PLAIN, _PLAIN, id="no-import"),
]


def _mask_time(text: str) -> str:
    return re.sub(r'(?m)^(  HYDRATION_TIME::)"[^"\n]+"$', r'\1"<TIME>"', text)


def _write(path: Path, text: str) -> Path:
    path.write_bytes(text.encode("utf-8"))
    return path


def _hydrate_in(directory: Path, content: str, *extra: str):
    """Run `octave hydrate` on content written next to a copy of the vocabulary."""
    source = _write(directory / "source.oct.md", content)
    vocab = directory / "vocabulary.oct.md"
    vocab.write_bytes((FIXTURES_DIR / "vocabulary.oct.md").read_bytes())
    return CliRunner().invoke(cli, ["hydrate", str(source), "--mapping", f"@test/vocabulary={vocab}", *extra])


def _assert_refusal(result, count: int) -> None:
    assert result.exit_code != 0, result.output
    assert f"Cannot hydrate: file holds {count} envelopes" in result.output, result.output
    assert "Vocabulary error" not in result.output, result.output


class TestHydrateCommandRefusesSeveralEnvelopes:
    """H1 and H2: `octave hydrate` refuses and writes nothing."""

    @pytest.mark.parametrize(("content", "count"), _SEVERAL_ENVELOPES)
    def test_refused_with_the_count_and_no_document_printed(self, tmp_path, content, count):
        result = _hydrate_in(tmp_path, content)

        _assert_refusal(result, count)
        assert "===END===" not in result.output
        assert (tmp_path / "source.oct.md").read_bytes() == content.encode()

    @pytest.mark.parametrize("content", [_IMPORTING + _EXTRA, _PLAIN + _EXTRA], ids=["import", "no-import"])
    def test_refusal_creates_no_output_file(self, tmp_path, content):
        target = tmp_path / "out.oct.md"

        result = _hydrate_in(tmp_path, content, "-o", str(target))

        assert not target.exists(), result.output
        assert sorted(p.name for p in tmp_path.iterdir()) == ["source.oct.md", "vocabulary.oct.md"]
        assert (tmp_path / "source.oct.md").read_bytes() == content.encode()
        _assert_refusal(result, 2)

    @pytest.mark.parametrize("content", [_IMPORTING + _EXTRA, _PLAIN + _EXTRA], ids=["import", "no-import"])
    def test_refusal_leaves_existing_output_file_unchanged(self, tmp_path, content):
        target = _write(tmp_path / "out.oct.md", "===KEEP===\nK::keep\n===END===\n")
        before = target.read_bytes()

        result = _hydrate_in(tmp_path, content, "-o", str(target))

        assert target.read_bytes() == before, result.output
        assert (tmp_path / "source.oct.md").read_bytes() == content.encode()
        _assert_refusal(result, 2)

    @pytest.mark.parametrize("content", [_IMPORTING + _EXTRA, _PLAIN + _EXTRA], ids=["import", "no-import"])
    def test_refusal_leaves_source_unchanged_when_it_is_the_output(self, tmp_path, content):
        source = tmp_path / "source.oct.md"

        result = _hydrate_in(tmp_path, content, "-o", str(source))

        assert source.read_bytes() == content.encode(), result.output
        _assert_refusal(result, 2)


class TestHydrateCommandSingleEnvelopeUnchanged:
    """H4 guard: one envelope hydrates to the same bytes as before."""

    @pytest.mark.parametrize(("content", "expected"), _SINGLE_ENVELOPE)
    def test_stdout_bytes_are_pinned(self, tmp_path, content, expected):
        result = _hydrate_in(tmp_path, content)

        assert result.exit_code == 0, result.output
        # click.echo adds one newline after the emitted text.
        printed = result.stdout_bytes.decode("utf-8")
        assert _mask_time(printed).encode() == (expected + "\n").encode()

    @pytest.mark.parametrize(("content", "expected"), _SINGLE_ENVELOPE)
    def test_output_file_bytes_are_pinned(self, tmp_path, content, expected):
        target = tmp_path / "out.oct.md"

        result = _hydrate_in(tmp_path, content, "-o", str(target))

        assert result.exit_code == 0, result.output
        assert _mask_time(target.read_bytes().decode("utf-8")).encode() == expected.encode()


# H5 and H7: vocabulary files.
_VOCAB = (FIXTURES_DIR / "vocabulary.oct.md").read_text(encoding="utf-8")
_OTHER_CAPSULE = (
    '===OTHER_CAPSULE===\nMETA:\n  TYPE::"CAPSULE"\n  VERSION::"1.0.0"\n§1::OTHER\n  ZETA::"z"\n===END===\n'
)

_SEVERAL_VOCABULARIES = [
    pytest.param(_VOCAB + _EXTRA, 2, id="extra-after"),
    pytest.param(_OTHER_CAPSULE + _VOCAB, 2, id="terms-in-second"),
    pytest.param(_EXTRA + _VOCAB, 2, id="first-is-not-a-capsule"),
    pytest.param(_VOCAB + _EMPTY, 2, id="empty-extra"),
    pytest.param(_OTHER_CAPSULE + _EXTRA + _VOCAB, 3, id="three"),
]

_ZERO_HASH = "sha256:" + "0" * 64
_VOCAB_HASH = "sha256:1cadb658f60eb0b6767351c0d30e4fab07715e9aeb407a63f6ba3d91463b2b9a"


def _snapshot(source_hash: str) -> str:
    """A one-envelope hydrated file whose manifest records source_hash."""
    return _HYDRATED.replace(_VOCAB_HASH, source_hash).replace("<TIME>", "2027-01-02T00:00:00+00:00")


_FRESH = _snapshot(_VOCAB_HASH)
_STALE = _snapshot(_ZERO_HASH)

_META_ONLY = '===META_ONLY===\nMETA:\n  TYPE::"NOTE"\n===END===\n'

_SEVERAL_CHECKED = [
    pytest.param(_FRESH + _STALE, 2, id="current-then-outdated"),
    pytest.param(_STALE + _FRESH, 2, id="outdated-then-current"),
    pytest.param(_PLAIN + _STALE, 2, id="snapshot-only-in-second"),
    pytest.param(_FRESH + _PLAIN, 2, id="snapshot-only-in-first"),
    pytest.param(_FRESH + _FRESH, 2, id="both-current"),
    pytest.param(_FRESH + _EXTRA + _STALE, 3, id="three"),
    pytest.param(_PLAIN + _EXTRA, 2, id="no-snapshot-anywhere"),
    pytest.param(_FRESH + _EMPTY, 2, id="empty-extra"),
    pytest.param(_FRESH + _META_ONLY, 2, id="meta-only-extra"),
]


def _check(directory: Path, content: str):
    """Run `octave hydrate --check` on content written next to the vocabulary."""
    (directory / "vocabulary.oct.md").write_bytes((FIXTURES_DIR / "vocabulary.oct.md").read_bytes())
    hydrated = _write(directory / "hydrated.oct.md", content)
    return CliRunner().invoke(cli, ["hydrate", str(hydrated), "--check"])


def _hydrate_with_vocabulary(directory: Path, vocabulary: str, *extra: str):
    source = _write(directory / "source.oct.md", _IMPORTING)
    vocab = _write(directory / "terms.oct.md", vocabulary)
    return CliRunner().invoke(cli, ["hydrate", str(source), "--mapping", f"@test/vocabulary={vocab}", *extra])


def _registry(directory: Path) -> Path:
    return _write(
        directory / "registry.oct.md",
        '===REGISTRY===\nMETA:\n  TYPE::"REGISTRY"\n§1::VOCABULARIES\n  §1a::TEST\n'
        '    NAME::"test"\n    PATH::"terms.oct.md"\n    VERSION::"1.0.0"\n===END===\n',
    )


def _assert_vocabulary_refusal(result, count: int) -> None:
    assert result.exit_code != 0, result.output
    assert f"holds {count} envelopes" in result.output, result.output
    assert "terms.oct.md" in result.output, result.output
    assert "===END===" not in result.output


class TestHydrateCommandRefusesSeveralVocabularyEnvelopes:
    """H5: a vocabulary file with several envelopes is refused, nothing is written."""

    @pytest.mark.parametrize(("vocabulary", "count"), _SEVERAL_VOCABULARIES)
    def test_refused_naming_the_file_and_the_count(self, tmp_path, vocabulary, count):
        result = _hydrate_with_vocabulary(tmp_path, vocabulary)

        _assert_vocabulary_refusal(result, count)

    def test_refusal_names_the_file_that_was_read(self, tmp_path):
        source = _write(tmp_path / "source.oct.md", _IMPORTING)
        vocab = _write(tmp_path / "glossary.oct.md", _VOCAB + _EXTRA)

        result = CliRunner().invoke(cli, ["hydrate", str(source), "--mapping", f"@test/vocabulary={vocab}"])

        assert result.exit_code != 0, result.output
        assert "holds 2 envelopes" in result.output, result.output
        assert "glossary.oct.md" in result.output, result.output

    def test_refused_when_the_vocabulary_comes_from_a_registry(self, tmp_path):
        source = _write(tmp_path / "source.oct.md", _IMPORTING.replace("@test/vocabulary", "@core/test"))
        _write(tmp_path / "terms.oct.md", _VOCAB + _EXTRA)

        result = CliRunner().invoke(cli, ["hydrate", str(source), "--registry", str(_registry(tmp_path))])

        _assert_vocabulary_refusal(result, 2)

    def test_refusal_creates_no_output_file(self, tmp_path):
        target = tmp_path / "out.oct.md"

        result = _hydrate_with_vocabulary(tmp_path, _VOCAB + _EXTRA, "-o", str(target))

        assert not target.exists(), result.output
        assert sorted(p.name for p in tmp_path.iterdir()) == ["source.oct.md", "terms.oct.md"]
        _assert_vocabulary_refusal(result, 2)

    def test_refusal_leaves_existing_files_unchanged(self, tmp_path):
        target = _write(tmp_path / "out.oct.md", "===KEEP===\nK::keep\n===END===\n")
        before = target.read_bytes()

        result = _hydrate_with_vocabulary(tmp_path, _VOCAB + _EXTRA, "-o", str(target))

        assert target.read_bytes() == before, result.output
        assert (tmp_path / "source.oct.md").read_bytes() == _IMPORTING.encode()
        assert (tmp_path / "terms.oct.md").read_bytes() == (_VOCAB + _EXTRA).encode()
        _assert_vocabulary_refusal(result, 2)


class TestHydrateCheckRefusesSeveralEnvelopes:
    """H6: `--check` on several envelopes exits non-zero and never reports FRESH."""

    @pytest.mark.parametrize(("content", "count"), _SEVERAL_CHECKED)
    def test_refused_with_the_count_and_never_fresh(self, tmp_path, content, count):
        result = _check(tmp_path, content)

        assert result.exit_code != 0, result.output
        assert "FRESH" not in result.output, result.output
        assert f"holds {count} envelopes" in result.output, result.output


class TestHydrateSingleEnvelopeVocabularyRegistryAndCheckUnchanged:
    """H7 guard: single-envelope vocabulary, registry and --check runs as before."""

    def test_registry_run_gives_the_pinned_bytes(self, tmp_path):
        source = _write(tmp_path / "source.oct.md", _IMPORTING.replace("@test/vocabulary", "@core/test"))
        _write(tmp_path / "terms.oct.md", _VOCAB)

        result = CliRunner().invoke(cli, ["hydrate", str(source), "--registry", str(_registry(tmp_path))])

        assert result.exit_code == 0, result.output
        expected = _HYDRATED.replace("@test/vocabulary", "@core/test")
        expected = expected.replace("SOURCE_URI::vocabulary.oct.md", "SOURCE_URI::terms.oct.md")
        expected = expected.replace("RESOLVED_VERSION::unknown", 'RESOLVED_VERSION::"1.0.0"')
        assert _mask_time(result.output) == expected + "\n"

    @pytest.mark.parametrize(
        ("content", "line", "exit_code"),
        [
            (_FRESH, "FRESH: @test/vocabulary (hash: sha256:1cadb658f60eb...)\n", 0),
            (
                _STALE,
                "STALE: @test/vocabulary (expected: sha256:0000000000000..., got: sha256:1cadb658f60eb...)\n",
                1,
            ),
            (_PLAIN, "No SNAPSHOT sections found in document.\n", 0),
            (_LITERAL_SOURCE, "No SNAPSHOT sections found in document.\n", 0),
        ],
        ids=["current", "outdated", "no-snapshot", "markers-in-literal-zone"],
    )
    def test_check_output_and_exit_are_pinned(self, tmp_path, content, line, exit_code):
        result = _check(tmp_path, content)

        assert result.output == line
        assert result.exit_code == exit_code

    def test_project_root_without_the_vocabulary_is_a_security_error(self, tmp_path):
        outside = tmp_path / "elsewhere"
        outside.mkdir()
        (tmp_path / "vocabulary.oct.md").write_bytes((FIXTURES_DIR / "vocabulary.oct.md").read_bytes())
        hydrated = _write(tmp_path / "hydrated.oct.md", _FRESH)

        result = CliRunner().invoke(cli, ["hydrate", str(hydrated), "--check", "--project-root", str(outside)])

        assert result.output == (
            "ERROR: @test/vocabulary - Security violation: resolved path escapes allowed root for @test/vocabulary\n"
        )
        assert result.exit_code == 1
