const fs=require("fs"),path=require("path");
const root=path.resolve("src");
const files=[];
(function walk(d){for(const e of fs.readdirSync(d,{withFileTypes:true})){const p=path.join(d,e.name);if(e.isDirectory())walk(p);else if(/\.(ts|tsx)$/.test(e.name)&&!/\.test\./.test(e.name))files.push(p);}})(root);
const ids=new Map(files.map(f=>[f,f]));
const graph=new Map();
function resolve(from,spec){
  if(!spec.startsWith("."))return null;
  const base=path.resolve(path.dirname(from),spec);
  for(const ext of ["",".ts",".tsx",".d.ts","/index.ts","/index.tsx"]){const c=base+ext;if(ids.has(c))return c;}
  return null;
}
for(const f of files){
  const src=fs.readFileSync(f,"utf8");
  const deps=[];
  const re=/(?:from\s*|import\s*\()\s*["']([^"']+)["']/g;let m;
  while((m=re.exec(src))){const r=resolve(f,m[1]);if(r)deps.push(r);}
  graph.set(f,[...new Set(deps)]);
}
// Tarjan
let idx=0;const st=[],low=new Map(),num=new Map(),on=new Set(),sccs=[];
function strong(v){num.set(v,idx);low.set(v,idx);idx++;st.push(v);on.add(v);
 for(const w of graph.get(v)||[]){if(!num.has(w)){strong(w);low.set(v,Math.min(low.get(v),low.get(w)));}else if(on.has(w))low.set(v,Math.min(low.get(v),num.get(w)));}
 if(low.get(v)===num.get(v)){const c=[];let w;do{w=st.pop();on.delete(w);c.push(w);}while(w!==v);if(c.length>1)sccs.push(c);}}
for(const f of files)if(!num.has(f))strong(f);
const rel=p=>path.relative(root,p).replace(/\\/g,"/");
for(const c of sccs.sort((a,b)=>b.length-a.length).slice(0,12)){
  console.log("CYCLE size="+c.length+" :: "+c.map(rel).join(" | "));
}
console.log("total files",files.length,"cycles",sccs.length);
