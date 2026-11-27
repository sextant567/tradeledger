// 图自己管的那部分界面（ECharts 的提示框、time-chart 的读数）用的 DOM 小工具，和老页面 common.js 里的 el、steadyHeight 一样。
// 页面本身别用：页面用 JSX

import { direction, signed } from "./numbers";

type Child = Node | string | number | null | undefined | false | Child[];
type Props = Record<string, string | number | boolean | null | undefined | ((event: Event) => void)>;

/** 文本一律走 textNode，新闻标题这类外部文本不会被当成 HTML */
export function el(tag: string, props?: Props | null, ...children: Child[]): HTMLElement {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props ?? {})) {
    if (value == null || value === false) continue;
    if (key === "class") node.className = String(value);
    else if (key === "style") node.style.cssText = String(value);
    else if (typeof value === "function") node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : String(value));
  }
  for (const child of (children as unknown[]).flat(Infinity) as Child[]) {
    if (child == null || child === false || child === "") continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

/** 带涨跌色的变化值（DOM 版，React 里用 components/report/bits 的 Delta） */
export function deltaNode(x: unknown, digits = 1): HTMLElement {
  return el("span", { class: `num ${direction(x, digits)}` }, signed(x, digits));
}

/**
 * 图例兼读数跟着十字线、方向键换内容，换一下就可能多折一行少折一行，下面的图跟着上下跳。
 * 把每一种内容在同样的宽度下都排一遍，最高的当最小高度；宽度变了重新量，内容的种类变了（打开 RSI 之类）调返回的函数重新量。
 * variants(): 每种内容一个节点数组（空项会跳过）
 */
export function steadyHeight(node: HTMLElement, variants: () => (Node | null)[][]): () => void {
  let width = 0;
  let timer = 0;
  const measure = () => {
    if (!node.clientWidth) return;
    // 图例用等宽数字，数字都换成 0 之后一样的内容宽度也一样，只排一遍（一年的 K 线排下来只剩几十种）
    const unique = new Map<string, Node[]>();
    for (const children of variants()) {
      const nodes = children.filter((n): n is Node => !!n);
      const key = nodes.map((n) => (n as Element).outerHTML ?? n.textContent).join("").replace(/\d/g, "0");
      if (!unique.has(key)) unique.set(key, nodes);
    }
    // 排在 node 旁边、继承一样的样式；高 0 加 overflow:hidden，不撑开页面
    const probe = el("div", { "aria-hidden": "true", style: `position:absolute;visibility:hidden;height:0;overflow:hidden;width:${node.clientWidth}px` },
      [...unique.values()].map((nodes) => {
        const copy = node.cloneNode(false) as HTMLElement;
        copy.removeAttribute("style");
        copy.append(...nodes);
        return copy;
      }));
    node.after(probe);
    node.style.minHeight = `${Math.max(0, ...[...probe.children].map((c) => (c as HTMLElement).offsetHeight))}px`;
    probe.remove();
  };
  // 第一次在下一帧量，和图表第一次绘制同一帧（在尺寸回调里直接改被观察元素的高度会报 ResizeObserver loop）；
  // 之后拖动窗口改宽度时等停下来再量，不然每一帧都要把页面上所有图例重排一遍
  const observer = new ResizeObserver(() => {
    if (!node.isConnected) {
      observer.disconnect();
      return;
    }
    if (!node.clientWidth || node.clientWidth === width) return;
    clearTimeout(timer);
    if (width) timer = window.setTimeout(measure, 150);
    else requestAnimationFrame(measure);
    width = node.clientWidth;
  });
  observer.observe(node);
  return measure;
}
