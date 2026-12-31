import {columnLabel, coordinate} from "./sheetCoordinates";
import {ChartColumn, Wallet, Boxes, Sheet} from "lucide-react";
import {Button} from "@prism/ui";
import {useState} from "react";
import {usePreferences} from "../../../preferences/Preferences";
import {excelTaskPrompts} from "./excelTaskPrompts";

export type Selection = {sheet: string; anchor: string; end: string};
export function bounds({anchor, end}: Selection) {
  const a = coordinate(anchor);
  const b = coordinate(end);
  const left = Math.min(a.col, b.col);
  const right = Math.max(a.col, b.col);
  const top = Math.min(a.row, b.row);
  const bottom = Math.max(a.row, b.row);
  const range = anchor === end ? anchor : `${columnLabel(left)}${top}:${columnLabel(right)}${bottom}`;
  return {left, right, top, bottom, range};
}

export function TemplateCenter({choose}: {choose: (prompt: string) => void}) {
  const {t} = usePreferences();
  const [category, setCategory] = useState(0);
  const categories = [t("常用"), t("财务"), t("销售"), t("项目"), t("人事"), t("采购"), t("分析")];
  const delivery = t(
    "请制作可编辑的 Excel 模板，区分输入和公式，冻结表头并设置筛选。保留空白录入行，不虚构业务数据。核对公式后交付 .xlsx。",
  );
  const items = [
    [
      t("现金流预测"),
      t(
        "按周记录期初余额、预计收款、采购付款和其他支出，计算净现金流和期末余额，自动结转并标记余额不足的周。",
      ),
    ],
    [
      t("费用报销"),
      t("记录报销人、部门、日期、费用类别、票据编号、金额和审核状态，按部门汇总已批准金额，标记重复票号。"),
    ],
    [
      t("客户跟进"),
      t("按客户记录负责人、阶段、预计金额、成交概率和下次联系日，计算加权商机金额，标出逾期跟进项。"),
    ],
    [
      t("业绩排名"),
      t("按月记录销售人员的目标、实际收入和退货金额，计算净收入及达成率，按达成率排名，零目标不参与排名。"),
    ],
    [
      t("项目甘特图"),
      t("按任务记录负责人、计划起止日、前置任务和完成率，用条件格式绘制周甘特图，标记延期未完成的任务。"),
    ],
    [
      t("风险台账"),
      t("列出风险、责任人、概率、影响、应对措施及复查日期。概率与影响按 1 至 5 评分，按乘积划分风险等级。"),
    ],
    [
      t("考勤统计"),
      t("按员工和日期记录应出勤、实际出勤、请假和加班小时，按月汇总，标记缺失记录，区分缺勤与未填报。"),
    ],
    [
      t("培训记录"),
      t("记录课程、员工编号、部门、培训日期、学时和考核结果，按部门汇总学时和通过率，未考核人员单独统计。"),
    ],
    [
      t("采购计划"),
      t(
        "按物料记录需求量、可用库存、在途量、安全库存、单价和交期。计算非负建议采购量和采购金额，按供应商汇总。",
      ),
    ],
    [
      t("供应商评估"),
      t("按供应商记录交付批次、准时批次、验收数量和合格数量。计算准时率与合格率，分母为零时留空。"),
    ],
    [
      t("经营看板"),
      t("按月录入收入、成本、订单量和客户数，在独立看板中计算毛利率、客单价和环比，显示收入趋势与成本占比。"),
    ],
    [
      t("分组汇总"),
      t("按日期、区域、品类和金额设计明细表，按区域与品类交叉汇总，显示占比并核对汇总与明细总额的差异。"),
    ],
  ];
  const templates =
    category === 0
      ? excelTaskPrompts(t).map(([, label, prompt]) => [label, prompt])
      : items
          .slice((category - 1) * 2, category * 2)
          .map(([label, prompt]) => [label, [label, prompt, delivery].join("\n\n")]);
  return (
    <div className="xs-tools xs-templates">
      <strong>{t("企业表格模板")}</strong>
      <div className="xs-actions">
        {categories.map((label, i) => (
          <Button
            key={label}
            size="small"
            type={i === category ? "primary" : "text"}
            aria-pressed={i === category}
            onClick={() => setCategory(i)}
          >
            {label}
          </Button>
        ))}
      </div>
      <div className="xs-actions xs-choices">
        {templates.map(([label, prompt], index) => {
          const Icon = category === 0 ? ([ChartColumn, Wallet, Boxes][index] ?? Sheet) : Sheet;
          return (
            <Button
              key={label}
              size="small"
              icon={<Icon size={16} aria-hidden />}
              onClick={() => choose(prompt)}
            >
              {label}
            </Button>
          );
        })}
      </div>
    </div>
  );
}

export function AssistantTools({
  selection,
  clear,
  append,
}: {
  selection?: Selection;
  clear: () => void;
  append: (value: string) => void;
}) {
  const {t} = usePreferences();
  const actions = [
    [t("核查数据"), t("检查工作簿中的公式引用、缺失值和重复行，列出工作表和单元格位置，不修改原件。")],
    [
      t("分析趋势"),
      t(
        "按时间和类别汇总数据，找出变化最大的指标。说明计算口径、异常点和对应单元格，缺少对比数据时不要推算。",
      ),
    ],
    [
      t("解释公式"),
      t("逐项解释公式的用途、引用范围和计算顺序，标明可能的引用错误并给出修正建议。不要改动原表。"),
    ],
    [
      t("清洗数据"),
      t(
        "检查重复记录、空值和不一致的日期及金额格式。保留原表，在新工作表中整理数据，列出修改记录，无法判断的值标为待确认。",
      ),
    ],
    [
      t("生成图表"),
      t(
        "根据字段和单位选择合适的图表，在新工作表中创建可编辑图表，引用原始数据并标注标题、单位和图例，另存副本。",
      ),
    ],
  ];
  return (
    <div className="xs-tools">
      <strong>{selection ? t("选区助手") : t("工作簿助手")}</strong>
      {selection && (
        <div className="xs-actions">
          <code>
            {selection.sheet}!{bounds(selection).range}
          </code>
          <Button type="text" size="small" onClick={clear}>
            {t("清除选区")}
          </Button>
        </div>
      )}
      <div className="xs-actions">
        {actions.map(([label, prompt]) => (
          <Button key={label} size="small" onClick={() => append(prompt)}>
            {label}
          </Button>
        ))}
      </div>
      <small>{t("点击助手操作会将要求追加到草稿。发送时将附上完整工作簿。")}</small>
    </div>
  );
}
