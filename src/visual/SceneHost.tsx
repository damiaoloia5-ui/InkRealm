import { Component, lazy, Suspense, type ReactNode } from "react";
import type { Book } from "../api";
import type { VisualPreferences } from "./preferences";

const LibraryScene = lazy(() => import("../LibraryScene"));

class SceneBoundary extends Component<
  { children: ReactNode; fallback: ReactNode; onFailure: () => void },
  { failed: boolean }
> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidCatch() {
    this.props.onFailure();
  }
  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}

// Presentation-only contract: receives a snapshot and emits selection/failure, never writes business data.
export default function SceneHost({
  books,
  selected,
  opening,
  reduced,
  hidden,
  quality,
  failed,
  epoch,
  fallback,
  onSelect,
  onFailure,
}: {
  books: readonly Book[];
  selected: string;
  opening?: string;
  reduced: boolean;
  hidden: boolean;
  quality: VisualPreferences["quality"];
  failed: boolean;
  epoch: number;
  fallback: ReactNode;
  onSelect: (id: string) => void;
  onFailure: () => void;
}) {
  const flat = failed || quality === "flat" || hidden;
  return (
    <div className="scene-stage" data-scene-mode={flat ? "flat" : quality}>
      {flat ? (
        fallback
      ) : (
        <SceneBoundary key={epoch} fallback={fallback} onFailure={onFailure}>
          <Suspense fallback={fallback}>
            <LibraryScene
              books={books}
              selected={selected}
              opening={opening}
              reduced={reduced}
              dprCap={quality === "immersive" ? 2 : 1.5}
              onSelect={onSelect}
              onFailure={onFailure}
            />
          </Suspense>
        </SceneBoundary>
      )}
    </div>
  );
}
