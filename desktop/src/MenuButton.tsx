import { useState, type ButtonHTMLAttributes } from "react";
import { ContextMenu, type ContextMenuItem } from "./ContextMenu";
import type { MenuPoint } from "./contextMenuModel";

/** A button with a menu below it. The menu floats over the window, so a short panel cannot cut it. */
export function MenuButton({ label, items, children, ...button }: ButtonHTMLAttributes<HTMLButtonElement> & { label: string; items: ContextMenuItem[] }) {
  const [menu, setMenu] = useState<{ button: HTMLButtonElement; anchor: MenuPoint }>();
  return <>
    <button type="button" aria-haspopup="menu" aria-expanded={Boolean(menu)} {...button} onClick={event => {
      const { left, bottom } = event.currentTarget.getBoundingClientRect();
      setMenu(menu ? undefined : { button: event.currentTarget, anchor: { x: left, y: bottom } });
    }}>{children}</button>
    {menu && <ContextMenu ownerDocument={menu.button.ownerDocument} anchor={menu.anchor} returnFocus={menu.button} opener={menu.button} label={label} items={items} onClose={() => setMenu(undefined)} />}
  </>;
}
