import {Avatar, Style} from "@dicebear/core";
import icons from "@dicebear/styles/icons.json" with {type: "json"};
import initials from "@dicebear/styles/initials.json" with {type: "json"};

const seeds = ["admin", "alice", "bob", "关山月", "carol"];
const style = new Style(icons);
const base = new Style(initials);

const cells = seeds.map((seed) => {
  const icon = new Avatar(style, {seed, size: 128, iconVariant: "person"}).toString();
  const ini = new Avatar(base, {seed, size: 128}).toString();
  return `<figure><div class="pair">${icon}${ini}</div><figcaption>${seed}</figcaption></figure>`;
}).join("\n");

const html = `<!doctype html><meta charset="utf-8"><style>
body{font-family:system-ui;background:#f5f7f6;padding:24px;display:flex;gap:24px;flex-wrap:wrap}
figure{margin:0;text-align:center}
.pair{display:flex;gap:8px}
svg{width:128px;height:128px;border-radius:50%}
figcaption{margin-top:8px;font-size:14px;color:#333}
</style>${cells}`;

process.stdout.write(html);
