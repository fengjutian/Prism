import {useCallback, useEffect, useState} from "react";
import {Mic, Plus, Volume2} from "lucide-react";
import {App, Button, Card, Empty, FormItem, Input, Popconfirm, Switch, Tag, Text} from "@prism/ui";
import {api} from "../../api";
import type {VoiceProfile} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import {useUi} from "../../stores/ui";
import "./voice.css";

export function VoiceProfilesPanel() {
  const {t} = usePreferences();
  const {message} = App.useApp();
  const handleError = useUi((state) => state.handle);
  const [items, setItems] = useState<VoiceProfile[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [busy, setBusy] = useState("");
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
    setBusy(`default:${item.id}`);
    try {
      await api.updateVoiceProfile(item.id, {is_default: true});
      await reload();
    } catch (error) {
      handleError(error);
    } finally {
      setBusy("");
    }
  }

  async function remove(item: VoiceProfile) {
    setBusy(`delete:${item.id}`);
    try {
      await api.deleteVoiceProfile(item.id);
      message.success(t("音色已删除。"));
      await reload();
    } catch (error) {
      handleError(error);
    } finally {
      setBusy("");
    }
  }

  return (
    <>
      <div className="settings-section-head">
        <span className="settings-section-icon" aria-hidden="true">
          <Mic size={18} />
        </span>
        <div>
          <h2>{t("语音音色")}</h2>
          <p>{t("音色是 provider 的 voice 名称；设为默认后，TTS 未显式指定音色时使用它。")}</p>
        </div>
      </div>

      <div className="voice-panel">
        <Card size="small" title={t("新建音色")}>
          <div className="voice-form-grid">
            <FormItem label={t("名称")} required>
              <Input
                value={name}
                placeholder={t("例如：温暖女声")}
                onChange={(event) => setName(event.target.value)}
              />
            </FormItem>
            <FormItem label={t("provider voice")} required>
              <Input
                value={providerVoice}
                placeholder="alloy"
                onChange={(event) => setProviderVoice(event.target.value)}
              />
            </FormItem>
            <FormItem label={t("语言")}>
              <Input
                value={language}
                placeholder="zh"
                onChange={(event) => setLanguage(event.target.value)}
              />
            </FormItem>
          </div>
          <div className="voice-form-actions">
            <div className="voice-default-toggle">
              <Switch checked={isDefault} onChange={setIsDefault} />
              <div className="voice-default-copy">
                <Text strong>{t("设为默认音色")}</Text>
                <small>{t("新建后，TTS 未指定音色时将使用它。")}</small>
              </div>
            </div>
            <Button
              type="primary"
              icon={<Plus size={16} />}
              loading={saving}
              disabled={!name.trim() || !providerVoice.trim()}
              onClick={() => void create()}
            >
              {t("添加音色")}
            </Button>
          </div>
        </Card>

        <Card
          size="small"
          title={t("我的音色")}
          extra={items.length > 0 ? <Tag>{items.length}</Tag> : undefined}
          loading={loading}
        >
          {items.length === 0 ? (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={t("还没有自定义音色，将使用服务端默认音色。")}
            />
          ) : (
            <ul className="voice-list">
              {items.map((item) => (
                <li key={item.id} className="voice-item">
                  <span className="voice-item-icon" aria-hidden="true">
                    <Volume2 size={17} />
                  </span>
                  <div className="voice-item-main">
                    <div className="voice-item-title">
                      <Text strong>{item.name}</Text>
                      {item.is_default && <Tag color="green">{t("默认")}</Tag>}
                    </div>
                    <div className="voice-item-meta">
                      <span>
                        {t("provider voice")}: <code>{item.provider_voice}</code>
                      </span>
                      {item.language && (
                        <span>
                          {t("语言")}: {item.language}
                        </span>
                      )}
                    </div>
                  </div>
                  <div className="voice-item-actions">
                    {!item.is_default && (
                      <Button
                        size="small"
                        loading={busy === `default:${item.id}`}
                        onClick={() => void makeDefault(item)}
                      >
                        {t("设为默认")}
                      </Button>
                    )}
                    <Popconfirm
                      title={t("删除这个音色？")}
                      okText={t("删除")}
                      cancelText={t("取消")}
                      onConfirm={() => void remove(item)}
                    >
                      <Button size="small" danger loading={busy === `delete:${item.id}`}>
                        {t("删除")}
                      </Button>
                    </Popconfirm>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </>
  );
}
