"""汉字 → 拼音：initials（首字母串）与全拼串，一个词各出一个结果。

引擎是 pypinyin（0.55.0，已进 jiuzhang-operator 的 .venv）。为什么不用自己写的
GB2312 边界表：那张表只能判出一级汉字，二级汉字（「圳」「泸」「桦」这些直接进
地区与校名的字）判不出来，还得靠人肉补表；pypinyin 自带词组词典与多音字处理，
「重庆」是 chongqing 而不是 zhongqing，这才是老师真正期望的拼音。

三条口径（2026-12-05 用户确认）：
- **一个词只出一个串**：``initials`` = FIRST_LETTER 拼接，``pinyin`` = 全拼拼接，
  都不带声调、不带分隔符，也不做变体数组；
- **多音字走词组模式**：整段交给 ``lazy_pinyin``（默认 errors="default"），
  词组词典才认得出「重庆 / 长沙 / 银行 / 重要」；绝不逐字拆开喂单字读音；
- **词级覆盖表兜底**：pypinyin 的词组词典没收录的几个小地名（「单县」「解州」），
  按上一轮军令登记的写法纠正；其余一律以 pypinyin 为准。

已知边界：pypinyin 认不出的纯符号原样留在串里（「2022-2023学年」→ 2022-2023xn）；
缺 pypinyin 的部署下这里退化成空串（拼音检索不可用），绝不把整份字典带崩。
"""

from __future__ import annotations

import logging

logger = logging.getLogger("jzo.plugin.org.jiuzhang.bank-engine")

try:  # 缺依赖时退化，不让字典载荷整份崩掉
    from pypinyin import Style, lazy_pinyin
except Exception:  # noqa: BLE001 - 任何导入失败都按「没有拼音能力」处理
    Style = None  # type: ignore[assignment]
    lazy_pinyin = None  # type: ignore[assignment]
    logger.warning("pypinyin 不可用：拼音首字母检索将退化为空串")

# 词级覆盖：值是（首字母串, 全拼串）。只登记 pypinyin 词组词典读不准、且确实
# 出现在地名 / 校名里的片段；表外的一律以 lazy_pinyin 为准，绝不逐字硬凑。
_WORD_FIXES: dict[str, tuple[str, str]] = {
    "重庆": ("cq", "chongqing"),        # chóng qìng
    "长沙": ("cs", "changsha"),
    "长春": ("cc", "changchun"),
    "厦门": ("xm", "xiamen"),
    "六安": ("la", "luan"),             # lù ān
    "蚌埠": ("bb", "bengbu"),
    "亳州": ("bz", "bozhou"),
    "单县": ("sx", "shanxian"),         # shàn xiàn（pypinyin 给 dx / danxian）
    "解州": ("xz", "xiezhou"),          # xiè zhōu（pypinyin 给 jz / jiezhou）
    "都江堰": ("djy", "dujiangyan"),
    "番禺": ("py", "panyu"),
    "东莞": ("dg", "dongguan"),
}
# 长的先匹配：多字片段不能被它自己的前缀抢走。
_WORD_FIX_ORDER: tuple[tuple[str, tuple[str, str]], ...] = tuple(
    sorted(_WORD_FIXES.items(), key=lambda pair: len(pair[0]), reverse=True)
)


def _plain(text: str) -> tuple[str, str]:
    """不含覆盖片段的一段文字 → （首字母串, 全拼串），统一小写。"""
    if not text or lazy_pinyin is None:
        return "", ""
    initials = "".join(lazy_pinyin(text, style=Style.FIRST_LETTER))
    full = "".join(lazy_pinyin(text))
    return initials.lower(), full.lower()


def _fix_at(text: str, index: int) -> tuple[str, tuple[str, str]] | None:
    """从 index 起有没有命中词级覆盖表；命中回（片段, （首字母, 全拼））。"""
    for word, spellings in _WORD_FIX_ORDER:
        if text.startswith(word, index):
            return word, spellings
    return None


def pinyin_pair(text: object) -> tuple[str, str]:
    """词 → （initials, pinyin）一次算清，两串同源、口径一致。

    ```
    pinyin_pair("学校统考")   -> ("xxtk", "xuexiaotongkao")
    pinyin_pair("哈三中")     -> ("hsz", "hasanzhong")
    pinyin_pair("重庆")       -> ("cq", "chongqing")
    ```
    """
    raw = str(text or "")
    if lazy_pinyin is None:
        return "", ""
    initials: list[str] = []
    full: list[str] = []
    plain_start = 0
    index = 0
    while index < len(raw):
        fix = _fix_at(raw, index)
        if fix is None:
            index += 1
            continue
        word, (fix_initials, fix_full) = fix
        if plain_start < index:
            part_initials, part_full = _plain(raw[plain_start:index])
            initials.append(part_initials)
            full.append(part_full)
        initials.append(fix_initials)
        full.append(fix_full)
        index += len(word)
        plain_start = index
    if plain_start < len(raw):
        part_initials, part_full = _plain(raw[plain_start:])
        initials.append(part_initials)
        full.append(part_full)
    return "".join(initials), "".join(full)


def pinyin_initials(text: object) -> str:
    """词 → 拼音首字母串（一个词一个结果，不做变体）。"""
    return pinyin_pair(text)[0]


def pinyin_full(text: object) -> str:
    """词 → 全拼串（不带声调、不带分隔符）。"""
    return pinyin_pair(text)[1]


__all__ = ["pinyin_full", "pinyin_initials", "pinyin_pair"]
