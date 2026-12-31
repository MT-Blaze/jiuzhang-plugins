"""MinerU 卡片插图归属修复（文本规则 R1–R4 + 可选坐标仲裁 GEO）。

源自 JudgePeach/math-question-bank，AGPL-3.0-only，已修改。
参考文件：``mathbank/figure_repair.py``（原文件 1154 行）。
改动范围：
- 按九章算子单文件 500 行口径拆成 ``figure_common`` / ``figure_layout`` /
  ``figure_geo`` / 本文件；本文件只保留文本规则 R1–R4、保守闸门与编排；
- 去掉参考项目的 ``image_layouts`` 播种（九章题目契约不存该字段）；
- 图片识别范围从 ``mineru_*`` 扩展到整卷结果包相对路径（``images/...``），
  其余规则顺序（R2 → R1 → R3 → R4）与保守边界逐条保留。
"""

from __future__ import annotations

import re

from .figure_common import (ANSWER_HEADER_RE, CHOICE_TYPES, FIGURE_REF_RE,
                            IMG_ANY_RE, INLINE_LABEL_RE, LABEL_RE,
                            STANDARD_LABELS, asset_name, card_figure_urls,
                            choice_labels, content_image_keys, image_paths_list,
                            is_repairable_ref, line_kind, norm_label)

__all__ = ["repair_parsed_questions"]


def _find_empty_options(lines):
    kinds = [line_kind(line) for line in lines]
    empties = []
    for index, (kind, payload) in enumerate(kinds):
        if kind != "label" or not payload or payload[1]:
            continue
        nxt = next((k for k, _ in kinds[index + 1:] if k != "blank"), None)
        if nxt is None or nxt == "label":
            empties.append((index, payload[0]))
    return empties


def _find_leading_image_cluster(answer_lines):
    kinds = [line_kind(line) for line in answer_lines]
    index = 0
    while index < len(kinds) and (
            kinds[index][0] == "blank"
            or (kinds[index][0] == "text"
                and ANSWER_HEADER_RE.match(answer_lines[index]))):
        index += 1
    idxs = []
    while index < len(kinds):
        if kinds[index][0] == "image":
            idxs.append(index)
            index += 1
            continue
        if kinds[index][0] == "blank":
            probe = index
            while probe < len(kinds) and kinds[probe][0] == "blank":
                probe += 1
            if probe < len(kinds) and kinds[probe][0] == "image":
                index = probe
                continue
        break
    return [kinds[pos][1] for pos in idxs], idxs


def _option_tail_is_clean(lines):
    kinds = [line_kind(line) for line in lines]
    last_label = -1
    for index, (kind, payload) in enumerate(kinds):
        if kind == "label" and payload:
            last_label = index
    if last_label < 0:
        return False
    return all(kind in ("blank", "image") for kind, _ in kinds[last_label + 1:])


def _repair_r2(q, records):
    content_keys = content_image_keys(q.get("content") or "")
    answer = q.get("answer_markdown") or ""
    if not content_keys or not answer.strip():
        return
    kept, dropped = [], []
    for line in answer.split("\n"):
        kind, url = line_kind(line)
        if kind == "image" and asset_name(url) in content_keys:
            dropped.append(asset_name(url))
            continue
        kept.append(line)
    if dropped:
        q["answer_markdown"] = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
        records.extend({"rule": "R2", "image": name} for name in dropped)


def _repair_r1(q, records):
    content = q.get("content") or ""
    answer = q.get("answer_markdown") or ""
    if not content.strip() or not answer.strip():
        return
    lines = content.split("\n")
    labels = choice_labels([line_kind(line) for line in lines])
    if labels is None:
        return
    empties = _find_empty_options(lines)
    urls, cluster_idxs = _find_leading_image_cluster(answer.split("\n"))
    if not urls:
        return
    content_keys = content_image_keys(content)
    if any((not is_repairable_ref(url)) or asset_name(url) in content_keys
           for url in urls):
        return
    leftover = urls[len(empties):]
    prefix = list(STANDARD_LABELS[:len(labels)])
    missing_tail = STANDARD_LABELS[len(labels):] if labels == prefix else ""
    if leftover and (not missing_tail or len(leftover) != len(missing_tail)
                     or not _option_tail_is_clean(lines)):
        return
    answer_lines = answer.split("\n")
    for (line_idx, letter), url in sorted(
            zip(empties, urls), key=lambda pair: pair[0][0], reverse=True):
        lines.insert(line_idx + 1, "![](%s)" % url)
        records.append({"rule": "R1", "image": asset_name(url), "target_label": letter})
    for letter, url in zip(missing_tail, leftover):
        while lines and not lines[-1].strip():
            lines.pop()
        lines.append("%s．" % letter)
        lines.append("![](%s)" % url)
        records.append({"rule": "R1", "image": asset_name(url),
                        "target_label": letter, "forced_label": True})
    for idx in sorted(cluster_idxs, reverse=True):
        del answer_lines[idx]
    q["content"] = "\n".join(lines)
    q["answer_markdown"] = re.sub(r"\n{3,}", "\n\n", "\n".join(answer_lines)).strip()


