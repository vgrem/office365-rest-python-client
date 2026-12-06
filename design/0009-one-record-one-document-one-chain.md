# 0009 — One record, one document, one chain

Status: proposal (no code yet). Supersedes the `Definition` + `STEPS` sketch of the previous
draft of this file: the record is the unit, not a definition dispatched to by kind.

Contents

- [1. The contract already exists, in the other half](#1-the-contract-already-exists-in-the-other-half)
- [2. `Record`: one type, extended not replaced](#2-record-one-type-extended-not-replaced)
- [3. What a record is for](#3-what-a-record-is-for)
- [4. `Document`: the intermediate format](#4-document-the-intermediate-format)
- [5. The chain](#5-the-chain)
- [6. Why nothing takes a context](#6-why-nothing-takes-a-context)
- [7. Where `execute_query()` fits, and where it cannot](#7-where-execute_query-fits-and-where-it-cannot)
- [8. Pages, worked through](#8-pages-worked-through)
- [9. Every scope is a record](#9-every-scope-is-a-record)
- [10. What this deletes](#10-what-this-deletes)
- [11. Slices, gates, costs](#11-slices-gates-costs)

## 1. The contract already exists, in the other half

`office365/migration/outlook/records.py` (312 lines) is the detached intermediary type, written
once and proven on three families (mail, calendar, contacts). Its class attributes are the whole
declaration, and its methods are the whole contract:

```python
class SidecarRecord:
    model: ClassVar[type[ClientObject]]  # the type this record speaks for
    item_type: ClassVar[str] = "file"  # the noun a manifest/finding prints
    content_suffix, provenance, identity, label, verified, columns, options_class
```

| member | the question it answers |
| --- | --- |
| `of(entity)` / `from_json(envelope)` | what this is, with a service or without one (renamed `extract`, §2) |
| `to_json()` | what is written to disk |
| `canonical(options)` / `digest(options)` | what a verification compares |
| `source_id` / `dest_path` / `label_of` | where it sits in the tree, and what a human sees |

Its docstring states the design goal in the words this proposal needs:

> Nothing here lists a field, so a column a model gains is exported, replayed and verified
> without a function being edited. […]
> The model inside is hydrated on the library's own credential-less context, and it is never
> handed out: **a record is a document**, so the only thing it can do with a service is render
> one.

Two facts show it was built to be generalised rather than to be an Outlook class: `provenance`
already defaults to `()`, and `item_type` already carries the noun (`"message"`, `"event"`,
`"contact"`, `"file"`, `"folder"`, `"attachment"`) that adapters validate on — *"a calendar
imports events, not `'contact'`"*. A third is structural: the tree machinery beside it is
`Generic` over the record type (`_TreeRecord = TypeVar(bound=SidecarRecord)`,
`ServiceSource`/`ServiceTarget`), so the source/target code is already written against *a*
record; only the bound is Outlook's.

The SharePoint half of the layer is the outlier. It re-spells models instead of being one:
`PageInfo` (`kind`/`web_parts`/`name` are `SitePage.is_modern`, `web_part_count`,
`file_leaf_ref`), `PageLibrary`, `PageHandoff`, `SiteGroup`, `PermissionLevel`, `WebBranding`,
`WebScopeStructure`, `SiteScope`; ten report types, eight `verify_*` functions, 3 186 lines
across nine modules to do for a site what 312 lines do for an item.

Mature systems settle on the same shape, which is why this repository already has it on one
side: **one declarative document per node, a reader and a writer on either side of it, and the
comparison of two documents as the plan** — Terraform's resource state and `plan`, Kubernetes'
`kind`/`spec` + `kubectl apply`, `dbt`'s `manifest.json`. What none of them have is a second
vocabulary between the service and the file.

So: yes, use it everywhere. The rest of this file is what "everywhere" costs.

## 2. `Record`: one type, extended not replaced

### The ladder

The design is three rungs, each the same idea at a different distance from the service, and one
verb pair per rung. This is the shape the question is asking about, so it is worth stating on
its own:

| rung | what it is | reads | writes | drains |
| --- | --- | --- | --- | --- |
| `ClientObject` | attached: a service object, lazily hydrated, owns a queue | `hydrate(json)` | `to_json(profile)` | `execute_query()` |
| `Record` | detached node: one item or one scope, addressable | `extract(obj)` / `from_json` | `to_json()` / `apply(target)` | internally, own drain |
| `Document` | detached tree: a web's nodes, in order | `export(web)` / `load(path)` | `save(path)` / `import_into(web)` | per record |

Four verbs, two pairs, no synonyms: **extract/apply** one node, **export/import** one tree,
**spell/parse** the JSON, **diff** any two of the same rung. `extract` is today's `of` — it is
renamed because `of` is not a verb a reader can hear, and because the pair `extract`/`apply` is
what the chain actually says.

The important property: **each rung's verbs are eager where the rung below is lazy.**
`ClientObject` chains because its queries queue on a context; a `Record` has no context of its
own, so its verbs return values, not queued work — and inside `apply` the library's lazy queue
is used normally (a record typically ends in one or two drains). So the two kinds of chaining
compose instead of competing: a pure pipeline outside, the queue inside. Trying to make
`Record` lazy ("build the records, then `execute_query()`") is what §7 refuses, because the next
write depends on the previous answer.

This is also the split `SQLAlchemy` names outright — attached instances vs. detached ones — and
the split Pydantic draws between a model and its `.model_dump()`. Records are not a new idea;
their *addressability* (`item_type` + `identity`) and their *artefact* (`content_suffix`,
`dest_path`) are what make them a tree rather than a dict.

### The type

Move `SidecarRecord` to `office365/migration/record.py` as `Record`, product-neutral, and add
exactly what the chain needs and does not exist yet:

```python
class Record:
    # -- declared by a family (unchanged) ------------------------------------------------
    model, item_type, content_suffix, provenance, identity, label, verified, columns, options_class

    # -- answered, unchanged -------------------------------------------------------------
    extract(), from_json(), to_json(), canonical(), digest(), source_id, dest_path, label_of

    # -- added: the two ends of the chain -----------------------------------------------
    def to_item(self, size_bytes: int = 0) -> MigrationItem: ...  # the pipeline's view
    def apply(self, target: "TargetContext") -> None: ...  # writes, drains what it queues
    def diff(self, found: "Record", *, options) -> DefinitionDiff: ...  # default: the two digests
```

Four additions, each earning its place:

- **`to_item(size_bytes=0)`** — the export half, closed. Every family's `_item()` today copies
  eight fields out of a record by hand (`source_path`, `dest_path`, `item_type`, `modified`,
  `created`, `source_id`, `metadata`); that is the record re-spelled at three call sites, and a
  family that gains a fact has to edit all three. The record already answers every one of those
  questions, so the pipeline's view of it is derived from it: `ClientObject → Record →
  MigrationItem`, one call each. The only argument is what the record cannot know before the
  payload exists — an export whose bytes are rendered on read leaves it at `0` for `read()`.
- **`apply(target)`** — the half of the contract that today lives in per-family adapter classes.
  What an import does with an item *is* a fact about the item's family, and it is the one fact
  an adapter class adds on top of a record (the rest is traversal). It takes one argument: the
  run's target, not the four things writes happen to need.
- **`diff(found, *, options)`** — verification, spelled once. `options` is there because
  `canonical`/`digest` already take it (time zone, withheld fields): the comparison must be the
  one the run was configured for. The default compares digests
  (`self.digest(options) != found.digest(options)` → one `Delta(subject=source_id, wanted,
  found)`); a record whose state can name its parts overrides it (a list's structure names
  columns, a page names the body field). `verify_*` disappears; `verify` is `diff` over two
  documents read by the same code.
- **`TargetContext`** — one small type: the target web, the run's options, the id maps that a
  cross-site write needs (list ids, content-type names), and the `Report` a finding is appended
  to. It is the only thing `apply` gets, so a record cannot reach for state it was not given.

One invariant keeps this clean, and it is the whole difference between a record and the old
`resolvers.py`: **`apply` may read through the target it was given; it may never look for a
different one.** No record resolves its own list by title, creates the folders it wants, or
picks a different site. It is handed a target and states what it does to it — exactly the
relationship a `ClientObject` has with its `context`, which it also never invents.

That changes one sentence of `records.py`'s docstring. Today it says the only thing a record can
do with a service is render a document; after `apply` the honest sentence is: *a record never
finds a target — one may be given to it.* The property that matters (a record is data, not a
live handle) is unchanged; the verb is.

Two relaxations, both one line:

- `__init_subclass__` asserts `provenance` has *three* keys; it becomes "a record that names
  provenance names exactly three" — a scope (§9) has no folder and no artefact file, so it names
  none.
- A record whose state is **not** a model but a definition (`ListDefinition`) overrides three
  existing methods and adds no member: `from_json` (`cls(ListDefinition.from_json(data))`),
  `canonical` (a definition has one JSON form), `source_id` (read off the envelope rather than
  `TypeSchema.of(model).name_of`). Everything else — `to_json`, `dest_path`, `label_of` — is
  already envelope-driven and works unchanged.

`columns` obeys the same rule and is worth stating because mail had it wrong: a family
declares what it does **not** read, never a list of what it does. Calendar and contacts already
say `columns = TypeSchema.of(Event).columns`; mail hand-listed sixteen Graph properties and so
silently stopped reading `sender`, `replyTo` and `bccRecipients` — the three fields its own
docstring promised were kept — the day a column was added to the model. It is now
`TypeSchema.of(Message).columns` less the three the payload *is* (`body`, `uniqueBody`,
`internetMessageHeaders`), so the exclusion is the declaration and the selection is the model's.

There is **no** `ItemRecord`/`ScopeRecord` split and no `Definition` protocol. An item record
has a `content_suffix` and provenance; a scope record leaves them at their defaults. Which one
a family is, is visible in what it declares — the same way a family's other facts are.

## 3. What a record is for

One record = one node of an export:

| | item record | scope record |
| --- | --- | --- |
| examples | message, event, contact, page, file | settings, home page, branding, groups, role definitions, navigation, list structure, web structure |
| `model` | the model it renders | the model (or definition) it renders |
| `identity` | the key the tree pairs on (`id`, `file_leaf_ref`, `Title`) | the same, `("Url",)` for a web |
| `content_suffix` / `dest_path` | the artefact file, when the bytes *are* the item | empty: the JSON is the whole node |
| `provenance` | folder/library it came from | empty or the source URL |
| written by `apply` | one item | one web-scope write (a MERGE, an ensure, a replay) |

The **page library is a page's `provenance[0]`**, exactly as a mailbox folder is a message's —
so `PageLibrary` has no reason to exist: grouping by provenance is the tree's job, and it is
already the job the Outlook tree does (`adapters.py:71`, `_TreeRecord`).

## 4. `Document`: the intermediate format

```python
# office365/migration/document.py
@dataclass
class Document:
    """One web's records, in the order they must be applied."""
    records: list[Record] = field(default_factory=list)
    untransferable: list[str] = field(default_factory=list)   # what a capture could not carry
    VERSION: ClassVar[int] = 1

    def to_json(self) -> JsonObject        # {"version", "records": [{item_type, …}], "untransferable"}
    @classmethod
    def from_json(cls, data) -> "Document"
    def save(self, path) / @classmethod def load(cls, path)     # atomic_write_json
    @classmethod def export(cls, web, *, options) -> "Document"  # reads only
    def import_into(self, web, *, options) -> Report             # for record in self.records: record.apply(…)
    def diff(self, found: "Document") -> DefinitionDiff          # verify
```

A node is one record so the file is a **JSON-lines document**: a first line of `{"version",
"untransferable"}`, then one record per line. That is the shape `office365/migration/outlook/
adapters.py` already writes for its manifest (`manifest.jsonl`, one JSON record per line), it
streams a 500-page site without holding two copies, it appends nothing it has to rewrite, and
a `diff` between two files is a line-by-line comparison — the same reason `kubectl` prints a
list of objects rather than one blob.

Three properties make it the glue rather than a container:

1. **The order is the document's.** 0008 §5 states the apply order in prose, `plan.py` states it
   in code, `docs/migration.md` a third time. Here the export produces the list in order and the
   import consumes it in order: one statement, in data. No `STEPS` table, no dispatch — each
   record knows what it is.
2. **One file, one version.** `site.json` opens in an editor, is what a checkpoint resumes over
   (per record), and replaces the per-list sidecars `capture_structure.py` writes today.
3. **`untransferable` is part of the format.** What a capture cannot carry — classic publishing
   pages, InfoPath forms, workflows, BCS external lists — is a fact about the *source*, so it
   travels with the document and reaches the report.

`Report` (0008 §2) stays as it is and finally has one producer: every `apply` contributes
`Finding(step, subject, reason)`. The eleven counters `PageCopyReport` keeps become
`Report.count(kind, outcome)` over findings, so a caller that prints "3 copied, 1 skipped" reads
the report, not a bespoke type.

## 5. The chain

```python
document = Document.export(source_web)  # export — reads only
document.save("source.site.json")  # the intermediate format

document = Document.load("source.site.json")
report = document.import_into(target_web)  # import — writes, one record at a time

report = Document.load("…").diff(Document.export(target_web))  # verify == diff
```

Both ends are the same type, one call each, and the file in the middle is the library's own
JSON. The same three lines hold for mail (`MessageRecord`), for a page library
(`PageRecord`), and for a web's settings (`SettingsRecord`) — which is the point.

`SitePlan` keeps what belongs to a *run* (options, warnings, progress, pairs, best-effort
attribution) and loses the fourteen-step sequence: it becomes `Document.export` feeding one
document and `import_into` walking it — which is `for record in document.records:
record.apply(target)`, nothing more.

## 6. Why nothing takes a context

`ListDefinition.from_dict(data, context)` and `load_list_structure(path)` (which reaches for
`offline_sharepoint_context()`) exist because `Field(context).hydrate(doc)` needs *some*
context. That is a construction requirement of `ClientObject`, not a fact about the document:
nothing is ever sent through it. Proof — `_provision_columns` hands the captured `Field` objects
to `sp_list.fields.ensure_columns(...)`, which reads `schema_xml` and builds `CreateFieldAsXml`
on the **target**; the source objects are never re-addressed.

`Record` already answers this: `from_json(envelope)` takes no context, hydrating on the layer's
own credential-less one, *because a record is a document*. So:

- `Record.from_json(data)` and `ListDefinition.from_json(data)` — no context argument anywhere;
- the family declares its detached context once, as a class attribute
  (`context = offline_sharepoint_context` on SharePoint records, the Graph one on Outlook's),
  resolved in `office365/migration/offline.py` — the one place that answers "a model needs a
  context to exist, here is one";
- `load_list_structure(path)` loses its argument;
- where a record is *applied*, the target's live context arrives as `TargetContext`, not as a
  parameter beside it.

## 7. Where `execute_query()` fits, and where it cannot

The tempting tail is `document.import_into(target).execute_query()`. It would be a lie: a copy
interleaves reads and writes, because the next write depends on the answer to the last one (a
created page hands back an id, a replayed content type hands back its name, a written canvas is
read back to compare). A single deferred drain cannot express that, and the current code drains
deliberately at each such seam.

The honest rules:

- **`Record.apply(target)` may drain internally and must not require the caller to.**
  That is the point of the chain: the caller states the two documents.
- **`execute_query()` stays what it is** — the library's verb for "drain what I queued". A
  dependency-free record (settings, branding) still ends in one drain; a record that must read
  back drains twice. Neither is visible to the caller.
- **No method returns half-applied state to be drained later.** That would make the document
  order unstatable.

So the tail of the chain is a `Report`, which is what a caller wants from an import anyway.

## 8. Pages, worked through

`pages.py` is 753 lines — four types, 29 functions — and every type is a re-spelling:

| today | the fact, and where it is already stated |
| --- | --- |
| `PageInfo.name` | `SitePage.file_leaf_ref` |
| `PageInfo.kind` = `"modern"`/`"classic"`/`"unknown"` | `SitePage.is_modern` / `is_classic` / neither |
| `PageInfo.web_parts` | `SitePage.web_part_count` (`canvas.py`) |
| `PageLibrary` | the pages whose `provenance[0]` is that library |
| `PageHandoff` | `Document.untransferable` |
| `PageCopyReport` | `Report` + `diff` |
| `_CARRIED` | `SitePage.to_json()` — the model states what it carries |
| `_SITE_PAGE.name_of(attr)` | `TypeSchema.of(SitePage).name_of(attr)` |
| `capture_page` / `_page` | `PageRecord.extract(item)` / `.from_json(envelope)` |
| `apply_page_payload` / `_copy_page` / `_copy_wiki_page` | `PageRecord.apply` |
| `capture_home_page` / `apply_home_page` / `_target_refs` / `_home_page_notes` | `HomePageRecord` (§9) |
| `_verify` / `verify_page_copy` | `diff` over two documents |
| `_already_copied` / `_renamed` / `_batch` / `_shown` | unchanged mechanics, over `PageRecord` |

```python
# office365/sharepoint/publishing/pages/record.py
class PageRecord(Record):
    model = SitePage
    item_type = "page"  # a finding prints "page"
    identity = ("file_leaf_ref",)
    verified = ("canvas_content", "wiki", "title")  # what a copy must reproduce
    columns = (*BODY_FIELDS, "Title", "Description", ...)  # the projected read
    provenance = ("library", "library_display", "page_path")  # library == folder
    options_class = PageCopyOptions  # RENAME | SKIP | OVERWRITE

    def apply(self, target):
        ...  # modern: add_site_page → MERGE → publish
        # wiki: create_wiki_page → MERGE → file.publish
        # duplicate: rename/skip/overwrite; body identity on re-run
```

The record lists **no page fields**: `to_json()` is the model's own spelling and
`TypeSchema` supplies the column names, so a page column the model gains is exported, copied
and verified without this class being edited — `records.py`'s central claim, at last applied to
pages.

The mechanics that stay, because they are live-verified facts (today's module docstring,
unchanged): a created modern page is a draft until `publish`; a moderation-status MERGE does not
publish; an empty canvas is not written over (`<div></div>` is already there); a classic wiki
body round-trips through `create_wiki_page`; a wiki page publishes through `item.file.publish`;
the home page designation is written on the root folder, never on the web.

Estimate: 753 → ~210 (`record.py` ~150 with the copy mechanics and the duplicate policy,
`home page` ~25, the rest gone), and `publishing/pages/` gains the second file that belongs
beside the model.

## 9. Every scope is a record

| record | wraps | declares | replaces |
| --- | --- | --- | --- |
| `SettingsRecord` | `Web` | `verified = ("Title", "Description", …)`; `apply` = MERGE only what differs | `site_settings.py` (182), `WebSettingsReport`, `verify_web_settings` |
| `HomePageRecord` | `Folder` (`rootfolder`) | `verified = ("WelcomePage",)`; a path rebased through the page renames | `capture_home_page`, `apply_home_page`, `_target_refs`, `_page_name`, `_home_page_notes` |
| `BrandingRecord` | `Web` | `verified` = the five branding properties; `apply` = rebase + preset | `branding.py` (251), `WebBranding`, `WebBrandingReport` |
| `GroupRecord` | `Group` | `columns = ("members",)`; `apply` = ensure + properties + members | `SiteGroup`, `_ensure_target_group`, `_apply_group_properties`, `_apply_group_members` |
| `ListAclRecord` | `List` | `columns = ("role_assignments",)`; `apply` = break/reset inheritance, then pairs | `capture_list_security`, `apply_site_list_security`, `_apply_list_acl`, `verify_list_security` |
| `RoleDefinitionRecord` | `RoleDefinition` | `apply` = ensure by kind, then name | `PermissionLevel`, `_apply_permission_levels` |
| `NavigationRecord` | `Navigation` | `columns = ("nodes",)`; `apply` = sync nodes, rebase URLs | `capture_navigation`/`apply_navigation` bodies |
| `ListStructureRecord` | `ListDefinition` | `diff` = `definition.diff(found)` (field-level detail); `apply` = container + replay | `provision_list_structure`, `verify.py`, `StructureReport` |
| `WebStructureRecord` | `Web` | `columns = (web columns, content types)` | `WebScopeStructure`, `WebScopeProvisionReport` |
| `SiteScopeRecord` | `Web` | features + regional settings | `site_scope.py` (217), `SiteScope`, `SiteScopeDiff` |

Every one of them declares facts and overrides `apply`/`diff`; none of them holds a report
type, a diff type, or a `verify_*` twin. The eight `verify_*` functions and the ten report types
become `Document.diff` and `Report`.

## 10. What this deletes

| module | now | becomes | out |
| --- | --- | --- | --- |
| `pages.py` | 753, 4 types, 29 functions | `pages/record.py` + `HomePageRecord` | ~540 |
| `security.py` | 500 | `GroupRecord`, `RoleDefinitionRecord`, `ListAclRecord` | ~250 |
| `structure.py` | 780 | `ListStructureRecord`, `WebStructureRecord` (+ `ListDefinition`, unchanged) | ~200 |
| `site_scope.py` | 217 | `SiteScopeRecord` | ~130 |
| `branding.py` | 251 | `BrandingRecord` | ~150 |
| `site_settings.py` | 182 | `SettingsRecord` | ~120 |
| `navigation.py` | 160 | `NavigationRecord` | ~90 |
| `verify.py`, `site_verify.py` | 343 | `Document.diff` | ~310 |
| `handoff.py` | 246 | capture-side facts into `untransferable` | ~120 |
| `outlook/records.py` | 312 | `migration/record.py` (+ the Outlook families unchanged) | 0, moved |

Net ≈ −1 800 lines, ten report types → one, eight `verify_*` → none, and one contract for both
products.

## 11. Slices, gates, costs

Each slice is one commit, request-sequence-neutral, proven by the differential probe
(`/tmp/probe_site_plan.py`: 103 requests, 4 pairs, 1 warning).

1. **Hoist `Record`** to `office365/migration/record.py`, product-neutral: `provenance` may be
   empty, `apply`/`diff`/`TargetContext` added with defaults a current family can inherit
   unchanged, `of` → `extract`; the three Outlook families and their adapters keep working
   (`import` path change only), `digest`-based verification untouched.
2. **Pages** — §8. `PageInfo`/`PageLibrary`/`PageHandoff`/`PageCopyReport` and `verify_page_copy`
   deleted; `HomePageRecord` absorbs the home-page functions. Probe: page-copy request sequence
   identical.
3. **`ListDefinition.from_json(data)`** — drop the context argument (and from
   `load_list_structure`), rename `to_dict`/`from_dict` → `to_json`/`from_json` on the two nested
   members too. Small, but it is the contract every other record copies.
4. **The remaining scopes**, one commit each: settings → site-scope → security → navigation →
   branding → web-structure → list structure. Each deletes its report/diff type, its
   `verify_*`, and its module.
5. **`Document`** + `SitePlan` rewritten as `export()`/`import_into()`; `plan.py` keeps options,
   warnings, progress, best-effort attribution and pairs.6. **`handoff.py`** reduced to capture-side detection feeding `untransferable`.
7. **Docs**: `docs/migration.md`'s chain section; `design/0008` §5's order table replaced by
   "the order is the document's"; the three examples moved onto the chain.

Risks, stated plainly:

- **Item content streaming stays in the adapters.** `DataSource`/`DataTarget` (files, mail,
  list items, packages) are not touched by this design: they stream bytes for a runner that
  knows nothing about documents. What this design unifies is *declarative* state — the thing a
  `SitePlan` replays and a verifier compares. `Record.apply` is what eventually lets a content
  adapter shrink to traversal, but that is a separate decision, not this slice.
- **`Record` gains a write method**, so the base is no longer pure. It is the price of the
  chain, and it is bounded: `apply` gets exactly one argument, and everything a family needs
  beyond it must be *declared*, not reached for. The invariant in §2 is what keeps it honest.
- **A document is JSON out, models in memory.** `to_json`/`from_json` are the boundary; comparing
  and applying work on hydrated objects. That is why §6's detached context matters.
- **Migration-only facts do not enter a record** (which pages are copyable, which lists are
  BCS): they are the document's `untransferable` and the step's findings.
- **Order is load-bearing** (containers before columns, branding after assets). It moves from
  code and prose into the document, so a captured file applied by hand still lands in a
  workable order — but a hand-edited file can state a wrong one. A future `Document.validate()`
  over the record kinds' dependencies is the place to catch that.
