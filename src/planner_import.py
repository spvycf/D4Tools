"""Import Mobalytics and InfinityBuilds planners, including canvas skill trees and paragon nodes.

Both sites sit behind Cloudflare, so the build document is read from a WebView2 window
after the user completes the check. Skill positions use the same Blizzard editor scale as
the D2Core and Maxroll importers. Paragon cells stay on the 21×21 board grid that
``prepare_board`` rotates.
"""
import json
import logging
import os
from pathlib import Path
import re
import sys
import threading
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from affix_rows import affix_names, affix_row, is_tempered_affix, ordered_affix_rows, short_affix_name
from paragon_highlight import prepare_board

LOGGER = logging.getLogger(__name__)

MOBALYTICS_HOSTS = {"mobalytics.gg", "www.mobalytics.gg"}
INFINITY_HOSTS = {"infinitybuilds.gg", "www.infinitybuilds.gg", "tools.infinitybuilds.gg"}
CAPTURE_MARKERS = (
    "buildVariants", "genericBuilder", "activeNodes", "skillTree",
    "\"variants\"", "paragon", "userGeneratedDocumentBySlug",
)
# Blizzard skill-tree editor coordinates -> the screen space skill_highlight matches.
SKILL_X_SCALE = 0.1299629623
SKILL_Y_SCALE = 0.2437424455
BOARD_SIZE = 21
CATALOG_BASE = "https://tools.infinitybuilds.gg/datasets/diablo4/en/"
CATALOG_FILES = (
    "skills-layouts.json", "paragon-boards.json", "paragon-nodes.json", "glyphs.json",
    "gear-items.json", "gear-aspects.json", "gear-affixes.json", "charms.json",
)
_INSTANCE_PREFIX = re.compile(r"^(?:item|aspect)-\d+-")
_NODE_XY = re.compile(r"-x(\d+)-y(\d+)$", re.IGNORECASE)
_CLASS_ID = re.compile(r'"classId"\s*:\s*"([a-z]+)"')
_RANK_FIELDS = ("rank", "points", "pointsAssigned", "allocatedPoints", "allocated", "ranks")
_ID_FIELDS = ("id", "nodeId", "skillId", "slug", "powerName")
_SKIP_WALK = {"genericBuilder", "gear", "paragon", "talisman", "modifiers", "affixes", "items"}

_catalog_lock = threading.Lock()
_catalog_cache = None


class BrowserImportError(ValueError):
    """Import failure that should be shown in the user's language."""

    def __init__(self, zh, en):
        super().__init__(en)
        self.zh = zh
        self.en = en


