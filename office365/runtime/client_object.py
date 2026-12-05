from __future__ import annotations

from enum import Enum
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    ClassVar,
    Collection,
    Dict,
    Iterator,
    Optional,
    Sequence,
    Tuple,
    TypeVar,
)

from typing_extensions import Self

from office365.runtime.client_request_exception import ClientRequestException
from office365.runtime.client_runtime_context import ClientRuntimeContext
from office365.runtime.converters.value import declared_type, deserialize_value
from office365.runtime.exceptions import ObjectNotFoundException
from office365.runtime.http.request_options import RequestOptions
from office365.runtime.limits import Limit
from office365.runtime.odata.json_format import HELD, JsonProfile
from office365.runtime.odata.query_options import QueryOptions
from office365.runtime.paths.resource_path import ResourcePath
from office365.runtime.retry import DEFAULT_RETRY_EXCEPTIONS
from office365.runtime.schema import EMPTY, TypeSchema, to_snake_case
from office365.runtime.types.odata_property import (
    PREVIEW,
    NotSupportedInVersion,
    addresses_version,
    request_version,
)
from office365.runtime.verbs import verb


def require_declared_version(name: str, declared: Collection[str], context: Any) -> None:
    """Refuse to build ``name`` on a client whose service root does not declare it.

    One model tree serves both service roots, so a preview-only class is an attribute of
    the tree a stable client sees, and holding the class is not the error -- building one
    is: the request it carries names a path the stable root has no entity for, and the
    service answers 404 rather than naming the version that would have worked. A client
    that names no version (a SharePoint context) is never refused: the declaration states
    a fact about Graph, not a rule about every service.
    """
    if not declared:
        return
    version = request_version(context)
    if version is None or version in declared:
        return
    raise NotSupportedInVersion(name, version, PREVIEW)


if TYPE_CHECKING:
    from office365.runtime.client_object_collection import ClientObjectCollection


ClientObjectT = TypeVar("ClientObjectT", bound="ClientObject")


def _swallow_object_not_found(error: ClientRequestException) -> None:
    """Error handler that suppresses a 404 (:class:`ObjectNotFoundException`).

    Any other failure is re-raised so it still propagates to the caller.
    """
    if not isinstance(error, ObjectNotFoundException):
        raise error


