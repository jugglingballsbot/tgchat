#!/usr/bin/env python3
"""TGCHAT/1 parser library.

Usage:
    from tgchat.tgchat import load, TGChat

    chat = load("tgchat/topic_001097.tgchat")
    print(chat.topic_name, chat.msg_count)

    for msg in chat.iter_messages():
        print(msg.id, msg.text)

    for m in chat.iter_media(type="yt"):
        print(m.url)

    # Slice a block for LLM (returns compact text with inline user table)
    context = chat.block_context(block_id=15)
"""

from __future__ import annotations

import re
import gzip
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator


# ── Data classes ──────────────────────────────────────────────────────────────

@dataclass
class User:
    alias: int
    telegram_id: int
    name: str = ""


@dataclass
class Media:
    idx: int
    type: str          # "photo", "yt=<id>", "link=<domain>", "amazon=<asin>", etc.
    msg_id: int
    group: str = ""    # album group label e.g. "G1"
    url: str = ""
    asin: str = ""
    mime: str = ""
    duration: int = 0
    transcript: str = ""
    question: str = ""
    local: str = ""    # local file path after download

    @property
    def media_kind(self) -> str:
        """Normalize to broad type: photo/yt/link/amazon/gif/video/voice/document/sticker/poll."""
        if self.type == "photo": return "photo"
        if self.type.startswith("yt="): return "yt"
        if self.type.startswith("link="): return "link"
        if self.type.startswith("amazon="): return "amazon"
        return self.type

    @property
    def video_id(self) -> str:
        """YouTube video ID if yt type."""
        if self.type.startswith("yt="):
            return self.type[3:]
        return ""

    @property
    def domain(self) -> str:
        if self.type.startswith("link="):
            return self.type[5:]
        if self.type.startswith("amazon="):
            m = re.search(r'amazon\.([a-z.]+)', self.url)
            return f"amazon.{m.group(1)}" if m else "amazon.com"
        return ""


@dataclass
class Message:
    id: int
    ts: str            # "2024-02-12T10:42"
    user_alias: int
    text: str = ""
    reply_to: int = 0
    block_id: int = 0
    group: str = ""    # album group label
    media_ids: list[int] = field(default_factory=list)
    reactions: list[tuple[str, int]] = field(default_factory=list)  # [(emoji, count)]
    forwarded: bool = False

    @property
    def date(self) -> str:
        return self.ts[:10]

    @property
    def total_reactions(self) -> int:
        return sum(c for _, c in self.reactions)


@dataclass
class TGChat:
    topic_id: str
    topic_name: str
    group_name: str
    msg_count: int
    date_from: str
    date_to: str
    exported: str
    users: dict[int, User]          # alias → User
    media: dict[int, Media]         # idx → Media
    messages: list[Message]
    blocks: dict[int, list[Message]] = field(default_factory=dict)  # block_id → msgs

    def user(self, alias: int) -> User | None:
        return self.users.get(alias)

    def user_name(self, alias: int) -> str:
        u = self.users.get(alias)
        if not u:
            return f"@{alias}"
        return u.name or str(u.telegram_id)

    def iter_messages(self, block_id: int = 0) -> Iterator[Message]:
        if block_id:
            yield from self.blocks.get(block_id, [])
        else:
            yield from self.messages

    def iter_media(self, type: str = "") -> Iterator[Media]:
        for m in self.media.values():
            if not type or m.media_kind == type or m.type == type:
                yield m

    def get_media(self, idx: int) -> Media | None:
        return self.media.get(idx)

    def block_context(self, block_id: int, max_msgs: int = 80) -> str:
        """Return compact text suitable for LLM context for a single block.

        Prepends a mini user table so the model knows who's who.
        """
        msgs = self.blocks.get(block_id, [])
        if not msgs:
            return ""

        # Build minimal user table for users appearing in this block
        seen_aliases = {m.user_alias for m in msgs}
        user_lines = []
        for alias in sorted(seen_aliases):
            u = self.users.get(alias)
            if u:
                name_part = f' "{u.name}"' if u.name else ""
                user_lines.append(f"  @{alias}={u.telegram_id}{name_part}")

        header = f"# Block {block_id} — {self.topic_name}\n"
        if user_lines:
            header += "USERS\n" + "\n".join(user_lines) + "\n\n"

        msg_lines = []
        for m in msgs[:max_msgs]:
            parts = [f"^{m.id}", m.ts, f"@{m.user_alias}"]
            if m.reply_to:
                parts.append(f">{m.reply_to}")
            if m.media_ids:
                media_descs = []
                for mid in m.media_ids:
                    media_obj = self.media.get(mid)
                    if media_obj:
                        if media_obj.media_kind == "yt":
                            media_descs.append(f"[youtube:{media_obj.video_id}]")
                        elif media_obj.media_kind == "link":
                            media_descs.append(f"[link:{media_obj.domain}]")
                        elif media_obj.media_kind == "amazon":
                            media_descs.append(f"[amazon:{media_obj.asin}]")
                        elif media_obj.transcript:
                            media_descs.append(f"[voice: {media_obj.transcript}]")
                        else:
                            media_descs.append(f"[{media_obj.media_kind}]")
                parts.extend(media_descs)
            for emoji, count in m.reactions:
                parts.append(f"+{emoji}{count}")
            line = " ".join(parts)
            if m.text:
                line += "\n" + m.text
            msg_lines.append(line)

        return header + "\n\n".join(msg_lines)

    def stats(self) -> dict:
        media_counts: dict[str, int] = {}
        for m in self.media.values():
            k = m.media_kind
            media_counts[k] = media_counts.get(k, 0) + 1
        return {
            "messages": len(self.messages),
            "users": len(self.users),
            "media": len(self.media),
            "media_by_type": media_counts,
            "blocks": len(self.blocks),
        }


