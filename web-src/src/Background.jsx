/* 科技感背景：Three.js 粒子网络 + 鼠标交互 + 光标光晕（移植自 particles.js，渲染逻辑原样保留） */
import { useEffect, useRef } from "react";

export function Background() {
  const canvasRef = useRef(null);
  const glowRef = useRef(null);

  useEffect(() => {
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const glow = glowRef.current;
    const pointer = { x: 0, y: 0 };
    const cleanups = [];

    if (!reduceMotion) {
      const onMove = e => {
        if (e.pointerType === "touch") return;
        pointer.x = (e.clientX / window.innerWidth) * 2 - 1;
        pointer.y = -(e.clientY / window.innerHeight) * 2 + 1;
        glow.style.setProperty("--cx", e.clientX + "px");
        glow.style.setProperty("--cy", e.clientY + "px");
        glow.classList.add("on");
      };
      const onLeave = () => { glow.classList.remove("on"); pointer.x = pointer.y = 0; };
      const onDown = e => {
        if (e.target.closest("button, input, select, textarea, label, a, summary, [role=button], .modal")) return;
        const ripple = document.createElement("span");
        ripple.className = "ripple";
        ripple.setAttribute("aria-hidden", "true");
        ripple.style.left = e.clientX + "px";
        ripple.style.top = e.clientY + "px";
        document.body.appendChild(ripple);
        setTimeout(() => ripple.remove(), 900);
      };
      window.addEventListener("pointermove", onMove, { passive: true });
      document.addEventListener("pointerleave", onLeave);
      window.addEventListener("pointerdown", onDown, { passive: true });
      cleanups.push(() => {
        window.removeEventListener("pointermove", onMove);
        document.removeEventListener("pointerleave", onLeave);
        window.removeEventListener("pointerdown", onDown);
      });
    }

    const canvas = canvasRef.current;
    if (!canvas || typeof THREE === "undefined") return () => cleanups.forEach(f => f());

    // ── 场景 ──
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(60, window.innerWidth / window.innerHeight, 1, 3000);
    camera.position.z = 620;

    let renderer;
    try {
      renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: "low-power" });
    } catch {
      return () => cleanups.forEach(f => f());
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.6));
    renderer.setSize(window.innerWidth, window.innerHeight);
    renderer.setClearColor(0x000000, 0);

    // ── 粒子参数 ──
    const COUNT = reduceMotion ? 90 : (window.innerWidth < 900 ? 160 : 280);
    const SPREAD_X = 1300, SPREAD_Y = 800, SPREAD_Z = 700, LINK_DIST = 170;

    const positions = new Float32Array(COUNT * 3);
    const velocities = new Float32Array(COUNT * 3);
    const colors = new Float32Array(COUNT * 3);

    const palette = [
      new THREE.Color(0x38bdf8), new THREE.Color(0xa78bfa),
      new THREE.Color(0x22d3ee), new THREE.Color(0x4ade80),
    ];

    for (let i = 0; i < COUNT; i++) {
      const i3 = i * 3;
      positions[i3] = (Math.random() - 0.5) * SPREAD_X;
      positions[i3 + 1] = (Math.random() - 0.5) * SPREAD_Y;
      positions[i3 + 2] = (Math.random() - 0.5) * SPREAD_Z;
      velocities[i3] = (Math.random() - 0.5) * 0.35;
      velocities[i3 + 1] = (Math.random() - 0.5) * 0.35;
      velocities[i3 + 2] = (Math.random() - 0.5) * 0.2;
      const c = palette[Math.floor(Math.random() * palette.length)];
      const dim = 0.35 + Math.random() * 0.5;
      colors[i3] = c.r * dim; colors[i3 + 1] = c.g * dim; colors[i3 + 2] = c.b * dim;
    }

    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    geo.setAttribute("color", new THREE.BufferAttribute(colors, 3));

    function makeDot() {
      const S = 64;
      const cv = document.createElement("canvas");
      cv.width = cv.height = S;
      const ctx = cv.getContext("2d");
      const g = ctx.createRadialGradient(S / 2, S / 2, 0, S / 2, S / 2, S / 2);
      g.addColorStop(0, "rgba(255,255,255,1)");
      g.addColorStop(0.35, "rgba(255,255,255,0.55)");
      g.addColorStop(1, "rgba(255,255,255,0)");
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, S, S);
      const tex = new THREE.Texture(cv);
      tex.needsUpdate = true;
      return tex;
    }

    const pMat = new THREE.PointsMaterial({
      size: 5.2, map: makeDot(), vertexColors: true, transparent: true,
      opacity: 0.85, sizeAttenuation: true, depthWrite: false, blending: THREE.AdditiveBlending,
    });
    const points = new THREE.Points(geo, pMat);
    scene.add(points);

    // ── 连线 ──
    const lineGeo = new THREE.BufferGeometry();
    const MAX_LINES = Math.floor(COUNT * 2.2);
    const linePos = new Float32Array(MAX_LINES * 6);
    const lineCol = new Float32Array(MAX_LINES * 6);
    lineGeo.setAttribute("position", new THREE.BufferAttribute(linePos, 3));
    lineGeo.setAttribute("color", new THREE.BufferAttribute(lineCol, 3));
    const lineMat = new THREE.LineBasicMaterial({
      vertexColors: true, transparent: true, opacity: 0.32,
      depthWrite: false, blending: THREE.AdditiveBlending,
    });
    const lines = new THREE.LineSegments(lineGeo, lineMat);
    scene.add(lines);

    const mouse = { x: 0, y: 0 };
    const clock = new THREE.Clock();
    let frameRequest = 0;
    let frame = 0;

    const onVis = () => {
      if (reduceMotion) return;
      if (document.hidden) cancelAnimationFrame(frameRequest);
      else { clock.getDelta(); frameRequest = requestAnimationFrame(tick); }
    };
    document.addEventListener("visibilitychange", onVis);

    function updateLines() {
      const p = geo.attributes.position.array;
      const c = geo.attributes.color.array;
      let n = 0;
      for (let i = 0; i < COUNT; i++) {
        const i3 = i * 3;
        for (let j = i + 1; j < COUNT; j++) {
          if (n >= MAX_LINES) break;
          const j3 = j * 3;
          const dx = p[i3] - p[j3];
          const dy = p[i3 + 1] - p[j3 + 1];
          const dz = p[i3 + 2] - p[j3 + 2];
          const d2 = dx * dx + dy * dy + dz * dz;
          if (d2 > LINK_DIST * LINK_DIST) continue;
          const k = n * 6;
          linePos[k] = p[i3]; linePos[k + 1] = p[i3 + 1]; linePos[k + 2] = p[i3 + 2];
          linePos[k + 3] = p[j3]; linePos[k + 4] = p[j3 + 1]; linePos[k + 5] = p[j3 + 2];
          const t = 1 - Math.sqrt(d2) / LINK_DIST;
          const a = t * t * 0.9;
          lineCol[k] = c[i3] * a; lineCol[k + 1] = c[i3 + 1] * a; lineCol[k + 2] = c[i3 + 2] * a;
          lineCol[k + 3] = c[j3] * a; lineCol[k + 4] = c[j3 + 1] * a; lineCol[k + 5] = c[j3 + 2] * a;
          n++;
        }
        if (n >= MAX_LINES) break;
      }
      for (let k = n * 6; k < MAX_LINES * 6; k++) { linePos[k] = 0; lineCol[k] = 0; }
      lineGeo.attributes.position.needsUpdate = true;
      lineGeo.attributes.color.needsUpdate = true;
      lineGeo.setDrawRange(0, n * 2);
    }

    function tick() {
      frame++;
      const dt = Math.min(clock.getDelta(), 0.05);
      mouse.x += (pointer.x - mouse.x) * 0.045;
      mouse.y += (pointer.y - mouse.y) * 0.045;
      camera.position.x = mouse.x * 46;
      camera.position.y = mouse.y * 30;
      camera.lookAt(0, 0, 0);
      const p = geo.attributes.position.array;
      for (let i = 0; i < COUNT; i++) {
        const i3 = i * 3;
        p[i3] += velocities[i3] * dt * 60;
        p[i3 + 1] += velocities[i3 + 1] * dt * 60;
        p[i3 + 2] += velocities[i3 + 2] * dt * 60;
        if (Math.abs(p[i3]) > SPREAD_X / 2) velocities[i3] *= -1;
        if (Math.abs(p[i3 + 1]) > SPREAD_Y / 2) velocities[i3 + 1] *= -1;
        if (Math.abs(p[i3 + 2]) > SPREAD_Z / 2) velocities[i3 + 2] *= -1;
      }
      geo.attributes.position.needsUpdate = true;
      if (frame % 2 === 0) updateLines();
      points.rotation.z += dt * 0.014;
      lines.rotation.z = points.rotation.z;
      renderer.render(scene, camera);
      frameRequest = requestAnimationFrame(tick);
    }

    let resizeTimer;
    const onResize = () => {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => {
        camera.aspect = window.innerWidth / window.innerHeight;
        camera.updateProjectionMatrix();
        renderer.setSize(window.innerWidth, window.innerHeight);
        renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.6));
        if (reduceMotion) renderer.render(scene, camera);
      }, 160);
    };
    window.addEventListener("resize", onResize, { passive: true });

    if (reduceMotion) { updateLines(); renderer.render(scene, camera); }
    else if (!document.hidden) tick();

    return () => {
      cleanups.forEach(f => f());
      document.removeEventListener("visibilitychange", onVis);
      window.removeEventListener("resize", onResize);
      cancelAnimationFrame(frameRequest);
      clearTimeout(resizeTimer);
      renderer.dispose();
    };
  }, []);

  return (
    <>
      <canvas id="bgParticles" className="bg-particles" aria-hidden="true" ref={canvasRef} />
      <div className="bg-grid" aria-hidden="true"></div>
      <div id="cursorGlow" className="cursor-glow" aria-hidden="true" ref={glowRef}></div>
    </>
  );
}
