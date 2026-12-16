import {X, ZoomIn} from "lucide-react";
import {useState, type ImgHTMLAttributes} from "react";
import {Button} from "../form/button";
import {cx} from "../internal/cx";

export function ImagePreview({
  preview = true,
  className,
  alt = "",
  ...props
}: ImgHTMLAttributes<HTMLImageElement> & {preview?: boolean}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <span className={cx("ui-image", className)}>
        <img {...props} alt={alt} />
        {preview && (
          <Button
            type="text"
            className="ui-image-preview-button"
            aria-label="Preview image"
            onClick={() => setOpen(true)}
          >
            <ZoomIn size={16} />
          </Button>
        )}
      </span>
      {open && (
        <div className="ui-image-lightbox" role="dialog" aria-modal="true" aria-label="Image preview">
          <Button type="text" aria-label="Close preview" onClick={() => setOpen(false)}>
            <X size={18} />
          </Button>
          <img {...props} alt={alt} />
        </div>
      )}
    </>
  );
}
