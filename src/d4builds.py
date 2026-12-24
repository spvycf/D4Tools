"""Import public D4Builds.gg planner builds with skill, paragon, gear, gem/rune, and talisman support."""
import base64
from functools import lru_cache
import json
import logging
import re
import unicodedata
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from affix_rows import affix_names, affix_row, ordered_affix_rows, short_affix_name
from aspects_data import lookup_aspect
import maxroll
from paragon_highlight import prepare_board

D4BUILDS_SITE = "https://d4builds.gg"
FIRESTORE_DOC_URL = "https://firestore.googleapis.com/v1/projects/d4builds-a3254/databases/(default)/documents/builds/{doc_id}"

_ALT_B64 = "9f2KpL8xQmRvYwDnHgU3cB0Zs7jTaOe6FMiWlNqSoV5kCdPt4JhGAuIrbXzEy1/+"
_STD_B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
_B64_TRANS = str.maketrans(_ALT_B64, _STD_B64)
_DATA_XOR = b"M7ax!imU"

_GEM_ZH = {
    "amethyst": "紫宝石",
    "diamond": "钻石",
    "emerald": "绿宝石",
    "ruby": "红宝石",
    "sapphire": "蓝宝石",
    "skull": "头骨",
    "topaz": "黄宝石",
}

_SLOT_TYPE_MAP = {
    "helm": "Helm",
    "chest armor": "ChestArmor",
    "chest": "ChestArmor",
    "gloves": "Gloves",
    "pants": "Pants",
    "legs": "Pants",
    "boots": "Boots",
    "amulet": "Amulet",
    "ring 1": "Ring",
    "ring 2": "Ring",
    "ring": "Ring",
    "weapon": "Weapon",
    "offhand": "Offhand",
    "off-hand": "Offhand",
    "focus": "Offhand",
    "two-handed weapon": "Weapon",
    "2h weapon": "Weapon",
    "bludgeoning weapon": "Weapon",
    "slashing weapon": "Weapon",
    "dual-wield weapon 1": "Weapon",
    "dual-wield weapon 2": "Offhand",
    "ranged weapon": "Weapon",
}

_RADIX36 = 36


