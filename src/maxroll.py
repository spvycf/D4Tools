"""Import public Maxroll Diablo IV planner builds with full skill, paragon, gear, and talisman support."""
from collections import Counter
from functools import lru_cache
import json
import logging
import re
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from affix_rows import affix_names, affix_row, is_tempered_affix, ordered_affix_rows, short_affix_name
from aspects_data import lookup_aspect
import d2core
from paragon_highlight import prepare_board

MAXROLL_GAME_CDN = "https://assets-ng.maxroll.gg/d4-tools/game"


def _fetch_json(url, timeout=15):
    req = Request(url, headers={"User-Agent": "D4Tools/1.0"})
    with urlopen(req, timeout=timeout) as response:
        raw = response.read(16_000_001)
    if len(raw) > 16_000_000:
        raise ValueError(f"Maxroll response exceeds 16 MB: {url}")
    return json.loads(raw)


@lru_cache(maxsize=1)
def _load_maxroll_game_data():
    min_data = _fetch_json(f"{MAXROLL_GAME_CDN}/data.min.json")
    zh_data, en_data = {}, {}
    try:
        zh_data = _fetch_json(f"{MAXROLL_GAME_CDN}/data.zhcn.json")
    except (OSError, ValueError):
        logging.debug("Could not load Maxroll zhCN game data", exc_info=True)
    try:
        en_data = _fetch_json(f"{MAXROLL_GAME_CDN}/data.enus.json")
    except (OSError, ValueError):
        logging.debug("Could not load Maxroll enUS game data", exc_info=True)

    affix_id_to_key = {}
    for key, meta in (min_data.get("affixes") or {}).items():
        if isinstance(meta, dict) and meta.get("id") is not None:
            affix_id_to_key[int(meta["id"])] = key

    affix_desc_zh, affix_desc_en = {}, {}
    try:
        _, versions = d2core.public_client(f"{d2core.SITE}/d4/planner")
        version = versions[1] if versions and len(versions) > 1 else None
        if version:
            for lang, target in (("zhCN", affix_desc_zh), ("enUS", affix_desc_en)):
                raw = d2core._load_d2core_json(version, f"affix_{lang}.json")
                if isinstance(raw, dict):
                    for entry in raw.get("affix") or ():
                        if isinstance(entry, dict) and entry.get("id") and entry.get("desc"):
                            target[int(entry["id"])] = short_affix_name(entry["desc"])
    except (OSError, ValueError, TypeError):
        logging.debug("Could not cross-load D2Core affix IDs for Maxroll", exc_info=True)

    return {
        "min": min_data,
        "zh": zh_data,
        "en": en_data,
        "affix_id_to_key": affix_id_to_key,
        "affix_desc_zh": affix_desc_zh,
        "affix_desc_en": affix_desc_en,
    }


def _resolve_tree_name(profile, min_data):
    classes = min_data.get("classes") or {}
    skill_trees = min_data.get("skillTrees") or {}
    cls_val = profile.get("class")
    if cls_val is not None:
        cls_info = classes.get(str(cls_val))
        if isinstance(cls_info, dict) and cls_info.get("tree") in skill_trees:
            return cls_info["tree"]
    # Fallback: match step node IDs against available skillTrees.
    sample_ids = set()
    for step in (profile.get("skillTree") or {}).get("steps") or ():
        data = step.get("data") if isinstance(step, dict) else None
        if isinstance(data, list):
            sample_ids.update(int(x) for x in data if isinstance(x, int) or str(x).isdigit())
        elif isinstance(data, dict):
            sample_ids.update(int(x) for x in data if str(x).isdigit())
    if sample_ids:
        best_tree = max(
            skill_trees,
            key=lambda name: len(sample_ids & {
                int(n["id"]) for n in (skill_trees[name].get("nodes") or ()) if "id" in n
            }),
            default="",
        )
        if best_tree:
            return best_tree
    return ""


