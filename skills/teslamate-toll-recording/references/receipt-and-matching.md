# Receipt and Matching Notes

## Evidence template

```text
amount_cny:
receipt_date:
receipt_time:
vehicle_plate:
entry_name:
entry_at:
exit_name:
exit_at:
payment_method:
payment_status:
transaction_ref:
source_kind: screenshot | text
```

## Matching rules

- Use the receipt's passage interval to constrain the TeslaMate candidate search; the bank payment timestamp may be later than the exit.
- Match direction, date, entry/exit names, and drive chronology together. A same-day drive is not sufficient by itself.
- When the receipt covers a stop or a split TeslaMate recording, include the contiguous drive IDs that overlap the toll interval and document why.
- Keep separate receipts as separate expenses even when they belong to one road trip.
- If exact station names differ from TeslaMate's reverse-geocoded labels, preserve the receipt names and retain the TeslaMate labels as matching context rather than overwriting either one.

## User-facing confirmation shape

`已识别：¥<amount>，<entry> → <exit>，<date/time>。已匹配 TeslaMate 行程 <route>。写入结果：<已写入/待审批/未写入及原因>。`

Never say “已记录” unless the write response confirms persistence with `write_performed=true` and an audit/expense identifier.
