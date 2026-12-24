"""Read public build data using the D2Core web client's anonymous configuration."""
import base64
from functools import lru_cache
import hmac
import json
import logging
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from affix_rows import affix_names, affix_row, is_tempered_affix, ordered_affix_rows, short_affix_name
from overview_labels import prepare_overview_labels
from paragon_highlight import prepare_board
from mercenary import normalize_mercenary, prepare_mercenary_catalog
from warplan import normalize_warplan, prepare_warplan_catalog, select_d2core_variant_index

SITE = "https://www.d2core.com"
CATALOG_HOST = "https://cloudstorage.d2core.com/data/d4"
CATALOG_QUERY = "env=prod"
LOGGER = logging.getLogger(__name__)
_JSON_CACHE = {}
_BUILD_CACHE = {}


def read(url, body=None, headers=None):
    request = Request(url, data=body, headers={"User-Agent": "Mozilla/5.0", **(headers or {})})
    try:
        response = urlopen(request, timeout=12)
    except HTTPError as error:
        # The SPA entry HTML is served with HTTP 404 on direct planner links.
        if error.code != 404 or not url.startswith(SITE + "/d4/planner?"):
            raise
        response = error
    with response:
        result = response.read(8_000_001)
    if len(result) > 8_000_000:
        raise ValueError("D2Core response exceeds 8 MB")
    return result


@lru_cache(maxsize=1)
def public_client(planner):
    html = read(planner).decode()
    entry = re.search(r'<script\b[^>]*type="module"[^>]*src="(/assets/[\w.-]+\.js)"', html)
    if not entry:
        raise ValueError("D2Core client entry not found")
    script = read(SITE + entry[1]).decode()
    config = re.search(
        r'env:"([\w-]+)",appSign:"([\w-]+)",appSecret:\{appAccessKeyId:(\d+),appAccessKey:"([^"]+)"',
        script,
    )
    if not config:
        raise ValueError("D2Core anonymous client configuration not found")
    # Identify the data URL template by its structure. Bundling can rename the
    # function and its variables whenever D2Core publishes its frontend.
    versions = re.search(
        r'/\$\{\w+\s*\|\|\s*\(\w+\s*\?\s*"(\d{5,})"\s*:\s*"(\d{5,})"\)\}'
        r'/\$\{\w+\}\?env=',
        script,
    )
    if not versions:
        logging.warning("D2Core skill tree data versions could not be found")
    return config.groups(), versions.groups() if versions else (None, None)


def _clean_affix_desc(desc):
    return short_affix_name(desc)


def catalog_cache_dir():
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "D4HelltideOverlay" / "d2core-catalog"


