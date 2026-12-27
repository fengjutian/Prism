import type {AuditLog} from "../../types";

export interface AuditViolation {
  time?: unknown;
  protocol?: unknown;
  method?: unknown;
  user?: unknown;
  host?: unknown;
  port?: unknown;
  reason?: unknown;
}

export function auditViolations(entry: AuditLog): AuditViolation[] {
  const raw = entry.detail?.violations;
  if (!Array.isArray(raw)) return [];
  return raw.filter(
    (item): item is AuditViolation => typeof item === "object" && item !== null && !Array.isArray(item),
  );
}
