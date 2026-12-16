import {Accordion as BaseAccordion} from "@base-ui/react/accordion";
import {ChevronDown} from "lucide-react";
import type {ReactNode} from "react";
import {cx} from "../internal/cx";

export function Collapse({
  items = [],
  defaultActiveKey,
  keepMounted = true,
  className,
}: {
  items: {key: string; label: ReactNode; children: ReactNode}[];
  defaultActiveKey?: string | string[];
  keepMounted?: boolean;
  className?: string;
}) {
  const initial =
    defaultActiveKey == null ? [] : Array.isArray(defaultActiveKey) ? defaultActiveKey : [defaultActiveKey];
  return (
    <BaseAccordion.Root
      multiple
      defaultValue={initial}
      keepMounted={keepMounted}
      className={cx("ui-collapse", className)}
    >
      {items.map((item) => (
        <BaseAccordion.Item key={item.key} value={item.key} className="ui-collapse-item">
          <BaseAccordion.Header>
            <BaseAccordion.Trigger className="ui-collapse-header">
              {item.label}
              <ChevronDown size={16} className="ui-collapse-arrow" />
            </BaseAccordion.Trigger>
          </BaseAccordion.Header>
          <BaseAccordion.Panel className="ui-collapse-body">{item.children}</BaseAccordion.Panel>
        </BaseAccordion.Item>
      ))}
    </BaseAccordion.Root>
  );
}
