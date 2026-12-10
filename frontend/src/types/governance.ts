/* ---------------------------------------------------------------------------
 * 数据分级（V0.5）
 *
 * 级别是**固定四级有序枚举**：L1 公开 < L2 内部 < L3 机密 < L4 绝密。
 * 后端只给名称，不允许租户增删——比较与排序需要稳定序。
 * ------------------------------------------------------------------------- */

export type SensitivityLevel = "L1" | "L2" | "L3" | "L4";

export interface SensitivityLevelInfo {
  code: SensitivityLevel;
  name: string;
  rank: number;
}

/** 一条外发规则：目的地 + 允许接收的最严级别。 */
export interface EgressDestination {
  target: string;
  max_sensitivity: SensitivityLevel;
}

/** 按级别聚合的外发/下载结果。 */
export interface FlowReportLevel {
  level: SensitivityLevel;
  allow: number;
  deny: number;
}

/** 按动作聚合。 */
export interface FlowReportAction {
  action: string;
  allow: number;
  deny: number;
}

export interface FlowReportDestination {
  /** null 表示该目的地已从白名单移除。 */
  target: string | null;
  allow: number;
  deny: number;
}

export interface FlowReport {
  days: number;
  totals: Record<string, number>;
  by_level: FlowReportLevel[];
  by_action: FlowReportAction[];
  by_destination: FlowReportDestination[];
}
export interface ConfidentialitySettings {
  enabled: boolean;
  default_sensitivity: SensitivityLevel;
  /** 是否允许下载 L4 产物（默认否）；平台内预览不受影响。 */
  l4_download_enabled: boolean;
  /** 每个键的生效来源：env（运维钉死）/ tenant（界面改的）/ default。 */
  sources: Record<string, string>;
  levels: SensitivityLevelInfo[];
  egress: EgressDestination[];
}

/** 留存策略（FR-7）。`days = 0` 或 `enabled = false` 表示不清理。 */
export interface RetentionPolicy {
  data_class: string;
  label: string;
  days: number;
  enabled: boolean;
  updated_at?: string | null;
}

export interface RetentionPolicies {
  items: RetentionPolicy[];
}
