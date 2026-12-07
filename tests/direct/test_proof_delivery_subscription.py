"""
Direct-mode tests for Proof-of-Delivery Subscription.

Run with:  pytest -q
Web responses are mocked. Atom fixtures are hand-built with controlled timestamps
(except github_gosof32_atom.xml, a verbatim real response — see docs/sources.md);
text fixtures are hand-built in the shape of gl.nondet.web.render(mode="text").
Subscription start is 2026-12-07T00:00:00Z with period_days=7 by default, so
period 1 is [2026-12-07, 2026-12-14) and period 2 is [2026-12-14, 2026-12-21).
"""
import pytest

from conftest import (
    ATOM_BAD_DATES, ATOM_BOUNDARY, ATOM_DELIVERY_P1, ATOM_DELIVERY_P2, ATOM_FUTURE,
    ATOM_NO_DELIVERY, ATOM_NO_ENTRIES, ATOM_REAL, ATOM_URL, DESC, GEN, LLM_DELIVERED,
    LLM_MISSING_REF, LLM_NOT_DELIVERED, LLM_TOKEN_ONLY, NOW, PAGE_DELIVERY,
    PAGE_NO_DELIVERY, PAGE_URL, as_, at, check_with, create, create_args, hexaddr,
    serve_atom, serve_page,
)

PROVIDER = "0x" + "33" * 20
OTHER = "0x" + "ab" * 20


# ---------------------------------------------------------------- deployment / config


class TestDeploy:
    def test_config(self, pd):
        cfg = pd.get_config()
        assert cfg["period_days_min"] == 1 and cfg["period_days_max"] == 90
        assert cfg["min_check_interval_s"] == 3600 and cfg["min_create_interval_s"] == 60
        assert cfg["max_subscriptions"] == 500 and cfg["max_subscriptions_per_subscriber"] == 10
        assert cfg["max_url_len"] == 300 and cfg["max_desc_len"] == 500
        assert cfg["max_body_bytes"] == 262144
        assert cfg["source_kinds"] == ["atom", "text"]
        assert cfg["subscription_states"] == ["ACTIVE", "PAUSED", "EXHAUSTED", "CANCELLED"]

    def test_empty_stats(self, pd):
        s = pd.get_stats()
        assert s["subscriptions"] == 0 and s["checks"] == 0 and s["locked_balance"] == 0
        assert s["by_status"] == {}


# ---------------------------------------------------------------- create: validation


class TestCreateValidation:
    @pytest.mark.parametrize("bad", ["not-an-address", "0x123", "", "0x" + "zz" * 20])
    def test_bad_provider(self, direct_vm, pd, direct_alice, bad):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, pd, direct_alice, provider=bad)

    def test_zero_provider(self, direct_vm, pd, direct_alice):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, pd, direct_alice, provider="0x" + "0" * 40)

    @pytest.mark.parametrize("amount", [0, -5])
    def test_bad_amount(self, direct_vm, pd, direct_alice, amount):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, pd, direct_alice, amount=amount)

    @pytest.mark.parametrize("days", [0, 91, -1])
    def test_bad_period_days(self, direct_vm, pd, direct_alice, days):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, pd, direct_alice, days=days)

    @pytest.mark.parametrize("bad,msg", [
        ("http://example.com/delivery.atom", "https"),
        ("ftp://example.com/delivery.atom", "https"),
        ("https://localhost/x.atom", "public host"),
        ("https://127.0.0.1/x.atom", "public host"),
        ("https://example.com/delivery.atom?" + "a" * 300, "too long"),
        ("", "https"),
    ])
    def test_bad_url(self, direct_vm, pd, direct_alice, bad, msg):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, pd, direct_alice, url=bad)

    def test_bad_kind(self, direct_vm, pd, direct_alice):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, pd, direct_alice, kind="rss")

    def test_bad_desc(self, direct_vm, pd, direct_alice):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, pd, direct_alice, desc="")
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, pd, direct_alice, desc="x" * 501)

    def test_zero_deposit(self, direct_vm, pd, direct_alice):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, pd, direct_alice, value=0)

    def test_deposit_below_one_period(self, direct_vm, pd, direct_alice):
        with direct_vm.expect_revert("[INVALID]"):
            create(direct_vm, pd, direct_alice, value=5 * GEN)

    def test_create_interval(self, direct_vm, pd, direct_alice):
        create(direct_vm, pd, direct_alice)
        with direct_vm.expect_revert("[TOO_SOON]"):
            create(direct_vm, pd, direct_alice)

    def test_per_subscriber_limit(self, direct_vm, pd, direct_alice):
        for i in range(10):
            at(direct_vm, minutes=2 * i)
            create(direct_vm, pd, direct_alice)
        at(direct_vm, minutes=20)
        with direct_vm.expect_revert("[LIMIT]"):
            create(direct_vm, pd, direct_alice)


