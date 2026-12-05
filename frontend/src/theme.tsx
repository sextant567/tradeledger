// 全站的弹层、下拉、多选、日期、对话框这些现成控件都是 Mantine。颜色、字体都接 styles.css 的变量，换深浅色它跟着换。
// 样式按组件引入，不引 Mantine 的全局样式（global.css 会改 body，账本别的页面不想跟着变）。

import { type ReactNode, useEffect, useState } from "react";
import { Combobox, createTheme, type CSSVariablesResolver, MantineProvider } from "@mantine/core";
import "@mantine/core/styles/default-css-variables.css";
import "@mantine/core/styles/UnstyledButton.css";
import "@mantine/core/styles/Button.css";
import "@mantine/core/styles/ActionIcon.css";
import "@mantine/core/styles/CloseButton.css";
import "@mantine/core/styles/Input.css";
import "@mantine/core/styles/NumberInput.css";
import "@mantine/core/styles/Popover.css";
import "@mantine/core/styles/Combobox.css";
import "@mantine/core/styles/ScrollArea.css";
import "@mantine/core/styles/Pill.css";
import "@mantine/core/styles/PillsInput.css";
import "@mantine/core/styles/Chip.css";
import "@mantine/core/styles/Group.css";
import "@mantine/core/styles/Stack.css";
import "@mantine/core/styles/Overlay.css";
import "@mantine/core/styles/ModalBase.css";
import "@mantine/core/styles/Drawer.css";
import "@mantine/core/styles/Rating.css";
import "@mantine/core/styles/InlineInput.css";
import "@mantine/core/styles/Checkbox.css";
import "@mantine/core/styles/CheckboxIndicator.css";
import "@mantine/core/styles/Modal.css";
import "@mantine/core/styles/Tooltip.css";
import "@mantine/dates/styles.css";
import "dayjs/locale/zh-cn";
import "./mantine.css";

const theme = createTheme({
  fontFamily: "var(--font-ui)",
  primaryColor: "brand",
  // Mantine 要十档：只用得上中间几档，真正的主色在下面 resolver 里接到 --accent
  colors: { brand: ["#eef3fb", "#d9e3f5", "#b3c7eb", "#8aa8df", "#668dd4", "#4a76c8", "#1f4fa8", "#1a438f", "#163877", "#122d5f"] },
  defaultRadius: "sm",
  components: {
    // 下拉（Select、Autocomplete、Combobox）不锁成框的宽度：至少和框一样宽，选项长就往右撑开、不折行，贴着框的左边；
    // 撑到屏幕边就往里挪，再宽才折行
    Combobox: Combobox.extend({
      defaultProps: {
        width: "max-content",
        position: "bottom-start",
        middlewares: { size: { padding: 8, apply: ({ rects, availableWidth, elements }) => {
          Object.assign(elements.floating.style, { minWidth: `${Math.min(rects.reference.width, availableWidth)}px`, maxWidth: `${availableWidth}px` });
        } } },
      },
    }),
  },
});

const shared = {
  "--mantine-color-body": "var(--surface)",
  "--mantine-color-text": "var(--text)",
  "--mantine-color-dimmed": "var(--text-3)",
  "--mantine-color-placeholder": "var(--text-3)",
  "--mantine-color-default": "var(--field)",
  "--mantine-color-default-hover": "var(--surface-2)",
  "--mantine-color-default-color": "var(--text)",
  "--mantine-color-default-border": "var(--line-strong)",
  "--mantine-primary-color-filled": "var(--accent)",
  "--mantine-primary-color-filled-hover": "var(--accent-hover)",
  "--mantine-primary-color-light": "var(--accent-soft)",
  "--mantine-primary-color-light-hover": "var(--accent-soft)",
  "--mantine-primary-color-light-color": "var(--accent)",
  "--mantine-primary-color-contrast": "var(--accent-ink)",
};
const variables: CSSVariablesResolver = () => ({ variables: {}, light: shared, dark: shared });

/** 现在是不是深色：<html data-theme> 由 App 的开关改 */
export function useDark(): boolean {
  const read = () => document.documentElement.dataset.theme === "dark";
  const [dark, setDark] = useState(read);
  useEffect(() => {
    const watch = new MutationObserver(() => setDark(read()));
    watch.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => watch.disconnect();
  }, []);
  return dark;
}

export function AppTheme({ children }: { children: ReactNode }) {
  const dark = useDark();
  return <MantineProvider theme={theme} cssVariablesResolver={variables} forceColorScheme={dark ? "dark" : "light"} withGlobalClasses={false}>{children}</MantineProvider>;
}
