"use client";

import { useEffect, useRef, useState } from "react";
import { LoaderCircle, RotateCcw, XCircle } from "lucide-react";
import { PluginContext } from "molstar/lib/mol-plugin/context";
import { DefaultPluginSpec } from "molstar/lib/mol-plugin/spec";
import { PluginConfig } from "molstar/lib/mol-plugin/config";
import { Structure, StructureElement, StructureProperties, Unit } from "molstar/lib/mol-model/structure";
import { OrderedSet } from "molstar/lib/mol-data/int";
import type { UnitIndex } from "molstar/lib/mol-model/structure/structure/element/element";
import { MolScriptBuilder as MS } from "molstar/lib/mol-script/language/builder";
import { Color } from "molstar/lib/mol-util/color";
import type { Navigate, Residue } from "./science-types";
import type { Camera as CameraType } from "molstar/lib/mol-canvas3d/camera";
import ViewExportPanel from "./view-export-panel";
import { assertViewSource, MOLSTAR_VERSION, parseViewState, sha256, validateCaptureOptions, VIEW_APP, VIEW_SCHEMA, type CaptureOptions, type ViewCamera, type ViewCapture, type ViewDisplay, type ViewRestore, type ViewSource, type ViewState } from "./view-state";
import { flattenSelection, sameCamera, sameIndices, selectionFromIndices } from "./view-render-utils";

type Props = { hideExport?: boolean; source: ViewSource; modelInfo: ViewState["model"]; chain: string | null; chainLabels?: string[]; chainKey: string | null; residue: Residue | null; onSelection: (count: number) => void; display: ViewDisplay; onDisplayChange: (value: ViewDisplay) => void; restoreRequest: ViewRestore | null; onRestore: (state: ViewState) => void; onLockChange: (value: boolean) => void; selectionRevision: number; navigate: Navigate };
type Active = { plugin: PluginContext; structure: Structure; fallback: boolean; operations: number; cancelled: boolean; dispose: () => void };

function matchingLoci(structure: Structure, chain: string | null, residue: Residue | null, chainLabels?: string[]) {
  const groups: StructureElement.Loci["elements"][number][] = [];
  const loc = StructureElement.Location.create(structure);
  const sameNumericId = (actual: number, source: string) => String(actual) === source || (source.trim() !== "" && Number.isFinite(Number(source)) && actual === Number(source));
  for (const unit of structure.units) {
    if (!Unit.isAtomic(unit)) continue;
    const indices: number[] = []; loc.unit = unit;
    for (let i = 0; i < unit.elements.length; i++) {
      loc.element = unit.elements[i];
      // Molstar falls back to label IDs for absent CIF author fields. Use that
      // fallback only to query the viewer; source/report identifiers remain intact.
      if (chain !== null && StructureProperties.chain.auth_asym_id(loc) !== chain && !(chain === "" && chainLabels?.includes(StructureProperties.chain.label_asym_id(loc)))) continue;
      if (residue && (
        (residue.auth_seq_id !== "" && !sameNumericId(StructureProperties.residue.auth_seq_id(loc), residue.auth_seq_id)) ||
        StructureProperties.residue.pdbx_PDB_ins_code(loc) !== residue.insertion_code ||
        (residue.label_comp_id ? StructureProperties.residue.label_comp_id(loc) : StructureProperties.residue.auth_comp_id(loc)) !== (residue.label_comp_id || residue.auth_comp_id || residue.comp_id) ||
        (residue.label_asym_id !== null && StructureProperties.chain.label_asym_id(loc) !== residue.label_asym_id) ||
        (residue.label_seq_id !== null && !sameNumericId(StructureProperties.residue.label_seq_id(loc), residue.label_seq_id))
      )) continue;
      // Repeated author IDs across PDB TER segments must not select unrelated
      // atoms. Compare source atom identity and coordinates in the unexpanded model.
      // PDB has author atom names only. Molstar may synthesize label names such
      // as N_1 after TER, so compare author names when no source label exists.
      if (residue && !residue.atoms.some(atom => (atom.label_atom_id || atom.auth_atom_id || atom.name) === (atom.label_atom_id ? StructureProperties.atom.label_atom_id(loc) : StructureProperties.atom.auth_atom_id(loc)) && atom.altloc === StructureProperties.atom.label_alt_id(loc) && Math.abs(atom.x - StructureProperties.atom.x(loc)) < .002 && Math.abs(atom.y - StructureProperties.atom.y(loc)) < .002 && Math.abs(atom.z - StructureProperties.atom.z(loc)) < .002)) continue;
      indices.push(i);
    }
    if (indices.length) groups.push({ unit, indices: OrderedSet.ofSortedArray(indices) as OrderedSet<UnitIndex> });
  }
  return StructureElement.Loci(structure, groups);
}

