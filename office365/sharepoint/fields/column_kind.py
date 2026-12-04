"""What a column holds, as one closed answer."""

from __future__ import annotations

from enum import Enum


class ColumnKind(Enum):
    """What a column holds, which decides how a value of it is written and read back.

    ``TypeAsString`` is close to authoritative but not quite: a managed metadata column
    spells its type the way a lookup does, a column created from a ``Type="Lookup"
    Mult="TRUE"`` schema keeps the *single*-value spelling while ``AllowMultipleValues``
    holds the truth, and a choice column's schema ``Mult`` attribute lies (all
    live-probed). :attr:`~office365.sharepoint.fields.field.Field.kind` therefore answers
    with one member, testing a column's own predicates in the one order that gives the
    specific answer before the general one -- so a caller branches once instead of
    re-deriving that order, and "what is this column" has one spelling.

    The values are the service's own words where it has one (``Choice``, ``Lookup``,
    ``User``, ``URL``, ``BusinessData``), so a kind printed or logged reads the same as
    the type string beside it.
    """

    SCALAR = "Scalar"
    """A plain value -- text, number, date, calculated -- written and read as it is."""

    CHOICE = "Choice"
    """One value out of the set the column declares."""

    MULTI_CHOICE = "MultiChoice"
    """Many values out of that set, written and read as a collection."""

    LOOKUP = "Lookup"
    """A reference to an item in another list, carried as that list's item id."""

    USER = "User"
    """A reference to a person: read as a site-user id, written as a login name."""

    TAXONOMY = "Taxonomy"
    """A reference to a term; the value itself travels in a hidden note column."""

    VALUE_OBJECT = "URL"
    """A REST value object rather than a scalar -- a hyperlink arrives as a pair of strings."""

    EXTERNAL = "BusinessData"
    """Values that live in an external (BCS) system, so the column cannot be replayed."""

    @property
    def references(self) -> bool:
        """Whether a value of this kind names an object outside the item itself."""
        return self in REFERENCE_KINDS


#: The kinds whose value is the identity of something else -- an item, a person, a term --
#: and therefore has to be resolved again wherever the item is written.
REFERENCE_KINDS = frozenset({ColumnKind.LOOKUP, ColumnKind.USER, ColumnKind.TAXONOMY})
