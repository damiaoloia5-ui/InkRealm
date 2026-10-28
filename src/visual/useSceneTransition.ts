import { useCallback, useEffect, useRef, useState } from "react";

// A transition can finish navigation once or cancel it. It cannot issue a save or run.
export function useSceneTransition(immediate: boolean) {
  const [opening, setOpening] = useState<string>();
  const pending = useRef<{
    finish: () => void;
    timer?: ReturnType<typeof setTimeout>;
  } | null>(null);
  const settle = useCallback(() => {
    const operation = pending.current;
    if (!operation) return;
    pending.current = null;
    clearTimeout(operation.timer);
    setOpening(undefined);
    operation.finish();
  }, []);
  const cancel = useCallback(() => {
    clearTimeout(pending.current?.timer);
    pending.current = null;
    setOpening(undefined);
  }, []);
  function start(id: string, finish: () => void) {
    if (pending.current) clearTimeout(pending.current.timer);
    pending.current = { finish };
    setOpening(id);
    if (immediate) settle();
    else pending.current.timer = setTimeout(settle, 720);
  }
  useEffect(() => {
    if (immediate) settle();
  }, [immediate, settle]);
  useEffect(() => {
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.isComposing) cancel();
    };
    window.addEventListener("keydown", escape);
    return () => {
      window.removeEventListener("keydown", escape);
      clearTimeout(pending.current?.timer);
      pending.current = null;
    };
  }, [cancel]);
  return { opening, start, cancel };
}
