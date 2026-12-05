from __future__ import annotations

from dataclasses import dataclass
from functools import update_wrapper, wraps
from typing import Any, Callable, Optional, TypeVar, Union, cast

_ODATA_MARKER = "__odata__"
_GRAPH_NAMESPACE = "microsoft.graph."
_T = TypeVar("_T")

PREVIEW = "beta"
"""The version token of the preview service root -- ``GraphVersion.BETA.value``.

The token is spelled here because it is what a declaration compares a client's
version against, and a declaration is written by the generator, not by hand:
``beta=PREVIEW`` -- written as ``beta=True`` -- is the difference between a member
both service roots declare and one only the preview one does, and ``@version(PREVIEW)``
-- written as ``@version("beta")`` -- is the same difference for a whole type.
"""

#: The roles a member can play, spelled here because they are what a caller asks for
#: rather than what a service calls anything. ``authorship`` is who wrote an item -- the
#: ids it is restored from and the payload members that carry them; ``permissions`` is
#: its own access control; ``moderation`` is its approval state. A list item's author is
#: not a column of the CSDL schema, so the roles only exist where the model declares them.
AUTHORSHIP = "authorship"
PERMISSIONS = "permissions"
MODERATION = "moderation"
#: The addresses an object can be opened at -- ``Web.Url``, ``List.DefaultViewUrl``,
#: ``DriveItem.webUrl``, ``Message.webLink``. A caller that has to hand a person a link
#: asks the type rather than matching column names itself, and gets every address it
#: declares in the order the class states them, which is absolute before site-scoped.
LINK = "link"
#: What an object *is*, as opposed to what it is made of or what happened to it: a column's
#: ``SchemaXml`` -- which holds the type, the flags, the choices and the formula -- and the
#: three facts the schema does not hold (the type string, the table formatting and the SPFx
#: customizer pointer). A structure capture selects the facet and replays it, so the columns
#: that make up a portable definition are declared once, on the members that answer them.
DEFINITION = "definition"
#: Where a member came from, so that a caller can tell a user's column from platform
#: plumbing: ``FromBaseType`` (the list template created it), ``Hidden``, ``CanBeDeleted``,
#: ``Sealed``, and the internal name it answers to. A capture asks the facet before it
#: agrees to carry or report something to another list.
PROVENANCE = "provenance"
FACETS = frozenset({AUTHORSHIP, DEFINITION, LINK, MODERATION, PERMISSIONS, PROVENANCE})


def request_version(context: Any) -> Optional[str]:
    """The API version a client addresses, when the client names one at all.

    A SharePoint context addresses no version of anything, so the answer is ``None``
    and no declaration that states a version applies to it. The runtime asks the
    context instead of importing a service enum: Graph states the fact on
    ``GraphRequest.version``, and that is all the runtime needs to know.
    """
    version = getattr(context, "version", None)
    return getattr(version, "value", version)


def addresses_version(model: Any) -> bool:
    """Whether a service root's version decides what ``model`` offers.

    One version switch exists -- Graph's stable and preview roots -- and it governs the
    models that say they are Graph's. The OData type name is where a model states which
    schema it describes (``microsoft.graph.User`` against ``SP.ListItem``), so it is also
    where the question is answered.

    A SharePoint model carries the same kind of marker about its own document, but this
    library reaches SharePoint through one root: ``wire_name`` says so, and those markers
    are provenance. Which means a SharePoint object handed a *Graph* context -- the offline
    stand-in a model object needs to exist at all -- must not inherit that context's
    version. Markers gate models of the versioned service, and nothing else.
    """
    name = getattr(model, "entity_type_name", None)
    return isinstance(name, str) and name.startswith(_GRAPH_NAMESPACE)


def require_declared_member(member: str, declared: Union[bool, str, None], version: Optional[str]) -> None:
    """Refuse ``member`` on a client whose service root does not declare it.

    ``declared`` is what ``@odata(beta=...)`` recorded: ``True`` for a member only the
    preview root declares, ``False`` for one it dropped, a string for one it spells
    otherwise, ``None`` for a member both roots agree about. A client that states no
    version is not gated by one.

    The answer is the one :meth:`~office365.runtime.schema.TypeSchema.wire_name` gives,
    and both call this so the rule is stated once: a member is asked about either as a
    name to send (`wire_name`) or as an attribute being read (`@odata`'s guard).
    """
    if declared is None or version is None:
        return
    preview = version == PREVIEW
    if declared is True and not preview:
        raise NotSupportedInVersion(member, version, PREVIEW)
    if declared is False and preview:
        raise NotSupportedInVersion(member, version)


