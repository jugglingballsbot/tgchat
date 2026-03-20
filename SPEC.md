# TGCHAT/1 — Compact Telegram Chat Format

A token-efficient, human-readable format for Telegram group exports.
Designed for LLM pipelines, media reprocessing, and archiving.

## Design Goals

- ~5–10× fewer tokens than raw Telegram JSON
- Media independently addressable and reprocessable
- One-pass parseable with a single regex split
- Lossless for: message id, timestamp, author, text, threading, reactions, media type/ref
- Progressive: media `local=` paths filled in as downloads happen

---

## File Structure

```
TGCHAT/1
<header fields>

USERS
<user index>

MEDIA
<media index>

---

<messages>
```

Sections separated by blank lines. Messages section starts after `---\n`.

---

## Header

```
TGCHAT/1
topic=1097
name=Aesthetics & Looksmaxxing
group=TheGuildHalls
msgs=1369
from=2024-01-14
to=2025-06-21
exported=2026-03-19
```

All fields optional except the first line `TGCHAT/1`.

---

## USERS Section

```
USERS
1 910274421 "Limsy"
2 5841251626
3 1857415036 "Marco"
```

Format: `<alias> <telegram_user_id> [optional "display name"]`

- Alias is a short integer, assigned in order of first appearance
- Referenced in messages as `@1`, `@2`, etc.
- Display name included when known, omitted when not

---

## MEDIA Section

```
MEDIA
1 photo msg=1098
2 photo msg=1099 group=G1
3 photo msg=1100 group=G1 local=media/photo_1100.jpg
4 yt=hd6uKQ4ciFU msg=2237
5 yt=h6zRcXcbdko msg=2244
6 link=tressless.com msg=2528 url=https://tressless.com/search/demodex
7 amazon=B00XQ4VWZE msg=3421 url=https://amazon.com/dp/B00XQ4VWZE asin=B00XQ4VWZE
8 gif msg=2176
9 video msg=3583 mime=video/mp4
10 voice msg=22648 duration=34 transcript="you should try microneedling"
11 document msg=4321 mime=video/mp4
12 sticker msg=2068
13 poll msg=10916 question="How tall are you?"
```

### Media types

| Type | Description |
|------|-------------|
| `photo` | Image |
| `yt=<videoId>` | YouTube video |
| `link=<domain>` | Web page preview |
| `amazon=<ASIN>` | Amazon product |
| `gif` | Animated GIF |
| `video` | Video file |
| `voice` | Voice message |
| `document` | File/document |
| `sticker` | Telegram sticker |
| `poll` | Poll |

### Optional MEDIA fields

| Field | Description |
|-------|-------------|
| `group=G<n>` | Album group (multiple media in one message) |
| `local=<path>` | Local file path after download |
| `url=<url>` | Full URL (for link/amazon/yt) |
| `asin=<id>` | Amazon ASIN |
| `duration=<s>` | Voice/video duration in seconds |
| `transcript=<"text">` | Whisper transcript (filled later) |
| `question=<"text">` | Poll question |
| `mime=<type>` | MIME type for document/video |

Referenced in messages as `[M1]`, `[M2]`, etc.

---

## Messages

Each message starts with `^<id>` on its own line:

```
^<id> <datetime> @<user> [>reply_id] [%block_id] [G<group>] [M<media_id>[,M<n>...]] [+<emoji><count>...] [flags]
<text body — may be multiple lines>
```

### Header fields (all optional except `^id datetime @user`)

| Token | Description |
|-------|-------------|
| `^1097` | Message ID |
| `2024-01-14T16:41` | Timestamp (minute precision, UTC) |
| `@1` | Author alias |
| `>1097` | Reply-to message ID |
| `%15` | Block ID (if segmented) |
| `G13759500` | Grouped album ID (truncated to 8 hex chars) |
| `[M4]` | Media reference(s), comma-separated if multiple |
| `+❤️3` | Reaction emoji + count, space-separated if multiple |
| `~` | Message is forwarded |

### Text body

- Follows the header line, separated by a newline
- May span multiple lines
- Empty if no text (e.g. photo-only message)
- URLs in text are kept as-is (not stripped — the MEDIA section handles typed media)

---

## Block markers (optional)

When a segmentation pass has been run, block boundaries can be embedded:

```
BLOCK 15 "Dressing well and personal presentation impact"
^3583 2024-02-25T17:24 @5
Great point about dressing for how you want to be perceived.

BLOCK 16 "Sun exposure and circadian rhythm"
^3600 2024-02-26T09:10 @2
...
```

---

## Full example

```
TGCHAT/1
topic=1097
name=Aesthetics & Looksmaxxing
group=TheGuildHalls
msgs=1369
from=2024-01-14
to=2025-06-21

USERS
1 910274421 "Limsy"
2 5841251626
3 1857415036
4 1052853930

MEDIA
1 photo msg=1098
2 photo msg=1099 group=G1
3 photo msg=1100 group=G1
4 yt=hd6uKQ4ciFU msg=2237 url=https://youtu.be/hd6uKQ4ciFU
5 yt=h6zRcXcbdko msg=2244 url=https://youtu.be/h6zRcXcbdko
6 link=tressless.com msg=2528 url=https://tressless.com/search/demodex

---

^1097 2024-01-14T16:41 @1

^1098 2024-01-14T16:42 @1 >1097 [M1]

^2067 2024-02-09T17:49 @2 >1097 +❤️2
Sharing this for the arcane girlies

^2237 2024-02-12T10:42 @3 >1097 [M4] +🫶3
i think he's right

^2528 2024-02-20T15:45 @1 >1097 [M6]
```

---

## Token savings (empirical)

| Message type | JSON tokens | TGCHAT tokens | Ratio |
|---|---|---|---|
| Plain text | ~25 | ~8 | 3× |
| Text + reactions | ~85 | ~12 | 7× |
| YouTube message | ~85 | ~18 | 5× |
| Photo-only | ~40 | ~5 | 8× |
| Full topic (1369 msgs) | ~200K | ~28K | **7×** |

---

## File extension

`.tgchat` — plain UTF-8 text, no compression needed (already compact).
Gzip if storing many topics: `topic_001097.tgchat.gz`