class TestCreate:
    def test_create_returns_id_and_fields(self, direct_vm, pd, direct_alice):
        sid = create(direct_vm, pd, direct_alice)
        assert sid == 1
        v = pd.get_subscription(1)
        assert v["subscriber"] == hexaddr(direct_alice) and v["provider"] == PROVIDER
        assert v["amount_per_period"] == 10 * GEN and v["period_days"] == 7
        assert v["start_at"] == NOW and v["source_url"] == ATOM_URL
        assert v["source_kind"] == "atom" and v["deliverable_desc"] == DESC
        assert v["deliverable_token"] == "progress"
        assert v["balance"] == 30 * GEN and v["status"] == "ACTIVE"
        assert v["periods_settled"] == 0 and v["periods_paid"] == 0
        assert v["created_at"] == NOW and v["check_count"] == 0

    def test_desc_token_derivation(self, direct_vm, pd, direct_alice):
        create(direct_vm, pd, direct_alice, desc="ship the v2 release notes")
        assert pd.get_subscription(1)["deliverable_token"] == "release"
        at(direct_vm, minutes=2)
        create(direct_vm, pd, direct_alice, desc="a b c")
        assert pd.get_subscription(2)["deliverable_token"] == ""

    def test_get_unknown_subscription(self, direct_vm, pd):
        with direct_vm.expect_revert("[NOT_FOUND]"):
            pd.get_subscription(99)


# ---------------------------------------------------------------- check: atom


