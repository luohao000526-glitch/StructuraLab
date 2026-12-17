"use client";
import { useEffect, useRef, useState } from "react";
import { LoaderCircle, RotateCcw, XCircle } from "lucide-react";
import { PluginContext } from "molstar/lib/mol-plugin/context";
import { DefaultPluginSpec } from "molstar/lib/mol-plugin/spec";
import { PluginConfig } from "molstar/lib/mol-plugin/config";
import { setSubtreeVisibility } from "molstar/lib/mol-plugin/behavior/static/state";
import { Structure, StructureElement, StructureProperties, Unit } from "molstar/lib/mol-model/structure";
import { OrderedSet } from "molstar/lib/mol-data/int";
import type { UnitIndex } from "molstar/lib/mol-model/structure/structure/element/element";
import { MolScriptBuilder as MS } from "molstar/lib/mol-script/language/builder";
import { Color } from "molstar/lib/mol-util/color";
import type { Camera as CameraType } from "molstar/lib/mol-canvas3d/camera";
import { MOLSTAR_VERSION, sha256, type ViewCamera } from "./view-state";
import { sameCamera } from "./view-render-utils";
import { scienceApi } from "./science-types";

type Pair = { mobile: { index: number }; reference: { index: number } };
export type ComparisonAppearance = { camera: ViewCamera; show_mobile: boolean; show_reference: boolean };
type SaveRequest = { projectId: string; taskId: string; pairIndex: number | null; onSaved: (id: string) => void };
type Active = { plugin: PluginContext; structure: Structure; mobileRef: string; referenceRef: string; capturing: boolean; cancelled: boolean; dispose: () => void };
function pairedLoci(structure: Structure, pair: Pair) {
  const groups: StructureElement.Loci["elements"][number][] = [];
  const loc = StructureElement.Location.create(structure);
  for (const unit of structure.units) {
    if (!Unit.isAtomic(unit)) continue;
    const indices: number[] = []; loc.unit = unit;
    for (let i = 0; i < unit.elements.length; i++) {
      loc.element = unit.elements[i]; const chain = StructureProperties.chain.label_asym_id(loc);
      if ((chain === "M" && StructureProperties.residue.label_seq_id(loc) === pair.mobile.index) || (chain === "R" && StructureProperties.residue.label_seq_id(loc) === pair.reference.index)) indices.push(i);
    }
    if (indices.length) groups.push({ unit, indices: OrderedSet.ofSortedArray(indices) as OrderedSet<UnitIndex> });
  }
  return StructureElement.Loci(structure, groups);
}