def _norm_key(text):
    text = unicodedata.normalize("NFKD", str(text or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _decode_firestore_value(val):
    if not isinstance(val, dict):
        return val
    if "stringValue" in val:
        return val["stringValue"]
    if "integerValue" in val:
        return int(val["integerValue"])
    if "doubleValue" in val:
        return float(val["doubleValue"])
    if "booleanValue" in val:
        return val["booleanValue"]
    if "nullValue" in val:
        return None
    if "arrayValue" in val:
        return [_decode_firestore_value(v) for v in (val["arrayValue"].get("values") or ())]
    if "mapValue" in val:
        return {k: _decode_firestore_value(v) for k, v in (val["mapValue"].get("fields") or {}).items()}
    return {k: _decode_firestore_value(v) for k, v in val.items()}


def _fetch_json(url, timeout=15):
    req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(req, timeout=timeout) as response:
        raw = response.read(16_000_001)
    if len(raw) > 16_000_000:
        raise ValueError(f"D4Builds response exceeds 16 MB: {url}")
    return json.loads(raw)


def _fetch_d4builds_data(filename):
    req = Request(f"{D4BUILDS_SITE}/data/{filename}", headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(req, timeout=15) as response:
        txt = response.read(16_000_001).decode("ascii")
    raw = base64.b64decode(txt.translate(_B64_TRANS))
    decoded = bytes(b ^ _DATA_XOR[i % len(_DATA_XOR)] for i, b in enumerate(raw))
    return json.loads(decoded.decode("utf-8"))


@lru_cache(maxsize=1)
def _load_d4builds_static_data():
    skill_trees = {}
    try:
        skill_trees = _fetch_d4builds_data("skill-trees.json")
    except (OSError, ValueError):
        logging.debug("Could not load D4Builds skill-trees.json", exc_info=True)

    gd = maxroll._load_maxroll_game_data()
    min_data = gd["min"]
    zh_data = gd["zh"]
    en_data = gd["en"]

    # Reverse English lookup tables from Maxroll static data for Chinese/English translation.
    en_items = en_data.get("items") or {}
    zh_items = zh_data.get("items") or {}
    min_items = min_data.get("items") or {}

    item_by_en = {}
    rune_by_en = {}
    talisman_by_en = {}
    for key, en_meta in en_items.items():
        if not isinstance(en_meta, dict) or not en_meta.get("name"):
            continue
        ename = str(en_meta["name"]).strip()
        zname = str((zh_items.get(key) or {}).get("name") or ename).strip()
        mmeta = min_items.get(key) or {}
        itype = str(mmeta.get("type") or "")
        mtype = mmeta.get("magicType")
        nkey = _norm_key(ename)
        if not nkey:
            continue
        if key.lower().startswith("rune"):
            rune_by_en.setdefault(nkey, (key, zname, ename))
        elif itype in {"HoradricSeal", "Charm"} or key.lower().startswith("talisman_"):
            qual = maxroll._talisman_quality(key, mmeta)
            talisman_by_en.setdefault(nkey, (key, zname, ename, qual))
        elif mtype in {2, 4} or "unique" in key.lower():
            item_by_en.setdefault(nkey, (key, zname, ename, "mythic" if mtype == 4 else "unique"))

    board_by_en = {"startingboard": "Paragon_Sorc_00"}
    for bid, meta in (en_data.get("paragonBoards") or {}).items():
        if isinstance(meta, dict) and meta.get("name"):
            board_by_en[_norm_key(meta["name"])] = bid

    glyph_by_en = {}
    zh_glyphs = zh_data.get("paragonGlyphs") or {}
    for gkey, meta in (en_data.get("paragonGlyphs") or {}).items():
        if isinstance(meta, dict) and meta.get("name"):
            ename = str(meta["name"]).strip()
            zname = str((zh_glyphs.get(gkey) or {}).get("name") or ename).strip()
            glyph_by_en[_norm_key(ename)] = (gkey, zname, ename)

    # Affix English -> Chinese lookup using D2Core affix JSON (which shares English wording closely).
    affix_zh_by_en = {}
    for nid, desc_en in (gd.get("affix_desc_en") or {}).items():
        desc_zh = (gd.get("affix_desc_zh") or {}).get(nid)
        if desc_en and desc_zh:
            affix_zh_by_en.setdefault(_norm_key(desc_en), desc_zh)

    return {
        "skill_trees": skill_trees,
        "maxroll": gd,
        "item_by_en": item_by_en,
        "rune_by_en": rune_by_en,
        "talisman_by_en": talisman_by_en,
        "board_by_en": board_by_en,
        "glyph_by_en": glyph_by_en,
        "affix_zh_by_en": affix_zh_by_en,
    }


def _solve_3x3(mat, rhs):
    a = [list(row) + [rhs[i]] for i, row in enumerate(mat)]
    for col in range(3):
        piv = max(range(col, 3), key=lambda r: abs(a[r][col]))
        a[col], a[piv] = a[piv], a[col]
        if abs(a[col][col]) < 1e-12:
            return None
        div = a[col][col]
        for j in range(col, 4):
            a[col][j] /= div
        for r in range(3):
            if r != col and abs(a[r][col]) > 1e-12:
                fac = a[r][col]
                for j in range(col, 4):
                    a[r][j] -= fac * a[col][j]
    return [a[i][3] for i in range(3)]


def _d4b_skill_tree_transform(d4b_nodes, mr_nodes):
    mr_unlock = {}
    for node in mr_nodes or ():
        rid = str(node.get("rewardId") or "")
        pos = node.get("pos") or {}
        if "Unlock_" in rid and "x" in pos and "y" in pos:
            mr_unlock[rid.split("Unlock_", 1)[1].lower()] = (
                pos["x"] * .1299629623,
                pos["y"] * .2437424455,
            )
    pts_src, pts_dst = [], []
    for node in d4b_nodes or ():
        if node.get("type") == "skill" and node.get("large") and node.get("name"):
            key = _norm_key(node["name"])
            if key in mr_unlock and "left" in node and "top" in node:
                pts_src.append((float(node["left"]), float(node["top"]), 1.0))
                pts_dst.append(mr_unlock[key])
    if len(pts_src) >= 3:
        ata = [[sum(row[i] * row[j] for row in pts_src) for j in range(3)] for i in range(3)]
        bx = _solve_3x3(ata, [sum(row[i] * dst[0] for row, dst in zip(pts_src, pts_dst)) for i in range(3)])
        by = _solve_3x3(ata, [sum(row[i] * dst[1] for row, dst in zip(pts_src, pts_dst)) for i in range(3)])
        if bx is not None and by is not None:
            return bx, by
    # Standard D4Builds-to-screen scale fallback.
    return (1.1625, 0.0, -1065.34), (0.0, 1.1625, -2093.42)


def _convert_d4b_skill_tree(class_name, raw_skill_tree, static_data):
    d4b_nodes = (static_data.get("skill_trees") or {}).get(class_name) or ()
    mr_trees = (static_data["maxroll"]["min"].get("skillTrees") or {})
    mr_key = "Paladin_NEW" if class_name == "Paladin" and "Paladin_NEW" in mr_trees else class_name
    mr_nodes = (mr_trees.get(mr_key) or {}).get("nodes") or ()
    if not d4b_nodes:
        return (), {}

    bx, by = _d4b_skill_tree_transform(d4b_nodes, mr_nodes)
    screen_nodes = []
    targets = {}
    st_str = str(raw_skill_tree or "")
    for node in d4b_nodes:
        nid = node.get("id")
        if nid is None or node.get("type") != "skill" or "left" not in node or "top" not in node:
            continue
        lx, ly = float(node["left"]), float(node["top"])
        sx = bx[0] * lx + bx[1] * ly + bx[2]
        sy = by[0] * lx + by[1] * ly + by[2]
        anchor = bool(node.get("large")) and int(node.get("total_rank") or 0) > 1
        skey = str(nid)
        screen_nodes.append((skey, float(sx), float(sy), anchor))
        if 1 <= int(nid) <= len(st_str):
            ch = st_str[int(nid) - 1]
            try:
                rank = int(ch, _RADIX36)
            except ValueError:
                rank = 0
            if rank > 0:
                targets[skey] = rank
    return tuple(screen_nodes), targets


def _resolve_board_id(class_name, board_name, board_number, static_data):
    nname = _norm_key(board_name)
    if nname == "startingboard" or board_number == 1:
        class_prefix = {
            "Sorcerer": "Paragon_Sorc_00",
            "Barbarian": "Paragon_Barb_00",
            "Druid": "Paragon_Druid_00",
            "Necromancer": "Paragon_Necro_00",
            "Rogue": "Paragon_Rogue_00",
            "Spiritborn": "Paragon_Spirit_00",
            "Paladin": "Paragon_Paladin_00",
            "Warlock": "Paragon_Warlock_00",
        }
        return class_prefix.get(class_name, "Paragon_Sorc_00")
    return (static_data.get("board_by_en") or {}).get(nname, "")


def _convert_d4b_paragon(class_name, raw_paragon, static_data):
    if not isinstance(raw_paragon, dict) or not raw_paragon.get("boards"):
        return {}
    mr = static_data["maxroll"]
    min_boards = mr["min"].get("paragonBoards") or {}
    zh_boards = mr["zh"].get("paragonBoards") or {}
    en_boards = mr["en"].get("paragonBoards") or {}
    zh_nodes = mr["zh"].get("paragonNodes") or {}
    en_nodes = mr["en"].get("paragonNodes") or {}
    glyph_by_en = static_data.get("glyph_by_en") or {}

    tiles_by_prefix = {}
    for tile in raw_paragon.get("selectedTiles") or ():
        if not isinstance(tile, str) or "_" not in tile:
            continue
        prefix, coord = tile.rsplit("_", 1)
        m = re.fullmatch(r"r(\d+)c(\d+)", coord, re.IGNORECASE)
        if m:
            tiles_by_prefix.setdefault(_norm_key(prefix), []).append((int(m[1]) - 1, int(m[2]) - 1))

    boards_out = []
    raw_boards = sorted(
        (b for b in raw_paragon["boards"] if isinstance(b, dict)),
        key=lambda b: int(b.get("boardNumber") or 0),
    )
    for pos, board in enumerate(raw_boards):
        bname = str(board.get("name") or "")
        bnum = int(board.get("boardNumber") or (pos + 1))
        bid = _resolve_board_id(class_name, bname, bnum, static_data)
        bmeta = min_boards.get(bid) or {}
        raw_cells = bmeta.get("nodes") or ()
        width = int(bmeta.get("width") or 21)
        rows = maxroll._board_rows(bmeta)

        formatted_nodes = {}
        legend_zh, legend_en = [], []
        for r, c in tiles_by_prefix.get(_norm_key(bname), ()):
            cidx = r * width + c
            cell_name = str(raw_cells[cidx] or "Node") if 0 <= cidx < len(raw_cells) else "Node"
            formatted_nodes[f"{r}_{c}_{cell_name}"] = 1
            if "legendary" in cell_name.lower():
                zn = (zh_nodes.get(cell_name) or {}).get("name") or cell_name
                en = (en_nodes.get(cell_name) or {}).get("name") or zn
                if zn not in legend_zh:
                    legend_zh.append(zn)
                if en not in legend_en:
                    legend_en.append(en)

        raw_glyph = str(board.get("glyph") or "").strip()
        if raw_glyph:
            ghit = glyph_by_en.get(_norm_key(raw_glyph))
            g_zh = ghit[1] if ghit else raw_glyph
            g_en = ghit[2] if ghit else raw_glyph
        else:
            g_zh = g_en = ""

        rot_turns = (int(board.get("rotation") or 0) // 90) % 4
        entry = {
            "id": bid or bname,
            "index": max(0, bnum - 1),
            "rotation": rot_turns,
            "nodes": formatted_nodes,
            "name_zh": (zh_boards.get(bid) or {}).get("name") or bname or bid,
            "name_en": (en_boards.get(bid) or {}).get("name") or bname or bid,
            "legendary_zh": tuple(legend_zh),
            "legendary_en": tuple(legend_en),
            "glyphs_zh": (g_zh,) if g_zh else (),
            "glyphs_en": (g_en,) if g_en else (),
        }
        if rows and formatted_nodes:
            entry["screenBoard"] = prepare_board(entry, rows)
        boards_out.append(entry)

    return {"steps": [{"name": "Paragon", "data": boards_out}]} if boards_out else {}


def _format_d4b_sockets(sockets, rune_by_en):
    if not isinstance(sockets, (list, tuple)):
        return "", ""
    runes_zh, runes_en, gems_zh, gems_en = [], [], [], []
    for entry in sockets:
        name = str(entry or "").strip()
        if not name:
            continue
        nkey = _norm_key(name)
        if nkey in _GEM_ZH:
            gems_zh.append(_GEM_ZH[nkey])
            gems_en.append(name)
        elif nkey in rune_by_en:
            _, rzh, ren = rune_by_en[nkey]
            runes_zh.append(rzh)
            runes_en.append(ren)
        else:
            # Treat unknown 2-3 char short names as runes, otherwise gems.
            if len(name) <= 4 and name.isalpha():
                runes_zh.append(name)
                runes_en.append(name)
            else:
                gems_zh.append(name)
                gems_en.append(name)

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


def _clean_d4b_stat(text):
    text = re.sub(r"\([^)]*\)\s*$", "", str(text or "")).strip()
    return text


def _d4builds_slot_affixes(slot_name, stats_raw, temp_raw, affix_zh_by_en):
    """收集 D4Builds 槽位词缀短名，回火词缀置底。"""
    rows_en, rows_zh = [], []
    seen_en, seen_zh = set(), set()
    temper_stats = {
        _clean_d4b_stat(stat)
        for stat in (temp_raw.get(slot_name) or ())
        if _clean_d4b_stat(stat)
    }
    for stat in list(stats_raw.get(slot_name) or ()) + list(temp_raw.get(slot_name) or ()):
        raw_clean = _clean_d4b_stat(stat)
        clean_stat = short_affix_name(raw_clean)
        if not clean_stat:
            continue
        tempered = raw_clean in temper_stats
        if clean_stat not in seen_en:
            seen_en.add(clean_stat)
            rows_en.append(affix_row(clean_stat, tempered=tempered))
        mapped_zh = short_affix_name(
            affix_zh_by_en.get(_norm_key(raw_clean)) or affix_zh_by_en.get(_norm_key(clean_stat)) or ""
        )
        if mapped_zh and mapped_zh not in seen_zh:
            seen_zh.add(mapped_zh)
            rows_zh.append(affix_row(mapped_zh, tempered=tempered))
    rows_zh = ordered_affix_rows(rows_zh)
    rows_en = ordered_affix_rows(rows_en)
    return rows_zh, rows_en, affix_names(rows_zh), affix_names(rows_en)


def _d4builds_variant_gear(v_idx, gear_raw, gems_raw, stats_raw, temp_raw, item_by_en, rune_by_en, affix_zh_by_en, items):
    """解析一个 D4Builds 变体的装备槽，并写入 items。"""
    gear_slots = {}
    for slot_name, raw_val in (gear_raw or {}).items():
        raw_text = str(raw_val or "").strip()
        item_type = _SLOT_TYPE_MAP.get(slot_name.strip().lower(), "")
        sock_zh, sock_en = _format_d4b_sockets((gems_raw or {}).get(slot_name), rune_by_en)
        if not raw_text and not sock_zh:
            continue
        rows_zh, rows_en, aff_zh, aff_en = _d4builds_slot_affixes(
            slot_name, stats_raw, temp_raw, affix_zh_by_en,
        )
        matched_asp = lookup_aspect(name=raw_text) if raw_text else None
        matched_uniq = item_by_en.get(_norm_key(raw_text)) if (raw_text and not matched_asp) else None
        if matched_asp:
            akey, nid, azh, aen, _cat = matched_asp
            rarity = "legendary"
            base_id = akey
            disp_zh = azh or raw_text
            disp_en = aen or raw_text
            power = {"nid": nid, "name": disp_en}
        elif matched_uniq:
            ukey, uzh, uen, urarity = matched_uniq
            rarity = urarity
            base_id = ukey
            disp_zh = uzh or raw_text
            disp_en = uen or raw_text
            power = None
        else:
            is_asp_text = "aspect" in raw_text.lower()
            rarity = "legendary" if is_asp_text else ("unique" if raw_text else "")
            base_id = raw_text
            disp_zh = raw_text
            disp_en = raw_text
            power = {"name": raw_text} if is_asp_text else None
        item_id = f"{v_idx}:{slot_name}"
        gear_slots[slot_name] = item_id
        items[item_id] = {
            "id": base_id,
            "name": disp_zh,
            "name_en": disp_en,
            "itemType": item_type or slot_name,
            "rarity": rarity,
            "tracked": bool(rarity),
            "legendaryPower": power,
            "sockets_zh": sock_zh,
            "sockets_en": sock_en,
            "affixes_zh": tuple(aff_zh),
            "affixes_en": tuple(aff_en),
            "affix_rows_zh": rows_zh,
            "affix_rows_en": rows_en,
        }
    return gear_slots


def parse_d4builds_profile(build_doc, var_index=0, static_data=None):
    """Parse decoded D4Builds Firestore build document into (title, profiles, items)."""
    if not isinstance(build_doc, dict) or not build_doc.get("class"):
        raise ValueError("Empty or invalid D4Builds build data")

    if static_data is None:
        static_data = _load_d4builds_static_data()

    class_name = str(build_doc.get("class") or "")
    item_by_en = static_data.get("item_by_en") or {}
    rune_by_en = static_data.get("rune_by_en") or {}
    talisman_by_en = static_data.get("talisman_by_en") or {}
    affix_zh_by_en = static_data.get("affix_zh_by_en") or {}

    raw_variants = [build_doc]
    for sub in build_doc.get("variants") or ():
        if isinstance(sub, dict):
            raw_variants.append(sub)

    default_idx = var_index if 0 <= var_index < len(raw_variants) else 0
    profiles, items = [], {}

    for v_idx, variant in enumerate(raw_variants):
        def _field(name, default=None):
            val = variant.get(name)
            return val if val not in (None, {}, []) else build_doc.get(name, default)

        v_name = str(variant.get("variantName") or variant.get("name") or f"Variant {v_idx + 1}").strip()
        gear_raw = _field("gear") or {}
        gems_raw = _field("newGems") or {}
        stats_raw = _field("newStats") or _field("stats") or {}
        temp_raw = _field("temperingStats") or {}

        gear_slots = _d4builds_variant_gear(
            v_idx, gear_raw, gems_raw, stats_raw, temp_raw,
            item_by_en, rune_by_en, affix_zh_by_en, items,
        )

        # Horadric Seal & 6 Talisman Charms.
        raw_seal = _field("seal")
        raw_charms = list(_field("charms") or ())
        mythic_charm_set = {_norm_key(m) for m in (_field("mythicCharms") or ()) if m}
        talismans_data = ()
        if raw_seal or raw_charms:
            nodes = []
            if isinstance(raw_seal, dict) and (raw_seal.get("name") or raw_seal.get("value")):
                sname = str(raw_seal.get("name") or "Horadric Seal").strip()
                hit = talisman_by_en.get(_norm_key(sname))
                nodes.append({
                    "slot": 0,
                    "key": hit[0] if hit else sname,
                    "zh": hit[1] if hit else ("赫拉迪姆封印" if sname.lower() in {"seal", "horadric seal"} else sname),
                    "en": hit[2] if hit else sname,
                    "quality": (hit[3] if hit and hit[3] else "Legendary"),
                })
            else:
                nodes.append({"slot": 0, "key": "", "zh": "", "en": "", "quality": ""})

            for c_idx in range(6):
                cname = str(raw_charms[c_idx] or "").strip() if c_idx < len(raw_charms) else ""
                if not cname:
                    nodes.append({"slot": c_idx + 1, "key": "", "zh": "", "en": "", "quality": ""})
                    continue
                nkey = _norm_key(cname)
                hit = talisman_by_en.get(nkey)
                if hit:
                    tkey, tzh, ten, tqual = hit
                else:
                    # Fallback lookup against Unique items when Charm reuses a Unique name (e.g. Banished Lord's Talisman).
                    uhit = item_by_en.get(nkey)
                    tkey = uhit[0] if uhit else cname
                    tzh = uhit[1] if uhit else cname
                    ten = uhit[2] if uhit else cname
                    tqual = "Mythic" if nkey in mythic_charm_set else ("Unique" if uhit else "")
                if not tqual and nkey in mythic_charm_set:
                    tqual = "Mythic"
                nodes.append({"slot": c_idx + 1, "key": tkey, "zh": tzh, "en": ten, "quality": tqual})
            if any(entry.get("key") for entry in nodes):
                talismans_data = tuple(nodes)

        screen_nodes, skill_targets = _convert_d4b_skill_tree(
            class_name, _field("skillTree") or "", static_data,
        )
        paragon_data = _convert_d4b_paragon(class_name, _field("paragon"), static_data)

        profiles.append({
            "name": v_name,
            "items": gear_slots,
            "skillBar": [str(s) for s in (_field("skills") or ()) if s],
            "skillTree": {"steps": [{"name": v_name, "data": skill_targets}]} if skill_targets else {},
            "paragon": paragon_data,
            "specialization": _field("expertise") or _field("specialization"),
            "talismans": [entry["key"] for entry in talismans_data if entry.get("key")],
            "talismans_data": talismans_data,
            "screenNodes": screen_nodes,
            "_default": v_idx == default_idx,
        })

    title = str(build_doc.get("name") or build_doc.get("variantName") or "D4Builds").strip()
    return title, profiles, items


def fetch_d4builds_build(url):
    """Fetch a public D4Builds.gg build URL (supports `?var=N` variant selection)."""
    parsed = urlsplit(url.strip())
    match = re.fullmatch(r"/builds/([A-Za-z0-9_-]{1,128})/?", parsed.path)
    if (
        parsed.scheme != "https"
        or parsed.netloc.lower() not in {"d4builds.gg", "www.d4builds.gg"}
        or match is None
    ):
        raise ValueError("https://d4builds.gg/builds/<slug_or_id>/")

    slug_or_id = match[1]
    doc_id = slug_or_id
    if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", slug_or_id, re.I):
        pd = _fetch_json(f"{D4BUILDS_SITE}/page-data/builds/{slug_or_id}/page-data.json")
        doc_id = ((pd.get("result") or {}).get("pageContext") or {}).get("seoId") or ""
        if not doc_id:
            raise ValueError("Could not resolve D4Builds build ID")

    fs_doc = _fetch_json(FIRESTORE_DOC_URL.format(doc_id=doc_id))
    fields = fs_doc.get("fields")
    if not isinstance(fields, dict):
        raise ValueError("D4Builds build document is empty")
    build_doc = _decode_firestore_value(fields)

    var_vals = parse_qs(parsed.query).get("var", ["0"])
    var_index = int(var_vals[0]) if var_vals and var_vals[0].isdigit() else 0
    return parse_d4builds_profile(build_doc, var_index=var_index)
