"""Import public Maxroll planner profiles and present their build targets."""
import json
import re
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from affix_rows import affix_row, ordered_affix_rows, short_affix_name
from aspects_data import clean_aspect_search, lookup_aspect
from d2core import d2core_bd_id, fetch_d2core
from d4builds import fetch_d4builds_build
from maxroll import fetch_maxroll_build

# Display names for the import-URL hover tip (keep in sync with fetch_build hosts).
SUPPORTED_BUILD_SOURCES = (
    ("暗黑核（D2Core）", "D2Core"),
    ("Maxroll", "Maxroll"),
    ("D4Builds", "D4Builds"),
    ("Mobalytics", "Mobalytics"),
    ("InfinityBuilds", "InfinityBuilds"),
)


_BUILD_CACHE = {}


def imported_build_key(url):
    """Return a cache key for one planner URL; D2Core ignores the variant query."""
    text = str(url or "").strip()
    bd = d2core_bd_id(text)
    if bd:
        return f"d2core:{bd}"
    return text


def build_already_imported(url, imported_urls):
    """Return True when this URL, or the same D2Core BD, has already been imported."""
    key = imported_build_key(url)
    if not key:
        return False
    return any(imported_build_key(item) == key for item in imported_urls or ())


def fetch_build(url, refresh=False):
    url = url.strip()
    host = (urlsplit(url).hostname or "").lower()
    cache_key = imported_build_key(url)
    if host in {"d2core.com", "www.d2core.com"}:
        return fetch_d2core(url, refresh=refresh)
    if not refresh and cache_key in _BUILD_CACHE:
        return _BUILD_CACHE[cache_key]
    if host in {"maxroll.gg", "www.maxroll.gg"}:
        result = fetch_maxroll_build(url)
    elif host in {"d4builds.gg", "www.d4builds.gg"}:
        result = fetch_d4builds_build(url)
    elif host in {
        "mobalytics.gg", "www.mobalytics.gg",
        "infinitybuilds.gg", "www.infinitybuilds.gg", "tools.infinitybuilds.gg",
    }:
        from planner_import import fetch_browser_build
        result = fetch_browser_build(url)
    else:
        raise ValueError(
            "Unsupported build URL: currently supports D2Core, Maxroll, D4Builds, Mobalytics, and InfinityBuilds"
        )
    _BUILD_CACHE[cache_key] = result
    return result


def fetch_maxroll(url):
    return fetch_maxroll_build(url)


def parse_profile(raw):
    envelope = json.loads(raw)
    data = envelope["data"]
    if isinstance(data, str):
        data = json.loads(data)
    profiles = data["profiles"]
    if not isinstance(profiles, list) or not profiles or not all(isinstance(p, dict) for p in profiles):
        raise ValueError("Empty or invalid Maxroll profiles")
    return envelope.get("name") or envelope.get("id") or "Maxroll", profiles, data.get("items", {})


def steps(profile, field):
    section = profile.get(field) or {}
    return [step for step in section.get("steps", []) if isinstance(step, dict)]


def gear_targets(profile, items):
    for slot, item_id in (profile.get("items") or {}).items():
        item = items.get(str(item_id), {})
        base = item.get("id", "")
        power = item.get("legendaryPower") or {}
        if base and (item.get("tracked") or "unique" in base.lower() or power.get("nid")):
            yield slot, item.get("name") or base, base, power.get("nid")


