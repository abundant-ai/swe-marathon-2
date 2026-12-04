# Our customers' projects

## P1. Projects

- A small project has 1 to 8 modules and at most 1,200 lines; a full-size project has 3 to 8
  modules, one of them 300 to 1,500 lines. Modules sit at the project root or in packages with an
  `__init__.py`, and import each other by relative (`from .tables import Ledger`) or absolute
  (`from harbour.tables import Ledger`) imports from the project root.
- Every file is ASCII, indented with spaces, with Unix line endings, and is valid Python 3.13.
- There are no configuration files, no `# ty: ignore` or `# type: ignore` comments, no
  `reveal_type`, no `ty_extensions` and no `TYPE_CHECKING` blocks.
- Nothing third-party is imported. The standard-library modules our projects import are listed
  in P4.

## P2. Configuration

CI runs `ty check` from the project's folder with this file passed as `--config-file`, an empty
Python environment (no `site-packages` content, so only the project and the standard-library
stubs resolve), no other configuration file and no `TY_` environment variables:

```toml
[environment]
python-version = "3.13"
python-platform = "linux"
root = ["."]
python = "<an empty environment>"

[rules]
dynamic-function-decorator-return = "error"
missing-type-argument = "error"
possibly-unresolved-reference = "warn"
unsound-return = "error"
```

Every other rule has its default level from `docs/reference/rules.md`, and every `[analysis]`
setting keeps its default (`return-type-inference = "never"`, `strict-equality-semantics =
false`, `strict-generic-narrowing = false`). The four rules above are the docs' recommended
configuration (`docs/coming-from-mypy-or-pyright.md`).

## P3. Rules

The table lists every rule our projects can produce, with its level under P2 and where its
primary location starts. A rule with several rows starts at different places in different
situations; each row names visible examples (folders of `/app/examples/`) that show it. "The
name itself", "the literal" and other node kinds mean the whole node, starting at its first
character; a slot ("the positional argument expression", "the returned expression") means the
whole expression in that slot, whatever kind of expression it is. Any rule not in this table
never occurs in our projects.

