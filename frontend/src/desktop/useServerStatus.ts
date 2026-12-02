import {useCallback, useEffect, useState} from "react";
import {SERVER_CHANGED_EVENT, serverAddress, serverOrigin} from "../client/config";

export type ServerStatus = "checking" | "online" | "offline";

export interface ServerHealth {
  status: ServerStatus;
  address: string;
  version: string;
  check: () => void;
}

/**
 * Polls the public `/health` endpoint. The API base can be changed at runtime,
 * so this hook listens for the client settings event as well as the interval.
 */
export function useServerStatus(): ServerHealth {
  const [status, setStatus] = useState<ServerStatus>("checking");
  const [version, setVersion] = useState("");
  const [tick, setTick] = useState(0);

  const check = useCallback(() => setTick((value) => value + 1), []);

  useEffect(() => {
    let alive = true;
    const controller = new AbortController();
    async function probe() {
      setStatus("checking");
      try {
        const res = await fetch(`${serverOrigin()}/health`, {
          signal: controller.signal,
          cache: "no-store",
        });
        const body = res.ok ? (await res.json().catch(() => ({}))) as {version?: string} : {};
        if (!alive) return;
        setStatus(res.ok ? "online" : "offline");
        setVersion(typeof body.version === "string" ? body.version : "");
      } catch {
        if (alive) setStatus("offline");
      }
    }
    void probe();
    const interval = window.setInterval(() => void probe(), 30_000);
    const onServerChanged = () => void probe();
    window.addEventListener(SERVER_CHANGED_EVENT, onServerChanged);
    return () => {
      alive = false;
      controller.abort();
      window.clearInterval(interval);
      window.removeEventListener(SERVER_CHANGED_EVENT, onServerChanged);
    };
  }, [tick]);

  return {status, address: serverAddress(), version, check};
}
