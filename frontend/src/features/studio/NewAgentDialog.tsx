import {Button, Input, Modal} from "@prism/ui";
import {usePreferences} from "../../preferences/Preferences";

export function NewAgentDialog({
  name,
  creating,
  canWrite,
  onChange,
  onCancel,
  onSubmit,
}: {
  name: string | null;
  creating: boolean;
  canWrite: boolean;
  onChange: (value: string) => void;
  onCancel: () => void;
  onSubmit: () => void;
}) {
  const {t} = usePreferences();
  return (
    <Modal
      open={name !== null}
      title={t("新建 Agent")}
      width={400}
      onCancel={onCancel}
      maskClosable={!creating}
      closable={!creating}
      footer={
        <>
          <Button onClick={onCancel} disabled={creating}>
            {t("取消")}
          </Button>
          <Button type="primary" loading={creating} disabled={!canWrite || !name?.trim()} onClick={onSubmit}>
            {t("创建并进入 Studio")}
          </Button>
        </>
      }
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          onSubmit();
        }}
      >
        <label htmlFor="studio-new-agent">{t("Agent 名称")}</label>
        <Input
          id="studio-new-agent"
          autoFocus
          value={name ?? ""}
          disabled={creating}
          onChange={(event) => onChange(event.target.value)}
        />
      </form>
    </Modal>
  );
}
