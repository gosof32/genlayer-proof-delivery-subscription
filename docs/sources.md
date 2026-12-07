# Delivery sources

Proof-of-Delivery Subscription reads the provider's delivery evidence from a source
URL the subscriber chooses at `create_subscription`. Two kinds are supported.

## Kind "atom" — deterministic, no model

The contract GETs the URL and parses the feed itself: `DELIVERED` iff some entry's
`<updated>` timestamp falls inside the checked period's window (start inclusive, end
exclusive). The newest in-window timestamp is the evidence. Validators agree on
strict equality of `(status, source_kind, period, body_sha256, evidence)`, so a
leader cannot invent a delivery date.

| Fixture | Provenance | What the contract makes of it |
| --- | --- | --- |
| `tests/fixtures/atom_delivery_p1.xml` | synthetic, hand-built | entry `2026-12-10T09:00:00Z` inside period 1 `[2026-12-07, 2026-12-14)` → `DELIVERED`, evidence `2026-12-10T09:00:00Z` |
| `tests/fixtures/atom_delivery_p2.xml` | synthetic, hand-built | entry `2026-12-17T09:00:00Z` inside period 2 `[2026-12-14, 2026-12-21)` → `DELIVERED` |
| `tests/fixtures/atom_boundary.xml` | synthetic, hand-built | entries exactly at `2026-12-07T00:00:00Z` and `2026-12-14T00:00:00Z`: the first belongs to period 1, the second to period 2 |
| `tests/fixtures/atom_no_delivery.xml` | synthetic, hand-built | entries `2026-12-03` and `2026-12-05` only, both before the subscription starts → `NOT_DELIVERED` |
| `tests/fixtures/github_gosof32_atom.xml` | verbatim real GitHub Atom feed, fetched 2026-11-30 (copied from the Dead Man's Switch repo) | newest `<updated>` = `2026-11-29T13:09:52Z`, before the subscription starts → `NOT_DELIVERED` |
| `tests/fixtures/atom_no_entries.xml` | synthetic, hand-built | no `<updated>` at all → `UNREADABLE / no_activity_date` |
| `tests/fixtures/atom_future_date.xml` | synthetic, hand-built | newest entry `2027-06-01` → `UNREADABLE / future_date` |
| `tests/fixtures/atom_bad_dates.xml` | synthetic, hand-built | `<updated>not-a-date</updated>` → `UNREADABLE / bad_activity_date` |

Design observations:

- GitHub writes the feed-level `<updated>` in ISO form (`2026-11-29T13:09:52Z`) and
  entry `<updated>` values in space-separated form (`2026-11-29 13:09:52 UTC`). The
  parser (`_parse_atom_date`) accepts both, plus `+00:00` offsets; anything else is
  unparseable and the read is `UNREADABLE`, never guessed.
- The window is start-inclusive, end-exclusive: a timestamp exactly at the period
  end belongs to the next period (covered by `atom_boundary.xml`).
- Any public Atom/RSS-style feed works as a source as long as it carries `<updated>`
  timestamps — a blog, a GitHub user feed, a release feed. The contract does not
  check the host against a whitelist; the source is subscriber-chosen by design (see
  the limitation below).

## Kind "text" — model + verbatim quote

The contract renders the page as text and asks an LLM for
`{"delivered": true/false, "quote": "..."}`. Contract code accepts the answer only
if the quote occurs verbatim in the rendered page text (whitespace/quote-normalized),
is at most 300 characters, and references the period: it states a date inside the
period window, or it mentions the deliverable description's canonical key token (the
longest word of at least 4 characters in the description, derived once at creation
and stored on the subscription). The model's boolean is never trusted on its own.
Validators re-render the page and check the leader's quote against their own copy.

| Fixture | Provenance | What the contract makes of it |
| --- | --- | --- |
| `tests/fixtures/delivery_page.txt` | synthetic, hand-built (shape of `web.render(url, mode="text")`) | line `Acme shipped the weekly progress report on 10 December 2026.` → `DELIVERED` with that quote; line `The weekly progress report is live.` → `DELIVERED` via the token `progress`; line `Acme posted an update on 20 December 2026.` → `UNREADABLE / quote_missing_period_ref` (date outside the window, no token) |
| `tests/fixtures/no_delivery_page.txt` | synthetic, hand-built | line `No progress report was published for the week of 10 December 2026.` with `delivered: false` → `NOT_DELIVERED` |

## The honest limitation

The source URL is provider-chosen and public (visible in `get_subscription`). A feed
the provider controls can fake delivery forever: publish a backdated entry inside
every period window and the subscription pays every period. This is not a bug the
contract can fix — the contract only verifies that the source *says* delivery
happened, not that it really did. A subscription means something only if the
subscriber accepts the source.

Practical guidance: use a source the provider does not fully control (a third-party
service, a public registry, a client-visible status page), or have the subscriber
approve the source off-chain before funding. v2 direction: the provider stakes a
bond that a challenger can slash by proving a delivery claim fake, or the
subscriber approves the source on-chain before the subscription arms.
