import {useEffect, useRef, useState} from "react";
import {Download, Search} from "lucide-react";
import {api} from "../../api";
import {Button, Input, BasicTable, Tooltip} from "@prism/ui";
import {Pagination} from "@prism/ui";
import {usePreferences} from "../../preferences/Preferences";
import type {SkillPackage} from "../../types";

type Catalog = Awaited<ReturnType<typeof api.searchOnlineSkills>>;
const PAGE_SIZE = 20;
const MAX_PAGE = 10000;

export function OnlineSkills({
  canManage,
  packages,
  onInstalled,
  onError,
}: {
  canManage: boolean;
  packages: SkillPackage[];
  onInstalled: () => Promise<unknown>;
  onError: (error: unknown) => void;
}) {
  const {t} = usePreferences();
  const [query, setQuery] = useState("");
  const [request, setRequest] = useState({query: "", page: 1});
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [installing, setInstalling] = useState(false);
  const installLock = useRef(false);

  useEffect(() => {
    let stale = false;
    setLoading(true);
    setFailed(false);
    if (request.page === 1) setCatalog(null);
    api
      .searchOnlineSkills(request.query, request.page)
      .then((result) => {
        if (!stale) setCatalog(result);
      })
      .catch(() => {
        if (!stale) setFailed(true);
      })
      .finally(() => {
        if (!stale) setLoading(false);
      });
    return () => {
      stale = true;
    };
  }, [request]);

  async function install(slug: string, version: string) {
    if (!canManage || installLock.current) return;
    installLock.current = true;
    setInstalling(true);
    try {
      await api.installOnlineSkill(slug, version);
      await onInstalled();
    } catch (error) {
      onError(error);
    } finally {
      installLock.current = false;
      setInstalling(false);
    }
  }

  return (
    <section className="knowledge-list-panel online-skills-panel" aria-busy={loading}>
      <div className="memory-toolbar">
        <form
          className="memory-search-form"
          onSubmit={(event) => {
            event.preventDefault();
            setRequest({query: query.trim(), page: 1});
          }}
        >
          <Input
            type="search"
            value={query}
            aria-label={t("搜索技能包")}
            placeholder={t("搜索技能包")}
            maxLength={100}
            onChange={(event) => setQuery(event.target.value)}
          />
          <Button type="submit" icon={<Search size={16} aria-hidden="true" />}>
            {t("搜索")}
          </Button>
        </form>
        <a href="https://www.skillhub.cn/" target="_blank" rel="noreferrer">
          SkillHub.cn
        </a>
      </div>
      {failed && (
        <div role="alert">
          {t("无法读取 SkillHub.cn，请稍后重试")}{" "}
          <Button onClick={() => setRequest({...request})}>{t("重试")}</Button>
        </div>
      )}
      <div className="online-skills-results" key={request.page}>
        {!failed && (
          <BasicTable aria-label="SkillHub.cn">
            <thead>
              <tr>
                {["技能", "描述", "版本", "操作"].map((label) => (
                  <th key={label} scope="col">
                    {t(label)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {!loading &&
                catalog?.skills.map((item) => (
                  <tr key={`${item.slug}:${item.version}`}>
                    <td>
                      <Tooltip title={item.name}>
                        <a
                          className="online-skill-link"
                          href={`https://www.skillhub.cn/skills/${encodeURIComponent(item.slug)}`}
                          target="_blank"
                          rel="noreferrer"
                        >
                          {item.name}
                        </a>
                      </Tooltip>
                    </td>
                    <td>
                      {item.description ? (
                        <Tooltip title={item.description}>
                          <div className="online-skill-desc">{item.description}</div>
                        </Tooltip>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td>{item.version || "—"}</td>
                    <td>
                      {packages.some(
                        (pkg) => pkg.package_source === `hub:skillhub-cn:${item.slug}:${item.version}`,
                      ) ? (
                        t("已安装")
                      ) : (
                        <Button
                          className="online-skill-install"
                          icon={<Download size={16} aria-hidden="true" />}
                          disabled={!canManage || installing || !item.version}
                          onClick={() => {
                            if (item.version) void install(item.slug, item.version);
                          }}
                        >
                          {t("安装")}
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              {(loading || !catalog?.skills.length) && (
                <tr>
                  <td colSpan={4}>{t(loading ? "加载中…" : "市场里没有技能包。")}</td>
                </tr>
              )}
            </tbody>
          </BasicTable>
        )}
      </div>
      {catalog && catalog.total > 0 && (
        <Pagination
          current={request.page}
          pageSize={PAGE_SIZE}
          pageSizeOptions={[PAGE_SIZE]}
          total={Math.min(catalog.total, MAX_PAGE * PAGE_SIZE)}
          onChange={(page) => setRequest((current) => (page === current.page ? current : {...current, page}))}
        />
      )}
    </section>
  );
}
