# PayHoppa Gün Sonu Mutabakat ve Denetim İzi Motoru

**PayHoppa Ödeme Kuruluşu A.Ş.** için gün sonu finansal mutabakat, kriptografik (SHA-256) denetim izi ve raporlama motoru.

## 1. Proje Özeti ve İş Problemi

Ödeme kuruluşları her gün dahili işlem defterini banka/POS ekstreleriyle karşılaştırmak zorundadır. Elle yapılan karşılaştırma yavaştır, hataya açıktır ve sonradan değiştirilebilir.

| İhtiyaç | Çözüm |
|---|---|
| Kuruş hassasiyetinde mutabakat | `decimal.Decimal` ve `ROUND_HALF_UP`; float kullanılmaz |
| Farkların sınıflandırılması | Her işlem 4 sınıftan birine atanır |
| Değiştirilemez (tamper-evident) denetim izi | `GENESIS` tabanlı SHA-256 hash zinciri |
| Raporların saklanması | Her çalıştırma S3'e JSON olarak arşivlenir |
| Canlı izleme | Yeşil/krem kurumsal kontrol paneli |

## 2. Sistem Mimarisi ve AWS Altyapısı

Tüm kaynaklar `eu-central-1` bölgesinde, Always Free sınırları içinde çalışır. Dağıtım AWS SAM ile yapılır; API Gateway kullanılmaz.

| Bileşen | Teknoloji | Açıklama |
|---|---|---|
| Hesaplama | AWS Lambda (Python 3.12) + Function URL | `ReconciliationFunction`; `AuthType: NONE`, CORS Function URL üzerinde tanımlıdır |
| Veri | Amazon DynamoDB (`ReconciliationTable`) | Single-Table Design; `PK`/`SK` String; Provisioned 5 RCU / 5 WCU (Always Free) |
| Arşiv | Amazon S3 (`ReportArchiveBucket`) | AES256 şifreli, public erişime kapalı; yol: `reports/{settlement_date}/{run_id}.json` |
| Arayüz | `frontend/index.html`, `frontend/app.js` | Yeşil/krem kurumsal panel: özet kartları, uyuşmazlık tablosu, zincir doğrulama |
| Altyapı | AWS SAM (`infrastructure/template.yaml`) | Çıktılar: `ReconciliationApiUrl`, `TableName`, `ReportBucketName` |

**DynamoDB kayıt düzeni**

| `PK` | `SK` | İçerik |
|---|---|---|
| `RUN` | `{created_at}#{run_id}` | Mutabakat özeti ve detayları |
| `AUDIT` | `{seq}` (12 haneli) | Denetim zinciri kaydı |

**Mutabakat akışı**

1. İstemci `POST /reconcile` ile defter ve ekstreyi gönderir.
2. Motor tutarları `Decimal` ile karşılaştırır ve sınıflandırır.
3. Rapor S3'e arşivlenir.
4. Özet ve detaylar DynamoDB'ye yazılır.
5. Zincire yeni bir `RECONCILIATION_RUN` kaydı eklenir.

## 3. Mutabakat Kuralları ve SHA-256 Denetim Zinciri

**Sınıflandırma**

| Sınıf | Koşul | `delta` |
|---|---|---|
| `MATCHED` | `tx_id` iki tarafta var ve tutarlar birebir aynı | `0.00` |
| `AMOUNT_MISMATCH` | `tx_id` iki tarafta var, tutarlar farklı | banka − defter |
| `MISSING_IN_BANK` | Defterde var, ekstrede yok | −defter tutarı |
| `ORPHAN_IN_BANK` | Ekstrede var, defterde yok | +banka tutarı |

Tutarlar `ROUND_HALF_UP` ile 0,01 hassasiyetine yuvarlanır (ör. `1.005` → `1.01`). Geçersiz tutar, eksik veya tekrarlanan `tx_id` için `400` döner.

**Özet alanları:** `total_internal`, `total_bank`, `net_variance` (banka − defter), `matched_count`, `discrepancy_count`.

**Denetim zinciri**

