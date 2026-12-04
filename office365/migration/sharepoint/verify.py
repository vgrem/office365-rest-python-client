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
from office365.sharepoint.fields.field import Field
from office365.sharepoint.fields.schema import FieldSchema
from office365.sharepoint.lists.definition import ListDefinition
from office365.sharepoint.lists.list import comparable_setting

if TYPE_CHECKING:
    from office365.sharepoint.lists.list import List as SPList

__all__ = ["StructureReport", "compare_list_structures", "verify_list_structure"]


def _column_mismatches(source: Field, target: Field) -> list[str]:
    """Attribute-level differences between a source column and its target twin.

    A column present on both lists can still differ in policy — a required flag
    dropped, a choice list truncated, a validation formula lost — and comparing
    columns by name alone would report that list as ``OK``.
    """
    expected = FieldSchema.comparable(source.schema_xml, ignore=SCHEMA_ATTRIBUTE_NOISE)
    actual = FieldSchema.comparable(target.schema_xml, ignore=SCHEMA_ATTRIBUTE_NOISE)
    if not expected or not actual:
        return []  # unreadable schema on either side: reported as missing/unknown, not as a difference
    return [
        f"{source.internal_name}: {name} source={expected.get(name)!r}, target={actual.get(name)!r}"
        for name in sorted(set(expected) | set(actual))
        if expected.get(name) != actual.get(name)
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

    def to_dict(self) -> dict[str, Any]:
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
    """Compare two already-captured :class:`ListDefinition` snapshots."""
    report = StructureReport(list_title=list_title or source.title or "")

    target_by_name = {column.internal_name: column for column in target.fields}
    captured_columns = [column.internal_name for column in source.fields]
    report.missing_columns = sorted(name for name in captured_columns if name and name not in target_by_name)
    for column in source.fields:
        counterpart = target_by_name.get(column.internal_name)
        if counterpart is not None:
            report.column_mismatches.extend(_column_mismatches(column, counterpart))
    report.column_mismatches.sort()

    target_content_types = {
        definition.content_type.name for definition in target.content_types if definition.content_type.name
    }
    captured_content_types = [definition.content_type.name for definition in source.content_types]
    report.missing_content_types = sorted(
        name for name in captured_content_types if name and name not in target_content_types
    )

    target_views = {definition.view.title for definition in target.views if definition.view.title}
    captured_views = [definition.view.title for definition in source.views]
    report.missing_views = sorted(name for name in captured_views if name and name not in target_views)

    target_links = {
        definition.content_type.name: set(definition.field_internal_names)
        for definition in target.content_types
        if definition.content_type.name
    }
    for definition in source.content_types:
        if not definition.content_type.name:
            continue
        existing = target_links.get(definition.content_type.name)
        if existing is None:
            continue  # the whole content type is already reported as missing
        for internal_name in definition.field_internal_names:
            if internal_name not in existing:
                report.missing_field_links.append(f"{definition.content_type.name}: {internal_name}")
    report.missing_field_links.sort()

    for column in source.fields:
        counterpart = target_by_name.get(column.internal_name)
        if counterpart is not None and column.custom_formatter != counterpart.custom_formatter:
            report.formatting_mismatches.append(f"column {column.internal_name}: its formatting JSON differs")
    target_views_by_title = {
        definition.view.title: definition.view for definition in target.views if definition.view.title
    }
    for definition in source.views:
        title = definition.view.title
        counterpart = target_views_by_title.get(title) if title else None
        if counterpart is not None and definition.view.custom_formatter != counterpart.custom_formatter:
            report.formatting_mismatches.append(f"view {title}: its formatting JSON differs")
    report.formatting_mismatches.sort()

    for name, value in source.settings.items():
        target_value = target.settings.get(name)
        if comparable_setting(name, target_value) != comparable_setting(name, value):
            report.settings_mismatches.append(f"{name}: source={value!r}, target={target_value!r}")
    report.settings_mismatches.sort()

    return report