def _repair_r3(q, records):
    content = q.get("content") or ""
    lines = content.split("\n")
    kinds = [line_kind(line) for line in lines]
    if choice_labels(kinds) is None:
        return
    inserts = []
    last_label = None
    index, total = 0, len(kinds)
    while index < total:
        kind, payload = kinds[index]
        if kind == "label" and payload:
            last_label = payload[0]
            index += 1
            continue
        if kind == "image" and last_label:
            previous = next((kinds[j] for j in range(index - 1, -1, -1)
                             if kinds[j][0] != "blank"), None)
            if previous and previous[0] == "image":
                j = index
                floats = 0
                while j < total:
                    if kinds[j][0] == "image":
                        floats += 1
                        j += 1
                        continue
                    if kinds[j][0] == "blank":
                        probe = j
                        while probe < total and kinds[probe][0] == "blank":
                            probe += 1
                        if probe < total and kinds[probe][0] == "image":
                            j = probe
                            continue
                        j = probe
                    break
                nxt = kinds[j] if j < total else (None, None)
                if (floats == 1 and nxt[0] == "label" and nxt[1]
                        and ord(nxt[1][0]) - ord(last_label) == 2
                        and is_repairable_ref(payload)):
                    missing = chr(ord(last_label) + 1)
                    inserts.append((index, missing))
                    records.append({"rule": "R3", "image": asset_name(payload),
                                    "label": missing})
        index += 1
    for idx, letter in sorted(inserts, reverse=True):
        lines.insert(idx, "%s．" % letter)
    if inserts:
        q["content"] = "\n".join(lines)


def _is_option_line(line):
    kind, _payload = line_kind(line)
    if kind in ("label", "image"):
        return True
    letters = {norm_label(ch) for ch in INLINE_LABEL_RE.findall(line)}
    return len(letters) >= 2


def _repair_r4(q, records):
    content = q.get("content") or ""
    if not FIGURE_REF_RE.search(content):
        return
    answer_text = q.get("answer_markdown") or ""
    used = content_image_keys(content)
    candidates = [
        url for url in image_paths_list(q)
        if isinstance(url, str) and is_repairable_ref(url)
        and asset_name(url) not in used
        and asset_name(url) not in answer_text
    ]
    if len(candidates) != 1:
        return
    url = candidates[0]
    lines = content.split("\n")
    mention = -1
    first_option = len(lines)
    for index, line in enumerate(lines):
        if _is_option_line(line):
            first_option = min(first_option, index)
            continue
        if FIGURE_REF_RE.search(line):
            mention = index
    insert_at = mention + 1 if mention >= 0 else first_option
    if insert_at == 0:
        return
    lines.insert(insert_at, "![](%s)" % url)
    lines.insert(insert_at + 1, "")
    q["content"] = "\n".join(lines)
    records.append({"rule": "R4", "image": asset_name(url)})


def _repair_gate_open(q):
    content = q.get("content")
    if not isinstance(content, str) or not content.strip():
        return False
    q_type = q.get("question_type") or ""
    if q_type and q_type not in CHOICE_TYPES:
        return False
    answer = q.get("answer_markdown") or ""
    if (not any(is_repairable_ref(url) for url in IMG_ANY_RE.findall(
            content + "\n" + answer))
            and not any(is_repairable_ref(path) for path in image_paths_list(q)
                        if isinstance(path, str))):
        return False
    return True


def _note_text(idx, rec):
    rule = rec.get("rule")
    if rule == "GEO":
        if rec.get("zone") == "stray_label":
            return ("第 %d 题 GEO：解析里泄漏的孤立标号「%s.」按坐标属别题选项，已剔除"
                    % (idx, rec["label"]))
        where = {"stem": "题干", "answer": "解析"}.get(
            rec["zone"], "选项 %s" % rec["label"])
        if rec.get("from") == "none":
            return "第 %d 题 GEO：%s 按坐标属%s，正文缺引用已补回" % (
                idx, rec["image"], where)
        origin = {"stem": "题干", "answer": "解析", "option": "选项"}
        if rec.get("from") == "option" and rec.get("from_label"):
            return "第 %d 题 GEO：%s 按坐标属%s，已从选项 %s 归位" % (
                idx, rec["image"], where, rec["from_label"])
        return "第 %d 题 GEO：%s 按坐标属%s，已从%s搬正" % (
            idx, rec["image"], where, origin.get(rec.get("from"), "原位置"))
    if rule == "R2":
        return "第 %d 题 R2：解析重复图 %s 已删除" % (idx, rec["image"])
    if rule == "R1":
        return "第 %d 题 R1：解析首图 %s 已回填选项 %s%s" % (
            idx, rec["image"], rec["target_label"],
            "（并补出标号行）" if rec.get("forced_label") else "")
    if rule == "R4":
        return "第 %d 题 R4：题干提到图而正文无引用，原卷配图 %s 已补回题干" % (
            idx, rec["image"])
    return "第 %d 题 R3：浮动图 %s 已补标号 %s" % (
        idx, rec["image"], rec["label"])


def repair_parsed_questions(parsed_questions, figure_layout=None):
    """就地修复一批卡片；返回人类可读 note 列表（坐标优先、文本规则后备）。"""
    from . import figure_geo
    gated = [q for q in parsed_questions
             if isinstance(q, dict) and _repair_gate_open(q)]
    decisions = {}
    if figure_layout and figure_layout.get("figures"):
        decisions = figure_geo.decisions_for(gated, figure_layout)
    notes = []
    for idx, q in enumerate(parsed_questions, start=1):
        if not isinstance(q, dict) or not _repair_gate_open(q):
            continue
        records = []
        decision = decisions.get(id(q))
        if decision:
            figure_geo.geo_apply(q, decision, records)
        else:
            _repair_r2(q, records)
            _repair_r1(q, records)
            _repair_r3(q, records)
            _repair_r4(q, records)
        if not records:
            continue
        q["_figure_repair"] = (q.get("_figure_repair") or []) + records
        for rec in records:
            notes.append(_note_text(idx, rec))
    notes += figure_geo.purge_leaked_labels(parsed_questions, decisions)
    return notes
