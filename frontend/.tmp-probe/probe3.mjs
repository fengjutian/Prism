import {Avatar, Style} from "@dicebear/core";
import initials from "@dicebear/styles/initials.json" with {type: "json"};
import voxelBot from "@dicebear/styles/voxel-bot.json" with {type: "json"};

const cn = "关山月";
const i = new Avatar(new Style(initials), {seed: cn, size: 64}).toString();
console.log("=== initials zh seed ===");
console.log(i.replace(/<!--[\s\S]*?-->/g, "").replace(/<metadata[\s\S]*?<\/metadata>/, ""));
console.log("=== voxel-bot zh seed (text nodes) ===");
const v = new Avatar(new Style(voxelBot), {seed: cn, size: 64}).toString();
console.log("has <text>:", v.includes("<text"));
const textNodes = v.match(/<text[^>]*>([^<]*)<\/text>/g);
console.log("text nodes:", textNodes);
