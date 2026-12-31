import type {Translate} from "../../../preferences/translator";
export function excelTaskPrompts(t: Translate): [string, string, string][] {
  return [
    [
      "sales",
      t("销售月报"),
      t(
        "一季度各月销售额分别为 80、92、105 万元，目标均为 90 万元。请制作 Excel 月报，用公式计算差额、达成率和季度合计，添加实际与目标对比图，核对后交付可编辑的 .xlsx。",
      ),
    ],
    [
      "budget",
      t("预算跟踪"),
      t(
        "请制作 Excel 预算跟踪表。研发、营销、运营的预算分别为 12、6、4 万元，实际支出分别为 11、7、3 万元。用公式计算余额和执行率，突出超支项，核对后交付 .xlsx。",
      ),
    ],
    [
      "stock",
      t("库存台账"),
      t(
        "请制作可编辑的 Excel 库存台账模板，包含货号、品名、期初、入库、出库、结存和安全库存。用公式计算结存，低于安全库存时标红，空行不提示。交付 .xlsx。",
      ),
    ],
  ];
}
