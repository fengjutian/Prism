import {File, Image as ImageIcon, Pause, Play, RotateCcw, Trash2} from "lucide-react";
import {useEffect, useMemo, useRef, useState, type ReactNode} from "react";
import {Button} from "./button";
import {Upload, type UploadProps} from "./upload";

export type UploadTask = {
  id: string;
  file: File;
  progress: number;
  status: "queued" | "uploading" | "paused" | "success" | "error";
  error?: unknown;
  preview?: string;
};
export type UploadRequest = (
  file: File,
  context: {signal: AbortSignal; onProgress: (progress: number) => void; chunkSize: number},
) => Promise<void>;
export function createChunkedUploadRequest(
  uploadChunk: (
    chunk: Blob,
    context: {file: File; index: number; total: number; signal: AbortSignal},
  ) => Promise<void>,
): UploadRequest {
  return async (file, {signal, onProgress, chunkSize}) => {
    const total = Math.max(1, Math.ceil(file.size / chunkSize));
    for (let index = 0; index < total; index += 1) {
      await uploadChunk(file.slice(index * chunkSize, Math.min(file.size, (index + 1) * chunkSize)), {
        file,
        index,
        total,
        signal,
      });
      onProgress(Math.round(((index + 1) / total) * 100));
    }
  };
}
export function UploadQueue({
  request,
  concurrency = 3,
  chunkSize = 5 * 1024 * 1024,
  retries = 2,
  children = "Choose files",
  onChange,
  ...uploadProps
}: UploadProps & {
  request: UploadRequest;
  concurrency?: number;
  chunkSize?: number;
  retries?: number;
  children?: ReactNode;
  onChange?: (tasks: UploadTask[]) => void;
}) {
  const [tasks, setTasks] = useState<UploadTask[]>([]);
  const controllers = useRef(new Map<string, AbortController>());
  const update = (id: string, patch: Partial<UploadTask>) =>
    setTasks((current) => {
      const next = current.map((task) => (task.id === id ? {...task, ...patch} : task));
      onChange?.(next);
      return next;
    });
  const run = async (task: UploadTask, attempt = 0) => {
    const controller = new AbortController();
    controllers.current.set(task.id, controller);
    update(task.id, {status: "uploading", error: undefined});
    try {
      await request(task.file, {
        signal: controller.signal,
        chunkSize,
        onProgress: (progress) => update(task.id, {progress}),
      });
      update(task.id, {status: "success", progress: 100});
    } catch (error) {
      if (controller.signal.aborted) update(task.id, {status: "paused"});
      else if (attempt < retries) await run(task, attempt + 1);
      else update(task.id, {status: "error", error});
    }
  };
  // `run` intentionally stays out: task state is the queue scheduler's clock.
  // biome-ignore lint/correctness/useExhaustiveDependencies: see scheduler comment above
  useEffect(() => {
    const active = tasks.filter((task) => task.status === "uploading").length;
    tasks
      .filter((task) => task.status === "queued")
      .slice(0, Math.max(0, concurrency - active))
      .forEach((task) => void run(task));
  }, [tasks, concurrency]);
  const addFiles = (files: File[]) => {
    const added = files.map((file) => ({
      id: `${file.name}-${file.lastModified}-${crypto.randomUUID()}`,
      file,
      progress: 0,
      status: "queued" as const,
      preview: file.type.startsWith("image/") ? URL.createObjectURL(file) : undefined,
    }));
    const next = [...tasks, ...added];
    setTasks(next);
    onChange?.(next);
  };
  const totalProgress = useMemo(
    () => (tasks.length ? Math.round(tasks.reduce((sum, task) => sum + task.progress, 0) / tasks.length) : 0),
    [tasks],
  );
  return (
    <div className="ui-upload-queue">
      <Upload {...uploadProps} multiple onFiles={addFiles}>
        {children}
      </Upload>
      {tasks.length > 0 && (
        <>
          <div className="ui-upload-summary">
            <span>{tasks.length} files</span>
            <span>{totalProgress}%</span>
          </div>
          <ul>
            {tasks.map((task) => (
              <li key={task.id}>
                {task.preview ? (
                  <img src={task.preview} alt="" />
                ) : task.file.type.startsWith("image/") ? (
                  <ImageIcon size={18} />
                ) : (
                  <File size={18} />
                )}
                <div>
                  <strong>{task.file.name}</strong>
                  <progress max={100} value={task.progress} />
                  <small>{task.status}</small>
                </div>
                {task.status === "uploading" && (
                  <Button
                    type="text"
                    aria-label="Pause"
                    onClick={() => controllers.current.get(task.id)?.abort()}
                  >
                    <Pause size={14} />
                  </Button>
                )}
                {task.status === "paused" && (
                  <Button type="text" aria-label="Resume" onClick={() => void run(task)}>
                    <Play size={14} />
                  </Button>
                )}
                {task.status === "error" && (
                  <Button type="text" aria-label="Retry" onClick={() => void run(task)}>
                    <RotateCcw size={14} />
                  </Button>
                )}
                <Button
                  type="text"
                  aria-label="Remove"
                  onClick={() => {
                    controllers.current.get(task.id)?.abort();
                    if (task.preview) URL.revokeObjectURL(task.preview);
                    setTasks((current) => current.filter((item) => item.id !== task.id));
                  }}
                >
                  <Trash2 size={14} />
                </Button>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
