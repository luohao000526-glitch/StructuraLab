"use client";
import dynamic from "next/dynamic";
import { LoaderCircle } from "lucide-react";
import { scienceApi, type ScientificFile } from "./science-types";
import { atomName, type DistanceReport } from "./iteration-types";
import { atomOccupancy } from "./atom-occupancy";
const DistanceViewer = dynamic(() => import("./distance-viewer"), { ssr: false, loading: () => <div className="empty"><LoaderCircle className="spin" /><p>加载独立测距查看器…</p></div> });

export async function readDistanceResult(id: string, expectedSha: string, signal: AbortSignal) {
  const value = await scienceApi<DistanceReport>(`/results/${id}/raw`, { signal });
  if (value.schema_version !== 1 || value.input.sha256 !== expectedSha || !Number.isFinite(value.distance_angstrom) || value.distance_angstrom < 0 || value.atom_a.source_atom_index === value.atom_b.source_atom_index || value.parameters.atom_a_index !== value.atom_a.source_atom_index || value.parameters.atom_b_index !== value.atom_b.source_atom_index || value.atom_a.model_id !== value.parameters.model_id || value.atom_b.model_id !== value.parameters.model_id) throw new Error("测距报告的输入、原子记录或数值不一致。");
  return value;
}

export default function DistanceResult({report, taskId, fileId, historyFile}: {report: DistanceReport; taskId: string; fileId: string; historyFile?: ScientificFile}) {
  return <section className="distance-result" data-testid="distance-result" data-task-id={taskId}><div className="distance-result-heading"><div><h2>两原子源坐标距离</h2><p>{historyFile?.name || fileId} · Model {report.parameters.model_id}</p></div><strong className="distance-value" data-testid="distance-value" data-distance={report.distance_angstrom}>{report.distance_angstrom.toFixed(4)} <small>Å</small></strong></div><div className="distance-endpoints">{([report.atom_a, report.atom_b]).map((atom, index) => <div key={index}><span>原子 {index === 0 ? "A" : "B"}</span><strong>{atomName(atom)}</strong><p>label {atom.label_asym_id ?? "∅"}:{atom.label_seq_id ?? "∅"} · segment {atom.segment_index} · {atomOccupancy(atom.occupancy)}</p><code>({atom.x}, {atom.y}, {atom.z}) Å</code><small>{atom.source_row_kind} {atom.source_row} · serial {atom.serial ?? "∅"}</small></div>)}</div><p className="feature-note">Δ(B − A)：({report.delta.x.toFixed(4)}, {report.delta.y.toFixed(4)}, {report.delta.z.toFixed(4)}) Å。展示数值经过舍入，完整精度与原始坐标 token 保留在结果文件中。</p>{historyFile ? <DistanceViewer key={taskId} file={historyFile} report={report} /> : <div className="inline-error" role="alert">当前项目找不到该任务的源文件，保留历史报告但不能打开三维定位。</div>}{!!report.warnings.length && <div className="science-warnings"><h3>方法提示</h3>{report.warnings.map((warning, index) => <p key={index}>{warning}</p>)}</div>}<details className="provenance-details"><summary>测距方法与来源记录</summary><pre>{JSON.stringify({ method: report.method, model: report.model, input: report.input, limitations: report.limitations, source_warnings: report.source_warnings }, null, 2)}</pre></details></section>;
}
