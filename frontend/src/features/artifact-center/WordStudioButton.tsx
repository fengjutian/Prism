import {Button} from "@prism/ui";
import {useNavigate} from "react-router-dom";
import {usePreferences} from "../../preferences/Preferences";

export function WordStudioButton({id, edit = false}: {id: string; edit?: boolean}) {
  const navigate = useNavigate();
  const {t} = usePreferences();
  return (
    <Button size="small" onClick={() => navigate("/office/word/" + encodeURIComponent(id))}>
      {edit ? t("编辑") : t("打开工作台")}
    </Button>
  );
}
