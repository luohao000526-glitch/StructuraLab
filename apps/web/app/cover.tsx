"use client";

import { useEffect, useRef, useState } from "react";
import { trace, atomCount, resolution } from "./crambin.json";
import { APP_VERSION } from "./app-version";

const STORAGE_KEY = "structuralab.cover.seen";
const start = { yaw: 0.6, pitch: 0.28 };

// Trace is chain A, centred on its centroid. test_release_r7 verifies every point against 1CRN.cif.
function Plate({ enter }: { enter: () => void }) {
  const svg = useRef<SVGSVGElement>(null);
  const pose = useRef({ ...start });
  const drag = useRef<{ x: number; y: number; id: number; yaw: number; pitch: number; moved: boolean } | null>(null);
  const paint = useRef<() => void>(() => {});
  const [playing, setPlaying] = useState(false);

  useEffect(() => {
    const query = matchMedia("(prefers-reduced-motion: reduce)");
    const apply = () => setPlaying(!query.matches && document.documentElement.dataset.motion !== "quiet");
    apply();
    query.addEventListener("change", apply);
    return () => query.removeEventListener("change", apply);
  }, []);

  useEffect(() => {
    const root = svg.current!;
    const dots = root.querySelectorAll<SVGCircleElement>(".cover-residue");
    const line = root.querySelector(".cover-backbone")!;
    const ends = root.querySelectorAll(".cover-termini circle");
    const update = () => {
      const {yaw, pitch} = pose.current;
      const cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
      let path = "";
      trace.forEach(([x,y,z],i) => {
        const rz = z*cy-x*sy;
        const a = ((x*cy+z*sy)*12).toFixed(2), b = ((rz*sp-y*cp)*12).toFixed(2);
        const depth = (y*sp+rz*cp+16)/32;
        path += (i ? "L" : "M") + a + " " + b;
        const move = `translate(${a} ${b})`;
        dots[i].setAttribute("transform", move);
        dots[i].setAttribute("r", (2.7+3.6*depth).toFixed(2));
        dots[i].style.opacity = (0.36+0.64*depth).toFixed(2);
        if (i === 0 || i === trace.length-1) ends[i ? 1 : 0].setAttribute("transform", move);
      });
      line.setAttribute("d", path);
    };
    paint.current = update;
    update();
    if (!playing) return;
    let frame = 0, last = 0;
    function tick(now: number) {
      const dt = now-last;
      if (dt >= 1000/24 && !drag.current) {
        pose.current.yaw += Math.min(65,dt)*0.00011;
        update();
        last = now;
      }
      frame = requestAnimationFrame(tick);
    }
    function refresh() {
      cancelAnimationFrame(frame);
      if (!document.hidden) frame = requestAnimationFrame(tick);
    }
    refresh();
    document.addEventListener("visibilitychange", refresh);
    return () => { cancelAnimationFrame(frame); document.removeEventListener("visibilitychange", refresh); };
  }, [playing]);

  function finish(event: React.PointerEvent<SVGSVGElement>) {
    const d = drag.current;
    if (!d || event.pointerId !== d.id) return;
    drag.current = null;
    if (event.type === "pointerup" && !d.moved && Math.hypot(event.clientX-d.x, event.clientY-d.y) < 6) enter();
  }

  return <figure className="cover-figure">
    <svg ref={svg} className="cover-plate" viewBox="-260 -200 520 400" role="img" aria-label="1CRN 蛋白质主链的三维投影，可拖动旋转"
      onPointerDown={event => {
        if (!event.isPrimary || event.button !== 0 || drag.current) return;
        drag.current = { ...pose.current, x:event.clientX, y:event.clientY, id:event.pointerId, moved:false };
        event.currentTarget.setPointerCapture(event.pointerId);
      }}
      onPointerMove={event => {
        const d = drag.current;
        if (!d || d.id !== event.pointerId) return;
        const dx = event.clientX-d.x, dy = event.clientY-d.y;
        d.moved ||= Math.hypot(dx,dy) >= 6;
        pose.current = { yaw:d.yaw+dx*0.0085, pitch:Math.max(-1.5,Math.min(1.5,d.pitch+dy*0.0085)) };
        paint.current();
      }} onPointerUp={finish} onLostPointerCapture={finish} onPointerCancel={finish}>
      <g className="cover-grid" aria-hidden="true"><path d="M-260 0H260 M0 -200V200" strokeDasharray="2 7" /><circle r="168" strokeDasharray="2 7" /></g>
      <path className="cover-backbone" />
      {trace.map((_,i) => <circle key={i} className="cover-residue" />)}
      <g className="cover-termini" aria-hidden="true"><circle r="5.4" className="cover-nterm"/><circle r="5.4" className="cover-cterm"/></g>
    </svg>
    <figcaption><span>Cα 正交投影 · THR 1 → ASN 46</span><span>
      <button type="button" onClick={() => setPlaying(value => !value)}>{playing ? "暂停旋转" : "开始旋转"}</button>
      <button type="button" onClick={() => { pose.current = { ...start }; paint.current(); }}>复位</button>
    </span></figcaption>
  </figure>;
}

export default function Cover({ onEnter }: { onEnter: (guide?: boolean) => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    node.querySelector<HTMLButtonElement>(".cover-enter")?.focus({preventScroll:true});
    node.scrollTop = 0;
    return () => node.close();
  }, []);
  function leave(guide = false) {
    try { localStorage.setItem(STORAGE_KEY, "1"); } catch { /* Optional preference */ }
    onEnter(guide);
  }
  return <dialog className="cover" ref={dialog} data-testid="cover" aria-label="StructuraLab 封面"
    onCancel={event => { event.preventDefault(); leave(); }}>
    <div className="cover-sheet">
      <header className="cover-masthead">
        <span className="cover-folio">Desktop {APP_VERSION}</span>
        <span className="cover-rule" aria-hidden="true" />
        <span className="cover-folio">Structure workstation</span>
      </header>

      <div className="cover-body">
        <div className="cover-text">
          <p className="cover-kicker" lang="en">Crambin · 1CRN · chain A</p>
          <h1 className="cover-title" lang="en">StructuraLab</h1>
          <p className="cover-lede">查看三维结构、测量原子距离、比对序列。<br />分析和项目文件都留在本机。</p>
          <dl className="cover-facts">
            <div><dt>残基</dt><dd>{trace.length}</dd></div>
            <div><dt>原子</dt><dd>{atomCount}</dd></div>
            <div><dt>分辨率</dt><dd>{resolution.toFixed(2)} Å</dd></div>
          </dl>
        </div>

        <Plate enter={() => leave()} />
      </div>
      <footer className="cover-foot">
        <button className="cover-enter" data-testid="cover-enter" onClick={() => leave()}>
          进入工作台 <span className="cover-enter-hint" aria-hidden="true">Enter</span>
        </button>
        <button className="text-button" onClick={() => leave(true)}>跟做 1CRN 测距教程 →</button>
        <p className="cover-note">拖动图形旋转 · 单击图形进入</p>
      </footer>
    </div>
  </dialog>;
}

export function shouldShowCover(): boolean {
  try { return localStorage.getItem(STORAGE_KEY) !== "1"; } catch { return true; }
}
