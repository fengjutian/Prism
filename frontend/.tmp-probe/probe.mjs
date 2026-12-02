import {Avatar, Style} from "@dicebear/core";
import notionists from "@dicebear/styles/notionists.json" with {type: "json"};
import initials from "@dicebear/styles/initials.json" with {type: "json"};

const style = new Style(notionists);
const a = new Avatar(style, {seed: "agent-42", size: 64});
const b = new Avatar(style, {seed: "agent-42", size: 64});
const c = new Avatar(style, {seed: "agent-43", size: 64});

console.log("same seed identical:", a.toString() === b.toString());
console.log("diff seed differs:", a.toString() !== c.toString());
console.log("svg length:", a.toString().length);
console.log("svg head:", a.toString().slice(0, 160));
console.log("datauri head:", a.toDataUri().slice(0, 80));

const init = new Avatar(new Style(initials), {seed: "关山月", size: 64});
console.log("initials svg:", init.toString().slice(0, 200));
