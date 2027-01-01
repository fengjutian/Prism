import {type MapDoc, markdown, xmind} from "./model";

export async function exportMap(doc: MapDoc, format: string, svg: SVGSVGElement) {
  let blob: Blob;
  if (format === "xmind") blob = new Blob([new Uint8Array(xmind(doc))]);
  else if (format === "md") blob = new Blob([markdown(doc.root)], {type: "text/markdown"});
  else if (format === "mindmap.json")
    blob = new Blob([JSON.stringify(doc, null, 2)], {type: "application/json"});
  else {
    blob = new Blob([new XMLSerializer().serializeToString(svg)], {type: "image/svg+xml;charset=utf-8"});
    if (format === "png") {
      const url = URL.createObjectURL(blob);
      try {
        const image = new Image();
        image.src = url;
        await image.decode();
        const canvas = document.createElement("canvas");
        const scale = Math.min(
          2,
          12000 / Math.max(image.width, image.height),
          Math.sqrt(16000000 / (image.width * image.height)),
        );
        canvas.width = Math.ceil(image.width * scale);
        canvas.height = Math.ceil(image.height * scale);
        const ctx = canvas.getContext("2d");
        if (!ctx) throw Error();
        ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
        blob = await new Promise<Blob>((resolve, reject) =>
          canvas.toBlob((b) => (b ? resolve(b) : reject())),
        );
      } finally {
        URL.revokeObjectURL(url);
      }
    }
  }
  const a = document.createElement("a");
  a.download = `${doc.root.text.replace(/[\\/:*?"<>|]/g, "_")}.${format}`;
  a.href = URL.createObjectURL(blob);
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}
