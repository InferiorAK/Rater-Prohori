"""Declarative feature registry (Rule Language section 2).

One generic evaluator in compute.py runs all of these; do not add 45 functions.
A window that is not listed here is undefined and therefore reads as missing.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

OUT_TYPES = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}


def _amount_ge_10000(event: dict) -> bool:
    amount = event.get("amount")
    return isinstance(amount, int) and not isinstance(amount, bool) and amount >= 10000


def _amount_le_100(event: dict) -> bool:
    amount = event.get("amount")
    return isinstance(amount, int) and not isinstance(amount, bool) and amount <= 100


def _failed_login(event: dict) -> bool:
    return event.get("success") is False


def _successful_login(event: dict) -> bool:
    return event.get("success") is True


def _first_seen_missing(event: dict) -> bool:
    cp = event.get("counterparty")
    return not isinstance(cp, dict) or cp.get("first_seen") is None


@dataclass(frozen=True)
class Feature:
    name: str
    kinds: set[str]
    key: str
    window_min: int | None
    include_current: bool
    agg: str
    field: str | None = None
    where: Callable[[dict], bool] | None = None


FEATURES: dict[str, Feature] = {}


def _add(name: str, kinds: set[str], key: str, window: int | None,
         include_current: bool, agg: str, field: str | None = None,
         where: Callable[[dict], bool] | None = None) -> None:
    FEATURES[name] = Feature(name, kinds, key, window, include_current, agg, field, where)


_add("f.agents_90m", {"MFS_CASHOUT"}, "account_id", 90, True, "distinct", "agent_id")
_add("f.bills_20m", {"BILL_PAY"}, "account_id", 20, False, "count")
_add("f.card_30m", {"CARD_TXN"}, "card_id", 30, False, "count")
_add("f.card_cnt_5m", {"CARD_TXN"}, "card_id", 5, False, "count")
_add("f.card_count_10m", {"CARD_TXN"}, "card_id", 10, False, "count")
_add("f.card_max_120m", {"CARD_TXN"}, "card_id", 120, True, "max", "amount")
_add("f.card_max_30m", {"CARD_TXN"}, "card_id", 30, False, "max", "amount")
_add("f.card_txn_15m", {"CARD_TXN"}, "card_id", 15, False, "count")
_add("f.cash_count_60m", {"MFS_CASHOUT"}, "customer.id", 60, False, "count")
_add("f.cash_max_45m", {"MFS_CASHOUT"}, "account_id", 45, False, "max", "amount")
_add("f.cashouts_10m", {"MFS_CASHOUT"}, "account_id", 10, False, "count")
_add("f.cp_senders_30m", {"TRANSFER"}, "counterparty.account_id", 30, True,
     "distinct", "account_id")
_add("f.cust_amt_60m", {"TRANSFER", "LOGIN"}, "customer.id", 60, False, "sum", "amount")
_add("f.dev_big_60m", {"TRANSFER", "MFS_CASHOUT"}, "device_id", 60, False, "count",
     where=_amount_ge_10000)
_add("f.dev_fail_30m", {"LOGIN"}, "device_id", 30, False, "count", where=_failed_login)
_add("f.dev_people_60m", {"LOGIN", "TRANSFER"}, "device_id", 60, False,
     "distinct", "customer.id")
_add("f.devices_60m", {"LOGIN"}, "customer.id", 60, False, "distinct", "device_id")
_add("f.failed_25m", {"LOGIN"}, "customer.id", 25, False, "count", where=_failed_login)
for _n in (20, 30, 45, 60):
    _add(f"f.failed_logins_{_n}m", {"LOGIN"}, "customer.id", _n, False, "count",
         where=_failed_login)
_add("f.last_memo", {"TRANSFER"}, "account_id", None, False, "latest_value", "memo")
_add("f.last_out_memo", {"TRANSFER", "MFS_CASHOUT"}, "account_id", None, False,
     "latest_value", "memo")
_add("f.last_reset_method", {"PASSWORD_RESET"}, "customer.id", None, False,
     "latest_value", "method")
_add("f.mins_since_device_change", {"DEVICE_CHANGE"}, "customer.id", None, False, "mins_since")
_add("f.mins_since_fail", {"LOGIN"}, "customer.id", None, False, "mins_since",
     where=_failed_login)
_add("f.mins_since_login", {"LOGIN"}, "customer.id", None, False, "mins_since",
     where=_successful_login)
_add("f.mins_since_out", OUT_TYPES, "account_id", None, False, "mins_since")
_add("f.mins_since_reset", {"PASSWORD_RESET"}, "customer.id", None, False, "mins_since")
_add("f.mins_since_sim_swap", {"SIM_SWAP"}, "customer.id", None, False, "mins_since")
_add("f.new_device", {"DEVICE_CHANGE"}, "customer.id", None, False,
     "latest_value", "new_device_id")
_add("f.out_cnt_60m", OUT_TYPES, "account_id", 60, False, "count")
for _n in (10, 15, 20, 25, 30):
    _add(f"f.out_count_{_n}m", OUT_TYPES, "account_id", _n, False, "count")
_add("f.out_new_sum_90m", {"TRANSFER"}, "account_id", 90, False, "sum", "amount",
     where=_first_seen_missing)
_add("f.out_sum_30m_inc", OUT_TYPES, "account_id", 30, True, "sum", "amount")
for _n in (15, 30, 60, 90):
    _add(f"f.out_sum_{_n}m", OUT_TYPES, "account_id", _n, False, "sum", "amount")
_add("f.payers_60m", {"TRANSFER"}, "counterparty.account_id", 60, False,
     "distinct", "account_id")
_add("f.senders_15m", {"TRANSFER"}, "counterparty.account_id", 15, True,
     "distinct", "account_id")
_add("f.senders_to_cp_60m", {"TRANSFER"}, "counterparty.account_id", 60, True,
     "distinct", "account_id")
_add("f.small_card_10m", {"CARD_TXN"}, "card_id", 10, False, "count",
     where=_amount_le_100)
_add("f.tr_max_60m", {"TRANSFER"}, "account_id", 60, False, "max", "amount")
