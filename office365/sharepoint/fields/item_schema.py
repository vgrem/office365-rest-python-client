"""What a list's items hold, joined from the field rows the list carries."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Dict, Iterable, Iterator, List, Mapping, Optional, Set, Type, TypeVar

from office365.runtime.converters.scalars import normalize_guid
from office365.sharepoint.fields.column_kind import ColumnKind
from office365.sharepoint.fields.lookup import FieldLookup
from office365.sharepoint.taxonomy.field import TaxonomyField

if TYPE_CHECKING:
    from office365.sharepoint.fields.field import Field


@dataclass(frozen=True)
class Column:
    """One column of a list, as a caller writing or reading a value of it needs it.

    A ``Field`` row is what the service answers; a column is the part of it that decides
    *how a value is spelled*: the name the item carries it under, what it holds, and
    whether it holds many. Those three are one join, made once by :meth:`of`, so no caller
    classifies a list's columns again for itself.
    """

    name: str
    kind: ColumnKind
    multi: bool

    @classmethod
    def of(cls, field: Field) -> Optional["Column"]:
        """The column a field row declares, or ``None`` when the row names no column.

        The classification needs ``TypeAsString``/``SchemaXml``/``AllowMultipleValues``
        projected, which is what ``Field.scan_columns()`` asks for. The two facts a kind
        carries *beyond* the classification -- the list a lookup points at, the note a
        term's labels travel in -- are getters of the typed column class, so a row read
        without its class answers ``None`` for them rather than a guess.
        """
        name = field.internal_name
        if not name:
            return None
        kind = field.kind
        multi = field.is_multi_valued
        if kind is ColumnKind.LOOKUP and isinstance(field, FieldLookup):
            return LookupColumn(name, kind, multi, normalize_guid(field.lookup_list))
        if kind is ColumnKind.TAXONOMY and isinstance(field, TaxonomyField):
            return TaxonomyColumn(name, kind, multi, field.text_field_name)
        return cls(name, kind, multi)


@dataclass(frozen=True)
class LookupColumn(Column):
    """A column whose value is an item of another list, named by ``target``.

    ``target`` is that list's id in its canonical spelling -- a column's ``LookupList``
    arrives bare or in braces and in either case, so two ids naming the same list compare
    equal only once normalized. A column that does not name a parsable list answers
    ``None`` rather than a spelling the caller would then have to check.
    """

    target: Optional[str] = None


@dataclass(frozen=True)
class TaxonomyColumn(Column):
    """A column whose value is a term, carried in the hidden note column ``text_field``.

    The note holds ``-1;#Label|guid`` text, and a multi-value column puts one such entry per
    term in it, so a caller writing terms has to name the note rather than the column.
    """

    text_field: Optional[str] = None


_ColumnT = TypeVar("_ColumnT", bound=Column)


class ItemSchema(Mapping[str, Column]):
    """What a list's items hold, keyed by the internal name each value is carried under.

    Built from one projected read of the list's fields (``Field.scan_columns()``); a
    list answers every column of every typed class in that read, so a caller that needs to
    know how each value is spelled asks here instead of reading the collection again -- and
    instead of testing five predicates per column in an order it has to remember.
    """

    def __init__(self, columns: Iterable[Column]) -> None:
        self._columns: Dict[str, Column] = {column.name: column for column in columns}

    @classmethod
    def of(cls, fields: Iterable[Field]) -> "ItemSchema":
        """The columns a set of field rows declares, in the order the list declares them.

        A row that names no column is skipped: it is not something an item carries. An empty
        set is an empty schema, which is the honest answer for a read that failed.
        """
        columns = (Column.of(field) for field in fields)
        return cls(column for column in columns if column is not None)

    def of_type(self, column_type: Type[_ColumnT]) -> List[_ColumnT]:
        """The columns of one class, in the order the list declares them.

        Of a class rather than of a ``ColumnKind`` because a kind carries further facts of
        its own -- a lookup its list, a term column its note -- and a caller that needs one
        of them needs the class it is declared on.
        """
        return [column for column in self._columns.values() if isinstance(column, column_type)]

    def of_kind(self, kind: ColumnKind) -> List[Column]:
        """The columns of one kind, in the order the list declares them.

        A caller that walks a kind's values needs each column's arity as well as its
        name, so the columns themselves are the answer and the name set is the
        narrower question.
        """
        return [column for column in self._columns.values() if column.kind is kind]

    def names_of(self, kind: ColumnKind, multi: bool) -> Set[str]:
        """The internal names of the columns of one kind, single- or multi-valued."""
        return {column.name for column in self.of_kind(kind) if column.multi is multi}

    def lookup_targets(self, multi: bool) -> Dict[str, str]:
        """The list each lookup column points at, by the column's internal name.

        A column that names no parsable list answers nothing here rather than a name the
        caller would then have to check: there is no list to remap its values into.
        """
        found: Dict[str, str] = {}
        for column in self._columns.values():
            target = column.target if isinstance(column, LookupColumn) else None
            if target and column.multi is multi:
                found[column.name] = target
        return found

    def __getitem__(self, name: str) -> Column:
        return self._columns[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._columns)

    def __len__(self) -> int:
        return len(self._columns)
