# tgchat

A compact format and parser library for Telegram chat exports.

## What is `.tgchat`?

`.tgchat` is a compressed, structured format for Telegram JSON exports. It is:

- **4–8× smaller** than raw JSON exports (5–7× average)
- **LLM-ready** — structured for chunking, context windows, and retrieval
- **Media-aware** — tracks YouTube links, Amazon products, photos, and more
- **Extensible** — `local=` and `transcript=` fields for enrichment pipelines

## Files

| File | Purpose |
|------|---------|
| `SPEC.md` | Full format specification |
| `convert.py` | Converts Telegram JSON exports → `.tgchat` |
| `tgchat.py` | Parser library |

## Usage

### Convert

```bash
python convert.py result.json output.tgchat
```

### Parse

```python
from tgchat import load

chat = load("topic.tgchat")

# Iterate messages
for msg in chat.iter_messages():
    print(msg)

# Get all YouTube links
for media in chat.iter_media("yt"):
    print(media)

# LLM-ready context block (last N messages)
context = chat.block_context(15)
```

## Format at a glance

See [SPEC.md](SPEC.md) for the full specification.

## License

MIT
