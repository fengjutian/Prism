import {act} from "react";
import {createRoot} from "react-dom/client";
import {expect, it, vi} from "vitest";
import {api} from "../../api";
import type {AgentVersion} from "../../types";
import {useAgentPublishing} from "./useAgentPublishing";

it("creates a version and publishes it as a canary, refreshing the release lists", async () => {
  const version = {id: "version-1", version: 1} as AgentVersion;
  const versions = vi.spyOn(api, "agentVersions").mockResolvedValue([version]);
  const releases = vi.spyOn(api, "agentReleases").mockResolvedValue([]);
  const create = vi.spyOn(api, "createAgentVersion").mockResolvedValue({...version, snapshot: {}});
  const publish = vi.spyOn(api, "publishAgentRelease").mockResolvedValue({} as never);
  const handleError = vi.fn();
  const notifySuccess = vi.fn();
  const root = createRoot(document.createElement("div"));
  const actEnv = globalThis as {IS_REACT_ACT_ENVIRONMENT?: boolean};
  const previousActEnv = actEnv.IS_REACT_ACT_ENVIRONMENT;
  actEnv.IS_REACT_ACT_ENVIRONMENT = true;
  let current: ReturnType<typeof useAgentPublishing> | undefined;

  function Probe() {
    current = useAgentPublishing({
      agentId: "agent-1",
      enabled: true,
      t: (text) => text,
      handleError,
      notifySuccess,
    });
    return null;
  }

  try {
    await act(async () => root.render(<Probe />));
    await act(async () => current?.setVersionLabel("  first draft  "));
    await act(async () => current?.snapshot());
    expect(create).toHaveBeenCalledWith("agent-1", "first draft");
    expect(current?.versionLabel).toBe("");

    await act(async () => current?.publish(version, "canary"));
    expect(publish).toHaveBeenCalledWith("agent-1", {
      version_id: version.id,
      channel: "canary",
      traffic_percent: 10,
    });
    expect(versions).toHaveBeenCalledTimes(3);
    expect(releases.mock.calls).toEqual(Array.from({length: 3}, () => ["agent-1", true]));
    expect(current?.busyKey).toBe("");
    expect(handleError).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
    actEnv.IS_REACT_ACT_ENVIRONMENT = previousActEnv;
    vi.restoreAllMocks();
  }
});
