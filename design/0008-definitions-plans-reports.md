# Definitions, plans and reports: one contract for the attached and the detached

The migration layer has one protocol and six spellings of it. A list's structure states itself —
`List.definition()` hands back a `ListDefinition`, which serialises to JSON, reads back with
`from_dict`, diffs against what a target holds, and is replayed by
`provision_list_structure`. Nothing else in `office365/migration/sharepoint/` does that. Six
neighbouring modules each carry their own half of it: a capture function that needs a context, a
write function that needs two webs, a comparer for "does the target already have it", and a
`*Report` of what could not be carried.

Measured, today:

| Module | Lines | Provides |
| --- | --- | --- |
| `sharepoint/structure.py` | 780 | `provision_web_scope_columns`, `compare_web_scope_structure`, `provision_list_structure` |
| `sharepoint/pages.py` | 753 | `copy_site_pages` → `PageCopyReport` |
| `sharepoint/security.py` | 500 | `apply_site_security`, `SiteGroup`, `PermissionLevel`, `ListSecurityReport` |
| `sharepoint/branding.py` | 251 | `capture`/`apply` → `WebBranding`/`WebBrandingReport` |
| `sharepoint/site_scope.py` | 217 | `SiteScope` (site-collection half) |
| `sharepoint/site_settings.py` | 182 | `apply_web_settings` → `WebSettingsReport` |
| `sharepoint/navigation.py` | 160 | `apply_navigation` |
| `sharepoint/resolvers.py` | 823 | `resolve_task`, `resolve_site_task`, `_resolve_web` |

`_resolve_web` is the whole of it in one function: **118 lines, 13 positional parameters, and —
with the six one-line wrappers it calls — eight `except Exception` blocks, each appending a
differently-worded note** to the same `warnings` list. The order inside it is load-bearing and undocumented — pages before containers,
web-scope columns before per-list structure, branding last — and only readable by reading it.
Adding a step means adding a fourteenth parameter and threading it through both `resolve_site_task`
and the recursive call.

This document is the shape that replaces it.

## 1. The contract that already exists

`office365/sharepoint/lists/definition.py` is not migration code and does not import migration. It
sits beside `List`, which is what it describes:

```
List.definition()        -> ListDefinition          (attached: reads the list)
ListDefinition.to_json() -> dict                    (detached: JSON, no reads)
ListDefinition.from_json(d, ctx) -> ListDefinition  (detached: one context to build models in)
ListDefinition.diff(found) -> DefinitionDiff        (detached + one read of the target)
provision_list_structure(source_list, target_list, ...)  (attached: writes)
```

Four facts make that work, and every one of them is a fact about a *type*, not about migration:

- a definition is a **plain mapping** — `ContentTypeDefinition`, `ViewDefinition`,
  `ColumnDelta`, `SettingDelta` are dataclasses, `json.dumps`-able, no `ClientObject` in them;
- a definition can be **diffed** against a live target, and the diff is a list of deltas, so the
  writer sends only what differs (idempotent by construction — a blind MERGE bumps metadata and
  makes every re-run look like a change);
- the reader and writer are **separate** from the definition; capture needs a context, replay needs
  two, the definition needs neither;
- it lives **beside the model it describes**, so the field names are stated once, by the type.

## 2. Three nouns

| | `Definition` | `Plan` | `Report` |
| --- | --- | --- | --- |
| says | what a thing is | what will be done to two things | what was done, and what could not be |
| needs a context | only to *capture* | yes (source + target) | no |
| survives JSON | yes | no (holds live contexts) | yes |
| lives | beside the model | migration | migration |
| operations | `to_dict`, `from_dict`, `diff(found)` | `apply()`, `stream()`, `verify()` | `findings`, `summary()` |

`Plan` is the pair of endpoints plus the definition:

```
SitePlan(source_context, target_context, options)   holds the endpoints and one option set
SitePlan.apply()  -> list of (source, target)   writes containers, structure, security,
                                               navigation, pages, settings, branding, subsites
SitePlan.verify() -> SiteReport                reads the target back and diffs it against the
                                               same definitions            (slice 4)
```

This is the chained contract `source.export().import()` asks for, without materialising bytes:
the definition is what an export would return, `apply` is the import, and both take it from the
same place. A `stream()` that yields the pairs one at a time arrives with `verify()` (slice 4);
today the run drives the pairs `apply` resolved, and a resumed run must not re-apply structure
it already applied — which is why the pairs are a value the plan hands over rather than something
`apply` writes.

`SiteReport` is **one shape** for all of it — a frozen list of findings, each naming a step
(`security`, `navigation`, `settings`, `structure`, `pages`, `branding`), a subject (the web or
list) and a reason — plus `summary()`. The six `verify_*` functions and their six report classes
become one `verify()` returning the same type. A finding that is only a note is a finding with no
reason; a step that raised becomes a finding naming the exception *and the step*, which is what
today's eight `except` blocks are trying to say in eight different wordings.

## 3. Why the definition is detached, and why it lives beside the model

The library already settled this for plain reads: a column's rank in a plain read is a fact about
the type (`@odata(default=3)` on `Web.Description`), not about the caller. A definition is the same
kind of fact at a larger grain — `WebBranding` says "a web's branding is these six column names",
which is equally true for an assessor, a diff tool, or a library user who wants to reproduce a
web's branding elsewhere. Keeping it in `migration/` is what forces the module-local vocabulary the
last few commits deleted: `WEB_SETTINGS`, `PropertiesWrite`, `writable(settings, *, is_library)`,
`comparable(settings)` — second copies of `TypeSchema.defaults` and `TypeSchema.serializable`.

