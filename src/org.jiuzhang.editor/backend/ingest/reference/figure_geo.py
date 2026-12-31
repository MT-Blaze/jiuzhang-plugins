"""MinerU 插图坐标仲裁（content_list bbox → 题干/选项/解析归属）。

源自 JudgePeach/math-question-bank，AGPL-3.0-only，已修改。
参考文件：``mathbank/figure_repair.py`` 的 GEO 路线（``_align_window`` / ``_geo_decide`` /
``_geo_apply`` / ``_grid_letters`` / ``_geo_purge_leaked_labels`` 等）。
改动范围：从 1154 行原文件拆出；去掉 ``image_layouts`` 播种；图片引用兼容整卷结果包
相对路径。几何判定、窗口对齐、网格标号与跨题泄漏标号清理的保守边界原样保留。
"""

from __future__ import annotations

import re

from .figure_common import (ANSWER_HEADER_RE, ANSWER_ZONE_RE, CHOICE_TYPES,
                            FIGURE_BLOCK_TYPES, FALLBACK_UNIT, IMG_ANY_RE,
                            LABEL_BLOCK_RE, MAX_GRID_LABELS, NOISE_BLOCK_TYPES,
                            STANDARD_LABELS, asset_name, band, card_figure_urls,
                            center, content_image_keys, is_repairable_ref,
                            line_kind, match_key, norm_label)

_INLINE_OPTION_RE = re.compile(r"(?:^|(?<=\s))([A-DＡ-Ｄ])\s*[.．、,，:：)）]")
_IMG_ONLY_RE = re.compile(r"^\s*!\[[^\]]*\]\(\s*([^)\s]+)[^)]*\)\s*$")


def _label_block_letter(text):
    value = (text or "").strip()
    if not value or ANSWER_ZONE_RE.match(value):
        return ""
    match = LABEL_BLOCK_RE.match(value)
    return norm_label(match.group(1)) if match else ""


def _image_paths_list(q):
    from .figure_common import image_paths_list
    return image_paths_list(q)


def _card_figure_urls(q):
    return card_figure_urls(q)


def _figure_locations(q):
    place = {}
    dupes = set()

    def record(url, zone, label, movable):
        name = asset_name(url)
        if not name or not is_repairable_ref(url):
            return
        if name in place:
            dupes.add(name)
            return
        place[name] = (zone, label, movable)

    current = None
    for line in (q.get("content") or "").split("\n"):
        kind, payload = line_kind(line)
        if kind == "image":
            record(payload, "option" if current else "stem", current, True)
            continue
        if kind == "label" and payload:
            current = payload[0]
        for match in IMG_ANY_RE.finditer(line):
            record(match.group(1), "option" if current else "stem", current, False)
    for line in (q.get("answer_markdown") or "").split("\n"):
        kind, payload = line_kind(line)
        if kind == "image":
            record(payload, "answer", None, True)
            continue
        for match in IMG_ANY_RE.finditer(line):
            record(match.group(1), "answer", None, False)
    for name in _card_figure_urls(q):
        place.setdefault(name, ("none", None, True))
    return place, dupes


def align_window(q, layout, cursor):
    hay = match_key(q.get("content") or "") + "\x00" + match_key(
        q.get("answer_markdown") or "")
    blocks = layout["blocks"]
    first = None
    for index in range(max(0, cursor), len(blocks)):
        block = blocks[index]
        if block["type"] in NOISE_BLOCK_TYPES or not block["text"]:
            continue
        key = match_key(block["text"])
        if len(key) >= 6 and key in hay:
            first = index
            break
    if first is None:
        return None
    while first > 0 and blocks[first - 1]["type"] in FIGURE_BLOCK_TYPES:
        first -= 1
    last = first
    last_text = first
    index = first
    while index < len(blocks):
        block = blocks[index]
        if (block["type"] in FIGURE_BLOCK_TYPES
                or block["type"] in NOISE_BLOCK_TYPES or not block["text"]):
            index += 1
            continue
        key = match_key(block["text"])
        if not key or key not in hay:
            break
        last_text = index
        last = index
        index += 1
    return (first, last, last_text + 1)


def has_text_options(q):
    for line in (q.get("content") or "").split("\n"):
        kind, payload = line_kind(line)
        if kind == "label" and payload and payload[1]:
            return True
        if kind == "text":
            letters = {norm_label(ch) for ch in _INLINE_OPTION_RE.findall(line)}
            letters.discard("")
            if len(letters) >= 3:
                return True
    return False


