"""One web's copy: what is in scope, what is applied, in which order.

A **site** task (``migrate_all``) is not one copy; it is a walk. For each web it has to
decide which lists travel, create the target containers, replay their structure, carry
security, navigation, pages, settings and branding — and then do all of it again for each
subsite. :class:`SitePlan` is that walk: two endpoints, one :class:`SiteCopyOptions`, and
the ``(source, target)`` adapter pairs the run copies content through.

The order inside :meth:`SitePlan.apply` is load-bearing and is the reason this is a plan
rather than a pipeline of independent steps:

* every target container exists **before** any structure is replayed — a lookup column
  names the list it points at, so that list must already have a target id;
* the web's own site columns are registered **before** the per-list replay — a list's
  ``Fields`` includes the site columns it inherits, so replaying a list afterwards uses
  the web column instead of minting a second, list-scoped copy;
* pages are copied **before** the handoff notes, which name the pages a copy could not
  carry;
* branding is **last** — an alternate-CSS URL may point into a library this run has just
  populated, so the asset has to exist before it is named;
* subsites come **after** their parent, each through its own context, because a subweb's
  sub-collections resolve against the context root otherwise.

Every step but the structure replay is best-effort: a failure is a note naming the step
and the web it failed on, and the walk continues. Structure replay is deliberately not —
:func:`~office365.migration.sharepoint.structure.provision_list_structure` already reports
what the service refused, and a pair with no structure is still a pair worth copying.

See ``design/0008-definitions-plans-reports.md``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, Iterable, Sequence, TypeVar, Union

from office365.migration.map import ContentTypeMap
from office365.migration.sharepoint.adapters import (
    SharePointLibrarySource,
    SharePointLibraryTarget,
    SharePointListSource,
    SharePointListTarget,
)
from office365.migration.sharepoint.branding import apply_web_branding
from office365.migration.sharepoint.handoff import EXTERNAL_LIST_TEMPLATE, detect_handoff, handoff_notes
from office365.migration.sharepoint.navigation import apply_navigation
from office365.migration.sharepoint.pages import DUPLICATE_RENAME, PageCopyReport, copy_site_pages
from office365.migration.sharepoint.security import apply_site_security
from office365.migration.sharepoint.site_settings import apply_web_settings
from office365.migration.sharepoint.structure import (
    compare_web_scope_structure,
    provision_list_structure,
    provision_web_scope_columns,
    web_scope_note,
)
from office365.runtime.converters.scalars import normalize_guid
from office365.runtime.operations import Progress
from office365.sharepoint.lists.templates.type import ListTemplateType
from office365.sharepoint.webs.creation_information import WebCreationInformation
from office365.sharepoint.webs.templates.type import WebTemplateType

if TYPE_CHECKING:
    from office365.migration.adapters.filesystem import FileSystemSource
    from office365.migration.sharepoint.package_target import SharePointPackageTarget
    from office365.sharepoint.client_context import ClientContext
    from office365.sharepoint.lists.list import List as SPList
    from office365.sharepoint.webs.web import Web

    #: The adapter pairs a copy builds. A file-share source still targets a SharePoint
    #: list/library; only the server-side package path differs.
    Source = Union[FileSystemSource, SharePointLibrarySource, SharePointListSource]
    Target = Union[SharePointLibraryTarget, SharePointListTarget, SharePointPackageTarget]

logger = logging.getLogger(__name__)

__all__ = [
    "LIST_SCOPE_SELECT",
    "SiteCopyOptions",
    "SitePlan",
    "context_for",
    "is_migrated_as_items",
    "list_adapters",
    "list_id_map",
    "list_source",
    "provision_list",
]

_T = TypeVar("_T")

#: ``SPListTemplateType.WebPageLibrary`` — the modern pages library.
_WEB_PAGE_LIBRARY = ListTemplateType.WebPageLibrary.value

#: What a scope decision reads off a list handle. The default list read omits
#: ``AllowDeletion`` and ``IsSystemList``, so a read that wants
#: :func:`is_migrated_as_items` to mean anything has to name them. ``Title``, ``Id``,
#: ``BaseType``, ``BaseTemplate``, ``Description`` and ``ContentTypesEnabled`` ride
#: along because the same handles go on to structure capture.
LIST_SCOPE_SELECT = (
    "Title",
    "Id",
    "Hidden",
    "AllowDeletion",
    "IsSystemList",
    "BaseType",
    "BaseTemplate",
    "Description",
    "ContentTypesEnabled",
)


def is_migrated_as_items(sp_list: SPList) -> bool:
    """Whether a whole-site migration carries this list's content as items.

    Skips hidden lists, and the ones the service protects from deletion and itself marks as
    holding no end-user data (``AllowDeletion`` + ``IsSystemList``): that pair is how
    SharePoint marks the lists it provisions for itself (user information, the galleries,
    the taxonomy list), whatever template each came from. The pair is not deletion
    protection on its own -- the service also protects the default document library, which
    holds the site's own files (253 items on the tenant this was measured against, and the
    service reports ``IsSystemList`` false for it). The Site Pages library is skipped by
    name: a page row copied as a list item carries no canvas, so pages travel through
    :func:`~office365.migration.sharepoint.pages.copy_site_pages` instead. A business-data
    (BCS) external list is skipped too: it is a view over a BDC model that a copy cannot
    provision, so :func:`~office365.migration.sharepoint.handoff.detect_handoff` reports it
    instead of the structure replay creating a hollow list.

    The verdict is only as good as the read behind it: the default list read omits
    ``AllowDeletion`` and ``IsSystemList``, so a handle fetched without
    :data:`LIST_SCOPE_SELECT` answers ``True`` for a list the service provisions for
    itself.
    """
    if sp_list.hidden:
        return False
    if sp_list.allow_deletion is False and sp_list.is_system_list:
        return False
    if sp_list.base_template in (EXTERNAL_LIST_TEMPLATE, _WEB_PAGE_LIBRARY):
        return False
    return True


@dataclass(frozen=True)
class SiteCopyOptions:
    """What a site copy does, as one value instead of nine positional arguments.

    ``include``/``exclude`` are the per-web scope; the rest are the fidelity switches.
    ``warnings``, ``pairs`` and ``progress`` are not here: they are the run the plan
    belongs to, not a choice about the copy.
    """

    include: frozenset[str] | None = None
    exclude: frozenset[str] = frozenset()
    provision_structure: bool = True
    include_subwebs: bool = False
    preserve_permissions: bool = False
    migrate_navigation: bool = False
    migrate_pages: bool = True
    duplicate_page_behavior: str = DUPLICATE_RENAME
    migrate_site_settings: bool = True


@dataclass
class SitePlan:
    """One web's copy, and — through :meth:`_copy_subwebs` — its subsites'.

    A plan does not read anything when it is built: it holds the two contexts, the options
    and the run's sinks. :meth:`apply` is the walk; :attr:`pairs` is what it resolved.
    """

    source_context: ClientContext
    target_context: ClientContext
    options: SiteCopyOptions = field(default_factory=SiteCopyOptions)
    warnings: list[str] = field(default_factory=list)
    pairs: list[tuple[Source, Target]] = field(default_factory=list)
    progress: "Callable[[Progress], None] | None" = None

    def apply(self) -> list[tuple[Source, Target]]:
        """Copy this web in the order above, then its subsites; return the pairs."""
        self._copy_web()
        return self.pairs

    def _copy_web(self) -> None:
        """This web's share of the walk, in the one order that works."""
        source_web, target_web = self.source_context.web, self.target_context.web
        if self.options.preserve_permissions:
            self._best_effort(
                "site security",
                self.source_context.base_url,
                lambda: apply_site_security(source_web, target_web, self.warnings),
            )
        if self.options.migrate_navigation:
            self._report("navigation")
            self._best_effort(
                "navigation",
                self.source_context.base_url,
                lambda: apply_navigation(source_web, target_web, self.warnings),
            )
        self._copy_settings(source_web, target_web)
        self._report("lists")
        source_lists: Iterable[SPList] = source_web.lists.select(LIST_SCOPE_SELECT).get().execute_query()
        page_report = self._copy_pages(source_web, target_web)
        self._copy_handoff_notes(source_web, source_lists, page_report)
        selected = _select_lists(source_lists, self.options.include, self.options.exclude)
        resolved = self._ensure_containers(selected)
        list_id_map = self._list_id_map(resolved, source_lists)
        self._provision_web_columns(source_web, target_web, list_id_map)
        self._compare_web_columns(source_web, target_web)
        self._build_pairs(resolved, list_id_map)
        self._copy_branding(source_web, target_web)
        self._copy_subwebs(source_web)

    # -- steps -------------------------------------------------------------------

    def _copy_settings(self, source_web: Web, target_web: Web) -> None:
        """Title and Description — the settings a web states about itself."""
        report = self._best_effort(
            "site settings",
            target_web.context.base_url,
            lambda: apply_web_settings(source_web, target_web, preserve=self.options.migrate_site_settings),
        )
        if report is not None:
            self._note(report.summary())

    def _copy_pages(self, source_web: Web, target_web: Web) -> PageCopyReport | None:
        """Modern site pages; web part bindings and classic bodies become notes."""
        if not self.options.migrate_pages:
            return None
        self._report("pages")
        report = self._best_effort(
            "page copy",
            source_web.context.base_url,
            lambda: copy_site_pages(
                source_web, target_web, duplicate_behavior=self.options.duplicate_page_behavior, warnings=self.warnings
            ),
        )
        if report is not None:
            summary = report.summary()
            if summary:
                logger.info(summary)
                self.warnings.append(summary)
        return report

    def _copy_handoff_notes(
        self, source_web: Web, source_lists: Iterable[SPList], page_report: PageCopyReport | None
    ) -> None:
        """Name the artifacts neither the adapters nor the page copy can carry."""
        notes = self._best_effort(
            "handoff detection",
            source_web.context.base_url,
            lambda: handoff_notes(detect_handoff(source_web, source_lists), page_report),
        )
        if notes is not None:
            self.warnings.extend(notes)

    def _ensure_containers(self, selected: Sequence[SPList]) -> list[tuple[SPList, SPList]]:
        """Every target list the copy needs, created (type only) where it is missing."""
        self._report("containers", total=len(selected))
        resolved: list[tuple[SPList, SPList]] = []
        for position, source_list in enumerate(selected, start=1):
            resolved.append((source_list, _ensure_target_list(self.target_context, source_list)))
            self._report("containers", done=position, total=len(selected), title=source_list.title)
        return resolved

    def _list_id_map(self, resolved: Sequence[tuple[SPList, SPList]], source_lists: Iterable[SPList]) -> dict[str, str]:
        """Normalized source list id → target list id, for the column replay.

        A lookup may reference a list that is *not* in the include/exclude scope but is
        already present on the target; those are matched by title so their values can still
        be remapped instead of being dropped.
        """
        list_id_map = _list_id_map_from_pairs(resolved)
        targets_by_title = _target_list_ids_by_title(self.target_context.web)
        for source_list in source_lists:
            source_id = normalize_guid(source_list.id)
            title = source_list.title
            target_id = targets_by_title.get(title) if title else None
            if source_id and target_id and source_id not in list_id_map:
                list_id_map[source_id] = target_id
        return list_id_map

    def _provision_web_columns(self, source_web: Web, target_web: Web, list_id_map: dict[str, str]) -> None:
        """Register the web's own site columns before any list replay."""
        if not self.options.provision_structure:
            return
        report = self._best_effort(
            "web-scope column provisioning",
            target_web.context.base_url,
            lambda: provision_web_scope_columns(source_web, target_web, list_id_map=list_id_map),
        )
        if report is not None:
            self._note(report.summary())
            self.warnings.extend(report.warnings())

    def _compare_web_columns(self, source_web: Web, target_web: Web) -> None:
        """Say which web-level definitions the target still lacks."""
        missing = self._best_effort(
            "web-scope structure comparison",
            target_web.context.base_url,
            lambda: compare_web_scope_structure(source_web, target_web),
        )
        if missing is None:
            return
        note = web_scope_note(missing, source_web.context.base_url)
        if note:
            logger.debug(note)
            self.warnings.append(note)

    def _build_pairs(self, resolved: Sequence[tuple[SPList, SPList]], list_id_map: dict[str, str]) -> None:
        """Replay each list's structure and hand the run its adapter pair."""
        for position, (source_list, target_list) in enumerate(resolved, start=1):
            if self.options.provision_structure:
                content_type_map, structure_warnings = provision_list(source_list, target_list, list_id_map)
            else:
                content_type_map, structure_warnings = None, []
            source, target = list_adapters(source_list, target_list, content_type_map=content_type_map)
            target.warnings.extend(structure_warnings)
            self.pairs.append((source, target))
            self._report("structure", done=position, total=len(resolved), title=source_list.title)

    def _copy_branding(self, source_web: Web, target_web: Web) -> None:
        """Master page, custom master, logo, alternate CSS and theme folder — last."""
        self._report("branding")
        report = self._best_effort(
            "branding copy",
            target_web.context.base_url,
            lambda: apply_web_branding(source_web, target_web, preserve=self.options.migrate_site_settings),
        )
        if report is not None:
            self._note(report.summary())

    def _copy_subwebs(self, source_web: Web) -> None:
        """Each child web as its own plan, so its notes name the child."""
        child_webs = list(source_web.webs.get().execute_query())
        if not child_webs:
            return
        if not self.options.include_subwebs:
            names = [web.title or _web_identity(web)[0] for web in child_webs]
            note = (
                f"{len(child_webs)} subsite(s) were not migrated (pass include_subwebs=True to "
                f"include them): {', '.join(names)}"
            )
            logger.debug(note)
            self.warnings.append(note)
            return
        for source_child in child_webs:
            SitePlan(
                context_for(self.source_context, _own_url(source_child)),
                _ensure_target_context(self.target_context, source_child),
                self.options,
                warnings=self.warnings,
                pairs=self.pairs,
                progress=self.progress,
            ).apply()

    # -- the run -----------------------------------------------------------------

    def _best_effort(self, label: str, subject: str, step: "Callable[[], _T]") -> "_T | None":
        """Run one step; a failure becomes a note naming the step and never aborts.

        The eight ``except`` blocks this replaces each said "… failed for <url>", which is
        the same sentence with the step spelled differently eight times. ``subject`` is the
        web it failed on: the *source* web for a step that reads it, the target for a step
        that writes it.
        """
        try:
            return step()
        except Exception as e:  # noqa: BLE001 — a site copy is best-effort per step
            self.warnings.append(f"{label} failed for {subject}: {e}")
            return None

    def _note(self, summary: str) -> None:
        if summary:
            self.warnings.append(summary)

    def _report(self, stage: str, done: int = 0, total: int | None = None, title: str | None = None) -> None:
        """Emit one resolution step, if a callback was supplied.

        Resolution used to be the session's silent phase: it provisions target containers
        and replays every list's structure before anything is copied, so a run printed its
        plan and then sat quiet. These steps give the same ``Progress`` heartbeat the
        runner emits: ``lists`` (what is in scope), ``containers`` (target lists
        created/found), ``structure`` (per list columns/content types/views), and the
        indeterminate ``pages`` / ``navigation`` / ``branding`` stages.
        """
        if self.progress is not None:
            self.progress(Progress(done=done, total=total, stage=stage, items=[title] if title else None))