| Kural | Açıklama |
|---|---|
| Başlangıç | İlk kaydın `prev_hash` değeri `GENESIS`'tir |
| Kayıt özeti | `SHA-256(prev_hash \| seq \| record_type \| timestamp \| payload)` |
| Kayıt türleri | `RECONCILIATION_RUN`, `MANUAL_RESOLUTION` |
| Doğrulama | Tüm zincir baştan yeniden hesaplanır; sıra, `prev_hash` ve `record_hash` kontrol edilir |
| Sonuç | Değişiklik, silme veya sıra bozulması `valid: false` ve `broken_at` ile bildirilir |
| Eşzamanlılık | Koşullu yazma (`attribute_not_exists`) ve yeniden deneme |

## 4. API Uç Noktaları

| Yöntem | Yol | İstek gövdesi | Başarılı yanıt (`200`) |
|---|---|---|---|
| `POST` | `/reconcile` | `settlement_date` (`YYYY-MM-DD`), `internal_ledger[]` (`tx_id`, `amount`, `currency`, `status`), `bank_statement[]` (`tx_id`, `amount`, `currency`, `bank_ref`) | `run_id`, `summary`, `details[]`, `report_key`, `audit_record_hash` |
| `POST` | `/audit/resolve` | `run_id`, `tx_id`, `resolution` (zorunlu); `resolved_by`, `note` (isteğe bağlı) | `seq`, `record_hash`, `prev_hash` |
| `GET` | `/audit/verify` | — | `valid`, `checked_records`, `chain_head_hash`, `broken_at` |
| `GET` | `/runs` | — | `runs[]` (en yeni önce, en çok 50) ve `count` |
| `OPTIONS` | herhangi | — | Boş gövde ve `200` (preflight'ı Function URL karşılar) |

Hata yanıtları: `400` (doğrulama/JSON), `404` (bilinmeyen yol), `500` (sunucu hatası).

## 5. Canlı Ortam ve Doğrulama Kanıtları

**Canlı Function URL:** `https://vi4vc5ddjpvftvwo7hr2yvzexy0itfma.lambda-url.eu-central-1.on.aws`

Örnek gün sonu senaryosu (6 defter, 6 ekstre kaydı) canlı ortamda `POST /reconcile` ile çalıştırılmıştır.

| Ölçüt | Sonuç |
|---|---|
| Toplam defter tutarı | ₺5.588,00 |
| Toplam banka tutarı | ₺5.523,15 |
| Net sapma | ₺-64,85 |
| Eşleşen / uyuşmazlık | 4 / 3 |
| S3 arşivi | `reports/2026-12-13/{run_id}.json` nesnesi oluştu |
| `GET /audit/verify` | `valid: true`; panelde **ZİNCİR DOĞRULANDI** |
| `OPTIONS /reconcile` | `200`; CORS başlıkları tekil |

Senaryodaki farklar:

| İşlem | Sınıf | Fark |
|---|---|---|
| `POS-1003` | `AMOUNT_MISMATCH` | ₺-0,50 |
| `POS-1004` | `MISSING_IN_BANK` | ₺-212,35 |
| `BNK-ORPH-9` | `ORPHAN_IN_BANK` | ₺+148,00 |

## 6. Kurulum ve Çalıştırma

```bash
# Birim testleri
pip install pytest boto3
python -m pytest backend/tests -q

# Şablon doğrulama, derleme ve dağıtım
sam validate -t infrastructure/template.yaml --region eu-central-1
sam build -t infrastructure/template.yaml --use-container
sam deploy --stack-name payhoppa-reconciliation-stack --region eu-central-1 \
  --capabilities CAPABILITY_IAM --resolve-s3 --no-confirm-changeset
```

Arayüz için `frontend/` klasörünü statik olarak sunmak yeterlidir (ör. `python -m http.server 8083`). Bağlantı kutusu canlı Function URL ile otomatik dolar; `?api=` parametresiyle değiştirilebilir.

## 7. Proje Yapısı

| Yol | Görev |
|---|---|
| `infrastructure/template.yaml` | AWS SAM şablonu |
| `backend/src/reconciler.py` | Decimal tabanlı mutabakat motoru |
| `backend/src/audit_chain.py` | SHA-256 denetim zinciri |
| `backend/src/reconciliation_handler.py` | Lambda Function URL işleyicisi |
| `backend/tests/test_reconciliation.py` | pytest birim testleri |
| `frontend/index.html`, `frontend/app.js` | Kontrol paneli |
