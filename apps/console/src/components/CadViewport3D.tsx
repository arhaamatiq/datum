"use client";

import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { STLLoader } from "three/examples/jsm/loaders/STLLoader.js";
import {
  Box,
  Layers,
  Grid3X3,
  Scissors,
  AlertTriangle,
  RotateCcw,
} from "lucide-react";
import { useAppDispatch, useAppSelector } from "@/store/hooks";
import {
  setViewportMode,
  setExplodedFactor,
  toggleClipPlane,
  setClipPlaneOffset,
  setCameraPreset,
  toggleInterferenceHighlight,
  toggleGrid,
  resetViewport,
  ViewportMode,
  CameraPreset,
} from "@/store/viewportSlice";

interface CadViewport3DProps {
  baseRevisionId: string | null;
  candidateRevisionId: string | null;
  interferenceCount: number;
  volumeDeltaMm3: number;
  massDeltaKg: number;
  assemblyName: string;
}

interface MeshMetrics {
  sizeX: number;
  sizeY: number;
  sizeZ: number;
  triangles: number;
  source: string;
}

export default function CadViewport3D({
  baseRevisionId,
  candidateRevisionId,
  interferenceCount,
  volumeDeltaMm3,
  massDeltaKg,
  assemblyName,
}: CadViewport3DProps) {
  const dispatch = useAppDispatch();
  const vp = useAppSelector((s) => s.viewport);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const sceneRef = useRef<THREE.Scene | null>(null);
  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null);
  const controlsRef = useRef<OrbitControls | null>(null);
  const rendererRef = useRef<THREE.WebGLRenderer | null>(null);
  const baseMeshRef = useRef<THREE.Mesh | null>(null);
  const candMeshRef = useRef<THREE.Mesh | null>(null);
  const interferenceMeshRef = useRef<THREE.Mesh | null>(null);
  const gridRef = useRef<THREE.GridHelper | null>(null);
  const clipPlaneRef = useRef<THREE.Plane>(new THREE.Plane(new THREE.Vector3(0, -1, 0), 0));
  const modelRadiusRef = useRef<number>(80);

  const [loading, setLoading] = useState(false);
  const [webglError, setWebglError] = useState<string | null>(null);
  const [metrics, setMetrics] = useState<MeshMetrics | null>(null);

  // Initialize Three.js WebGL scene once
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false });
    } catch (err) {
      setWebglError(
        err instanceof Error ? err.message : "WebGL context unavailable"
      );
      return;
    }

    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(container.clientWidth || 640, container.clientHeight || 420);
    renderer.setClearColor(0x0b1017, 1);
    renderer.localClippingEnabled = true;
    container.innerHTML = "";
    container.appendChild(renderer.domElement);
    rendererRef.current = renderer;

    const scene = new THREE.Scene();
    sceneRef.current = scene;

    const camera = new THREE.PerspectiveCamera(
      40,
      (container.clientWidth || 640) / (container.clientHeight || 420),
      0.5,
      5000
    );
    camera.position.set(160, 125, 160);
    cameraRef.current = camera;

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.minDistance = 20;
    controls.maxDistance = 1200;
    controlsRef.current = controls;

    // Industrial CAD 3-point lighting
    const hemi = new THREE.HemisphereLight(0xdbeafe, 0x1e293b, 0.9);
    scene.add(hemi);

    const keyLight = new THREE.DirectionalLight(0xffffff, 1.35);
    keyLight.position.set(180, 260, 140);
    scene.add(keyLight);

    const rimLight = new THREE.DirectionalLight(0x38bdf8, 0.55);
    rimLight.position.set(-180, 120, -160);
    scene.add(rimLight);

    const grid = new THREE.GridHelper(320, 32, 0x334155, 0x1e293b);
    grid.position.y = -28;
    scene.add(grid);
    gridRef.current = grid;

    const axes = new THREE.AxesHelper(40);
    axes.position.set(-140, -27.5, -140);
    scene.add(axes);

    const ro = new ResizeObserver(() => {
      if (!container || !rendererRef.current || !cameraRef.current) return;
      const w = container.clientWidth || 640;
      const h = container.clientHeight || 420;
      cameraRef.current.aspect = w / h;
      cameraRef.current.updateProjectionMatrix();
      rendererRef.current.setSize(w, h);
    });
    ro.observe(container);

    let rafId = 0;
    const animate = () => {
      rafId = requestAnimationFrame(animate);
      if (interferenceMeshRef.current && interferenceMeshRef.current.visible) {
        const pulse = 0.28 + 0.22 * Math.sin(performance.now() * 0.006);
        const mat = interferenceMeshRef.current.material as THREE.MeshBasicMaterial;
        mat.opacity = pulse;
      }
      controls.update();
      renderer.render(scene, camera);
    };
    animate();

    return () => {
      cancelAnimationFrame(rafId);
      ro.disconnect();
      controls.dispose();
      renderer.dispose();
      sceneRef.current = null;
      rendererRef.current = null;
      cameraRef.current = null;
      controlsRef.current = null;
    };
  }, []);

  // Load real binary STL buffers for base & candidate revisions
  useEffect(() => {
    const scene = sceneRef.current;
    if (!scene || !candidateRevisionId) return;

    const ac = new AbortController();
    const loader = new STLLoader();
    setLoading(true);

    async function loadStl(revId: string): Promise<{
      geom: THREE.BufferGeometry;
      source: string;
    }> {
      const resp = await fetch(`/api/artifacts/${revId}`, { signal: ac.signal });
      if (!resp.ok) throw new Error(`STL fetch failed (${resp.status})`);
      const source = resp.headers.get("X-Artifact-Source") ?? "stl";
      const buf = await resp.arrayBuffer();
      const geom = loader.parse(buf);
      // Convert Z-up CAD coordinates to Y-up Three.js coordinates
      geom.rotateX(-Math.PI / 2);
      geom.computeVertexNormals();
      geom.computeBoundingBox();
      return { geom, source };
    }

    (async () => {
      try {
        const [candLoaded, baseLoaded] = await Promise.all([
          loadStl(candidateRevisionId),
          baseRevisionId && baseRevisionId !== candidateRevisionId
            ? loadStl(baseRevisionId)
            : Promise.resolve(null),
        ]);

        if (ac.signal.aborted || !sceneRef.current) return;

        // Clean up previous meshes
        for (const ref of [baseMeshRef, candMeshRef, interferenceMeshRef]) {
          if (ref.current) {
            scene.remove(ref.current);
            ref.current.geometry.dispose();
            const m = ref.current.material;
            if (Array.isArray(m)) m.forEach((mm) => mm.dispose());
            else m.dispose();
            ref.current = null;
          }
        }

        const candBox = candLoaded.geom.boundingBox ?? new THREE.Box3();
        const center = new THREE.Vector3();
        const size = new THREE.Vector3();
        candBox.getCenter(center);
        candBox.getSize(size);

        candLoaded.geom.translate(-center.x, -center.y, -center.z);
        if (baseLoaded) {
          baseLoaded.geom.translate(-center.x, -center.y, -center.z);
        }

        const radius = Math.max(size.x, size.y, size.z, 30);
        modelRadiusRef.current = radius;

        const candMat = new THREE.MeshStandardMaterial({
          color: 0x10b981,
          metalness: 0.42,
          roughness: 0.34,
          transparent: true,
          opacity: 0.9,
          side: THREE.DoubleSide,
        });
        const candMesh = new THREE.Mesh(candLoaded.geom, candMat);
        scene.add(candMesh);
        candMeshRef.current = candMesh;

        if (baseLoaded) {
          const baseMat = new THREE.MeshStandardMaterial({
            color: 0x38bdf8,
            metalness: 0.25,
            roughness: 0.5,
            transparent: true,
            opacity: 0.34,
            depthWrite: false,
            side: THREE.DoubleSide,
          });
          const baseMesh = new THREE.Mesh(baseLoaded.geom, baseMat);
          scene.add(baseMesh);
          baseMeshRef.current = baseMesh;
        }

        // Interference highlight volume indicator when validator reports clash > 0
        if (interferenceCount > 0) {
          const clashGeom = new THREE.BoxGeometry(
            size.x * 0.38,
            Math.max(8, size.y * 0.32),
            size.z * 0.28
          );
          const clashMat = new THREE.MeshBasicMaterial({
            color: 0xef4444,
            transparent: true,
            opacity: 0.35,
            wireframe: false,
            depthTest: false,
          });
          const clashMesh = new THREE.Mesh(clashGeom, clashMat);
          clashMesh.position.set(size.x * 0.14, size.y * 0.16, 0);
          scene.add(clashMesh);
          interferenceMeshRef.current = clashMesh;
        }

        const triCount = candLoaded.geom.attributes.position
          ? Math.round(candLoaded.geom.attributes.position.count / 3)
          : 0;
        setMetrics({
          sizeX: Number(size.x.toFixed(1)),
          sizeY: Number(size.y.toFixed(1)),
          sizeZ: Number(size.z.toFixed(1)),
          triangles: triCount,
          source: candLoaded.source,
        });

        if (gridRef.current) {
          gridRef.current.position.y = -size.y / 2 - 4;
        }

        setLoading(false);
      } catch (err) {
        if (!ac.signal.aborted) {
          console.error("[CadViewport3D] load error:", err);
          setLoading(false);
        }
      }
    })();

    return () => ac.abort();
  }, [baseRevisionId, candidateRevisionId, interferenceCount]);

  // Apply viewport mode, exploded offset, clipping plane, grid, and interference toggle
  useEffect(() => {
    const cand = candMeshRef.current;
    const base = baseMeshRef.current;
    const clash = interferenceMeshRef.current;
    const radius = modelRadiusRef.current;

    const activePlanes = vp.clipPlaneEnabled ? [clipPlaneRef.current] : [];
    clipPlaneRef.current.constant = vp.clipPlaneOffset * (radius * 0.55);

    if (cand) {
      const mat = cand.material as THREE.MeshStandardMaterial;
      mat.clippingPlanes = activePlanes;
      mat.wireframe = vp.mode === "wireframe";
      mat.transparent = vp.mode === "overlay_diff";
      mat.opacity = vp.mode === "overlay_diff" ? 0.86 : 1.0;
      mat.color.setHex(vp.mode === "after_only" ? 0x94a3b8 : 0x10b981);
      mat.needsUpdate = true;

      if (vp.mode === "side_by_side") {
        cand.position.set(radius * 0.65, vp.explodedFactor * 18, 0);
      } else {
        cand.position.set(0, vp.explodedFactor * 24, 0);
      }
    }

    if (base) {
      const mat = base.material as THREE.MeshStandardMaterial;
      mat.clippingPlanes = activePlanes;
      mat.wireframe = vp.mode === "wireframe";
      base.visible = vp.mode !== "after_only";

      if (vp.mode === "side_by_side") {
        base.position.set(-radius * 0.65, -vp.explodedFactor * 18, 0);
        mat.transparent = false;
        mat.opacity = 1.0;
        mat.depthWrite = true;
      } else {
        base.position.set(0, -vp.explodedFactor * 12, 0);
        mat.transparent = true;
        mat.opacity = vp.mode === "wireframe" ? 0.55 : 0.34;
        mat.depthWrite = false;
      }
      mat.needsUpdate = true;
    }

    if (clash) {
      clash.visible = interferenceCount > 0 && vp.showInterference;
    }

    if (gridRef.current) {
      gridRef.current.visible = vp.showGrid;
    }
  }, [vp, interferenceCount, metrics]);

  // Apply camera presets
  useEffect(() => {
    const camera = cameraRef.current;
    const controls = controlsRef.current;
    if (!camera || !controls) return;
    const d = Math.max(120, modelRadiusRef.current * 1.9);

    switch (vp.cameraPreset) {
      case "front":
        camera.position.set(0, d * 0.15, d);
        break;
      case "top":
        camera.position.set(0, d * 1.35, 0.01);
        break;
      case "right":
        camera.position.set(d, d * 0.15, 0);
        break;
      case "iso":
      default:
        camera.position.set(d * 0.85, d * 0.72, d * 0.85);
        break;
    }
    controls.target.set(0, 0, 0);
    controls.update();
  }, [vp.cameraPreset, vp.cameraTriggerSeq, metrics]);

  const modes: { id: ViewportMode; label: string }[] = [
    { id: "overlay_diff", label: "Overlay Diff" },
    { id: "side_by_side", label: "Side-by-Side" },
    { id: "wireframe", label: "Wireframe" },
    { id: "after_only", label: "Candidate Only" },
  ];

  const presets: { id: CameraPreset; label: string }[] = [
    { id: "iso", label: "ISO" },
    { id: "front", label: "FRONT" },
    { id: "top", label: "TOP" },
    { id: "right", label: "RIGHT" },
  ];

  return (
    <div className="flex flex-col rounded-lg border border-border-subtle bg-surface-1 overflow-hidden">
      {/* Viewport Controls Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border-subtle bg-surface-2 px-3 py-2 text-xs">
        <div className="flex items-center gap-1">
          <Box className="h-3.5 w-3.5 text-cyan-400 mr-1" />
          {modes.map((m) => (
            <button
              key={m.id}
              type="button"
              onClick={() => dispatch(setViewportMode(m.id))}
              className={`rounded px-2 py-1 font-medium transition ${
                vp.mode === m.id
                  ? "bg-cyan-500/20 text-cyan-300 border border-cyan-500/40"
                  : "text-slate-400 hover:text-slate-200 hover:bg-surface-3 border border-transparent"
              }`}
            >
              {m.label}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-1.5">
          <div className="flex items-center rounded border border-border-subtle bg-surface-1 p-0.5">
            {presets.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => dispatch(setCameraPreset(p.id))}
                className={`rounded px-1.5 py-0.5 font-mono text-[10px] transition ${
                  vp.cameraPreset === p.id
                    ? "bg-slate-700 text-white"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {p.label}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={() => dispatch(toggleClipPlane())}
            title="Toggle Section Clip Plane"
            className={`flex items-center gap-1 rounded border px-2 py-1 transition ${
              vp.clipPlaneEnabled
                ? "border-amber-500/40 bg-amber-500/15 text-amber-300"
                : "border-border-subtle text-slate-400 hover:text-slate-200"
            }`}
          >
            <Scissors className="h-3 w-3" />
            <span>Section</span>
          </button>

          <button
            type="button"
            onClick={() => dispatch(toggleInterferenceHighlight())}
            title="Toggle Interference Zone Highlight"
            className={`flex items-center gap-1 rounded border px-2 py-1 transition ${
              vp.showInterference && interferenceCount > 0
                ? "border-rose-500/50 bg-rose-500/15 text-rose-300"
                : "border-border-subtle text-slate-400 hover:text-slate-200"
            }`}
          >
            <AlertTriangle className="h-3 w-3" />
            <span>Clash ({interferenceCount})</span>
          </button>

          <button
            type="button"
            onClick={() => dispatch(toggleGrid())}
            title="Toggle Reference Grid"
            className={`rounded border p-1 transition ${
              vp.showGrid
                ? "border-border-strong text-slate-200 bg-surface-3"
                : "border-border-subtle text-slate-500"
            }`}
          >
            <Grid3X3 className="h-3.5 w-3.5" />
          </button>

          <button
            type="button"
            onClick={() => dispatch(resetViewport())}
            title="Reset Viewport"
            className="rounded border border-border-subtle p-1 text-slate-400 hover:text-slate-200"
          >
            <RotateCcw className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Interactive 3D Canvas */}
      <div className="relative h-[380px] w-full bg-[#0b1017]">
        <div ref={containerRef} className="h-full w-full" />

        {webglError && (
          <div className="absolute inset-0 flex items-center justify-center bg-surface-1/90 p-6 text-center text-sm text-slate-400">
            <div>
              <p className="font-medium text-slate-200">3D WebGL Fallback</p>
              <p className="mt-1 text-xs">{webglError}</p>
            </div>
          </div>
        )}

        {loading && (
          <div className="pointer-events-none absolute right-3 top-3 rounded border border-cyan-500/30 bg-surface-1/90 px-2.5 py-1 font-mono text-[11px] text-cyan-300">
            Loading B-Rep STL mesh...
          </div>
        )}

        {/* Legend Overlay */}
        <div className="pointer-events-none absolute left-3 top-3 flex flex-col gap-1.5 rounded border border-border-subtle bg-surface-1/85 px-2.5 py-2 text-[11px] backdrop-blur-sm">
          <div className="font-medium text-slate-200 truncate max-w-[230px]">
            {assemblyName}
          </div>
          <div className="flex items-center gap-3 text-[10px] font-mono">
            <span className="flex items-center gap-1.5 text-sky-300">
              <span className="h-2 w-2 rounded-full bg-sky-400/70" />
              Base
            </span>
            <span className="flex items-center gap-1.5 text-emerald-300">
              <span className="h-2 w-2 rounded-full bg-emerald-400" />
              Candidate
            </span>
            {interferenceCount > 0 && (
              <span className="flex items-center gap-1.5 text-rose-300">
                <span className="h-2 w-2 rounded-full bg-rose-500" />
                Interference
              </span>
            )}
          </div>
        </div>

        {/* Bounding-Box & Mass Delta HUD */}
        {metrics && (
          <div className="pointer-events-none absolute bottom-3 left-3 flex flex-wrap items-center gap-3 rounded border border-border-subtle bg-surface-1/85 px-3 py-1.5 font-mono text-[11px] text-slate-300 backdrop-blur-sm tabular-nums">
            <span>
              BBox: {metrics.sizeX} × {metrics.sizeY} × {metrics.sizeZ} mm
            </span>
            <span className="text-slate-600">|</span>
            <span>
              ΔVol:{" "}
              <span
                className={
                  volumeDeltaMm3 >= 0 ? "text-emerald-300" : "text-amber-300"
                }
              >
                {volumeDeltaMm3 >= 0 ? "+" : ""}
                {Math.round(volumeDeltaMm3).toLocaleString()} mm³
              </span>
            </span>
            <span className="text-slate-600">|</span>
            <span>
              ΔMass:{" "}
              <span
                className={
                  massDeltaKg >= 0 ? "text-emerald-300" : "text-amber-300"
                }
              >
                {massDeltaKg >= 0 ? "+" : ""}
                {massDeltaKg.toFixed(3)} kg
              </span>
            </span>
            <span className="text-slate-600">|</span>
            <span
              className={
                metrics.source === "occt-disk"
                  ? "text-emerald-300"
                  : "text-amber-300"
              }
            >
              {metrics.triangles.toLocaleString()} tris (
              {metrics.source === "occt-disk"
                ? "OCCT B-Rep STL"
                : "Synthetic Preview"}
              )
            </span>
          </div>
        )}
      </div>

      {/* Sliders Bar (Exploded Stackup & Section Clip Plane) */}
      <div className="flex flex-wrap items-center gap-5 border-t border-border-subtle bg-surface-2 px-3 py-2 text-xs text-slate-400">
        <label className="flex items-center gap-2">
          <Layers className="h-3.5 w-3.5 text-slate-400" />
          <span>Explode</span>
          <input
            type="range"
            min={0}
            max={1}
            step={0.05}
            value={vp.explodedFactor}
            onChange={(e) => dispatch(setExplodedFactor(Number(e.target.value)))}
            className="w-24 accent-cyan-400"
          />
          <span className="w-8 font-mono text-[11px] tabular-nums text-slate-300">
            {Math.round(vp.explodedFactor * 100)}%
          </span>
        </label>

        {vp.clipPlaneEnabled && (
          <label className="flex items-center gap-2">
            <Scissors className="h-3.5 w-3.5 text-amber-400" />
            <span>Section Plane</span>
            <input
              type="range"
              min={-1}
              max={1}
              step={0.05}
              value={vp.clipPlaneOffset}
              onChange={(e) =>
                dispatch(setClipPlaneOffset(Number(e.target.value)))
              }
              className="w-28 accent-amber-400"
            />
            <span className="w-10 font-mono text-[11px] tabular-nums text-amber-300">
              {vp.clipPlaneOffset.toFixed(2)}
            </span>
          </label>
        )}

        <div className="ml-auto font-mono text-[10px] text-slate-500">
          Drag to Orbit · Scroll to Zoom · Right-Drag to Pan
        </div>
      </div>
    </div>
  );
}