export default function AlignmentViewer({ resultId, expectedAtoms, expectedSha, pair, initial, save }: { resultId: string; expectedAtoms: number; expectedSha: string; pair: Pair | null; initial?: ComparisonAppearance; save?: SaveRequest }) {
  const host = useRef<HTMLDivElement>(null);
  const active = useRef<Active | null>(null);
  const [status, setStatus] = useState("loading");
  const [error, setError] = useState("");
  const [atomCount, setAtomCount] = useState(0);
  const [representationCount, setRepresentationCount] = useState(0);
  const [selectedCount, setSelectedCount] = useState(0);
  const [epoch, setEpoch] = useState(0);
  const [retry, setRetry] = useState(0);
  const [showMobile, setShowMobile] = useState(initial?.show_mobile ?? true);
  const [showReference, setShowReference] = useState(initial?.show_reference ?? true);
  const [title, setTitle] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const saveAbort = useRef<AbortController | null>(null);
  const latestPair = useRef(pair); latestPair.current = pair;
  const submitSave = async () => {
    const context = active.current;
    if (!save || !context || context.capturing || saveAbort.current || status !== "ready" || !title.trim() || (!showMobile && !showReference)) return;
    const request = new AbortController(); saveAbort.current = request;
    const lockedPair = pair;
    const plugin = context.plugin, canvas = plugin.canvas3d!, helper = plugin.helpers.viewportScreenshot;
    const current = () => active.current === context && !context.cancelled && !request.signal.aborted && latestPair.current === lockedPair;
    context.capturing = true; setSaving(true); setSaveError("");
    try {
      if (!helper) throw new Error("截图渲染器尚未就绪。");
      plugin.animationLoop.stop({ noDraw: true });
      const camera = JSON.parse(JSON.stringify(canvas.camera.getSnapshot())) as ViewCamera;
      canvas.camera.transition.inTransition = false;
      canvas.camera.setState(camera as unknown as Partial<CameraType.Snapshot>, 0); canvas.camera.update();
      plugin.managers.interactivity.lociHighlights.clearHighlights(); canvas.commit(true);
      helper.behaviors.values.next({ ...helper.values, resolution: { name: "custom", params: { width: 640, height: 480 } }, format: { name: "png", params: {} }, transparent: false, axes: { name: "off", params: {} } });
      helper.behaviors.cropParams.next({ ...helper.cropParams, auto: false }); helper.resetCrop();
      const uri = await helper.getImageDataUri();
      if (!current() || !sameCamera(canvas.camera.getSnapshot() as unknown as ViewCamera, camera)) throw new Error("截图期间镜头或配对发生变动，请重试。");
      if (!uri.startsWith("data:image/png;base64,")) throw new Error("截图不是 PNG。");
      const png = Uint8Array.from(atob(uri.slice(uri.indexOf(",") + 1)), x => x.charCodeAt(0));
      if (png.byteLength > 8 * 1024 * 1024) throw new Error("PNG 超过 8 MiB。");
      const digest = await sha256(png.buffer);
      if (!current()) throw new Error("比对来源发生变化，请重试。");
      const body = new FormData();
      body.set("state", JSON.stringify({ task_id: save.taskId, title: title.trim(), molstar_version: MOLSTAR_VERSION, camera, show_mobile: showMobile, show_reference: showReference, pair_index: save.pairIndex, image: { width: 640, height: 480, transparent: false, mime_type: "image/png", sha256: digest } }));
      body.set("image", new Blob([png], { type: "image/png" }), "derived-ca-overlay.png");
      const record = await scienceApi<{ id: string }>("/projects/" + encodeURIComponent(save.projectId) + "/lab-comparisons", { method: "POST", body, signal: request.signal });
      if (!request.signal.aborted && active.current === context) save.onSaved(record.id);
    } catch (reason) { if (!request.signal.aborted) setSaveError(reason instanceof Error ? reason.message : "比较场景保存失败。"); }
    finally {
      context.capturing = false; if (saveAbort.current === request) saveAbort.current = null;
      if (context.cancelled) context.dispose();
      else if (active.current === context) { plugin.animationLoop.start({ immediate: true }); setSaving(false); }
    }
  };
  useEffect(() => {
    if (!host.current) return;
    let cancelled = false; let finished = false; let disposed = false; let context: Active | undefined;
    const controller = new AbortController();
    const mount = document.createElement("div"); mount.className = "molstar-mount"; host.current.appendChild(mount);
    const plugin = new PluginContext({ ...DefaultPluginSpec(), config: [[PluginConfig.VolumeStreaming.Enabled, false], [PluginConfig.General.AllowMajorPerformanceCaveat, true]], layout: { initial: { isExpanded: false, showControls: false } } });
    void plugin.canvas3dInitialized.catch(() => undefined);
    const subscriptions: { unsubscribe: () => void }[] = []; let resize: ResizeObserver | undefined;
    const dispose = () => { if (disposed) return; disposed = true; subscriptions.forEach(item => item.unsubscribe()); resize?.disconnect(); plugin.dispose(); mount.remove(); };
    active.current = null; setStatus("loading"); setError(""); setAtomCount(0); setSelectedCount(0); setRepresentationCount(0); setSaveError(""); setSaving(false);
    void (async () => {
      try {
        await plugin.init(); if (cancelled) return;
        if (!await plugin.mountAsync(mount)) throw new Error("无法初始化 WebGL，请检查浏览器图形加速设置。");
        plugin.canvas3d?.setProps({ renderer: { backgroundColor: Color(0xf3f6fa) }, camera: { helper: { axes: { name: "off", params: {} } } } });
        resize = new ResizeObserver(() => plugin.handleResize()); resize.observe(mount);
        const response = await fetch(`/api/results/${resultId}/raw`, { signal: controller.signal, cache: "no-store" });
        if (!response.ok) throw new Error(`叠合坐标读取失败（${response.status}）`);
        const raw = await response.arrayBuffer(); if (cancelled) return;
        if (await sha256(raw) !== expectedSha) throw new Error("派生 Cα 坐标的 SHA-256 与比对记录不符。");
        const text = new TextDecoder("utf-8", { fatal: true }).decode(raw); if (cancelled) return;
        const data = await plugin.builders.data.rawData({ data: text, label: "Derived Cα alignment overlay" }); if (cancelled) return;
        const trajectory = await plugin.builders.structure.parseTrajectory(data, "mmcif"); if (cancelled) return;
        const model = await plugin.builders.structure.createModel(trajectory, { modelIndex: 0 }); if (cancelled) return;
        const structure = await plugin.builders.structure.createStructure(model, { name: "model", params: {} }); if (cancelled) return;
        if (!structure.obj || structure.obj.data.elementCount !== expectedAtoms) throw new Error("叠合坐标的 Cα 数与结果报告不一致，已停止显示。");
        const component = async (chain: string, color: number) => {
          const value = await plugin.builders.structure.tryCreateComponentFromExpression(structure, MS.struct.generator.atomGroups({ "chain-test": MS.core.rel.eq([MS.ammp("label_asym_id"), chain]) }), `alignment-${chain}`);
          if (!value?.obj?.data.elementCount) throw new Error(`叠合结果缺少 ${chain} 链。`);
          await plugin.builders.structure.representation.addRepresentation(value, { type: "backbone", color: "uniform", colorParams: { value: Color(color) } });
          await plugin.builders.structure.representation.addRepresentation(value, { type: "spacefill", typeParams: { sizeFactor: .18 }, color: "uniform", colorParams: { value: Color(color) } });
          return value.ref;
        };
        const mobileRef = await component("M", 0xe59a59); if (cancelled) return;
        const referenceRef = await component("R", 0x32998e); if (cancelled) return;
        context = { plugin, structure: structure.obj.data, mobileRef, referenceRef, capturing: false, cancelled: false, dispose };
        active.current = context;
        subscriptions.push(plugin.managers.structure.selection.events.changed.subscribe(() => { if (!cancelled) setSelectedCount(plugin.managers.structure.selection.elementCount()); }));
        let rendered = false;
        subscriptions.push(plugin.canvas3d!.didDraw.subscribe(() => {
          if (cancelled || rendered || !plugin.canvas3d?.reprCount.value) return;
          rendered = true; setRepresentationCount(plugin.canvas3d.reprCount.value); setStatus("ready"); setEpoch(value => value + 1);
        }));
        setAtomCount(structure.obj.data.elementCount);
        if (initial) {
          setSubtreeVisibility(plugin.state.data, mobileRef, !initial.show_mobile);
          setSubtreeVisibility(plugin.state.data, referenceRef, !initial.show_reference);
          plugin.handleResize();
          const canvas = plugin.canvas3d!;
          // Flush initial geometry/reset before applying the exact stored camera.
          canvas.commit(true);
          canvas.camera.transition.inTransition = false;
          canvas.camera.setState(initial.camera as unknown as Partial<CameraType.Snapshot>, 0);
          canvas.camera.update();
          if (!sameCamera(canvas.camera.getSnapshot() as unknown as ViewCamera, initial.camera)) throw new Error("无法恢复已保存的镜头，仍可查看 PNG。");
        } else { plugin.canvas3d?.requestCameraReset(); plugin.handleResize(); }
        plugin.canvas3d?.requestDraw();
      } catch (reason) { if (!cancelled) { setError(reason instanceof Error ? reason.message : "叠合显示失败"); setStatus("error"); } }
      finally { finished = true; if (cancelled) dispose(); }
    })();
    return () => {
      cancelled = true; controller.abort(); saveAbort.current?.abort(); saveAbort.current = null;
      if (context) context.cancelled = true;
      if (active.current === context) active.current = null;
      mount.style.display = "none"; if (finished && !context?.capturing) dispose();
    };
  }, [resultId, expectedAtoms, expectedSha, initial, retry]);
  useEffect(() => {
    const value = active.current; if (!value || status !== "ready") return;
    setSubtreeVisibility(value.plugin.state.data, value.mobileRef, !showMobile);
    setSubtreeVisibility(value.plugin.state.data, value.referenceRef, !showReference);
  }, [showMobile, showReference, status, epoch]);
  useEffect(() => {
    const value = active.current; if (!value || status !== "ready") return;
    value.plugin.managers.interactivity.lociSelects.deselectAll();
    if (!pair) { setSelectedCount(0); return; }
    const loci = pairedLoci(value.structure, pair);
    value.plugin.managers.structure.selection.fromLoci("set", loci, false);
    const count = value.plugin.managers.structure.selection.elementCount(); setSelectedCount(count);
    if (count && !initial) value.plugin.managers.camera.focusLoci(loci);
  }, [pair, status, epoch, initial]);
  return <div className="molstar-viewer alignment-viewer" aria-busy={saving}><fieldset className="viewer-toolbar" disabled={saving}><label className="water-toggle"><input type="checkbox" aria-label="显示参考结构" checked={showReference} onChange={event => setShowReference(event.target.checked)} /><i className="alignment-swatch reference" />参考 R</label><label className="water-toggle"><input type="checkbox" aria-label="显示移动结构" checked={showMobile} onChange={event => setShowMobile(event.target.checked)} /><i className="alignment-swatch mobile" />移动 M</label><span className="overlay-kind">Derived Cα trace</span><button className="icon-button" title="重置叠合视角" aria-label="重置叠合视角" onClick={() => active.current?.plugin.canvas3d?.requestCameraReset()}><RotateCcw size={16} /></button></fieldset>
    <div className="molstar-canvas-wrap"><div className="molstar-host" inert={saving} ref={host} data-testid="alignment-overlay-host" />{status === "loading" && <div className="viewer-overlay"><LoaderCircle className="spin" /><strong>读取已校验的叠合 Cα 坐标…</strong></div>}{status === "error" && <div className="viewer-overlay error"><XCircle /><strong>{error}</strong><button className="button" onClick={() => setRetry(value => value + 1)}>重新加载叠合</button></div>}<span className="viewer-watermark">Mol* · Derived Cα coordinates</span></div>
    <div className="viewer-status" data-testid="alignment-overlay-ready" data-ready={status === "ready"} data-atom-count={atomCount} data-representation-count={representationCount}><span>{status === "ready" ? "叠合已渲染" : status === "error" ? "渲染失败" : "加载中"} · Cα <strong>{atomCount}</strong></span><span>已选 Cα <strong data-testid="alignment-selected-atom-count">{selectedCount}</strong></span></div>
    {save && <form className="scene-save" onSubmit={event => { event.preventDefault(); void submitSave(); }}>
      <label>比较场景名称<input aria-label="比较场景名称" value={title} maxLength={120} placeholder="例如：参考与样品的叠合" onChange={event => setTitle(event.target.value)} disabled={saving} /></label>
      <button className="button" type="submit" disabled={saving || status !== "ready" || !title.trim() || (!showMobile && !showReference)}>{saving ? "正在保存…" : "保存比较场景"}</button>
      {saveError && <p className="inline-error" role="alert">{saveError}</p>}
    </form>}
  </div>;
}
