#!/usr/bin/env python3
"""Convert Telegram JSON exports to TGCHAT/1 format.

Usage:
    python tgchat/convert.py exports/topic_001097.json
    python tgchat/convert.py exports/topic_001097.json -o tgchat/topic_001097.tgchat

Output goes to tgchat/<slug>.tgchat by default.
"""

import json
import re
import sys
from pathlib import Path
from datetime import datetime, timezone

OUT_DIR = Path("tgchat")

# YouTube URL patterns → extract video ID
YT_RE = re.compile(
    r'(?:youtube\.com/(?:watch\?v=|shorts/|embed/)|youtu\.be/)([A-Za-z0-9_-]{11})'
)
# Amazon ASIN pattern
AMAZON_ASIN_RE = re.compile(
    r'/(?:dp|gp/product|exec/obidos/ASIN)/([A-Z0-9]{10})', re.IGNORECASE
)

TOPIC_NAMES = {
    "topic_001097": "Aesthetics & Looksmaxxing",
    "topic_000003": "Nourishment",
    "topic_000458": "Physique & Exercise",
    "topic_002230": "Mind & Spirit",
    "topic_000016": "Cleanse",
    "topic_001096": "Relationships & Game",
    "topic_000017": "Wealth & Biz",
    "topic_000018": "Reality Exploration & Mysteries",
    "topic_000004": "Quest Room",
    "topic_001140": "Questing & Routines",
    "topic_001043": "Books & PDFs",
    "topic_000472": "Music Lounge",
    "topic_021222": "MAIN CHAT",
    "topic_001111": "The Open Market",
    "topic_000001": "Introduction Room",
}


def extract_domain(url: str) -> str:
    m = re.match(r'https?://([^/]+)', url)
    if not m:
        return ""
    d = m.group(1).lower()
    return d[4:] if d.startswith("www.") else d


def fmt_ts(iso: str) -> str:
    """Trim ISO timestamp to minute precision, strip seconds/tz."""
    return iso[:16].replace(" ", "T").rstrip("Z")


def fmt_group(grouped_id) -> str:
    """Truncate group ID to 8 hex chars for compactness."""
    if not grouped_id:
        return ""
    return format(int(grouped_id) & 0xFFFFFFFF, "08x")


def parse_reactions(reactions_obj) -> list[tuple[str, int]]:
    """Extract [(emoji, count), ...] from Telegram reactions blob."""
    if not reactions_obj:
        return []
    results = []
    for r in reactions_obj.get("results", []):
        emoji = r.get("reaction", {}).get("emoticon", "")
        count = r.get("count", 1)
        if emoji:
            results.append((emoji, count))
    return results