# ── Parser ────────────────────────────────────────────────────────────────────

# Patterns
MSG_HEADER_RE = re.compile(
    r'^\^(\d+)\s+'           # ^id
    r'(\S+)\s+'              # timestamp
    r'@(\d+|\?)'             # @alias
    r'(.*?)$'                # rest of header
)
MEDIA_LINE_RE = re.compile(
    r'^(\d+)\s+'             # idx
    r'(\S+)'                 # type token
    r'(.*?)$'                # key=value pairs
)
USER_LINE_RE = re.compile(
    r'^(\d+)\s+(\d+)(?:\s+"([^"]*)")?'
)
KV_RE = re.compile(r'\b(\w+)=(?:"([^"]*)"|([\S]+))')
REACTION_RE = re.compile(r'\+(\S+?)(\d+)')
BLOCK_RE = re.compile(r'^BLOCK\s+(\d+)(?:\s+"([^"]*)")?')


def _parse_kvs(s: str) -> dict[str, str]:
    result = {}
    for m in KV_RE.finditer(s):
        key = m.group(1)
        val = m.group(2) if m.group(2) is not None else m.group(3)
        result[key] = val
    return result


def load(path: str | Path) -> TGChat:
    path = Path(path)
    if path.suffix == ".gz":
        text = gzip.open(path, "rt", encoding="utf-8").read()
    else:
        text = path.read_text(encoding="utf-8")
    return parse(text)