def gear_audit(profile, items):
    """Return structured slot entries and duplicate Legendary Aspect identifiers."""
    entries = []
    aspect_counts = {}
    for slot, item_id in (profile.get("items") or {}).items():
        item = items.get(str(item_id), {})
        if not isinstance(item, dict):
            continue
        base = item.get("id", "") or ""
        power = item.get("legendaryPower") or {}
        power_nid = power.get("nid")
        power_name = power.get("name") or ""
        item_name = item.get("name") or base
        item_name_en = item.get("name_en") or power_name or item_name
        rarity = str(item.get("rarity") or "").lower()
        is_unique = "unique" in base.lower() or rarity in {"unique", "mythic"}
        is_legendary = (
            not is_unique
            and (rarity == "legendary" or base.lower().startswith("affix_legendary") or bool(power_nid) or bool(power_name))
        )
        matched = None
        if is_legendary:
            matched = lookup_aspect(key=base, nid=power_nid, name=power_name or item_name)
        aspect_key = ""
        aspect_nid = int(power_nid) if power_nid else 0
        zh_name = item_name
        en_name = item_name_en
        if matched:
            aspect_key, m_nid, m_zh, m_en, _ = matched
            aspect_nid = aspect_nid or m_nid
            zh_name = m_zh or zh_name
            en_name = m_en or en_name
        elif is_legendary:
            aspect_key = base or (f"nid:{aspect_nid}" if aspect_nid else (power_name or item_name).lower())
        canonical = aspect_key.lower() if is_legendary and aspect_key else ""
        if canonical:
            aspect_counts[canonical] = aspect_counts.get(canonical, 0) + 1
        entries.append({
            "slot": str(slot),
            "itemType": str(item.get("itemType") or ""),
            "name": str(item_name),
            "base": base,
            "is_unique": is_unique,
            "is_legendary": is_legendary,
            "aspect_key": aspect_key,
            "aspect_nid": aspect_nid,
            "zh_name": zh_name,
            "en_name": en_name,
            "search_zh": clean_aspect_search(zh_name, english=False) if is_legendary else "",
            "search_en": clean_aspect_search(en_name, english=True) if is_legendary else "",
            "_canonical": canonical,
        })
    duplicates = {k for k, count in aspect_counts.items() if count > 1}
    for entry in entries:
        canon = entry.pop("_canonical")
        entry["duplicate"] = bool(canon and canon in duplicates)
    return entries, duplicates


def _board_list_field(board, key_en, key_zh, fallback_keys, english):
    raw = board.get(key_en if english else key_zh) or board.get(key_zh if english else key_en)
    if not raw:
        for fk in fallback_keys:
            if board.get(fk):
                raw = board[fk]
                break
    if isinstance(raw, dict):
        raw = raw.values()
    elif isinstance(raw, str):
        raw = (raw,)
    out = []
    for item in raw or ():
        if isinstance(item, dict):
            name = item.get("name") or item.get("id") or ""
        else:
            name = str(item or "")
        name = name.strip()
        if name:
            out.append(name)
    return out


def format_paragon_plan(board_data, english=False):
    """Return unlock/rotation lines followed by numbered Board/Legendary - Glyph pairs."""
    if not isinstance(board_data, list):
        return ()
    entries = [(idx, b) for idx, b in enumerate(board_data) if isinstance(b, dict)]
    entries.sort(key=lambda item: (
        not isinstance(item[1].get("index"), int),
        item[1].get("index") if isinstance(item[1].get("index"), int) else item[0],
    ))
    lines = []
    board_rows = []
    has_specials = False
    for pos, (_idx, board) in enumerate(entries):
        order = board.get("index") if isinstance(board.get("index"), int) else pos
        name = (
            (board.get("name_en") if english else board.get("name_zh"))
            or board.get("name")
            or str(board.get("id") or "")
        )
        legends = _board_list_field(board, "legendary_en", "legendary_zh", ("legendary", "legendaryNodes"), english)
        glyphs = _board_list_field(board, "glyphs_en", "glyphs_zh", ("glyphs", "glyph"), english)
        if legends or glyphs:
            has_specials = True
        if order <= 0:
            left_label = "Starter Node" if english else "开始节点"
        else:
            left_label = "、".join(legends) if legends else (name or f"Board {order}")
            if english and legends:
                left_label = ", ".join(legends)
        right_label = (", ".join(glyphs) if english else "、".join(glyphs)) if glyphs else ("None" if english else "无")
        board_rows.append((order, left_label, right_label))
        if order <= 0:
            continue
        rot = int(board.get("rotation") or 0) % 4
        if english:
            lines.append(f"{order}. {name} · Rotate {rot}x")
        else:
            lines.append(f"{order}、{name} · 旋转{rot}次")
    if has_specials:
        for num, (_order, left_label, right_label) in enumerate(board_rows, 1):
            sep = ". " if english else "、"
            lines.append(f"{num}{sep}{left_label} - {right_label}")
    return tuple(lines)


_SLOT_CANON = {
    "0": "helm", "head": "helm", "helm": "helm",
    "1": "chest", "torso": "chest", "chest": "chest", "chestarmor": "chest",
    "2": "gloves", "hands": "gloves", "gloves": "gloves",
    "3": "legs", "legs": "legs", "pants": "legs",
    "4": "boots", "feet": "boots", "boots": "boots",
    "5": "weapon", "mainhand": "weapon", "weapon": "weapon", "2hweapon": "weapon",
    "6": "offhand", "offhand": "offhand",
    "7": "ring", "ring1": "ring", "ring2": "ring", "ring": "ring",
    "8": "amulet", "neck": "amulet", "amulet": "amulet",
    "9": "weapon", "10": "weapon", "11": "offhand", "12": "offhand",
}


