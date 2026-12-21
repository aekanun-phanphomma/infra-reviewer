# Status

Last updated: 2026-12-21

## Done
| Date | Commit | What |
|---|---|---|
| 2026-12-20 | 6d38745 | Linters first, then AI review, as a merge gate (CLI + Action) |
| 2026-12-20 | b0fca66 | Each Python linter installed in its own environment |
| 2026-12-20 | e54245d | MIT License |
| 2026-12-20 | d8c8060 | Token budget per run, usage and cost summary |
| 2026-12-20 | 4e198ad | Flow diagram in README |
| 2026-12-20 | 7f63884 | Result posted as one PR comment, updated on every push |
| 2026-12-21 | — | Added `CLAUDE.md` and this file for faster session starts |

State on 2026-12-21: `pytest` → 62 passed, 14 skipped (linters not installed locally).

## Next (ideas, not yet agreed)
- [ ] Run the full suite with linters installed (`install-tools.sh`, `REQUIRE_TOOLS=1`)
- [ ] First release: tag `v0.1.0`, README examples pin a tag/SHA instead of `@main`
- [ ] New file kinds: Bicep, CloudFormation, Kustomize

## Open questions / notes
- Claude GitHub App is not installed on this repo, so cloud sessions cannot push yet.
