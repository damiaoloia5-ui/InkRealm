import { useEffect, useRef } from "react";
import type { CSSProperties } from "react";

// Finite presentation only: engine startup proceeds independently of this reveal.
export default function StartupReveal({
  reduced,
  onComplete,
}: {
  reduced: boolean;
  onComplete: () => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const skip = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    skip.current?.focus();
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.isComposing) onComplete();
    };
    const visibility = () => {
      if (document.hidden) onComplete();
    };
    window.addEventListener("keydown", escape);
    document.addEventListener("visibilitychange", visibility);
    const timer = window.setTimeout(
      onComplete,
      reduced || document.hidden ? 80 : 3100,
    );
    return () => {
      clearTimeout(timer);
      window.removeEventListener("keydown", escape);
      document.removeEventListener("visibilitychange", visibility);
      if (previous?.isConnected) previous.focus();
    };
  }, [reduced, onComplete]);
  useEffect(() => {
    if (reduced) return;
    const surface = canvas.current;
    const ctx = surface?.getContext("2d");
    if (!surface || !ctx) return;
    const width = innerWidth,
      height = innerHeight,
      scale = Math.min(devicePixelRatio, 1.5);
    surface.width = width * scale;
    surface.height = height * scale;
    ctx.scale(scale, scale);
    const began = performance.now();
    let frame = 0;
    const draw = (now: number) => {
      const elapsed = (now - began) / 1000,
        gather = Math.min(elapsed / 1.9, 1);
      ctx.clearRect(0, 0, width, height);
      for (let i = 0; i < 100; i++) {
        const angle = i * 2.39996 + elapsed * 0.08;
        const radius = (38 + ((i * 73) % 420)) * (1 - gather * 0.76);
        const x = width / 2 + Math.cos(angle) * radius * 1.5;
        const y = height * 0.45 + Math.sin(angle) * radius * 0.58;
        ctx.fillStyle = `rgba(205,181,133,${(0.12 + (i % 5) * 0.09) * Math.min(1, elapsed * 2) * Math.max(0, 1 - (elapsed - 2.3) * 2)})`;
        ctx.beginPath();
        ctx.arc(x, y, i % 7 === 0 ? 1.6 : 0.7, 0, Math.PI * 2);
        ctx.fill();
      }
      if (elapsed < 3.1) frame = requestAnimationFrame(draw);
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [reduced]);
  return (
    <section
      className="startup-reveal"
      data-reduced={reduced}
      role="dialog"
      aria-modal="true"
      aria-label="墨境启动动画"
    >
      <canvas ref={canvas} aria-hidden="true" />
      <div className="startup-aura" aria-hidden="true" />
      <span className="startup-edition">INKREALM / 创作的另一种可能</span>
      <div className="startup-composition">
        <div className="startup-pages" aria-hidden="true">
          {Array.from({ length: 7 }, (_, i) => (
            <i key={i} style={{ "--leaf": i } as CSSProperties} />
          ))}
          <b>墨</b>
        </div>
        <h1>墨境</h1>
        <p>让想象，有处可栖。</p>
      </div>
      <div className="startup-baseline">
        <span>一页之间，万千世界</span>
        <button ref={skip} onClick={onComplete}>
          跳过动画 <kbd>Esc</kbd>
        </button>
      </div>
    </section>
  );
}
