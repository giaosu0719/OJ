# Plans and fix rounds

Documents are grouped by component. `PLAN_vN.md` is a design version; `FIX_vN.md` is a review/fix round. The two
number sequences are independent. `VALIDATION_vN.md` records verification results for **FIX_vN**;
`VALIDATION_PLAN_vN.md` for **PLAN_vN**.

## Remote judge

| Document | Content / status |
|---|---|
| [PLAN_v1](remote-judge/PLAN_v1.md) | Remote-judge problems (Codeforces, AtCoder, VNOJ) via linked handles: click-time submissions, DB-driven polling, per-site congestion control; spec agreed, implemented on branch `remote-judge` |
| [VALIDATION_PLAN_v1](remote-judge/VALIDATION_PLAN_v1.md) | Report for PLAN_v1: tests, review fixes, manual checks, hardening; the `test_bleach` failure came from an unpinned markdown2 |
| [DEPLOY_v1](remote-judge/DEPLOY_v1.md) | Deployment checklist, settings (pause switch, per-site proxy), operations and rollback |

## Problem pipeline

| Document | Content / status |
|---|---|
| [PLAN_v1](problem-pipeline/PLAN_v1.md) | REST API for setters: problem bundle import into an organization, verification submit, organization contests; implemented on branch `problem-pipeline` |
| [PLAN_v2](problem-pipeline/PLAN_v2.md) | Bundle format 2 (remote problems, custom checkers, interactive), adding organization members, default values when creating problems, organization create/edit crash and other fixes; implemented on branch `problem-pipeline-v2` |
| [VALIDATION_PLAN_v2](problem-pipeline/VALIDATION_PLAN_v2.md) | Report for PLAN_v2: tests, local checker/interactor runs, real-judge run of the fixture bundles (found and fixed the interactive `checker_args` bug) |
| [DEPLOY_v2](problem-pipeline/DEPLOY_v2.md) | Deployment checklist: no migration, new optional settings, logging server errors |
