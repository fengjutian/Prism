// shadcn/ui Base Nova button, adapted to the website's existing CSS.
import type {ComponentProps} from "react";
import {Button as ButtonPrimitive} from "@base-ui/react/button";

export function Button({type="button",...props}:ComponentProps<"button">) {
  return <ButtonPrimitive data-slot="button" type={type} {...props}/>;
}