class ClientObject:
    """Base client object which defines named properties and relationships of an entity."""

    #: Everything this type declares: its properties, the projections a request and a
    #: ``$select`` are built from, and its OData name. Built in ``__init_subclass__``, so
    #: ``Contact._schema.readonly`` answers a question about a type without an instance.
    _schema: ClassVar[TypeSchema] = EMPTY

    #: The OData name this class declares (``"microsoft.graph.Event"``), emitted by the
    #: generator. A class-level fact, so name resolution reads it without building an
    #: instance; see :func:`office365.runtime.odata.edm.edm_type_name`.
    _odata_type_name: ClassVar[Optional[str]] = None

    #: The service roots whose metadata declares this type, declared by
    #: ``@version(...)`` on the class. This is the *declaration*; it is read through
    #: :attr:`_schema` (``versions``), which is what a client asks. Empty -- every
    #: hand-written class, and every type both roots declare -- means all of them. The
    #: generator states ``@version("beta")`` on a type only the preview root declares, so
    #: an attempt to build one on a stable client fails here, before it becomes a 404.
    _versions: ClassVar[Collection[str]] = ()

    #: The property that spells this type's identity, declared by ``@key(...)`` on the
    #: class. This is the *declaration*; it is read through :attr:`_schema` (``key``).
    #: Empty -- every type whose key is its family's default -- leaves the family base's
    #: own spelling to answer, so a class that states nothing behaves exactly as it did
    #: before the declaration existed. ``@key()`` states that no segment addresses the
    #: type at all, which is how a class undoes a key it would otherwise inherit.
    _key: ClassVar[str] = ""

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        cls._schema = TypeSchema.build(cls)

    def __init__(
        self,
        context: ClientRuntimeContext,
        resource_path: Optional[ResourcePath] = None,
        parent_collection: Optional[ClientObjectCollection] = None,
    ) -> None:
        """
        Initialize a new ClientObject instance.

        Args:
            context: The runtime context for executing operations
            resource_path: The path to this resource in the API
            parent_collection: The collection that contains this object
        """
        self._properties: dict[str, Any] = {}
        self._changes: set[str] = set(type(self)._schema.persistable)
        require_declared_version(type(self).__name__, type(self)._schema.versions, context)
        self._query_options = QueryOptions()
        self._parent_collection = parent_collection
        self._context = context
        self._entity_type_name: Optional[str] = None
        self._resource_path = resource_path

    def add_to_parent_collection(self) -> Self:
        """
        Adds this object to its parent collection.

        Returns:
            The current instance for method chaining

        Raises:
            ValueError: If no parent collection exists
        """
        if self._parent_collection is None:
            raise ValueError("Cannot add to parent collection: no parent collection exists")

        if self._resource_path is None:
            self._resource_path = ResourcePath(None, self._parent_collection.resource_path)
        self._parent_collection.add_child(self)
        return self

    def remove_from_parent_collection(self) -> Self:
        """
        Removes this object from its parent collection, if one exists.

        Returns:
            The current instance for method chaining
        """
        if self._parent_collection is not None:
            self._parent_collection.remove_child(self)
        return self

    def clear_state(self) -> Self:
        """
        Resets the client object's state, clearing any pending changes.

        Persist-marked properties are kept so they stay present and are sent
        again on subsequent updates (``persist=True`` means "always include"),
        while explicitly changed, non-persistable props are dropped.
        """
        persistable = self._schema.persistable
        self._properties = {k: v for k, v in self._properties.items() if k not in self._changes or k in persistable}
        self._changes.clear()
        self._query_options = QueryOptions()
        return self

    @classmethod
    def declared_limits(cls) -> Tuple[Limit, ...]:
        """The limits declared on this class and its methods/properties (``@limit``)."""
        return cls._schema.declared_limits()

    def execute_query(self) -> Self:
        """
        Submits all pending requests to the server.

        Returns:
            The current instance for method chaining
        """
        self.context.execute_query()
        return self

    async def execute_query_async(self) -> Self:
        """
        Submits all pending requests to the server without blocking the loop.

        Returns:
            The current instance for method chaining
        """
        await self.context.execute_query_async()
        return self

    def execute_query_retry(
        self,
        max_retry: int = 5,
        timeout_secs: int = 5,
        max_delay=None,
        jitter: bool = True,
        success_callback=None,
        failure_callback=None,
        exceptions=DEFAULT_RETRY_EXCEPTIONS,
        is_retriable=None,
    ) -> Self:
        """Executes the current set of data retrieval queries and method invocations and retries it if needed.

        Args:
            max_retry (int): Number of times to retry the request
            timeout_secs (int): Base delay for exponential backoff (seconds)
            max_delay (int): Optional cap on the exponential delay (seconds)
            jitter (bool): Whether to randomize the delay
            success_callback (callable): A callback to call if the request executes successfully.
            failure_callback (callable): A callback to call if the request fails to execute.
            exceptions (tuple): Tuple of exceptions that we retry.
            is_retriable (callable): Optional predicate deciding whether a caught
                exception is retried. Defaults to transient errors; pass
                ``retry_on(...)`` to also retry otherwise-permanent errors.
        """
        self.context.execute_query_retry(
            max_retry=max_retry,
            timeout_secs=timeout_secs,
            max_delay=max_delay,
            jitter=jitter,
            success_callback=success_callback,
            failure_callback=failure_callback,
            exceptions=exceptions,
            is_retriable=is_retriable,
        )
        return self

    async def execute_query_async_retry(
        self,
        max_retry: int = 5,
        timeout_secs: int = 5,
        max_delay=None,
        jitter: bool = True,
        success_callback=None,
        failure_callback=None,
        exceptions=DEFAULT_RETRY_EXCEPTIONS,
        is_retriable=None,
    ) -> Self:
        """Async counterpart of :meth:`execute_query_retry`.

        Args:
            max_retry (int): Number of times to retry the request
            timeout_secs (int): Base delay for exponential backoff (seconds)
            max_delay (int): Optional cap on the exponential delay (seconds)
            jitter (bool): Whether to randomize the delay
            success_callback (callable): Called if the request executes successfully.
            failure_callback (callable): Called if a retry attempt fails.
            exceptions (tuple): Tuple of exceptions that we retry.
            is_retriable (callable): Optional predicate deciding whether a caught
                exception is retried. Defaults to transient errors.
        """
        await self.context.execute_query_async_retry(
            max_retry=max_retry,
            timeout_secs=timeout_secs,
            max_delay=max_delay,
            jitter=jitter,
            success_callback=success_callback,
            failure_callback=failure_callback,
            exceptions=exceptions,
            is_retriable=is_retriable,
        )
        return self

    def before_execute(self, action: Callable[[RequestOptions], None]) -> Self:
        """
        Attaches an event handler that runs before query execution.

        Args:
            action: The callback function to execute

        Returns:
            The current instance for method chaining
        """
        self.context.before_execute(action)
        return self

    def after_execute(
        self,
        action: Callable[[Any], Any],
        execute_first: bool = False,
        include_response: bool = False,
    ) -> Self:
        """
        Attaches an event handler that runs after query execution.

        Args:
            action: The callback function to execute. It is handed the raw ``Response``
                when ``include_response`` is set and the entity otherwise, so what it
                receives depends on that flag: the parameter stays ``Any`` and each
                caller narrows to the shape it asked for.
            execute_first: Whether this handler should run before others
            include_response: Whether to include the raw response

        Returns:
            The current instance for method chaining
        """

        def _wrapped(result):
            action(result if include_response else self)

        self.context.after_execute(_wrapped, execute_first, include_response)
        return self

    def on_error(self, action: Callable[[ClientRequestException], None], once: bool = True) -> Self:
        self.context.on_error(action, once)
        return self

    def copy_from(self, other: ClientObject) -> Self:
        """Copies all properties from the other object into this one."""
        for k, v in other._properties.items():
            self.set_property(k, v, False)
        return self

    @verb(role="get")
    def get(self) -> Self:
        """
        Retrieves the client object's data from the server.

        Returns:
            The current instance for method chaining
        """
        self.context.load(self)
        return self

    def get_default(self) -> Self:
        """Retrieve this object with the projection its own type declares.

        CSOM states this read as ``context.Load(x, e => e.Name)``: an expression beside the
        object. Here the expression is written on the type instead, member by member, as
        ``@odata(default=<rank>)``, so the call site names no columns at all::

            web = client.web.get_default().execute_query()

        ``get_default`` is :meth:`get` and :meth:`select_default` in one call, because that
        pair is the whole of a plain read -- the columns are the type's answer, not the
        caller's. A caller with a projection of its own chains :meth:`select` after
        :meth:`get`, which is the same request with a different name list.

        Returns:
            The current instance for method chaining
        """
        return self.get().select_default()

    def get_or_none(self) -> Self:
        """Queue a read that tolerates a missing entity.

        Deferred exactly like :meth:`get`: nothing is sent until the caller runs
        ``execute_query()``. When the entity exists the object is populated; when
        the server reports it missing (HTTP 404, classified as
        :class:`~office365.runtime.exceptions.ObjectNotFoundException`) the error
        is swallowed and the object is left uninitialized — detect that with
        :attr:`is_loaded` (or a typed property being ``None``):

            user = client.users["missing@contoso.com"].get_or_none().execute_query()
            if not user.is_loaded:
                ...

        Any other failure (authentication, throttling, ...) still propagates.

        Returns:
            The current instance for method chaining
        """
        self.get().on_error(_swallow_object_not_found)
        return self

    def _tolerate_missing(self, enabled: bool = True) -> Self:
        """Mark the most recently queued query as tolerating a 404 (one-shot).

        Shared by the ``ignore_missing`` write helpers (``delete_object`` /
        ``recycle``): the error is swallowed only when it is an
        :class:`ObjectNotFoundException`; any other failure propagates.

        Args:
            enabled: When ``False`` this is a no-op, so callers can forward the
                flag unconditionally.
        """
        if enabled:
            self.on_error(_swallow_object_not_found)
        return self

    @property
    def is_loaded(self) -> bool:
        """Whether the object carries data (from a read or a local property set).

        An object that was never initialized — e.g. a lookup that tolerated a 404
        via :meth:`get_or_none` or an empty :meth:`ClientObjectCollection.first_or_none`
        — has no properties and reports ``False``.
        """
        return len(self._properties) > 0

    def __dir__(self) -> list[str]:
        """The members this client can address, which is the class minus another root's.

        One class serves both service roots, so a preview-only member is an attribute of
        the class the *stable* client instantiates: holding it is not the error, naming it
        is. Reading one raises (:data:`@odata` guards every member whose declaration
        states a version), and ``dir`` answers the same question up front, so completion,
        ``inspect`` and a caller's own listing see exactly what this instance can use.
        Nothing on the request path asks for ``dir()``, which is why the per-instance
        answer costs nothing that is sent.
        """
        names = list(super().__dir__())
        schema = getattr(type(self), "_schema", None)
        if schema is None or not addresses_version(self):
            return names
        hidden = schema.hidden(request_version(getattr(self, "context", None)))
        return names if not hidden else [name for name in names if name not in hidden]

    def __str__(self) -> str:
        """Return the object's natural label (``displayName``/``name``/``title``).

        Falls back to :meth:`__repr__` when no obvious label is loaded, so
        ``print(obj)`` is always meaningful without reaching for a property.
        """
        for name in ("displayName", "name", "title"):
            value = self._properties.get(name)
            if isinstance(value, str) and value:
                return value
        return self.__repr__()

    def __repr__(self) -> str:
        """Return a bounded ``ClassName(prop=value, …)`` rendering.

        Only already-loaded properties are projected; this never triggers a
        request. Used by ``print``/``repr`` and logging.
        """
        from office365.runtime.display import describe

        return describe(self)

    def is_property_available(self, name: str) -> bool:
        """
        Checks if a property has been retrieved or set.

        Args:
            name: The property name to check

        Returns:
            True if the property is available, False otherwise
        """
        if name in self.properties:
            return True
        return False

    def expand(self, names: Sequence[str]) -> Self:
        """
        Specifies related resources to include in the response.

        Args:
            names: Related resource names to expand, as a list or a schema's
                :attr:`~office365.runtime.schema.TypeSchema.expansions`

        Returns:
            The current instance for method chaining
        """
        self.query_options.expand = list(names)
        return self

    def select(self, names: Sequence[str]) -> Self:
        """
        Specifies which properties to include in the response.

        The names are *added* to the projection, so a method that selects a
        property it depends on is not silently undone by the caller adding its
        own columns — an export asks for the key column, a filter asks for the
        property it filters on, and both end up in ``$select``.

        Args:
            names: Property names to select, as a list or a schema's
                :attr:`~office365.runtime.schema.TypeSchema.columns`

        Returns:
            The current instance for method chaining
        """
        projection = self.query_options.select
        projection.extend(name for name in names if name not in projection)
        return self

    def select_default(self) -> Self:
        """Specifies the properties the type itself says a read of it asks for.

        The members that state ``@odata(default=<rank>)`` are where a type says which
        columns answer a reader and in what order, so a caller with no opinion does not need
        one: a ``User`` asks for its name and its two addresses, and a type that ranks
        nothing adds no projection at all.

        Returns:
            The current instance for method chaining
        """
        from office365.runtime.schema import TypeSchema

        return self.select(TypeSchema.of(self).defaults)

    def get_property(self, name: str, default_value: Any = None) -> Any:
        """
        Gets the value of a property.

        Resolves JSON keys to Python properties via ``@odata`` declaration on the
        property method. Falls back to attribute name normalization for backwards
        compatibility.

        Args:
            name: The property name
            default_value: Default value if property doesn't exist

        Returns:
            The property value or default value
        """
        schema = type(self)._schema
        if type(schema) is not TypeSchema:
            name = schema.canonical(name)
        elif schema.canonical_names:
            name = schema.canonical_names.get(name, name)
        if default_value is None:
            meta = schema.properties.get(name)
            if meta is not None:
                try:
                    return getattr(self, meta.attr)
                except NotSupportedInVersion:
                    # The member exists in the model but not on this client's root, and
                    # this method's contract is "the value, or the default": a member the
                    # root does not declare reads as absent here rather than raising, so a
                    # response or sidecar holding one still serializes whole.
                    return self._properties.get(name, None)
            lowercase = type(name) is str and name.islower()
            normalized_name = name if lowercase else name[0].lower() + name[1:]
            default_value = getattr(self, normalized_name, None)
            if default_value is None:
                # Multi-word names (``onlineMeeting``) map to a snake_case getter.
                default_value = getattr(self, name if lowercase else to_snake_case(name), None)
        return self._properties.get(name, default_value)

    def set_property(self, name: str, value: Any, persist_changes: bool = True) -> Self:
        """Set a property, coercing the value to its declared type.

        Uses the shared conversion core (``deserialize_value``/``declared_type``) so
        deserialization and the CSV/JSON pipeline use the same conversions.

        Args:
            name: The property name
            value: The value to set
            persist_changes: Whether to mark the property for persistence

        Returns:
            The current instance for method chaining
        """
        # A preview response spells a renamed member the preview way; the model holds one
        # name per member, so both spellings land on the same declaration from here on.
        name = type(self)._schema.canonical(name)
        if name == "__odata_type":
            return self
        if persist_changes:
            self._changes.add(name)
        current = self.get_property(name)
        # A getter can return a default enum when nothing is stored yet; that
        # fallback must not drive enum coercion (an unrecognized server value
        # would otherwise be discarded).
        if isinstance(current, Enum) and name not in self._properties:
            current = None
        self._properties[name] = deserialize_value(declared_type(type(self), name), value, current, persist_changes)
        return self

    def ensure_property(self, name: str) -> Self:
        """Ensures a property is loaded before executing an action."""
        return self.ensure_properties([name])

    def ensure_properties(self, names: Sequence[str], *, refresh: bool = False) -> Self:
        """Ensures multiple properties are loaded before executing an action.

        Args:
            names: The properties to load, as a list or a schema's
                :attr:`~office365.runtime.schema.TypeSchema.columns`.
            refresh: Load them again when this object already carries a value; a value read
                earlier is a snapshot, not a reason to trust it for a decision made now.
        """
        names = list(names)
        key = self._schema.key
        if key and key not in names:
            names.append(key)

        names_to_include = list(names) if refresh else [n for n in names if not self.is_property_available(n)]
        if names_to_include:
            from office365.runtime.queries.read_entity import ReadEntityQuery

            qry = ReadEntityQuery[ClientObject](self, names_to_include)
        else:
            from office365.runtime.queries.deferred import DeferredOperationQuery

            qry = DeferredOperationQuery(self.context, return_type=self)
        self.context.add_query(qry)
        return self

    @property
    def entity_type_name(self) -> str:
        """
        Gets the server type name for this entity.

        Returns:
            The declared OData type name, or the class name when none is declared.
        """
        if self._odata_type_name is not None:
            return self._odata_type_name
        if self._entity_type_name is None:
            self._entity_type_name = type(self).__name__
        return self._entity_type_name

    @property
    def resource_url(self) -> Optional[str]:
        """
        Gets the full resource URL for this object.

        Returns:
            The full URL or None if path isn't set
        """
        if self.resource_path is None:
            return None
        return self.context.service_root_url + str(self.resource_path)

    def wire_name(self, name: str) -> str:
        """The name this client's service root spells ``name`` with.

        One model tree serves both roots, and a navigation's path segment is the wire
        name, so a getter that builds a path asks here rather than hard-coding the
        stable spelling: ``AccessPackage.catalog`` is ``catalog`` on v1.0 and
        ``accessPackageCatalog`` on the preview root. A member the client's root does
        not declare raises -- that is the whole gate for reading one.
        """
        return type(self)._schema.wire_name(name, request_version(self.context))

    @property
    def context(self) -> ClientRuntimeContext:
        """
        Gets the runtime context for this object.

        Returns:
            The runtime context
        """
        return self._context

    @property
    def resource_path(self) -> Optional[ResourcePath]:
        """
        Gets the resource path for this object.

        Returns:
            The resource path
        """
        return self._resource_path

    @property
    def query_options(self) -> QueryOptions:
        """
        Gets the OData query options for this object.

        Returns:
            The query options
        """
        return self._query_options

    @property
    def properties(self) -> Dict[str, Any]:
        """
        Gets all properties of this object.

        Returns:
            Dictionary of property names and values
        """
        return self._properties

    @property
    def persistable_properties(self):
        return {k: self.get_property(k) for k in self._changes if k in self._properties}

    @property
    def parent_collection(self) -> Optional[ClientObjectCollection]:
        """
        Gets the parent collection of this object.

        Returns:
            The parent collection or None
        """
        return self._parent_collection

    def hydrate(self, payload: Any, profile: Optional[JsonProfile] = None) -> Self:
        """Read this object's content from a payload: the mirror of :meth:`to_json`.

        One direction spells, the other reads, and neither is a procedure: the object
        knows its declarations, the profile knows the dialect, and the payload is all
        that is left over. The object is bound to its context before it is filled, so
        ``Event(context).hydrate(payload)`` reads and chains, and a client with no
        credentials is enough to do it offline.

        ``profile=None`` is the spelling :meth:`to_json` writes with no profile (a
        sidecar: no control information), so ``x.hydrate(y.to_json())`` round-trips.
        A payload that came off the wire needs its own profile: JSON Light wraps an
        entity in ``d``, OData V4 does not, and a wrapped payload read in the wrong
        dialect quietly yields an empty object.

        Everything the payload says becomes this object's own content
        (``persist_changes``): content meant to be posted, not a response that happened
        to arrive. A response is filled the other way, by ``profile.hydrate(self, payload)``,
        because what a service said is not what a caller changed.

        Args:
            payload: The payload to read (an entity, or a list of them)
            profile: The profile that spells the payload; ``None`` for what ``to_json()`` wrote

        Returns:
            This object, so reading and spelling chain.
        """
        (profile or HELD).hydrate(self, payload, persist_changes=True)
        return self

    def to_json(self, profile: Optional[JsonProfile] = None) -> Dict[str, Any]:
        """Serialize this object as a payload: ``profile`` spells it, ``None`` spells it as held.

        Nothing is decided here -- see
        :meth:`~office365.runtime.odata.json_format.JsonProfile.serialize` and
        :meth:`__iter__`, which is the one thing this object states: what it holds.

        Args:
            profile: The profile that spells the payload. ``None`` keeps the object as the
                model holds it -- a response or a sidecar -- so nothing the service owns is
                dropped and nothing is wrapped.

        Returns:
            Dictionary representing the serialized object (a collection overrides this to
            answer the list of its members)
        """
        return (profile or HELD).serialize(self)

    def __iter__(self) -> Iterator[Tuple[str, Any, bool]]:
        """The fields this object holds, under the OData names its payload spells.

        A ``__``-prefixed key is this client's own bookkeeping (``__etag`` for ``If-Match``,
        ``__odata_type``, ``__deferred``): it describes a response, so no payload carries it.
        ``True`` is a field a caller stated -- what it set, or what its type always sends
        (``persist=True``) -- which is what a request carries; a value answers this with
        every field, because a value tracks no changes.

        Yields:
            The OData name, the value, and whether the sender states it
        """
        persistable = self._schema.persistable
        for name in self._properties:
            if name.startswith("__"):
                continue
            yield name, self.get_property(name), name in self._changes or name in persistable
