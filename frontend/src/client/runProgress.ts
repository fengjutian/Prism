export interface RunCapabilities {
  phase: "execute" | "replan" | "fallback";
  reason: string;
  offered: number;
  calls: number;
  probes: number;
}

export interface RunProgress {
  turn: number;
  turnStartedAt?: number;
  tool?: string;
  status?: string;
  capabilities?: RunCapabilities;
  output?: "reasoning" | "answer";
}

export function readCapabilities(value: unknown): RunCapabilities | undefined {
  if (!value || typeof value !== "object") return;
  const {phase, reason, offered, calls, probes} = value as Record<string, unknown>;
  if (phase !== "execute" && phase !== "replan" && phase !== "fallback") return;
  if (
    typeof reason !== "string" ||
    typeof offered !== "number" ||
    typeof calls !== "number" ||
    typeof probes !== "number"
  )
    return;
  return {phase, reason, offered, calls, probes};
}
