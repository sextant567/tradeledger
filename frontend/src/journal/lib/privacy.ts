import { useSyncExternalStore } from "react";

// 隐私模式：金额一律显示成 •••，能换成百分比的地方换成百分比（截图、给别人看屏幕时用）。开关在交易日志页标题旁边，
// 记在这台电脑的浏览器里（本地存储），刷新、换页签都保持。金额的格式化函数（bits.tsx）直接问 isPrivate()，
// 所以开关一变，用到金额的页面要整个重画一次（交易日志页按开关换 key）

const KEY = "tradeledger.journal.privacy";
export const MASK = "•••";

function read(): boolean {
  try {
    return localStorage.getItem(KEY) === "1";
  } catch {
    return false;  // 无痕模式等情况下读不到，按关着
  }
}

let current = read();
const listeners = new Set<() => void>();

export const isPrivate = () => current;

export function setPrivate(next: boolean) {
  current = next;
  try {
    localStorage.setItem(KEY, next ? "1" : "0");
  } catch {
    /* 存不了也照常切换，下次打开恢复关着 */
  }
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function usePrivacy(): [boolean, (next: boolean) => void] {
  return [useSyncExternalStore(subscribe, isPrivate), setPrivate];
}