def _select_lists(
    source_lists: Iterable[SPList],
    include_titles: frozenset[str] | None,
    exclude_titles: frozenset[str],
) -> list[SPList]:
    """The lists a run migrates: migratable, and inside the include/exclude scope."""
    selected: list[SPList] = []
    for source_list in source_lists:
        title = source_list.title
        if not title or title in exclude_titles:
            continue
        if include_titles is not None and title not in include_titles:
            continue
        if not is_migrated_as_items(source_list):
            continue
        selected.append(source_list)
    return selected


def provision_list(
    source_list: SPList, target_list: SPList, list_id_map: dict[str, str] | None = None
) -> tuple[ContentTypeMap, list[str]]:
    """Capture the source list structure and replay it onto the target list.

    Structure provisioning is best-effort where SharePoint Online constrains it
    (a fresh column cannot be attached to a custom content type over REST); those
    columns are reported as warnings rather than aborting the resolution.

    Args:
        source_list: The source list whose structure is captured.
        target_list: The target list to replay it onto (container must exist).
        list_id_map: Normalized source list id -> target list id, used to repoint
            lookup columns at the target list (see
            :meth:`~office365.sharepoint.fields.collection.FieldCollection.ensure_columns`).

    Returns:
        The content-type identity map built while provisioning (SharePoint
        assigns recreated list content types a fresh ``StringId``, so items
        carrying the source ``ContentTypeId`` must be rewritten to the target
        one) and the human-readable warnings the target did not apply.
    """
    structure = source_list.definition()
    entries: dict[str, str] = {}
    warnings: list[str] = []
    for warning in provision_list_structure(target_list, structure, content_type_map=entries, list_id_map=list_id_map):
        # The list's name is the log line's context; the bare warning goes to the
        # caller's sink, which is where an operator already reads it. Logging it at
        # ``warning`` too printed every note twice (once with the prefix, once
        # without) through logging's last-resort handler.
        logger.debug("list %r: %s", source_list.title, warning)
        warnings.append(warning)
    return ContentTypeMap(entries), warnings


