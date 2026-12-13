"""SHA-256 ile baglanmis degistirilemez denetim zinciri."""
import hashlib
import json

GENESIS = "GENESIS"


def canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_hash(prev_hash, seq, record_type, timestamp, payload_json):
    data = "|".join([prev_hash, str(seq), record_type, timestamp, payload_json])
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def build_record(prev_record, record_type, timestamp, payload):
    """Zincirdeki bir sonraki kaydi uretir. prev_record None ise GENESIS'ten baslar."""
    prev_hash = prev_record["record_hash"] if prev_record else GENESIS
    seq = (int(prev_record["seq"]) + 1) if prev_record else 1
    payload_json = canonical(payload)
    return {
        "seq": seq,
        "record_type": record_type,
        "timestamp": timestamp,
        "payload": payload_json,
        "prev_hash": prev_hash,
        "record_hash": compute_hash(prev_hash, seq, record_type, timestamp, payload_json),
    }


def verify_chain(records):
    """Tum zinciri bastan hesaplar. {'valid','checked_records','chain_head_hash','broken_at'} dondurur."""
    prev_hash = GENESIS
    checked = 0
    for idx, r in enumerate(records, start=1):
        expected = compute_hash(prev_hash, r["seq"], r["record_type"], r["timestamp"], r["payload"])
        if int(r["seq"]) != idx or r["prev_hash"] != prev_hash or r["record_hash"] != expected:
            return {"valid": False, "checked_records": checked,
                    "chain_head_hash": prev_hash, "broken_at": idx}
        prev_hash = r["record_hash"]
        checked += 1
    return {"valid": True, "checked_records": checked, "chain_head_hash": prev_hash, "broken_at": None}
