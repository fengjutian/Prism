import {useEffect, useState} from "react";
import {useSearchParams} from "react-router-dom";
import {ArtifactPanel} from "../../features/artifact-center/ArtifactPanel";
import {api} from "../../api";
import type {Artifact} from "../../types";
import {useUi} from "../../stores/ui";

export function ArtifactsPage() {
  const [params] = useSearchParams();
  const focusId = params.get("focus");
  const handleError = useUi((state) => state.handle);
  const [focus, setFocus] = useState<Artifact | null>(null);

  useEffect(() => {
    if (!focusId) {
      setFocus(null);
      return;
    }
    let stale = false;
    api
      .artifact(focusId)
      .then((artifact) => {
        if (!stale) setFocus(artifact);
      })
      .catch((error) => {
        if (!stale) handleError(error);
      });
    return () => {
      stale = true;
    };
  }, [focusId, handleError]);

  return <ArtifactPanel onError={handleError} initialFocus={focus} />;
}
