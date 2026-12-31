// Render a sanitized browserPaper snapshot. No scripts, remote resources or server calls.
export async function browserPdf(html:string):Promise<Blob>{
 const [{default:capture},{PDFDocument}]=await Promise.all([import("html2canvas-pro"),import("pdf-lib")]);
 const pdf=await PDFDocument.create();
 const frame=document.createElement("iframe");
 frame.setAttribute("sandbox","allow-same-origin");
 frame.setAttribute("aria-hidden","true");
 frame.style.cssText="position:fixed;left:-32000px;top:0;width:1400px;height:1600px;border:0;pointer-events:none";
 try{
  await new Promise<void>((resolve,reject)=>{
    const timer=setTimeout(()=>reject(new Error()),20000);
    frame.onload=()=>{clearTimeout(timer);resolve()};
    frame.srcdoc=html;
    document.body.append(frame);
  });
  const doc=frame.contentDocument;
  if(!doc)throw new Error();
  await doc.fonts.ready;
  await Promise.all(Array.from(doc.images,img=>img.decode()));
  const sheets=Array.from(doc.querySelectorAll<HTMLElement>(".docx-wrapper > section.docx"));
  if(!sheets.length)throw new Error();
  for(const sheet of sheets){
    const bounds=sheet.getBoundingClientRect();
    const width=Math.ceil(bounds.width);
    const height=Math.ceil(parseFloat(doc.defaultView?.getComputedStyle(sheet).minHeight??"")||width*297/210);
    if(!width||!height||Math.max(width,height)>5000)throw new Error();
    const scale=Math.min(2,Math.sqrt(6500000/(width*height)));
    const style=frame.contentWindow?.getComputedStyle(sheet);
    const top=parseFloat(style?.paddingTop||"0");
    const bottom=parseFloat(style?.paddingBottom||"0");
    const end=Math.ceil(Math.max(bounds.height,sheet.scrollHeight));
    const breaks:number[]=[];
    if(end>height+1){
      for(const el of Array.from(sheet.querySelectorAll("article p, article tr"))){
        const box=el.getBoundingClientRect();
        breaks.push(Math.floor(box.top-bounds.top));
      }
    }
    let offset=0;
    while(offset<end-1){
      const inset=offset?top:0;
      const limit=height-inset;
      let cut=end<=offset+limit+1?end:Math.floor(offset+limit-bottom);
      if(cut<end){
        const safe=breaks.filter(y=>y<=cut&&y>offset+limit*0.45);
        if(safe.length)cut=safe[safe.length-1];
      }
      if(cut<=offset||pdf.getPageCount()>=500)throw new Error();
      const h=Math.min(cut-offset,limit);
      const canvas=await capture(sheet,{scale,x:0,y:offset,width,height:h,backgroundColor:"#fff",logging:false,allowTaint:false,useCORS:false});
      const jpg=await new Promise<Blob>((resolve,reject)=>canvas.toBlob(blob=>blob?resolve(blob):reject(new Error()),"image/jpeg",0.95));
      canvas.width=canvas.height=0;
      const image=await pdf.embedJpg(await jpg.arrayBuffer());
      const page=pdf.addPage([width*.75,height*.75]);
      page.drawImage(image,{x:0,y:(height-h-inset)*.75,width:width*.75,height:h*.75});
      offset=cut;
    }
  }
  if(!pdf.getPageCount())throw new Error();
  return new Blob([new Uint8Array(await pdf.save())],{type:"application/pdf"});
 }finally{frame.remove()}
}
