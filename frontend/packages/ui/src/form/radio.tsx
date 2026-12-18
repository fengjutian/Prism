import {Radio as BaseRadio} from "@base-ui/react/radio";
import {RadioGroup as BaseRadioGroup} from "@base-ui/react/radio-group";
import type {ComponentProps} from "react";

export function RadioGroup(props: BaseRadioGroup.Props) {
  return (
    <BaseRadioGroup {...props} className={`ui-radio-group shadcn-radio-group ${props.className ?? ""}`} />
  );
}
export function RadioGroupItem(props: BaseRadio.Root.Props) {
  return (
    <BaseRadio.Root {...props} className={`ui-radio-item shadcn-radio-item ${props.className ?? ""}`}>
      <BaseRadio.Indicator className="ui-radio-indicator shadcn-radio-indicator" />
    </BaseRadio.Root>
  );
}
export function Textarea({className, ...props}: ComponentProps<"textarea">) {
  return <textarea {...props} className={`ui-textarea ${className ?? ""}`} />;
}
