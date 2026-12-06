"""Which licences this tree's commands need, and whether a tenant holds them.

The markers say what a *type* requires (:mod:`office365.permissions.declaration`), and the index
says which nouns a command line can reach - each record carrying the marker's own answer as
``licence``. This module is the join between those two facts and the tenant's
``subscribedSkus``: a plan is either held or it is not, and a reader can see which words that
buys before typing them.

Nothing here imports the model or sends a request. The input is a parsed index document and the
plan names a caller has already read, so the report costs no round trip of its own and is
testable without a tenant. What it must never become is a second catalogue: which products sell
which plan is Microsoft's published data, and the only live fact used here is the tenant's own
``subscribedSkus``.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, TypedDict

from office365.permissions.declaration import USER

#: How many package segments name a family. ``office365.intune.devices.management.managed`` is
#: ``intune.devices``: deep enough to tell devices from policies, shallow enough that a module
#: path does not become a report line.
FAMILY_DEPTH = 2

#: The answers a row can carry. ``unknown`` is not a maybe: it is what a read that failed says,
#: and it is never turned into a refusal (an unread answer is not a "no").
YES, NO, UNKNOWN = "yes", "no", "unknown"

#: The cells a wide report's summary line shows, in order: what it is called, whose seat holds
#: it, whether this tenant has it, and how much of the tree it opens. The areas are not a cell:
#: ``by_area`` carries them, and a report prints one line per area under the plan it belongs to.
COLUMNS = ("plan", "seat", "held", "nouns")

#: What a table can show by default: the same row with the areas *counted*, because a list of
#: eleven module names is not a table cell -- cut to ``intune.…`` it says less than ``11``, and a
#: name shortened to fit is worse than a name absent. ``-o wide`` prints ``COLUMNS`` whole.
COUNTED_COLUMNS = ("plan", "seat", "held", "nouns", "areas")

#: The cells a product line shows: what it is, how many words it opens, and how many of those
#: words name a licence at all. There is no "usable" cell: a licensed word whose plan this tenant
#: holds is still gated by the permission the call declares, so one number here would claim what
#: only :func:`rows` - plan by plan, seat by seat - can answer.
PRODUCT_COLUMNS = ("product", "nouns", "licensed")


class Area(TypedDict):
    """One area's share of a licence: the module family it is called, and how many nouns it opens."""

    area: str
    nouns: int


class LicenceRecord(TypedDict):
    """One licence as a table prints it: the plan, whose seat holds it, and what it opens.

    ``by_area`` is not a cell. It is what ``-o wide`` prints one line per, and what the table
    counts instead -- so a renderer reads the cells and :func:`office365.cli._by_area` reads the
    rows underneath them, both off this one shape.
    """

    plan: str
    seat: str
    held: str
    nouns: int
    areas: int
    by_area: list[Area]


class ProductRecord(TypedDict):
    """One product as a table prints it: how many words it opens, how many name a licence."""

    product: str
    nouns: int
    licensed: int


@dataclass(frozen=True)
class Family:
    """The nouns of one area, and the licence every one of them declares.

    :attr:`nouns` counts the command words, not the classes: two classes that spell one noun are
    one word to type, and the report is about what a person can run.
    """

    name: str
    nouns: int
    plans: tuple[str, ...]
    seat: str


@dataclass(frozen=True)
class Licence:
    """One licence the tree names, the seat that must hold it, and the areas that need it."""

    plans: tuple[str, ...]
    seat: str
    families: tuple[Family, ...]

    @property
    def name(self) -> str:
        """The plan name, or the alternatives when the marker accepted any one of several."""
        return " | ".join(self.plans)

    @property
    def nouns(self) -> int:
        return sum(family.nouns for family in self.families)


def from_json(document: Mapping[str, Any]) -> tuple[Licence, ...]:
    """The licences the index names, the one that opens the most words first.

    A licence is keyed by its plans *and* its seat: the same plan is a different claim when one
    capability needs the tenant to have bought it and another needs it assigned to the caller,
    so the two are two rows rather than one row with an ambiguous answer.
    """
    counted: Counter[tuple[tuple[str, ...], str, str]] = Counter()
    for product in document["products"].values():
        for record in product.values():
            licence = record.get("licence")
            if licence:
                counted[(tuple(licence["plans"]), licence["seat"], area_of(record["type"]))] += 1
    areas: dict[tuple[tuple[str, ...], str], list[Family]] = defaultdict(list)
    for (plans, seat, area), nouns in counted.items():
        areas[(plans, seat)].append(Family(area, nouns, plans, seat))
    licences = [
        Licence(plans=plans, seat=seat, families=tuple(sorted(found, key=lambda item: (-item.nouns, item.name))))
        for (plans, seat), found in areas.items()
    ]
    return tuple(sorted(licences, key=lambda item: (-item.nouns, item.name)))


