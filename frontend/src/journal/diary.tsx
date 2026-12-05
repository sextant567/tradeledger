// 一天的日记（docs/tradezella-replace.md 第 4.8 节）：Tiptap，只开标题、粗体、列表、颜色。存在库里的 journal_days，不分账户，有修改记录；
// 离开编辑框或者离开这一天就存，也可以点「存」、按 ⌘S。每笔的笔记不变，还在单笔页。

import { useEffect, useRef, useState } from "react";
import { Color, TextStyle } from "@tiptap/extension-text-style";
import { EditorContent, useEditor } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import { SkelLines } from "../skeleton";
import { api, saveDiary, useQuery } from "./client";

const EXTENSIONS = [
  StarterKit.configure({ heading: { levels: [2, 3] }, blockquote: false, code: false, codeBlock: false, horizontalRule: false, italic: false, strike: false, underline: false, link: false }),
  TextStyle, Color,
];
// 颜色存的是全站的变量，深浅色都看得清
const COLORS: [string, string][] = [["var(--bad)", "红"], ["var(--good)", "绿"], ["var(--warn)", "橙"]];

export function DiaryEditor({ day }: { day: string }) {
  const doc = useQuery({ queryKey: ["journal-diary", day], queryFn: () => api.diary(day) });
  if (doc.error) return <p className="error small">{`日记读取失败：${doc.error.message}`}</p>;
  if (!doc.data) return <SkelLines n={4} />;
  return <Editor key={day} day={day} initial={doc.data.body} />;
}

function Editor({ day, initial }: { day: string; initial: Record<string, unknown> | null }) {
  const [status, setStatus] = useState<"saved" | "dirty" | "saving">("saved");
  const [error, setError] = useState<string | null>(null);
  const dirty = useRef(false);
  const save = useRef(() => {});
  const editor = useEditor({
    extensions: EXTENSIONS, content: initial ?? "", shouldRerenderOnTransaction: true, immediatelyRender: true,
    onUpdate: () => { dirty.current = true; setStatus("dirty"); },
    onBlur: () => save.current(),
  });
  save.current = () => {
    if (!dirty.current) return;
    dirty.current = false;
    setStatus("saving");
    setError(null);
    saveDiary(day, editor.isEmpty ? null : editor.getJSON()).then(
      () => setStatus(dirty.current ? "dirty" : "saved"),
      (e: Error) => { dirty.current = true; setError(e.message); setStatus("dirty"); },
    );
  };
  useEffect(() => () => save.current(), []);  // 离开这一天
  const tool = (text: string, active: boolean, run: () => void) => (
    // 按下时不抢走焦点：不然选中的字没了，也会触发一次存
    <button type="button" className="btn small" aria-pressed={active} onMouseDown={(e) => e.preventDefault()} onClick={run}>{text}</button>
  );
  const chain = () => editor.chain().focus();
  return (
    <div className="j-diary" onKeyDown={(e) => { if ((e.metaKey || e.ctrlKey) && e.key === "s") { e.preventDefault(); save.current(); } }}>
      <div className="j-diary-bar" role="toolbar" aria-label="日记的格式">
        {tool("标题", editor.isActive("heading", { level: 2 }), () => chain().toggleHeading({ level: 2 }).run())}
        {tool("小标题", editor.isActive("heading", { level: 3 }), () => chain().toggleHeading({ level: 3 }).run())}
        {tool("粗体", editor.isActive("bold"), () => chain().toggleBold().run())}
        {tool("列表", editor.isActive("bulletList"), () => chain().toggleBulletList().run())}
        {tool("编号", editor.isActive("orderedList"), () => chain().toggleOrderedList().run())}
        <span className="j-diary-colors">
          {COLORS.map(([color, name]) => (
            <button key={name} type="button" className="j-diary-color" style={{ background: color }} title={name} aria-label={`字色：${name}`} aria-pressed={editor.isActive("textStyle", { color })}
              onMouseDown={(e) => e.preventDefault()} onClick={() => (editor.isActive("textStyle", { color }) ? chain().unsetColor().run() : chain().setColor(color).run())} />
          ))}
        </span>
        <span className="j-diary-gap" />
        <span className="muted small">{status === "saving" ? "保存中…" : status === "dirty" ? "未保存" : initial || editor.getText() ? "已保存" : ""}</span>
        <button type="button" className="btn small" disabled={status !== "dirty"} onMouseDown={(e) => e.preventDefault()} onClick={() => save.current()}>保存</button>
      </div>
      {error ? <p className="error small">{error}</p> : null}
      <EditorContent editor={editor} className="j-diary-body" aria-label={`${day} 的日记`} />
    </div>
  );
}