def canonical_slot(raw_slot):
    """Map D2Core/Maxroll slot names or numeric keys to canonical gear categories."""
    text = str(raw_slot or "").strip().lower()
    if text in _SLOT_CANON:
        return _SLOT_CANON[text]
    for prefix, target in (
        ("helm", "helm"), ("chest", "chest"), ("glove", "gloves"),
        ("pant", "legs"), ("leg", "legs"), ("boot", "boots"),
        ("amulet", "amulet"), ("neck", "amulet"), ("ring", "ring"),
        ("offhand", "offhand"), ("focus", "offhand"), ("shield", "offhand"),
        ("totem", "offhand"),
    ):
        if prefix in text:
            return target
    if any(w in text for w in ("weapon", "staff", "wand", "sword", "axe", "mace", "bow", "scythe", "polearm", "glaive")):
        return "weapon"
    return text or "other"


def build_gear_targets(profile, items):
    """Return (slot_affixes_zh, slot_affixes_en, uniques_lower) for hover tooltip scoring."""
    slot_zh, slot_en, uniques = {}, {}, set()
    for slot, item_id in (profile.get("items") or {}).items():
        item = items.get(str(item_id), {})
        if not isinstance(item, dict):
            continue
        base = (item.get("id") or "").lower()
        name = (item.get("name") or "").strip()
        if "unique" in base and name:
            uniques.add(name.lower())
        canon = canonical_slot(item.get("itemType") or slot)
        zh_list = slot_zh.setdefault(canon, [])
        for aff in item.get("affixes_zh") or ():
            if aff and aff not in zh_list:
                zh_list.append(aff)
        en_list = slot_en.setdefault(canon, [])
        for aff in item.get("affixes_en") or ():
            if aff and aff not in en_list:
                en_list.append(aff)
    return (
        {k: tuple(v) for k, v in slot_zh.items()},
        {k: tuple(v) for k, v in slot_en.items()},
        uniques,
    )


def _clean_sidebar_affix_row(row):
    """侧栏展示前再收一次短名，兼容旧导入里残留的乘号。"""
    if isinstance(row, dict):
        name = short_affix_name(row.get("name"))
        if not name:
            return None
        return affix_row(name, tempered=row.get("tempered"), masterwork=row.get("masterwork"))
    name = short_affix_name(row)
    return affix_row(name) if name else None


def _sidebar_affix_rows(item, english=False):
    """优先使用导入时保留的回火/精造标记，旧数据回退为纯名称。"""
    rows = item.get("affix_rows_en" if english else "affix_rows_zh")
    if not rows:
        rows = item.get("affixes_en" if english else "affixes_zh") or ()
    cleaned = []
    for row in rows:
        item_row = _clean_sidebar_affix_row(row)
        if item_row:
            cleaned.append(item_row)
    return ordered_affix_rows(cleaned)


def _sidebar_gear_entry(item, english=False):
    key = (item.get("id") or "").strip()
    power = item.get("legendaryPower") or {}
    power_nid = power.get("nid")
    power_name = (power.get("name") or "").strip()
    raw_name = (item.get("name") or "").strip()
    raw_en = (item.get("name_en") or power_name or "").strip()
    rarity = (item.get("rarity") or "").strip().lower()
    low_key = key.lower()
    if not rarity:
        if "mythic" in low_key:
            rarity = "mythic"
        elif "unique" in low_key:
            rarity = "unique"
    matched = None
    if rarity not in {"unique", "mythic"}:
        matched = lookup_aspect(key=key, nid=power_nid, name=power_name or raw_name)
    m_zh = matched[2] if matched else ""
    m_en = matched[3] if matched else ""
    name = (m_en if english else m_zh) or (raw_en if english else raw_name) or raw_name or raw_en
    sockets = (item.get("sockets_en") if english else item.get("sockets_zh")) or ""
    if not rarity and (matched or low_key.startswith("affix_legendary") or power_nid or power_name):
        rarity = "legendary"
    return name, sockets, rarity, _sidebar_affix_rows(item, english=english)