def _build_screen_nodes(tree_name, min_data):
    tree = (min_data.get("skillTrees") or {}).get(tree_name) or {}
    nodes = []
    for node in tree.get("nodes") or ():
        if not isinstance(node, dict) or node.get("id") is None or not isinstance(node.get("pos"), dict):
            continue
        pos = node["pos"]
        anchor = "Unlock" in str(node.get("rewardId") or "")
        nodes.append((str(node["id"]), pos["x"] * .1299629623, pos["y"] * .2437424455, anchor))
    return tuple(nodes)


def _format_maxroll_sockets(sockets, zh_items, en_items):
    if not isinstance(sockets, (list, tuple)):
        return "", ""
    runes_zh, runes_en, gems_zh, gems_en = [], [], [], []
    for key in sockets:
        if not isinstance(key, str) or not key:
            continue
        z_name = (zh_items.get(key) or {}).get("name") or key
        e_name = (en_items.get(key) or {}).get("name") or z_name
        if key.lower().startswith("rune"):
            runes_zh.append(z_name)
            runes_en.append(e_name)
        else:
            gems_zh.append(z_name)
            gems_en.append(e_name)

    def _join(runes, gems, english):
        parts = []
        if runes:
            parts.append(" + ".join(runes))
        if gems:
            counts = {}
            for g in gems:
                counts[g] = counts.get(g, 0) + 1
            mul = " x" if english else "×"
            sep = ", " if english else "、"
            parts.append(sep.join(f"{g}{mul}{n}" if n > 1 else g for g, n in counts.items()))
        return " / ".join(parts)

    return _join(runes_zh, gems_zh, False), _join(runes_en, gems_en, True)


def _talisman_quality(base_key, item_meta):
    magic_type = item_meta.get("magicType") if isinstance(item_meta, dict) else None
    if magic_type == 4:
        return "Mythic"
    if magic_type == 3:
        return "Set"
    if magic_type == 2:
        return "Unique"
    if magic_type == 1:
        return "Legendary"
    low = str(base_key or "").lower()
    for token, qual in (
        ("mythic", "Mythic"), ("_set_", "Set"), ("unique", "Unique"),
        ("legendary", "Legendary"), ("rare", "Rare"), ("magic", "Magic"),
    ):
        if token in low:
            return qual
    return ""


def _board_rows(board_meta):
    nodes = board_meta.get("nodes") or ()
    width = int(board_meta.get("width") or 21)
    if not nodes or width <= 0:
        return []
    rows = []
    for r in range(0, len(nodes), width):
        chunk = nodes[r:r + width]
        rows.append(",".join(str(cell or "") for cell in chunk))
    return rows


