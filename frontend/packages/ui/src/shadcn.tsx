// shadcn/ui Base Nova registry components, adapted to the workspace CSS tokens.
import type {ComponentProps} from "react";
import {Button as ButtonPrimitive} from "@base-ui/react/button";
import {Input as InputPrimitive} from "@base-ui/react/input";
import {Collapsible as CollapsiblePrimitive} from "@base-ui/react/collapsible";
import {Checkbox as CheckboxPrimitive} from "@base-ui/react/checkbox";
import {Radio as RadioPrimitive} from "@base-ui/react/radio";
import {RadioGroup as RadioGroupPrimitive} from "@base-ui/react/radio-group";
import {Select as SelectPrimitive} from "@base-ui/react/select";
import {Check, ChevronDown, ChevronRight} from "lucide-react";
import "./shadcn.css";

export function Button({className = "", type = "button", ...props}: ComponentProps<"button">) {
  return (
    <ButtonPrimitive data-slot="button" className={`shadcn-button ${className}`} type={type} {...props} />
  );
}

export function Input({className = "", ...props}: ComponentProps<"input">) {
  return <InputPrimitive data-slot="input" className={`shadcn-input ${className}`} {...props} />;
}

export function Textarea({className = "", ...props}: ComponentProps<"textarea">) {
  return <textarea data-slot="textarea" className={`shadcn-textarea ${className}`} {...props} />;
}

export function Collapsible(props: CollapsiblePrimitive.Root.Props) {
  return <CollapsiblePrimitive.Root data-slot="collapsible" {...props} />;
}

export function CollapsibleTrigger({children, ...props}: CollapsiblePrimitive.Trigger.Props) {
  return (
    <CollapsiblePrimitive.Trigger data-slot="collapsible-trigger" {...props}>
      <ChevronRight size={14} aria-hidden="true" />
      {children}
    </CollapsiblePrimitive.Trigger>
  );
}

export function CollapsibleContent(props: CollapsiblePrimitive.Panel.Props) {
  return <CollapsiblePrimitive.Panel data-slot="collapsible-content" {...props} />;
}

export function Checkbox(props: CheckboxPrimitive.Root.Props) {
  return (
    <CheckboxPrimitive.Root data-slot="checkbox" {...props}>
      <CheckboxPrimitive.Indicator>
        <Check size={12} aria-hidden="true" />
      </CheckboxPrimitive.Indicator>
    </CheckboxPrimitive.Root>
  );
}

export function RadioGroup(props: RadioGroupPrimitive.Props) {
  return <RadioGroupPrimitive data-slot="radio-group" {...props} />;
}

export function RadioGroupItem(props: RadioPrimitive.Root.Props) {
  return (
    <RadioPrimitive.Root data-slot="radio-group-item" {...props}>
      <RadioPrimitive.Indicator data-slot="radio-group-indicator" />
    </RadioPrimitive.Root>
  );
}

type SelectOption = {value: string; label: string; lang?: string};

export function Select({
  label,
  value,
  items,
  onValueChange,
}: {
  label: string;
  value: string;
  items: SelectOption[];
  onValueChange: (value: string) => void;
}) {
  return (
    <SelectPrimitive.Root
      items={items}
      value={value}
      onValueChange={(next) => {
        if (next !== null) onValueChange(next);
      }}
    >
      <SelectPrimitive.Trigger data-slot="select-trigger" aria-label={label}>
        <SelectPrimitive.Value />
        <SelectPrimitive.Icon>
          <ChevronDown size={14} aria-hidden="true" />
        </SelectPrimitive.Icon>
      </SelectPrimitive.Trigger>
      <SelectPrimitive.Portal>
        <SelectPrimitive.Positioner data-slot="select-positioner" sideOffset={4} alignItemWithTrigger={false}>
          <SelectPrimitive.Popup data-slot="select-content">
            <SelectPrimitive.List>
              {items.map((item) => (
                <SelectPrimitive.Item data-slot="select-item" key={item.value} value={item.value}>
                  <SelectPrimitive.ItemText lang={item.lang}>{item.label}</SelectPrimitive.ItemText>
                  <SelectPrimitive.ItemIndicator>
                    <Check size={14} aria-hidden="true" />
                  </SelectPrimitive.ItemIndicator>
                </SelectPrimitive.Item>
              ))}
            </SelectPrimitive.List>
          </SelectPrimitive.Popup>
        </SelectPrimitive.Positioner>
      </SelectPrimitive.Portal>
    </SelectPrimitive.Root>
  );
}
