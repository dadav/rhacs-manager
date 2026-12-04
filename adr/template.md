# Decision record template

Copy the block below into `adr/records/NNNN-short-english-title.md`, where `NNNN` is the highest existing number plus one (zero-padded to four digits). Recheck the highest number on the current target branch right before committing. Read [overview.md](overview.md) for the full process.

Guidance for each part:

- **Title**: `# NNNN. Short imperative title`, same number as the file name.
- **Recorded**: the date the record is written (`YYYY-MM-DD`).
- **Retrospective**: `yes` when the record documents a decision that was already in effect before it was written, otherwise `no`.
- **Original decision date**: the date the decision was made. For a new decision this equals the recorded date. For a retrospective record use a date only when it is reliably established; otherwise write `unknown`.
- **Supersedes**: `None`, or links to every ADR this record replaces. A replacement fully supersedes its predecessors, so restate any part of the old decision that still applies.
- **Status**: always `Accepted`. This is the immutable status at the time of recording. The current lifecycle status (`Accepted` or `Superseded`) lives only in [overview.md](overview.md).
- **Context**: the forces and constraints behind the decision. Describe alternatives and drawbacks as assessed at recording. A retrospective record must not invent historic reasons or deliberations.
- **Decision**: the normative decision. Keep operational tunables (intervals, timeouts, replica counts beyond what the decision requires) out of it; they belong to the code.
- **Consequences**: what becomes easier or harder, including accepted drawbacks.
- **References**: repository paths or external sources that served as evidence at recording. Prefer file links without line numbers.

```markdown
# NNNN. Short imperative title

- Recorded: YYYY-MM-DD
- Retrospective: yes | no
- Original decision date: YYYY-MM-DD | unknown
- Supersedes: None | [NNNN. Title](NNNN-title.md)

## Status

Accepted

## Context

What forces, constraints, and problems motivate this decision? Which alternatives were assessed at recording, and why were they not chosen?

## Decision

What is decided? State the rule, not the tunables.

## Consequences

What becomes easier or more difficult because of this decision?

## References

- [path/to/evidence](../../path/to/evidence)
```