So the placement rule, stated once:

> A **definition** lives beside the model it describes and derives its field names from the model's
> `@odata` facts. **Migration** keeps only what is about migration: reports and findings
> (`handoff.py`), source↔target mapping (`map.py`, `identity.py`), checkpointing, and the engine.

Renames that follow, one commit per model:

| Now (`migration/sharepoint/`) | Becomes | Model it sits beside |
| --- | --- | --- |
| `branding.WebBranding` | `webs/branding.py::BrandingDefinition` + `Web.branding()` | `Web` |
| `security.SiteGroup` | `principal/groups/definition.py::GroupDefinition` | `Group` |
| `security.PermissionLevel` | `permissions/roles/definitions/definition.py::RoleDefinitionDefinition` | `RoleDefinition` |
| `structure.WebScopeStructure` | `webs/definition.py::WebStructureDefinition` | `Web` |
| `site_scope.SiteScope` | `sites/definition.py::SiteScopeDefinition` | `Site` |

`pages.PageInfo` / `pages.PageLibrary` stay in migration: a page's copyable body is a migration
limitation, not a fact about `Page`. `handoff.*Finding` stays: it names what *cannot* be carried.

## 4. Why not `export()` returning bytes

The obvious chained spelling is `source.export().import()` where `export` returns a blob. It is
wrong for the same reason a whole-site task is not a package: a blob cannot be resumed. The run
needs to (a) checkpoint between lists so a throttled or interrupted copy resumes without
re-applying structure, (b) pace itself against the service's own limits, and (c) on a delta re-run,
diff against the target as it is now rather than as it was when the blob was written. A definition
that is a mapping plus a `diff(found)` gives all three; bytes give the first one only by writing
a checkpoint beside the bytes, which is the definition again, spelled worse.

## 5. `_resolve_web` becomes a plan

The 13 positional parameters are one fact — the options of a site copy — so they become one frozen
`SiteCopyOptions` (`include`, `exclude`, `provision_structure`, `include_subwebs`,
`preserve_permissions`, `migrate_navigation`, `migrate_pages`, `duplicate_page_behavior`,
`migrate_site_settings`). `warnings`, `pairs` and `progress` are not options: they are the run, and
they belong to the plan, not to each call.

The body becomes a fixed sequence over named steps, with the order written down where it is read
(the order the resolver already has — slice 2 moves it, it does not reorder it):

```
security     apply_site_security                                  when preserve_permissions
navigation   apply_navigation                                    when migrate_navigation
settings     apply_web_settings / apply_web_branding              Title + Description
── lists ────────────────────────────────────────────────────────
lists        read LIST_SCOPE_SELECT                              what is in scope
pages        copy_site_pages                                    before the handoff notes
handoff      detect_handoff                                     what a copy cannot carry
containers   ensure_target_list per selected list                all of them, before structure
web columns  provision_web_scope_columns                        before the per-list replay
compare      compare_web_scope_structure                        what the target still lacks
structure    provision_list_structure per pair                   after every container exists
branding     apply_web_branding                                 last: its assets must exist
subsites     SitePlan per child web                             recursion, same options
```

Behaviour is identical, and that is a testable claim rather than a hope — §6.

## 6. Acceptance: the request sequence does not change

A refactor of the resolver is accepted only if the same requests come out. The probe
(`/tmp/probe_site_plan.py`, scaffolding, not library code) drives `resolve_site_task` over a
scripted transport that records `{method, url, body}` for every request and answers from a fixed
site; it prints `{calls, warnings, pairs, failure}`.

Baseline on `bf253beef`: **103 calls** — 2 webs, 2 lists, a child site created and walked, 4
adapter pairs, one settings note, no failure. Every later slice is diffed against that file; a
changed URL, method, body or ordering is a defect. Two of the differences the probe cannot show
(warning wording, log lines) are read by eye.

## 7. Slices

1. **This document.** No code.
2. **`migration/plan.py` + `SitePlan`.** `_resolve_web` 118 → 30 lines, 13 parameters → one
   `SiteCopyOptions`, eight `except` blocks → one helper that names the step it failed on.
   `resolvers.py` drops from 823 to 317 lines and keeps only the task entry points. *No
   request-sequence change*, proven by the probe.
3. **Move the definitions into the library**, one commit per model, each gaining
   `definition()`/`to_dict`/`from_dict`/`diff()` — `BrandingDefinition`, then
   `GroupDefinition`/`RoleDefinitionDefinition`, then `SiteScopeDefinition`, then
   `WebStructureDefinition`. Net ~600 lines leave `migration/`; the field names come from
   `@odata` facts rather than module-local lists.
4. **Collapse the six `verify_*` into `Plan.verify()`** with one report shape, so "did it land" is
   asked the same way for every step.

Slices 3 and 4 are mechanical once slice 2 exists: each one replaces a capture function with a
definition and a write function with an `apply`, against a plan that already knows the endpoints.

## 8. What does not move

- `adapters.py` (2,980 lines). It is the item-level copy path and it is shaped by what it copies;
  a blanket rewrite buys nothing and risks the content path.
- The handoff findings. They exist precisely because a client-side copy cannot carry an artifact,
  which is a fact about migration.
- `map.py` / `identity.py`. Source-to-target identity resolution is migration's own problem.
- `resolve_task`. Per-library tasks are already one definition against one list; they are the
  contract's first caller, not a thing to be rewritten.
