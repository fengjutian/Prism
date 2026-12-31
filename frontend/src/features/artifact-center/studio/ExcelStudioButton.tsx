import {Button} from "@prism/ui";
import {FileSpreadsheet} from "lucide-react";
import {useNavigate} from "react-router-dom";
import {usePreferences} from "../../../preferences/Preferences";
export function ExcelStudioButton({id, compact = false}: {id: string; compact?: boolean}) {
  const {t} = usePreferences();
  const navigate = useNavigate();
  return (
    <Button
      size="small"
      type={compact ? "text" : "default"}
      aria-label={t("进入 Excel 工作台")}
      title={t("进入 Excel 工作台")}
      onClick={() => navigate(`/office/excel/${encodeURIComponent(id)}`)}
    >
      {compact ? <FileSpreadsheet size={16} /> : t("进入 Excel 工作台")}
    </Button>
  );
}
