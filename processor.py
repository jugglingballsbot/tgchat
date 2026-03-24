#!/usr/bin/env python3
"""TGCHAT Processor — compact rendering layer for LLM pipelines.

Takes a parsed TGChat object and produces a token-efficient string
suitable for feeding into an agent. Applies:

  - Consecutive same-sender message merging (gap_minutes threshold)
  - Date deduplication (only emit full date when it changes)
  - Implicit reply suppression (A replies to B and immediately follows it)
  - Stale/implicit alias suppression within a burst
  - All media preserved as-is (type, url, transcript, reactions)
    so the agent can decide what to process

Usage:
    from tgchat.tgchat import load
    from tgchat.processor import process

    chat = load("tgchat/topic_001097.tgchat")
    print(process(chat))                          # whole topic
    print(process(chat, block_id=15))             # single block
    print(process(chat, gap_minutes=30))          # custom gap
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterator

from .tgchat import TGChat, Message, Media


# ── Merged message ─────────────────────────────────────────────────────────────

@dataclass
class MergedMessage:
    """One or more consecutive messages from the same sender merged into one."""
    lead_id: int                          # id of the first (anchor) message
    ts: str                               # timestamp of the first message
    user_alias: int
    reply_to: int                         # reply_to of the first message only
    parts: list[Message] = field(default_factory=list)

    @property
    def text(self) -> str:
        chunks = [m.text for m in self.parts if m.text]
        return "\n".join(chunks)

    @property
    def all_media_ids(self) -> list[int]:
        ids: list[int] = []
        for m in self.parts:
            ids.extend(m.media_ids)
        return ids

    @property
    def all_reactions(self) -> list[tuple[str, int]]:
        """Merge reactions across all parts, summing counts for same emoji."""
        totals: dict[str, int] = {}
        for m in self.parts:
            for emoji, count in m.reactions:
                totals[emoji] = totals.get(emoji, 0) + count
        return list(totals.items())

    @property
    def forwarded(self) -> bool:
        return any(m.forwarded for m in self.parts)

    @property
    def block_id(self) -> int:
        return self.parts[0].block_id if self.parts else 0


# ── Merger ─────────────────────────────────────────────────────────────────────

def _parse_ts(ts: str) -> datetime:
    """Parse 'YYYY-MM-DDTHH:MM' → datetime."""
    try:
        return datetime.fromisoformat(ts)
    except ValueError:
        return datetime.min


def merge_messages(messages: list[Message], gap_minutes: int = 30) -> list[MergedMessage]:
    """Group consecutive same-sender messages within gap_minutes into MergedMessages."""
    merged: list[MergedMessage] = []
    current: MergedMessage | None = None

    for msg in messages:
        if current is None:
            current = MergedMessage(
                lead_id=msg.id,
                ts=msg.ts,
                user_alias=msg.user_alias,
                reply_to=msg.reply_to,
                parts=[msg],
            )
            continue

        same_sender = msg.user_alias == current.user_alias
        last_ts = _parse_ts(current.parts[-1].ts)
        this_ts = _parse_ts(msg.ts)
        gap = (this_ts - last_ts).total_seconds() / 60

        # Ids in current burst
        burst_ids = {m.id for m in current.parts}

        # Merge if: same sender, within gap, and either no reply or replying within the burst
        reply_ok = msg.reply_to == 0 or msg.reply_to in burst_ids
        if same_sender and gap <= gap_minutes and reply_ok:
            current.parts.append(msg)
        else:
            merged.append(current)
            current = MergedMessage(
                lead_id=msg.id,
                ts=msg.ts,
                user_alias=msg.user_alias,
                reply_to=msg.reply_to,
                parts=[msg],
            )

    if current is not None:
        merged.append(current)

    return merged


# ── Renderer ───────────────────────────────────────────────────────────────────

def _render_media(media_obj: Media) -> str:
    """Render a single media item as a compact inline token."""
    kind = media_obj.media_kind

    if kind == "yt":
        vid = media_obj.video_id
        url_part = f" {media_obj.url}" if media_obj.url else ""
        return f"[youtube:{vid}{url_part}]"

    if kind == "link":
        url_part = media_obj.url or media_obj.domain
        return f"[link:{url_part}]"

    if kind == "amazon":
        url_part = media_obj.url or f"amazon/{media_obj.asin}"
        return f"[amazon:{media_obj.asin} {url_part}]"

    if kind == "voice":
        if media_obj.transcript:
            return f"[voice: \"{media_obj.transcript}\"]"
        dur = f" {media_obj.duration}s" if media_obj.duration else ""
        return f"[voice{dur}]"

    if kind == "photo":
        local = f" local={media_obj.local}" if media_obj.local else ""
        return f"[photo{local}]"

    if kind == "poll":
        q = f": {media_obj.question}" if media_obj.question else ""
        return f"[poll{q}]"

    if kind == "document":
        mime = f" {media_obj.mime}" if media_obj.mime else ""
        return f"[document{mime}]"

    if kind == "video":
        mime = f" {media_obj.mime}" if media_obj.mime else ""
        return f"[video{mime}]"

    # gif, sticker, or unknown
    return f"[{kind}]"


def _render_merged(
    mm: MergedMessage,
    chat: TGChat,
    prev_date: str,
    prev_msg_id: int,
) -> tuple[str, str]:
    """Render a MergedMessage to string. Returns (rendered, new_prev_date)."""
    # Timestamp: only emit date when it changes
    ts = mm.ts
    date_part = ts[:10]
    time_part = ts[11:16] if len(ts) >= 16 else ts

    if date_part != prev_date:
        ts_token = ts  # full YYYY-MM-DDTHH:MM
    else:
        ts_token = time_part  # just HH:MM

    # Header
    parts = [f"^{mm.lead_id}", ts_token, f"@{mm.user_alias}"]

    # Reply-to: suppress if replying to the immediately preceding message
    if mm.reply_to and mm.reply_to != prev_msg_id:
        parts.append(f">{mm.reply_to}")

    # Media
    media_tokens: list[str] = []
    for mid in mm.all_media_ids:
        media_obj = chat.get_media(mid)
        if media_obj:
            media_tokens.append(_render_media(media_obj))
    if media_tokens:
        parts.extend(media_tokens)

    # Reactions (merged across all parts)
    for emoji, count in mm.all_reactions:
        if count >= 1:
            parts.append(f"+{emoji}{count}")

    if mm.forwarded:
        parts.append("~")

    header = " ".join(parts)

    # Body text
    text = mm.text
    if text:
        result = header + "\n" + text
    else:
        result = header

    return result, date_part


def process(
    chat: TGChat,
    block_id: int = 0,
    gap_minutes: int = 30,
    max_msgs: int = 0,
) -> str:
    """Produce a compact LLM-ready string from a TGChat.

    Args:
        chat:         Parsed TGChat object.
        block_id:     If set, only render messages in this block.
        gap_minutes:  Max gap (minutes) to merge consecutive same-sender messages.
        max_msgs:     If > 0, cap the number of merged messages rendered.
    """
    messages = list(chat.iter_messages(block_id=block_id))
    if not messages:
        return ""

    merged = merge_messages(messages, gap_minutes=gap_minutes)
    if max_msgs > 0:
        merged = merged[:max_msgs]

    # Build minimal user table for users in this set
    seen_aliases = {mm.user_alias for mm in merged}
    user_lines = []
    for alias in sorted(seen_aliases):
        u = chat.users.get(alias)
        if u:
            name_part = f' "{u.name}"' if u.name else ""
            user_lines.append(f"  @{alias}={u.telegram_id}{name_part}")

    scope = f"block {block_id}" if block_id else "full topic"
    header = f"# {chat.topic_name} [{scope}]\n"
    if user_lines:
        header += "USERS\n" + "\n".join(user_lines) + "\n\n"

    lines: list[str] = [header]
    prev_date = ""
    prev_msg_id = 0

    for mm in merged:
        rendered, prev_date = _render_merged(mm, chat, prev_date, prev_msg_id)
        lines.append(rendered)
        prev_msg_id = mm.lead_id

    return "\n\n".join(lines)


def stats(chat: TGChat, gap_minutes: int = 30) -> dict:
    """Compare raw vs merged message counts."""
    raw = list(chat.iter_messages())
    merged = merge_messages(raw, gap_minutes=gap_minutes)
    return {
        "raw_messages": len(raw),
        "merged_messages": len(merged),
        "compression_ratio": round(len(raw) / len(merged), 2) if merged else 0,
        "gap_minutes": gap_minutes,
    }


# ── CLI ────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    import json
    from pathlib import Path
    from .tgchat import load

    if len(sys.argv) < 2:
        print("Usage: python -m tgchat.processor <file.tgchat> [--block N] [--gap N] [--stats]")
        sys.exit(1)

    chat = load(sys.argv[1])

    if "--stats" in sys.argv:
        for gap in [15, 30, 60]:
            s = stats(chat, gap_minutes=gap)
            print(f"gap={gap}min: {s['raw_messages']} → {s['merged_messages']} msgs ({s['compression_ratio']}× reduction)")

    elif "--block" in sys.argv:
        idx = sys.argv.index("--block")
        block_id = int(sys.argv[idx + 1])
        gap = int(sys.argv[sys.argv.index("--gap") + 1]) if "--gap" in sys.argv else 30
        print(process(chat, block_id=block_id, gap_minutes=gap))

    else:
        gap = int(sys.argv[sys.argv.index("--gap") + 1]) if "--gap" in sys.argv else 30
        print(process(chat, gap_minutes=gap))
