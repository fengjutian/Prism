import { Menu, X } from 'lucide-react';
import { useState } from 'react';

export function MobileMenu() {
  const [open, setOpen] = useState(false);
  return <div className="mobile-menu">
    <button className="menu-toggle" type="button" aria-label="打开导航" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? <X /> : <Menu />}</button>
    {open && <div className="mobile-links">
      <a href="#capabilities" onClick={() => setOpen(false)}>能力</a>
      <a href="#architecture" onClick={() => setOpen(false)}>架构</a>
      <a href="#security" onClick={() => setOpen(false)}>安全</a>
      <a href="#start" onClick={() => setOpen(false)}>开始使用</a>
      <a href="https://github.com/fengjutian/open-agent-os">GitHub</a>
    </div>}
  </div>;
}
