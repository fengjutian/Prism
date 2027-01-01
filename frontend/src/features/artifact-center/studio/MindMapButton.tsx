import {Button} from "@prism/ui";
import {useNavigate} from "react-router-dom";
import {usePreferences} from "../../../preferences/Preferences";

export function MindMapButton({id}: {id: string}) {
  const {t} = usePreferences();
  const navigate = useNavigate();
  return (
    <Button size="small" onClick={() => navigate(`/office/mindmap/${encodeURIComponent(id)}`)}>
      {t("进入导图工作台")}
    </Button>
  );
}
