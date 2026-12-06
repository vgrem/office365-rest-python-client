"""Resolve a declarative :class:`MigrationTask` into source/target adapters.

SPMT-shaped tasks (``Add-SPMTTask``) name a source and a target site/list; this
turns them into the toolkit's ``DataSource``/``DataTarget`` pair against a
SharePoint ``ClientContext``. Client-side REST uploads are the default; set
``MigrationSettings.use_migration_api`` for the server-side Migration API path
(full fidelity: versions/ACLs).

A **site** task (``migrate_all``) is resolved by :func:`resolve_site_task`, which
walks the source web's lists and document libraries and returns one adapter pair
per migratable list. The walk itself — scope, containers, structure, security,
navigation, pages, settings, branding, then subsites — is
:class:`~office365.migration.sharepoint.plan.SitePlan`; this module only turns the
task descriptor into a plan. The registered ``context`` is the target; a source on
a different site collection in the same tenant is reached through an authenticated
clone (:meth:`ClientContext.clone`).

Subsites are **not** migrated by default: they are detected and reported through
the resolution ``warnings`` sink (``session.warnings()``). Pass
``include_subwebs=True`` to provision the matching target subsites and migrate
their lists too. Every web is addressed through its own clone (a subweb's
sub-collections resolve against the context root otherwise).

The artifacts a client-side copy cannot carry — pages/web parts, workflow
associations, InfoPath forms and business-data (BCS) external lists — are
reported through the same sink (see
:mod:`office365.migration.sharepoint.handoff`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Sequence

from office365.migration.adapters.filesystem import FileSystemSource
from office365.migration.map import ContentTypeMap
from office365.migration.sharepoint.adapters import SharePointLibraryTarget, SharePointListTarget
from office365.migration.sharepoint.pages import DUPLICATE_RENAME
from office365.migration.sharepoint.plan import (
    SiteCopyOptions,
    SitePlan,
    context_for,
    list_id_map,
    list_source,
    provision_list,
)
from office365.migration.tasks import FILE_SHARE, SHAREPOINT, MigrationTask
from office365.runtime.operations import Progress

if TYPE_CHECKING:
    from office365.migration.settings import MigrationSettings
    from office365.migration.sharepoint.package_target import SharePointPackageTarget
    from office365.migration.sharepoint.plan import Source, Target
    from office365.sharepoint.client_context import ClientContext
    from office365.sharepoint.folders.folder import Folder
    from office365.sharepoint.lists.list import List as SPList

__all__ = ["resolve_site_task", "resolve_task"]


def resolve_task(
    task: MigrationTask,
    context: ClientContext,
    settings: "MigrationSettings | None" = None,
    *,
    provision_structure: bool = True,
) -> tuple[Source, Target]:
    """Return a single ``(source, target)`` adapter pair for a task descriptor.

    Use :func:`resolve_site_task` for ``migrate_all`` / whole-site tasks. For a
    SharePoint task, the target list's structure is replayed from the source
    before content is copied (``provision_structure=False`` to skip that).
    """
    if task.kind == FILE_SHARE:
        return _file_share(task, context, settings)
    if task.kind == SHAREPOINT:
        if task.migrate_all or not task.source_list:
            raise NotImplementedError(
                "resolve_task resolves one source list; use resolve_site_task (or "
                "MigrationSession.add_site_task) for a whole-site / migrate_all task"
            )
        return _sharepoint(task, context, settings, provision_structure=provision_structure)
    raise ValueError(f"unsupported task kind {task.kind!r}")


def resolve_site_task(
    task: MigrationTask,
    context: ClientContext,
    settings: "MigrationSettings | None" = None,
    *,
    include: Sequence[str] | None = None,
    exclude: Sequence[str] | None = None,
    provision_structure: bool = True,
    include_subwebs: bool = False,
    preserve_permissions: bool = False,
    migrate_navigation: bool = False,
    migrate_pages: bool = True,
    duplicate_page_behavior: str = DUPLICATE_RENAME,
    migrate_site_settings: bool = True,
    warnings: list[str] | None = None,
    progress: "Callable[[Progress], None] | None" = None,
) -> list[tuple[Source, Target]]:
    """Resolve a whole-site task into one ``(source, target)`` pair per list.

    Walks every migratable list and document library on the source site, pairs it
    with the target list of the same title (**creating the list container if it is
    missing**), and, unless ``provision_structure`` is false, replays the source
    list's columns, content types and views onto the target before content is
    copied (:func:`~office365.migration.sharepoint.structure.provision_list_structure`).
    The registered ``context`` is treated as the target site; a source on a
    different site collection in the same tenant is reached through an
    authenticated clone.

    By default the source web's **subsites are not migrated**; when any exist a
    human-readable note is appended to ``warnings`` (and logged). Pass
    ``include_subwebs=True`` to mirror the subsite tree on the target (creating a
    missing target subsite with the source's template) and migrate their lists too.

    Args:
        task: A ``SHAREPOINT`` task; its ``source_list`` is ignored.
        context: The target ``ClientContext``.
        settings: Migration settings (the server-side Migration API path is not
            supported for whole-site tasks).
        include: If given, only these source list titles are migrated.
        exclude: Source list titles to skip.
        provision_structure: Recreate the source list's structure on the target
            list (default). Pass ``False`` to only create the containers.
        include_subwebs: Recurse into subsites, creating matching target subsites.
        preserve_permissions: Best-effort re-create each web's security scope —
            custom site groups, their membership, and web-level role assignments
            (same-tenant, by login). Unresolvable principals are reported.
        migrate_navigation: Best-effort copy each web's Quick Launch and top
            navigation (source links rewritten to the target). Additive and
            idempotent; dynamic nodes are skipped.
        migrate_pages: Copy each web's modern site pages — the page is created
            through the ``sitepages`` endpoint, its canvas and page metadata are
            written, and it is published when the source page was. Classic pages
            and web part data bindings are reported, not carried.
        duplicate_page_behavior: What to do when a target page of that name
            already exists — ``RENAME`` (default, as SPMT), ``SKIP`` or
            ``OVERWRITE``.
        migrate_site_settings: Copy each web's ``Title`` and ``Description`` onto
            the target web when they differ (the ``PRESERVE_ALL_SETTINGS`` mode),
            and carry its branding (master page, custom master, logo, alternate CSS
            and theme folder) rebased onto the target's path, written only where the
            target resolves the asset it names. The site-collection and regional
            settings stay out of scope and are reported.
        warnings: Optional sink for resolution-level notes (subsites skipped,
            web parts, workflows, InfoPath forms, BCS external lists and pages with
            no copyable body detected but not migrated).
        progress: Optional ``ProgressCallback`` fired as containers are created and
            each list's structure is replayed, so the provisioning phase reports
            instead of running silent (``lists`` / ``containers`` / ``structure``
            stages, then indeterminate ``pages`` / ``navigation`` / ``branding``
            ones).
    """
    if task.kind != SHAREPOINT:
        raise ValueError(f"a site task must be kind {SHAREPOINT!r}, got {task.kind!r}")
    if settings is not None and settings.use_migration_api:
        raise NotImplementedError(
            "the server-side Migration API target is per-library; register one task "
            "per library instead of a whole-site task"
        )
    plan = SitePlan(
        context_for(context, task.sharepoint_source_site_url),
        context_for(context, task.target_site_url),
        SiteCopyOptions(
            include=frozenset(include) if include else None,
            exclude=frozenset(exclude) if exclude else frozenset(),
            provision_structure=provision_structure,
            include_subwebs=include_subwebs,
            preserve_permissions=preserve_permissions,
            migrate_navigation=migrate_navigation,
            migrate_pages=migrate_pages,
            duplicate_page_behavior=duplicate_page_behavior,
            migrate_site_settings=migrate_site_settings,
        ),
        warnings=warnings if warnings is not None else [],
        progress=progress,
    )
    return plan.apply()


def _attach_warnings(target: Target, warnings: list[str]) -> None:
    """Record structure-provisioning warnings on the target adapter for the session."""
    target.warnings.extend(warnings)


def _shape_refusal(source_title: "str | None", source_holds_files: bool, target_title: "str | None") -> str:
    """Why a source/target pair cannot carry content, in the terms the caller used.

    A file has no list-record shape and a record is not a file body, so a pair that
    disagrees about files vs records cannot migrate anything: the record target fails
    on the first write (``TypeError: object is not iterable``) and the file target
    writes the record's ``repr`` into a file. Refusing at resolve time costs one
    round-trip and says what to change.
    """
    source = repr(source_title) if source_title else "the source"
    target = repr(target_title) if target_title else "the target"
    if source_holds_files:
        return (
            f"{source} holds files and {target} is a list, not a document library: a file has no "
            "list-record shape, so nothing would be written — point the task at a document library"
        )
    return (
        f"{source} holds list records and {target} is a document library: a record is not a file, "
        "and the library target would write one whose content is the record's repr — point the task at a list"
    )


def _file_share(
    task: MigrationTask, context: ClientContext, settings: "MigrationSettings | None"
) -> tuple[Source, Target]:
    if not task.file_share_source:
        raise ValueError("a file-share task requires file_share_source")
    source = FileSystemSource(task.file_share_source)
    target_context = context_for(context, task.target_site_url)
    target_list, folder = _target_folder(target_context, task)
    if not target_list.is_document_library:
        raise ValueError(_shape_refusal(task.file_share_source, True, target_list.title))
    return source, _build_target(task, target_context, settings, target_list, folder)


def _sharepoint(
    task: MigrationTask,
    context: ClientContext,
    settings: "MigrationSettings | None",
    *,
    provision_structure: bool = True,
) -> tuple[Source, Target]:
    source_context = context_for(context, task.sharepoint_source_site_url)
    target_context = context_for(context, task.target_site_url)
    source_list = source_context.web.get_list_by_title(task.source_list).get().execute_query()
    source = list_source(source_list)
    target_list, folder = _target_folder(target_context, task)
    if source_list.is_document_library != target_list.is_document_library:
        raise ValueError(_shape_refusal(source_list.title, source_list.is_document_library, target_list.title))
    # Always replay structure over REST. The server-side package path does not
    # emit columns/content types/views yet, so skipping this would silently drop
    # them from the target (the package builder only carries the library, folders,
    # files, and file versions).
    if provision_structure:
        id_map = list_id_map(source_context.web, target_context.web)
        content_type_map, structure_warnings = provision_list(source_list, target_list, id_map)
    else:
        content_type_map, structure_warnings = None, []
    target = _build_target(task, target_context, settings, target_list, folder, content_type_map=content_type_map)
    _attach_warnings(target, structure_warnings)
    return source, target


def _target_folder(context: ClientContext, task: MigrationTask) -> tuple[SPList, Folder]:
    """The target list and (when set) the relative target subfolder."""
    target_list = context.web.get_list_by_title(task.target_list).get().execute_query()
    folder = target_list.root_folder.get().execute_query()
    if task.target_list_relative_path:
        url = f"{(folder.server_relative_url or '').rstrip('/')}/{task.target_list_relative_path.strip('/')}"
        folder = context.web.get_folder_by_server_relative_url(url)
    return target_list, folder


def _build_target(
    task: MigrationTask,
    context: ClientContext,
    settings,
    target_list: SPList,
    folder: Folder,
    *,
    content_type_map: ContentTypeMap | None = None,
) -> Target:
    if settings is not None and settings.use_migration_api:
        if target_list.is_document_library:
            return _package_target(task, context, target_list)
        # A package can express a file, a folder and a file's list item — nothing
        # else: there is no ``<List>`` provisioning object, so a record has no
        # shape in ``Manifest.xml`` and would be written as a file whose content is
        # the record's repr. Records have no version history to preserve either, so
        # the REST path loses nothing a package could have carried.
        target = SharePointListTarget(target_list, content_type_map=content_type_map)
        _attach_warnings(
            target,
            [
                f"{target_list.title!r} is a list, not a document library: the server-side Migration API "
                "carries files and folders only, so this task migrates records over REST"
            ],
        )
        return target
    if target_list.is_document_library:
        return SharePointLibraryTarget(folder, sp_list=target_list, content_type_map=content_type_map)
    return SharePointListTarget(target_list, content_type_map=content_type_map)


def _package_target(task: MigrationTask, context: ClientContext, library: SPList) -> SharePointPackageTarget:
    """The server-side Migration API target (provisions containers)."""
    from urllib.parse import urlparse

    from office365.migration.sharepoint.package_target import SharePointPackageTarget

    web = context.web.get().execute_query()
    root = library.root_folder
    root.ensure_properties(["UniqueId", "ServerRelativeUrl"]).execute_query()
    parent = root.parent_folder.ensure_property("UniqueId")
    parent.execute_query()
    containers = context.site.provision_migration_containers().execute_query().value
    return SharePointPackageTarget(
        context.site,
        web.id,
        content_uri=containers.DataContainerUri,
        manifest_uri=containers.MetadataContainerUri,
        encryption_key=containers.EncryptionKey,
        site_url=context.base_url,
        list_title=library.title or "",
        list_url=root.server_relative_url,
        web_url=urlparse(context.base_url).path or "/",
        root_folder_id=root.unique_id,
        root_folder_parent_id=parent.unique_id,
        source_type="FileShare" if task.kind == FILE_SHARE else "SharePointOnline",
    )
