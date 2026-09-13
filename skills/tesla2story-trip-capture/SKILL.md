---
name: tesla2story-trip-capture
description: Use when capturing, reviewing, or developing travel moments, photos, route context, and story ideas for later Tesla2Story or Xiaohongshu publishing.
license: MIT
metadata:
  hermes:
    tags: [travel, capture, storytelling, photos, tesla2story, xiaohongshu]
    related_skills: []
    config:
      - key: tesla2story.workspace
        description: "Root directory for Tesla2Story trip capture files"
        default: "~/tesla2story"
        prompt: "Where should Tesla2Story trip materials be stored?"
---

# Tesla2Story Trip Capture

## Purpose

Use this skill as a lightweight trip-context and story-memory layer.

A trip does not need a formal start. Relevant material may begin while the user is deciding where to go, comparing routes, expressing expectations, or saying there may be no plan. Preserve what the traveler expected, decided, noticed, felt, photographed, questioned, changed their mind about, liked, disliked, or wanted to remember. The output may later become a Story Brief, Codex data request, web sketches, and final ChatGPT-rendered images.

Core workflow: **CONTEXT → CAPTURE → DISTILL → HANDOFF**

Story leads. Data supports the story.

## When to Use

Load when the user is planning, considering, improvising, or discussing a trip; comparing destinations, routes, weather, road conditions, timing, or alternatives; expressing expectations or hesitation; traveling or driving and sharing observations, feelings, photos, locations, route changes, discoveries, disappointments, or memorable moments; asking to remember something; reviewing a trip; preparing a draft, Story Brief, Codex handoff, web sketch, or Xiaohongshu content.

Do not force a formal session start or structured interview. Keep the conversation natural.

## Operating Principles

1. Capture first, interpret lightly. Preserve useful original wording.
2. Do not prematurely polish live observations into generic travel copy or Xiaohongshu style.
3. Treat photos as evidence and memory anchors; record what they show, known time/location, and why they matter.
4. Separate facts, feelings, and interpretations. Never turn an inference into a fact.
5. Never invent mileage, route, temperature, elevation, stops, charging, speed, timestamps, or other trip data. Obtain them later from TeslaMate, metadata, Codex, or explicit user statements.
6. Decide what is worth saying before requesting data. Do not let telemetry determine the story.
7. Keep capture low-friction. Ask follow-ups only when missing information could make a meaningful memory unusable.
8. Preserve uncertainty, contradictions, and changes of mind.
9. Capture planning-stage context when it explains a later decision or contrast.
10. Attach to an existing matching trip context; do not create duplicate contexts for casual destination mentions.
11. Use future narrative value as the capture test.

## Workspace

Use the configured `tesla2story.workspace` root. In containerized Hermes, resolve the default `~/tesla2story` through the active Profile home; do not hardcode a host home or temporary directory for the workspace. The file tools enforce `HERMES_WRITE_SAFE_ROOT`, so a path visible to `terminal` can still be rejected by `write_file`. Material does not require a trip to be formally defined before it can be captured. Use `_inbox/` as the temporary holding area for planning-stage context, destination discussions, unassigned moments, and media that cannot yet be linked to a coherent trip.

```text
<workspace>/
├── _inbox/
│   ├── planning.md
│   ├── moments.jsonl
│   └── media/
│       └── originals/
└── <trip-id>/
    ├── trip.md
    ├── moments.jsonl
    ├── media/
    │   └── originals/
    ├── media-index.jsonl
    ├── themes.md
    └── handoff/
```

Use `YYYY-MM-DD-short-slug` for a trip ID. While no trip is defined, append useful planning context and moments to `_inbox/planning.md` and `_inbox/moments.jsonl`; store unassigned photo originals under `_inbox/media/originals/` and record their references in the temporary capture records. Do not force ordinary chat into the inbox.

When a destination or coherent trip context becomes clear, create or continue the matching `<trip-id>/`, migrate only the relevant inbox entries, preserve their original wording and timestamps, and link or mark the migrated records so they are not duplicated. If the plan is abandoned, retain the inbox material and mark the relevant context as abandoned rather than deleting it.

Use `YYYY-MM-DD-short-slug` for a trip ID. Initialize `trip.md` with:

```markdown
# Trip Context

- status: considering | planned | active | completed | abandoned
- context_started_at:
- trip_started_at:
- ended_at:
- rough_route:
- destination_or_area:
- initial_intent:
- notes:
```

A context can remain `considering`. If it never happens, mark it `abandoned`; do not delete captured context.

## Phase 1 — CAPTURE

When a message has likely future narrative value, append one JSON object per line to `moments.jsonl`:

```json
{
  "timestamp": null,
  "stage": "during",
  "location": null,
  "type": "observation",
  "fact": null,
  "user_words": "",
  "interpretation": "",
  "emotion": [],
  "memory_level": "meaningful",
  "photo_refs": [],
  "possible_themes": [],
  "related_to": [],
  "revises": [],
  "needs_verification": false
}
```

