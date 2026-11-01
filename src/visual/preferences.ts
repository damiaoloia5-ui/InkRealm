import { useEffect, useRef, useState } from "react";
import { api } from "../api";

export type VisualPreferences = {
  motion: "system" | "reduced" | "full";
  quality: "balanced" | "immersive" | "flat";
  reading: "paper" | "dark";
  fontSize: number;
};
const defaults: VisualPreferences = {
  motion: "system",
  quality: "balanced",
  reading: "paper",
  fontSize: 18,
};

export function readPreferences(
  value?: Partial<VisualPreferences>,
): VisualPreferences {
  try {
    if (!value || typeof value !== "object") return defaults;
    return {
      motion:
        value.motion && ["system", "reduced", "full"].includes(value.motion)
          ? value.motion
          : defaults.motion,
      quality:
        value.quality &&
        ["balanced", "immersive", "flat"].includes(value.quality)
          ? value.quality
          : defaults.quality,
      reading:
        value.reading && ["paper", "dark"].includes(value.reading)
          ? value.reading
          : defaults.reading,
      fontSize:
        typeof value.fontSize === "number" &&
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
  const [preferences, setPreferences] = useState<VisualPreferences>(defaults);
  const [systemReduced, setSystemReduced] = useState(
    () => matchMedia("(prefers-reduced-motion: reduce)").matches,
  );
  const [hidden, setHidden] = useState(() => document.hidden);
  const [storageFailed, setStorageFailed] = useState(false);
  const saves = useRef<Promise<unknown>>(Promise.resolve());
  useEffect(() => {
    const media = matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setSystemReduced(media.matches);
    const visibility = () => setHidden(document.hidden);
    const sync = () => {
      void api<VisualPreferences>("/storage/preferences")
        .then((value) => setPreferences(readPreferences(value)))
        .catch(() => {
          /* Locked startup has no preferences yet. */
        });
    };
    media.addEventListener("change", update);
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("inkrealm-unlocked", sync);
    return () => {
      media.removeEventListener("change", update);
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("inkrealm-unlocked", sync);
    };
  }, []);
  function update(patch: Partial<VisualPreferences>) {
    const next = { ...preferences, ...patch };
    setPreferences(next);
    saves.current = saves.current
      .catch(() => {})
      .then(() => api("/storage/preferences", "PUT", next))
      .then(() => setStorageFailed(false))
      .catch(() => setStorageFailed(true));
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
