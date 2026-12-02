import {Avatar, Style} from "@dicebear/core";
import initials from "@dicebear/styles/initials.json" with {type: "json"};
import lineFace from "@dicebear/styles/line-face.json" with {type: "json"};

const evil = '<img src=x onerror=alert(1)>"><script>alert(2)</script>';
const svg = new Avatar(new Style(initials), {seed: evil, size: 64}).toString();
console.log("=== initials with evil seed ===");
console.log(svg.replace(/<!--[\s\S]*?-->/g, ""));
console.log("=== contains raw <script>:", svg.includes("<script"));
console.log("=== contains raw onerror:", svg.includes("onerror"));

const lf = new Avatar(new Style(lineFace), {seed: "agent-1", size: 64}).toString();
console.log("=== line-face evil seed contains script:", lf.includes("<script"), lf.includes("onerror"));
