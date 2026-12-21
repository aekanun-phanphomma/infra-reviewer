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
| 2026-12-21 | 8c024a0 | `CLAUDE.md` and this file for faster session starts |
| 2026-12-21 | d771771 | Product design: `docs/DESIGN.md` |
| 2026-12-21 | 467f811, de1b2a7 | Phase 1–2: fingerprints, `critical`, suppressions, SARIF/JSON, gitleaks, plan analysis, environments |
| 2026-12-21 | fc676c9 | Phase 3: AI sees changed lines + related files only |
| 2026-12-21 | 9a72361, 37c4490 | Phase 4: Rego policy pack (conftest), Pluto deprecations, Helm render |
| 2026-12-21 | 77e7f14 | QA fixes: unique fingerprints, env allowlist for linters, no repo-side bypasses, gate only tightens |
| 2026-12-21 | cd814fb | AI reviewers (security, reliability, cost, standards) + orchestrator merge + verifier; knowledge folder; richer context; prompts rewritten |

State on 2026-12-21, branch `claude/quality-gate-phase-1-2` (not merged yet):
`pytest` → 164 passed, 23 skipped without linters; 176 passed, 13 skipped with conftest, pluto, helm.
gitleaks and checkov were not run for real here (network); CI installs them.

## Next (agreed: GitHub first, other platforms last; see docs/DESIGN.md §9)
- [ ] Open the PR for phases 1–4, get CI green (real gitleaks, checkov, conftest, pluto)
- [ ] Phase 5 rest: golden eval set (P7) to measure the new prompts and reviewers; model per kind (optional)
- [ ] Real-model trial of the reviewers: token cost (~3–4× one pass) and false-positive rate
- [ ] Phase 6: inline review comments, SARIF upload switch, drift report, Infracost, suggestion blocks
- [ ] Housekeeping: tag a release, README examples pinned to it

## Open questions / notes
- Prompts and reviewers are only tested with fake models; no real-model run yet.
- QA follow-ups not done: bare URLs in reports are still auto-linked by GitHub; unused suppressions
  are not reported; gitleaks runs once per file (slow on huge repos); `stateful_types` regex has no time limit.
- Team Rego can call `http.send` (no conftest capabilities file yet). Linters have no secrets in their env.
- Pluto is built with `go install` in CI (pinned version, Go checksum database), slower than an image.
