import {Button, Tooltip} from "@prism/ui";
import {Mic, Square} from "lucide-react";
import {useEffect, useRef, useState} from "react";
import {api} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";

interface Props {
  disabled: boolean;
  onText: (text: string) => void;
  onError: (message: string) => void;
}

/** 浏览器录音 -> 服务端 STT；未配置 STT 或浏览器不支持时隐藏。 */
export function VoiceInput({disabled, onText, onError}: Props) {
  const {t} = usePreferences();
  const [enabled, setEnabled] = useState(false);
  const [streamingEnabled, setStreamingEnabled] = useState(false);
  const [recording, setRecording] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [partialText, setPartialText] = useState("");
  const recorder = useRef<MediaRecorder | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const chunks = useRef<Blob[]>([]);
  const socket = useRef<WebSocket | null>(null);
  const finalized = useRef(true);

  useEffect(() => {
    let stale = false;
    api
      .voiceStatus()
      .then((status) => {
        if (stale) return;
        setEnabled(status.stt_configured);
        setStreamingEnabled(Boolean(status.streaming_enabled));
      })
      .catch(() => undefined);
    return () => {
      stale = true;
    };
  }, []);

  useEffect(() => {
    return () => {
      finalized.current = true;
      socket.current?.close();
      socket.current = null;
      recorder.current?.stop();
      stream.current?.getTracks().forEach((track) => track.stop());
    };
  }, []);

  if (!enabled || typeof MediaRecorder === "undefined") return null;

  function stopMedia() {
    stream.current?.getTracks().forEach((track) => track.stop());
    stream.current = null;
  }

  function startUpload(media: MediaStream) {
    chunks.current = [];
    const next = new MediaRecorder(media);
    next.ondataavailable = (event) => {
      if (event.data.size > 0) chunks.current.push(event.data);
    };
    next.onstop = () => {
      stopMedia();
      recorder.current = null;
      setRecording(false);
      const blob = new Blob(chunks.current, {type: next.mimeType || "audio/webm"});
      if (!blob.size) return;
      setTranscribing(true);
      const file = new File([blob], "voice.webm", {type: blob.type || "audio/webm"});
      api
        .transcribeVoice(file)
        .then((result) => {
          if (result.text) onText(result.text);
        })
        .catch((error: unknown) => {
          onError(error instanceof Error ? error.message : String(error));
        })
        .finally(() => setTranscribing(false));
    };
    next.start();
    recorder.current = next;
    setRecording(true);
  }

  async function openStream(): Promise<WebSocket> {
    const next = new WebSocket(api.voiceStreamUrl());
    await new Promise<void>((resolve, reject) => {
      const timer = window.setTimeout(() => reject(new Error("语音流连接超时")), 3000);
      next.onopen = () => {
        window.clearTimeout(timer);
        resolve();
      };
      next.onerror = () => {
        window.clearTimeout(timer);
        reject(new Error("语音流连接失败"));
      };
      next.onclose = () => {
        window.clearTimeout(timer);
        reject(new Error("语音流连接关闭"));
      };
    });
    return next;
  }

  function startStreaming(media: MediaStream, ws: WebSocket) {
    chunks.current = [];
    finalized.current = false;
    socket.current = ws;
    setPartialText("");
    setTranscribing(false);
    ws.onmessage = (event) => {
      try {
        const payload = JSON.parse(String(event.data)) as {
          type?: string;
          text?: string;
          message?: string;
        };
        if (payload.type === "partial" && payload.text) {
          setPartialText(payload.text);
        } else if (payload.type === "final") {
          finalized.current = true;
          setPartialText("");
          setTranscribing(false);
          if (payload.text) onText(payload.text);
          ws.close();
        } else if (payload.type === "error") {
          finalized.current = true;
          setTranscribing(false);
          onError(payload.message || t("语音实时转写失败"));
        }
      } catch {
        /* 忽略无法解析的帧 */
      }
    };
    ws.onerror = () => {
      if (finalized.current) return;
      finalized.current = true;
      setTranscribing(false);
      onError(t("语音实时转写失败"));
    };
    ws.onclose = () => {
      setPartialText("");
      if (socket.current === ws) socket.current = null;
      if (!finalized.current) {
        finalized.current = true;
        setTranscribing(false);
        onError(t("语音流已断开"));
      }
    };

    const next = new MediaRecorder(media);
    next.ondataavailable = (event) => {
      if (event.data.size > 0 && ws.readyState === WebSocket.OPEN) ws.send(event.data);
    };
    next.onstop = () => {
      stopMedia();
      recorder.current = null;
      setRecording(false);
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({type: "stop"}));
        setTranscribing(true);
      }
    };
    next.start(250);
    recorder.current = next;
    setRecording(true);
  }

  async function start() {
    if (!navigator.mediaDevices?.getUserMedia) {
      onError(t("当前浏览器不支持录音"));
      return;
    }
    try {
      const media = await navigator.mediaDevices.getUserMedia({audio: true});
      stream.current = media;
      if (streamingEnabled && typeof WebSocket !== "undefined") {
        try {
          const ws = await openStream();
          startStreaming(media, ws);
          return;
        } catch {
          stopMedia();
          // 实时通道不可用：回退到录音结束后上传。
          const fallback = await navigator.mediaDevices.getUserMedia({audio: true});
          stream.current = fallback;
          startUpload(fallback);
          return;
        }
      }
      startUpload(media);
    } catch (error) {
      stopMedia();
      onError(
        error instanceof Error ? t("无法访问麦克风：{0}", error.message) : t("无法访问麦克风"),
      );
    }
  }

  function stop() {
    recorder.current?.stop();
  }

  const label = recording
    ? partialText || t("录音中")
    : transcribing
      ? t("转写中")
      : t("语音");

  return (
    <Tooltip title={recording ? t("停止录音") : t("语音输入")}>
      <Button
        type="button"
        className="composer-attachment-button"
        icon={
          recording ? (
            <Square size={15} aria-hidden="true" />
          ) : (
            <Mic size={16} aria-hidden="true" />
          )
        }
        disabled={disabled || transcribing}
        aria-label={recording ? t("停止录音") : t("语音输入")}
        onClick={recording ? stop : start}
      >
        {label}
      </Button>
    </Tooltip>
  );
}
