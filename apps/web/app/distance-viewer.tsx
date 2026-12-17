"use client";
import { useEffect, useRef, useState } from "react";
import { Crosshair, LoaderCircle, RotateCcw } from "lucide-react";
import { PluginContext } from "molstar/lib/mol-plugin/context";
import { DefaultPluginSpec } from "molstar/lib/mol-plugin/spec";
import { PluginConfig } from "molstar/lib/mol-plugin/config";
import { Structure, StructureElement, StructureProperties, Unit } from "molstar/lib/mol-model/structure";
import { OrderedSet } from "molstar/lib/mol-data/int";
import type { UnitIndex } from "molstar/lib/mol-model/structure/structure/element/element";
import { Color } from "molstar/lib/mol-util/color";
import { MmcifFormat } from "molstar/lib/mol-model-formats/structure/mmcif";
import { createBasic } from "molstar/lib/mol-model-formats/structure/basic/schema";
import { sortAtomSite } from "molstar/lib/mol-model-formats/structure/basic/sort";
import { SyncRuntimeContext } from "molstar/lib/mol-task/execution/synchronous";
import { sha256 } from "./view-state";
import type { ScientificFile } from "./science-types";
import type { DistanceReport, SourceAtom } from "./iteration-types";

async function modelSourceIndices(structure: Structure, report: DistanceReport) {
  const format = structure.model.sourceData;
  if (!MmcifFormat.is(format)) throw new Error("无法读取该模型的原始 atom_site 映射。");
  const basic = createBasic(format.data.db, true);
  if (basic.ihm_model_list._rowCount) throw new Error("当前测距视图尚不支持整合模型的特殊编号；源坐标数值报告仍可下载。");
  const site = basic.atom_site; const modelColumn = site.pdbx_PDB_model_num;
  if (site._rowCount !== report.input.atom_count) throw new Error("Mol* 源原子表与文件记录总数不一致。");
  let start = 0; let ordinal = 0;
  while (start < site._rowCount) {
    let end = start + 1;
    while (end < site._rowCount && (!modelColumn.isDefined || modelColumn.areValuesEqual(start, end))) end++;
    if (ordinal === report.atom_a.model_index) {
      // Mol* shares atomicHierarchy across equivalent models, retaining an old
      // atomSourceIndex column. Rebuild the current frame's source permutation
      // from the same normalized source table and sorting routine as its parser.
      const sorted = await sortAtomSite(SyncRuntimeContext, site, start, end);
      if (end - start !== report.model.atom_count || sorted.sourceIndex.rowCount !== structure.elementCount) throw new Error("当前源模型与显示模型的行数不一致。");
      return Array.from({ length: sorted.sourceIndex.rowCount }, (_, index) => sorted.sourceIndex.value(index) + 1);
    }
    ordinal++; start = end;
  }
  throw new Error("原子源表中没有指定序号的模型。");
}
function exactAtom(structure: Structure, atom: SourceAtom, sourceIndices: number[]) {
  const groups: StructureElement.Loci["elements"][number][] = [];
  const loc = StructureElement.Location.create(structure);
  const sameId = (actual: number, expected: string) => String(actual) === expected || expected.trim() !== "" && Number.isFinite(Number(expected)) && actual === Number(expected);
  for (const unit of structure.units) {
    if (!Unit.isAtomic(unit)) continue;
    loc.unit = unit;
    for (let index = 0; index < unit.elements.length; index++) {
      loc.element = unit.elements[index];
      if (sourceIndices[loc.element] !== atom.source_atom_index) continue;
      // Source order identifies the record; coordinates only verify the match.
      const expectedName = atom.label_atom_id || atom.auth_atom_id || atom.name;
      const actualName = atom.label_atom_id ? StructureProperties.atom.label_atom_id(loc) : StructureProperties.atom.auth_atom_id(loc);
      const comp = atom.label_comp_id || atom.auth_comp_id || atom.comp_id;
      const actualComp = atom.label_comp_id ? StructureProperties.residue.label_comp_id(loc) : StructureProperties.residue.auth_comp_id(loc);
      if (actualName !== expectedName || actualComp !== comp || StructureProperties.atom.type_symbol(loc).toUpperCase() !== atom.element.toUpperCase() || StructureProperties.atom.label_alt_id(loc) !== atom.altloc || StructureProperties.residue.pdbx_PDB_ins_code(loc) !== atom.insertion_code ||
        (atom.auth_asym_id && StructureProperties.chain.auth_asym_id(loc) !== atom.auth_asym_id) ||
        (atom.label_asym_id !== null && StructureProperties.chain.label_asym_id(loc) !== atom.label_asym_id) ||
        (atom.auth_seq_id && !sameId(StructureProperties.residue.auth_seq_id(loc), atom.auth_seq_id)) ||
        (atom.label_seq_id !== null && !sameId(StructureProperties.residue.label_seq_id(loc), atom.label_seq_id))) throw new Error(`源原子 #${atom.source_atom_index} 的标识与 Mol* 不一致，已停止绘制测距线。`);
      for (const axis of ["x", "y", "z"] as const) {
        const actual = StructureProperties.atom[axis](loc); const expected = Math.fround(atom[axis]);
        if (!Number.isFinite(actual) || Math.abs(actual - expected) > Math.max(1e-5, Math.abs(expected) * 2 ** -22)) throw new Error(`源原子 #${atom.source_atom_index} 的坐标复核失败。`);
      }
      groups.push({ unit, indices: OrderedSet.ofSortedArray([index]) as OrderedSet<UnitIndex> });
    }
  }
  const loci = StructureElement.Loci(structure, groups);
  if (StructureElement.Loci.size(loci) !== 1) throw new Error(`源原子 #${atom.source_atom_index} 无法唯一映射到当前模型。`);
  return loci;
}

