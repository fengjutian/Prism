import {useCallback, useEffect, useState} from "react";
import {App, Button, Card, FormItem, Input, Popconfirm, Switch, Tag, Text} from "@prism/ui";
import {api} from "../../api";
import type {VoiceProfile} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {useUi} from "../../stores/ui";

export function VoiceProfilesPanel() {
  const {t} = usePreferences();
  const {message} = App.useApp();
  const handleError = useUi((state) => state.handle);
  const [items, setItems] = useState<VoiceProfile[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState("");
  const [providerVoice, setProviderVoice] = useState("alloy");
  const [language, setLanguage] = useState("zh");
  const [isDefault, setIsDefault] = useState(true);

  const reload = useCallback(async () => {
    try {
      setItems(await api.voiceProfiles());
    } catch (error) {
      handleError(error);
    } finally {
      setLoading(false);
    }
  }, [handleError]);

  useEffect(() => {
    void reload();
  }, [reload]);

  async function create() {
    if (!name.trim() || !providerVoice.trim()) return;
    setSaving(true);
    try {
      await api.createVoiceProfile({
        name: name.trim(),
        provider_voice: providerVoice.trim(),
        language: language.trim(),
        is_default: isDefault,
      });
      setName("");
      message.success(t("音色已添加。"));
      await reload();
    } catch (error) {
      handleError(error);
    } finally {
      setSaving(false);
    }
  }

  async function makeDefault(item: VoiceProfile) {
    try {
      await api.updateVoiceProfile(item.id, {is_default: true});
      await reload();
    } catch (error) {
      handleError(error);
    }
  }

  async function remove(item: VoiceProfile) {
    try {
      await api.deleteVoiceProfile(item.id);
      message.success(t("音色已删除。"));
      await reload();
    } catch (error) {
      handleError(error);
    }
  }

  return (
    <Card size="small" title={t("语音音色")} loading={loading}>
      <Text type="secondary" style={{display: "block", marginBottom: 12}}>
        {t("音色是 provider 的 voice 名称；设为默认后，TTS 未显式指定音色时使用它。")}
      </Text>
      <div style={{display: "grid", gridTemplateColumns: "1fr 1fr 120px", gap: 12}}>
        <FormItem label={t("名称")}>
          <Input
            value={name}
            placeholder={t("例如：温暖女声")}
            onChange={(event) => setName(event.target.value)}
          />
        </FormItem>
        <FormItem label={t("provider voice")}>
          <Input
            value={providerVoice}
            placeholder="alloy"
            onChange={(event) => setProviderVoice(event.target.value)}
          />
        </FormItem>
        <FormItem label={t("语言")}>
          <Input value={language} placeholder="zh" onChange={(event) => setLanguage(event.target.value)} />
        </FormItem>
      </div>
      <div style={{display: "flex", alignItems: "center", gap: 12, marginBottom: 12}}>
        <Switch
          checked={isDefault}
          checkedChildren={t("默认")}
          unCheckedChildren={t("普通")}
          onChange={setIsDefault}
        />
        <Button
          type="primary"
          loading={saving}
          disabled={!name.trim() || !providerVoice.trim()}
          onClick={() => void create()}
        >
          {t("添加音色")}
        </Button>
      </div>
      {items.length === 0 ? (
        <Text type="secondary">{t("还没有自定义音色，将使用 VOICE_TTS_VOICE。")}</Text>
      ) : (
        items.map((item) => (
          <div
            key={item.id}
            style={{
              display: "flex",
              alignItems: "center",
              gap: 12,
              padding: "8px 0",
              borderTop: "1px solid var(--ui-border, #eee)",
            }}
          >
            <div style={{flex: 1}}>
              <Text strong>{item.name}</Text> <Text code>{item.provider_voice}</Text>
              {item.language && <Text type="secondary"> · {item.language}</Text>}
            </div>
            {item.is_default ? (
              <Tag color="green">{t("默认")}</Tag>
            ) : (
              <Button size="small" onClick={() => void makeDefault(item)}>
                {t("设为默认")}
              </Button>
            )}
            <Popconfirm
              title={t("删除这个音色？")}
              okText={t("删除")}
              cancelText={t("取消")}
              onConfirm={() => void remove(item)}
            >
              <Button size="small" danger>
                {t("删除")}
              </Button>
            </Popconfirm>
          </div>
        ))
      )}
    </Card>
  );
}
