import {Collapsible as BaseCollapsible} from "@base-ui/react/collapsible";
import {ChevronRight} from "lucide-react";

export function Collapsible(props: BaseCollapsible.Root.Props) {
  return <BaseCollapsible.Root data-slot="collapsible" {...props} />;
}

export function CollapsibleTrigger({children, ...props}: BaseCollapsible.Trigger.Props) {
  return (
    <BaseCollapsible.Trigger data-slot="collapsible-trigger" {...props}>
      <ChevronRight size={14} aria-hidden="true" />
      {children}
    </BaseCollapsible.Trigger>
  );
}

export function CollapsibleContent(props: BaseCollapsible.Panel.Props) {
  return <BaseCollapsible.Panel data-slot="collapsible-content" {...props} />;
}
