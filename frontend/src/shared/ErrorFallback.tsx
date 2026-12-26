import {Button, Card, Inline, Text} from "@prism/ui";
import {useNavigate} from "react-router-dom";
import {usePreferences} from "../preferences/Preferences";

export function ErrorFallback({onReset, compact = false}: {onReset: () => void; compact?: boolean}) {
  const {t} = usePreferences();
  const navigate = useNavigate();
  const card = (
    <Card
      size="small"
      title={t("页面出错了")}
      style={{maxWidth: 560, margin: compact ? "32px auto" : undefined}}
    >
      <Text as="p" type="secondary">
        {t("当前页面渲染失败。可以重试，或返回对话继续使用。")}
      </Text>
      <Inline>
        <Button type="primary" onClick={onReset}>
          {t("重试")}
        </Button>
        <Button
          onClick={() => {
            onReset();
            navigate("/chat");
          }}
        >
          {t("返回对话")}
        </Button>
      </Inline>
    </Card>
  );
  return compact ? <div className="workspace-page">{card}</div> : <div className="boot">{card}</div>;
}
