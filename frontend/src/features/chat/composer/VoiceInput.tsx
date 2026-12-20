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
  const [recording, setRecording] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const recorder = useRef<MediaRecorder | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const chunks = useRef<Blob[]>([]);

  useEffect(() => {
    let stale = false;
    api
      .voiceStatus()
      .then((status) => {
        if (!stale) setEnabled(status.stt_configured);
      })
      .catch(() => undefined);
    return () => {
      stale = true;
    };
  }, []);

  useEffect(() => {
    return () => {
      recorder.current?.stop();
      stream.current?.getTracks().forEach((track) => track.stop());
    };
  }, []);

  if (!enabled || typeof MediaRecorder === "undefined") return null;

  async function start() {
    if (!navigator.mediaDevices?.getUserMedia) {
      onError(t("当前浏览器不支持录音"));
      return;
    }
    try {
      const media = await navigator.mediaDevices.getUserMedia({audio: true});
      stream.current = media;
      chunks.current = [];
      const next = new MediaRecorder(media);
      next.ondataavailable = (event) => {
        if (event.data.size > 0) chunks.current.push(event.data);
      };
      next.onstop = () => {
        media.getTracks().forEach((track) => track.stop());
        stream.current = null;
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
    } catch (error) {
      onError(
        error instanceof Error ? t("无法访问麦克风：{0}", error.message) : t("无法访问麦克风"),
      );
    }
  }

  function stop() {
    recorder.current?.stop();
  }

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
        {recording ? t("录音中") : transcribing ? t("转写中") : t("语音")}
      </Button>
    </Tooltip>
  );
}
