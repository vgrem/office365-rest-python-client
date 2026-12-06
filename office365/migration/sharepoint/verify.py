"""Verify that a target list reproduces a source list's structure.

Content verification (:func:`office365.migration.validators.verify`) confirms
that items landed; it cannot confirm that the *container* was recreated, because
it never looks at columns, content types or views. This module closes that gap:
:func:`verify_list_structure` captures both lists' structures (read-only, via
:meth:`List.definition <office365.sharepoint.lists.list.List.definition>`) and reports
what the source has that the target does not.

Only *missing* structure is reported — a freshly created target list is
expected to carry additional built-in columns, content types and views, so
"extra" entries are not findings. Field links are compared per content type
(the REST API cannot attach a fresh column as a field link; see
:func:`provision_list_structure`).

The comparison is offline-testable: the two definitions perform the reads, so this
module never talks to the server itself.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from office365.migration.sharepoint.structure import SCHEMA_ATTRIBUTE_NOISE
from office365.sharepoint.lists.definition import DefinitionDiff, ListDefinition

if TYPE_CHECKING:
    from office365.sharepoint.lists.list import List as SPList

__all__ = ["StructureReport", "compare_list_structures", "verify_list_structure"]


def _column_mismatches(differences: DefinitionDiff) -> list[str]:
    """Name each attribute a shared column states differently, and both values.

    A column present on both lists can still differ in policy — a required flag
    dropped, a choice list truncated, a validation formula lost — and comparing
    columns by name alone would report that list as ``OK``.
    """
    return [
        f"{delta.name}: "
        + ", ".join(f"{name} source={wanted!r}, target={found!r}" for name, (wanted, found) in delta.attributes.items())
        for delta in differences.column_differences
        if delta.attributes
    ]


@dataclass
class StructureReport:
    """What a source list has that its target counterpart is missing."""

    list_title: str = ""
    missing_columns: list[str] = field(default_factory=list)
    column_mismatches: list[str] = field(default_factory=list)
    missing_content_types: list[str] = field(default_factory=list)
    missing_views: list[str] = field(default_factory=list)
    missing_field_links: list[str] = field(default_factory=list)
    settings_mismatches: list[str] = field(default_factory=list)
    formatting_mismatches: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Whether every captured source element is present on the target."""
        return not (
            self.missing_columns
            or self.column_mismatches
            or self.missing_content_types
            or self.missing_views
            or self.missing_field_links
            or self.settings_mismatches
            or self.formatting_mismatches
        )

    def summary(self) -> str:
        status = "OK" if self.ok else "MISMATCH"
        return (
            f"{status} | {self.list_title or 'list'} | columns: {len(self.missing_columns)}, "
            f"content types: {len(self.missing_content_types)}, views: {len(self.missing_views)}, "
            f"field links: {len(self.missing_field_links)}, settings: {len(self.settings_mismatches)}, "
            f"column attributes: {len(self.column_mismatches)}, formatting: {len(self.formatting_mismatches)}"
        )

    def to_json(self) -> dict[str, Any]:
        """A JSON-serializable form (for reports/evidence packs)."""
        return {
            "list_title": self.list_title,
            "missing_columns": list(self.missing_columns),
            "column_mismatches": list(self.column_mismatches),
            "missing_content_types": list(self.missing_content_types),
            "missing_views": list(self.missing_views),
            "missing_field_links": list(self.missing_field_links),
            "settings_mismatches": list(self.settings_mismatches),
            "formatting_mismatches": list(self.formatting_mismatches),
            "notes": list(self.notes),
            "ok": self.ok,
        }


def verify_list_structure(source_list: SPList, target_list: SPList) -> StructureReport:
    """Capture both lists and report source structure missing on the target.

    Args:
        source_list: The source ``List`` (loaded/queried in place, GETs only).
        target_list: The target ``List``.

    Returns:
        A :class:`StructureReport`; never raises on absent structure (it reports
        what is missing instead).
    """
    source = source_list.definition()
    target = target_list.definition()
    return compare_list_structures(source, target, list_title=source.title)


def compare_list_structures(
    source: ListDefinition,
    target: ListDefinition,
    list_title: str | None = None,
) -> StructureReport:
    """Compare two already-captured :class:`ListDefinition` snapshots.

    Which elements a target is missing, and which of the shared ones it states differently, is
    :meth:`ListDefinition.diff <office365.sharepoint.lists.definition.ListDefinition.diff>`'s
    answer; this function only puts the difference into the lines a report is made of.
    """
    differences = source.diff(target, ignore=SCHEMA_ATTRIBUTE_NOISE)
    report = StructureReport(list_title=list_title or source.title or "")
    report.missing_columns = list(differences.missing_columns)
    report.column_mismatches = sorted(_column_mismatches(differences))
    report.missing_content_types = list(differences.missing_content_types)
    report.missing_views = list(differences.missing_views)
    report.missing_field_links = sorted(f"{name}: {link}" for name, link in differences.missing_field_links)
    report.settings_mismatches = sorted(
        f"{delta.name}: source={delta.wanted!r}, target={delta.found!r}" for delta in differences.setting_differences
    )
    report.formatting_mismatches = sorted(
        [
            f"column {delta.name}: its formatting JSON differs"
            for delta in differences.column_differences
            if delta.formatting
        ]
        + [f"view {title}: its formatting JSON differs" for title in differences.view_formatting_differences]
    )
    return report