export default function MolstarViewer({ hideExport = false, source, modelInfo, chain, chainLabels, chainKey, residue, onSelection, display, onDisplayChange, restoreRequest, onRestore, onLockChange, selectionRevision, navigate }: Props) {
  const host = useRef<HTMLDivElement>(null); const active = useRef<Active | null>(null);
  const onSelectionRef = useRef(onSelection); onSelectionRef.current = onSelection;
  const onLockRef = useRef(onLockChange); onLockRef.current = onLockChange;
  const generation = useRef(0); const capturing = useRef(false); const appliedRestore = useRef(""); const override = useRef<string | null>(null);
  const [status, setStatus] = useState("loading"); const [error, setError] = useState(""); const [atomCount, setAtomCount] = useState(0); const [representationCount, setRepresentationCount] = useState(0);
  const [polymerFallback, setPolymerFallback] = useState(false); const [epoch, setEpoch] = useState(0); const [retry, setRetry] = useState(0); const [exporting, setExporting] = useState(false); const [restored, setRestored] = useState("");
  const { representation, color, waters, background } = display;
  const selectionSignature = JSON.stringify([chain, chainLabels, residue?.key || null, selectionRevision]);
  const signatureRef = useRef(selectionSignature); signatureRef.current = selectionSignature;
  const locked = exporting || status === "restoring";

  useEffect(() => {
    if (!host.current) return;
    generation.current++; let cancelled = false; let finished = false; let disposed = false; let context: Active | null = null;
    const pending = restoreRequest && appliedRestore.current !== restoreRequest.nonce ? restoreRequest : null;
    const abort = new AbortController(); const mount = document.createElement("div"); mount.className = "molstar-mount"; host.current.appendChild(mount);
    const plugin = new PluginContext({ ...DefaultPluginSpec(), config: [[PluginConfig.VolumeStreaming.Enabled, false], [PluginConfig.General.AllowMajorPerformanceCaveat, true]], layout: { initial: { isExpanded: false, showControls: false } } });
    let resize: ResizeObserver | undefined; let restoreTimer: ReturnType<typeof setTimeout> | undefined;
    const subscriptions: { unsubscribe: () => void }[] = [];
    const dispose = () => { if (disposed) return; disposed = true; subscriptions.forEach(item => item.unsubscribe()); resize?.disconnect(); if (restoreTimer) clearTimeout(restoreTimer); plugin.dispose(); mount.remove(); };
    setStatus(pending ? "restoring" : "loading"); setError(""); setAtomCount(0); setRepresentationCount(0); setPolymerFallback(false); setRestored(""); setExporting(false); onSelectionRef.current(0); onLockRef.current(!!pending); override.current = null; active.current = null;
    void (async () => {
      try {
        if (pending) { assertViewSource(pending.state, source); if (pending.state.model.id !== modelInfo.id || pending.state.model.index !== modelInfo.index) throw new Error("恢复模型与当前模型不一致。"); }
        await plugin.init(); if (cancelled) return;
        // Mol* reports failure both via the mount result and a readiness promise.
        // Consume that second rejection too; the user-facing error stays below.
        void plugin.canvas3dInitialized.catch(() => undefined);
        if (!await plugin.mountAsync(mount)) throw new Error("无法初始化 WebGL。可以继续查看链与残基和导出结构报告。");
        plugin.canvas3d?.setProps({ renderer: { backgroundColor: Color(Number.parseInt(background.slice(1), 16)) }, camera: { helper: { axes: { name: "off", params: {} } } } });
        resize = new ResizeObserver(() => plugin.handleResize()); resize.observe(mount);
        const response = await fetch(source.kind === "prepared" ? `/api/results/${source.result_id}/raw` : `/api/files/${source.file_id}/raw`, { signal: abort.signal, cache: "no-store" });
        if (!response.ok) throw new Error(`结构文件读取失败（${response.status}）`);
        const bytes = await response.arrayBuffer(); if (cancelled) return;
        if (await sha256(bytes) !== source.sha256) throw new Error("结构原始字节 SHA-256 与来源记录不一致，已停止渲染。");
        if (cancelled) return;
        const data = await plugin.builders.data.rawData({ data: new TextDecoder().decode(bytes), label: source.kind === "prepared" ? "Derived prepared structure" : "Local structure" }); if (cancelled) return;
        const trajectory = await plugin.builders.structure.parseTrajectory(data, source.format === "pdb" ? "pdb" : "mmcif"); if (cancelled) return;
        const model = await plugin.builders.structure.createModel(trajectory, { modelIndex: modelInfo.index }); if (cancelled) return;
        const structure = await plugin.builders.structure.createStructure(model, { name: "model", params: {} }); if (cancelled) return;
        if (!structure.obj?.data.elementCount) throw new Error("Mol* 未读取到可显示的原子。");
        if (structure.obj.data.elementCount !== modelInfo.atom_count) throw new Error("Mol* 模型原子数与已验证的解析报告不同，已停止显示。");
        let reps = 0; let usedPolymerFallback = false;
        if (representation === "cartoon") {
          const polymer = await plugin.builders.structure.tryCreateComponentStatic(structure, "polymer");
          if (polymer) { usedPolymerFallback = polymer.obj?.data.polymerResidueCount === 0; await plugin.builders.structure.representation.addRepresentation(polymer, { type: usedPolymerFallback ? "ball-and-stick" : "cartoon", color }); reps++; }
          const ligand = await plugin.builders.structure.tryCreateComponentStatic(structure, "ligand");
          if (ligand) { await plugin.builders.structure.representation.addRepresentation(ligand, { type: "ball-and-stick", color: "element-symbol" }); reps++; }
          const ion = await plugin.builders.structure.tryCreateComponentStatic(structure, "ion");
          if (ion) { await plugin.builders.structure.representation.addRepresentation(ion, { type: "spacefill", color: "element-symbol" }); reps++; }
          const branched = await plugin.builders.structure.tryCreateComponentStatic(structure, "branched");
          if (branched) { await plugin.builders.structure.representation.addRepresentation(branched, { type: "ball-and-stick", color }); reps++; }
          if (waters) { const water = await plugin.builders.structure.tryCreateComponentStatic(structure, "water"); if (water) { await plugin.builders.structure.representation.addRepresentation(water, { type: "ball-and-stick", color: "element-symbol" }); reps++; } }
        } else {
          const component = waters ? await plugin.builders.structure.tryCreateComponentStatic(structure, "all") : await plugin.builders.structure.tryCreateComponentFromExpression(structure, MS.struct.generator.atomGroups({ "entity-test": MS.core.rel.neq([MS.ammp("entityType"), "water"]) }), "non-water");
          if (component) { await plugin.builders.structure.representation.addRepresentation(component, { type: representation, color }); reps++; }
        }
        if (!reps) {
          const fallback = waters ? structure : await plugin.builders.structure.tryCreateComponentFromExpression(structure, MS.struct.generator.atomGroups({ "entity-test": MS.core.rel.neq([MS.ammp("entityType"), "water"]) }), "fallback-non-water");
          if (!fallback) throw new Error("当前显示条件下没有可见组分；若源结构仅含水，请开启“显示水”。");
          await plugin.builders.structure.representation.addRepresentation(fallback, { type: "ball-and-stick", color: "element-symbol" });
        }
        if (cancelled) return;
        if (pending && pending.state.display.polymer_fallback !== usedPolymerFallback) throw new Error("实际骨架回退状态与保存的视图不同，无法按此状态恢复。");
        setPolymerFallback(usedPolymerFallback); context = { plugin, structure: structure.obj.data, fallback: usedPolymerFallback, operations: 0, cancelled: false, dispose }; active.current = context;
        subscriptions.push(plugin.managers.structure.selection.events.changed.subscribe(() => { if (!cancelled) onSelectionRef.current(plugin.managers.structure.selection.elementCount()); }));
        let drawStage = 0; let completed = false; let observingDraw = false;
        const finish = () => { completed = true; if (restoreTimer) clearTimeout(restoreTimer); setRepresentationCount(plugin.canvas3d!.reprCount.value); setStatus("ready"); setEpoch(value => value + 1); onLockRef.current(false); };
        subscriptions.push(plugin.canvas3d!.didDraw.subscribe(() => {
          // didDraw is a BehaviorSubject: its initial replay is not a new frame.
          if (!observingDraw || cancelled || completed || !plugin.canvas3d?.reprCount.value) return;
          try {
            if (pending && drawStage === 0) {
              drawStage = 1;
              plugin.managers.interactivity.lociSelects.deselectAll();
              const loci = selectionFromIndices(context!.structure, pending.state.selection.atom_indices);
              plugin.managers.structure.selection.fromLoci("set", loci, false);
              if (plugin.managers.structure.selection.elementCount() !== pending.state.selection.count) throw new Error("恢复后的实际选择数量不一致。");
              override.current = signatureRef.current;
              plugin.canvas3d.camera.transition.inTransition = false;
              plugin.canvas3d.camera.setState(pending.state.camera as unknown as Partial<CameraType.Snapshot>, 0); plugin.canvas3d.camera.update(); plugin.canvas3d.requestDraw(); return;
            }
            if (pending) {
              if (!sameCamera(plugin.canvas3d.camera.getSnapshot() as unknown as ViewCamera, pending.state.camera)) throw new Error("镜头未能完整恢复，请重新读取源结构后重试。");
              appliedRestore.current = pending.nonce; setRestored(pending.state.capture_id);
            }
            finish();
          } catch (reason) { completed = true; setError(reason instanceof Error ? reason.message : "视图恢复失败。"); setStatus("error"); onLockRef.current(false); }
        }));
        observingDraw = true;
        if (pending) restoreTimer = setTimeout(() => { if (!cancelled && !completed) { completed = true; setError("恢复等待绘制超时，请重新加载。"); setStatus("error"); onLockRef.current(false); } }, 45000);
        setAtomCount(structure.obj.data.elementCount); plugin.canvas3d?.requestCameraReset({ durationMs: 0 }); plugin.handleResize(); plugin.canvas3d?.requestDraw();
      } catch (reason) { if (!cancelled) { setError(reason instanceof Error ? reason.message : "结构渲染失败"); setStatus("error"); onLockRef.current(false); } }
      finally { finished = true; if ((cancelled || !context) && !context?.operations) dispose(); }
    })();
    return () => { cancelled = true; generation.current++; abort.abort(); if (context) context.cancelled = true; if (active.current === context) active.current = null; mount.style.display = "none"; onLockRef.current(false); if (finished && !context?.operations) dispose(); };
  }, [source.project_id, source.file_id, source.result_id, source.sha256, source.format, modelInfo.id, modelInfo.index, modelInfo.atom_count, representation, color, waters, background, restoreRequest?.nonce, retry]);

  useEffect(() => {
    const value = active.current; if (!value || status !== "ready" || capturing.current) return;
    if (override.current === selectionSignature) return; override.current = null;
    value.plugin.managers.interactivity.lociSelects.deselectAll();
    if (chain === null && !residue) { onSelectionRef.current(0); return; }
    const loci = matchingLoci(value.structure, chain, residue, chainLabels); value.plugin.managers.structure.selection.fromLoci("set", loci, false);
    const count = value.plugin.managers.structure.selection.elementCount(); onSelectionRef.current(count); if (count) value.plugin.managers.camera.focusLoci(loci);
  }, [selectionSignature, epoch, status]);

  async function capture(options: CaptureOptions, signal: AbortSignal): Promise<ViewCapture> {
    const context = active.current; if (!context || status !== "ready" || capturing.current) throw new Error("当前结构尚未就绪或正在导出。");
    validateCaptureOptions(options); if (context.structure.elementCount > 100000) throw new Error("视图导出最多支持 100,000 个模型原子。");
    const token = generation.current; const current = () => !signal.aborted && !context.cancelled && active.current === context && token === generation.current;
    capturing.current = true; context.operations++; setExporting(true); onLockRef.current(true); if (host.current) host.current.inert = true;
    try {
      const plugin = context.plugin; const canvas = plugin.canvas3d!; const helper = plugin.helpers.viewportScreenshot;
      if (!helper) throw new Error("图像导出引擎未就绪。");
      plugin.animationLoop.stop({ noDraw: true });
      const camera = JSON.parse(JSON.stringify(canvas.camera.getSnapshot())) as ViewCamera;
      // v5.13.1 keeps an existing transition when setState is called with 0ms.
      // Cancel that transition before applying the exact currently visible snapshot.
      canvas.camera.transition.inTransition = false;
      canvas.camera.setState(camera as unknown as Partial<CameraType.Snapshot>, 0); canvas.camera.update();
      plugin.managers.interactivity.lociHighlights.clearHighlights(); canvas.commit(true);
      const atomIndices = flattenSelection(context.structure, plugin.managers.structure.selection.getLoci(context.structure));
      const expected = chain === null && !residue ? [] : flattenSelection(context.structure, matchingLoci(context.structure, chain, residue, chainLabels));
      const hintsMatch = sameIndices(atomIndices, expected);
      helper.behaviors.values.next({ ...helper.values, resolution: { name: "custom", params: { width: options.width, height: options.height } }, format: { name: "png", params: {} }, transparent: options.transparent, axes: { name: "off", params: {} } });
      helper.behaviors.cropParams.next({ ...helper.cropParams, auto: false }); helper.resetCrop();
      const dataUrl = await helper.getImageDataUri(); if (!current()) throw new Error("导出已取消或来源已改变。");
      if (!dataUrl.startsWith("data:image/png;base64,")) throw new Error("渲染器未返回 PNG。");
      const binary = atob(dataUrl.slice(dataUrl.indexOf(",") + 1)); if (binary.length > 8 * 1024 * 1024) throw new Error("PNG 超过 8 MiB，请缩小导出尺寸。");
      const bytes = Uint8Array.from(binary, value => value.charCodeAt(0)); const digest = await sha256(bytes.buffer); if (!current()) throw new Error("导出已取消或来源已改变。");
      if (!sameIndices(atomIndices, flattenSelection(context.structure, plugin.managers.structure.selection.getLoci(context.structure))) || !sameCamera(canvas.camera.getSnapshot() as unknown as ViewCamera, camera)) throw new Error("捕获过程中镜头或选择发生变化，请重新生成。");
      const state = parseViewState({ schema_version: VIEW_SCHEMA, app_version: VIEW_APP, molstar_version: MOLSTAR_VERSION, capture_id: crypto.randomUUID(), created_at: new Date().toISOString(), source: { ...source }, model: { ...modelInfo }, display: { ...display, polymer_fallback: context.fallback }, selection: { index_semantics: "molstar-5.13.1-atomic-unit-order", atom_indices: atomIndices, count: atomIndices.length, chain_key: hintsMatch ? chainKey : null, residue_key: hintsMatch ? residue?.key || null : null }, camera, image: { ...options, mime_type: "image/png", sha256: digest } });
      return { state, png: new Blob([bytes], { type: "image/png" }) };
    } finally {
      capturing.current = false; context.operations--;
      if (context.cancelled) { if (!context.operations) context.dispose(); }
      else { context.plugin.animationLoop.start({ immediate: true }); if (active.current === context) { setExporting(false); onLockRef.current(false); if (host.current) host.current.inert = false; } }
    }
  }
  return <div className="molstar-viewer" aria-busy={locked}>
    {polymerFallback && <p className="viewer-fallback-note" data-testid="molstar-polymer-fallback" role="status">当前聚合物未生成 cartoon 骨架，已用球棍显示其原子。</p>}
    <fieldset className="viewer-toolbar" disabled={locked}><label>表示<select aria-label="结构表示" value={representation} onChange={event => onDisplayChange({ ...display, representation: event.target.value as ViewDisplay["representation"] })}><option value="cartoon">Cartoon + ligands</option><option value="molecular-surface">Surface</option><option value="ball-and-stick">Ball & stick</option><option value="spacefill">Sphere</option></select></label><label>着色<select aria-label="结构着色" value={color} onChange={event => onDisplayChange({ ...display, color: event.target.value as ViewDisplay["color"] })}><option value="chain-id">按链</option><option value="element-symbol">按元素</option><option value="residue-name">按残基</option></select></label><label>背景<select aria-label="视图背景" value={background} onChange={event => onDisplayChange({ ...display, background: event.target.value as ViewDisplay["background"] })}><option value="#f3f6fa">浅灰</option><option value="#ffffff">白色</option><option value="#0b1220">深色</option></select></label><label className="water-toggle"><input type="checkbox" checked={waters} onChange={event => onDisplayChange({ ...display, waters: event.target.checked })} />显示水</label><button className="icon-button" title="重置视角" aria-label="重置视角" onClick={() => active.current?.plugin.canvas3d?.requestCameraReset()}><RotateCcw size={16} /></button></fieldset>
    <div className="molstar-canvas-wrap"><div ref={host} className="molstar-host" data-testid="molstar-host" inert={locked} />{(status === "loading" || status === "restoring") && <div className="viewer-overlay"><LoaderCircle className="spin" size={25} /><strong>{status === "restoring" ? "正在恢复模型、选择与镜头…" : "正在验证与渲染本地结构…"}</strong></div>}{exporting && <div className="viewer-capture-lock" aria-label="捕获期间视图已锁定" />}{status === "error" && <div className="viewer-overlay error" role="alert"><XCircle size={25} /><strong>{error}</strong><button className="button" onClick={() => setRetry(value => value + 1)}>重新加载</button></div>}<span className="viewer-watermark">Mol* <span>·</span> {source.kind === "prepared" ? "Derived coordinates" : "Local coordinates"}</span></div>
    <div className="viewer-status" data-testid="molstar-ready" data-ready={status === "ready"} data-atom-count={atomCount} data-representation-count={representationCount}><span>{status === "ready" ? "三维结构已渲染" : status === "error" ? "渲染失败" : "加载中"} <span>·</span> Mol* 模型原子 <strong data-testid="rendered-atom-count">{atomCount}</strong></span><small>拖动旋转 · 滚轮缩放 · 右键平移</small></div>
    {!hideExport && <ViewExportPanel source={source} modelId={modelInfo.id} ready={status === "ready"} locked={locked} capture={capture} restore={onRestore} restored={restored} restoreImage={restoreRequest?.state.image} navigate={navigate} />}
  </div>;
}
