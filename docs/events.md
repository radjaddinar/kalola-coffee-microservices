# Katalog Event (versi skema 1)

Stream Redis: `kalola.events`  ·  Consumer group: `notification`

## Amplop (semua event)

```json
{
  "event_id": "1b0c6c0e-9b0f-4d5e-9a57-0d7c1f6b8a21",
  "event_type": "OrderConfirmed",
  "version": 1,
  "timestamp": "2026-12-01T10:00:05+00:00",
  "source": "order",
  "trace_id": "a669dc5a9eb345878b8fa8692db58961",
  "data": { "order_id": "ORD-FBFAB138", "customer_id": "pelanggan", "total": 81000, "payment_id": "PAY-1C2D3E4F5A" }
}
```

| event_type | Produsen | Field `data` | Konsumen |
|---|---|---|---|
| OrderCreated | Order (outbox) | order_id, customer_id, total, items[] | Notification |
| OrderConfirmed | Order (outbox) | order_id, customer_id, total, payment_id | Notification |
| OrderCancelled | Order (outbox) | order_id, reason | Notification |
| PaymentSucceeded | Payment | order_id, payment_id, amount | Notification |
| PaymentFailed | Payment | order_id, payment_id, amount, reason | Notification |
| PaymentRefunded | Payment | order_id, payment_id, amount | Notification |

## Aturan
- Konsumen wajib idempoten per `event_id` (Notification memakai UNIQUE constraint).
- Tolerant reader: konsumen mengabaikan field dan `event_type` yang tidak dikenal.
- Perubahan kompatibel (menambah field) tidak menaikkan `version`; menghapus/mengganti arti field menaikkan `version` dan kedua versi diterbitkan selama satu rilis.
- Urutan antar-produsen tidak dijamin; konsumen tidak boleh bergantung pada urutan.