class TestCheckAtom:
    def test_delivered_pays_exact_amount(self, direct_vm, pd, direct_alice):
        sid = create(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        serve_atom(direct_vm, body=ATOM_DELIVERY_P1)
        r = check_with(direct_vm, pd, sid, 1)
        assert r["source_status"] == "DELIVERED" and r["outcome"] == "DELIVERED"
        assert r["paid"] == 10 * GEN and r["evidence"] == "2026-12-10T09:00:00Z"
        assert r["state_before"] == "ACTIVE" and r["state_after"] == "ACTIVE"
        v = pd.get_subscription(sid)
        assert v["status"] == "ACTIVE" and v["balance"] == 20 * GEN
        assert v["total_paid"] == 10 * GEN and v["periods_paid"] == 1
        assert v["periods_settled"] == 1 and v["check_count"] == 1
        assert v["last_status"] == "DELIVERED"
        assert pd.get_period(sid, 1)["settled"] == "DELIVERED"

    def test_not_delivered_pauses_and_pays_nothing(self, direct_vm, pd, direct_alice):
        sid = create(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        serve_atom(direct_vm, body=ATOM_NO_DELIVERY)
        r = check_with(direct_vm, pd, sid, 1)
        assert r["source_status"] == "NOT_DELIVERED" and r["outcome"] == "NOT_DELIVERED"
        assert r["paid"] == 0 and r["evidence"] == ""
        assert r["state_after"] == "PAUSED"
        v = pd.get_subscription(sid)
        assert v["status"] == "PAUSED" and v["balance"] == 30 * GEN
        assert v["total_paid"] == 0 and v["periods_settled"] == 1
        assert pd.get_period(sid, 1)["settled"] == "NOT_DELIVERED"

    def test_real_feed_before_start_is_not_delivered(self, direct_vm, pd, direct_alice):
        sid = create(direct_vm, pd, direct_alice, url=ATOM_URL)
        at(direct_vm, days=7)
        serve_atom(direct_vm, body=ATOM_REAL)
        r = check_with(direct_vm, pd, sid, 1)
        assert r["outcome"] == "NOT_DELIVERED"  # newest entry 2026-11-29 < start 2026-12-07
        assert pd.get_subscription(sid)["status"] == "PAUSED"

    def test_unreadable_pays_nothing_and_does_not_pause(self, direct_vm, pd, direct_alice):
        sid = create(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        serve_atom(direct_vm, body=None)  # no mock: the fetch fails
        r = check_with(direct_vm, pd, sid, 1)
        assert r["source_status"] == "UNREADABLE" and r["outcome"] == "UNREADABLE"
        assert r["reason"] == "fetch_failed" and r["paid"] == 0
        v = pd.get_subscription(sid)
        assert v["status"] == "ACTIVE" and v["balance"] == 30 * GEN
        assert v["periods_settled"] == 0
        assert pd.get_period(sid, 1)["settled"] == ""  # period stays open
        at(direct_vm, days=7, hours=2)
        serve_atom(direct_vm, body=ATOM_DELIVERY_P1)
        r = check_with(direct_vm, pd, sid, 1)
        assert r["outcome"] == "DELIVERED"  # the next good read still pays

    @pytest.mark.parametrize("body,status,reason", [
        (ATOM_NO_ENTRIES, 200, "no_activity_date"),
        (ATOM_BAD_DATES, 200, "bad_activity_date"),
        (ATOM_FUTURE, 200, "future_date"),
        ("missing", 404, "http_error"),
        ("x" * 300_000, 200, "too_large"),
    ])
    def test_unreadable_reasons(self, direct_vm, pd, direct_alice, body, status, reason):
        sid = create(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        serve_atom(direct_vm, body=body, status=status)
        r = check_with(direct_vm, pd, sid, 1)
        assert r["outcome"] == "UNREADABLE" and r["reason"] == reason
        assert pd.get_subscription(sid)["status"] == "ACTIVE"

    def test_check_before_period_ends(self, direct_vm, pd, direct_alice):
        sid = create(direct_vm, pd, direct_alice)
        serve_atom(direct_vm, body=ATOM_DELIVERY_P1)
        with direct_vm.expect_revert("[TOO_EARLY]"):
            check_with(direct_vm, pd, sid, 1)
        at(direct_vm, days=6, hours=23)
        with direct_vm.expect_revert("[TOO_EARLY]"):
            check_with(direct_vm, pd, sid, 1)

    def test_double_check_same_period(self, direct_vm, pd, direct_alice):
        sid = create(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        serve_atom(direct_vm, body=ATOM_DELIVERY_P1)
        check_with(direct_vm, pd, sid, 1)
        at(direct_vm, days=7, hours=2)
        serve_atom(direct_vm, body=ATOM_DELIVERY_P1)
        with direct_vm.expect_revert("[INVALID]"):
            check_with(direct_vm, pd, sid, 1)

    def test_check_interval(self, direct_vm, pd, direct_alice):
        sid = create(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        serve_atom(direct_vm, body=None)  # UNREADABLE, starts the throttle
        check_with(direct_vm, pd, sid, 1)
        at(direct_vm, days=7, minutes=30)
        with direct_vm.expect_revert("[TOO_SOON]"):
            check_with(direct_vm, pd, sid, 1)
        at(direct_vm, days=7, hours=2)
        serve_atom(direct_vm, body=ATOM_DELIVERY_P1)
        r = check_with(direct_vm, pd, sid, 1)
        assert r["outcome"] == "DELIVERED"

    def test_check_paused_subscription(self, direct_vm, pd, direct_alice):
        sid = create(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        serve_atom(direct_vm, body=ATOM_NO_DELIVERY)
        check_with(direct_vm, pd, sid, 1)  # -> PAUSED
        at(direct_vm, days=14)
        serve_atom(direct_vm, body=ATOM_DELIVERY_P2)
        with direct_vm.expect_revert("[FINAL]"):
            check_with(direct_vm, pd, sid, 2)

    def test_check_unknown_subscription(self, direct_vm, pd):
        with direct_vm.expect_revert("[NOT_FOUND]"):
            pd.check(99, 1)

    def test_check_bad_period(self, direct_vm, pd, direct_alice):
        sid = create(direct_vm, pd, direct_alice)
        with direct_vm.expect_revert("[INVALID]"):
            check_with(direct_vm, pd, sid, 0)

    def test_boundary_timestamps(self, direct_vm, pd, direct_alice):
        sid = create(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        serve_atom(direct_vm, body=ATOM_BOUNDARY)
        r = check_with(direct_vm, pd, sid, 1)
        # entry exactly at the window start counts; entry exactly at the end does not
        assert r["outcome"] == "DELIVERED" and r["evidence"] == "2026-12-07T00:00:00Z"
        at(direct_vm, days=14)
        serve_atom(direct_vm, body=ATOM_BOUNDARY)
        r = check_with(direct_vm, pd, sid, 2)
        # the 2026-12-14 entry belongs to period 2 (its window start)
        assert r["outcome"] == "DELIVERED" and r["evidence"] == "2026-12-14T00:00:00Z"

    def test_exhausted_when_balance_below_one_period(self, direct_vm, pd, direct_alice):
        # 15 GEN funds 1.5 periods: after period 1 pays 10 GEN, 5 GEN remain —
        # below one period's amount, so the subscription exhausts at once.
        sid = create(direct_vm, pd, direct_alice, value=15 * GEN)
        at(direct_vm, days=7)
        serve_atom(direct_vm, body=ATOM_DELIVERY_P1)
        r = check_with(direct_vm, pd, sid, 1)
        assert r["paid"] == 10 * GEN
        v = pd.get_subscription(sid)
        assert v["status"] == "EXHAUSTED" and v["balance"] == 5 * GEN
        assert v["ended_reason"] == "exhausted: balance below one period's amount"
        at(direct_vm, days=14)
        serve_atom(direct_vm, body=ATOM_DELIVERY_P2)
        with direct_vm.expect_revert("[FINAL]"):
            check_with(direct_vm, pd, sid, 2)
        # the leftover 5 GEN is still refundable via cancel
        r = as_(direct_vm, direct_alice, pd.cancel, sid)
        assert r == {"subscription_id": sid, "status": "CANCELLED", "refunded": 5 * GEN}


# ---------------------------------------------------------------- check: text


class TestCheckText:
    def _text_sub(self, direct_vm, pd, direct_alice):
        return create(direct_vm, pd, direct_alice, url=PAGE_URL, kind="text")

    def test_delivered_with_dated_quote(self, direct_vm, pd, direct_alice):
        sid = self._text_sub(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        serve_page(direct_vm, llm=LLM_DELIVERED)
        r = check_with(direct_vm, pd, sid, 1)
        assert r["source_status"] == "DELIVERED" and r["outcome"] == "DELIVERED"
        assert r["paid"] == 10 * GEN
        assert r["evidence"] == "Acme shipped the weekly progress report on 10 December 2026."
        assert pd.get_subscription(sid)["balance"] == 20 * GEN

    def test_not_delivered_with_dated_quote(self, direct_vm, pd, direct_alice):
        sid = self._text_sub(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        serve_page(direct_vm, body=PAGE_NO_DELIVERY, llm=LLM_NOT_DELIVERED)
        r = check_with(direct_vm, pd, sid, 1)
        assert r["source_status"] == "NOT_DELIVERED" and r["outcome"] == "NOT_DELIVERED"
        assert r["paid"] == 0 and pd.get_subscription(sid)["status"] == "PAUSED"

    def test_delivered_via_token_only_quote(self, direct_vm, pd, direct_alice):
        sid = self._text_sub(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        serve_page(direct_vm, llm=LLM_TOKEN_ONLY)
        r = check_with(direct_vm, pd, sid, 1)
        # no date in the quote, but it contains the deliverable token "progress"
        assert r["outcome"] == "DELIVERED" and r["paid"] == 10 * GEN

    @pytest.mark.parametrize("llm,reason", [
        ("not json at all", "llm_bad_json"),
        ({"quote": "Acme shipped the weekly progress report on 10 December 2026."}, "llm_no_bool"),
        ({"delivered": "yes",
          "quote": "Acme shipped the weekly progress report on 10 December 2026."}, "llm_no_bool"),
        ({"delivered": True, "quote": "something not on the page at all"}, "quote_not_verbatim"),
        (LLM_MISSING_REF, "quote_missing_period_ref"),
    ])
    def test_unreadable_llm_answers(self, direct_vm, pd, direct_alice, llm, reason):
        sid = self._text_sub(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        serve_page(direct_vm, llm=llm)
        r = check_with(direct_vm, pd, sid, 1)
        assert r["outcome"] == "UNREADABLE" and r["reason"] == reason
        assert pd.get_subscription(sid)["status"] == "ACTIVE"

    def test_unreadable_when_page_missing(self, direct_vm, pd, direct_alice):
        sid = self._text_sub(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        direct_vm.clear_mocks()  # nothing mocked: render fails or returns nothing
        r = check_with(direct_vm, pd, sid, 1)
        assert r["outcome"] == "UNREADABLE"
        assert pd.get_subscription(sid)["status"] == "ACTIVE"


# ---------------------------------------------------------------- consensus (pure helpers, via the module)


class TestConsensus:
    def _reading(self, module, **over):
        r = {"status": "DELIVERED", "source_kind": "atom", "period": 1,
             "evidence": "2026-12-10T09:00:00Z", "body_sha256": "a" * 64, "reason": "ok",
             "quote": "", "http_status": 200}
        r.update(over)
        return r

    def test_well_formed(self, module):
        assert module._well_formed(self._reading(module)) is True
        assert module._well_formed(self._reading(module, status="NOT_DELIVERED", evidence="")) is True
        assert module._well_formed(self._reading(module, source_kind="text", status="DELIVERED",
                                                 evidence="Acme shipped on 10 December 2026.",
                                                 quote="Acme shipped on 10 December 2026.")) is True
        assert module._well_formed(self._reading(module, status="UNREADABLE", period=1,
                                                 evidence="", body_sha256="", reason="fetch_failed",
                                                 http_status=0)) is True
        assert module._well_formed(self._reading(module, status="BOGUS")) is False
        assert module._well_formed(self._reading(module, reason="bogus")) is False
        assert module._well_formed(self._reading(module, body_sha256="xyz")) is False
        assert module._well_formed(self._reading(module, period=0)) is False
        assert module._well_formed(self._reading(module, period=True)) is False
        assert module._well_formed(self._reading(module, evidence="not-a-date")) is False
        assert module._well_formed(self._reading(module, status="NOT_DELIVERED",
                                                 evidence="2026-12-10T09:00:00Z")) is False
        assert module._well_formed(self._reading(module, source_kind="text", quote="")) is False
        assert module._well_formed(self._reading(module, source_kind="text",
                                                 evidence="different quote",
                                                 quote="Acme shipped on 10 December 2026.")) is False
        assert module._well_formed(self._reading(module, status="UNREADABLE",
                                                 evidence="2026-12-10T09:00:00Z")) is False
        assert module._well_formed({"status": "DELIVERED"}) is False
        assert module._well_formed("not a dict") is False

    def test_agree_identical(self, module):
        r = self._reading(module)
        assert module._agree(r, r, "") is True

    def test_agree_disagreement(self, module):
        mine = self._reading(module)
        assert module._agree(self._reading(module, evidence="2026-12-09T09:00:00Z"), mine, "") is False
        assert module._agree(self._reading(module, body_sha256="b" * 64), mine, "") is False
        assert module._agree(self._reading(module, status="NOT_DELIVERED", evidence=""), mine, "") is False
        assert module._agree(self._reading(module, period=2), mine, "") is False
        assert module._agree(self._reading(module, source_kind="text", status="DELIVERED",
                                           evidence="q", quote="q"), mine, "") is False
        forged = self._reading(module, status="NOT_DELIVERED", evidence="", reason="ok")
        assert module._agree(forged, mine, "") is False

    def test_agree_unreadable(self, module):
        a = self._reading(module, status="UNREADABLE", evidence="", body_sha256="",
                          reason="fetch_failed", http_status=0)
        b = self._reading(module, status="UNREADABLE", evidence="", body_sha256="",
                          reason="http_error", http_status=503)
        assert module._agree(a, b, "") is True  # both failed: reasons may differ
        assert module._agree(a, self._reading(module), "") is False

    def test_agree_text_quote(self, module):
        page = "Acme shipped the weekly progress report on 10 December 2026."
        mine = self._reading(module, source_kind="text", status="DELIVERED",
                             evidence="Acme shipped the weekly progress report on 10 December 2026.",
                             quote="Acme shipped the weekly progress report on 10 December 2026.")
        assert module._agree(mine, mine, page) is True
        assert module._agree(mine, mine, "a different page with no matching line") is False
        other = self._reading(module, source_kind="text", status="DELIVERED",
                              evidence="Acme did something else on 10 December 2026.",
                              quote="Acme did something else on 10 December 2026.")
        assert module._agree(other, mine, page) is False  # quote not on my page

    def test_canonical_formatting_agrees(self, module):
        # The same instant written two ways canonicalizes to one evidence string.
        a = module._parse_atom_date("2026-12-10T09:00:00Z")
        b = module._parse_atom_date("2026-12-10 09:00:00 UTC")
        assert module._iso(a) == module._iso(b) == "2026-12-10T09:00:00Z"
        # Bodies differing only in blank lines / trailing spaces hash the same.
        assert module._sha(module._normalize_body("a\n\nb\n")) == \
            module._sha(module._normalize_body("a\nb"))
        # ...while a different value never agrees.
        assert module._iso(module._parse_atom_date("2026-12-10T09:00:01Z")) != \
            module._iso(a)

    def test_deliverable_token(self, module):
        assert module._deliverable_token("weekly progress report") == "progress"
        assert module._deliverable_token("ship the v2 release notes") == "release"
        assert module._deliverable_token("a b c") == ""
        assert module._deliverable_token("") == ""
        assert module._deliverable_token("go live now") == "live"

    def test_quote_refers_to_period(self, module):
        from datetime import datetime as _dt, timezone as _tz
        wstart = _dt(2026, 12, 7, tzinfo=_tz.utc)
        wend = _dt(2026, 12, 14, tzinfo=_tz.utc)
        assert module._quote_refers_to_period("delivered on 2026-12-10.", wstart, wend, "progress") is True
        assert module._quote_refers_to_period("delivered on 10 December 2026.", wstart, wend, "progress") is True
        assert module._quote_refers_to_period("delivered on Dec 10, 2026.", wstart, wend, "progress") is True
        assert module._quote_refers_to_period("the weekly progress report is live.", wstart, wend, "progress") is True
        assert module._quote_refers_to_period("delivered on 2026-12-07.", wstart, wend, "progress") is True
        assert module._quote_refers_to_period("delivered on 2026-12-14.", wstart, wend, "progress") is False
        assert module._quote_refers_to_period("delivered on 2026-12-20.", wstart, wend, "") is False
        assert module._quote_refers_to_period("work is progressive.", wstart, wend, "progress") is False
        assert module._quote_refers_to_period("nothing to see here.", wstart, wend, "progress") is False

    def test_period_window(self, module):
        w1 = module._period_window("2026-12-07T00:00:00Z", 7, 1)
        assert module._iso(w1[0]) == "2026-12-07T00:00:00Z"
        assert module._iso(w1[1]) == "2026-12-14T00:00:00Z"
        w2 = module._period_window("2026-12-07T00:00:00Z", 7, 2)
        assert module._iso(w2[0]) == "2026-12-14T00:00:00Z"
        assert module._iso(w2[1]) == "2026-12-21T00:00:00Z"
        w3 = module._period_window("2026-12-07T15:30:00Z", 30, 3)
        assert module._iso(w3[0]) == "2027-02-05T15:30:00Z"

    def test_find_dates_in_quote(self, module):
        from datetime import date as _date
        ds = module._find_dates_in_quote("shipped 2026-12-10 and again on 10 December 2026.")
        assert _date(2026, 12, 10) in ds
        ds = module._find_dates_in_quote("shipped Dec 10, 2026.")
        assert _date(2026, 12, 10) in ds
        assert module._find_dates_in_quote("no dates here.") == []
        assert module._find_dates_in_quote("shipped 2026-02-30.") == []  # not a real date

    def test_parse_atom_date(self, module):
        assert module._parse_atom_date("2026-12-10T09:00:00Z").isoformat() == "2026-12-10T09:00:00+00:00"
        assert module._parse_atom_date("2026-12-10 09:00:00 UTC").isoformat() == "2026-12-10T09:00:00+00:00"
        assert module._parse_atom_date("2026-12-10T09:00:00+00:00").isoformat() == "2026-12-10T09:00:00+00:00"
        assert module._parse_atom_date("not-a-date") is None
        assert module._parse_atom_date("") is None


# ---------------------------------------------------------------- cancel / resume


class TestCancelResume:
    def test_cancel_refunds_exact_remaining(self, direct_vm, pd, direct_alice):
        sid = create(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        serve_atom(direct_vm, body=ATOM_DELIVERY_P1)
        check_with(direct_vm, pd, sid, 1)  # paid 10 GEN, 20 GEN left
        r = as_(direct_vm, direct_alice, pd.cancel, sid)
        assert r == {"subscription_id": sid, "status": "CANCELLED", "refunded": 20 * GEN}
        v = pd.get_subscription(sid)
        assert v["status"] == "CANCELLED" and v["balance"] == 0
        assert v["total_refunded"] == 20 * GEN
        assert pd.subscriptions_of_subscriber(hexaddr(direct_alice)) == []

    def test_cancel_only_subscriber(self, direct_vm, pd, direct_alice, direct_bob):
        sid = create(direct_vm, pd, direct_alice)
        with direct_vm.expect_revert("[FORBIDDEN]"):
            as_(direct_vm, direct_bob, pd.cancel, sid)

    def test_cancel_paused_subscription(self, direct_vm, pd, direct_alice):
        sid = create(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        serve_atom(direct_vm, body=ATOM_NO_DELIVERY)
        check_with(direct_vm, pd, sid, 1)  # -> PAUSED
        r = as_(direct_vm, direct_alice, pd.cancel, sid)
        assert r == {"subscription_id": sid, "status": "CANCELLED", "refunded": 30 * GEN}

    def test_cancel_twice(self, direct_vm, pd, direct_alice):
        sid = create(direct_vm, pd, direct_alice)
        as_(direct_vm, direct_alice, pd.cancel, sid)
        with direct_vm.expect_revert("[FINAL]"):
            as_(direct_vm, direct_alice, pd.cancel, sid)

    def test_cancel_unknown(self, direct_vm, pd, direct_alice):
        with direct_vm.expect_revert("[NOT_FOUND]"):
            as_(direct_vm, direct_alice, pd.cancel, 99)

    def test_resume_after_pause_then_next_period_pays(self, direct_vm, pd, direct_alice):
        sid = create(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        serve_atom(direct_vm, body=ATOM_NO_DELIVERY)
        check_with(direct_vm, pd, sid, 1)  # -> PAUSED
        r = as_(direct_vm, direct_alice, pd.resume, sid)
        assert r == {"subscription_id": sid, "status": "ACTIVE"}
        at(direct_vm, days=14)
        serve_atom(direct_vm, body=ATOM_DELIVERY_P2)
        r = check_with(direct_vm, pd, sid, 2)
        assert r["outcome"] == "DELIVERED" and r["paid"] == 10 * GEN
        assert pd.get_subscription(sid)["balance"] == 20 * GEN

    def test_resume_only_when_paused(self, direct_vm, pd, direct_alice):
        sid = create(direct_vm, pd, direct_alice)
        with direct_vm.expect_revert("[INVALID]"):
            as_(direct_vm, direct_alice, pd.resume, sid)

    def test_resume_only_subscriber(self, direct_vm, pd, direct_alice, direct_bob):
        sid = create(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        serve_atom(direct_vm, body=ATOM_NO_DELIVERY)
        check_with(direct_vm, pd, sid, 1)  # -> PAUSED
        with direct_vm.expect_revert("[FORBIDDEN]"):
            as_(direct_vm, direct_bob, pd.resume, sid)


# ---------------------------------------------------------------- views


class TestViews:
    def test_list_subscriptions_paging(self, direct_vm, pd, direct_alice, direct_bob,
                                       direct_charlie):
        create(direct_vm, pd, direct_alice)
        at(direct_vm, minutes=2)
        create(direct_vm, pd, direct_bob)
        at(direct_vm, minutes=4)
        create(direct_vm, pd, direct_charlie)
        page = pd.list_subscriptions(0, 2)
        assert [s["id"] for s in page] == [1, 2]
        page = pd.list_subscriptions(2, 2)
        assert [s["id"] for s in page] == [3]
        assert pd.list_subscriptions(3, 2) == []

    def test_get_period(self, direct_vm, pd, direct_alice):
        sid = create(direct_vm, pd, direct_alice)
        p = pd.get_period(sid, 1)
        assert p == {"subscription_id": sid, "period": 1,
                     "window_start": "2026-12-07T00:00:00Z",
                     "window_end": "2026-12-14T00:00:00Z",
                     "ended": False, "settled": ""}
        at(direct_vm, days=7)
        assert pd.get_period(sid, 1)["ended"] is True
        serve_atom(direct_vm, body=ATOM_DELIVERY_P1)
        check_with(direct_vm, pd, sid, 1)
        assert pd.get_period(sid, 1)["settled"] == "DELIVERED"
        with direct_vm.expect_revert("[INVALID]"):
            pd.get_period(sid, 0)

    def test_subscriptions_of_subscriber_and_provider(self, direct_vm, pd, direct_alice,
                                                      direct_bob):
        create(direct_vm, pd, direct_alice)
        at(direct_vm, minutes=2)
        create(direct_vm, pd, direct_bob)
        mine = pd.subscriptions_of_subscriber(hexaddr(direct_alice))
        assert [s["id"] for s in mine] == [1]
        assert pd.subscriptions_of_subscriber(OTHER) == []
        by_provider = pd.subscriptions_of_provider(PROVIDER)
        assert [s["id"] for s in by_provider] == [1, 2]
        assert pd.subscriptions_of_provider(OTHER) == []

    def test_period_history_newest_first(self, direct_vm, pd, direct_alice):
        sid = create(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        serve_atom(direct_vm, body=ATOM_DELIVERY_P1)
        check_with(direct_vm, pd, sid, 1)
        at(direct_vm, days=14)
        serve_atom(direct_vm, body=ATOM_DELIVERY_P2)
        check_with(direct_vm, pd, sid, 2)
        hist = pd.get_period_history(sid)
        assert len(hist) == 2 and hist[0]["n"] == 2 and hist[1]["n"] == 1
        assert hist[0]["period"] == 2 and hist[0]["outcome"] == "DELIVERED"
        assert hist[0]["paid"] == 10 * GEN and hist[1]["period"] == 1

    def test_check_source_url(self, pd):
        r = pd.check_source_url(ATOM_URL, "atom")
        assert r == {"url": ATOM_URL, "kind": "atom", "ok": True, "error": ""}
        assert pd.check_source_url(ATOM_URL, "rss")["ok"] is False
        assert pd.check_source_url("http://example.com/delivery.atom", "atom")["ok"] is False
        assert pd.check_source_url("https://localhost/x.atom", "atom")["ok"] is False

    def test_stats(self, direct_vm, pd, direct_alice, direct_bob):
        create(direct_vm, pd, direct_alice)
        at(direct_vm, days=7)
        serve_atom(direct_vm, body=ATOM_DELIVERY_P1)
        check_with(direct_vm, pd, 1, 1)
        at(direct_vm, days=7, minutes=2)
        create(direct_vm, pd, direct_bob)
        s = pd.get_stats()
        assert s["subscriptions"] == 2 and s["checks"] == 1 and s["checks_delivered"] == 1
        assert s["checks_not_delivered"] == 0 and s["checks_unreadable"] == 0
        assert s["periods_paid"] == 1 and s["periods_unpaid"] == 0
        assert s["locked_balance"] == 50 * GEN  # 20 GEN left on #1 + 30 GEN on #2
        assert s["by_status"] == {"ACTIVE": 2}