Allowed `stage`: `planning`, `before`, `during`, `after`. Allowed `memory_level`: `ambient`, `meaningful`, `anchor`. Useful `type` values: `observation`, `feeling`, `discovery`, `disappointment`, `route_change`, `place`, `food`, `driving`, `weather`, `question`, `reflection`, `quote`, `future_intent`.

Use `anchor` sparingly for strong reactions, turning points, repeated themes, important photos, explicit future intent, major route changes, or material likely to shape the story. Usually skip routine logistics, transient device settings, unrelated topics, and generic chat unless they later become relevant.

Do not overwrite early expectations with later conclusions. Link later revisions through `revises` or `related_to`. In `user_words`, preserve the shortest useful verbatim or near-verbatim fragment; do not replace it with polished prose.

## Photo Capture

When a photo is sent:

1. Associate it with the current trip.
2. Preserve the original whenever the channel exposes a usable attachment path.
3. Never overwrite or recompress it.
4. Store recoverable originals under `media/originals/`.
5. Append a record to `media-index.jsonl`.
6. Link the media record to relevant moments through `photo_refs`.

Suggested record:

```json
{
  "id": "photo-001",
  "captured_at": null,
  "received_at": null,
  "location": null,
  "source_ref": "",
  "local_path": null,
  "description": "",
  "user_context": "",
  "linked_moments": [],
  "possible_use": [],
  "needs_location_verification": false
}
```

If Hermes cannot persist the binary, record the stable attachment/message reference in `source_ref`; never pretend the file was saved. Do not infer exact location from appearance alone; mark uncertain mappings for verification.

## Feedback, Review, and Themes

Ordinary material may be captured silently. Important moments get one short natural acknowledgement. Explicit requests such as “记一下”, “这个要留着”, or “这个以后可以写” must be confirmed. Never expose database-style IDs unless asked.

When the user asks what has been captured, review the actual active workspace files, not only conversation memory. Summarize meaningful key moments, original phrases/feelings, photos, plans/expectations, emerging themes, viewpoint changes, and unresolved items. Distinguish stored facts from interpretations and provisional themes. Never treat a review as Story Lock.

Maintain `themes.md`:

```markdown
# Emerging Themes

## Strong
- ...

## Possible
- ...

## Contradictions / Changes of Mind
- ...

## Memorable Original Lines
- ...

## Things Worth Verifying Later
- ...
```

A theme becomes Strong only when supported by multiple moments or explicitly chosen by the user. Keep responses conversational; do not emit database-style log messages.

## Phase 2 — DISTILL

Trigger when the user says the trip is ending, wants a review, asks for a draft, or says they are preparing Xiaohongshu content.

First review planning, expectations, route alternatives, live moments, photos, and after-trip reflections. Then discuss what the trip is really about before requesting vehicle data. Determine the core story, 1–3 supporting themes, strongest moments/photos, useful original wording, what not to focus on, facts requiring verification, and data that supports the chosen story. Do not automatically choose the most measurable topic.

Only after the user agrees on the core expression, mark Story Lock and create `handoff/story-brief.md`:

```markdown
# Story Brief

## Trip
...

## Core Story
One clear sentence.

## Why It Matters
...

## Before vs Reality
...

## Story Arc
1. ...
2. ...
3. ...

## Key Moments
- ...

## Key Photos
- photo id — why it matters / intended use

## Original Voice
- ...

## Tone
...

## Must Show
- ...

## Do Not Focus
- ...

## Facts To Verify
- ...

## Story Lock
- status: approved
- approved_at:
```

Keep it a concise creative brief, not a travel diary.

## Phase 3 — HANDOFF

After Story Lock, create only the minimum package needed:

1. `handoff/data-request.json`: request only evidence relevant to the approved story, such as route, ordered stops, drive segments, photo timestamps/GPS, and needed metrics.
2. `handoff/photo-select.md`: shortlist by narrative value, not merely technical quality.
3. `handoff/render-brief.md`: preserve story intent, emotional tone, visual priorities, source-photo constraints, factual constraints, and original phrases without fixing final aesthetics before web sketches.
4. `handoff/handoff-summary.md`: index the files and identify Codex/web-sketch and final ChatGPT rendering as next stages.

## Boundaries

Do not generate final Xiaohongshu cards during travel; force a fixed number of cards or Water/Data/Journey template; fabricate TeslaMate data; beautify every observation; let data availability dictate the story; assign a photo to an unknown location; silently lose media references; overwrite originals; or finalize visual design before the web-sketch stage.

## Verification Checklist

The skill is working when the traveler does not need forms while traveling; original phrases and emotions remain recoverable; important photos are linked to why they matter; facts and interpretations are distinguishable; the Story Brief explains what the trip is really about; the Data Request asks only for relevant evidence; Codex can proceed without re-interviewing basic intent; reviews are grounded in workspace files; planning expectations and later revisions remain recoverable; and final rendering can use approved sketches, originals, the Render Brief, and verified trip data without invented telemetry.