def _list_id_map_from_pairs(resolved: Sequence[tuple[SPList, SPList]]) -> dict[str, str]:
    """Normalized source->target list ids for the lists resolved for one web."""
    result: dict[str, str] = {}
    for source_list, target_list in resolved:
        source_id = normalize_guid(source_list.id)
        target_id = normalize_guid(target_list.id)
        if source_id and target_id:
            result[source_id] = target_id
    return result


def list_id_map(source_web: Web, target_web: Web) -> dict[str, str]:
    """Match lists across two webs by title, keyed by normalized source list id.

    Used by the single-list resolver, which only ever provisions one list and so
    cannot build the map from the resolved pairs. A lookup referencing a list that
    exists on both sides is repointed; one referencing a list absent from the
    target is left unresolved (and skipped with a warning).
    """
    targets_by_title = _target_list_ids_by_title(target_web)
    result: dict[str, str] = {}
    for source_list in source_web.lists.get().execute_query():
        source_id = normalize_guid(source_list.id)
        title = source_list.title
        target_id = targets_by_title.get(title) if title else None
        if source_id and target_id:
            result[source_id] = target_id
    return result


def _target_list_ids_by_title(target_web: Web) -> dict[str, str]:
    """Normalized target list ids keyed by list title for one target web."""
    result: dict[str, str] = {}
    for target_list in target_web.lists.get().execute_query():
        title = target_list.title
        target_id = normalize_guid(target_list.id)
        if title and target_id:
            result[title] = target_id
    return result


