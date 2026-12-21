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
| 2026-12-21 | 8c024a0 | Added `CLAUDE.md` and this file for faster session starts |
| 2026-12-21 | — | Product design proposal: `docs/DESIGN.md` |

State on 2026-12-21: `pytest` → 62 passed, 14 skipped (linters not installed locally).

## Next (from docs/DESIGN.md §9, not yet agreed)
- [ ] Phase 1: finding fingerprint, `critical` severity, suppressions with expiry, SARIF + JSON output, Gitleaks
- [ ] Phase 2: Terraform plan analysis (destroy / replace / counts) + environment map
- [ ] Phase 3: diff-aware AI context + related files
- [ ] Housekeeping: run full suite with linters (`REQUIRE_TOOLS=1`), tag `v0.1.0`

## Open questions / notes
- Claude GitHub App is not installed on this repo, so cloud sessions cannot push yet.