def parse(text: str) -> TGChat:
    lines = text.splitlines()
    pos = 0

    # ── Header ────────────────────────────────────────────────────────────────
    assert lines[pos].strip() == "TGCHAT/1", f"Not a TGCHAT file: {lines[0]!r}"
    pos += 1

    meta: dict[str, str] = {}
    while pos < len(lines) and lines[pos].strip() and not lines[pos].startswith("USERS"):
        m = re.match(r'^(\w+)=(.*)$', lines[pos].strip())
        if m:
            meta[m.group(1)] = m.group(2)
        pos += 1

    # skip blank lines
    while pos < len(lines) and not lines[pos].strip():
        pos += 1

    # ── USERS ─────────────────────────────────────────────────────────────────
    users: dict[int, User] = {}
    if pos < len(lines) and lines[pos].strip() == "USERS":
        pos += 1
        while pos < len(lines) and lines[pos].strip() and lines[pos].strip() != "MEDIA" and lines[pos].strip() != "---":
            m = USER_LINE_RE.match(lines[pos].strip())
            if m:
                alias = int(m.group(1))
                tid = int(m.group(2))
                name = m.group(3) or ""
                users[alias] = User(alias=alias, telegram_id=tid, name=name)
            pos += 1

    while pos < len(lines) and not lines[pos].strip():
        pos += 1

    # ── MEDIA ─────────────────────────────────────────────────────────────────
    media: dict[int, Media] = {}
    if pos < len(lines) and lines[pos].strip() == "MEDIA":
        pos += 1
        while pos < len(lines) and lines[pos].strip() and lines[pos].strip() != "---":
            line = lines[pos].strip()
            m = MEDIA_LINE_RE.match(line)
            if m:
                idx = int(m.group(1))
                mtype = m.group(2)
                rest = m.group(3)
                kvs = _parse_kvs(rest)
                media[idx] = Media(
                    idx=idx,
                    type=mtype,
                    msg_id=int(kvs.get("msg", 0)),
                    group=kvs.get("group", ""),
                    url=kvs.get("url", ""),
                    asin=kvs.get("asin", ""),
                    mime=kvs.get("mime", ""),
                    duration=int(kvs.get("duration", 0)),
                    transcript=kvs.get("transcript", ""),
                    question=kvs.get("question", ""),
                    local=kvs.get("local", ""),
                )
            pos += 1

    while pos < len(lines) and not lines[pos].strip():
        pos += 1

    # ── Messages ──────────────────────────────────────────────────────────────
    # Skip until "---"
    while pos < len(lines) and lines[pos].strip() != "---":
        pos += 1
    pos += 1  # skip "---"
    while pos < len(lines) and not lines[pos].strip():
        pos += 1

    messages: list[Message] = []
    blocks: dict[int, list[Message]] = {}
    current_block = 0
    current_msg: Message | None = None
    text_lines: list[str] = []

    def flush_msg():
        nonlocal current_msg, text_lines
        if current_msg is not None:
            current_msg.text = "\n".join(text_lines).strip()
            messages.append(current_msg)
            if current_block:
                blocks.setdefault(current_block, []).append(current_msg)
            current_msg = None
            text_lines = []

    while pos < len(lines):
        line = lines[pos]
        stripped = line.strip()

        # Block marker
        bm = BLOCK_RE.match(stripped)
        if bm:
            flush_msg()
            current_block = int(bm.group(1))
            pos += 1
            continue

        # Message header
        hm = MSG_HEADER_RE.match(stripped)
        if hm:
            flush_msg()
            msg_id = int(hm.group(1))
            ts = hm.group(2)
            alias_str = hm.group(3)
            alias = int(alias_str) if alias_str != "?" else 0
            rest = hm.group(4)

            reply_to = 0
            group = ""
            media_ids: list[int] = []
            reactions: list[tuple[str, int]] = []
            forwarded = False

            # Parse reply
            rm = re.search(r'>(\d+)', rest)
            if rm:
                reply_to = int(rm.group(1))

            # Parse block ref
            pm = re.search(r'%(\d+)', rest)
            if pm:
                current_block = int(pm.group(1))

            # Parse group
            gm = re.search(r'\bG([A-Za-z0-9]+)\b', rest)
            if gm:
                group = f"G{gm.group(1)}"

            # Parse media refs [M1,M2,M3]
            mm = re.search(r'\[M([\d,M ]+)\]', rest)
            if mm:
                media_ids = [int(x) for x in re.findall(r'\d+', mm.group(1))]

            # Parse reactions
            for rm2 in REACTION_RE.finditer(rest):
                reactions.append((rm2.group(1), int(rm2.group(2))))

            if "~" in rest.split():
                forwarded = True

            current_msg = Message(
                id=msg_id,
                ts=ts,
                user_alias=alias,
                reply_to=reply_to,
                block_id=current_block,
                group=group,
                media_ids=media_ids,
                reactions=reactions,
                forwarded=forwarded,
            )
            text_lines = []
            pos += 1
            continue

        # Text body
        if current_msg is not None and stripped:
            text_lines.append(stripped)

        pos += 1

    flush_msg()

    return TGChat(
        topic_id=meta.get("topic", ""),
        topic_name=meta.get("name", ""),
        group_name=meta.get("group", ""),
        msg_count=int(meta.get("msgs", len(messages))),
        date_from=meta.get("from", ""),
        date_to=meta.get("to", ""),
        exported=meta.get("exported", ""),
        users=users,
        media=media,
        messages=messages,
        blocks=blocks,
    )


# ── CLI: inspect ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys, json
    if len(sys.argv) < 2:
        print("Usage: tgchat.py <file.tgchat> [--stats] [--block N] [--media yt]")
        sys.exit(1)

    chat = load(sys.argv[1])

    if "--stats" in sys.argv:
        print(json.dumps(chat.stats(), indent=2))

    elif "--block" in sys.argv:
        idx = sys.argv.index("--block")
        block_id = int(sys.argv[idx + 1])
        print(chat.block_context(block_id))

    elif "--media" in sys.argv:
        idx = sys.argv.index("--media")
        mtype = sys.argv[idx + 1]
        for m in chat.iter_media(mtype):
            print(f"M{m.idx} {m.type} msg={m.msg_id} url={m.url} local={m.local}")

    else:
        # Default: print first 10 messages
        for msg in list(chat.iter_messages())[:10]:
            name = chat.user_name(msg.user_alias)
            print(f"^{msg.id} {msg.ts} {name}: {msg.text[:80]!r}")
