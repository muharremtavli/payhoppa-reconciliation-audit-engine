"""Mutabakat motoru: dahili defter ve banka ekstresini Decimal hassasiyetiyle karsilastirir."""
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

CENT = Decimal("0.01")


class ValidationError(ValueError):
    pass


def to_money(value):
    """Degeri kurus hassasiyetinde (ROUND_HALF_UP) Decimal'e cevirir. float kabul edilmez (str/int/Decimal)."""
    if isinstance(value, bool) or value is None:
        raise ValidationError(f"Gecersiz tutar: {value!r}")
    try:
        d = Decimal(str(value)) if not isinstance(value, Decimal) else value
    except (InvalidOperation, ValueError):
        raise ValidationError(f"Gecersiz tutar: {value!r}")
    if not d.is_finite():
        raise ValidationError(f"Gecersiz tutar: {value!r}")
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


def _index(rows, side):
    if not isinstance(rows, list):
        raise ValidationError(f"{side} bir liste olmali")
    out = {}
    for row in rows:
        if not isinstance(row, dict) or not row.get("tx_id"):
            raise ValidationError(f"{side}: tx_id zorunlu")
        tx_id = str(row["tx_id"])
        if tx_id in out:
            raise ValidationError(f"{side}: tekrarlanan tx_id {tx_id}")
        item = dict(row)
        item["tx_id"] = tx_id
        item["amount"] = to_money(row.get("amount"))
        out[tx_id] = item
    return out


def reconcile(internal_ledger, bank_statement):
    """Iki tarafi karsilastirir; (ozet, detaylar) dondurur. Tutarlar string olarak serilestirilir."""
    ledger = _index(internal_ledger, "internal_ledger")
    bank = _index(bank_statement, "bank_statement")
    details = []
    matched = 0

    for tx_id in sorted(ledger):
        l = ledger[tx_id]
        b = bank.get(tx_id)
        if b is None:
            details.append({
                "tx_id": tx_id, "classification": "MISSING_IN_BANK",
                "internal_amount": str(l["amount"]), "bank_amount": None,
                "delta": str(-l["amount"]), "currency": l.get("currency"),
                "status": l.get("status"), "bank_ref": None,
            })
        elif l["amount"] == b["amount"]:
            matched += 1
            details.append({
                "tx_id": tx_id, "classification": "MATCHED",
                "internal_amount": str(l["amount"]), "bank_amount": str(b["amount"]),
                "delta": "0.00", "currency": l.get("currency"),
                "status": l.get("status"), "bank_ref": b.get("bank_ref"),
            })
        else:
            details.append({
                "tx_id": tx_id, "classification": "AMOUNT_MISMATCH",
                "internal_amount": str(l["amount"]), "bank_amount": str(b["amount"]),
                "delta": str(b["amount"] - l["amount"]), "currency": l.get("currency"),
                "status": l.get("status"), "bank_ref": b.get("bank_ref"),
            })
    for tx_id in sorted(set(bank) - set(ledger)):
        b = bank[tx_id]
        details.append({
            "tx_id": tx_id, "classification": "ORPHAN_IN_BANK",
            "internal_amount": None, "bank_amount": str(b["amount"]),
            "delta": str(b["amount"]), "currency": b.get("currency"),
            "status": None, "bank_ref": b.get("bank_ref"),
        })

    total_internal = sum((r["amount"] for r in ledger.values()), Decimal("0.00"))
    total_bank = sum((r["amount"] for r in bank.values()), Decimal("0.00"))
    summary = {
        "total_internal": str(total_internal.quantize(CENT)),
        "total_bank": str(total_bank.quantize(CENT)),
        "net_variance": str((total_bank - total_internal).quantize(CENT)),
        "matched_count": matched,
        "discrepancy_count": len(details) - matched,
    }
    return summary, details
