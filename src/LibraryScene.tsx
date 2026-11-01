import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { Canvas, useThree } from "@react-three/fiber";
import * as THREE from "three";
import gsap from "gsap";
import type { Book } from "./api";

function cover(title: string, color: string) {
  const canvas = document.createElement("canvas");
  canvas.width = 768;
  canvas.height = 1024;
  const ctx = canvas.getContext("2d")!;
  ctx.fillStyle = color;
  ctx.fillRect(0, 0, 768, 1024);
  const light = ctx.createLinearGradient(0, 0, 768, 600);
  light.addColorStop(0, "#ffffff15");
  light.addColorStop(0.5, "#ffffff00");
  light.addColorStop(1, "#00000060");
  ctx.fillStyle = light;
  ctx.fillRect(0, 0, 768, 1024);
  ctx.strokeStyle = "#c5ab7d";
  ctx.lineWidth = 2;
  ctx.strokeRect(36, 36, 696, 952);
  ctx.strokeStyle = "#c5ab7d60";
  ctx.strokeRect(46, 46, 676, 932);
  ctx.beginPath();
  ctx.arc(390, 650, 170, 0, Math.PI * 2);
  ctx.stroke();
  for (let i = 0; i < 12; i++) {
    ctx.beginPath();
    ctx.moveTo(70, 800 + i * 9);
    ctx.bezierCurveTo(220, 500 + i * 6, 490, 900 + i * 3, 700, 620 + i * 12);
    ctx.stroke();
  }
  ctx.fillStyle = "#f2ebdd";
  ctx.font = '70px "Microsoft YaHei", sans-serif';
  ctx.textAlign = "center";
  const lines = Array.from(
    title.length > 16 ? title.slice(0, 15) + "…" : title,
  );
  lines.forEach((char, i) =>
    ctx.fillText(char, 400 + Math.floor(i / 8) * 70, 165 + (i % 8) * 70),
  );
  ctx.font = "22px Georgia";
  ctx.fillStyle = "#d8c39f";
  ctx.fillText("I N K R E A L M", 384, 934);
  for (let i = 0; i < 768; i += 4) {
    ctx.fillStyle = i % 8 === 0 ? "#ffffff03" : "#00000008";
    ctx.fillRect(i, 0, 1, 1024);
  }
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  return texture;
}

function Volume({
  book,
  index,
  count,
  active,
  onSelect,
  reduced,
  opening,
}: {
  book: Book;
  index: number;
  count: number;
  active: boolean;
  onSelect: () => void;
  reduced: boolean;
  opening: boolean;
}) {
  const group = useRef<THREE.Group>(null);
  const lid = useRef<THREE.Group>(null);
  const [hover, setHover] = useState(false);
  const { invalidate } = useThree();
  const texture = useMemo(
    () => cover(book.title, book.color),
    [book.title, book.color],
  );
  const x = (index - (count - 1) / 2) * 2.15;
  useEffect(() => () => texture.dispose(), [texture]);
  useEffect(() => {
    const target = group.current;
    if (!target) return;
    const timeline = gsap.timeline({ onUpdate: invalidate });
    timeline.to(
      target.position,
      {
        x: opening ? 0 : x,
        y: hover || active ? 0.25 : 0,
        z: opening ? 2.7 : active ? 0.7 : -0.3,
        duration: reduced ? 0 : 0.65,
        ease: "power3.out",
      },
      0,
    );
    timeline.to(
      target.rotation,
      {
        y: active ? -0.18 : -0.43,
        z: hover ? -0.025 : 0,
        duration: reduced ? 0 : 0.65,
      },
      0,
    );
    if (lid.current)
      timeline.to(
        lid.current.rotation,
        { y: opening ? -1.8 : 0, duration: reduced ? 0 : 0.6 },
        0,
      );
    return () => {
      timeline.kill();
    };
  }, [hover, active, x, reduced, invalidate, opening]);
  return (
    <group
      ref={group}
      position={[x, 0, 0]}
      rotation={[0, -0.4, 0]}
      onPointerOver={(e) => {
        e.stopPropagation();
        setHover(true);
      }}
      onPointerOut={() => setHover(false)}
      onClick={(e) => {
        e.stopPropagation();
        onSelect();
      }}
    >
      <group ref={lid} position={[-0.86, 0, 0]}>
        <mesh castShadow position={[0.86, 0, 0.15]}>
          <boxGeometry args={[1.72, 2.45, 0.07]} />
          {[0, 1, 2, 3, 4, 5].map((face) => (
            <meshStandardMaterial
              key={face}
              attach={`material-${face}`}
              map={face === 4 ? texture : undefined}
              color={face === 4 ? "#ffffff" : book.color}
              roughness={0.74}
              metalness={0.06}
            />
          ))}
        </mesh>
      </group>
      <mesh castShadow position={[0, 0, -0.18]}>
        <boxGeometry args={[1.72, 2.45, 0.06]} />
        <meshStandardMaterial color={book.color} />
      </mesh>
      <mesh castShadow>
        <boxGeometry args={[1.61, 2.34, 0.3]} />
        <meshStandardMaterial color="#e5d9bc" roughness={0.95} />
      </mesh>
      {Array.from({ length: 14 }, (_, edge) => (
        <mesh
          key={`page-${edge}`}
          position={[0.03, -1.174, -0.135 + edge * 0.02]}
        >
          <boxGeometry args={[1.52, 0.004, 0.002]} />
          <meshStandardMaterial color="#b9ad95" roughness={1} />
        </mesh>
      ))}
      <mesh position={[-0.84, 0, -0.02]}>
        <boxGeometry args={[0.09, 2.45, 0.38]} />
        <meshStandardMaterial color={book.color} roughness={0.5} />
      </mesh>
      {[0.8, -0.85].map((y) => (
        <mesh key={y} position={[-0.891, y, 0]}>
          <boxGeometry args={[0.006, 0.035, 0.34]} />
          <meshStandardMaterial
            color="#c5ab7d"
            metalness={0.6}
            roughness={0.3}
          />
        </mesh>
      ))}
    </group>
  );
}