class NotSupportedInVersion(ValueError, AttributeError):
    """A member the model holds, but the client's API version does not declare.

    Both bases are deliberate. It is a ``ValueError`` because the caller named a member
    of the wrong root, which is a disagreement about a name; and an ``AttributeError``
    because the instance does not *have* that member on this client -- one model tree,
    two roots -- so ``hasattr``, ``getattr(obj, name, None)`` and every duck-typing probe
    answer as they would for an attribute that was never there.

    There is one model tree for both service roots, so a preview member is an
    attribute of the class a stable client instantiates. Holding it is not the error
    -- naming it is: a stable client that selects it, or sends it, would be describing
    an entity the stable root has no schema for.
    """

    def __init__(self, member: str, version: Optional[str], declared_by: Optional[str] = None) -> None:
        super().__init__(
            f"{member} is declared by the {declared_by} service root only, "
            f"and this client addresses {version if version is not None else 'no version'}"
            if declared_by is not None
            else f"{member} is not declared by the {version} service root"
        )
        self.member = member
        self.version = version
        self.declared_by = declared_by


@dataclass(frozen=True)
class Compare:
    """What the service treats as the same value, declared where the field is.

    A response and the payload that created it seldom agree byte for byte: the service
    fills a name in from an address, stores a birthday at a time of day nobody set,
    keeps a list of labels as a set. Each of those is a fact about one field, so it is
    stated on that field and applied by one profile
    (:data:`office365.runtime.odata.comparable.COMPARABLE`), instead of being re-derived
    by every caller that has to compare two spellings.
    """

    #: A collection the service keeps as a set: the same members are the same value.
    unordered: bool = False
    #: Text the service treats case-insensitively.
    casefold: bool = False
    #: The sibling field the service fills this one in from when it is unset.
    fallback: Optional[str] = None
    #: What an unset value means (an attendee with no ``type`` is a required one).
    default: Any = None
    #: A named reduction of the spelled value: ``"date"``, ``"wall-clock"``, ``"text"``
    #: or ``"formula"``.
    format: Optional[str] = None
    #: Owned by someone else (the service, the attendee): not part of the sender's value.
    ignore: bool = False
    #: What identifies the value: with this field empty the value is nobody, and says nothing.
    key: bool = False

    def __post_init__(self) -> None:
        from office365.runtime.odata.comparable import FORMATS

        if self.format is not None and self.format not in FORMATS:
            raise ValueError(f"unknown comparison format {self.format!r}; known: {', '.join(sorted(FORMATS))}")