def _convert_paragon_steps(paragon_section, game_data):
    if not isinstance(paragon_section, dict):
        return {}
    min_data = game_data["min"]
    zh_data = game_data["zh"]
    en_data = game_data["en"]
    boards_meta = min_data.get("paragonBoards") or {}
    boards_zh = zh_data.get("paragonBoards") or {}
    boards_en = en_data.get("paragonBoards") or {}
    nodes_zh = zh_data.get("paragonNodes") or {}
    nodes_en = en_data.get("paragonNodes") or {}
    glyphs_zh = zh_data.get("paragonGlyphs") or {}
    glyphs_en = en_data.get("paragonGlyphs") or {}

    new_steps = []
    for step in paragon_section.get("steps") or ():
        if not isinstance(step, dict):
            continue
        raw_data = step.get("data")
        raw_boards = raw_data.get("boards") if isinstance(raw_data, dict) else raw_data
        if not isinstance(raw_boards, list):
            continue
        converted = []
        for idx, board in enumerate(raw_boards):
            if not isinstance(board, dict):
                continue
            bid = board.get("id") or ""
            bmeta = boards_meta.get(bid) or {}
            raw_cells = bmeta.get("nodes") or ()
            width = int(bmeta.get("width") or 21)
            rows = _board_rows(bmeta)
            formatted_nodes = {}
            legend_zh, legend_en = [], []
            raw_nodes = board.get("nodes") or {}
            if isinstance(raw_nodes, dict):
                for nk, nval in raw_nodes.items():
                    if not nval:
                        continue
                    skey = str(nk)
                    if skey.isdigit() and raw_cells:
                        cidx = int(skey)
                        if 0 <= cidx < len(raw_cells):
                            cell_name = str(raw_cells[cidx] or "Node")
                            r, c = cidx // width, cidx % width
                            formatted_nodes[f"{r}_{c}_{cell_name}"] = 1
                            if "legendary" in cell_name.lower():
                                zn = (nodes_zh.get(cell_name) or {}).get("name") or cell_name
                                en = (nodes_en.get(cell_name) or {}).get("name") or zn
                                if zn not in legend_zh:
                                    legend_zh.append(zn)
                                if en not in legend_en:
                                    legend_en.append(en)
                    else:
                        formatted_nodes[skey] = nval
            glyph_key = board.get("glyph")
            g_zh = (glyphs_zh.get(glyph_key) or {}).get("name") or glyph_key if glyph_key else ""
            g_en = (glyphs_en.get(glyph_key) or {}).get("name") or g_zh if glyph_key else ""
            entry = {
                "id": bid,
                "index": idx,
                "rotation": int(board.get("rotation") or 0) % 4,
                "nodes": formatted_nodes,
                "name_zh": (boards_zh.get(bid) or {}).get("name") or bid,
                "name_en": (boards_en.get(bid) or {}).get("name") or bid,
                "legendary_zh": tuple(legend_zh),
                "legendary_en": tuple(legend_en),
                "glyphs_zh": (g_zh,) if g_zh else (),
                "glyphs_en": (g_en,) if g_en else (),
            }
            if rows:
                entry["screenBoard"] = prepare_board(entry, rows)
            converted.append(entry)
        new_steps.append({"name": step.get("name") or "", "data": converted})
    return {"steps": new_steps}


def _convert_skill_steps(skill_section):
    if not isinstance(skill_section, dict):
        return {}
    new_steps = []
    for step in skill_section.get("steps") or ():
        if not isinstance(step, dict):
            continue
        raw = step.get("data")
        if isinstance(raw, list):
            counts = Counter(str(nid) for nid in raw if nid is not None)
            data = dict(counts)
        elif isinstance(raw, dict):
            data = {str(k): v for k, v in raw.items() if v}
        else:
            data = {}
        new_steps.append({"name": step.get("name") or "", "data": data})
    return {"steps": new_steps}


def _maxroll_item_affixes(item, affix_id_to_key, affix_desc_zh, affix_desc_en, zh_affixes, en_affixes):
    """收集 Maxroll 装备词缀短名，回火条目标记后置底。"""
    rows_zh, rows_en = [], []
    seen_zh, seen_en = set(), set()
    temper_ids = {
        int(entry["nid"])
        for entry in (item.get("tempered") or ())
        if isinstance(entry, dict) and entry.get("nid")
    }
    for entry in list(item.get("explicits") or ()) + list(item.get("tempered") or ()):
        if not isinstance(entry, dict) or not entry.get("nid"):
            continue
        nid = int(entry["nid"])
        akey = affix_id_to_key.get(nid, "")
        tempered = nid in temper_ids or is_tempered_affix(akey)
        dz = short_affix_name(affix_desc_zh.get(nid) or (zh_affixes.get(akey) or {}).get("prefix") or "")
        de = short_affix_name(affix_desc_en.get(nid) or (en_affixes.get(akey) or {}).get("prefix") or akey)
        if dz and dz not in seen_zh:
            seen_zh.add(dz)
            rows_zh.append(affix_row(dz, tempered=tempered))
        if de and de not in seen_en:
            seen_en.add(de)
            rows_en.append(affix_row(de, tempered=tempered))
    rows_zh = ordered_affix_rows(rows_zh)
    rows_en = ordered_affix_rows(rows_en)
    return rows_zh, rows_en, affix_names(rows_zh), affix_names(rows_en)