def _format_sidebar_slot(slot_label, entry, english=False):
    if entry is None:
        empty_power = "Empty" if english else "空槽位"
        return (slot_label, empty_power, slot_label, "empty", ())
    name, sockets, rarity, affix_rows = entry
    power_line = name or slot_label
    gem_line = f"{slot_label} · {sockets}" if sockets else f"{slot_label} · {'No gem' if english else '无镶嵌'}"
    return (slot_label, power_line, gem_line, rarity, affix_rows)


def build_sidebar_panel_data(profile, items, english=False):
    """Build 2-column (Aspect + Gem) gear rows and 7-node talisman wheel data for sidebar overlay."""
    if not isinstance(profile, dict):
        return None
    buckets = {}
    rings = []
    extra_weapons = []
    for slot, item_id in (profile.get("items") or {}).items():
        item = (items or {}).get(str(item_id))
        if not isinstance(item, dict):
            continue
        entry = _sidebar_gear_entry(item, english=english)
        if not entry[0] and not entry[1]:
            continue
        raw_slot = str(slot or "").strip()
        canon = canonical_slot(item.get("itemType") or raw_slot)
        if canon == "ring":
            rings.append(entry)
        elif canon == "weapon":
            if "weapon" not in buckets:
                buckets["weapon"] = entry
            else:
                extra_weapons.append(entry)
        elif canon not in buckets:
            buckets[canon] = entry
    if rings:
        buckets["ring1"] = rings[0]
    if len(rings) > 1:
        buckets["ring2"] = rings[1]
    if "offhand" not in buckets and extra_weapons:
        buckets["offhand"] = extra_weapons[0]

    if english:
        left_specs = (("helm", "Helm"), ("chest", "Chest"), ("gloves", "Gloves"),
                      ("legs", "Legs"), ("boots", "Boots"), ("weapon", "Weapon"))
        right_specs = (("amulet", "Amulet"), ("ring1", "Ring 1"),
                       ("ring2", "Ring 2"), ("offhand", "Offhand"))
    else:
        left_specs = (("helm", "头盔"), ("chest", "胸部"), ("gloves", "手套"),
                      ("legs", "裤子"), ("boots", "靴子"), ("weapon", "武器"))
        right_specs = (("amulet", "护符"), ("ring1", "戒指"),
                       ("ring2", "戒指"), ("offhand", "副手"))

    left_rows = tuple(_format_sidebar_slot(lbl, buckets.get(k), english=english) for k, lbl in left_specs)
    right_rows = tuple(_format_sidebar_slot(lbl, buckets.get(k), english=english) for k, lbl in right_specs)

    raw_tals = profile.get("talismans_data") or ()
    talisman_nodes = []
    has_talisman = False
    if raw_tals:
        for i in range(min(7, len(raw_tals))):
            entry = raw_tals[i] if isinstance(raw_tals[i], dict) else {}
            tname = (entry.get("en") if english else entry.get("zh")) or ""
            qual = str(entry.get("quality") or "").strip()
            if tname:
                has_talisman = True
            talisman_nodes.append((tname, qual))
        while len(talisman_nodes) < 7 and has_talisman:
            talisman_nodes.append(("", ""))
    elif profile.get("talismans"):
        for i, key in enumerate((profile.get("talismans") or [])[:7]):
            tname = str(key or "").strip()
            if tname:
                has_talisman = True
            talisman_nodes.append((tname, "Legendary" if i == 0 else ""))
        while len(talisman_nodes) < 7 and has_talisman:
            talisman_nodes.append(("", ""))

    has_gear = bool(buckets)
    if not has_gear and not has_talisman:
        return None
    return {
        "left": left_rows if has_gear else (),
        "right": right_rows if has_gear else (),
        "talismans": tuple(talisman_nodes) if has_talisman else (),
    }


def build_aspect_targets(profile, items):
    """Return (aspect_keys, aspect_nids, names_lower) required by a build profile."""
    keys, nids, names = set(), set(), set()
    entries, _ = gear_audit(profile, items)
    for entry in entries:
        if not entry["is_legendary"]:
            continue
        if entry["aspect_key"]:
            keys.add(entry["aspect_key"].lower())
        if entry["aspect_nid"]:
            nids.add(int(entry["aspect_nid"]))
        for name in (entry["zh_name"], entry["en_name"], entry["name"]):
            if name:
                names.add(name.strip().lower())
    return keys, nids, names
