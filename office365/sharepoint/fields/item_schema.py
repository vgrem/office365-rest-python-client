"""What a list's items hold, as a join over the field rows the list carries."""

from __future__ import annotations

from typing import TYPE_CHECKING, Dict, Iterable, Iterator, List, Mapping, Optional, Set, Tuple

from office365.sharepoint.fields.column_kind import ColumnKind
from office365.sharepoint.fields.lookup import FieldLookup
from office365.sharepoint.taxonomy.field import TaxonomyField

if TYPE_CHECKING:
    from office365.sharepoint.fields.field import Field


class ItemSchema(Mapping[str, "Field"]):
    """What a list's items hold, keyed by the internal name each value is carried under.

    Built from one projected read of the list's fields (``Field.scan_columns()``); a
    list answers every column of every typed class in that read, so a caller that needs
    to know how each value is spelled asks here instead of reading the collection again
    -- and instead of testing five predicates per column in an order it has to remember.

    The entry is the ``Field`` row itself, not a copy of the three facts a caller uses: a row
    already answers its own name
    (:attr:`~office365.sharepoint.fields.field.Field.internal_name`), what it holds
    (:attr:`~office365.sharepoint.fields.field.Field.kind`) and its arity
    (:attr:`~office365.sharepoint.fields.field.Field.is_multi_valued`), and a lookup or a term
    answers the fact its own class declares. A narrower class beside it would be the same
    facts under a second spelling.
    """

    def __init__(self, columns: Iterable["Field"]) -> None:
        self._columns: Dict[str, "Field"] = {}
        for column in columns:
            name = column.internal_name
            if name:
                self._columns[name] = column

    @classmethod
    def of(cls, fields: Iterable["Field"]) -> "ItemSchema":
        """The columns a set of field rows declares, in the order the list declares them.

        A row that names no column is skipped: it is not something an item carries. An empty
        set is an empty schema, which is the honest answer for a read that failed.
        """
        return cls(fields)

    def _named(self, kind: Optional[ColumnKind] = None) -> Iterator[Tuple[str, "Field"]]:
        """``(internal name, row)`` for the columns of one kind, or for every column."""
        for name, column in self._columns.items():
            if kind is None or column.kind is kind:
                yield name, column

    def of_kind(self, kind: ColumnKind) -> List["Field"]:
        """The columns of one kind, in the order the list declares them.

        A caller that walks a kind's values needs each column's arity as well as its
        name, so the columns themselves are the answer and the name set is the
        narrower question.
        """
        return [column for _, column in self._named(kind)]

    def names_of(self, kind: ColumnKind, multi: Optional[bool] = None) -> Set[str]:
        """The internal names of the columns of one kind.

        ``multi`` asks for one arity only; the default asks for both, because a caller
        rewriting a cell asks the cell's own arity rather than the column's.
        """
        return {name for name, column in self._named(kind) if multi is None or column.is_multi_valued is multi}

    def lookups(self) -> List[FieldLookup]:
        """The lookup columns, as the typed rows that name another list.

        Asked by class *and* by kind: a term column extends ``FieldLookup`` -- it is a
        lookup with a note beside it -- and
        :attr:`~office365.sharepoint.fields.field.Field.kind` is the one place that says
        which of the two a row is.
        """
        return [column for _, column in self._named(ColumnKind.LOOKUP) if isinstance(column, FieldLookup)]

    def terms(self) -> List[TaxonomyField]:
        """The term columns, as the typed rows that name the note carrying their payload."""
        return [column for _, column in self._named(ColumnKind.TAXONOMY) if isinstance(column, TaxonomyField)]

    def lookup_targets(self, multi: Optional[bool] = None) -> Dict[str, str]:
        """The list each lookup column points at, by the column's internal name.

        ``multi`` asks for one arity only; the default asks for both. A column that names
        no parsable list answers nothing here rather than a name the caller would then
        have to check: there is no list to remap its values into.
        """
        found: Dict[str, str] = {}
        for name, column in self._named(ColumnKind.LOOKUP):
            target = column.lookup_list_id if isinstance(column, FieldLookup) else None
            if target and (multi is None or column.is_multi_valued is multi):
                found[name] = target
        return found

    def __getitem__(self, name: str) -> "Field":
        return self._columns[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._columns)

    def __len__(self) -> int:
        return len(self._columns)
