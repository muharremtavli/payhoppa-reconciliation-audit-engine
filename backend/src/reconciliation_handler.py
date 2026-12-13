"""Lambda Function URL handler: /reconcile, /audit/resolve, /audit/verify, /runs."""
import json
import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import audit_chain
import reconciler

AUDIT_PK = "AUDIT"
RUN_PK = "RUN"
_resources = {}

# CORS basliklari Lambda Function URL (template.yaml Cors) tarafindan eklenir.
# Handler ayni basliklari tekrar dondurursa "duplicate Access-Control-Allow-Origin" olusur
# ve tarayici istegi "Failed to fetch" ile reddeder; bu yuzden burada eklenmez.
HEADERS = {"Content-Type": "application/json"}


def _table():
    if "table" not in _resources:
        import boto3
        _resources["table"] = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
    return _resources["table"]


def _s3():
    if "s3" not in _resources:
        import boto3
        _resources["s3"] = boto3.client("s3")
    return _resources["s3"]


def _resp(status, body=None):
    return {"statusCode": status, "headers": HEADERS,
            "body": "" if body is None else json.dumps(body, default=_json_default)}


def _json_default(o):
    if isinstance(o, Decimal):
        return int(o) if o == o.to_integral_value() else str(o)
    raise TypeError(type(o))


def _now():
    return datetime.now(timezone.utc).isoformat()


def _load_chain(table=None):
    table = table or _table()
    from boto3.dynamodb.conditions import Key
    items, kwargs = [], {"KeyConditionExpression": Key("PK").eq(AUDIT_PK), "ConsistentRead": True}
    while True:
        r = table.query(**kwargs)
        items.extend(r["Items"])
        if "LastEvaluatedKey" not in r:
            break
        kwargs["ExclusiveStartKey"] = r["LastEvaluatedKey"]
    records = []
    for it in items:
        it = dict(it)
        it["seq"] = int(it["seq"])
        records.append(it)
    return sorted(records, key=lambda r: r["seq"])


def append_audit(record_type, payload, retries=5):
    """Zincire kayit ekler; es zamanli yazimda kosullu put ile tekrar dener."""
    table = _table()
    for _ in range(retries):
        chain = _load_chain(table)
        rec = audit_chain.build_record(chain[-1] if chain else None, record_type, _now(), payload)
        item = dict(rec, PK=AUDIT_PK, SK=f"{rec['seq']:012d}")
        try:
            table.put_item(Item=item, ConditionExpression="attribute_not_exists(SK)")
            return rec
        except Exception as e:  # ConditionalCheckFailedException
            if "ConditionalCheckFailed" not in type(e).__name__ and "ConditionalCheckFailed" not in str(e):
                raise
    raise RuntimeError("Denetim zinciri yazilamadi (cakisma)")


def handle_reconcile(body):
    date = body.get("settlement_date")
    try:
        datetime.strptime(str(date), "%Y-%m-%d")
    except ValueError:
        raise reconciler.ValidationError("settlement_date YYYY-MM-DD olmali")
    summary, details = reconciler.reconcile(body.get("internal_ledger"), body.get("bank_statement"))
    run_id = uuid.uuid4().hex
    created = _now()
    report = {"run_id": run_id, "settlement_date": date, "created_at": created,
              "summary": summary, "details": details}
    key = f"reports/{date}/{run_id}.json"
    _s3().put_object(Bucket=os.environ["BUCKET_NAME"], Key=key,
                     Body=json.dumps(report).encode("utf-8"), ContentType="application/json")
    _table().put_item(Item={"PK": RUN_PK, "SK": f"{created}#{run_id}", "run_id": run_id,
                            "settlement_date": date, "created_at": created, "summary": summary,
                            "details": json.dumps(details), "report_key": key})
    audit = append_audit("RECONCILIATION_RUN", {
        "run_id": run_id, "settlement_date": date, "summary": summary,
        "report_key": key, "details_sha256": audit_chain.hashlib.sha256(
            audit_chain.canonical(details).encode()).hexdigest()})
    report["report_key"] = key
    report["audit_record_hash"] = audit["record_hash"]
    return 200, report


def handle_resolve(body):
    for f in ("run_id", "tx_id", "resolution"):
        if not body.get(f):
            raise reconciler.ValidationError(f"{f} zorunlu")
    payload = {"run_id": str(body["run_id"]), "tx_id": str(body["tx_id"]),
               "resolution": str(body["resolution"]), "resolved_by": str(body.get("resolved_by", "unknown")),
               "note": str(body.get("note", ""))}
    rec = append_audit("MANUAL_RESOLUTION", payload)
    return 200, {"seq": rec["seq"], "record_hash": rec["record_hash"], "prev_hash": rec["prev_hash"]}


def handle_verify():
    return 200, audit_chain.verify_chain(_load_chain())


def handle_runs():
    from boto3.dynamodb.conditions import Key
    r = _table().query(KeyConditionExpression=Key("PK").eq(RUN_PK), ScanIndexForward=False, Limit=50)
    runs = [{k: it[k] for k in ("run_id", "settlement_date", "created_at", "summary", "report_key")}
            for it in r["Items"]]
    return 200, {"runs": runs, "count": len(runs)}


def lambda_handler(event, context=None):
    http = (event.get("requestContext") or {}).get("http") or {}
    method = (http.get("method") or event.get("httpMethod") or "GET").upper()
    path = (event.get("rawPath") or event.get("path") or "/").rstrip("/") or "/"
    if method == "OPTIONS":
        return _resp(200)
    try:
        body = {}
        if method == "POST":
            raw = event.get("body") or "{}"
            if event.get("isBase64Encoded"):
                import base64
                raw = base64.b64decode(raw).decode("utf-8")
            try:
                body = json.loads(raw)
            except json.JSONDecodeError:
                return _resp(400, {"error": "Gecersiz JSON"})
            if not isinstance(body, dict):
                return _resp(400, {"error": "JSON nesnesi bekleniyor"})
        if method == "POST" and path == "/reconcile":
            return _resp(*handle_reconcile(body))
        if method == "POST" and path == "/audit/resolve":
            return _resp(*handle_resolve(body))
        if method == "GET" and path == "/audit/verify":
            return _resp(*handle_verify())
        if method == "GET" and path == "/runs":
            return _resp(*handle_runs())
        return _resp(404, {"error": "Bulunamadi"})
    except reconciler.ValidationError as e:
        return _resp(400, {"error": str(e)})
    except Exception as e:
        print(f"ERROR: {e!r}")
        return _resp(500, {"error": "Sunucu hatasi"})