@dataclass
class ODataPropertyMeta:
    """Metadata for an ``@odata``-declared property.

    ``name`` is the JSON/OData key; ``attr`` is the Python attribute name,
    filled in by ``ClientObject.__init_subclass__`` at class creation.

    What one member may be *queried* by is deliberately not here. Whether a name is
    legal in ``$filter``/``$orderby``/``$search`` is a product's answer, not a
    member's: Graph states it in prose ("Not filterable.", "Supports ``$filter`` (eq,
    ne)"), the snapshots state nothing, so the declaration is
    :class:`office365.runtime.query_capabilities.QueryCapabilities` -- a deny-list per
    product, checked once per request. A description is likewise the getter's own
    docstring, which the generator writes from the same OpenAPI summary, and
    ``nullable`` has no reader at all (a CSDL ``Nullable="false"`` says a *request*
    must carry the member, which no code here enforces). Those five fields were
    accepted, ignored and never set by a single declaration, so a keyword that
    silently did nothing is now a ``TypeError`` rather than a promise.
    """

    name: str
    attr: str = ""
    persist: bool = False
    readonly: bool = False
    navigation: bool = False
    #: Whether ``$expand`` reaches this navigation with no further arguments. The CSDL
    #: says a member is a link; it does not say the service will follow it, so a link
    #: that needs a ``$filter`` says so here.
    expandable: bool = True
    #: Whether ``$select`` accepts this name. A declaration says the type has a column;
    #: it does not say the type's own resource answers it, so a name the service refuses
    #: to project says so here and stays declared for hydration and comparison.
    selectable: bool = True
    #: The CSDL this client is generated from does not declare the name: the service
    #: spells it on the *item* payload, which the metadata never describes. A list item
    #: answers ``AuthorId``, ``EditorId``, ``Created`` and ``Modified``; a page adds
    #: ``FileLeafRef``, ``WikiField`` and ``OData__ModerationStatus``. ``SP.ListItem``'s
    #: own declaration is 24 names long and carries none of the seven.
    system: bool = False
    compare: Optional[Compare] = None
    #: What the preview service root does with this member, when it differs from the
    #: stable root. One attribute, four answers, because it is one fact::
    #:
    #:     beta=None                    every root declares it, same spelling
    #:     beta="accessPackageCatalog"  every root declares it, the preview root renames it
    #:     beta=True                    only the preview root declares it
    #:     beta=False                   only the stable root declares it
    #:
    #: Beta renames in place -- ``accessPackage.catalog`` is ``accessPackageCatalog``
    #: there -- so one member can have two wire names. The model holds one of them (the
    #: stable spelling) and translates at the two edges, which is why a generated getter
    #: reads a name that is the same under either client.
    beta: Optional[Union[bool, str]] = None
    #: The named group the member answers to, when a caller asks by role rather than by
    #: name. A facet is not a projection: it holds columns and navigations alike, and a
    #: name plays one role (``TypeSchema.columns_of_facet``). The roles a type declares are
    #: its vocabulary of questions -- an item's authorship, a column's definition -- so a
    #: caller that has to ask one asks for the facet rather than listing wire names.
    facet: Optional[str] = None
    #: Whether the member *names* the object rather than describing it: ``Url`` is a
    #: web's address, ``ServerRelativeUrl`` the same address inside its site collection,
    #: ``LoginName`` the name a site addresses a principal by. A caller that has to name
    #: an object it did not create reads them back with ``TypeSchema.identities``, in the
    #: order the class declares them -- a base's names before a subclass's, so a web's own
    #: address comes before the one scoped to its site collection, and a login name before
    #: the user principal name the directory knows it by.
    identity: bool = False
    #: Where this column comes in what a read of the type asks for when the caller names
    #: none: ``0`` leaves it out, and ``1`` is the first column a table shows. Not a schema
    #: fact -- no CSDL says which column a human came for -- but a judgement about *one
    #: member*, stated where the member is, so a type with sixteen config switches and no
    #: name anyone reads says nothing and a table has nothing to promise.
    default: int = 0

    def __post_init__(self) -> None:
        if self.facet is not None and self.facet not in FACETS:
            raise ValueError(f"unknown facet {self.facet!r}; known: {', '.join(sorted(FACETS))}")


