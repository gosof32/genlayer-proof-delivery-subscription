# Changelog

All notable changes to this project will be documented in this file.

## Unreleased

## v0.1.0 — 2026-12-07

Initial build (local only — not deployed, not submitted anywhere).

- `contracts/proof_delivery_subscription.py`: `ProofOfDeliverySubscription` — a
  subscriber locks GEN in escrow and pays a provider per period only when validators
  agree delivery happened in that period, verified against a public source (`atom`
  feed or `text` page). `create_subscription` (payable), `check` (consensus read,
  once per period, 1/hour), `resume` (subscriber, `PAUSED` only), `cancel`
  (subscriber, refunds the remaining balance), views `get_subscription`,
  `get_period`, `list_subscriptions`, `subscriptions_of_subscriber`,
  `subscriptions_of_provider`, `get_period_history`, `check_source_url`,
  `get_stats`, `get_config`.
- Consensus: leader reads the source; validators must agree on strict equality of
  `(status, source_kind, period, body_sha256, evidence)` — the in-window timestamp
  for atom, the quote for text; text readings additionally require the leader's
  quote verbatim on the validator's own page and referencing the period (an in-window
  date, or the deliverable description's canonical key token). `UNREADABLE` never
  pays and never pauses. NO tolerance anywhere in agreement (Terms Watch lesson).
- `tests/direct/`: direct-mode suite (create validation, atom/text checks incl.
  boundary timestamps and all unreadable reasons, consensus unit tests incl.
  canonical-formatting agreement, cancel/resume, views). Fixtures: synthetic Atom
  feeds with controlled timestamps, synthetic text pages, plus a verbatim real
  GitHub Atom feed (`github_gosof32_atom.xml`, fetched 2026-11-30).
- `scripts/deploy-seed-studionet.mjs`: deploy + seed a demo subscription on
  Studionet (dry-run plan mode, throwaway-key funding, state in
  `deployments/studionet.json`).

Verification done in this environment (2026-12-07):

- `python3 -m py_compile contracts/proof_delivery_subscription.py` — passed.
- `node --check scripts/deploy-seed-studionet.mjs` — passed.
- `pytest -q` (venv, genlayer-test 0.29.2 + pytest 9.2.0) — **78 passed, 0 failed**.
  Two bugs were found and fixed by the suite itself: `_apply` never set
  `last_status`, and the test helper's `provider or <default>` swallowed the `""`
  provider case (the contract's own empty-provider guard was then added too).
- `DRY_RUN=1 node scripts/deploy-seed-studionet.mjs` — passed (plan printed).

Deploy attempt (2026-12-07, once, from this VM — NOT retried):

- `npm install` worked (genlayer-js 1.1.8, 220 packages).
- The script reached Studionet: `sim_fundAccount` funded the throwaway account
  `0xfE65Bcc437Ea1ecE9270867256574e17c4c0EFA3` with 10^13 wei (recorded in
  `deployments/studionet.json`; the throwaway key lives in git-ignored
  `artifacts/keys.json`).
- The deploy transaction reverted on-chain: receipt status `0x0`,
  `revertReason: "FeesDistributionMissing"`, tx
  `0x34bcb662b32dd8af511fb263c89d15adff3a50062a723c4da5bb52a8e2d5fc47`
  (gasUsed 0, no funds spent — the faucet balance is untouched). This is a
  protocol/fee issue in the scripted deploy path, not a contract bug: the
  transaction never reached contract code, and the contract passes all 78
  direct-mode tests. Deploy from GenLayer Studio instead: upload
  `contracts/proof_delivery_subscription.py` (no constructor args) and call
  `create_subscription` from the contract page.
