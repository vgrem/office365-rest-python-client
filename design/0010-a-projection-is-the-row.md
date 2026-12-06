# 0010 — A projection is the model's row, not a class beside it

Status: adopted in part. §3 is implemented (`office365/sharepoint/fields/item_schema.py`,
`FieldLookup.lookup_list_id`, `ThrottleMonitor.to_dict` deleted); so are §7 A (the assessment
layer's `...Record` → `...Row`) and §7 C (`to_dict`/`from_dict` → `to_json`/`from_json`); §5–§7's
remaining slices follow, and they are the same rule applied to the rest of `migration/`.

Contents

- [1. The question](#1-the-question)
- [2. Three tests before a type exists](#2-three-tests-before-a-type-exists)
- [3. `Column` deleted: what replaced it](#3-column-deleted-what-replaced-it)
- [4. The audit](#4-the-audit)
- [5. One verb per direction](#5-one-verb-per-direction)
- [6. Facts the models were missing](#6-facts-the-models-were-missing)
- [7. Slices](#7-slices)

## 1. The question

`Column` was `@dataclass(frozen=True)` with `name`, `kind`, `multi`, two frozen subclasses
holding one extra fact each, and a `Column.of(field)` classmethod. On the surface it looked
like the detached half of the layer — the same shape as `Record` — so the question was fair:
why is *this* one a frozen value with an `of` factory when the agreed contract says a detached
thing is a `Record` with `extract`?

The answer is that neither shape was right: **`Column` should not have existed.** Every fact
it held was already on the `Field` row it was built from:

| `Column` | the row that already says it |
| --- | --- |
| `name` | `Field.internal_name` |
| `kind` | `Field.kind` (one classification, in one place, for every caller) |
| `multi` | `Field.is_multi_valued` (the documented `AllowMultipleValues`-over-`Mult` rule) |
| `LookupColumn.target` | `FieldLookup.lookup_list`, normalized — now `FieldLookup.lookup_list_id` |
| `TaxonomyColumn.text_field` | `TaxonomyField.text_field_name` |

So the class copied three facts and cached them, and the two subclasses copied a fourth. The
copy had a cost that a copy always has: two of the five facts could disagree, one of them did
(`target` was normalized, `lookup_list` was not, so every call site had to know which one to
read), and `of_type` had to answer by *class* while `of_kind` answered by *kind*, which meant
a caller had to remember that a term column is a `FieldLookup` but not a `LookupColumn`.

## 2. Three tests before a type exists

The layer keeps inventing a class for a *view* of something it already has. The rule that
stops it, applied to every type in `migration/`:

1. **Does it add a fact its source does not have?** If no, delete it and ask the source. This
   is what removed `Column`, `Web.settings`, `site_address.py` and `List.ensure_settings`.
2. **If yes, which rung is it?** One node (a message, a page, a web's settings, a site's
   scope) → `Record` (design 0009): `extract` / `from_json` in, `to_json` / `apply` out.
   A tree of nodes → `Document`. **A computed view over one record** → a method on the
   record. **A report** → `Report`, the one producer of `Finding(step, subject, reason)`.
3. **Is the fact about a model member?** Then it belongs on the member: an `@odata` name, a
   `default=`, a `facet=`, or a typed class. Not a name string, not a side table, not a
   constant in `migration/`.

Test 3 is the one this slice is about, and it cuts both ways: `lookup_list_id` *was* missing
from the model (the base library's `FieldLookup` handed out the raw spelling), so it moved
there rather than being normalized at each call site.

## 3. `Column` deleted: what replaced it

`ItemSchema` is unchanged in what it is — the join over the field rows a list carries, keyed
by internal name — but its entries are now the rows:

```python
class ItemSchema(Mapping[str, Field]):
    @classmethod
    def of(cls, fields: Iterable[Field]) -> ItemSchema          # skips rows naming no column
    def of_kind(self, kind: ColumnKind) -> List[Field]          # the rows of one kind
    def names_of(self, kind, multi: bool | None = None) -> Set[str]
    def lookups(self) -> List[FieldLookup]                      # kind LOOKUP, class FieldLookup
    def terms(self) -> List[TaxonomyField]                      # kind TAXONOMY, class TaxonomyField
    def lookup_targets(self, multi: bool | None = None) -> Dict[str, str]
```

Three things fell out of dropping the copy:

- **`of_type` is gone.** The two questions a caller actually asked were "the lookups" and
  "the terms" — they are now named methods, and the class/kind pairing that used to be
  implied by `isinstance(column, LookupColumn)` is stated once, in `lookups()`.
- **`names_of` takes `multi: bool | None`,** the same shape as `lookup_targets`: one arity,
  or both. `_content_checksum` wanted every Person column's name regardless of arity and had
  to walk rows to get it.
- **Normalization moved to the model.** `FieldLookup.lookup_list_id` answers "the referenced
  list, spelled one way"; `ItemSchema.lookup_targets` and the two remap walks read it. The
  `LookupColumn` docstring's sentence about bare and braced spellings is now the property's.

`ItemSchema` itself passes all three tests: it is a join keyed by a name the rows do not index
themselves by (test 1), it is a computed view over rows already in hand (test 2, the third
case), and it adds no vocabulary of its own (test 3).

## 4. The audit

Every dataclass in `office365/migration/`, by what it is. `keep` means it passes the three
tests; `derive` means it is deleted and its answer comes from the model or the rung above it.

| type | verdict | where the fact belongs |
| --- | --- | --- |
| `MigrationItem`, `MigrationStats`, `MigrationOptions`, `Principal`, `PermissionEntry` | keep | the runner's vocabulary; nothing in a model answers them |
| `Checkpoint`, `SessionTask`, `MigrationSettings` | keep | run state written to disk |
| `IdentityEntry`, `ResolvedIdentity`, `IdentityMap`, `ContentTypeMap` | keep | the mapping a migration *makes*, not a fact it reads |
| `ScanDefinition`, `ScanTarget`, `AssessmentOptions`, `AssessmentIssue` | keep | the assessment's own registry and findings |
| `SiteScanRow` (9 subclasses), `MailboxFolderRow` | done | a scanner emits rows; the word `Record` is the migration node's (0009). Renamed in §7 A, together with `BaseScanner.rows`/`row_type` and `ScanReport.rows` |
| `MailFolderData`, `SiteScanSummary`, `ScanReport`, `MigrationReport`, `AssessmentReport` | **derive** | summaries of rows: the report is `Report` + `count(kind, outcome)` (§7 E) |
| `PageInfo`, `PageLibrary`, `PageHandoff`, `PageCopyReport` | **derive** | `PageRecord` (0009 §8): the library is "the pages sharing `provenance[0]`", the report is `Report` |
| `WebBranding`, `WebBrandingReport` | **derive** | `BrandingDefinition(Record)` beside `Web`, replaying `Web`'s own `@odata` names; the report is `Report` |
| `SiteGroup`, `PermissionLevel`, `ListSecurityReport` | **derive** | `GroupDefinition` / `RoleDefinitionDefinition` beside the models (0008); the report is `Report` |
| `SiteScope`, `SiteScopeDiff` | **derive** | `SiteScopeDefinition(Record)` beside `Site`, and `diff` on the record |
| `WebScopeStructure`, `WebScopeProvisionReport` | **derive** | `WebStructureDefinition(Record)`; the report is `Report` |
| `WebSettingsReport` | **derive** | `Report` |
| `Setting`, `SettingDelta`, `ColumnDelta`, `DefinitionDiff` | **derive** | a delta *is* `diff(found)`: the record compares itself |
| `SiteVerificationReport`, `StructureReport`, `FidelityReport`, `DeltaReport`, `MovedItem` | **derive** | `Report` — one producer, `count(kind, outcome)` instead of eleven counters |
| `SiteHandoff`, `WorkflowFinding`, `FormFinding` | **derive** | `Document.untransferable` (0009 §4) |
| `ContentTypeDefinition`, `ViewDefinition`, `ListDefinition` (in `sharepoint/lists/`) | keep | already the model's rows plus the link/view order no row holds (§4 test 1) |
| `package/manifest_xml.*` (17) | keep | the SPMT manifest's shape is an external contract, not a model |

The report types are the largest single block: one `Report` and one `Finding` replace ten
report classes and eight `verify_*` functions.

## 5. One verb per direction

The layer spells build-from-something five ways (`of`, `extract`, `capture`, `from_source`,
`from_dict`) and write-as-something three (`to_json`, `to_dict`, `snapshot`). The rule, which
design 0009 already states for the record, applied to every type:

| direction | verb | signature | today's synonyms |
| --- | --- | --- | --- |
| live object → detached node | **`extract`** | classmethod on the node | `Column.of`, `capture_page`, `capture_site_pages`, `capture_home_page`, `capture_site_scope`, `capture_permission_levels`, `capture_site_groups`, `capture_list_security`, `capture_navigation`, `WebBranding.capture`, `from_source` |
| detached node → live object | **`apply`** | instance method | `apply_web_settings`, `apply_web_branding`, `apply_site_security`, `apply_navigation`, `apply_page_payload`, `apply_home_page` |
| one node → JSON object | **`to_json`** | instance method | `to_dict` (10 in `migration/`, 3 in `lists/definition.py`) |
| JSON object → one node | **`from_json`** | classmethod | `from_dict` (4) |
| tree → directory and back | **`export`** / **`import_into`** | `Document` | — |
| compare two of the same rung | **`diff`** | instance/class method | `compare_site_scope`, `compare_web_scope_structure`, `compare_list_structures`, `SiteScopeDiff`, `DefinitionDiff` |
| values already in hand → a view | **`of`** | classmethod | — (`TypeSchema.of`, `ItemSchema.of`; no I/O, adds no fact) |
| a record → the runner's item | **`to_item`** | instance method | — |

`to_json`/`from_json` rather than 0009's prose "spell/parse" because `to_json` is already the
library's word for exactly this: `ClientObject.to_json()` answers the JSON object that stands
for an object, and a record's envelope is the same shape. A second word for it would be the
kind of synonym this document exists to delete. `snapshot` survives in `ThrottleMonitor` and
`ProgressReporter` because it is a different fact — counters *at an instant*, with rate and
ETA computed — and its unused `to_dict` alias is deleted.

## 6. Facts the models were missing

Found by the audit, in the order they unblock something:

1. **`FieldLookup.lookup_list_id`** — added. The list a lookup points at, in canonical
   spelling; `LookupList` arrives bare or braced.
2. **`ItemSchema` over rows** — added. `Field` already answers name, kind and arity.
3. **`Field.is_multi_valued` / `Field.kind`** — already there; `CAPTURE_COLUMNS`' one raw
   name (`AllowMultipleValues`) stays, because `SP.Field` does not declare it and a test
   (`test_a_capture_asks_for_declared_columns_only`) states that exception on purpose.
4. **`Web`'s branding names** — pending. `WebBranding` holds `site_logo_url`, `master_url`, …
   and re-spells each as `"SiteLogoUrl"`, `"MasterUrl"`, … in module constants. The names are
   `Web`'s (`TypeSchema.of(Web).name_of("site_logo_url")`), and the capture should ask them,
   exactly as `site_settings.py` derives its names from `TypeSchema.defaults`.
5. **Page columns** — pending (0009 §8). `pages.py` spells `"Web"`, `"SPList"`,
   `"WelcomePage"`, `BODY_FIELDS`, `_DETECT_FIELDS` by hand; the page model's `@odata` names
   are the same facts.
6. **Content-type link order** — already modelled: `ContentTypeDefinition` carries the links
   in order because no `ContentType` row does.

## 7. Slices

Each slice is one commit, and each one's gate is the same: ruff, ruff format, pyright 0,
`pytest tests/unit tests/tooling`, both generator `--dry-run --fail-on-write` runs planning
no change, and — where requests can change — a scripted-transport differential probe.

- **A. `...Record` → `...Row`** in the assessment layer — **done**. `SiteScanRow` and its
  five subclasses, `LargeSitesRow`, `LockedSitesRow`, `UnsupportedSiteTemplatesRow`,
  `MailboxFolderRow`, and the scaffolding that named them: `BaseScanner.row_type`/`.rows`,
  `ScanReport.rows`, `RowT`. A scan emits printed rows; a `Record` is a document node.
- **B. Pages** (0009 §8): `PageRecord` + `HomePageRecord`; delete `PageInfo`, `PageLibrary`,
  `PageHandoff`, `PageCopyReport`, `verify_page_copy`; emit a `Report`.
- **C. `to_dict`/`from_dict` → `to_json`/`from_json`** — **done**, with one deviation. Every
  serializer in `migration/` (`runtime/verification`, `map`, `delta`, `site_scope` × 2,
  `security`, `structure` × 2, `site_verify`, `verify`, `fidelity`) and the six on
  `lists/definition.py`'s three definitions — and `item_to_dict`/`item_from_dict`, which became
  `MigrationItem.to_json`/`.from_json` rather than two module functions that take an item — now
  answers to the direction it reads or writes.

  `ListDefinition.from_json(data, context)` keeps the context: a model object on this library's
  terms cannot be built without one (`ClientObject.__init__` requires it), and the only context
  a file-read definition would want is one that *is no site* — a library fact
  `migration/offline.py` currently owns, and one to name before the parameter can go.

  Both `ScanReport.to_json()`/`to_csv()` are gone: a report's form is `to_records()`, and the
  sinks that turn records into files already exist (`write_records`, `write_json`,
  `write_dataset`). `MigrationTask.to_json()` answers the SPMT task object; the file writer
  indents.
- **D. One scope per commit** (0008 §5 order): settings → site scope → security → navigation
  → branding → web structure → list structure. Each one deletes its report/diff type and its
  `verify_*`, and each one is the same `extract` / `apply` / `diff` triple on a `Record`.
- **E.** `Report` (0009 §4) replacing the ten report classes; `FidelityReport`, `DeltaReport`,
  `SiteVerificationReport`, `StructureReport` fold in.
- **F.** `Document` + `SitePlan` as `export()` / `import_into()` (0009 §5), then `handoff.py`
  → `Document.untransferable`.
