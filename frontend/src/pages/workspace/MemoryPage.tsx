import {useEffect, useState} from "react";
import {useSearchParams} from "react-router-dom";
import {MemoryPanel} from "../../features/memory/MemoryPanel";
import {api} from "../../api";
import type {Memory} from "../../types";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";
import {useWorkspace} from "../../stores/workspace";

export function MemoryPage() {
  const [params] = useSearchParams();
  const focusId = params.get("focus");
  const handleError = useUi((state) => state.handle);
  const agents = useWorkspace((state) => state.agents);
  const me = useAuth((state) => state.me);
  const [focus, setFocus] = useState<Memory | null>(null);

  useEffect(() => {
    if (!focusId) {
      setFocus(null);
      return;
    }
    let stale = false;
    api
      .memory(focusId)
      .then((memory) => {
        if (!stale) setFocus(memory);
      })
      .catch((error) => {
        if (!stale) handleError(error);
      });
    return () => {
      stale = true;
    };
  }, [focusId, handleError]);

  return <MemoryPanel agents={agents} me={me} onError={handleError} initialFocus={focus} />;
}
