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
