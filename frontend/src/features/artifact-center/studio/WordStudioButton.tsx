import {Button} from "@prism/ui";
import {PanelsTopLeft} from "lucide-react";
import {useNavigate} from "react-router-dom";
import {usePreferences} from "../../../preferences/Preferences";

export function WordStudioButton({
  id,
  edit = false,
  compact = false,
}: {
  id: string;
  edit?: boolean;
  compact?: boolean;
}) {
  const navigate = useNavigate();
  const {t} = usePreferences();
  return (
    <Button
      size="small"
      type={compact ? "text" : "default"}
      title={compact ? t("打开工作台") : undefined}
      aria-label={compact ? t("打开工作台") : undefined}
      onClick={() => navigate("/office/word/" + encodeURIComponent(id))}
    >
      {compact ? <PanelsTopLeft size={16} aria-hidden="true" /> : edit ? t("编辑") : t("打开工作台")}
    </Button>
  );
}