class odata(dict):
    """Declare the OData metadata of one property.

    A ``ClientObject`` has a property to decorate, so the declaration is applied to
    it::

        @odata(name="start")
        def start(self): ...

    A ``ClientValue`` is a dataclass: its fields are annotations, not properties, so
    the same declaration rides along in the field's metadata instead::

        start: DateTimeTimeZone | None = field(default=None, metadata=odata(name="start"))

    One name, one ``ODataPropertyMeta``, two carriers, because a field and a property
    are both a name plus an annotation. Being a ``Mapping`` is what makes the second
    form possible; being callable is what keeps the first one byte-identical.

    ``readonly=True`` marks a value the service assigns -- its id, its audit stamps,
    the organizer it resolved, the response it recorded: a response carries it, a
    request must not. (``Org.OData.Core.V1`` spells the same fact ``Computed`` or
    ``Immutable``; a CSOM type declares neither, so here it is curated.) For the
    document-library types the curation is a measurement: each member was written by
    a ``MERGE`` and read back, and one that came back unchanged is a name the service
    owns (``File``, ``Folder``, ``ListItem``, ``Field``, ``ContentType``).
    ``navigation=True`` marks a CSDL ``NavigationProperty``, after the element that
    declares it: it is reached with ``$expand`` and cannot appear in ``$select``.
    ``expandable=False`` narrows that to the links ``$expand`` will not follow on its own
    -- the CSDL knows the member is a link, only the service knows it demands an argument.
    ``selectable=False`` narrows a column the same way: the type declares the OData name
    and its own resource refuses to project it, so the getter keeps the declaration and
    ``TypeSchema.columns`` leaves the name out.
    ``system=True`` records where the name comes from: the metadata does not declare it,
    the service does. Everything a list item carries beyond ``Id`` is such a name, so a
    reader who sees one knows the CSDL is silent about it and the wire is not -- and
    ``tests/unit/test_schema.py`` keeps the flag equal to that fact.
    ``facet=`` names the role a member plays, for a caller that asks by role: the
    author/editor ids an item is restored from are ``facet="authorship"``, its own
    access-control flag is ``facet="permissions"``, its approval state is
    ``facet="moderation"``::

        @odata(name="AuthorId", system=True, readonly=True, facet=AUTHORSHIP)
        def author_id(self): ...

    ``identity=True`` states the other kind of role: not what a member *means* but what it
    *names*. A web says which site it is twice -- ``Url`` and ``ServerRelativeUrl``, the
    same address whole and inside its site collection -- and a caller that has to
    identify a web it did not create has no other way to know the two spellings. The flag
    says the name identifies the object; nothing more is stated, because the wire name is
    already stated once and the order a reader should try them in is the order the class
    declares them. Both are read back with ``TypeSchema.of(web).identities``, which is what
    ``Web.absolute_url`` does::

        @odata(name="Url", readonly=True, identity=True)
        def url(self): ...

    A principal takes the same flag for the same reason -- the login name a site addresses
    it by, then the user principal name the directory knows it by -- so one reader answers
    for a site user and a directory user alike.

    ``default=`` states what a read of the type asks for when the caller names no columns,
    and where each column comes in that answer. It is a judgement, not a metadata fact, so
    it is stated per member -- a column at a time, on the class that declares it -- rather
    than as a list somewhere else that would have to be kept in step with the classes::

        @odata(name="subject", default=1)
        def subject(self): ...


        # Named first, stamped second: which column leads is this type's decision.
        @odata(name="receivedDateTime", default=2)
        def received_date_time(self): ...

    The number is the column's rank rather than a flag because the first column of a table
    is the one a reader scans: a name leads, a timestamp follows, and which is which is a
    decision about this type. ``TypeSchema.of(model).defaults`` is the answer, and
    ``get_default()`` is the one call that turns it into a request: a read queued with the
    type's own projection, the way CSOM's ``Load(x, e => e.Name)`` states the expression
    beside the object. A member a base class
    declares is inherited with its rank, which is why a drive item's name is stated once; a
    member a subclass restates says for itself.

    The keywords left describe one member's place in a *version* of the service, and what
    the service does with the value it sends. ``beta=`` records what the preview root does
    with the member -- declares it the same, declares it under another name, declares it
    alone, or dropped it -- because one model tree serves both roots and that is the whole
    difference (see also :func:`key`, which states the same kind of fact about a type rather
    than about one of its attributes)::

        @odata(name="catalog", beta="accessPackageCatalog")  # both roots, renamed in preview
        def catalog(self): ...


        @odata(name="uniqueName", beta=True)  # the preview root only
        def unique_name(self): ...
    """

    meta: ODataPropertyMeta

    def __init__(self, name: str, **attrs: bool | int | str | None | Compare) -> None:
        self.meta = ODataPropertyMeta(name=name, **attrs)  # type: ignore[arg-type]
        super().__init__({_ODATA_MARKER: self.meta})

    def __call__(self, method: _T) -> _T:
        target = method.fget if isinstance(method, property) else method  # type: ignore[attr-defined]
        setattr(target, _ODATA_MARKER, self.meta)
        if self.meta.beta is None or isinstance(self.meta.beta, str):
            # Both roots declare it -- as itself, or under a name of its own -- so there is
            # nothing to refuse and nothing to pay for. The guard is wrapped around the
            # members only one of the two roots declares.
            return method
        guarded = self._guarded(target)
        return property(guarded) if isinstance(method, property) else _GuardedMember(target)  # type: ignore[return-value]

    def _guarded(self, func: Any) -> Any:
        """``func``, refusing to run until it is read by a client whose root declares it.

        The declaration already states which roots declare the member, so the guard needs
        nothing but the client's version, and a member both roots declare keeps the plain
        function -- the request path pays for a version only where one exists.
        """
        meta = self.meta

        @wraps(func)
        def guard(self: Any, *args: Any, **kwargs: Any) -> Any:
            if addresses_version(self):
                require_declared_member(meta.name, meta.beta, request_version(getattr(self, "context", None)))
            return func(self, *args, **kwargs)

        return guard


