import json
import os
import sys
from decimal import Decimal

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import audit_chain
import reconciler
import reconciliation_handler as h

LEDGER = [
    {"tx_id": "T1", "amount": "100.00", "currency": "TRY", "status": "SETTLED"},
    {"tx_id": "T2", "amount": "250.10", "currency": "TRY", "status": "SETTLED"},
    {"tx_id": "T3", "amount": "75.00", "currency": "TRY", "status": "SETTLED"},
]
BANK = [
    {"tx_id": "T1", "amount": "100.00", "currency": "TRY", "bank_ref": "B1"},
    {"tx_id": "T2", "amount": "250.00", "currency": "TRY", "bank_ref": "B2"},
    {"tx_id": "T9", "amount": "40.00", "currency": "TRY", "bank_ref": "B9"},
]


def by_id(details):
    return {d["tx_id"]: d for d in details}


def test_classification():
    s, d = reconciler.reconcile(LEDGER, BANK)
    m = by_id(d)
    assert m["T1"]["classification"] == "MATCHED"
    assert m["T2"]["classification"] == "AMOUNT_MISMATCH"
    assert m["T3"]["classification"] == "MISSING_IN_BANK"
    assert m["T9"]["classification"] == "ORPHAN_IN_BANK"
    assert s["matched_count"] == 1 and s["discrepancy_count"] == 3


def test_delta_and_totals():
    s, d = reconciler.reconcile(LEDGER, BANK)
    assert by_id(d)["T2"]["delta"] == "-0.10"
    assert s["total_internal"] == "425.10"
    assert s["total_bank"] == "390.00"
    assert s["net_variance"] == "-35.10"


def test_decimal_precision_no_float_error():
    s, d = reconciler.reconcile(
        [{"tx_id": "A", "amount": 0.1}, {"tx_id": "B", "amount": 0.2}],
        [{"tx_id": "C", "amount": 0.3}])
    assert s["total_internal"] == "0.30" and s["net_variance"] == "0.00"


def test_round_half_up():
    assert reconciler.to_money("1.005") == Decimal("1.01")
    assert reconciler.to_money("2.675") == Decimal("2.68")
    s, d = reconciler.reconcile([{"tx_id": "A", "amount": "10.004"}], [{"tx_id": "A", "amount": "10.00"}])
    assert d[0]["classification"] == "MATCHED"


@pytest.mark.parametrize("bad", ["abc", None, "NaN", True])
def test_invalid_amount(bad):
    with pytest.raises(reconciler.ValidationError):
        reconciler.to_money(bad)


def test_duplicate_and_missing_txid():
    with pytest.raises(reconciler.ValidationError):
        reconciler.reconcile([{"tx_id": "A", "amount": 1}, {"tx_id": "A", "amount": 1}], [])
    with pytest.raises(reconciler.ValidationError):
        reconciler.reconcile([{"amount": 1}], [])


def make_chain(n=3):
    chain, prev = [], None
    for i in range(n):
        prev = audit_chain.build_record(prev, "T", f"2026-12-13T00:00:0{i}Z", {"i": i})
        chain.append(prev)
    return chain


def test_chain_genesis_and_valid():
    c = make_chain()
    assert c[0]["prev_hash"] == "GENESIS"
    assert c[1]["prev_hash"] == c[0]["record_hash"]
    v = audit_chain.verify_chain(c)
    assert v == {"valid": True, "checked_records": 3, "chain_head_hash": c[-1]["record_hash"], "broken_at": None}


def test_chain_empty():
    v = audit_chain.verify_chain([])
    assert v["valid"] and v["chain_head_hash"] == "GENESIS" and v["checked_records"] == 0


def test_chain_tamper_detected():
    c = make_chain()
    c[1]["payload"] = audit_chain.canonical({"i": 999})
    v = audit_chain.verify_chain(c)
    assert not v["valid"] and v["broken_at"] == 2


def test_chain_deletion_detected():
    c = make_chain()
    del c[1]
    assert not audit_chain.verify_chain(c)["valid"]


# ---- Handler testleri (sahte DynamoDB/S3) ----
class FakeTable:
    def __init__(self):
        self.items = {}

    def put_item(self, Item, ConditionExpression=None):
        k = (Item["PK"], Item["SK"])
        if ConditionExpression and k in self.items:
            raise Exception("ConditionalCheckFailedException")
        self.items[k] = Item

    def query(self, KeyConditionExpression=None, ScanIndexForward=True, Limit=None, **kw):
        pk = KeyConditionExpression._values[1]
        its = sorted((v for (p, s), v in self.items.items() if p == pk), key=lambda x: x["SK"],
                     reverse=not ScanIndexForward)
        return {"Items": its[:Limit] if Limit else its}


class FakeS3:
    def __init__(self):
        self.objects = {}

    def put_object(self, Bucket, Key, Body, ContentType=None):
        self.objects[(Bucket, Key)] = Body


@pytest.fixture
def env(monkeypatch):
    t, s3 = FakeTable(), FakeS3()
    monkeypatch.setitem(h._resources, "table", t)
    monkeypatch.setitem(h._resources, "s3", s3)
    monkeypatch.setenv("TABLE_NAME", "tbl")
    monkeypatch.setenv("BUCKET_NAME", "bkt")
    return t, s3


def ev(method, path, body=None):
    return {"requestContext": {"http": {"method": method}}, "rawPath": path,
            "body": json.dumps(body) if body is not None else None}


def test_options():
    r = h.lambda_handler(ev("OPTIONS", "/reconcile"))
    assert r["statusCode"] == 200 and r["body"] == ""


def test_reconcile_end_to_end(env):
    t, s3 = env
    r = h.lambda_handler(ev("POST", "/reconcile", {
        "settlement_date": "2026-12-13", "internal_ledger": LEDGER, "bank_statement": BANK}))
    assert r["statusCode"] == 200
    body = json.loads(r["body"])
    assert body["summary"]["discrepancy_count"] == 3
    assert ("bkt", f"reports/2026-12-13/{body['run_id']}.json") in s3.objects
    runs = json.loads(h.lambda_handler(ev("GET", "/runs"))["body"])
    assert runs["count"] == 1 and runs["runs"][0]["run_id"] == body["run_id"]


def test_resolve_and_verify_chain(env):
    t, _ = env
    h.lambda_handler(ev("POST", "/reconcile", {
        "settlement_date": "2026-12-13", "internal_ledger": LEDGER, "bank_statement": BANK}))
    r = h.lambda_handler(ev("POST", "/audit/resolve", {"run_id": "x", "tx_id": "T2", "resolution": "adjusted"}))
    assert r["statusCode"] == 200
    v = json.loads(h.lambda_handler(ev("GET", "/audit/verify"))["body"])
    assert v["valid"] and v["checked_records"] == 2
    t.items[("AUDIT", "000000000002")]["payload"] = "{}"
    v = json.loads(h.lambda_handler(ev("GET", "/audit/verify"))["body"])
    assert not v["valid"]


def test_bad_requests(env):
    assert h.lambda_handler(ev("POST", "/reconcile", {"settlement_date": "bad"}))["statusCode"] == 400
    assert h.lambda_handler(ev("POST", "/audit/resolve", {}))["statusCode"] == 400
    assert h.lambda_handler(ev("GET", "/nope"))["statusCode"] == 404
    bad = {"requestContext": {"http": {"method": "POST"}}, "rawPath": "/reconcile", "body": "{"}
    assert h.lambda_handler(bad)["statusCode"] == 400
