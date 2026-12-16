import type {ReactNode} from "react";

/** 控件尺寸档，见 docs/ui-tokens.md 第 3 节。 */
export type Size = "small" | "middle" | "large";

/** Select / AutoComplete / Slider 等控件共用的选项结构。 */
export type Option = {value: string | number; label: ReactNode; disabled?: boolean; lang?: string};
