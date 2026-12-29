// Refresh the offline set from the workspace dependency. Only primitive geometry is retained.
import {readdir,writeFile,copyFile} from "node:fs/promises";
const src=new URL("../frontend/node_modules/lucide-react/",import.meta.url);
const out=new URL("../backend/app/services/tooling/office/deck/",import.meta.url);
const icons={};
for(const file of (await readdir(new URL("dist/esm/icons/",src))).sort()){
 if(!/^[a-z0-9-]+\.mjs$/.test(file)||file==="index.mjs")continue;
 const {__iconData:icon}=await import(new URL("dist/esm/icons/"+file,src));
 if(!icon||icon.size!==24)continue;
 const tags=[];
 for(const [tag,props] of icon.node){
 if(!["path","line","circle","rect","ellipse","polyline","polygon"].includes(tag))break;
 const attrs=Object.entries(props).filter(([k])=>/^(d|r|cx|cy|x|y|height|width|rx|ry|points|x1|x2|y1|y2)$/.test(k));
 if(!attrs.every(([,v])=>/^[a-zA-Z0-9., +-]+$/.test(String(v))))break;
 tags.push("<"+tag+" "+attrs.map(([k,v])=>k+'="'+v+'"').join(" ")+"/>");
 }
 if(tags.length&&tags.length===icon.node.length)icons[icon.name]=tags.join("");
}
if(Object.keys(icons).length<500)throw Error("Missing Lucide icon set");
await writeFile(new URL("lucide_icons.json",out),JSON.stringify(icons,null,1)+"\n");
await copyFile(new URL("LICENSE",src),new URL("lucide-LICENSE.txt",out));
console.log(Object.keys(icons).length);
