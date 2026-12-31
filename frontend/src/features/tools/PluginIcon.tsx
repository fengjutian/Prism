import {
  AlarmClock, Braces, ChartColumn, ChartLine, Clock, CloudSun, Database, FileCode,
  FileDiff, FileSearch, Fingerprint, Globe, Hash, Link, LockKeyhole, Network,
  PenLine, Puzzle, Regex, ScanEye, Send, ShieldCheck, ShieldAlert, Table2,
  Text, TriangleAlert, type LucideIcon,
} from "lucide-react";

const icons = new Map<string, LucideIcon>([
  ["base64_codec", LockKeyhole],
  ["chart_card", ChartLine],
  ["code_review", FileCode],
  ["cron_describe", AlarmClock],
  ["csv_sql", Database],
  ["csv_to_json", Table2],
  ["hash_text", Hash],
  ["http_request", Globe],
  ["incident_postmortem", TriangleAlert],
  ["ip_calc", Network],
  ["json_query", Braces],
  ["path_guard", ShieldCheck],
  ["performance_audit", ChartColumn],
  ["pii_redact", ScanEye],
  ["prompt_guard", ShieldAlert],
  ["regex_extract", Regex],
  ["sql_review", FileSearch],
  ["text_diff", FileDiff],
  ["time_convert", Clock],
  ["url_toolkit", Link],
  ["uuid_gen", Fingerprint],
  ["weather_card", CloudSun],
  ["webhook_send", Send],
  ["word_count", Text],
  ["writing_coach", PenLine],
]);

export function PluginIcon({id, icon}: {id: string; icon?: string | null}) {
  const Icon = icons.get(id);
  return (
    <span className="plugin-icon" aria-hidden="true">
      {Icon ? <Icon size={20} strokeWidth={1.8} /> : icon?.trim() || <Puzzle size={20} />}
    </span>
  );
}