def browser_build_host(url):
    """Return ``mobalytics`` or ``infinitybuilds`` when ``url`` is a planner page."""
    parsed = urlsplit(str(url or "").strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or parsed.path in {"", "/"}:
        return None
    if host in MOBALYTICS_HOSTS and parsed.path.startswith("/diablo-4/"):
        return "mobalytics"
    if host in INFINITY_HOSTS:
        return "infinitybuilds"
    return None


def response_worth_capturing(url, text):
    """True when a response body is likely a build, skill tree, or paragon payload."""
    sample = str(text or "")
    if len(sample) < 40 or sample.lstrip()[:1] not in "{[<":
        return False
    haystack = (sample[:12000] + "\n" + str(url or "")).lower()
    return any(marker.lower() in haystack for marker in CAPTURE_MARKERS)


def fetch_browser_build(url, capture=None, catalog=None):
    """Load one Mobalytics or InfinityBuilds URL into ``(title, profiles, items)``."""
    kind = browser_build_host(url)
    if kind is None:
        raise ValueError("https://mobalytics.gg/diablo-4/... or https://infinitybuilds.gg/...")
    catalog_thread = None
    catalog_box = {}
    if capture is None:
        from webview_host import capture_planner_page
        if catalog is None and sys.platform == "win32":
            catalog_thread = threading.Thread(
                target=_load_catalog_into, args=(catalog_box,), name="d4tools-infinity-catalog", daemon=True,
            )
            catalog_thread.start()
        capture = capture_planner_page(url)
    if not capture:
        if catalog_thread is not None:
            catalog_thread.join(timeout=0.2)
        raise BrowserImportError(
            "已取消导入。请在验证通过并看到构筑页后，点击「读取构筑」。",
            "Import cancelled. After the check, open the build and choose Read build.",
        )
    if catalog is None:
        if catalog_thread is not None:
            catalog_thread.join()
            catalog = catalog_box.get("value") or {}
        else:
            catalog = _load_catalog_into(catalog_box)
    return parse_planner_capture(url, capture, catalog or {})


def _load_catalog_into(box):
    try:
        box["value"] = load_infinity_catalog()
    except (OSError, ValueError, TypeError, KeyError):
        LOGGER.warning("InfinityBuilds catalog is unavailable; skill and paragon layout may be partial", exc_info=True)
        box["value"] = {}
    return box["value"]


def load_infinity_catalog():
    """Download (and cache) the public skill, paragon, and gear datasets."""
    global _catalog_cache
    with _catalog_lock:
        if _catalog_cache is not None:
            return _catalog_cache
        cache_dir = _catalog_dir()
        raw = {}
        for name in CATALOG_FILES:
            path = cache_dir / name
            if not path.is_file():
                _download_catalog_file(name, path)
            try:
                raw[name] = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                LOGGER.warning("Could not read cached catalog %s", name, exc_info=True)
        _catalog_cache = _index_catalog(raw)
        return _catalog_cache


def parse_planner_capture(url, capture, catalog=None):
    """Turn a WebView2 capture into the profile tuple the build window already renders."""
    catalog = catalog or {}
    documents = _capture_documents(capture if isinstance(capture, dict) else {})
    if browser_build_host(url) == "infinitybuilds" or _has_infinity_variant(documents):
        parsed = _parse_infinity(url, documents, catalog)
        if parsed is not None:
            return parsed
    parsed = _parse_mobalytics(url, documents, catalog)
    if parsed is not None:
        return parsed
    parsed = _parse_infinity(url, documents, catalog)
    if parsed is not None:
        return parsed
    raise BrowserImportError(
        "页面里没有读到构筑数据。请确认打开的是构筑页，而不是验证页。",
        "No build data was found. Open the build page itself, not the verification page.",
    )


def _catalog_dir():
    root = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "D4HelltideOverlay" / "infinity-catalog"
    version = "current"
    try:
        manifest = _fetch_json(CATALOG_BASE + "manifest.json")
        version = re.sub(r"[^A-Za-z0-9._-]", "_", str(manifest.get("version") or "current"))
    except (OSError, ValueError, TypeError):
        LOGGER.debug("Could not read InfinityBuilds catalog manifest", exc_info=True)
    folder = root / version
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _download_catalog_file(name, path):
    payload = _fetch_json(CATALOG_BASE + name)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def _fetch_json(url):
    with urlopen(Request(url, headers={"User-Agent": "D4Tools/1.0"}), timeout=30) as response:
        raw = response.read(30_000_001)
    if len(raw) > 30_000_000:
        raise ValueError("Catalog response exceeds 30 MB")
    return json.loads(raw)


def _index_catalog(raw):
    skills = ((raw.get("skills-layouts.json") or {}).get("skills") or {}).get("layouts") or {}
    paragon = (raw.get("paragon-boards.json") or {}).get("paragon") or {}
    node_doc = (raw.get("paragon-nodes.json") or {}).get("paragon") or {}
    glyph_doc = (raw.get("glyphs.json") or {}).get("paragon") or {}
    gear = (raw.get("gear-items.json") or {}).get("gear") or {}
    items = {}
    for key in ("items", "uniques", "mythics"):
        for record in gear.get(key) or ():
            if isinstance(record, dict) and record.get("id"):
                items[str(record["id"])] = record
    return {
        "layouts": {str(class_id): (layout.get("nodes") or []) for class_id, layout in skills.items() if isinstance(layout, dict)},
        "boards": [board for board in paragon.get("boards") or () if isinstance(board, dict)],
        "paragon_nodes": {str(node["id"]): node for node in node_doc.get("nodes") or () if isinstance(node, dict) and node.get("id")},
        "glyphs": _label_index(glyph_doc.get("glyphs")),
        "items": items,
        "aspects": _label_index(((raw.get("gear-aspects.json") or {}).get("gear") or {}).get("aspects")),
        "affixes": _label_index(((raw.get("gear-affixes.json") or {}).get("gear") or {}).get("affixes")),
        "charms": _label_index(_collect_records(raw.get("charms.json"))),
    }


def _label_index(records):
    indexed = {}
    for record in records or ():
        if isinstance(record, dict) and record.get("id"):
            indexed[str(record["id"])] = str(record.get("label") or record["id"])
    return indexed


def _collect_records(value):
    found = []
    if isinstance(value, dict):
        if value.get("id") and value.get("label"):
            found.append(value)
        for child in value.values():
            found.extend(_collect_records(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(_collect_records(child))
    return found


def _capture_documents(capture):
    documents = []
    state = capture.get("state")
    if isinstance(state, str):
        state = _json_or_none(state)
    if isinstance(state, (dict, list)):
        documents.append(state)
    for body in capture.get("bodies") or ():
        if isinstance(body, (dict, list)):
            documents.append(body)
    for text in list(capture.get("scripts") or ()) + list(capture.get("texts") or ()):
        documents.extend(_documents_from_text(str(text or "")))
    return documents


def _documents_from_text(text):
    found = []
    stripped = text.strip()
    prefix = "window.__PRELOADED_STATE__="
    if prefix in stripped:
        payload = stripped[stripped.find(prefix) + len(prefix):].strip()
        if payload.endswith(";"):
            payload = payload[:-1]
        value = _json_or_none(payload)
        if value is not None:
            found.append(value)
    needle = "self.__next_f.push("
    start = 0
    while True:
        index = text.find(needle, start)
        if index < 0:
            break
        try:
            value, end = json.JSONDecoder().raw_decode(text, index + len(needle))
        except json.JSONDecodeError:
            start = index + len(needle)
            continue
        start = end
        if isinstance(value, list) and len(value) >= 2 and isinstance(value[1], str):
            parsed = _json_or_none(value[1])
            if isinstance(parsed, (dict, list)):
                found.append(parsed)
            found.extend(_json_values(value[1]))
            variants = _decode_key(value[1], "variants")
            if variants is not None:
                class_match = _CLASS_ID.search(value[1])
                title_match = re.search(r'"(?:title|name|buildName)"\s*:\s*"([^"]+)"', value[1])
                found.append({
                    "classId": class_match.group(1) if class_match else "",
                    "title": title_match.group(1) if title_match else "",
                    "variants": variants,
                })
        elif isinstance(value, (dict, list)):
            found.append(value)
    if not found and ('"variants"' in text or "buildVariants" in text):
        found.extend(_json_values(text))
    return found


def _json_values(text):
    values = []
    for key in ("variants", "buildVariants", "data"):
        decoded = _decode_key(text, key)
        if isinstance(decoded, (dict, list)):
            values.append({key: decoded} if not isinstance(decoded, dict) else decoded)
    return values


def _decode_key(text, key):
    needle = f'"{key}":'
    index = text.find(needle)
    if index < 0:
        return None
    try:
        value, _end = json.JSONDecoder().raw_decode(text, index + len(needle))
    except json.JSONDecodeError:
        return None
    return value


def _json_or_none(text):
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def _has_infinity_variant(documents):
    return any(_infinity_variants(document) for document in documents)


def _parse_mobalytics(url, documents, catalog):
    selected = _variant_query(url)
    for document in documents:
        build = _mobalytics_build(document)
        if not build or not build["variants"]:
            continue
        title = build["name"] or "Mobalytics"
        profiles = []
        items = {}
        chosen = _choose_variant_id(build["variants"], selected, build["first_id"])
        for index, (variant_id, variant) in enumerate(build["variants"].items()):
            profile_items, profile = _mobalytics_profile(
                variant, build["variant_titles"].get(variant_id) or variant.get("name") or f"Variant {index + 1}",
                build["class_name"], catalog, items, len(profiles),
            )
            items.update(profile_items)
            profile["_default"] = variant_id == chosen
            profiles.append(profile)
        if profiles:
            return title, profiles, items
    return None


def _mobalytics_build(document):
    data = {}
    tags = []
    titles = {}
    first_id = ""
    for node in _walk_maps(document):
        if "userGeneratedDocumentBySlug" in node:
            doc = node["userGeneratedDocumentBySlug"]
            if isinstance(doc, dict):
                outer = doc.get("data") if isinstance(doc.get("data"), dict) else {}
                inner = outer.get("data") if isinstance(outer.get("data"), dict) else {}
                if inner and not data:
                    data = inner
                tag_data = outer.get("tags") if isinstance(outer.get("tags"), dict) else {}
                tags.extend(tag for tag in tag_data.get("data") or () if isinstance(tag, dict))
        if isinstance(node.get("buildVariants"), dict) and not data:
            data = {"name": node.get("name") or "", "buildVariants": node["buildVariants"]}
        children = node.get("childrenVariants")
        if isinstance(children, list):
            for child in children:
                if not isinstance(child, dict):
                    continue
                if child.get("id") and not first_id:
                    first_id = str(child["id"])
                if child.get("id") and child.get("title"):
                    titles.setdefault(str(child["id"]), str(child["title"]))
    variants = {}
    raw_variants = data.get("buildVariants") if isinstance(data.get("buildVariants"), dict) else {}
    for variant in raw_variants.get("values") or ():
        if isinstance(variant, dict) and variant.get("id"):
            variants[str(variant["id"])] = variant
    if not variants:
        return None
    class_name = ""
    for tag in tags:
        if str(tag.get("groupSlug") or "") == "class":
            class_name = str(tag.get("name") or "").strip().lower()
            break
    return {
        "name": str(data.get("name") or "Mobalytics"),
        "class_name": class_name,
        "variants": variants,
        "variant_titles": titles,
        "first_id": first_id or next(iter(variants)),
    }


def _mobalytics_profile(variant, name, class_name, catalog, items, offset):
    gear_items = {}
    slots = ((variant.get("genericBuilder") or {}).get("slots") if isinstance(variant.get("genericBuilder"), dict) else None) or []
    talismans = []
    for slot in slots:
        if not isinstance(slot, dict):
            continue
        entity = slot.get("gameEntity") if isinstance(slot.get("gameEntity"), dict) else {}
        entity_type = str(entity.get("type") or "")
        nested = entity.get("entity") if isinstance(entity.get("entity"), dict) else {}
        title = str(nested.get("title") or entity.get("title") or "").strip()
        slot_name = str(slot.get("gameSlotSlug") or entity_type or "gear")
        if entity_type in {"charms", "seals"} and title:
            talismans.append((0 if entity_type == "seals" else 1, title, "Legendary" if entity_type == "seals" else ""))
            continue
        if not title:
            continue
        modifiers = entity.get("modifiers") if isinstance(entity.get("modifiers"), dict) else {}
        affix_rows = []
        seen = set()
        for key in ("gearStats", "implicitStats"):
            for affix in modifiers.get(key) or ():
                if not isinstance(affix, dict):
                    continue
                raw_id = str(affix.get("id") or affix.get("name") or "")
                label = short_affix_name(_humanize_slug(raw_id))
                if label and label not in seen:
                    seen.add(label)
                    affix_rows.append(affix_row(label, tempered=is_tempered_affix(raw_id, affix.get("tempered"))))
        rarity = "unique" if entity_type == "uniqueItems" else "legendary" if entity_type == "aspects" else ""
        item_id = f"m{offset}:{slot_name}"
        gear_items[slot_name] = item_id
        items[item_id] = _item_record(title, slot_name, rarity, affix_rows, title if rarity == "legendary" else "")
    skill_ranks, _points = _skills_from_object(variant)
    screen_nodes = _screen_nodes(class_name, skill_ranks, _point_clouds([variant]), catalog)
    paragon = _mobalytics_paragon(variant.get("paragon") if isinstance(variant.get("paragon"), dict) else {}, class_name, catalog)
    profile = _profile(name, gear_items, skill_ranks, screen_nodes, paragon, _talisman_nodes(talismans))
    return {}, profile


def _parse_infinity(url, documents, catalog):
    selected = _variant_query(url)
    for document in documents:
        class_name, variants = _infinity_variants(document)
        if not variants:
            continue
        title = _infinity_title(document) or "InfinityBuilds"
        profiles = []
        items = {}
        chosen = _choose_variant_index(variants, selected)
        for index, variant in enumerate(variants):
            if not isinstance(variant, dict):
                continue
            profile = _infinity_profile(variant, class_name, catalog, items, len(profiles))
            profile["_default"] = index == chosen
            profiles.append(profile)
        if profiles:
            return title, profiles, items
    return None


def _infinity_variants(document):
    if isinstance(document, dict) and isinstance(document.get("variants"), list):
        return str(document.get("classId") or ""), document["variants"]
    for node in _walk_maps(document):
        variants = node.get("variants")
        if isinstance(variants, list) and variants and all(isinstance(entry, dict) for entry in variants):
            if any(isinstance(entry.get("gear"), list) or isinstance(entry.get("paragon"), dict) for entry in variants):
                return str(node.get("classId") or ""), variants
    return "", []


def _infinity_title(document):
    if isinstance(document, dict):
        for key in ("title", "name", "buildName"):
            if isinstance(document.get(key), str) and document[key].strip():
                return document[key].split("|")[0].strip()
    return ""


def _infinity_profile(variant, class_name, catalog, items, offset):
    gear_items = {}
    for piece in variant.get("gear") or ():
        if not isinstance(piece, dict):
            continue
        slot_name = str(piece.get("slot") or "gear")
        item_id = f"i{offset}:{slot_name}:{piece.get('itemId') or ''}"
        record = _infinity_item(piece, catalog)
        if record is None:
            continue
        gear_items[slot_name] = item_id
        items[item_id] = record
    skill_ranks, _points = _skills_from_object(variant)
    screen_nodes = _screen_nodes(class_name or str(variant.get("classId") or ""), skill_ranks, _point_clouds([variant]), catalog)
    paragon = _infinity_paragon(variant.get("paragon") if isinstance(variant.get("paragon"), dict) else {}, catalog)
    name = str(variant.get("name") or variant.get("title") or "Variant")
    return _profile(name, gear_items, skill_ranks, screen_nodes, paragon, _infinity_talismans(variant.get("talisman"), catalog))


def _infinity_item(piece, catalog):
    items = catalog.get("items") or {}
    aspects = catalog.get("aspects") or {}
    affixes = catalog.get("affixes") or {}
    item = items.get(_canonical_id(piece.get("itemId"))) or items.get(str(piece.get("itemId") or ""))
    aspect_id = _canonical_id(piece.get("aspectId"))
    aspect = aspects.get(aspect_id) or aspects.get(str(piece.get("aspectId") or ""))
    kind = str(piece.get("kind") or (item or {}).get("rarity") or "").lower()
    if "mythic" in kind:
        rarity = "mythic"
    elif "unique" in kind:
        rarity = "unique"
    elif aspect or "legend" in kind or "aspect" in kind:
        rarity = "legendary"
    else:
        rarity = ""
    title = ""
    if rarity == "legendary" and aspect:
        title = aspect
    elif item:
        title = str(item.get("label") or "")
    title = title or aspect or str(piece.get("itemId") or piece.get("aspectId") or "")
    if not title:
        return None
    affix_rows = []
    seen = set()
    for affix in piece.get("affixes") or ():
        if not isinstance(affix, dict):
            continue
        affix_id = str(affix.get("affixId") or "")
        label = short_affix_name(affixes.get(affix_id) or _humanize_slug(affix_id))
        if label and label not in seen:
            seen.add(label)
            affix_rows.append(affix_row(label, tempered=is_tempered_affix(affix_id, affix.get("tempered"))))
    return _item_record(title, str(piece.get("slot") or ""), rarity, affix_rows, aspect or "")


def _item_record(title, slot_name, rarity, affixes, aspect_name):
    slug = re.sub(r"\s+", "_", title.strip().lower())
    if rarity == "mythic":
        base = f"mythic_{slug}"
    elif rarity == "unique":
        base = f"unique_{slug}"
    else:
        base = slug
    rows = ordered_affix_rows(
        row if isinstance(row, dict) else affix_row(short_affix_name(row))
        for row in (affixes or ())
    )
    names = affix_names(rows)
    return {
        "id": base,
        "name": title,
        "name_en": title,
        "itemType": slot_name,
        "rarity": rarity,
        "tracked": bool(rarity or title),
        "legendaryPower": {"name": aspect_name or title} if rarity == "legendary" else None,
        "affixes_zh": names,
        "affixes_en": names,
        "affix_rows_zh": rows,
        "affix_rows_en": rows,
    }


def _profile(name, gear_items, skill_ranks, screen_nodes, paragon, talismans):
    return {
        "name": name,
        "items": gear_items,
        "skillBar": [],
        "skillTree": {"steps": [{"name": name, "data": skill_ranks}]} if skill_ranks else {},
        "paragon": {"steps": [{"name": name, "data": paragon}]} if paragon else {},
        "specialization": None,
        "talismans": [entry["key"] for entry in talismans if entry.get("key")],
        "talismans_data": tuple(talismans),
        "screenNodes": screen_nodes,
    }


def _skills_from_object(variant):
    ranks = {}
    found = False
    for key in ("skills", "skillTree", "skillNodes", "allocatedSkills", "assignedSkills"):
        before = len(ranks)
        _consume_skill_value(variant.get(key), ranks)
        found = found or len(ranks) > before
    if not found:
        _consume_skill_value(variant, ranks, depth=0, nested=True)
    return {key: value for key, value in ranks.items() if value > 0}, ranks


def _consume_skill_value(value, ranks, depth=0, nested=False):
    if depth > 6 or value is None:
        return
    if isinstance(value, dict):
        if _is_rank_map(value):
            for key, rank in value.items():
                if int(rank) > 0:
                    ranks[str(key)] = max(ranks.get(str(key), 0), int(rank))
            return
        node_id = _skill_node_id(value)
        rank = _rank_of(value)
        if node_id and rank:
            ranks[node_id] = max(ranks.get(node_id, 0), rank)
        if nested:
            for key, child in value.items():
                if key in _SKIP_WALK:
                    continue
                _consume_skill_value(child, ranks, depth + 1, nested=True)
    elif isinstance(value, list):
        if value and all(isinstance(entry, str) and _is_skill_id(entry) for entry in value):
            for entry in value:
                ranks[entry] = ranks.get(entry, 0) + 1
            return
        for entry in value:
            _consume_skill_value(entry, ranks, depth + 1, nested=nested)


def _is_rank_map(value):
    if not value or len(value) > 400:
        return False
    checked = 0
    for key, rank in value.items():
        if not _is_skill_id(key) or isinstance(rank, bool) or not isinstance(rank, int):
            return False
        checked += 1
        if checked >= 8 and checked == len(value):
            break
    return checked == len(value) and checked > 0


def _skill_node_id(node):
    for key in _ID_FIELDS:
        if _is_skill_id(node.get(key)):
            return str(node[key])
    return ""


def _is_skill_id(value):
    text = str(value or "")
    lowered = text.lower()
    return bool(text) and "paragon" not in lowered and ("skill" in lowered or "::" in text)


def _rank_of(node):
    for key in _RANK_FIELDS:
        value = node.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            continue
        if value > 0:
            return value
    if node.get("selected") is True or node.get("allocated") is True:
        return 1
    return 0


def _point_clouds(values):
    clouds = []
    for value in values:
        _find_clouds(value, clouds, 0)
    return clouds


def _find_clouds(value, clouds, depth):
    if depth > 6:
        return
    if isinstance(value, list):
        points = [node for node in value if isinstance(node, dict) and _is_number(node.get("x")) and _is_number(node.get("y"))]
        if len(points) >= 2:
            clouds.append(points)
        for entry in value:
            _find_clouds(entry, clouds, depth + 1)
    elif isinstance(value, dict):
        for key, child in value.items():
            if key in {"paragon", "genericBuilder", "gear"}:
                continue
            _find_clouds(child, clouds, depth + 1)


def _screen_nodes(class_name, ranks, clouds, catalog):
    layout = (catalog.get("layouts") or {}).get(str(class_name or "").lower()) or []
    if layout and ranks and _layout_matches(layout, ranks):
        nodes = []
        for node in layout:
            if not isinstance(node, dict) or not _is_number(node.get("x")) or not _is_number(node.get("y")):
                continue
            anchor = bool(node.get("isRoot") and node.get("nodeKind") in {"skill", "root", None})
            nodes.append((str(node.get("id")), float(node["x"]) * SKILL_X_SCALE, float(node["y"]) * SKILL_Y_SCALE, anchor))
        return tuple(nodes)
    skill_clouds = [cloud for cloud in clouds if _cloud_kind(cloud) == "skill"]
    if not skill_clouds:
        return ()
    cloud = max(skill_clouds, key=len)
    nodes = []
    for node in cloud:
        node_id = str(node.get("id") or node.get("slug") or node.get("powerName") or "")
        if not node_id:
            continue
        anchor = bool(node.get("anchor") or node.get("isRoot") or node.get("large"))
        nodes.append((node_id, float(node["x"]) * SKILL_X_SCALE, float(node["y"]) * SKILL_Y_SCALE, anchor))
        rank = _rank_of(node)
        if rank and node_id not in ranks:
            ranks[node_id] = rank
    return tuple(nodes)


def _layout_matches(layout, ranks):
    ids = {str(node.get("id")) for node in layout if isinstance(node, dict)}
    aliases = ids | {str(node.get("powerName")) for node in layout if isinstance(node, dict)}
    return any(str(key) in aliases for key in ranks)


def _cloud_kind(nodes):
    peak = 0
    for node in nodes:
        peak = max(peak, abs(float(node["x"])), abs(float(node["y"])))
    return "grid" if peak <= 30 else "skill"


def _mobalytics_paragon(paragon, class_name, catalog):
    boards = []
    raw_boards = [board for board in paragon.get("boards") or () if isinstance(board, dict)]
    nodes_by_board = {}
    for node in paragon.get("nodes") or ():
        slug = node.get("slug") if isinstance(node, dict) else node
        parsed = _split_mobalytics_node(slug, [str((board.get("board") or {}).get("slug") or "") for board in raw_boards])
        if parsed is None:
            continue
        board_slug, x, y = parsed
        nodes_by_board.setdefault(board_slug, []).append((x, y, "Node"))
    for index, board in enumerate(raw_boards):
        board_slug = str((board.get("board") or {}).get("slug") or "")
        glyph = board.get("glyph") if isinstance(board.get("glyph"), dict) else {}
        glyph_name = _humanize_slug(glyph.get("slug") or "") if glyph else ""
        matched = _match_catalog_board(board_slug, class_name, catalog.get("boards") or [])
        targets = list(nodes_by_board.get(board_slug) or ())
        geometry = list(targets)
        legends = []
        if matched:
            located = _node_positions(matched, catalog.get("paragon_nodes") or {})
            geometry = _geometry_from_positions(located)
            targets, legends = _describe_allocated(targets, located)
            geometry = geometry or list(targets)
        entry = _board_entry(
            matched.get("id") if matched else board_slug,
            index,
            _normalize_rotation(board.get("rotation")),
            (matched or {}).get("label") or _humanize_slug(board_slug),
            geometry,
            targets,
            legends,
            (glyph_name,) if glyph_name else (),
        )
        boards.append(entry)
    return boards


def _infinity_paragon(paragon, catalog):
    active = [str(node) for node in paragon.get("activeNodes") or () if node]
    slots = [slot for slot in paragon.get("slots") or () if isinstance(slot, dict) and slot.get("boardId")]
    glyphs = paragon.get("glyphs") if isinstance(paragon.get("glyphs"), dict) else {}
    nodes_by_board = {}
    for node_id in active:
        board_id, _sep, _index = node_id.rpartition("::")
        if board_id:
            nodes_by_board.setdefault(board_id, []).append(node_id)
    rotation_of = {str(slot["boardId"]): slot.get("rotation") for slot in slots}
    ordered = [board_id for board_id in nodes_by_board if board_id not in rotation_of]
    ordered += [str(slot["boardId"]) for slot in slots if str(slot["boardId"]) in nodes_by_board]
    catalog_nodes = catalog.get("paragon_nodes") or {}
    boards = []
    for index, board_id in enumerate(ordered):
        meta = next((board for board in catalog.get("boards") or () if str(board.get("id")) == board_id), {})
        allocated = []
        legends = []
        for node_id in nodes_by_board.get(board_id) or ():
            node = catalog_nodes.get(node_id) or {}
            position = node.get("position") if isinstance(node.get("position"), dict) else {}
            if not _is_number(position.get("x")) or not _is_number(position.get("y")):
                continue
            kind = "Legendary" if node.get("nodeType") == "legendary" else "Node"
            allocated.append((int(position["x"]), int(position["y"]), kind))
            if kind == "Legendary":
                label = str(node.get("label") or "Legendary")
                if label not in legends:
                    legends.append(label)
        glyph_names = []
        for socket_id, glyph_id in glyphs.items():
            if glyph_id and str(socket_id).startswith(board_id + "::"):
                glyph_names.append((catalog.get("glyphs") or {}).get(str(glyph_id)) or _humanize_slug(glyph_id))
        geometry = _geometry_from_positions(_node_positions(meta, catalog_nodes)) if meta else []
        boards.append(_board_entry(
            board_id,
            index,
            _normalize_rotation(rotation_of.get(board_id)),
            meta.get("label") or board_id,
            geometry or allocated,
            allocated,
            legends,
            tuple(glyph_names),
        ))
    return boards


def _node_positions(board, catalog_nodes):
    found = {}
    for node_id in (board or {}).get("nodeIds") or ():
        node = catalog_nodes.get(str(node_id)) or {}
        position = node.get("position") if isinstance(node.get("position"), dict) else {}
        if _is_number(position.get("x")) and _is_number(position.get("y")):
            found[(int(position["x"]), int(position["y"]))] = node
    return found


def _geometry_from_positions(positions):
    cells = []
    for (x, y), node in positions.items():
        kind = "Legendary" if node.get("nodeType") == "legendary" else "Node"
        cells.append((x, y, kind))
    return cells


def _describe_allocated(allocated, positions):
    targets = []
    legends = []
    for x, y, name in allocated:
        node = positions.get((int(x), int(y))) or {}
        if node.get("nodeType") == "legendary":
            name = "Legendary"
            label = str(node.get("label") or "Legendary")
            if label not in legends:
                legends.append(label)
        targets.append((int(x), int(y), name))
    return targets, legends


def _board_entry(board_id, index, rotation, label, geometry, targets, legends, glyphs):
    entry = {
        "id": board_id,
        "index": index,
        "rotation": rotation,
        "nodes": _cell_keys(targets),
        "name": label,
        "name_zh": label,
        "name_en": label,
        "legendary_zh": tuple(legends),
        "legendary_en": tuple(legends),
        "glyphs_zh": glyphs,
        "glyphs_en": glyphs,
    }
    geometry_keys = _cell_keys(geometry)
    if entry["nodes"] and geometry_keys:
        try:
            entry["screenBoard"] = prepare_board(entry, _rows_from_cells(geometry_keys))
        except (TypeError, ValueError):
            LOGGER.debug("Could not prepare paragon board %s", board_id, exc_info=True)
    return entry


def _cell_keys(cells):
    keys = {}
    for x, y, name in cells:
        column, row = int(x), int(y)
        if name and 0 <= column < BOARD_SIZE and 0 <= row < BOARD_SIZE:
            keys[f"{row}_{column}_{name}"] = 1
    return keys


def _rows_from_cells(formatted_nodes):
    grid = [["" for _ in range(BOARD_SIZE)] for _ in range(BOARD_SIZE)]
    for key in formatted_nodes:
        parts = str(key).split("_", 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            row, column = int(parts[0]), int(parts[1])
            if 0 <= row < BOARD_SIZE and 0 <= column < BOARD_SIZE:
                grid[row][column] = parts[2] or "Node"
    return [",".join(row) for row in grid]


def _split_mobalytics_node(slug, board_slugs):
    text = str(slug or "")
    match = _NODE_XY.search(text)
    if match is None:
        return None
    prefix = text[:match.start()].strip("-")
    if prefix not in board_slugs:
        for board_slug in sorted(board_slugs, key=len, reverse=True):
            if board_slug and prefix.startswith(board_slug):
                prefix = board_slug
                break
    return prefix, int(match.group(1)), int(match.group(2))


def _match_catalog_board(slug, class_name, boards):
    token = str(slug or "").lower().replace("starter-board", "starting-board")
    class_id = str(class_name or "").lower()
    if "starting-board" in token or token.endswith("-start"):
        for board in boards:
            if str(board.get("classId") or "") == class_id and board.get("isEntryBoard"):
                return board
    tail = token[len(class_id) + 1:] if class_id and token.startswith(class_id + "-") else token
    folded = tail.replace("-", "").replace(" ", "")
    for board in boards:
        if class_id and str(board.get("classId") or "") not in {"", class_id}:
            continue
        names = {
            str(board.get("slug") or "").lower().replace("-", ""),
            str(board.get("label") or "").lower().replace(" ", "").replace("-", ""),
        }
        if folded and folded in names:
            return board
    return None


def _normalize_rotation(value):
    try:
        turns = int(value or 0)
    except (TypeError, ValueError):
        return 0
    if turns % 90 == 0 and abs(turns) >= 90:
        return (turns // 90) % 4
    return turns % 4


def _infinity_talismans(raw, catalog):
    if isinstance(raw, str) or raw in (None, "$undefined"):
        return []
    charms = catalog.get("charms") or {}
    items = catalog.get("items") or {}
    nodes = []
    if isinstance(raw, dict) and ("seal" in raw or "charms" in raw):
        seal = raw.get("seal")
        nodes.append(_talisman_entry(0, seal, charms, items, "Legendary" if seal else ""))
        for index, charm in enumerate(list(raw.get("charms") or ())[:6]):
            nodes.append(_talisman_entry(index + 1, charm, charms, items, ""))
        return nodes if any(entry.get("key") for entry in nodes) else []
    return []


def _talisman_entry(slot, raw_id, charms, items, quality):
    if not raw_id:
        return {"slot": slot, "key": "", "zh": "", "en": "", "quality": ""}
    key = str(raw_id)
    record = items.get(_canonical_id(key)) or items.get(key)
    label = charms.get(key) or (str(record.get("label")) if isinstance(record, dict) and record.get("label") else "") or key
    return {"slot": slot, "key": key, "zh": label, "en": label, "quality": quality}


def _talisman_nodes(pairs):
    seals = [(title, quality) for order, title, quality in pairs if order == 0]
    charms = [(title, quality) for order, title, quality in pairs if order != 0]
    nodes = []
    if seals:
        nodes.append({"slot": 0, "key": seals[0][0], "zh": seals[0][0], "en": seals[0][0], "quality": seals[0][1] or "Legendary"})
    else:
        nodes.append({"slot": 0, "key": "", "zh": "", "en": "", "quality": ""})
    for index, (title, quality) in enumerate(charms[:6]):
        nodes.append({"slot": index + 1, "key": title, "zh": title, "en": title, "quality": quality})
    return nodes if any(entry.get("key") for entry in nodes) else []


def _variant_query(url):
    query = parse_qs(urlsplit(str(url or "")).query)
    for key in ("variant", "var"):
        if query.get(key):
            return query[key][0]
    text = str(url or "")
    if "activeVariantId," in text:
        return text.split("activeVariantId,", 1)[1].split("&", 1)[0]
    return ""


def _choose_variant_id(variants, selected, fallback):
    if selected and selected in variants:
        return selected
    return fallback if fallback in variants else next(iter(variants))


def _choose_variant_index(variants, selected):
    if selected:
        for index, variant in enumerate(variants):
            if str(variant.get("id") or "") == selected:
                return index
        if selected.isdigit() and int(selected) < len(variants):
            return int(selected)
    return 0


def _canonical_id(value):
    return _INSTANCE_PREFIX.sub(lambda match: match.group(0).split("-")[0] + "-", str(value or ""))


def _humanize_slug(value):
    text = re.sub(r"[\s_-]+", " ", str(value or "")).strip()
    return " ".join(part.capitalize() for part in text.split(" "))


def _walk_maps(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_maps(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_maps(child)


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)
