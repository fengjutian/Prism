import {useCallback, useEffect, useState} from "react";
import {api} from "../../api";
import type {Translate} from "../../preferences/translator";
import type {AgentRelease, AgentVersion} from "../../types";

export function useAgentPublishing({
  agentId,
  enabled,
  t,
  handleError,
  notifySuccess,
}: {
  agentId?: string;
  enabled: boolean;
  t: Translate;
  handleError: (error: unknown) => void;
  notifySuccess: (content: string) => void;
}) {
  const [versions, setVersions] = useState<AgentVersion[]>([]);
  const [releases, setReleases] = useState<AgentRelease[]>([]);
  const [publishLoading, setPublishLoading] = useState(false);
  const [versionLabel, setVersionLabel] = useState("");
  const [busyKey, setBusyKey] = useState("");

  // biome-ignore lint/correctness/useExhaustiveDependencies: A draft version label belongs to the selected Agent.
  useEffect(() => setVersionLabel(""), [agentId]);

  const refreshReleases = useCallback(async (agentId: string) => {
    const [versionList, releaseList] = await Promise.all([
      api.agentVersions(agentId),
      api.agentReleases(agentId, true),
    ]);
    setVersions(versionList);
    setReleases(releaseList);
  }, []);

  useEffect(() => {
    if (!enabled || !agentId) return;
    let stale = false;
    setPublishLoading(true);
    refreshReleases(agentId)
      .catch((error) => {
        if (!stale) handleError(error);
      })
      .finally(() => {
        if (!stale) setPublishLoading(false);
      });
    return () => {
      stale = true;
    };
  }, [enabled, agentId, refreshReleases, handleError]);

  async function snapshot() {
    if (!agentId) return;
    setBusyKey("snapshot");
    try {
      const created = await api.createAgentVersion(agentId, versionLabel.trim() || null);
      setVersionLabel("");
      notifySuccess(t("已存为 v{0}。", created.version));
      await refreshReleases(agentId);
    } catch (error) {
      handleError(error);
    } finally {
      setBusyKey("");
    }
  }

  async function publish(version: AgentVersion, channel: "stable" | "canary") {
    if (!agentId) return;
    setBusyKey(`publish-${channel}-${version.id}`);
    try {
      await api.publishAgentRelease(agentId, {
        version_id: version.id,
        channel,
        traffic_percent: channel === "canary" ? 10 : 0,
      });
      notifySuccess(
        channel === "stable"
          ? t("已发布 v{0} 为稳定版。", version.version)
          : t("已创建 v{0} 的灰度（10%）。", version.version),
      );
      await refreshReleases(agentId);
    } catch (error) {
      handleError(error);
    } finally {
      setBusyKey("");
    }
  }

  async function setTraffic(release: AgentRelease, percent: number) {
    if (!agentId) return;
    setBusyKey(`traffic-${release.id}`);
    try {
      await api.updateAgentReleaseTraffic(agentId, release.id, percent);
      notifySuccess(t("灰度比例已调整为 {0}%。", percent));
      await refreshReleases(agentId);
    } catch (error) {
      handleError(error);
    } finally {
      setBusyKey("");
    }
  }

  async function promote(release: AgentRelease) {
    if (!agentId) return;
    setBusyKey(`promote-${release.id}`);
    try {
      await api.promoteAgentRelease(agentId, release.id);
      notifySuccess(t("v{0} 已转正，全量生效。", release.version));
      await refreshReleases(agentId);
    } catch (error) {
      handleError(error);
    } finally {
      setBusyKey("");
    }
  }

  async function archive(release: AgentRelease) {
    if (!agentId) return;
    setBusyKey(`archive-${release.id}`);
    try {
      await api.archiveAgentRelease(agentId, release.id);
      notifySuccess(t("已撤回 v{0} 的灰度。", release.version));
      await refreshReleases(agentId);
    } catch (error) {
      handleError(error);
    } finally {
      setBusyKey("");
    }
  }

  const activeStable = releases.find((item) => item.channel === "stable" && item.status === "active");

  return {
    versions,
    releases,
    publishLoading,
    versionLabel,
    setVersionLabel,
    busyKey,
    activeStable,
    snapshot,
    publish,
    setTraffic,
    promote,
    archive,
  };
}
