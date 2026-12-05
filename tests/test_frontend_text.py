"""页面上的中文不能有多出来的空格：JSX 里一段中文分两行写，换行的地方会变成一个空格（「同样多）。 月中才开始」）。

一段话写在一行里；要分行就每一句包成 {'……'}，或者在换行处接 {表达式}。
"""

import re
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "frontend" / "src"
# 汉字和全角标点（，。：；、（）「」）
CJK = re.compile(r"[　-〿一-鿿＀-￯]")


def test_no_line_break_inside_chinese_text():
    bad = []
    for path in sorted(SRC.rglob("*.tsx")):
        lines = path.read_text(encoding="utf-8").split("\n")
        for n in range(1, len(lines)):
            a, b = lines[n - 1].rstrip(), lines[n].strip()
            if not a or not b or a.lstrip().startswith(("//", "*", "/*", "{/*")):
                continue
            if CJK.fullmatch(a[-1]) and CJK.fullmatch(b[0]):
                bad.append(f"{path.relative_to(SRC)}:{n + 1}: …{a.strip()[-12:]} ⏎ {b[:12]}…")
    assert not bad, "中文在这些地方分了行，页面上会多出一个空格：\n" + "\n".join(bad)


def test_alert_levels_are_not_global_css_classes():
    """提醒的级别直接当 <li> 的类名（pages/Overview.tsx）。样式里有同名的全局类，提醒整行就坏了：
    11-04 给 ⓘ 按钮写的 .info 把 info 级别的提醒缩成一个小圆点，字全被裁掉。"""
    css = (SRC / "styles.css").read_text(encoding="utf-8") + (SRC / "journal" / "journal.css").read_text(encoding="utf-8")
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    bad = [level for level in ("red", "warn", "info") if re.search(rf"(^|[\s,}}])\.{level}\b(?!-)", css, flags=re.M)]
    assert not bad, f"这些提醒级别在样式里是全局类：{bad}"


def test_account_tags_match_the_backend():
    """账户的标签写了两份：tradeledger/tags.py 和 fmt.ts 的 ACCOUNT_TAGS、TAG_NAME（页面上挑、显示用）。代号、名称、哪组、先后要一样。"""
    from tradeledger import tags

    fmt = (SRC / "fmt.ts").read_text(encoding="utf-8")
    block = re.search(r"export const ACCOUNT_TAGS[^=]*= \[(.*?)\n\]", fmt, flags=re.S).group(1)
    front = re.findall(r"\['(\w+)', '([^']+)', '([^']+)'\]", block)
    assert front == [(t["key"], t["name"], t["group"]) for t in tags.TAGS]
    groups = re.findall(r"\['(\w+)', '[^']+'\]", re.search(r"export const TAG_GROUPS.*", fmt).group(0))
    assert groups == list(dict.fromkeys(t["group"] for t in tags.TAGS))
    auto = dict(re.findall(r"(\w+): '([^']+)'", re.search(r"export const TAG_NAME.*", fmt).group(0)))
    assert auto == {t["key"]: t["name"] for t in tags.AUTO}
    status = re.findall(r"'(\w+)'", re.search(r"export const TAG_STATUS.*", fmt).group(0))
    assert set(status) == tags.STATUS