def convert(export_path: Path, out_path: Path | None = None) -> Path:
    data = json.loads(export_path.read_text(encoding="utf-8"))
    msgs = data["messages"]
    raw_topic = data.get("topic", "")
    if isinstance(raw_topic, dict):
        topic_id = str(raw_topic.get("id", export_path.stem.replace("topic_", "")))
    else:
        topic_id = str(raw_topic) if raw_topic else export_path.stem.replace("topic_", "")
    slug = export_path.stem

    if out_path is None:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        out_path = OUT_DIR / f"{slug}.tgchat"

    # ── Pass 1: build user index ──────────────────────────────────────────────
    user_alias: dict[int, int] = {}
    alias_counter = 0
    for m in msgs:
        uid = m.get("sender_id")
        if uid and uid not in user_alias:
            alias_counter += 1
            user_alias[uid] = alias_counter

    # ── Pass 2: build media index ─────────────────────────────────────────────
    media_entries: list[dict] = []
    media_by_msg: dict[int, list[int]] = {}  # msg_id → [media_idx, ...]
    media_counter = 0

    # Track album groups: grouped_id → first media index for labelling
    group_labels: dict[str, str] = {}
    group_counter = 0

    for m in msgs:
        mid = m["id"]
        mtype = m.get("media_type")
        mref = m.get("media_ref") or ""
        text = m.get("text") or ""
        grouped_id = m.get("grouped_id")

        if not mtype:
            continue

        entry: dict = {"msg": mid}

        # Album group label
        if grouped_id:
            gkey = str(grouped_id)
            if gkey not in group_labels:
                group_counter += 1
                group_labels[gkey] = f"G{group_counter}"
            entry["group"] = group_labels[gkey]

        if mtype == "photo":
            entry["type"] = "photo"

        elif mtype == "sticker":
            entry["type"] = "sticker"

        elif mtype == "gif":
            entry["type"] = "gif"

        elif mtype == "video":
            entry["type"] = "video"
            if mref and "/" in mref:
                entry["mime"] = mref

        elif mtype == "voice":
            entry["type"] = "voice"
            # duration not in current export, placeholder
            # transcript filled by a separate whisper pass

        elif mtype == "document":
            entry["type"] = "document"
            if mref:
                entry["mime"] = mref

        elif mtype == "poll":
            entry["type"] = "poll"
            # poll question not in current export format

        elif mtype == "youtube":
            url = mref or ""
            if not url:
                yt_m = YT_RE.search(text)
                url = f"https://www.youtube.com/watch?v={yt_m.group(1)}" if yt_m else ""
            vid = ""
            yt_m2 = YT_RE.search(url)
            if yt_m2:
                vid = yt_m2.group(1)
            entry["type"] = f"yt={vid}" if vid else "yt"
            if url:
                entry["url"] = url

        elif mtype == "webpage":
            url = mref or ""
            domain = extract_domain(url) if url else ""
            # Check if Amazon
            asin_m = AMAZON_ASIN_RE.search(url)
            if asin_m and "amazon." in domain:
                entry["type"] = f"amazon={asin_m.group(1)}"
                entry["asin"] = asin_m.group(1)
            else:
                entry["type"] = f"link={domain}" if domain else "link"
            if url:
                entry["url"] = url

        else:
            entry["type"] = mtype

        media_counter += 1
        entry["idx"] = media_counter
        media_entries.append(entry)
        media_by_msg.setdefault(mid, []).append(media_counter)

    # ── Compute date range ────────────────────────────────────────────────────
    dated = [m for m in msgs if m.get("date")]
    date_from = fmt_ts(min(m["date"] for m in dated))[:10] if dated else ""
    date_to   = fmt_ts(max(m["date"] for m in dated))[:10] if dated else ""
    today     = datetime.now(timezone.utc).date().isoformat()

    topic_name = TOPIC_NAMES.get(slug, data.get("topic_name", ""))

    # ── Write output ──────────────────────────────────────────────────────────
    lines: list[str] = []

    # Header
    lines.append("TGCHAT/1")
    lines.append(f"topic={topic_id}")
    if topic_name:
        lines.append(f"name={topic_name}")
    lines.append("group=TheGuildHalls")
    lines.append(f"msgs={len(msgs)}")
    if date_from:
        lines.append(f"from={date_from}")
    if date_to:
        lines.append(f"to={date_to}")
    lines.append(f"exported={today}")
    lines.append("")

    # USERS
    lines.append("USERS")
    for uid, alias in user_alias.items():
        lines.append(f"{alias} {uid}")
    lines.append("")

    # MEDIA
    if media_entries:
        lines.append("MEDIA")
        for e in media_entries:
            idx = e["idx"]
            mtype_str = e["type"]
            parts = [f"{idx}", mtype_str, f"msg={e['msg']}"]
            if "group" in e:
                parts.append(f"group={e['group']}")
            if "url" in e:
                parts.append(f"url={e['url']}")
            if "asin" in e:
                parts.append(f"asin={e['asin']}")
            if "mime" in e:
                parts.append(f"mime={e['mime']}")
            if "duration" in e:
                parts.append(f"duration={e['duration']}")
            if "transcript" in e:
                parts.append(f'transcript="{e["transcript"]}"')
            if "question" in e:
                parts.append(f'question="{e["question"]}"')
            lines.append(" ".join(parts))
        lines.append("")

    # Messages
    lines.append("---")
    lines.append("")

    for m in msgs:
        mid = m["id"]
        ts = fmt_ts(m.get("date", ""))
        uid = m.get("sender_id")
        alias = f"@{user_alias[uid]}" if uid and uid in user_alias else "@?"
        text = (m.get("text") or "").strip()

        # Build header tokens
        header_parts = [f"^{mid}", ts, alias]

        reply = m.get("reply_to_msg_id")
        if reply:
            header_parts.append(f">{reply}")

        grouped_id = m.get("grouped_id")
        if grouped_id:
            glabel = group_labels.get(str(grouped_id), "")
            if glabel:
                header_parts.append(glabel)

        media_ids = media_by_msg.get(mid, [])
        if media_ids:
            header_parts.append(f"[M{',M'.join(str(i) for i in media_ids)}]")

        reactions = parse_reactions(m.get("reactions"))
        for emoji, count in reactions:
            header_parts.append(f"+{emoji}{count}")

        if m.get("forwards"):
            header_parts.append("~")

        lines.append(" ".join(header_parts))

        # Strip URL from text if it's just a bare media URL and nothing else
        if text:
            # If text is only the media URL (common for youtube/webpage), drop it
            mref = m.get("media_ref") or ""
            if mref and text.strip() == mref.strip():
                pass  # skip — URL already captured in MEDIA
            else:
                # Remove leading media URL from text if text has more content after
                if mref and text.startswith(mref):
                    text = text[len(mref):].strip()
                if text:
                    lines.append(text)

        lines.append("")

    out_path.write_text("\n".join(lines), encoding="utf-8")

    # Stats
    orig_size = export_path.stat().st_size
    new_size = out_path.stat().st_size
    ratio = orig_size / new_size if new_size else 0
    print(f"{export_path.name} → {out_path.name}")
    print(f"  {len(msgs)} msgs, {len(media_entries)} media, {len(user_alias)} users")
    print(f"  size: {orig_size//1024}KB → {new_size//1024}KB ({ratio:.1f}× smaller)")

    return out_path


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("input", nargs="+", help="export JSON file(s)")
    p.add_argument("-o", "--output", help="output path (single file only)")
    args = p.parse_args()

    for inp in args.input:
        path = Path(inp)
        if not path.exists():
            print(f"Not found: {path}", file=sys.stderr)
            continue
        out = Path(args.output) if args.output and len(args.input) == 1 else None
        convert(path, out)
