import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { Canvas, useThree } from "@react-three/fiber";
import * as THREE from "three";
import gsap from "gsap";
import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js";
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
  ctx.fillStyle = "#07131330";
  ctx.fillRect(0, 0, 34, 1024);
  ctx.strokeStyle = "#dcc99588";
  ctx.lineWidth = 1.2;
  ctx.strokeRect(49, 49, 670, 926);
  // Original contour illustration: different titles seed different landscapes.
  const seed = Array.from(title).reduce(
    (sum, char) => sum + char.charCodeAt(0),
    0,
  );
  const sunX = 480 + (seed % 100);
  ctx.fillStyle = "#d6bd87";
  ctx.beginPath();
  ctx.arc(sunX, 490, 58, 0, Math.PI * 2);
  ctx.fill();
  for (let i = 0; i < 30; i++) {
    ctx.strokeStyle = `rgba(211,198,156,${0.12 + i / 115})`;
    ctx.beginPath();
    for (let x = 65; x <= 705; x += 5) {
      const y =
        620 +
        i * 7 +
        Math.sin(x * 0.008 + (seed % 5)) * 43 +
        Math.sin(x * 0.016 + i * 0.075) * 24;
      if (x === 65) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();
  }
  ctx.fillStyle = "#f2ebdd";
  ctx.textAlign = "left";
  ctx.font = "25px Georgia";
  ctx.fillText("THE UNWRITTEN WORLD", 90, 125);
  ctx.font = '68px "STSong", "SimSun", serif';
  const chars = Array.from(title);
  const label = chars.length > 24 ? chars.slice(0, 23).join("") + "…" : title;
  for (let i = 0; i < label.length; i += 8)
    ctx.fillText(label.slice(i, i + 8), 86, 245 + Math.floor(i / 8) * 94);
  ctx.font = "20px Georgia";
  ctx.fillStyle = "#d8c39f";
  ctx.fillText("I N K R E A L M", 90, 928);
  ctx.fillStyle = "#d8c39f88";
  ctx.fillRect(90, 875, 55, 2);
  for (let i = 0; i < 768; i += 4) {
    ctx.fillStyle = i % 8 === 0 ? "#ffffff03" : "#00000008";
    ctx.fillRect(i, 0, 1, 1024);
  }
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  return texture;
}

function paperEdges() {
  const canvas = document.createElement("canvas");
  canvas.width = 64;
  canvas.height = 256;
  const ctx = canvas.getContext("2d")!;
  ctx.fillStyle = "#ded7c3";
  ctx.fillRect(0, 0, 64, 256);
  for (let y = 0; y < 256; y += 3) {
    ctx.fillStyle = y % 2 ? "#c2b8a2" : "#f0eadb";
    ctx.fillRect(0, y, 64, 1);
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
  const paper = useMemo(paperEdges, []);
  const binding = useMemo(
    () => new RoundedBoxGeometry(1.72, 2.45, 0.075, 3, 0.028),
    [],
  );
  const pages = useMemo(
    () => new RoundedBoxGeometry(1.61, 2.31, 0.29, 2, 0.018),
    [],
  );
  const x = (index - (count - 1) / 2) * 2.1;
  useEffect(() => () => texture.dispose(), [texture]);
  useEffect(
    () => () => {
      paper.dispose();
      binding.dispose();
      pages.dispose();
    },
    [paper, binding, pages],
  );
  useEffect(() => {
    const target = group.current;
    if (!target) return;
    const timeline = gsap.timeline({ onUpdate: invalidate });
    timeline.to(
      target.position,
      {
        x: opening ? 0 : x,
        y: hover ? 0.08 : 0,
        z: opening ? 2.7 : active ? 0.35 : -0.22,
        duration: reduced ? 0 : 0.85,
        ease: "power4.out",
      },
      0,
    );
    timeline.to(
      target.rotation,
      {
        y: opening ? -0.08 : active ? -0.14 : x < 0 ? 0.24 : -0.32,
        z: 0,
        duration: reduced ? 0 : 0.85,
        ease: "power4.out",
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
        <mesh castShadow position={[0.86, 0, 0.15]} geometry={binding}>
          {[0, 1, 2, 3, 4, 5].map((face) => (
            <meshPhysicalMaterial
              key={face}
              attach={`material-${face}`}
              map={face === 4 ? texture : undefined}
              color={face === 4 ? "#ffffff" : book.color}
              roughness={0.57}
              metalness={0.12}
              clearcoat={0.22}
              clearcoatRoughness={0.65}
            />
          ))}
        </mesh>
      </group>
      <mesh castShadow position={[0, 0, -0.18]} geometry={binding}>
        <meshStandardMaterial color={book.color} />
      </mesh>
      <mesh castShadow geometry={pages}>
        <meshStandardMaterial map={paper} roughness={0.94} />
      </mesh>
      <mesh position={[-0.84, 0, -0.02]}>
        <boxGeometry args={[0.09, 2.45, 0.38]} />
        <meshStandardMaterial color={book.color} roughness={0.5} />
      </mesh>
      {[0.91, 0.86, -0.86, -0.91].map((y) => (
        <mesh key={y} position={[-0.891, y, 0]}>
          <boxGeometry args={[0.006, 0.013, 0.34]} />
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
  const visible = books.slice(0, 3);
  const focus = visible.find((book) => book.id === selected);
  const others = visible.filter((book) => book.id !== selected);
  const arranged =
    visible.length === 3 && focus ? [others[0], focus, others[1]] : visible;
  return (
    <Canvas
      aria-hidden="true"
      shadows={{ type: THREE.PCFShadowMap }}
      dpr={[1, dprCap]}
      frameloop="demand"
      camera={{ position: [0, 0.65, 6.8], fov: 30 }}
      onCreated={({ gl }) => {
        gl.setClearColor("#10171c", 0);
        gl.toneMapping = THREE.ACESFilmicToneMapping;
        gl.toneMappingExposure = 1.15;
      }}
    >
      <ContextGuard onFailure={onFailure} />
      <FitBooks count={Math.min(books.length, 3)} />
      <ambientLight intensity={0.65} />
      <hemisphereLight args={["#d8e4d2", "#172027", 1.1]} />
      <directionalLight
        position={[-3, 6, 5]}
        intensity={3}
        color="#fff2d7"
        castShadow
        shadow-mapSize={dprCap > 1.5 ? [2048, 2048] : [1024, 1024]}
        shadow-bias={-0.0002}
        shadow-normalBias={0.025}
      />
      <directionalLight position={[4, 2, -3]} intensity={2} color="#9cbcac" />
      <Suspense fallback={null}>
        {arranged.map((book, index) => (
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
        <shadowMaterial opacity={0.32} />
      </mesh>
    </Canvas>
  );
}