class _GuardedMember:
    """A method whose name one service root does not declare, gated where it is *named*.

    A property can refuse inside its getter, because reading the attribute runs the getter;
    a method would only refuse when called, so ``hasattr(obj, "scopedForResource")`` would
    still answer ``True`` on a client that can never call it. ``__get__`` is the access, so
    the refusal lands there and a duck-typing probe answers as it would for a member the
    class never had -- while ``type(obj).member`` still answers the function, which is what
    the schema and the marker pass read.
    """

    def __init__(self, func: Any) -> None:
        self._func = func
        update_wrapper(cast(Any, self), func)  # carries ``__odata__``; ``__wrapped__`` keeps the signature

    def __get__(self, instance: Any, owner: Any = None) -> Any:
        if instance is None:
            return self._func
        if addresses_version(instance):
            self._refuse(instance)
        return self._func.__get__(instance, owner)

    def __call__(self, instance: Any, *args: Any, **kwargs: Any) -> Any:
        """Called when another decorator holds this instead of the bound method.

        ``@require_permission`` wraps the member below it, so it receives this object and
        calls it with the instance first: that is the same access ``__get__`` answers, one
        frame further out, and the gate belongs here for the same reason.
        """
        if addresses_version(instance):
            self._refuse(instance)
        return self._func.__get__(instance, type(instance))(*args, **kwargs)

    def _refuse(self, instance: Any) -> None:
        declared = self.__odata__  # type: ignore[attr-defined]
        require_declared_member(declared.name, declared.beta, request_version(getattr(instance, "context", None)))


_Cls = TypeVar("_Cls", bound=type)


def version(service_root: str, *others: str) -> Callable[[_Cls], _Cls]:
    """Declare the service roots whose metadata declares a *type*.

    One model tree serves both roots, so a class only the preview root declares is
    still an attribute of the module a stable client imports. The gate states that,
    and :func:`require_declared_version` refuses to build the object -- or a collection
    of it -- on a client addressing another root::

        @version("beta")
        class Mention(Entity): ...

    A member states the same kind of fact with ``beta=`` on ``@odata``; a type states
    it with a set of roots, which is why it is a second decorator rather than another
    argument of the first. ``@odata`` describes one attribute of an instance -- it needs
    a wire name, and on a class there is none -- while ``@version`` describes the class,
    and one decorator taking both grammars would have to branch on what it was handed.
    """
    declared = frozenset((service_root, *others))

    def decorate(cls: _Cls) -> _Cls:
        cls._versions = declared
        # The class is already read: ``__init_subclass__`` runs before this decorator.
        from office365.runtime.schema import TypeSchema

        TypeSchema.rebuild(cls)
        return cls

    return decorate


class CompositeKeyNotSupported(ValueError):
    """A type keyed by more than one property, which one path segment cannot hold.

    The CSDL allows a key to be spelled with several ``PropertyRef``s, and the preview
    snapshot declares one. The runtime addresses an entity with a single segment --
    ``<collection>/<value>`` -- so a composite key has no spelling here: stating it
    would be a claim the addressing code cannot honour.
    """


def key(*names: str) -> Callable[[_Cls], _Cls]:
    """Declare which property spells a *type's* identity.

    ``TypeSchema.key`` is the answer: it is what re-anchors an entity's path when the
    value is set, and what widens the ``$select`` of a read. This decorator is where the
    answer comes from, when the metadata declares one and the family default is wrong::

        @key("tenantId")
        class CrossTenantAccessPolicyConfigurationPartner(Entity): ...

    No declaration means the family default -- ``id`` for Graph, ``Id`` for SharePoint --
    which is what a derived type inherits, and why the snapshot leaves ``<Key>`` off most
    types. Declaring no names says the type is addressed by no segment at all, which is
    how a folder -- reached by its path, never by its id -- keeps an inherited ``Id`` from
    re-anchoring it::

        @key()
        class Folder(Entity): ...
    """

    def decorate(cls: _Cls) -> _Cls:
        if len(names) > 1:
            raise CompositeKeyNotSupported(
                f"{cls.__name__} is keyed by {'/'.join(names)}; an entity is addressed by exactly one property"
            )
        cls._key = names[0] if names else ""
        # The class is already read: ``__init_subclass__`` runs before this decorator.
        from office365.runtime.schema import TypeSchema

        TypeSchema.rebuild(cls)
        return cls

    return decorate