def list_adapters(
    source_list: SPList, target_list: SPList, *, content_type_map: ContentTypeMap | None = None
) -> tuple[Source, Target]:
    """Build the source/target adapter pair for one resolved list/library."""
    if source_list.is_document_library:
        source = SharePointLibrarySource(source_list.root_folder, sp_list=source_list)
        folder = target_list.root_folder.get().execute_query()
        target = SharePointLibraryTarget(folder, sp_list=target_list, content_type_map=content_type_map)
    else:
        source = SharePointListSource(source_list)
        target = SharePointListTarget(target_list, content_type_map=content_type_map)
    return source, target


def _ensure_target_list(context: ClientContext, source_list: SPList) -> SPList:
    """The target list matching ``source_list``'s title, created (type only) if absent."""
    title = source_list.title
    if not title:
        raise ValueError("cannot resolve a target list for a source list without a title")
    target = context.web.lists.ensure_list(title, template_type=_template_type(source_list))
    target.execute_query()
    return target


def _ensure_target_context(parent_context: ClientContext, source_web: Web) -> ClientContext:
    """The context of the target subsite mirroring ``source_web`` (created if absent).

    Rooted at the target subsite, because a subweb's sub-collections resolve against the
    context root otherwise. Only the context comes back: it is what the run reads and names
    the web by, and a web object carrying the parent's context is a note about the parent
    waiting to happen.
    """
    leaf, title, template = _web_identity(source_web)
    for existing in parent_context.web.webs.get().execute_query():
        if _web_leaf(existing) == leaf.casefold():
            return context_for(parent_context, _own_url(existing))
    created = parent_context.web.webs.add(WebCreationInformation(Title=title, Url=leaf, WebTemplate=template))
    created.execute_query()
    created_url = _own_url(created) or f"{parent_context.base_url.rstrip('/')}/{leaf.strip('/')}"
    return context_for(parent_context, created_url)


