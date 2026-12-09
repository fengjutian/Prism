/** 从 kit.tsx 拆出的分组模块：对外仍由 `@ui/kit` 统一导出。 */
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
import {cx} from "../internal/cx";

function useBreakpoint() {
  const query = (width: number) =>
    typeof window !== "undefined" && window.matchMedia(`(min-width:${width}px)`).matches;
  const [screens, setScreens] = useState(() => ({
    xs: true,
    sm: query(576),
    md: query(768),
    lg: query(992),
    xl: query(1200),
  }));
  useEffect(() => {
    const mqls = [576, 768, 992, 1200].map((width) => window.matchMedia(`(min-width:${width}px)`));
    const update = () =>
      setScreens({
        xs: true,
        sm: mqls[0].matches,
        md: mqls[1].matches,
        lg: mqls[2].matches,
        xl: mqls[3].matches,
      });
    mqls.forEach((mql) => {
      mql.addEventListener("change", update);
    });
    return () => {
      mqls.forEach((mql) => {
        mql.removeEventListener("change", update);
      });
    };
  }, []);
  return screens;
}
export const Grid = {useBreakpoint};
