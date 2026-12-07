# Proof-of-Delivery Subscription — a GenLayer Intelligent Contract

A subscriber locks GEN in escrow and pays a provider per period **only when GenLayer
validators agree the provider delivered that period**. A subscription names a provider,
an amount per period, a period length in days, and a public delivery source (an Atom
feed, or a text page) plus a plain-text description of what counts as delivery.
Period N covers `[start + (N-1)*period_days, start + N*period_days)`. Anyone may call
`check(sub_id, period)` once the period has ended; validators fetch the source and
must agree on whether delivery happened inside that period's window:

* **DELIVERED** → the period's amount is released to the provider, the period is
  settled as paid, and the subscription stays `ACTIVE` while its balance still covers
  another period, else `EXHAUSTED`.
* **NOT_DELIVERED** → the period is settled as unpaid and the subscription becomes
  `PAUSED`: no further releases until the subscriber calls `resume()` (or `cancel()`).
* **UNREADABLE** → recorded only. The period stays open for a re-check after the
  minimum interval; an outage never pays and never pauses.

The subscriber may `cancel()` at any time while `ACTIVE`, `PAUSED` or `EXHAUSTED` and
get the full remaining balance back. Funds can never be stuck: `DELIVERED` pays the
provider, `cancel()` refunds the subscriber, and there is no other exit.

No admin keys, no upgrade hooks, no fees. The only money moves are: deposit in (on
`create_subscription`), per-period release to the provider, cancel refund to the
subscriber.

## How consensus is used

* **Leader** (`check`): fetches the subscription's `source_url`.
  - kind `"atom"`: GET the feed. Contract code parses it deterministically —
    `DELIVERED` iff some entry's `<updated>` timestamp falls inside the checked
    period's window (start inclusive, end exclusive). The newest in-window timestamp
    (canonical ISO) is the evidence. No model is involved.
  - kind `"text"`: render the page as text and ask an LLM for
    `{"delivered": bool, "quote": "..."}`. Contract code accepts the answer only if
    the quote occurs **verbatim** in the rendered page text (after whitespace/quote
    normalization), is at most 300 characters, and references the period: it states a
    date inside the period window, or it mentions the deliverable description's key
    token (a canonical word derived from the description at creation and stored on the
    subscription). The model's boolean is never trusted on its own — the quote is the
    evidence.
* **Validator**: repeats the read on its own and votes yes only if the leader's result
  is well formed and its canonical tuple is **strictly equal** to its own:
  `(status, source_kind, period, body_sha256, evidence)` — where `evidence` is the
  in-window timestamp (atom) or the quote (text), and `body_sha256` is the sha256 of
  the normalized page/feed text. For text sources the leader's quote must also occur
  on the validator's own copy of the page. A leader that forges a date, a quote, or
  the hash is rejected. `UNREADABLE` results agree regardless of reason, so two
  validators that both fail (one gets a 503, the other a timeout) do not block each
  other.
* **Determinism**: consensus agreement uses **exact equality on canonical values
  only — no tolerance anywhere** (the lesson of the Terms Watch rejection, Dec 2026:
  a tolerance in agreement lets two different values both become the baseline and
  flips later decisions). Values are canonicalized before comparison (ISO timestamps,
  normalized quotes), so formatting-only differences cannot split consensus.
* **After consensus**, the outcome is deterministic: `DELIVERED` pays,
  `NOT_DELIVERED` pauses, `UNREADABLE` changes nothing.

## Contract API

| Method | Who | Notes |
| --- | --- | --- |
| `create_subscription(provider, amount_per_period, period_days, source_url, source_kind, deliverable_desc)` payable | anyone | Validates provider (address, not zero), `amount_per_period` (> 0), `period_days` (1–90), `source_url` (plain https, public host, ≤300 chars), `source_kind` (`atom`/`text`), `deliverable_desc` (1–500 chars). Deposit must cover at least one period. Returns the subscription id. Max 10 subscriptions per subscriber, 1 create/minute/subscriber, 500 total. |
| `check(sub_id, period)` | anyone, `ACTIVE` only | Only after the period ends, only once per period, at most once per hour per subscription. Runs the consensus read; returns the outcome (`DELIVERED` / `NOT_DELIVERED` / `UNREADABLE`, `evidence`, `paid`, state before/after). |
| `resume(sub_id)` | subscriber, `PAUSED` only | Re-activates the subscription so later periods can be checked and paid again. |
| `cancel(sub_id)` | subscriber, `ACTIVE`/`PAUSED`/`EXHAUSTED` | Refunds the full remaining balance. Returns `{subscription_id, status, refunded}`. |
| `get_subscription(sub_id)` | view | Full subscription record, incl. `deliverable_token`, `balance`, `total_paid`. |
| `get_period(sub_id, period)` | view | One period's window (`window_start`, `window_end`), whether it ended, and its settlement state (`""`, `DELIVERED`, `NOT_DELIVERED`). |
| `list_subscriptions(offset, limit)` | view | All subscriptions, paged (limit capped at 50). |
| `subscriptions_of_subscriber(subscriber)` | view | Open (`ACTIVE`, `PAUSED` or `EXHAUSTED`) subscriptions of a subscriber. |
| `subscriptions_of_provider(provider)` | view | Open subscriptions that pay a provider. |
| `get_period_history(sub_id)` | view | Check entries, newest first (bounded to 20). |
| `check_source_url(source_url, source_kind)` | view | Dry-run the source validation before creating a subscription. |
| `get_stats()` | view | Subscription count, per-status counts, check counts, locked balance. |
| `get_config()` | view | All limits and accepted values. |

