import {Menu as BaseMenu} from "@base-ui/react/menu";
import type {ReactNode} from "react";

export function Dropdown({
  children,
  menu,
}: {
  children: ReactNode;
  menu: {items: {key: string; label: ReactNode}[]; onClick?: ({key}: {key: string}) => void};
}) {
  return (
    <BaseMenu.Root>
      <BaseMenu.Trigger render={<span className="ui-dropdown-anchor" />}>{children}</BaseMenu.Trigger>
      <BaseMenu.Portal>
        <BaseMenu.Positioner sideOffset={6}>
          <BaseMenu.Popup className="ui-dropdown">
            {menu.items.map((item) => (
              <BaseMenu.Item
                key={item.key}
                className="ui-dropdown-item"
                onClick={() => menu.onClick?.({key: item.key})}
              >
                {item.label}
              </BaseMenu.Item>
            ))}
          </BaseMenu.Popup>
        </BaseMenu.Positioner>
      </BaseMenu.Portal>
    </BaseMenu.Root>
  );
}
