import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

GENVM_VERSION = "v0.2.16"  # matches the contract header
ROOT = Path(__file__).resolve().parents[2]
CONTRACT = str(ROOT / "contracts" / "proof_delivery_subscription.py")
FIXTURES = ROOT / "tests" / "fixtures"

# Subscription start is the warp base: period_days=7, so period 1 is
# [2026-12-07, 2026-12-14) and period 2 is [2026-12-14, 2026-12-21).
NOW = "2026-12-07T00:00:00Z"
GEN = 10 ** 18

ATOM_URL = "https://example.com/delivery.atom"
ATOM_RE = r"example\.com/delivery\.atom"
PAGE_URL = "https://example.com/delivery-page"
PAGE_RE = r"example\.com/delivery-page"

DESC = "weekly progress report"  # canonical deliverable token: "progress"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


ATOM_REAL = fixture("github_gosof32_atom.xml")
ATOM_DELIVERY_P1 = fixture("atom_delivery_p1.xml")
ATOM_DELIVERY_P2 = fixture("atom_delivery_p2.xml")
ATOM_BOUNDARY = fixture("atom_boundary.xml")
ATOM_NO_DELIVERY = fixture("atom_no_delivery.xml")
ATOM_NO_ENTRIES = fixture("atom_no_entries.xml")
ATOM_FUTURE = fixture("atom_future_date.xml")
ATOM_BAD_DATES = fixture("atom_bad_dates.xml")
PAGE_DELIVERY = fixture("delivery_page.txt")
PAGE_NO_DELIVERY = fixture("no_delivery_page.txt")

# Mocked LLM answers for the synthetic page fixtures: quotes copied verbatim from
# the page they belong to.
LLM_DELIVERED = {"delivered": True,
                 "quote": "Acme shipped the weekly progress report on 10 December 2026."}
LLM_NOT_DELIVERED = {"delivered": False,
                     "quote": "No progress report was published for the week of 10 December 2026."}
LLM_TOKEN_ONLY = {"delivered": True, "quote": "The weekly progress report is live."}
LLM_MISSING_REF = {"delivered": True, "quote": "Acme posted an update on 20 December 2026."}


def hexaddr(a) -> str:
    return (a.as_hex if hasattr(a, "as_hex") else str(a)).lower()


def create_args(provider=None, amount=10 * GEN, days=7, url=ATOM_URL, kind="atom", desc=DESC):
    # NB: `provider if provider is not None` — a plain `or` would swallow "" (a
    # falsy value the validation tests must actually reach the contract).
    return dict(provider=provider if provider is not None else ("0x" + "33" * 20),
                amount_per_period=amount,
                period_days=days, source_url=url, source_kind=kind, deliverable_desc=desc)


def serve_atom(vm, body=ATOM_DELIVERY_P1, status=200, clear=True):
    """Mock the Atom feed fetch. body=None and status=200 means: no mock (fetch fails)."""
    if clear:
        vm.clear_mocks()
    if body is not None or status != 200:
        vm.mock_web(ATOM_RE, {"status": status, "body": body})


def serve_page(vm, body=PAGE_DELIVERY, llm=None, clear=True):
    """Mock the text page render + the LLM answer for it."""
    if clear:
        vm.clear_mocks()
    vm.mock_web(PAGE_RE, {"status": 200, "body": body})
    if llm is not None:
        vm.mock_llm(r"PROOF OF DELIVERY", llm if isinstance(llm, str) else json.dumps(llm))


def at(vm, minutes=0, hours=0, days=0, base=NOW):
    t = datetime.fromisoformat(base.replace("Z", "+00:00")) + timedelta(minutes=minutes, hours=hours,
                                                                         days=days)
    vm.warp(t.isoformat().replace("+00:00", "Z"))
    return t


def deploy(vm, direct_deploy):
    vm.check_pickling = True
    vm.warp(NOW)
    return direct_deploy(CONTRACT, sdk_version=GENVM_VERSION)


@pytest.fixture
def pd(direct_vm, direct_deploy):
    return deploy(direct_vm, direct_deploy)


@pytest.fixture
def module(pd):
    return sys.modules[type(pd).__module__]


def create(vm, pd, who, value=30 * GEN, **over):
    args = create_args(**over)
    with vm.prank(who):
        vm.value = value
        sid = pd.create_subscription(**args)
        vm.value = 0
    return sid


def as_(vm, who, fn, *args):
    with vm.prank(who):
        return fn(*args)


def check_with(vm, pd, sid, period, who=None):
    if who is None:
        return pd.check(sid, period)
    with vm.prank(who):
        return pd.check(sid, period)
