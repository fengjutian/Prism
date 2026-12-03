import { Check, Copy } from 'lucide-react';
import { Button } from './ui/button';
import { useState } from 'react';

export function CopyCommand() {
  const [copied, setCopied] = useState(false);
  const command = 'git clone https://github.com/fengjutian/open-agent-os.git';

  async function copy() {
    await navigator.clipboard.writeText(command);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1800);
  }

  return (
    <div className="command-bar">
      <span className="prompt">$</span>
      <code>{command}</code>
      <Button type="button" onClick={copy} aria-label={copied ? '已复制' : '复制命令'}>
        {copied ? <Check size={18} /> : <Copy size={18} />}
      </Button>
    </div>
  );
}
