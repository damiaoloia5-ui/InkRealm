import { useRef, useState, type FormEvent, type KeyboardEvent } from "react";

type Key = {
  key: string;
  ctrlKey?: boolean;
  altKey?: boolean;
  metaKey?: boolean;
};

// Some Windows IMEs consume keydown and composition events, but forward keyup
// while their floating candidate window is open. Keep that input protected too.
export class CompositionTracker {
  private keys = new Set<string>();
  private native = false;
  private floating = false;

  get pending() {
    return this.native || this.floating;
  }

  start() {
    this.native = true;
  }
  end() {
    this.native = false;
    this.floating = false;
  }
  blur() {
    // Focus can move before keyup arrives. Discard pairing, not pending input.
    this.keys.clear();
  }
  down(event: Key) {
    this.keys.add(event.key.toLowerCase());
    if (event.key === "Escape") this.end();
  }
  up(event: Key) {
    const paired = this.keys.delete(event.key.toLowerCase());
    if (event.key === "Escape") this.end();
    else if (
      !paired &&
      /^[a-z]$/i.test(event.key) &&
      !event.ctrlKey &&
      !event.altKey &&
      !event.metaKey
    )
      this.floating = true;
  }
  input(isComposing: boolean) {
    if (!isComposing) this.floating = false;
  }
}

export function useCompositionGuard() {
  const tracker = useRef(new CompositionTracker());
  const [composing, setComposing] = useState(false);
  const sync = () => setComposing(tracker.current.pending);
  return {
    composing,
    isComposing: () => tracker.current.pending,
    handlers: {
      onCompositionStart: () => {
        tracker.current.start();
        sync();
      },
      onCompositionEnd: () => {
        tracker.current.end();
        sync();
      },
      onKeyDown: (e: KeyboardEvent<HTMLElement>) => {
        if (!isTextInput(e.target)) return;
        tracker.current.down(e);
        sync();
      },
      onKeyUp: (e: KeyboardEvent<HTMLElement>) => {
        if (!isTextInput(e.target)) return;
        tracker.current.up(e);
        sync();
      },
      onInput: (e: FormEvent<HTMLElement>) => {
        if (!isTextInput(e.target)) return;
        tracker.current.input(
          Boolean((e.nativeEvent as InputEvent).isComposing),
        );
        sync();
      },
      onBlur: () => tracker.current.blur(),
    },
  };
}

function isTextInput(target: EventTarget) {
  return (
    target instanceof HTMLElement &&
    (target.matches(
      "textarea, input:not([type]), input[type=text], input[type=search]",
    ) ||
      target.isContentEditable)
  );
}
