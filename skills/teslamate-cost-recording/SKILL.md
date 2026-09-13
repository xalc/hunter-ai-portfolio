---
name: teslamate-cost-recording
description: "Record and audit TeslaMate charging costs from user text or screenshots, matching each payment to the correct session and committing only after explicit confirmation."
license: MIT
metadata:
  hermes:
    tags: [TeslaMate, charging, costs, receipts, audit, screenshot]
---

# TeslaMate Charging-Cost Recording

Use this skill when the user wants to record, correct, clear, or verify the cost of a TeslaMate charging session, especially when the amount comes from a receipt screenshot.

## Core workflow

1. **Identify the target session before writing.**
   - For phrases such as “this one,” “the latest one,” or “Saturday morning,” query TeslaMate sessions or the cost-session matcher first.
   - Resolve fuzzy dates in the MCP's configured timezone and use the actual session ID, start/end time, energy, and privacy-safe location label to show the match.
   - If there is one unpriced candidate, use it; if there are multiple candidates, ask the user to select one rather than guessing.

2. **Extract the amount and source facts.**
   - Use the receipt's actual paid total, not the prepaid amount or the refund amount.
   - For screenshots, record `source_kind=screenshot` and a concise source summary containing the visible total and useful identifying details.
   - For a plain user statement, use `source_kind=text` and preserve the user's stated amount.
   - Keep the receipt's venue name separate from TeslaMate's reverse-geocoded/registered address. Do not silently overwrite a location when the cost tool has no location-edit operation.

3. **Submit the exact matched change through the current cost tool.**
   - After exact matching, call `request_charging_cost_changes` with `operation=set`, the exact session ID, a two-decimal CNY amount, `source_kind`, and a concise source summary. This is the current final action and may open an approval card before atomically applying the change; do not invent or manually reconstruct a separate proposal-token workflow.
   - Before calling it, state the matched session and amount briefly when the user has not already supplied enough context. Do not ask for a second typed confirmation when the platform approval flow is the configured confirmation mechanism.

## Commit and verify.
   - Report success only when the response says `write_performed=true`. Include session ID, new amount, currency, and audit ID.
   - For multiple changes, track each saved result independently and distinguish completed from pending or failed items.
   - If the cost service is temporarily unreachable, report the blocker plainly and do not claim the record was written.

## Screenshot and location pitfalls

- The order receipt may use a branded venue name while TeslaMate stores a legal-company or reverse-geocoded address. Treat this as a naming mismatch unless coordinates/session timing contradict it.
- Do not confuse `charge_energy_added` with the invoice's billed/used energy; show both only when relevant and avoid asserting they must match.
- Prepaid money is not the cost. If a receipt shows ¥100 prepaid, ¥68.88 refund, and ¥31.12 actual payment, record ¥31.12.

## Safety and audit rules

- Cost changes are side effects. Always use `request_charging_cost_changes` and let the configured host approval flow authorize the write.
- Never expose access tokens, approval payloads, or signed data in user-facing replies.
- If the user asks only what an image shows, describe it without writing a cost; infer recording intent only when the surrounding request clearly asks to record it.

## User-facing style

Lead with the matched session and amount. Keep routine messages concise and natural. Avoid repeating long methodology explanations. If the user asks “why,” answer the causal question directly first; do not immediately switch into a new investigation or action plan. For a pending proposal, list the exact fields and ask for a direct confirmation. When several commits are attempted, report successes and pending failures separately rather than presenting the batch as all-or-nothing.

## Reference

See `references/matching-and-approval.md` when matching screenshots or handling a partial batch failure.
