from pathlib import Path

OLD = '''def _outfit_status(label, desc, verb="Đã đổi sang"):
    desc = sanitize(desc, 900)
    text = f"{verb} **{label}**."
    return text + ((chr(10) + "👗 " + desc) if desc else "")

def scene_outfit_status(channel_id, verb="Đã cập nhật trang phục theo cảnh"):
    item = get_scene_outfit(channel_id) or {}
    desc = sanitize(item.get("desc"), 900)
    if not desc:
        return verb + "."
    name = sanitize(item.get("name"), 70)
    if not name:
        name = re.split(r"[.,;" + chr(10) + "]", desc, maxsplit=1)[0].strip()
    if len(name) > 70:
        name = name[:69].rstrip() + "…"
    return f"{verb}: **{name or 'Theo cảnh'}**" + chr(10) + "👗 " + desc
'''

NEW = '''STATUS_DESC_LIMIT = 300

def _status_desc(desc):
    full = sanitize(desc, 900)
    if not full:
        return ""
    if len(full) <= STATUS_DESC_LIMIT:
        return full
    hint = f"… (xem đầy đủ: {config.BOT_PREFIX} outfit)"
    return full[:STATUS_DESC_LIMIT].rstrip() + hint

def _outfit_status(label, desc, verb="Đã đổi sang"):
    desc = _status_desc(desc)
    text = f"{verb} **{label}**."
    return text + ((chr(10) + "👗 " + desc) if desc else "")

def scene_outfit_status(channel_id, verb="Đã cập nhật trang phục theo cảnh"):
    item = get_scene_outfit(channel_id) or {}
    full_desc = sanitize(item.get("desc"), 900)
    if not full_desc:
        return verb + "."
    name = sanitize(item.get("name"), 70)
    if not name:
        name = re.split(r"[.,;" + chr(10) + "]", full_desc, maxsplit=1)[0].strip()
    if len(name) > 70:
        name = name[:69].rstrip() + "…"
    return f"{verb}: **{name or 'Theo cảnh'}**" + chr(10) + "👗 " + _status_desc(full_desc)
'''

for bot in ("hina-roleplay-ai", "kei-roleplay-ai", "hoshino-roleplay-ai"):
    path = Path(bot) / "outfits.py"
    text = path.read_text(encoding="utf-8")
    if OLD not in text:
        raise SystemExit(f"{path}: status block not found")
    path.write_text(text.replace(OLD, NEW, 1), encoding="utf-8")
    print("patched", path)
print("DONE")
