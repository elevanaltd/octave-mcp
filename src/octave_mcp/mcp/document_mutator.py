"""DocumentMutator — the domain-mutation layer for changes-mode (GH#487 / STRATEGY_S3).

The root architectural pattern this module closes is ``ABSENT_DOMAIN_MUTATION_LAYER``:
STRATEGY_S1 split ``write.py`` into peer modules, but the *transition logic* (Q1 full
replace, Defect-2 scalar<->BLOCK resolution, MERGE-vs-REPLACE discrimination) and the
structural *AST synthesis* (constructing ``dirty=True`` Block / Assignment nodes) were
still latent and scattered across ``write.py:_apply_changes`` and ``write_mutation.py``.

The SEAM (CDV R2 anti-drift):
  - ``DocumentMutator`` OWNS transition logic + structural AST synthesis. It produces a
    mutated ``Document`` whose changed subtrees are born-/marked-``dirty`` AST nodes
    carrying only semantic content (key, children, value) and the dirty flags. It NEVER
    produces bytes and NEVER computes indentation.
  - The emitter (``core/emitter.py``, driven by ``write_format.py`` Strategy A) remains the
    SOLE canonicalizer-to-bytes. ``emit_block`` / ``emit_assignment`` derive indentation
    purely from recursion depth, so a born-dirty synthetic ``Block`` emits with correct
    indentation *by construction* — no node indentation metadata is required.

B-1 (this commit) is a PURE RELOCATION: the per-key body of ``WriteTool._apply_changes``
moved behind ``DocumentMutator.apply_change`` with ZERO behaviour change. The
``DocumentMutator`` delegates back to the owning ``WriteTool`` for path-resolution helpers
(``_find_block``, ``_apply_block_change``, ``_apply_section_change``, ``_is_anchored_change``,
``_resolve_anchored_change``) that remain on the tool. Subsequent commits (B-2..B-6) flip the
semantic behaviours behind this single API.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from octave_mcp.core.grammar import tier_normalize
from octave_mcp.core.grammar.cst import (
    Assignment,
    Block,
    Section,
)
from octave_mcp.mcp.write_mutation import (
    _SECTION_PATH_RE,
    _apply_array_op_inplace,
    _extract_op_descriptor,
    _is_delete_sentinel,
    _is_op_descriptor,
    _mark_dirty,
    _normalize_value_for_ast,
    _normalize_value_for_ast_preserving,
)

if TYPE_CHECKING:
    from octave_mcp.mcp.write import WriteTool


@dataclass(frozen=True)
class ChangeRoute:
    """Which DocumentMutator branch handles one changes-mode key (PR-2).

    ``kind`` is one of: ``section_child``, ``noop``, ``meta_flat_atom``,
    ``meta_field``, ``meta_whole``, ``block_child``, ``top_delete``,
    ``block_full_replace``, ``anchored``, ``top_merge``, ``top_array_op``,
    ``top_block_to_scalar``, ``top_assignment``.
    """

    kind: str
    section_id: str | None = None
    section_name: str | None = None
    child_key: str | None = None
    parent_key: str | None = None
    index: int | None = None


def has_meta_field(doc: Any, field_name: str) -> bool:
    """Whether ``META.<field_name>`` names an existing field: a key of the
    ``META:`` block, or a flat atom in an ``===META===`` envelope."""
    return field_name in doc.meta or (
        doc.name == "META" and any(isinstance(s, Assignment) and s.key == field_name for s in doc.sections)
    )


def resolve_change_route(tool: WriteTool, doc: Any, key: str, new_value: Any) -> ChangeRoute:
    """Resolve a change path to the mutator branch that applies it, without
    mutating ``doc``.

    The conditions are the mutator's own, in its own order:
    ``DocumentMutator.apply_change`` dispatches on the result, and the
    tool-fidelity C2 check resolves the same path text with it against both
    the baseline AST and the re-parsed output AST (build plan section 3, C2
    path resolution), so the two cannot drift.
    """
    if key.startswith("§"):
        match = _SECTION_PATH_RE.match(key)
        if not match:
            return ChangeRoute("noop")
        section_id, section_name, child_key = match.groups()
        return ChangeRoute("section_child", section_id=section_id, section_name=section_name, child_key=child_key)
    if key.startswith("META."):
        field_name = key[5:]
        if doc.name == "META":
            for idx, section in enumerate(doc.sections):
                if isinstance(section, Assignment) and section.key == field_name:
                    return ChangeRoute("meta_flat_atom", index=idx)
        return ChangeRoute("meta_field")
    if key == "META" and isinstance(new_value, dict):
        return ChangeRoute("meta_whole")
    if (
        "." in key
        and key.count(".") == 1
        and tool._find_block(doc, key.split(".", 1)[0]) is not None
        and not any(isinstance(s, Assignment) and s.key == key for s in doc.sections)
    ):
        parent_key, _, child_key = key.partition(".")
        return ChangeRoute("block_child", parent_key=parent_key, child_key=child_key)
    if _is_delete_sentinel(new_value) and not tool._is_anchored_change(doc, key):
        return ChangeRoute("top_delete")
    if isinstance(new_value, dict) and not _is_op_descriptor(new_value) and tool._find_block(doc, key) is not None:
        return ChangeRoute("block_full_replace")
    if tool._is_anchored_change(doc, key):
        return ChangeRoute("anchored")
    op, _payload, _ = _extract_op_descriptor(new_value)
    if op == "MERGE":
        return ChangeRoute("top_merge")
    if op in ("APPEND", "PREPEND"):
        return ChangeRoute("top_array_op")
    if any(isinstance(s, Block) and s.key == key for s in doc.sections):
        return ChangeRoute("top_block_to_scalar")
    return ChangeRoute("top_assignment")


class DocumentMutator:
    """Owns transition logic + structural AST synthesis for changes-mode.

    Emits ``dirty=True`` nodes; never produces bytes (the emitter owns canon).
    """

    def __init__(self, tool: WriteTool) -> None:
        # The owning WriteTool supplies path-resolution helpers that remain its
        # responsibility (block/section finding, anchored-path resolution).
        self._tool = tool

    def apply_change(self, doc: Any, key: str, new_value: Any) -> None:
        """Apply a single changes-mode key/value mutation to ``doc`` in place.

        This is the per-key body relocated verbatim from ``WriteTool._apply_changes``
        (B-1, no behaviour change). Path validation / fail-fast is still performed by
        the caller (``WriteTool._apply_changes`` runs ``_validate_change_paths`` first).

        Tool-fidelity PR-2: which branch handles the key is decided once by
        :func:`resolve_change_route`, the same resolver the C2 fidelity check
        uses, so the mutator and the check cannot drift.
        """
        tool = self._tool
        route = resolve_change_route(tool, doc, key, new_value)

        # GH#353: Section-prefixed paths (§N.KEY or §N::NAME.KEY)
        if route.kind in ("section_child", "noop"):
            match = _SECTION_PATH_RE.match(key)
            if match:
                section_id, section_name, child_key = match.groups()
                tool._apply_section_change(doc, key, section_id, section_name, child_key, new_value)
            # Invalid section paths already rejected by _validate_change_paths
            return

        # Check for dot-notation: META.FIELD
        if route.kind in ("meta_flat_atom", "meta_field"):
            # Extract the field name after "META."
            field_name = key[5:]  # Remove "META." prefix

            # GH #447: I3 (MIRROR_CONSTRAINT) + I1 (SYNTACTIC_FIDELITY)
            # mutate-in-place contract. When a META envelope was parsed
            # with FLAT-form atoms (no ``META:`` block prefix), the
            # parser puts each atom in ``doc.sections`` as a top-level
            # ``Assignment`` rather than into the ``doc.meta`` dict. The
            # original ``META.<field>`` resolver wrote unconditionally
            # to ``doc.meta`` which on emit produced a NEW canonical
            # ``META:`` block alongside the surviving flat atom —
            # duplicate-key, form switch, I3 violation. We must locate
            # the existing flat atom FIRST and mutate it in place;
            # only when no flat atom exists do we fall through to the
            # ``doc.meta`` dict path (preserving today's behaviour for
            # documents whose META is parsed into the dict).
            #
            # PR #449 CE REWORK BLOCKING #1: the flat-atom scan MUST be
            # constrained to the ``===META===`` envelope shape only.
            # ``META.<field>`` addresses the flat-atom inside an envelope
            # whose name is "META", NOT any top-level atom with the
            # matching key anywhere in the document. CE's repro showed
            # that without this constraint a document like
            # ``===DOC===\nSTATUS::content_status\n===END===`` would have
            # its DOC envelope's ``STATUS`` atom silently mutated by
            # ``changes={"META.STATUS": ...}`` -- a cross-envelope scope
            # leak. We gate the scan on ``doc.name == "META"`` so that
            # only true META envelopes participate in the flat-atom path.
            flat_idx: int | None = None
            if doc.name == "META":
                for idx, section in enumerate(doc.sections):
                    if isinstance(section, Assignment) and section.key == field_name:
                        flat_idx = idx
                        break

            if flat_idx is not None:
                if _is_delete_sentinel(new_value):
                    # Remove the flat top-level Assignment in place.
                    del doc.sections[flat_idx]
                    # PR #449 CE REWORK observation #4: the deletion
                    # mechanism is OMISSION -- removing the Assignment
                    # node from ``doc.sections`` means the emitter
                    # cannot re-emit what is no longer there. We also
                    # mark ``doc.dirty=True`` so the preserve-mode
                    # emitter cannot splice the now-stale baseline
                    # bytes for this envelope; instead it re-emits
                    # canonically, naturally skipping the deleted
                    # atom. (No section-emission consults
                    # ``doc.dirty`` directly; the flag fences the
                    # baseline-slice path in ``emit()`` instead.)
                    doc.dirty = True
                else:
                    # I1 (Syntactic Fidelity): normalise the value.
                    target_assignment = doc.sections[flat_idx]
                    assert isinstance(target_assignment, Assignment)
                    # #460 Case A: preserve literal-zone fence form in place.
                    target_assignment.value = _normalize_value_for_ast_preserving(new_value, target_assignment.value)
                    # PR-2 T6: paired-write — mark only this leaf
                    # dirty so the preserve-mode emitter re-emits
                    # just this atom and splices the rest of the
                    # envelope verbatim.
                    _mark_dirty(target_assignment)
            elif _is_delete_sentinel(new_value):
                # No flat atom; fall through to doc.meta dict deletion.
                if field_name in doc.meta:
                    del doc.meta[field_name]
                # PR-2 T6: per-key META dirty map captures the
                # deletion event so PR-3's emitter knows this META
                # key no longer exists in the AST.
                doc.meta_dirty[field_name] = True
            else:
                # Update or add field in doc.meta
                # I1 (Syntactic Fidelity): Normalize Python values to AST types
                # Without this, Python lists emit as "['a', 'b']" instead of "[a,b]"
                doc.meta[field_name] = _normalize_value_for_ast(new_value)
                # PR-2 T6: paired-write — mark per-key dirty so PR-3
                # emitter re-emits only this META key and splices
                # the rest of META verbatim.
                doc.meta_dirty[field_name] = True
            return

        if route.kind == "meta_whole":
            if _is_delete_sentinel(new_value):
                # DELETE sentinel on META clears the entire block
                doc.meta = {}
                # PR-2 T6: whole-META clear -> mark every existing
                # key in meta_dirty so PR-3 emitter knows no key
                # survives. Use a sentinel "*" to denote whole-meta
                # dirty WITHOUT inventing a key shape that doesn't
                # match observable data. We instead mark
                # ``doc.dirty=True`` for whole-doc re-emit; the
                # per-key map remains the precision instrument.
                doc.dirty = True
            else:
                # GH#302: MERGE into existing META, not replace.
                # Previous behavior replaced the entire META dict, silently
                # dropping fields like CONTRACT::HOLOGRAPHIC that were not
                # included in the changes dict.  Merge preserves unmentioned
                # fields (I3 Mirror Constraint: reflect only present, create
                # nothing -- and do not destroy what is already present).
                #
                # GH#373: An explicit {"$op": "MERGE", "value": {...}} descriptor
                # has the same semantics as the bare-dict legacy form; payload
                # is the inner dict.
                op_meta, payload_meta, _ = _extract_op_descriptor(new_value)
                merge_dict = payload_meta if op_meta == "MERGE" else new_value
                for mk, mv in merge_dict.items():
                    if _is_delete_sentinel(mv):
                        doc.meta.pop(mk, None)
                        # PR-2 T6: per-key META dirty (deletion).
                        doc.meta_dirty[mk] = True
                    else:
                        # I1 (Syntactic Fidelity): Normalize values for AST
                        doc.meta[mk] = _normalize_value_for_ast(mv)
                        # PR-2 T6: paired-write — only touched keys
                        # are marked dirty; unmentioned META keys
                        # stay clean per the sibling-clean invariant
                        # (ADR §4 per-key dirty model).
                        doc.meta_dirty[mk] = True
            return

        if route.kind == "block_child":
            # GH#369: PARENT.CHILD where PARENT is a top-level Block and the
            # literal dotted key does NOT already exist as a flat top-level
            # Assignment. Route into the Block instead of falling through to
            # the flat-assignment branch (which would silently append a
            # duplicate assignment with a dotted key, violating I3).
            #
            # The "literal dotted key already exists at top level" check
            # preserves the GH#347 edge case where a block named e.g. "P1"
            # coexists with a flat assignment "P1.1::value": we still
            # modify the flat assignment in that scenario.
            parent_key, _, child_key = key.partition(".")
            tool._apply_block_change(doc, key, parent_key, child_key, new_value)
            return

        if route.kind == "top_delete":
            # I2: DELETE sentinel - remove field entirely from sections.
            # #460 Case B (rework B2): the bare-DELETE branch matches by
            # ``s.key == key`` and never matches an anchored path, so it
            # must NOT consume a resolvable ANCHOR/KEY DELETE (which would
            # otherwise silent-success no-op). Suppressing it for exactly
            # the keys the anchored branch claims (_is_anchored_change)
            # lets a resolvable anchored DELETE fall through to the
            # anchored handler below; a literal ``A/B`` key (resolve-
            # literal-first) is still handled here.
            doc.sections = [s for s in doc.sections if not (isinstance(s, Assignment) and s.key == key)]
            # PR-2 T6: doc.sections list changed (deletion). The
            # Document does not carry body_dirty; mark whole-doc
            # dirty so PR-3 emitter knows the sections list shape
            # differs from baseline. The other clean sections
            # still slice individually via their own dirty=False
            # spans.
            doc.dirty = True
            return

        if route.kind == "block_full_replace":
            # GH#487 Q1 (#443a) FULL REPLACE [HARD BREAK v1.15]: a bare-dict at a
            # top-level KEY that already holds a Block executes a FULL REPLACEMENT
            # of that Block's children. Unmentioned children are DROPPED (honours
            # PROD::I3 MIRROR_CONSTRAINT: reflect only what's present). To MERGE,
            # callers MUST send an explicit {"$op":"MERGE","value":{...}}.
            #
            # This is the semantic inversion of the prior silent-merge behaviour:
            # previously unmentioned children survived and the new child was
            # appended. The #460 Case A fence-preserving path is REUSED for keys
            # present in BOTH payload and target (CDV BLOCKING-1), so a re-mentioned
            # literal-zone child keeps its fence FORM while unmentioned siblings drop.
            t7_block = tool._find_block(doc, key)
            assert t7_block is not None  # narrowed by branch guard
            self._full_replace_block(t7_block, new_value)
            return

        if route.kind == "anchored":
            # #460 Case B: ANCHOR/KEY anchored-path. Resolve-literal-first —
            # _is_anchored_change is True only when no literal top-level
            # Assignment matches the raw key verbatim (that case is handled
            # by the legacy branch, preserving backward-compat for real keys
            # containing '/'). The same predicate gates the bare-DELETE
            # suppression above, keeping the two branches in lock-step.
            resolved = tool._resolve_anchored_change(doc, key)
            assert resolved is not None  # narrowed by _is_anchored_change
            target_assignment, parent = resolved
            # #460 (cubic P1): the anchored target is an Assignment, so it
            # MUST go through the SAME op machinery as a bare top-level key.
            # Otherwise a $op descriptor is normalized and written as literal
            # data (PROD::I3 violation: control descriptors as content).
            op, payload, _ = _extract_op_descriptor(new_value)
            if op == "DELETE" or _is_delete_sentinel(new_value):
                # Remove the resolved sibling from its parent's child list.
                if parent is None:
                    doc.sections = [s for s in doc.sections if s is not target_assignment]
                    doc.dirty = True
                elif isinstance(parent, (Block, Section)):
                    parent.children = [c for c in parent.children if c is not target_assignment]
                    _mark_dirty(parent, body=True)
            elif op in ("APPEND", "PREPEND"):
                # Array op on the resolved Assignment. _validate_change_paths
                # has already verified the target is array-typed via
                # _resolve_target_type (which resolves anchored paths), so a
                # type mismatch surfaces as E_OP_TARGET_MISMATCH before apply.
                _apply_array_op_inplace(target_assignment, op, payload)
                if isinstance(parent, (Block, Section)):
                    _mark_dirty(parent, body=True)
            elif op == "MERGE":
                # An anchored path resolves only to an Assignment, never a
                # Block/Section/META, so MERGE has no valid anchored target.
                # The validator rejects this upstream (E_OP_TARGET_MISMATCH);
                # this is a defensive loud failure so a MERGE descriptor can
                # NEVER be written as literal data if it ever reaches apply.
                raise ValueError(
                    [
                        {
                            "code": "E_OP_TARGET_MISMATCH",
                            "message": (
                                f"$op MERGE is not supported on anchored path '{key}': "
                                f"it resolves to an assignment (scalar/array), not a "
                                f"Block/Section/META target. MERGE only applies to "
                                f"top-level Blocks, Sections, or META."
                            ),
                        }
                    ]
                )
            else:
                # Bare value: full replacement.
                # #460 Case A interplay: preserve literal-zone fence form.
                target_assignment.value = _normalize_value_for_ast_preserving(new_value, target_assignment.value)
                _mark_dirty(target_assignment)
                if isinstance(parent, (Block, Section)):
                    _mark_dirty(parent, body=True)
            return

        # GH#373: Op-aware dispatch on top-level keys.
        # MERGE on a top-level Block; APPEND/PREPEND on a top-level
        # array Assignment. Bare values fall through to legacy
        # full-replacement.
        op, payload, _ = _extract_op_descriptor(new_value)

        if route.kind == "top_merge":
            # Validator restricts MERGE to block/section/meta targets.
            target_block: Block | None = tool._find_block(doc, key)
            if target_block is not None:
                for mk, mv in payload.items():
                    if _is_delete_sentinel(mv):
                        target_block.children = [
                            c for c in target_block.children if not (isinstance(c, Assignment) and c.key == mk)
                        ]
                        _mark_dirty(target_block, body=True)
                        continue
                    # GH#487 Defect-2 (#443): scalar-over-nested-BLOCK via MERGE is
                    # a scalar<->BLOCK transition. CDV CONDITIONAL-GO firmed this to
                    # REJECT-only (never silently honour): replacing a child Block
                    # with a scalar would either destroy structure silently or emit
                    # duplicate keys. Reject with E_OP_TARGET_MISMATCH (I3: no silent
                    # structural destruction). This is the apply-side defensive net;
                    # the validator surfaces the same error pre-apply.
                    self._reject_scalar_over_child_block(target_block, mk, mv, key)
                    found_child = False
                    for child in target_block.children:
                        if isinstance(child, Assignment) and child.key == mk:
                            # #460 Case A: preserve literal-zone fence form
                            # when MERGE replaces an existing fenced child.
                            child.value = _normalize_value_for_ast_preserving(mv, child.value)
                            # PR-2 T6: paired-write per leaf.
                            _mark_dirty(child)
                            found_child = True
                            break
                    if not found_child:
                        # New child: nothing to preserve, plain normalize.
                        new_child = Assignment(key=mk, value=_normalize_value_for_ast(mv), dirty=True)
                        target_block.children.append(new_child)
                    # PR-2 T6: in every MERGE-on-Block branch
                    # (existing-child mutate or new-child
                    # append), the block's body region changed.
                    _mark_dirty(target_block, body=True)
                return

            # MERGE on a Section -- search and merge children.
            target_section: Section | None = None
            for node in doc.sections:
                if isinstance(node, Section) and node.key == key:
                    target_section = node
                    break
            if target_section is not None:
                for mk, mv in payload.items():
                    if _is_delete_sentinel(mv):
                        target_section.children = [
                            c for c in target_section.children if not (isinstance(c, Assignment) and c.key == mk)
                        ]
                        _mark_dirty(target_section, body=True)
                        continue
                    found_child = False
                    for child in target_section.children:
                        if isinstance(child, Assignment) and child.key == mk:
                            # #460 Case A: preserve literal-zone fence form
                            # when MERGE replaces an existing fenced child.
                            child.value = _normalize_value_for_ast_preserving(mv, child.value)
                            _mark_dirty(child)
                            found_child = True
                            break
                    if not found_child:
                        # New child: nothing to preserve, plain normalize.
                        new_child = Assignment(key=mk, value=_normalize_value_for_ast(mv), dirty=True)
                        target_section.children.append(new_child)
                    _mark_dirty(target_section, body=True)
                return
            # Validator should have caught missing target; safety net.
            raise ValueError(
                [
                    {
                        "code": "E_UNRESOLVABLE_PATH",
                        "message": (f"$op MERGE target '{key}' not found as a Block " f"or Section."),
                    }
                ]
            )

        if route.kind == "top_array_op" and op in ("APPEND", "PREPEND"):
            # The resolver chose this route because op is APPEND or PREPEND;
            # the explicit test keeps that narrowing visible to mypy.
            for section in doc.sections:
                if isinstance(section, Assignment) and section.key == key:
                    _apply_array_op_inplace(section, op, payload)
                    break
            else:
                raise ValueError(
                    [
                        {
                            "code": "E_UNRESOLVABLE_PATH",
                            "message": (f"$op {op} target '{key}' not found as a " f"top-level Assignment."),
                        }
                    ]
                )
            return

        # GH#487 Defect-2 (#443) bare-scalar-over-Block / Q1 FULL REPLACE:
        # a bare value (no $op) assigned to a top-level KEY that currently holds
        # a Block is a scalar<->BLOCK transition. Under Q1 FULL REPLACE it
        # replaces the Block with a single flat Assignment IN PLACE (drop the
        # Block's children, exactly one key emitted) — never the prior bug of
        # leaving the Block AND appending a flat scalar of the same name
        # (duplicate keys at the same scope). The replacement Assignment is born
        # dirty (no baseline span) so the emitter re-emits it canonically and the
        # dropped Block carries no stale span into the tree the emitter walks.
        for idx, section in enumerate(doc.sections):
            if isinstance(section, Block) and section.key == key:
                doc.sections[idx] = Assignment(key=key, value=_normalize_value_for_ast(new_value), dirty=True)
                # The sections list shape (a node was swapped) differs from the
                # baseline; mark whole-doc dirty so the preserve-mode emitter does
                # not splice the now-stale Block bytes for this key.
                doc.dirty = True
                return

        # Legacy full-value replacement (or new Assignment if missing).
        # I1 (Syntactic Fidelity): Normalize Python values to AST types
        found = False
        replace_nested = (
            isinstance(new_value, dict) and not _is_op_descriptor(new_value) and self._has_nested_dict(new_value)
        )
        for idx, section in enumerate(doc.sections):
            if isinstance(section, Assignment) and section.key == key:
                if replace_nested:
                    # GH#487 Q2 (#440) — CE BLOCKING fix: a bare dict with NESTED
                    # dict values REPLACING an existing scalar Assignment must
                    # synthesize canonical BLOCK form (sole canonical nested form),
                    # exactly as the new-key path does. The prior in-place value
                    # swap routed through _normalize_value_for_ast_preserving ->
                    # _normalize_value_for_ast, which coerced the dict to a nested
                    # InlineMap (KEY::[OUTER::[INNER::v]]) failing strict re-parse
                    # with E_NESTED_INLINE_MAP — an I1 round-trip violation. Swap
                    # the Assignment node for a born-dirty Block (Q1 FULL REPLACE of
                    # the scalar); the I4 TRANSFORM::INLINE_MAP_TO_BLOCK receipt is
                    # logged by _synthesize_block_from_dict with stable structural
                    # IDs, consistent with the new-key path.
                    doc.sections[idx] = self._synthesize_block_from_dict(key, new_value)
                    # The sections list shape changed (Assignment -> Block); mark
                    # whole-doc dirty so the preserve-mode emitter re-emits rather
                    # than splicing the now-stale scalar baseline bytes.
                    doc.dirty = True
                else:
                    # #460 Case A: preserve literal-zone fence form in place.
                    section.value = _normalize_value_for_ast_preserving(new_value, section.value)
                    # PR-2 T6: paired-write on top-level Assignment.
                    _mark_dirty(section)
                found = True
                break

        # If not found and not deleting, add new field
        if not found:
            # GH#487 Q2 (#440): a bare dict with NESTED dict values is synthesized
            # as a canonical BLOCK (sole canonical nested form), not a nested
            # InlineMap (which re-parses to E_NESTED_INLINE_MAP). The transform is
            # I4-logged (TRANSFORM::INLINE_MAP_TO_BLOCK). A flat dict (all
            # scalar/list values) stays an InlineMap — re-parseable inline OCTAVE.
            if isinstance(new_value, dict) and not _is_op_descriptor(new_value) and self._has_nested_dict(new_value):
                doc.sections.append(self._synthesize_block_from_dict(key, new_value))
            else:
                # Create new assignment node with normalized value.
                # PR-2 T6: new Assignment is born dirty (no source
                # bytes to splice; its value MUST be re-emitted).
                new_assignment = Assignment(key=key, value=_normalize_value_for_ast(new_value), dirty=True)
                doc.sections.append(new_assignment)

    # ------------------------------------------------------------------
    # Synthesis primitives (GH#487 B-4: Q2 dict -> BLOCK + I4 audit)
    # ------------------------------------------------------------------

    @staticmethod
    def _synthesize_block_from_dict(key: str, payload: dict[str, Any]) -> Block:
        """GH#487 Q2 (#440): synthesize a born-dirty canonical ``Block`` from a dict.

        BLOCK is the sole canonical nested form (Wall M1); the legacy dict ->
        ``InlineMap`` coercion (which re-parsed to E_NESTED_INLINE_MAP for nested
        dicts) is abolished. Each value is built recursively:
          - nested dict  -> nested ``Block`` (recurse)
          - everything else -> normalized leaf via ``_normalize_value_for_ast``
            (lists -> ListValue, scalars as-is) on a born-dirty ``Assignment``.

        I4 (TRANSFORM_AUDITABILITY): a ``TRANSFORM::INLINE_MAP_TO_BLOCK`` receipt is
        appended to the active TIER_NORMALIZATION log (the ContextVar set by
        write.py during emit) with a stable structural id (the key path). Outside
        an active audit context the log call is a no-op (today's behaviour for
        callers that don't opt in).

        The returned Block is ``dirty=True`` / ``body_dirty=True`` so the emitter
        re-emits it canonically (depth-aware indentation by construction; no node
        indentation metadata required — the seam holds).
        """
        children: list[Any] = []
        for mk, mv in payload.items():
            if isinstance(mv, dict) and not _is_op_descriptor(mv) and not _is_delete_sentinel(mv):
                children.append(DocumentMutator._synthesize_block_from_dict(mk, mv))
            else:
                children.append(Assignment(key=mk, value=_normalize_value_for_ast(mv), dirty=True))
        # I4: stable structural id is the synthesised key (path-stable for the
        # top-level synthesis; nested recursions log their own child key).
        tier_normalize.log_repair_if_active(
            tier_normalize.RULE_INLINE_MAP_TO_BLOCK,
            before=f"{key}::[<inline-map>]",
            after=f"{key}: (BLOCK)",
        )
        return Block(key=key, children=children, dirty=True, body_dirty=True)

    @staticmethod
    def _has_nested_dict(payload: dict[str, Any]) -> bool:
        """True iff ``payload`` contains a non-op, non-DELETE nested dict value.

        Used to decide whether a bare-dict assignment needs BLOCK synthesis (Q2)
        vs. a flat single-level inline form. A flat dict (all scalar/list values)
        stays an ``InlineMap`` — re-parseable inline OCTAVE — preserving today's
        behaviour for the flat case; only nested dicts require BLOCK form.
        """
        return any(
            isinstance(mv, dict) and not _is_op_descriptor(mv) and not _is_delete_sentinel(mv)
            for mv in payload.values()
        )

    # ------------------------------------------------------------------
    # Transition primitives (GH#487 B-3: Defect-2 reject)
    # ------------------------------------------------------------------

    @staticmethod
    def _reject_scalar_over_child_block(parent: Block, child_key: str, replacement: Any, target_key: str) -> None:
        """GH#487 Defect-2 (#443): reject a scalar replacement of a child Block.

        CDV CONDITIONAL-GO firmed the scalar<->BLOCK ruling to REJECT-only (not
        honour). Under an explicit ``$op:MERGE`` on ``parent``, if a payload key
        ``child_key`` names an existing child that is itself a ``Block`` and the
        replacement is NOT a bare dict (i.e. a scalar / list — a non-block), the
        MERGE would either destroy the nested Block silently or emit duplicate
        keys. Raise ``E_OP_TARGET_MISMATCH`` (PROD::I3: no silent structural
        destruction). To replace a Block with a scalar, the caller must DELETE
        first or REPLACE at the parent (bare-dict FULL REPLACE).

        No-op when the child is absent, is an Assignment, or the replacement is a
        bare dict (the #484 guard already rejects nested-dict MERGE payloads, so a
        dict reaching apply would be an op-descriptor handled elsewhere).
        """
        is_block_child = any(isinstance(c, Block) and c.key == child_key for c in parent.children)
        if is_block_child and not (isinstance(replacement, dict)):
            raise ValueError(
                [
                    {
                        "code": "E_OP_TARGET_MISMATCH",
                        "message": (
                            f"$op MERGE on '{target_key}' cannot replace nested block "
                            f"'{child_key}' with a scalar value (scalar<->BLOCK transition). "
                            f"This is rejected to avoid silent structural destruction / "
                            f"duplicate keys (PROD::I3). To replace the block, DELETE it first "
                            f"or send a bare-dict REPLACE at '{target_key}'."
                        ),
                    }
                ]
            )

    # ------------------------------------------------------------------
    # Transition primitives (GH#487 B-2: Q1 FULL REPLACE)
    # ------------------------------------------------------------------

    def _full_replace_block(self, block: Block, payload: dict[str, Any]) -> None:
        """GH#487 Q1 (#443a) key-wise reconciliation FULL REPLACE of a Block.

        The Block's children are REBUILT from ``payload`` (a bare dict, no $op):
          - key present in BOTH payload and block  -> FORM-PRESERVE: the existing
            child node is kept and its value routed through
            ``_normalize_value_for_ast_preserving`` (the #460 Case A fence-
            preserving path, CDV BLOCKING-1), so a re-mentioned literal-zone child
            keeps its fence FORM. The child is marked dirty.
          - key in payload only                    -> SYNTHESIZE a born-dirty
            Assignment child.
          - key in block only (UNMENTIONED)         -> DROPPED (Q1, honours I3).
          - payload value is the DELETE sentinel    -> the key is simply omitted
            from the rebuilt children (idempotent drop).

        Span hygiene (CDV flag): ``block.children`` is REPLACED with a fresh list.
        Dropped children's nodes are discarded, not retained with stale spans, so
        no stale baseline span survives; ``_mark_dirty(block, body=True)`` forces
        the children region to re-emit canonically while the header still slices
        from baseline. New/re-mentioned children carry/are-marked dirty so they
        re-emit; synthesized children carry no spans.
        """
        existing: dict[str, Assignment] = {c.key: c for c in block.children if isinstance(c, Assignment)}
        # Existing Block children (nested blocks) keyed for reconciliation too:
        existing_blocks: dict[str, Block] = {c.key: c for c in block.children if isinstance(c, Block)}

        new_children: list[Any] = []
        for mk, mv in payload.items():
            if _is_delete_sentinel(mv):
                # Explicit DELETE of a (possibly absent) child: omit it.
                continue
            if mk in existing:
                child = existing[mk]
                # #460 Case A / BLOCKING-1: form-preserve a mentioned child.
                child.value = _normalize_value_for_ast_preserving(mv, child.value)
                _mark_dirty(child)
                new_children.append(child)
            elif mk in existing_blocks and isinstance(mv, dict) and not _is_op_descriptor(mv):
                # Mentioned child is itself a nested Block and the replacement is a
                # bare dict: recurse the FULL REPLACE into it (preserve the nested
                # Block shape, reconcile its children key-wise).
                nested = existing_blocks[mk]
                self._full_replace_block(nested, mv)
                new_children.append(nested)
            else:
                # New (unmentioned-in-target) key: synthesize a born-dirty child.
                new_children.append(Assignment(key=mk, value=_normalize_value_for_ast(mv), dirty=True))

        # Replace the children list wholesale: unmentioned children are simply not
        # carried over -> dropped (Q1, I3). No stale spans survive.
        block.children = new_children
        _mark_dirty(block, body=True)
