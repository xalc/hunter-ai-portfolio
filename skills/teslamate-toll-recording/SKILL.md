---
name: teslamate-toll-recording
description: Record Tesla tolls from receipts and match them to drives.
license: MIT
metadata:
  hermes:
    tags: [TeslaMate, tolls, ETC, travel-costs, screenshots, audit]
    related_skills: [teslamate-cost-recording]
---

# TeslaMate Highway-Toll Recording

Use this class-level workflow when the user asks to remember, record, audit, or attach an ETC/highway toll to a TeslaMate journey. This is distinct from charging-cost recording: a toll receipt is linked to a road journey, not a charging session.

## Core workflow

1. **Read the receipt as evidence.** Extract the paid toll amount, payment date/time, vehicle plate, entry station, exit station, payment method/status, and transaction reference when visible. Preserve the receipt's exact station names. Treat the payment time and the actual toll passage interval separately when the receipt shows both.
2. **Resolve the date and timezone.** Use the receipt's stated timezone or the MCP's configured timezone. Do not use the current date or image receive time as the toll date.
3. **Find TeslaMate journey candidates before writing.** Query the toll-journey matcher using a narrow time range around the receipt's entry/exit and station hints. The candidate must agree with the receipt's date, direction, stations (or a clearly documented naming variant), and drive chronology. If multiple candidates remain, ask the user to choose; never silently attach the toll to the whole day merely because it is the only visible trip.
4. **Keep costs separate.** If several receipts belong to the same road trip, create separate toll expenses. Do not merge tolls with charging costs, fuel, parking, or prepaid/refund amounts. Record the actual paid toll total shown on the receipt.
5. **Prepare the exact change.** Use the current toll-expense change tool with operation `upsert`, amount in CNY to two decimals, occurred-at timestamp, exact entry/exit names, provider (`etc` for ETC), linked TeslaMate drive IDs, `source_kind=screenshot` or `text`, and a concise source summary. Do not expose transaction references or approval payloads to the user unless requested.
6. **Respect approval and verify the write.** Toll changes are side effects. Let the configured host approval flow handle confirmation. Report a successful record only when the tool response explicitly contains `write_performed=true` and a durable expense/audit identifier. If the service is unavailable or the write is pending, say it remains unrecorded/pending and retain the fully verified proposal details for retry.

## User-facing style

Lead with the amount and matched route. Keep the response short: one compact receipt summary, then whether the record was written. If the user sends another receipt after an earlier one, explicitly label it as a separate expense and restate its date so receipts cannot be conflated.

## Pitfalls

- “记一下高速费用” is not enough to invent an amount; request the receipt or exact paid amount.
- A receipt dated on a previous day must not be attached to today's drive.
- Station names may differ slightly between the receipt and TeslaMate labels; preserve receipt evidence and use only the location precision returned by the configured MCP privacy mode.
- A successful API response or an approval request is not proof of persistence. Verify `write_performed=true` before claiming completion.
- Do not retry a failing write in a tight loop; diagnose the service state or report the blocker after the configured retry policy.

## Verification checklist

- [ ] Receipt amount and date/time transcribed from the image.
- [ ] Entry and exit station names preserved.
- [ ] Correct TeslaMate date, direction, and drive IDs matched.
- [ ] Existing toll duplicates checked or tool duplicate warning reviewed.
- [ ] Approval/write result checked.
- [ ] User told clearly whether the record was actually written.

## References

See `references/receipt-and-matching.md` for a compact evidence template and matching notes.
