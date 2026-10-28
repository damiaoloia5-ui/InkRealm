import { useEffect, useState } from "react";

export type VisualPreferences = {
  motion: "system" | "reduced" | "full";
  quality: "balanced" | "immersive" | "flat";
  reading: "paper" | "dark";
  fontSize: number;
};
const KEY = "inkrealm.visual.v1";
const defaults: VisualPreferences = {
  motion: "system",
  quality: "balanced",
  reading: "paper",
  fontSize: 18,
};

export function readPreferences(): VisualPreferences {
  try {
    const value = JSON.parse(localStorage.getItem(KEY) ?? "null");
    if (!value || typeof value !== "object") return defaults;
    return {
      motion: ["system", "reduced", "full"].includes(value.motion)
        ? value.motion
        : defaults.motion,
      quality: ["balanced", "immersive", "flat"].includes(value.quality)
        ? value.quality
        : defaults.quality,
      reading: ["paper", "dark"].includes(value.reading)
        ? value.reading
        : defaults.reading,
      fontSize:
        Number.isInteger(value.fontSize) &&
        value.fontSize >= 16 &&
        value.fontSize <= 28
          ? value.fontSize
          : defaults.fontSize,
    };
  } catch {
    return defaults;
  }
}

export function useVisualPreferences() {
  const [preferences, setPreferences] = useState(readPreferences);
  const [systemReduced, setSystemReduced] = useState(
    () => matchMedia("(prefers-reduced-motion: reduce)").matches,
  );
  const [hidden, setHidden] = useState(() => document.hidden);
  const [storageFailed, setStorageFailed] = useState(false);
  useEffect(() => {
    const media = matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setSystemReduced(media.matches);
    const visibility = () => setHidden(document.hidden);
    const sync = (event: StorageEvent) => {
      if (event.key === KEY) setPreferences(readPreferences());
    };
    media.addEventListener("change", update);
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("storage", sync);
    return () => {
      media.removeEventListener("change", update);
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("storage", sync);
    };
  }, []);
  function update(patch: Partial<VisualPreferences>) {
    const next = { ...preferences, ...patch };
    setPreferences(next);
    try {
      localStorage.setItem(KEY, JSON.stringify(next));
      setStorageFailed(false);
    } catch {
      setStorageFailed(true);
    }
  }
  return {
    preferences,
    update,
    hidden,
    storageFailed,
    reduced:
      preferences.motion === "reduced" ||
      (preferences.motion === "system" && systemReduced),
  };
}
