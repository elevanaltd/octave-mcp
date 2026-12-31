# OCTAVE-MCP-NORTH-STAR-I2-SUMMARY-RESTORE-20261231

## Decision

In `.hestai/north-star/000-OCTAVE-MCP-NORTH-STAR-SUMMARY.oct.md`, the `STATEMENT` of `I2<DETERMINISTIC_ABSENCE>` is restored from `"distinguish_absent∨"` to `distinguish_absent_null_default`.

## Why

The line was cut short. The full North Star (`.hestai/north-star/000-OCTAVE-MCP-NORTH-STAR.md`, I2) distinguishes absent, null and default. The summary had `STATEMENT::distinguish_absent_null_default` until commit `b9b3420` (2026-02-16), which replaced it with the cut-short text, when the file was at `.hestai/workflow/`.

## Meaning

The meaning of I2 is unchanged. The full North Star is not edited.

## Who and when

The operator, 2026-12-31, answering the recommendation to restore the line as `distinguish_absent_null_default`:

> "go with recs and I've started one lane (octave-ho) for #573 and #574."

> "go with recs for all 8 now"

The control room decided that one PR carries the line and this record. The quotes reached the authoring agent as a relay from the control room; it did not read them in the operator's transcript.
