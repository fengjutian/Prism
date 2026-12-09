/** 从 kit.tsx 拆出的表单分组：对外仍由 `@ui/kit` 统一导出。 */
import {
  Children,
  cloneElement,
  isValidElement,
  useCallback,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type {CSSProperties, ChangeEvent, ComponentProps, ReactElement, ReactNode} from "react";
import {Dialog as BaseDialog} from "@base-ui/react/dialog";
import {Combobox} from "@base-ui/react/combobox";
import {Check, ChevronDown, Eye, EyeOff, Info, LoaderCircle, Search, TriangleAlert, X} from "lucide-react";
import {cx} from "../internal/cx";
import {Floating} from "../internal/Floating";
import type {Option, Size} from "../internal/types";

export function Slider({
  min = 0,
  max = 100,
  step = 1,
  value,
  defaultValue,
  onChange,
  onAfterChange,
  disabled,
  className,
  tooltip,
}: {
  min?: number;
  max?: number;
  step?: number;
  value?: number;
  defaultValue?: number;
  onChange?: (value: number) => void;
  onAfterChange?: (value: number) => void;
  disabled?: boolean;
  className?: string;
  tooltip?: {formatter?: (value: number) => string};
}) {
  const [inner, setInner] = useState(defaultValue ?? min);
  const current = value ?? inner;
  const input = (
    <input
      type="range"
      className={cx("ui-slider", className)}
      min={min}
      max={max}
      step={step}
      value={current}
      disabled={disabled}
      onChange={(event) => {
        const next = Number(event.target.value);
        setInner(next);
        onChange?.(next);
      }}
      onMouseUp={() => onAfterChange?.(current)}
      onTouchEnd={() => onAfterChange?.(current)}
    />
  );
  if (!tooltip) return input;
  // 有 tooltip 时才多包一层，不改变无 tooltip 场景的 DOM 结构。
  const percent = max > min ? ((current - min) / (max - min)) * 100 : 0;
  return (
    <span className="ui-slider-wrap">
      {input}
      <span
        className="ui-slider-tooltip"
        style={{left: `${Math.max(0, Math.min(100, percent))}%`}}
        aria-hidden="true"
      >
        {tooltip.formatter ? tooltip.formatter(current) : current}
      </span>
    </span>
  );
}