def _normalize_maxroll_items(raw_items, game_data):
    """把 Maxroll 原始装备收成带词缀行的导入记录。"""
    min_items = ((game_data.get("min") or {}).get("items") or {})
    zh_items = ((game_data.get("zh") or {}).get("items") or {})
    en_items = ((game_data.get("en") or {}).get("items") or {})
    affix_id_to_key = game_data["affix_id_to_key"]
    affix_desc_zh = game_data["affix_desc_zh"]
    affix_desc_en = game_data["affix_desc_en"]
    zh_affixes = ((game_data.get("zh") or {}).get("affixes") or {})
    en_affixes = ((game_data.get("en") or {}).get("affixes") or {})
    norm_items = {}
    for iid, item in (raw_items or {}).items():
        if not isinstance(item, dict):
            continue
        base_id = str(item.get("id") or "")
        meta = min_items.get(base_id) or {}
        item_type = str(meta.get("type") or "")
        magic_type = meta.get("magicType")
        is_mythic = magic_type == 4 or "mythic" in base_id.lower()
        is_unique = (magic_type == 2 or "unique" in base_id.lower()) and not is_mythic

        # Aspects: modern S16 Maxroll uses item["aspects"] list; older builds used legendaryPower dict.
        power = dict(item.get("legendaryPower") or {})
        if not power.get("nid") and isinstance(item.get("aspects"), list) and item["aspects"]:
            first_asp = item["aspects"][0]
            if isinstance(first_asp, dict) and first_asp.get("nid"):
                power["nid"] = first_asp["nid"]
        is_legendary = (
            not is_unique
            and not is_mythic
            and (magic_type == 1 or "legendary" in base_id.lower() or bool(power.get("nid")) or bool(power.get("name")))
        )
        rarity = "mythic" if is_mythic else "unique" if is_unique else "legendary" if is_legendary else ""

        zh_name = (zh_items.get(base_id) or {}).get("name") or ""
        en_name = (en_items.get(base_id) or {}).get("name") or ""
        if is_legendary and power.get("nid"):
            matched = lookup_aspect(nid=power["nid"], key=base_id, name=power.get("name") or "")
            if matched:
                zh_name = matched[2] or zh_name
                en_name = matched[3] or en_name
        display_zh = zh_name or str(item.get("name") or "") or base_id
        display_en = en_name or str(power.get("name") or "") or str(item.get("name") or "") or base_id

        sock_zh, sock_en = _format_maxroll_sockets(item.get("sockets"), zh_items, en_items)
        rows_zh, rows_en, aff_zh, aff_en = _maxroll_item_affixes(
            item, affix_id_to_key, affix_desc_zh, affix_desc_en, zh_affixes, en_affixes,
        )
        norm_items[str(iid)] = {
            "id": base_id,
            "name": display_zh,
            "name_en": display_en,
            "itemType": item_type,
            "rarity": rarity,
            "tracked": bool(is_unique or is_mythic or is_legendary),
            "legendaryPower": power if power else None,
            "sockets_zh": sock_zh,
            "sockets_en": sock_en,
            "affixes_zh": tuple(aff_zh),
            "affixes_en": tuple(aff_en),
            "affix_rows_zh": rows_zh,
            "affix_rows_en": rows_en,
        }
    return norm_items