| Rule | Level | Where the location starts | Examples that show it |
|---|---|---|---|
| `dynamic-function-decorator-return` | error | the decorator, starting at its `@` | `vc-005-library-loans`, `vc-022-freelance-timesheet`, `vc-029-vinyl-shop` |
| `incompatible-attribute-override` | error | the name itself | `docs-reference-rules-039` |
| `incompatible-method-override` | error | the function's name after `def` | `va-004-parcel-tracker`, `va-022-gym-classes`, `va-038-lost-property` |
| `inconsistent-overload-implementation` | error | the function's name after `def` | `docs-reference-rules-045`, `docs-reference-rules-046`, `docs-reference-rules-047` |
| `index-out-of-bounds` | error | the expression being subscripted (before `[`) | `va-011-podcast-queue`, `vb-008-school-timetable`, `vb-052-solar-monitor` |
| `invalid-argument-type` | error | the whole call expression, which starts at the called expression | `va-019-vet-appointments`, `va-025-warehouse-picking`, `vb-030-choir-attendance` |
|  |  | the literal | `va-001-utility-billing`, `va-010-invoice-ledger`, `va-015-chess-ladder` |
|  |  | the name itself | `va-007-bike-dock`, `va-027-fleet-mileage`, `va-029-kitchen-tickets` |
|  |  | the keyword argument `name=value`, which starts at the keyword's name | `va-002-clinic-rota`, `va-011-podcast-queue`, `va-023-wedding-seating` |
|  |  | the positional argument expression | `va-001-utility-billing`, `va-007-bike-dock`, `va-010-invoice-ledger` |
| `invalid-assignment` | error | the whole assignment statement | `va-004-parcel-tracker`, `va-007-bike-dock`, `va-043-market-stalls` |
|  |  | the assignment target (left of `=`) | `va-004-parcel-tracker`, `va-006-greenhouse-sensors`, `va-007-bike-dock` |
|  |  | the assigned value (right of `=`) | `va-048-food-bank`, `va-052-helpdesk-triage`, `vb-004-parcel-tracker` |
| `invalid-attribute-access` | error | the assignment target (left of `=`) | `va-013-museum-tickets`, `va-020-allotment-plots`, `va-043-market-stalls` |
| `invalid-await` | error | the awaited expression (after `await`) | `vb-004-parcel-tracker`, `vb-023-meeting-rooms`, `vb-060-litter-pick` |
| `invalid-context-manager` | error | the context expression of the `with` item | `va-013-museum-tickets`, `vb-013-museum-tickets`, `vb-023-meeting-rooms` |
| `invalid-dataclass-field-order` | error | the assignment target (left of `=`) | `va-002-clinic-rota`, `vc-011-carpool-planner`, `vc-017-hotel-housekeeping` |
| `invalid-explicit-return` | error | the whole `return` statement | `vc-008-staff-rota`, `vc-022-freelance-timesheet`, `docs-reference-rules-076` |
|  |  | the returned expression (after `return`) | `va-001-utility-billing`, `va-017-train-delays`, `va-020-allotment-plots` |
| `invalid-implicit-return` | error | the annotation expression | `va-015-chess-ladder`, `va-046-parking-permits`, `va-050-school-lunches` |
| `invalid-parameter-default` | error | the parameter, which starts at its name | `vc-002-greenhouse-log`, `vc-011-carpool-planner`, `vc-019-aquarium-feeder` |
| `invalid-type-arguments` | error | the whole subscript expression, which starts at the subscripted value | `vc-011-carpool-planner`, `vc-047-parking-garage`, `docs-reference-rules-115` |
| `invalid-typed-dict-key` | error | the subscript's index expression | `va-017-train-delays`, `va-048-food-bank`, `vb-016-bakery-orders` |
| `invalid-yield` | error | the yielded expression | `va-006-greenhouse-sensors`, `va-029-kitchen-tickets`, `vb-014-plant-watering` |
| `isinstance-against-protocol` | error | the whole call expression, which starts at the called expression | `docs-reference-rules-128` |
| `lost-keyword-for-regular-parameter` | error | the function's name after `def` | `vc-005-library-loans`, `vc-022-freelance-timesheet`, `vc-035-coffee-roastery` |
| `missing-argument` | error | the whole call expression, which starts at the called expression | `va-052-helpdesk-triage`, `vb-005-library-loans`, `vb-020-allotment-waitlist` |
|  |  | the positional argument expression | `vb-020-allotment-waitlist`, `vb-034-harbour-moorings`, `vb-036-parking-permits` |
| `missing-attribute` | error | the whole attribute expression, which starts at the object before the dot | `va-002-clinic-rota`, `va-008-school-timetable`, `va-022-gym-classes` |
|  |  | the positional argument expression | `va-008-school-timetable`, `va-040-choir-attendance`, `va-043-market-stalls` |
| `missing-module-member` | error | the imported name in the `import` statement | `va-015-chess-ladder`, `vb-013-museum-tickets`, `vb-051-lost-property` |
| `missing-type-argument` | error | the name itself | `va-008-school-timetable`, `vb-008-school-timetable`, `vb-037-language-exchange` |
|  |  | the annotation expression | `va-008-school-timetable`, `vb-037-language-exchange`, `vb-054-scout-camp-kit` |
| `missing-typed-dict-key` | error | the dict display | `va-010-invoice-ledger`, `va-036-beehive-inspections`, `vb-054-scout-camp-kit` |
|  |  | the called expression (before its parentheses) | `vc-005-library-loans`, `vc-026-beekeeping-hives`, `vc-040-wedding-guests` |
| `missing-union-attribute` | error | the called expression (before its parentheses) | `va-008-school-timetable`, `va-010-invoice-ledger`, `va-016-bakery-orders` |
| `no-matching-overload` | error | the whole call expression, which starts at the called expression | `va-028-conference-cfp`, `vb-014-plant-watering`, `docs-reference-rules-151` |
| `not-callable` | error | the whole call expression, which starts at the called expression | `vb-014-plant-watering`, `vb-040-donor-sessions`, `vb-060-litter-pick` |
| `not-iterable` | error | the iterable of the `for` loop or comprehension | `vb-014-plant-watering`, `vb-040-donor-sessions`, `vb-060-litter-pick` |
| `override-of-final-method` | error | the function's name after `def` | `va-013-museum-tickets`, `va-058-vending-restock`, `vb-007-bike-docks` |
| `parameter-already-assigned` | error | the keyword argument `name=value`, which starts at the keyword's name | `vb-013-museum-tickets`, `vc-001-bakery-orders`, `vc-008-staff-rota` |
| `positional-only-parameter-as-kwarg` | error | the keyword argument `name=value`, which starts at the keyword's name | `va-007-bike-dock`, `vb-013-museum-tickets`, `vb-046-boardgame-cafe` |
| `possibly-unresolved-reference` | warn | the name itself | `va-008-school-timetable`, `vb-004-parcel-tracker`, `vb-042-print-shop` |
|  |  | the positional argument expression | `va-008-school-timetable`, `vb-042-print-shop`, `vc-026-beekeeping-hives` |
|  |  | the returned expression (after `return`) | `vb-057-film-festival`, `vc-001-bakery-orders`, `vc-035-coffee-roastery` |
|  |  | the expression being subscripted (before `[`) | `vb-004-parcel-tracker`, `vc-047-parking-garage`, `vc-050-observatory-log` |
| `redundant-condition` | warn | the condition expression | `docs-reference-rules-178`, `docs-reference-rules-179`, `docs-reference-rules-180` |
| `too-many-positional-arguments` | error | the positional argument expression | `va-017-train-delays`, `vb-013-museum-tickets`, `vb-046-boardgame-cafe` |
| `type-assertion-failure` | error | the whole call expression, which starts at the called expression | `vc-005-library-loans`, `vc-019-aquarium-feeder`, `vc-025-exam-seating` |
| `unknown-argument` | error | the keyword argument `name=value`, which starts at the keyword's name | `va-002-clinic-rota`, `va-031-wine-cellar`, `vb-005-library-loans` |
| `unknown-typed-dict-constructor-key` | error | the literal | `va-001-utility-billing`, `va-010-invoice-ledger`, `vb-004-parcel-tracker` |
|  |  | the keyword argument `name=value`, which starts at the keyword's name | `vc-005-library-loans`, `vc-026-beekeeping-hives`, `docs-reference-rules-232` |
| `unresolved-reference` | error | the name itself | `va-044-dog-walking`, `docs-features-type-system-000`, `docs-features-type-system-002` |
|  |  | the annotation expression | `docs-reference-rules-190`, `docs-reference-rules-199`, `docs-reference-rules-200` |
|  |  | the positional argument expression | `docs-features-type-system-002`, `docs-reference-rules-237`, `docs-reference-typing-faq-012` |
|  |  | the called expression (before its parentheses) | `docs-features-type-system-000`, `docs-reference-rules-064`, `docs-reference-rules-202` |
|  |  | the expression being subscripted (before `[`) | `va-044-dog-walking`, `docs-reference-rules-023`, `docs-reference-rules-217` |
| `unsound-return` | error | the returned expression (after `return`) | `va-011-podcast-queue`, `va-019-vet-appointments`, `va-027-fleet-mileage` |
| `unsupported-operator` | error | the whole binary operation, which starts at its left operand | `va-016-bakery-orders`, `va-019-vet-appointments`, `va-027-fleet-mileage` |
|  |  | the whole comparison, which starts at its left operand | `va-025-warehouse-picking`, `va-036-beehive-inspections` |
|  |  | the whole augmented assignment statement | `va-034-print-shop`, `vb-045-community-fridge`, `vc-002-greenhouse-log` |
|  |  | the positional argument expression | `va-016-bakery-orders`, `va-025-warehouse-picking`, `va-027-fleet-mileage` |

## P4. Standard-library modules

Our projects import only these modules (and the builtins):
`abc`, `asyncio`, `collections.abc`, `dataclasses`, `enum`, `json`, `sys`, `typing`

## P5. Output and comparison

For each project, CI compares the multiset of (path, line, column, rule) that the checker prints
with the multiset ty 1.0.0 printed. Paths are POSIX paths relative to the project folder; lines
and columns count from 1; columns count characters. Severity and message are not compared, and
neither is order. The exit status is 1 when anything was printed and 0 when nothing was.