function ContextGuard({ onFailure }: { onFailure: () => void }) {
  const { gl } = useThree();
  useEffect(() => {
    const canvas = gl.domElement;
    const lost = () => {
      if (canvas.isConnected) onFailure();
    };
    canvas.addEventListener("webglcontextlost", lost);
    return () => canvas.removeEventListener("webglcontextlost", lost);
  }, [gl, onFailure]);
  return null;
}

function FitBooks({ count }: { count: number }) {
  const { camera, size, invalidate } = useThree();
  useEffect(() => {
    if (!(camera instanceof THREE.PerspectiveCamera)) return;
    const halfWidth = (Math.max(1, count) - 1) * 1.075 + 1.25;
    const aspect = size.width / Math.max(1, size.height);
    camera.position.z = Math.max(
      6.8,
      halfWidth / (Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)) * aspect),
    );
    camera.lookAt(0, 0.05, 0);
    camera.updateProjectionMatrix();
    invalidate();
  }, [camera, count, size.width, size.height, invalidate]);
  return null;
}

export default function LibraryScene({
  books,
  selected,
  onSelect,
  reduced,
  onFailure,
  opening,
  dprCap,
}: {
  books: readonly Book[];
  selected: string;
  onSelect: (id: string) => void;
  reduced: boolean;
  onFailure: () => void;
  opening?: string;
  dprCap: number;
}) {
  return (
    <Canvas
      aria-hidden="true"
      shadows={{ type: THREE.PCFShadowMap }}
      dpr={[1, dprCap]}
      frameloop="demand"
      camera={{ position: [0, 0.9, 6.8], fov: 30 }}
      onCreated={({ gl }) => {
        gl.setClearColor("#10171c", 0);
      }}
    >
      <ContextGuard onFailure={onFailure} />
      <FitBooks count={Math.min(books.length, 3)} />
      <ambientLight intensity={0.95} />
      <directionalLight
        position={[-4, 7, 6]}
        intensity={2.5}
        color="#fff1da"
        castShadow
        shadow-mapSize={dprCap > 1.5 ? [2048, 2048] : [1024, 1024]}
        shadow-bias={-0.0002}
        shadow-normalBias={0.025}
      />
      <pointLight position={[4, 2, 3]} intensity={16} color="#a3d9c7" />
      <Suspense fallback={null}>
        {books.slice(0, 3).map((book, index) => (
          <Volume
            key={book.id}
            book={book}
            index={index}
            count={Math.min(books.length, 3)}
            active={book.id === selected}
            onSelect={() => onSelect(book.id)}
            reduced={reduced}
            opening={opening === book.id}
          />
        ))}
      </Suspense>
      <mesh
        receiveShadow
        rotation={[-Math.PI / 2, 0, 0]}
        position={[0, -1.3, 0]}
      >
        <planeGeometry args={[30, 30]} />
        <shadowMaterial opacity={0.24} />
      </mesh>
    </Canvas>
  );
}