def parse_maxroll_profile(raw, fragment="", game_data=None):
    """Parse Maxroll planner JSON envelope into normalized (title, profiles, items)."""
    envelope = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
    data = envelope["data"]
    if isinstance(data, str):
        data = json.loads(data)
    raw_profiles = data["profiles"]
    if not isinstance(raw_profiles, list) or not raw_profiles or not all(isinstance(p, dict) for p in raw_profiles):
        raise ValueError("Empty or invalid Maxroll profiles")

    if game_data is None:
        game_data = _load_maxroll_game_data()

    min_data = game_data["min"]
    zh_items = (game_data["zh"].get("items") or {})
    en_items = (game_data["en"].get("items") or {})
    min_items = (min_data.get("items") or {})
    raw_items = data.get("items") or {}
    norm_items = _normalize_maxroll_items(raw_items, game_data)

    default_idx = int(data.get("activeProfile") or 0)
    frag = str(fragment or "").strip().lstrip("#")
    if frag.isdigit() and 1 <= int(frag) <= len(raw_profiles):
        default_idx = int(frag) - 1

    profiles = []
    for p_idx, prof in enumerate(raw_profiles):
        gear_items = {}
        talisman_slots = {}
        for slot, iid in (prof.get("items") or {}).items():
            skey = str(slot)
            it = raw_items.get(str(iid)) or {}
            base_id = str(it.get("id") or "")
            meta = min_items.get(base_id) or {}
            itype = str(meta.get("type") or "")
            if skey in {"20", "21", "22", "23", "24", "25", "26"} or itype in {"HoradricSeal", "Charm"}:
                t_idx = int(skey) - 20 if skey.isdigit() and int(skey) >= 20 else len(talisman_slots)
                if 0 <= t_idx < 7:
                    zname = (zh_items.get(base_id) or {}).get("name") or str(it.get("name") or "") or base_id
                    ename = (en_items.get(base_id) or {}).get("name") or str(it.get("name") or "") or base_id
                    talisman_slots[t_idx] = {
                        "slot": t_idx,
                        "key": base_id,
                        "zh": zname,
                        "en": ename,
                        "quality": _talisman_quality(base_id, meta),
                    }
            else:
                gear_items[skey] = str(iid)

        talismans_data = ()
        if talisman_slots:
            talismans_data = tuple(
                talisman_slots.get(i, {"slot": i, "key": "", "zh": "", "en": "", "quality": ""})
                for i in range(7)
            )

        tree_name = _resolve_tree_name(prof, min_data)
        screen_nodes = _build_screen_nodes(tree_name, min_data) if tree_name else ()
        profiles.append({
            "name": prof.get("name"),
            "items": gear_items,
            "skillBar": prof.get("skillBar") or (),
            "skillTree": _convert_skill_steps(prof.get("skillTree")),
            "paragon": _convert_paragon_steps(prof.get("paragon"), game_data),
            "specialization": prof.get("specialization"),
            "talismans": [entry["key"] for entry in talismans_data if entry.get("key")],
            "talismans_data": talismans_data,
            "screenNodes": screen_nodes,
            "_default": p_idx == default_idx,
        })

    title = envelope.get("name") or envelope.get("id") or "Maxroll"
    return title, profiles, norm_items


def fetch_maxroll_build(url):
    """Fetch a public Maxroll D4 planner build (supporting `#N` variant selection)."""
    parsed = urlsplit(url.strip())
    match = re.fullmatch(r"/d4/planner/([a-z0-9]{8})/?", parsed.path, re.IGNORECASE)
    if (
        parsed.scheme != "https"
        or parsed.netloc.lower() not in {"maxroll.gg", "www.maxroll.gg"}
        or match is None
    ):
        raise ValueError("https://maxroll.gg/d4/planner/<id>")
    endpoint = f"https://planners.maxroll.gg/profiles/load/d4/{match[1]}"
    with urlopen(Request(endpoint, headers={"User-Agent": "D4Tools/1.0"}), timeout=15) as response:
        raw = response.read(8_000_001)
    if len(raw) > 8_000_000:
        raise ValueError("Maxroll response exceeds 8 MB")
    return parse_maxroll_profile(raw, fragment=parsed.fragment)