def d2core_bd_id(url):
    """Return the D2Core planner ``bd`` id, or ``""`` when the URL is not a planner link."""
    parsed = urlsplit(str(url or "").strip())
    ids = parse_qs(parsed.query).get("bd", [])
    if (parsed.scheme != "https" or parsed.netloc.lower() not in {"d2core.com", "www.d2core.com"}
            or parsed.path.rstrip("/") != "/d4/planner" or len(ids) != 1
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", ids[0])):
        return ""
    return ids[0]


def _catalog_path(version, filename):
    return catalog_cache_dir() / str(version) / filename


def _read_cached_catalog(version, filename):
    cached = _JSON_CACHE.get((str(version), filename))
    if cached is not None:
        return cached
    path = _catalog_path(version, filename)
    if not path.is_file() or path.stat().st_size <= 0:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        LOGGER.debug("Could not read cached D2Core data file %s (%s)", filename, version, exc_info=True)
        return None
    _JSON_CACHE[(str(version), filename)] = data
    return data


def _write_cached_catalog(version, filename, raw, data):
    _JSON_CACHE[(str(version), filename)] = data
    path = _catalog_path(version, filename)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_bytes(raw)
        temporary.replace(path)
        LOGGER.debug("[Build][D2Core] 图鉴已缓存 version=%s file=%s", version, filename)
    except OSError:
        LOGGER.warning("[Build][D2Core] 图鉴缓存写入失败 version=%s file=%s，状态未改", version, filename, exc_info=True)


def _load_d2core_json(version, filename):
    if not version:
        return None
    cached = _read_cached_catalog(version, filename)
    if cached is not None:
        return cached
    try:
        raw = read(f"{CATALOG_HOST}/{version}/{filename}?{CATALOG_QUERY}")
        data = json.loads(raw)
    except (OSError, ValueError, TypeError):
        LOGGER.debug("Could not load D2Core data file %s (%s)", filename, version, exc_info=True)
        return None
    _write_cached_catalog(version, filename, raw, data)
    return data


def _apply_default_variant(profiles, url):
    default_index = select_d2core_variant_index(url, len(profiles))
    cloned = []
    for index, profile in enumerate(profiles):
        item = dict(profile)
        item["_default"] = index == default_index
        cloned.append(item)
    return cloned


def _cached_build(bd, url):
    cached = _BUILD_CACHE.get(bd)
    if cached is None:
        return None
    title, profiles, items = cached
    LOGGER.info("[Build][D2Core] 使用缓存，跳过查询 bd=%s variants=%s", bd, len(profiles))
    return title, _apply_default_variant(profiles, url), dict(items)


def _load_affix_catalog(version, lang):
    """读取词缀短名和是否回火。"""
    raw = _load_d2core_json(version, f"affix_{lang}.json")
    if not isinstance(raw, dict):
        return {}
    catalog = {}
    for entry in raw.get("affix") or []:
        if not isinstance(entry, dict) or not entry.get("key") or not entry.get("desc"):
            continue
        key = entry["key"]
        catalog[key] = {
            "name": short_affix_name(entry.get("desc")),
            "tempered": is_tempered_affix(key, entry.get("tempered")),
        }
    return catalog


def _load_affix_names(version, lang):
    return {
        key: meta["name"]
        for key, meta in _load_affix_catalog(version, lang).items()
        if meta.get("name")
    }


def _d2core_affix_rows(mods, catalog):
    """把 D2Core 装备 mods 收成带回火、精造标记的词缀行。"""
    rows = []
    for mod in mods or ():
        if not isinstance(mod, dict):
            continue
        key = str(mod.get("name") or "")
        meta = catalog.get(key) or {}
        name = meta.get("name") or short_affix_name(key)
        if not name:
            continue
        rows.append(affix_row(
            name,
            tempered=is_tempered_affix(key, meta.get("tempered")),
            masterwork=int(mod.get("critLevel") or 0) > 0,
        ))
    return ordered_affix_rows(rows)


def _load_socket_names(version, lang):
    names = {}
    for filename in (f"gem_{lang}.json", f"rune_{lang}.json"):
        raw = _load_d2core_json(version, filename)
        entries = raw.values() if isinstance(raw, dict) else (raw if isinstance(raw, list) else ())
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            key = entry.get("key")
            label = entry.get("name") or (entry.get("engName") if lang == "enUS" else None)
            if key and label:
                names[key] = str(label).strip()
    return names


def _load_talisman_names(version, lang):
    raw = _load_d2core_json(version, f"talisman_{lang}.json")
    if not isinstance(raw, dict):
        return {}
    names = {}
    for section in ("seal", "charm"):
        for entry in raw.get(section) or ():
            if not isinstance(entry, dict):
                continue
            key = entry.get("key")
            label = entry.get("name") or (entry.get("engName") if lang == "enUS" else None)
            if key and label:
                names[key] = str(label).strip()
    return names


def _format_sockets(sockets, socket_names, english=False):
    """Format item sockets into compact 1-line text (e.g. '巨型黄宝石×2' or '莫尼 + 夸')."""
    if not isinstance(sockets, (list, tuple)):
        return ""
    runes, gems = [], []
    for entry in sockets:
        if not isinstance(entry, dict):
            continue
        key = entry.get("key")
        if not key:
            continue
        label = socket_names.get(key) or key
        if str(entry.get("type") or "").lower() == "rune" or "rune" in str(key).lower():
            runes.append(label)
        else:
            gems.append(label)
    parts = []
    if runes:
        parts.append(" + ".join(runes))
    if gems:
        counts = {}
        for gem in gems:
            counts[gem] = counts.get(gem, 0) + 1
        mul = " x" if english else "×"
        parts.append((", " if english else "、").join(
            f"{gem}{mul}{n}" if n > 1 else gem for gem, n in counts.items()
        ))
    return " / ".join(parts)


def fetch_d2core(url, refresh=False):
    bd = d2core_bd_id(url)
    if not bd:
        raise ValueError("Invalid D2Core planner URL")
    if not refresh:
        cached = _cached_build(bd, url)
        if cached is not None:
            return cached
    if refresh:
        LOGGER.info("[Build][D2Core] 重新加载 bd=%s", bd)
    (env, app, key_id, key), versions = public_client(f"{SITE}/d4/planner?bd={bd}")

    def encode(value):
        return base64.urlsafe_b64encode(value).rstrip(b"=")

    timestamp = int(time.time() * 1000)
    claims = {"data": {}, "timestamp": timestamp, "appAccessKeyId": int(key_id), "appSign": app}
    token = encode(b'{"alg":"HS256","typ":"JWT"}') + b"." + encode(json.dumps(claims).encode())
    signed = (token + b"." + encode(hmac.digest(key.encode(), token, "sha256"))).decode()
    body = json.dumps({
        "action": "functions.invokeFunction",
        "dataVersion": "2020-01-10",
        "env": env,
        "function_name": "function-planner-queryplan",
        "request_data": json.dumps({"bd": bd, "enableVariant": True}),
    }).encode()
    response = json.loads(read(f"https://tcb-api.tencentcloudapi.com/web?env={env}", body, {
        "Content-Type": "application/json;charset=UTF-8",
        "Origin": SITE,
        "X-TCB-App-Source": f"timestamp={timestamp};appAccessKeyId={key_id};appSign={app};sign={signed}",
    }))
    build = json.loads(response["data"]["response_data"])["data"]
    if not build.get("is_public") or not build.get("variants"):
        raise ValueError("D2Core build is not publicly available")
    version = versions[0 if build.get("d4DataChannel") == "ptr" else 1]
    nodes = ()
    if version:
        try:
            tree = _load_d2core_json(version, "skilltree_zhCN.json")
            positions = []
            for node in tree[build["char"]]["nodes"]:
                reward = node.get("reward") or {}
                if reward.get("id") is None:
                    continue
                key = str(reward["id"])
                if reward.get("mod") is not None:
                    key += f"_{reward['mod']}"
                anchor = reward.get("type") == 0 and reward.get("ranks", 0) > 1
                positions.append((key, node["pos"]["x"] * .1299629623,
                                  node["pos"]["y"] * .2437424455, anchor))
            nodes = tuple(positions)
        except (OSError, KeyError, ValueError, TypeError):
            logging.warning("Could not load D2Core skill tree data for %s", version, exc_info=True)
    profiles, items = [], {}
    board_layouts, board_layouts_en = {}, {}
    node_meta_zh, node_meta_en = {}, {}
    glyphs_zh, glyphs_en = {}, {}
    if version:
        try:
            paragon = _load_d2core_json(version, "paragon_zhCN.json")
            paragon_char = paragon[build["char"]]
            board_layouts = paragon_char["board"]
            node_meta_zh = paragon_char.get("node") or {}
            glyphs_zh = {
                k: v.get("name") or k
                for k, v in (paragon_char.get("glyph") or {}).items()
                if isinstance(v, dict)
            }
        except (OSError, KeyError, ValueError, TypeError):
            logging.warning("Could not load D2Core Paragon layout data", exc_info=True)
        try:
            paragon_en = _load_d2core_json(version, "paragon_enUS.json")
            paragon_char_en = paragon_en[build["char"]]
            board_layouts_en = paragon_char_en["board"]
            node_meta_en = paragon_char_en.get("node") or {}
            glyphs_en = {
                k: v.get("name") or k
                for k, v in (paragon_char_en.get("glyph") or {}).items()
                if isinstance(v, dict)
            }
        except (OSError, KeyError, ValueError, TypeError):
            logging.debug("Could not load D2Core English Paragon board names", exc_info=True)
    affixes_zh = _load_affix_catalog(version, "zhCN")
    affixes_en = _load_affix_catalog(version, "enUS")
    sockets_zh_map = _load_socket_names(version, "zhCN")
    sockets_en_map = _load_socket_names(version, "enUS")
    talisman_zh_map = _load_talisman_names(version, "zhCN")
    talisman_en_map = _load_talisman_names(version, "enUS")
    warplan_zh = _load_d2core_json(version, "warplan_zhCN.json")
    warplan_zh_fallback = None
    if version and versions and versions[0] and versions[1] and versions[0] != versions[1]:
        other = versions[1] if version == versions[0] else versions[0]
        warplan_zh_fallback = _load_d2core_json(other, "warplan_zhCN.json")
    warplan_catalog = prepare_warplan_catalog(
        warplan_zh,
        _load_d2core_json(version, "warplan_enUS.json"),
        warplan_zh_fallback,
    )
    mercenary_catalog = prepare_mercenary_catalog(
        _load_d2core_json(version, "mercenary_zhCN.json"),
        _load_d2core_json(version, "mercenary_enUS.json"),
    )
    overview_labels = prepare_overview_labels(
        _load_d2core_json(version, "skills_zhCN.json"),
        _load_d2core_json(version, "skills_enUS.json"),
        _load_d2core_json(version, "expertise_zhCN.json"),
        _load_d2core_json(version, "expertise_enUS.json"),
    )
    default_index = select_d2core_variant_index(url, len(build["variants"]))
    for index, variant in enumerate(build["variants"]):
        gear = {}
        for slot, item in (variant.get("gear") or {}).items():
            if not isinstance(item, dict):
                continue
            # D2Core may emit numeric keys for some legendary/unique slots.
            key = str(item.get("key") or "")
            key_l = key.lower()
            item_type_raw = str(item.get("type") or "").lower()
            is_mythic = bool(item.get("mythic")) or "mythic" in item_type_raw or "mythic" in key_l
            is_tracked = (
                "unique" in key_l
                or "unique" in item_type_raw
                or is_mythic
                or "legendary" in item_type_raw
                or key_l.startswith("affix_legendary")
            )
            mods = item.get("mods") or []
            rows_zh = _d2core_affix_rows(mods, affixes_zh)
            rows_en = _d2core_affix_rows(mods, affixes_en)
            mod_zh = affix_names(rows_zh)
            mod_en = affix_names(rows_en)
            raw_sockets = item.get("sockets") or []
            sock_zh = _format_sockets(raw_sockets, sockets_zh_map, english=False)
            sock_en = _format_sockets(raw_sockets, sockets_en_map, english=True)
            rarity = (
                "mythic" if is_mythic else
                "unique" if ("unique" in item_type_raw or "unique" in key_l) else
                item_type_raw
            )
            if is_tracked or item.get("name") or mod_zh or mod_en or sock_zh or sock_en:
                item_id = f"{index}:{slot}"
                gear[slot] = item_id
                items[item_id] = {
                    "id": key,
                    "name": item.get("name"),
                    "tracked": is_tracked,
                    "itemType": item.get("itemType") or "",
                    "rarity": rarity,
                    "affixes_zh": tuple(mod_zh),
                    "affixes_en": tuple(mod_en),
                    "affix_rows_zh": rows_zh,
                    "affix_rows_en": rows_en,
                    "sockets_zh": sock_zh,
                    "sockets_en": sock_en,
                }
        def _extract_board_specials(board):
            legend_zh, legend_en = [], []
            for entry in board.get("data") or ():
                parts = str(entry).split("_", 2)
                nid = parts[2] if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit() else str(entry)
                info = node_meta_zh.get(nid)
                is_legend = (
                    isinstance(info, dict) and info.get("rarity") == 4
                ) or "legendary" in nid.lower()
                if not is_legend:
                    continue
                zh_name = (info.get("name") if isinstance(info, dict) else None) or nid
                en_info = node_meta_en.get(nid)
                en_name = (en_info.get("name") if isinstance(en_info, dict) else None) or zh_name
                if zh_name not in legend_zh:
                    legend_zh.append(zh_name)
                if en_name not in legend_en:
                    legend_en.append(en_name)
            g_zh, g_en = [], []
            raw_glyphs = board.get("glyph") or {}
            if isinstance(raw_glyphs, dict):
                for _sock, gid in sorted(raw_glyphs.items()):
                    if not gid:
                        continue
                    zh_g = glyphs_zh.get(gid) or gid
                    en_g = glyphs_en.get(gid) or zh_g
                    if zh_g not in g_zh:
                        g_zh.append(zh_g)
                    if en_g not in g_en:
                        g_en.append(en_g)
            return tuple(legend_zh), tuple(legend_en), tuple(g_zh), tuple(g_en)

        boards = []
        for board_id, board in (variant.get("paragon") or {}).items():
            if board.get("deleted"):
                continue
            l_zh, l_en, g_zh, g_en = _extract_board_specials(board)
            boards.append({
                "id": board_id,
                "nodes": board.get("data") or [],
                "rotation": board.get("rotate"),
                "index": board.get("index"),
                "name_zh": (board_layouts.get(board_id) or {}).get("name") or board_id,
                "name_en": (board_layouts_en.get(board_id) or {}).get("name") or board_id,
                "legendary_zh": l_zh,
                "legendary_en": l_en,
                "glyphs_zh": g_zh,
                "glyphs_en": g_en,
            })
        boards.sort(key=lambda entry: (entry["index"] is None, entry["index"] or 0))
        for board in boards:
            layout = board_layouts.get(board["id"])
            if layout:
                board["screenBoard"] = prepare_board(board, layout["data"])
        raw_charms = list((variant.get("charms") or [])[:7])
        talismans_data = []
        for idx, charm in enumerate(raw_charms):
            if not isinstance(charm, dict) or not charm.get("key"):
                talismans_data.append({"slot": idx, "key": "", "zh": "", "en": "", "quality": ""})
                continue
            ckey = str(charm.get("key") or "")
            quality = "Mythic" if charm.get("mythic") else str(charm.get("itemQuality") or "")
            talismans_data.append({
                "slot": idx,
                "key": ckey,
                "zh": talisman_zh_map.get(ckey) or ckey,
                "en": talisman_en_map.get(ckey) or talisman_zh_map.get(ckey) or ckey,
                "quality": quality,
            })
        profiles.append({
            "name": variant.get("name"),
            "items": gear,
            "skillBar": [entry.get("key") for entry in variant.get("equipSkills") or [] if entry],
            "skillTree": {"steps": [{"data": variant.get("skill") or {}}]},
            "paragon": {"steps": [{"data": boards}]} if boards else {},
            "specialization": variant.get("expertise"),
            "talismans": [item.get("key") for item in variant.get("charms") or [] if item],
            "talismans_data": tuple(talismans_data),
            "screenNodes": nodes,
            "warplan": normalize_warplan(variant.get("warplan")),
            "warplanCatalog": warplan_catalog,
            "mercenary": normalize_mercenary(variant.get("mercenary")),
            "mercenaryCatalog": mercenary_catalog,
            "overviewLabels": overview_labels,
            "_default": index == default_index,
        })
    title = build.get("title") or bd
    _BUILD_CACHE[bd] = (title, profiles, items)
    LOGGER.info("[Build][D2Core] 构筑已加载 bd=%s variants=%s refresh=%s", bd, len(profiles), bool(refresh))
    return title, _apply_default_variant(profiles, url), items