def page_label_anchors(layout, page):
    out = []
    for block in layout["blocks"]:
        if block["page"] != page or block["bbox"] is None:
            continue
        if block["type"] in NOISE_BLOCK_TYPES:
            continue
        letter = _label_block_letter(block["text"])
        if letter:
            out.append({"letter": letter, "bbox": block["bbox"],
                        "seq": block["seq"], "page": page})
    return out


def anchor_cell(bbox, rows, unit):
    ax0, ay0, ax1, ay1 = bbox
    acy = (ay0 + ay1) / 2.0
    best = None
    best_gap = None
    for row in rows:
        for cell in row["items"]:
            cx0, cy0, cx1, cy1 = cell["bbox"]
            ccy = center(cell["bbox"])[1]
            gap = None
            same_row = abs(acy - ccy) <= 0.55 * max(cy1 - cy0, ay1 - ay0, unit)
            if same_row and ax0 < cx0 and -unit <= cx0 - ax1 <= 4 * unit:
                gap = abs(cx0 - ax1)
            same_col = cx0 < ax1 and ax0 < cx1
            if gap is None and same_col and ay1 <= cy1 and 0 <= cy0 - ay1 <= 2 * unit:
                gap = abs(cy0 - ay1)
            if gap is not None and (best_gap is None or gap < best_gap):
                best, best_gap = cell, gap
    return best


def _index_of(items, target):
    for index, item in enumerate(items):
        if item is target:
            return index
    return None


def grid_letters(figs, layout, page, used_anchors):
    if not 2 <= len(figs) <= MAX_GRID_LABELS:
        return None
    unit = layout["pages"].get(page, {}).get("unit", FALLBACK_UNIT)
    rows = []
    for block in sorted(figs, key=lambda item: center(item["bbox"])[1]):
        cy = center(block["bbox"])[1]
        height = block["bbox"][3] - block["bbox"][1]
        if rows and abs(cy - rows[-1]["cy"]) <= 0.55 * max(height, rows[-1]["h"]):
            rows[-1]["items"].append(block)
            rows[-1]["cy"] = sum(center(item["bbox"])[1]
                                 for item in rows[-1]["items"]) / len(rows[-1]["items"])
        else:
            rows.append({"cy": cy, "h": height, "items": [block]})
    for row in rows:
        row["items"].sort(key=lambda item: item["bbox"][0])
    order = [block for row in rows for block in row["items"]]
    letters = list(STANDARD_LABELS[:len(order)])
    if len(rows) < 2 or max(len(row["items"]) for row in rows) < 2:
        return letters
    evidence = 0
    for anchor in page_label_anchors(layout, page):
        cell = anchor_cell(anchor["bbox"], rows, unit)
        if cell is None:
            continue
        position = _index_of(order, cell)
        if position is None or letters[position] != anchor["letter"]:
            return None
        evidence += 1
        used_anchors.append(anchor)
    return letters if evidence else None


def _by_page(items):
    grouped = {}
    for item in items:
        grouped.setdefault(item["page"], []).append(item)
    return grouped


