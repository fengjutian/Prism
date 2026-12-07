import { Menu, X } from 'lucide-react';
import { Button } from './ui/button';
import { useState } from 'react';

interface Props {
  home?: boolean;
}

export function MobileMenu({ home = false }: Props) {
  const [open, setOpen] = useState(false);
  const link = (hash: string) => (home ? hash : `/${hash}`);
  return <div className="mobile-menu">
    <Button className="menu-toggle" type="button" aria-label="打开导航" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? <X /> : <Menu />}</Button>
    {open && <div className="mobile-links">
      <a href={link('#capabilities')} onClick={() => setOpen(false)}>能力</a>
      <a href={link('#architecture')} onClick={() => setOpen(false)}>架构</a>
      <a href={link('#security')} onClick={() => setOpen(false)}>安全</a>
      <a href="/docs" onClick={() => setOpen(false)}>文档</a>
      <a href={link('#start')} onClick={() => setOpen(false)}>开始使用</a>
      <a href="https://github.com/fengjutian/open-agent-os">GitHub</a>
    </div>}
  </div>;
}