export default function DistanceViewer({ file, report }: { file: ScientificFile; report: DistanceReport }) {
  const host = useRef<HTMLDivElement>(null);
  const active = useRef<{ plugin: PluginContext; pair: StructureElement.Loci } | null>(null);
  const [ready, setReady] = useState(false); const [error, setError] = useState(""); const [retry, setRetry] = useState(0); const [count, setCount] = useState(0);
  useEffect(() => {
    if (!host.current) return;
    let cancelled = false; let finished = false; let disposed = false;
    let timer: ReturnType<typeof setTimeout> | undefined; let resize: ResizeObserver | undefined;
    const subscriptions: { unsubscribe: () => void }[] = []; const abort = new AbortController();
    const mount = document.createElement("div"); mount.className = "molstar-mount"; host.current.appendChild(mount);
    const plugin = new PluginContext({ ...DefaultPluginSpec(), config: [[PluginConfig.VolumeStreaming.Enabled, false], [PluginConfig.General.AllowMajorPerformanceCaveat, true]], layout: { initial: { isExpanded: false, showControls: false } } });
    const dispose = () => { if (disposed) return; disposed = true; if (timer) clearTimeout(timer); subscriptions.forEach(value => value.unsubscribe()); resize?.disconnect(); plugin.dispose(); mount.remove(); };
    setReady(false); setError(""); setCount(0); active.current = null;
    void (async () => {
      try {
        if (file.sha256 !== report.input.sha256 || report.atom_a.model_index !== report.atom_b.model_index || report.atom_a.model_id !== report.atom_b.model_id) throw new Error("测距结果的文件或模型身份不一致。");
        if (report.model?.viewer_compatible === false) throw new Error(report.model.viewer_unavailable_reason || "源模型不适合当前 Mol* 映射，保留数值结果但不绘制连线。");
        await plugin.init(); if (cancelled) return;
        if (!await plugin.mountAsync(mount)) throw new Error("无法建立测距 WebGL 画布，请检查图形加速。");
        plugin.canvas3d?.setProps({ renderer: { backgroundColor: Color(0x0b1220), selectStrength: 0 }, camera: { helper: { axes: { name: "off", params: {} } } } });
        resize = new ResizeObserver(() => plugin.handleResize()); resize.observe(mount);
        const response = await fetch(`/api/files/${file.id}/raw`, { signal: abort.signal, cache: "no-store" });
        if (!response.ok) throw new Error(`源结构读取失败（${response.status}）。`);
        const bytes = await response.arrayBuffer(); if (await sha256(bytes) !== report.input.sha256) throw new Error("源结构 SHA-256 与测距任务不一致。"); if (cancelled) return;
        const raw = await plugin.builders.data.rawData({ data: new TextDecoder().decode(bytes), label: file.name }); if (cancelled) return;
        const trajectory = await plugin.builders.structure.parseTrajectory(raw, file.format === "pdb" ? "pdb" : "mmcif"); if (cancelled) return;
        const model = await plugin.builders.structure.createModel(trajectory, { modelIndex: report.atom_a.model_index }); if (cancelled) return;
        const structure = await plugin.builders.structure.createStructure(model, { name: "model", params: {} }); if (cancelled) return;
        if (!structure.obj?.data.elementCount || structure.obj.data.elementCount !== report.model.atom_count) throw new Error("指定模型原子数与源目录不一致。");
        const sourceIndices = await modelSourceIndices(structure.obj.data, report); if (cancelled) return;
        const a = exactAtom(structure.obj.data, report.atom_a, sourceIndices); const b = exactAtom(structure.obj.data, report.atom_b, sourceIndices); const pair = StructureElement.Loci.union(a, b);
        if (StructureElement.Loci.size(pair) !== 2) throw new Error("两个源记录没有对应到两个独立原子。");
        const polymer = await plugin.builders.structure.tryCreateComponentStatic(structure, "polymer");
        if (polymer?.obj?.data.elementCount) await plugin.builders.structure.representation.addRepresentation(polymer, { type: polymer.obj.data.polymerResidueCount ? "cartoon" : "ball-and-stick", color: "uniform", colorParams: { value: Color(0x587f88) } });
        for (const [loci, name, color] of [[a, "A", 0x76d9bb], [b, "B", 0xe8be75]] as const) {
          const component = await plugin.builders.structure.tryCreateComponent(structure, { type: { name: "bundle", params: StructureElement.Bundle.fromLoci(loci) }, nullIfEmpty: true, label: `Source atom ${name}` }, `distance-${name}`);
          if (!component) throw new Error(`无法绘制原子 ${name}。`);
          await plugin.builders.structure.representation.addRepresentation(component, { type: "spacefill", color: "uniform", colorParams: { value: Color(color) }, typeParams: { sizeFactor: .45 } });
          await plugin.managers.structure.measurement.addLabel(loci, { visualParams: { customText: name, textColor: Color(color), textSize: 1.4 } });
          if (cancelled) return;
        }
        const distance = await plugin.managers.structure.measurement.addDistance(a, b, { customText: `${report.distance_angstrom.toFixed(3)} Å`, visualParams: { linesColor: Color(0xe8be75), textColor: Color(0xffffff), textSize: 1.2 } });
        if (!distance) throw new Error("测距线未能创建。"); if (cancelled) return;
        plugin.managers.structure.selection.fromLoci("set", pair, false);
        active.current = { plugin, pair };
        let observing = false; let focused = false; let complete = false;
        subscriptions.push(plugin.canvas3d!.didDraw.subscribe(() => {
          if (!observing || cancelled || complete || !plugin.canvas3d?.reprCount.value) return;
          if (!focused) { focused = true; plugin.managers.camera.focusLoci(pair, { minRadius: 7, extraRadius: 4, durationMs: 0 }); plugin.canvas3d.requestDraw(); return; }
          complete = true; if (timer) clearTimeout(timer); setCount(plugin.managers.structure.selection.elementCount()); setReady(true);
        }));
        observing = true;
        timer = setTimeout(() => { if (!cancelled && !complete) { complete = true; setError("测距画面等待绘制超时，请重新读取。"); } }, 20000);
        plugin.handleResize(); plugin.canvas3d?.requestCameraReset({ durationMs: 0 }); plugin.canvas3d?.requestDraw();
      } catch (reason) { if (!cancelled) setError(reason instanceof Error ? reason.message : "测距视图加载失败。"); }
      finally { finished = true; if (cancelled) dispose(); }
    })();
    return () => { cancelled = true; abort.abort(); active.current = null; mount.style.display = "none"; if (finished) dispose(); };
  }, [file.id, file.sha256, file.format, report, retry]);
  return <div className="distance-viewer"><div className="distance-viewer-toolbar"><span>独立测距视图 · 源模型 {report.atom_a.model_id}</span><button className="button" disabled={!ready} onClick={() => { const value = active.current; if (value) value.plugin.managers.camera.focusLoci(value.pair, { minRadius: 7, extraRadius: 4, durationMs: 0 }); }}><Crosshair size={14} />定位两个原子</button></div><div className="molstar-canvas-wrap"><div className="molstar-host" data-testid="distance-viewer-host" ref={host} />{!ready && !error && <div className="viewer-overlay"><LoaderCircle className="spin" /><p>核验源序号、身份与坐标，绘制测距…</p></div>}{error && <div className="viewer-overlay viewer-error" role="alert"><p>{error}</p><button className="button" onClick={() => setRetry(value => value + 1)}><RotateCcw size={14} />重新读取测距视图</button></div>}</div><div className="distance-viewer-readout" data-testid="distance-viewer-ready" data-ready={ready && !error} data-atom-count={count} data-atom-a-index={report.atom_a.source_atom_index} data-atom-b-index={report.atom_b.source_atom_index}><span>A · 青绿　B · 暖金</span><strong>已定位 {count} 个原子</strong><span>距离标签来自源坐标计算结果</span></div><p className="feature-note">此画布仅用于源原子定位与测距，不展开组装体、不做周期边界处理，不进入现有 PNG / 视图状态导出。距离不证明化学键或相互作用。</p></div>;
}
