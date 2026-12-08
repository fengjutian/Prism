import { Moon, Sun } from 'lucide-react';
import { useEffect, useState } from 'react';

interface Props {
  lang?: 'zh' | 'en';
}

type Theme = 'dark' | 'light';

export function ThemeToggle({ lang = 'zh' }: Props) {
  const [theme, setTheme] = useState<Theme>('dark');
  const en = lang === 'en';

  useEffect(() => {
    setTheme(document.documentElement.dataset.theme === 'light' ? 'light' : 'dark');
  }, []);

  function toggle() {
    const next: Theme = theme === 'light' ? 'dark' : 'light';
    setTheme(next);
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem('prism-theme', next);
    } catch {
      // localStorage 不可用时只切换本次会话
    }
    document
      .querySelector('meta[name="theme-color"]')
      ?.setAttribute('content', next === 'light' ? '#f3f8f5' : '#07120f');
  }

  const label = theme === 'light'
    ? en ? 'Switch to dark theme' : '切换到深色主题'
    : en ? 'Switch to light theme' : '切换到浅色主题';

  return (
    <button
      type="button"
      className="theme-toggle"
      onClick={toggle}
      aria-label={label}
      title={label}
      aria-pressed={theme === 'light'}
    >
      {theme === 'light' ? <Moon size={17} /> : <Sun size={17} />}
    </button>
  );
}
