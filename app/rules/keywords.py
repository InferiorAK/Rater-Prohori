"""The keyword table as data: one source of truth for prompt, lint and features.

Rule Language section 2. Feature names must exist here and in features/registry.py.
"""
from __future__ import annotations

EVENT_TYPES = {
    "LOGIN", "DEVICE_CHANGE", "SIM_SWAP", "PASSWORD_RESET", "BENEFICIARY_ADD",
    "TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "SALARY_CREDIT",
    "REMITTANCE_IN", "ANALYST_VERDICT",
}

# Built-in facts and their JSON types.
BUILTIN_FACTS: dict[str, str] = {
    "account.balance": "integer",
    "txn.hour": "integer",
    "txn.geo_is_home": "boolean",
    "txn.amount_pct_of_monthly_avg": "integer",
    "counterparty.is_new": "boolean",
    "counterparty.first_seen_days": "integer",
    "counterparty.confirmed_fraud": "boolean",
    "counterparty.mins_since_beneficiary_add": "integer",
}

# Explicitly listed features (the parametrised families are expanded below).
_FEATURES: dict[str, str] = {
    "f.agents_90m": "integer",
    "f.bills_20m": "integer",
    "f.card_30m": "integer",
    "f.card_cnt_5m": "integer",
    "f.card_count_10m": "integer",
    "f.card_max_120m": "integer",
    "f.card_max_30m": "integer",
    "f.card_txn_15m": "integer",
    "f.cash_count_60m": "integer",
    "f.cash_max_45m": "integer",
    "f.cashouts_10m": "integer",
    "f.cp_senders_30m": "integer",
    "f.cust_amt_60m": "integer",
    "f.dev_big_60m": "integer",
    "f.dev_fail_30m": "integer",
    "f.dev_people_60m": "integer",
    "f.devices_60m": "integer",
    "f.failed_25m": "integer",
    "f.last_memo": "string",
    "f.last_out_memo": "string",
    "f.last_reset_method": "string",
    "f.mins_since_device_change": "integer",
    "f.mins_since_fail": "integer",
    "f.mins_since_login": "integer",
    "f.mins_since_out": "integer",
    "f.mins_since_reset": "integer",
    "f.mins_since_sim_swap": "integer",
    "f.new_device": "string",
    "f.out_cnt_60m": "integer",
    "f.out_new_sum_90m": "integer",
    "f.out_sum_30m_inc": "integer",
    "f.payers_60m": "integer",
    "f.senders_15m": "integer",
    "f.senders_to_cp_60m": "integer",
    "f.small_card_10m": "integer",
    "f.tr_max_60m": "integer",
}

for _n in (10, 15, 20, 25, 30):
    _FEATURES[f"f.out_count_{_n}m"] = "integer"
for _n in (15, 30, 60, 90):
    _FEATURES[f"f.out_sum_{_n}m"] = "integer"
for _n in (20, 30, 45, 60):
    _FEATURES[f"f.failed_logins_{_n}m"] = "integer"

FEATURES: dict[str, str] = dict(sorted(_FEATURES.items()))
KNOWN_FACTS = set(FEATURES) | set(BUILTIN_FACTS)

# Every event.* field the table names.
EVENT_FIELDS = {
    "event.type", "event.amount", "event.account_id", "event.customer.id",
    "event.customer.segment", "event.customer.age_band",
    "event.customer.account_age_days", "event.customer.last_active_days",
    "event.customer.avg_monthly_out", "event.customer.home_geo",
    "event.geo", "event.device_id", "event.rail", "event.memo",
    "event.counterparty.account_id", "event.counterparty.bank",
    "event.counterparty.name", "event.counterparty.first_seen",
    "event.agent_id", "event.card_id", "event.merchant.id",
    "event.merchant.category", "event.merchant.country", "event.entry_mode",
    "event.biller_category", "event.source", "event.source_country",
    "event.success", "event.old_device_id", "event.new_device_id",
    "event.method", "event.beneficiary.account_id", "event.beneficiary.bank",
    "event.beneficiary.name", "event.ref_seq", "event.verdict",
}