## Repo layout

```
contracts/proof_delivery_subscription.py   # the contract (no-arg constructor)
tests/direct/                              # direct-mode tests (genlayer-test + pytest)
tests/fixtures/                            # synthetic Atom feeds + text pages, real GitHub feed
scripts/deploy-seed-studionet.mjs          # deploy + seed a demo subscription on Studionet
docs/sources.md                            # delivery sources, fixture provenance, the fake-source limitation
deployments/                               # studionet.json is written here by the deploy script
```

## Tests

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt   # genlayer-test==0.29.2, pytest>=8
.venv/bin/pytest -q
```

The suite (78 tests) covers create validation (bad provider / amount / period_days /
URL / kind / description / deposit below one period, per-subscriber limit, create
interval), check on atom (`DELIVERED` pays the exact amount, `NOT_DELIVERED` pauses
and pays nothing, `UNREADABLE` pays nothing and does not pause, unreadable reasons,
too-early, double-check, check interval, paused-subscription check, boundary
timestamps, exhaustion, real-feed no-delivery) and text (dated quote, token-only
quote, not-delivered quote, all LLM failure modes, missing page), strict-equality
consensus helpers (unit-tested directly, incl. canonical formatting agreement and
the deliverable-token / period-reference rules), cancel/resume (exact refunds,
owner-only, paused cancel, resume-then-pay), and all views.

**Verification done in this environment (2026-12-07): `pytest -q` → 78 passed,
0 failed** (venv with genlayer-test 0.29.2 + pytest 9.2.0). The suite runs
direct-mode only; nothing was submitted anywhere.

## Deploy (Studionet)

```sh
npm install
DRY_RUN=1 node scripts/deploy-seed-studionet.mjs   # print the plan, touch nothing
node scripts/deploy-seed-studionet.mjs             # deploy + seed a demo subscription
CHECK=1 node scripts/deploy-seed-studionet.mjs     # also run check(<sub id>, 1) once
```

The demo subscription uses your public GitHub Atom feed by default
(`SOURCE_URL=https://github.com/<user>.atom`), `SOURCE_KIND=atom`,
`PERIOD_DAYS=7`, `AMOUNT_PER_PERIOD_GEN=0.000001`, and a dust deposit
(`DEPOSIT_GEN=0.000003` = three periods) on a throwaway key funded by the
Studionet faucet. For a real subscription, run with `PRIVATE_KEY` set to an
account holding test GEN and larger amounts. State is saved to
`deployments/studionet.json`; re-running reuses the saved contract and subscription.

You can also deploy from GenLayer Studio: upload
`contracts/proof_delivery_subscription.py` (the constructor takes no arguments),
then call `create_subscription` from the contract page.

**Deploy status in this environment (2026-12-07): NOT deployed.** One deploy attempt
from this VM reached Studionet (the faucet funded the throwaway account) but the
deploy transaction reverted on-chain with `revertReason: FeesDistributionMissing`
(receipt status `0x0`, tx
`0x34bcb662b32dd8af511fb263c89d15adff3a50062a723c4da5bb52a8e2d5fc47`; no gas
spent, faucet funds untouched). That is a protocol/fee issue in the scripted deploy
path, not a contract bug — the contract itself passes all 78 direct-mode tests.
Deploy from GenLayer Studio instead (see CHANGELOG.md).

## Limits, stated honestly

- **The source is provider-chosen and public.** A feed the provider controls can fake
  delivery forever, so a subscription only means something if the subscriber accepts
  the source. See `docs/sources.md`. v2 direction: the subscriber approves the source
  off-chain before funding, or the provider stakes a bond slashed on a proven-fake
  delivery.
- **Delivery evidence is what the source says.** For `"atom"` sources the timestamp
  must fall inside the period window (start inclusive, end exclusive); a feed that
  backdates entries can fake delivery. For `"text"` sources the verdict rests on the
  quote-binding check; a page that stops showing dates or the deliverable token turns
  checks `UNREADABLE`, and the subscription never pays or pauses on `UNREADABLE`.
- **One check per hour per subscription.** A check that returns `UNREADABLE` does not
  settle the period; the next check an hour later can.
- **A settled period never re-opens.** A `NOT_DELIVERED` period is settled as unpaid
  forever — `resume()` only unblocks *later* periods. If the provider delivers late,
  the subscriber can still pay them off-chain or fund a new subscription.
- **The provider address is fixed at creation.** If the provider loses their key, the
  escrow can only go to that address (or back to the subscriber via `cancel()`).
