# Route rehearsal record

## Scope

The rehearsal is a synthetic replay over fixture state: it switches a Constant Learning route to a new revision, rolls it back, diffs rendered revisions, checks the Terraform backend identity and stops on unexpected plan changes. It reads and writes nothing live and never runs `terraform plan`, `apply` or `init`. The approval and blocking that ARCH-11 requires for a real production rollback are enforced by constant-learning-poc, not here.

## Rehearsed steps

1. Render revisions 1 and 2 of the target and diff them (sorted by path, list indexes as `[i]`).
2. Switch from revision 1 to revision 2 with scope proven, a clean plan and an intact backend: applied, one journal entry.
3. Repeat the same switch: idempotent by opKey, journal unchanged.
4. Roll back: the state equals the pre-switch state exactly, including image digest and revision; the input journal is not mutated.
5. Replay the switch after the rollback: it is a new journal step.
6. Block the switch when the scope is unproven, when the plan holds a replacement, delete or unlisted change, or when the backend identity differs.
7. Compare the in-place and dedicated-namespace renderings to list the namespace change.

## Risks

- The in-place Role cannot limit pod list to one app, so `delivery_render.scope_provable` is false and the shared namespace keeps a residual namespace-wide read, including the read of the shared secret `cloudflare-origin`.
- Plan fixtures are hand-written in the `terraform show -json` shape. The guard is not yet checked against a real plan output.
- The journal and route state are synthetic. Real reconciliation by stable identity belongs to constant-learning-poc.

## Dedicated namespace prerequisite

When the baseline scope cannot be proven (the T2 in-place Role cannot grant pod access without namespace-wide `list`, so `delivery_render.scope_provable` is false; the residual read of `cloudflare-origin` is also listed under Risks), moving Constant Learning to namespace `constant-learning-production` is a prerequisite for the first live release (ARCH-13). The switch returns the `dedicated-namespace` prerequisite in that case. No live move is performed by this card.

## Independent review

Reviewer role: `sdd:reviewer`, fresh context, read-only.
Model: `sonnet` (Claude Code).
Date: 2026-12-16.
Verdict: APPROVE, no blocking or major findings. The reviewer's test-strength gaps (`allowed` passthrough in `switch`, input journal mutation, `ValueError` cases, per-revision idempotency, repeated `opKey` rollbacks, nested diff paths, multi-line comments in `check_backend`) were closed by commit `142dadb`. One residual note: journal entries keep references to the caller's state rather than copies, which the contract does not forbid.