def area_of(ref: str) -> str:
    """``office365.intune.devices.management.managed.device:ManagedDevice`` -> ``intune.devices``."""
    module = ref.split(":", 1)[0]
    return ".".join(module.split(".")[1 : 1 + FAMILY_DEPTH])


def rows(licences: Iterable[Licence], held: Iterable[str], mine: Iterable[str] | None = None) -> list[LicenceRecord]:
    """One record per licence, ready for :func:`office365.runtime.render.render`.

    Args:
        held: The plan names the tenant's subscriptions provision.
        mine: The plan names assigned to the calling identity, or ``None`` when that read was
            not made or failed - a seat is then ``unknown``, which is the honest answer and not
            a refusal.
    """
    tenant, assigned = frozenset(held), None if mine is None else frozenset(mine)
    records: list[LicenceRecord] = [
        {
            "plan": licence.name,
            "seat": licence.seat,
            "held": answer(licence.plans, licence.seat, tenant, assigned),
            "nouns": licence.nouns,
            "areas": len(licence.families),
            "by_area": [{"area": family.name, "nouns": family.nouns} for family in licence.families],
        }
        for licence in licences
    ]
    # What the tenant can use comes first; a sort that is stable on ``from_json()``'s order, so the
    # licence opening the most words still leads inside each half.
    records.sort(key=lambda record: record["held"] != YES)
    return records


def headline(records: Iterable[Mapping[str, object]], tenant: str = "") -> str:
    """One sentence: how much of what a command names this tenant can actually use.

    A verdict, not a count: *all* when there is nothing to do, and the plans a reader would have
    to buy or ask for when there is. A row that could not be read is said to be unread rather
    than counted against the tenant, because silence is not a refusal.
    """
    answers = [row["held"] for row in records]
    total, held, unread = len(answers), answers.count(YES), answers.count(UNKNOWN)
    who = f"{tenant}: " if tenant else ""
    if not total:
        return f"{who}no command names a licence"
    if held == total:
        return f"{who}holds all {total} licences a command names"
    if not held and not unread:
        return f"{who}holds none of the {total} licences a command names"
    said = f"{who}holds {held} of {total} licences a command names"
    missing = [str(row["plan"]) for row in records if row["held"] == NO]
    if missing:
        said += f"; missing {', '.join(missing)}"
    if unread:
        said += f"; {unread} could not be read"
    return said


def answer(plans: Iterable[str], seat: str, held: Iterable[str], mine: Iterable[str] | None = None) -> str:
    """Whether the plans are held, asked of the read the seat names.

    A licence is held when *any one* of its plans is: the marker's own reading, so this is
    ``isdisjoint`` rather than a subset check.

    Args:
        plans: The service plans the declaration names.
        seat: ``tenant`` when the tenant must hold them, ``user`` when the caller must.
        held: The plan names the tenant's subscriptions provision.
        mine: The plan names assigned to the calling identity, or ``None`` when not read.
    """
    if seat != USER:
        return NO if frozenset(held).isdisjoint(plans) else YES
    if mine is None:
        return UNKNOWN
    return NO if frozenset(mine).isdisjoint(plans) else YES


def products(document: Mapping[str, Any]) -> list[ProductRecord]:
    """One record per product, ready for :func:`office365.runtime.render.render`.

    The two numbers are different facts, not a ratio: a product with no licensed word needs
    nothing at all, while one whose plans this tenant did not buy is a purchase decision. Both
    are read from the index, so this answers with no session and no request.

    Args:
        document: The parsed index, whose ``products`` maps a product name to its nouns.
    """
    return [
        {
            "product": product,
            "nouns": len(nouns),
            "licensed": sum(1 for noun in nouns.values() if noun.get("licence")),
        }
        for product, nouns in sorted(document["products"].items())
    ]
