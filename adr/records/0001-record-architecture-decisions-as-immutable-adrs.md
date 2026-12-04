# 0001. Record architecture decisions as immutable ADRs

- Recorded: 2026-12-04
- Retrospective: no
- Original decision date: 2026-12-04
- Supersedes: None

## Status

Accepted

## Context

RHACS Manager is written and maintained mostly by coding agents. Its architectural rules are spread across `CLAUDE.md`, `docs/architecture.md`, and code comments. These sources describe current behavior and are edited freely, so they do not preserve which choices were deliberate, what they traded off, or when they changed. Current documentation can also drift from the code; for example, at recording `docs/architecture.md` states that the sec team follows the CVSS/EPSS thresholds, while `resolve_view_thresholds` gives the sec team no threshold floor.

Alternatives assessed at recording:

- Keep only `CLAUDE.md` and `docs/`: mutable, mixes rules with rationale, and loses history.
- Mutable ADRs whose status is edited in place: simpler to read, but an edited record no longer proves what was decided at the time.
- CI enforcement of immutability: stronger, but adds pipeline work and was not chosen now. The rules are documented and enforced by review.
- Publishing ADRs in the MkDocs site: MkDocs builds only `docs_dir`, which defaults to `docs`, and the ADRs live in `adr/`. Moving them would couple the archive to the user documentation.

## Decision

Architecture decisions are recorded as Architecture Decision Records in `adr/`:

- Records live in `adr/records/` as `NNNN-short-english-title.md`, written in English from `adr/template.md`. Numbers start at `0001`, a new record takes the highest existing number plus one, and numbers are never reused. The highest number is rechecked against the current target branch right before committing.
- Important architectural decisions need an ADR: system boundaries, persistence, the security or authorization model, the operations model, and hard-to-reverse technology choices. Routine small implementation changes do not.
- Every record carries its recorded date, whether it is retrospective, its original decision date (`unknown` when not reliably established), the records it supersedes, and a References section.
- The Status section of every record says `Accepted`. It is the status at recording and never changes.
- From its first commit on any branch, a record is immutable: it is never edited, renamed, or deleted, including status changes and typo fixes. Corrections and changes are new ADRs. Uncommitted drafts may be corrected.
- A replacement ADR fully supersedes its predecessors. It links them, explains the change, and restates any part of the old decision that still applies. Retiring a decision without replacement also needs a new ADR that explains the discontinuation.
- `adr/overview.md` is the mutable current index and process description. It lists every record with its recorded date, current status (`Accepted` or `Superseded`), and the superseding ADR. A new record and its index entry are added in the same change. Superseded entries stay in the index.
- Retrospective records describe the decision as observable at recording, with repository references as evidence. They do not invent historic reasons, deliberations, or dates.
- Decisions state rules; operational tunables stay in the code.
- `CLAUDE.md`, `docs/`, and the code describe current behavior. A conflict with an accepted ADR is investigated, not silently resolved in favor of the implementation. An architectural change needs a new ADR and consistent current documentation in the same change.

## Consequences

- The record set is an append-only history that shows what was decided and when.
- Even a typo fix costs a new ADR once a record is committed, so records should be reviewed carefully before the first commit.
- Readers must check `adr/overview.md` for the current status; a record alone always says `Accepted`.
- Full replacement keeps the model simple: one in-force ADR per decision, at the cost of restating retained parts.
- Nothing enforces the rules automatically; agents and reviewers must follow them.
- ADRs are not part of the docs site and `just docs-build` does not check them.

## References

- [adr/overview.md](../overview.md)
- [adr/template.md](../template.md)
- [CLAUDE.md](../../CLAUDE.md)
- [docs/architecture.md](../../docs/architecture.md)
- [mkdocs.yml](../../mkdocs.yml)
- [backend/app/services/cve_filter_service.py](../../backend/app/services/cve_filter_service.py)
