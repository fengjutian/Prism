import {Avatar, Style} from "@dicebear/core";
import {writeFileSync} from "node:fs";

const styles = {
  "voxel-bot": "@dicebear/styles/voxel-bot.json",
  "pixel-art-neutral": "@dicebear/styles/pixel-art-neutral.json",
  "notionists-neutral": "@dicebear/styles/notionists-neutral.json",
  "lorelei-neutral": "@dicebear/styles/lorelei-neutral.json",
  "micah": "@dicebear/styles/micah.json",
  "bottts-neutral": "@dicebear/styles/bottts-neutral.json",
  "avataaars-neutral": "@dicebear/styles/avataaars-neutral.json",
  "shapes": "@dicebear/styles/shapes.json",
  "marbles": "@dicebear/styles/marbles.json",
  "initials": "@dicebear/styles/initials.json",
};

const seeds = ["alpha", "beta", "gamma"];
const sizes = [29, 38, 64];

const cells = [];
for (const [name, path] of Object.entries(styles)) {
  const mod = await import(path, {with: {type: "json"}});
  const def = mod.default;
  const style = new Style(def);
  for (const size of sizes) {
    for (const seed of seeds) {
      const svg = new Avatar(style, {seed, size}).toString();
      cells.push(`<figure><div class="box">${svg}</div><figcaption>${name} ${size}px ${seed}</figcaption></figure>`);
    }
  }
}

const html = `<!doctype html><meta charset="utf-8"><style>
body{font:13px system-ui;background:#f6f8f7;color:#123;margin:16px}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;max-width:1100px}
figure{margin:0}
.box{display:inline-flex;align-items:center;justify-content:center;background:var(--accent-soft,#e6f0ec);border-radius:9px;overflow:hidden}
.box svg{display:block}
figcaption{color:#667;font-size:11px;margin-top:2px}
</style><div class="grid">${cells.join("")}</div>`;

writeFileSync("C:/Users/Charles.feng/.minimax/tmp-dice-compare.html", html, "utf8");
console.log("written, cells:", cells.length);