def _own_url(web: Web) -> str:
    """The web's own URL, or empty when the read asked for neither spelling of it.

    Deliberately not ``web.context.base_url``, which is what a *note* names a web by: these
    three callers decide *which site a context is rooted at* and *which leaf a subweb is
    matched by*, so a URL the web does not carry must stay unknown -- standing in the site
    it hangs from would make a subsite the parent. Everywhere else the context is the
    address: a subweb is reached through a context of its own
    (:func:`_ensure_target_context`), so its notes name the subweb.
    """
    return web.absolute_url or ""


def _web_identity(web: Web) -> tuple[str, str, str]:
    """A web's URL leaf, display title and template (REST-creation inputs)."""
    raw = _own_url(web)
    leaf = raw.rstrip("/").rsplit("/", 1)[-1]
    title = web.title or leaf
    template = web.web_template or WebTemplateType.STS_MODERN.value
    return leaf, title, template


def _web_leaf(web: Web) -> str:
    """A web's URL leaf, case-folded, for identity matching across tenants."""
    return _web_identity(web)[0].casefold()


def _template_type(source_list: SPList) -> ListTemplateType:
    value = source_list.base_template
    if value is not None:
        try:
            return ListTemplateType(value)
        except ValueError:
            pass
    return ListTemplateType.DocumentLibrary if source_list.is_document_library else ListTemplateType.GenericList


def context_for(context: ClientContext, url: str | None) -> ClientContext:
    """The registered context, or an authenticated clone for another site URL.

    Source and target may live in different site collections of the same tenant; the clone
    reuses the registered context's authentication and transport.
    """
    if not url or _same_site(context.base_url, url):
        return context
    return context.clone(url)


def _same_site(a: str | None, b: str | None) -> bool:
    return (a or "").rstrip("/").casefold() == (b or "").rstrip("/").casefold()


def list_source(source_list: SPList) -> Source:
    if source_list.is_document_library:
        return SharePointLibrarySource(source_list.root_folder, sp_list=source_list)
    return SharePointListSource(source_list)
