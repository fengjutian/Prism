import {FolderOpen, UploadCloud} from "lucide-react";
import {useRef, type InputHTMLAttributes, type ReactNode} from "react";
import {Button} from "./button";
import {Input} from "./input";

export type FilePickerProps = Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "onChange"> & {
  children?: ReactNode;
  directory?: boolean;
  onFiles: (files: File[]) => void;
};
export function FilePicker({children = "Choose files", directory, onFiles, ...props}: FilePickerProps) {
  const ref = useRef<HTMLInputElement>(null);
  return (
    <>
      <input
        {...props}
        ref={ref}
        hidden
        type="file"
        {...(directory ? {webkitdirectory: ""} : {})}
        onChange={(event) => onFiles(Array.from(event.target.files ?? []))}
      />
      <Button
        disabled={props.disabled}
        icon={directory ? <FolderOpen size={15} /> : <UploadCloud size={15} />}
        onClick={() => ref.current?.click()}
      >
        {children}
      </Button>
    </>
  );
}
export function DirectoryPicker(props: Omit<FilePickerProps, "directory">) {
  return <FilePicker {...props} directory />;
}
export function PathInput({
  onBrowse,
  ...props
}: React.ComponentProps<typeof Input> & {onBrowse?: () => void}) {
  return (
    <Input
      {...props}
      suffix={
        onBrowse ? (
          <button type="button" className="ui-input-action" onClick={onBrowse} aria-label="Browse">
            <FolderOpen size={14} />
          </button>
        ) : (
          props.suffix
        )
      }
    />
  );
}