def geo_decide(q, layout, window, used_anchors):
    blocks = layout["blocks"]
    lo, hi, tail_from = window
    own = blocks[lo:hi + 1]
    urls = _card_figure_urls(q)
    if not urls or not any(block["type"] in FIGURE_BLOCK_TYPES
                           and block["asset"] in urls for block in own):
        return {}
    ans_seq = next(
        (block["seq"] for block in own
         if block["type"] not in NOISE_BLOCK_TYPES
         and ANSWER_ZONE_RE.match(block["text"])), None)
    stem, answer = {}, {}
    for block in own:
        if (block["bbox"] is None or block["page"] is None
                or block["type"] in NOISE_BLOCK_TYPES
                or block["type"] in FIGURE_BLOCK_TYPES
                or not block["text"].strip()):
            continue
        bucket = answer if (ans_seq is not None and block["seq"] >= ans_seq) else stem
        bucket.setdefault(block["page"], []).append(block["bbox"])
    verdicts = {}
    pending = []
    for block in own:
        if block["type"] not in FIGURE_BLOCK_TYPES or block["asset"] not in urls:
            continue
        geo = layout["pages"].get(block["page"]) if block["page"] is not None else None
        if block["bbox"] is None or geo is None or geo["two_col"]:
            continue
        cx, cy = center(block["bbox"])
        tol = geo["unit"] * 0.5
        if not (geo["x0"] - tol <= cx <= geo["x1"] + tol):
            continue
        stem_band = band(stem[block["page"]]) if block["page"] in stem else None
        answer_band = band(answer[block["page"]]) if block["page"] in answer else None
        if answer_band is not None and cy >= answer_band["top"] - tol:
            if block["seq"] is not None and block["seq"] >= tail_from:
                continue
            verdicts[block["asset"]] = {"zone": "answer", "label": None,
                                        "url": urls[block["asset"]]}
        elif stem_band is not None and cy <= stem_band["bottom"] + tol:
            verdicts[block["asset"]] = {"zone": "stem", "label": None,
                                        "url": urls[block["asset"]]}
        else:
            pending.append(block)
    if has_text_options(q):
        for block in pending:
            verdicts[block["asset"]] = {"zone": "stem", "label": None,
                                        "url": urls[block["asset"]]}
        return verdicts
    for page, figs in _by_page(pending).items():
        stem_band = band(stem[page]) if page in stem else None
        answer_band = band(answer[page]) if page in answer else None
        if stem_band is None or answer_band is None or answer_band["top"] <= stem_band["bottom"]:
            continue
        band_all = [
            block for block in own
            if block["type"] in FIGURE_BLOCK_TYPES and block["bbox"] is not None
            and block["page"] == page
            and stem_band["bottom"] < center(block["bbox"])[1] < answer_band["top"]
        ]
        if len(band_all) != len(figs) or any(block["asset"] not in urls
                                             for block in band_all):
            continue
        letters = grid_letters(band_all, layout, page, used_anchors)
        if letters is None:
            continue
        for block, letter in zip(band_all, letters):
            verdicts[block["asset"]] = {"zone": "option", "label": letter,
                                        "url": urls[block["asset"]]}
    return verdicts


def _is_relocatable_image_line(line, urls):
    kind, payload = line_kind(line)
    return kind == "image" and asset_name(payload) in urls


def _option_start_index(lines):
    for index, line in enumerate(lines):
        kind, payload = line_kind(line)
        if kind == "label" and payload:
            return index
        if kind == "text":
            letters = {norm_label(ch) for ch in _INLINE_OPTION_RE.findall(line)}
            letters.discard("")
            if len(letters) >= 2:
                return index
    return None


def _option_block_end(lines, idx):
    total = len(lines)
    index = idx + 1
    while index < total:
        kind, _payload = line_kind(lines[index])
        if kind == "image":
            index += 1
            continue
        if kind == "blank":
            probe = index
            while probe < total and line_kind(lines[probe])[0] == "blank":
                probe += 1
            if probe < total and line_kind(lines[probe])[0] == "image":
                index = probe
                continue
        break
    return index


def _insert_label_line(lines, letter):
    kinds = [line_kind(line) for line in lines]
    later = [index for index, (kind, payload) in enumerate(kinds)
             if kind == "label" and payload and payload[0] > letter]
    if later:
        at = min(later)
        while at > 0 and not lines[at - 1].strip():
            at -= 1
    else:
        earlier = [index for index, (kind, payload) in enumerate(kinds)
                   if kind == "label" and payload and payload[0] < letter]
        at = _option_block_end(lines, max(earlier)) if earlier else len(lines)
    lines.insert(at, "%s．" % letter)
    lines.insert(at + 1, "")
    return at


def _insert_under_option(lines, letter, url):
    index = None
    for pos, line in enumerate(lines):
        kind, payload = line_kind(line)
        if kind == "label" and payload and payload[0] == letter:
            index = _option_block_end(lines, pos)
            break
    if index is None:
        index = _option_block_end(lines, _insert_label_line(lines, letter) + 1)
    lines.insert(index, "![](%s)" % url)
    lines.insert(index + 1, "")


def _insert_into_stem(lines, url):
    at = _option_start_index(lines)
    if at is None:
        for index, line in enumerate(lines):
            if ANSWER_HEADER_RE.match(line):
                at = index
                break
    if at is None:
        at = len(lines)
        while at > 0 and not lines[at - 1].strip():
            at -= 1
    lines.insert(at, "![](%s)" % url)
    lines.insert(at + 1, "")


