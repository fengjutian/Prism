import { Menu, X } from 'lucide-react';
import { Button } from './ui/button';
import { useState } from 'react';

interface Props {
  home?: boolean;
  current?: 'security' | 'architecture' | 'docs';
  lang?: 'zh' | 'en';
  altHref?: string;
}

export function MobileMenu({ current, home = false, lang = 'zh', altHref }: Props) {
  const [open, setOpen] = useState(false);
  const en = lang === 'en';
  const prefix = en ? '/en' : '';
  const link = (hash: string) => (home ? hash : `${prefix}/${hash}`);
  const labels = en
    ? { capabilities: 'Capabilities', architecture: 'Architecture', security: 'Security', docs: 'Docs', start: 'Get started' }
    : { capabilities: '能力', architecture: '架构', security: '安全', docs: '文档', start: '开始使用' };

  return <div className="mobile-menu">
    <Button className="menu-toggle" type="button" aria-label={en ? 'Open navigation' : '打开导航'} aria-expanded={open} onClick={() => setOpen(!open)}>{open ? <X /> : <Menu />}</Button>
    {open && <div className="mobile-links">
      <a href={link('#capabilities')} onClick={() => setOpen(false)}>{labels.capabilities}</a>
      <a aria-current={current === 'architecture' ? 'location' : undefined} href={`${prefix}/docs/architecture`} onClick={() => setOpen(false)}>{labels.architecture}</a>
      <a aria-current={current === 'security' ? 'location' : undefined} href={`${prefix}/docs/security`} onClick={() => setOpen(false)}>{labels.security}</a>
      <a aria-current={current === 'docs' ? 'location' : undefined} href={`${prefix}/docs`} onClick={() => setOpen(false)}>{labels.docs}</a>
      <a href={link('#start')} onClick={() => setOpen(false)}>{labels.start}</a>
      <a href="https://github.com/fengjutian/Prism">GitHub</a>
      <a href={altHref ?? (en ? '/' : '/en')}>{en ? '中文' : 'English'}</a>
    </div>}
  </div>;
}