def _insert_into_answer(answer_lines, url):
    at = 0
    for index, line in enumerate(answer_lines):
        if ANSWER_HEADER_RE.match(line):
            at = index + 1
    while at < len(answer_lines) and not answer_lines[at].strip():
        at += 1
    answer_lines.insert(at, "![](%s)" % url)
    answer_lines.insert(at + 1, "")


def _insert_sort_key(item):
    zone, letter, _url = item
    order = {"stem": 0, "answer": 1}.get(zone, 2)
    return (order, -ord(letter) if letter else 0)


def geo_apply(q, decision, records):
    place, dupes = _figure_locations(q)
    drop = set()
    inserts = []
    for asset in sorted(decision["verdicts"]):
        verdict = decision["verdicts"][asset]
        url, zone, letter = verdict["url"], verdict["zone"], verdict["label"]
        now = place.get(asset, ("none", None, True))
        if now[2] is False:
            continue
        settled = (
            (zone == "option" and now[0] == "option" and now[1] == letter)
            or (zone == "stem" and now[0] in ("stem", "option"))
            or (zone == "answer" and now[0] == "answer")
        )
        if settled and asset not in dupes:
            continue
        drop.add(url)
        inserts.append((zone, letter, url))
        rec = {"rule": "GEO", "image": asset_name(url), "zone": zone,
               "label": letter, "from": now[0]}
        if now[0] == "option":
            rec["from_label"] = now[1]
        records.append(rec)
    if not drop:
        return
    drop = {asset_name(url) for url in drop}
    lines = [line for line in (q.get("content") or "").split("\n")
             if not _is_relocatable_image_line(line, drop)]
    answer_lines = [line for line in (q.get("answer_markdown") or "").split("\n")
                    if not _is_relocatable_image_line(line, drop)]
    for zone, letter, url in sorted(inserts, key=_insert_sort_key):
        if zone == "option":
            _insert_under_option(lines, letter, url)
        elif zone == "stem":
            _insert_into_stem(lines, url)
        else:
            _insert_into_answer(answer_lines, url)
    q["content"] = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
    q["answer_markdown"] = re.sub(r"\n{3,}", "\n\n", "\n".join(answer_lines)).strip()


def _drop_isolated_label(q, letter):
    answer = q.get("answer_markdown") or ""
    if not answer.strip():
        return False
    kept = []
    hit = False
    for line in answer.split("\n"):
        kind, payload = line_kind(line)
        if (not hit and kind == "label" and payload
                and payload[0] == letter and not payload[1]):
            hit = True
            continue
        kept.append(line)
    if not hit or not match_key("\n".join(kept)):
        return False
    q["answer_markdown"] = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    return True


def purge_leaked_labels(parsed_questions, decisions):
    if not decisions:
        return []
    holders = {}
    for decision in decisions.values():
        for seq in range(decision["window"][0], decision["window"][1] + 1):
            holders.setdefault(seq, decision)
    positions = {id(q): i for i, q in enumerate(parsed_questions, start=1)
                 if isinstance(q, dict)}
    notes = []
    for decision in decisions.values():
        lo, hi = decision["window"][0], decision["window"][1]
        for anchor in decision["anchors"]:
            if anchor["seq"] is None or lo <= anchor["seq"] <= hi:
                continue
            holder = holders.get(anchor["seq"])
            if holder is None or holder is decision:
                continue
            card = holder["card"]
            if not _drop_isolated_label(card, anchor["letter"]):
                continue
            rec = {"rule": "GEO", "zone": "stray_label", "label": anchor["letter"]}
            card["_figure_repair"] = (card.get("_figure_repair") or []) + [rec]
            idx = positions.get(id(card), 0)
            notes.append("第 %d 题 GEO：解析里泄漏的孤立标号「%s.」按坐标属别题选项，已剔除"
                         % (idx, anchor["letter"]))
    return notes


def decisions_for(gated, figure_layout):
    decisions = {}
    cursor = 0
    for q in gated:
        window = align_window(q, figure_layout, cursor)
        if window is None:
            continue
        cursor = max(cursor, window[1] + 1)
        anchors = []
        verdicts = geo_decide(q, figure_layout, window, anchors)
        if verdicts:
            decisions[id(q)] = {"verdicts": verdicts, "window": window,
                                "anchors": anchors, "card": q}
    return decisions


__all__ = ["decisions_for", "geo_apply", "purge_leaked_labels"]
