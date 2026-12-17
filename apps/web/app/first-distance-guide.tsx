"use client";

import dynamic from "next/dynamic";
import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Check, Download, LoaderCircle, Ruler } from "lucide-react";
import { activeTaskStates, scienceApi, taskLabels, type Navigate, type StructureReport, type TaskRecord } from "./science-types";
import { type AtomOptions, type DistanceReport, type ProjectFile } from "./iteration-types";
import { defaultViewDisplay, type ViewSource } from "./view-state";
import DistanceResult, { readDistanceResult } from "./distance-result";

const MolecularView = dynamic(() => import("./molstar-viewer"), { ssr: false });
const digest = "23787562c427d7c1abe5420e86d5f1d0a6c7007dec1e8ce85645a6d69c32e8ba";
const steps = ["导入结构", "选择链和残基", "选择两个原子", "运行测距", "查看结果"];
type Progress = { step: number; fileId: string; chain: string; residue: string; a: number; b: number; taskId: string; attempt: string };
const initial: Progress = { step: 0, fileId: "", chain: "", residue: "", a: 0, b: 0, taskId: "", attempt: "first" };
const textError = (reason: unknown) => reason instanceof Error ? reason.message : "操作未完成，请重试。";

function readProgress(key: string): Progress {
  try {
    const saved = JSON.parse(sessionStorage.getItem(key) || "null");
    if (saved && Object.entries(initial).every(([field, value]) => typeof saved[field] === typeof value)
        && Number.isInteger(saved.step) && saved.step >= 0 && saved.step < steps.length) return saved;
  } catch { /* An unavailable or stale tab preference starts a fresh guide. */ }
  return initial;
}

// The same explicit click can be confirmed after a lost response or a reload,
// including when the browser cannot store progress.
async function requestKey(project: string, progress: Progress) {
  const value = [project, progress.fileId, progress.a, progress.b, progress.attempt].join("/");
  const bytes = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value)));
  bytes[6] = (bytes[6] & 15) | 0x80;
  bytes[8] = (bytes[8] & 63) | 0x80;
  const hex = Array.from(bytes.slice(0, 16), n => n.toString(16).padStart(2, "0")).join("");
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
}

type Props = { projectId: string; projectName: string; navigate: Navigate; onSaved: (file: ProjectFile) => void };

export default function FirstDistanceGuide({ projectId, projectName, navigate, onSaved }: Props) {
  const key = "structuralab.tutorial.1crn.v1." + projectId;
  const [progress, setProgress] = useState(() => readProgress(key));
  const [file, setFile] = useState<ProjectFile | null>(null);
  const [data, setData] = useState<{ structure: StructureReport; options: AtomOptions } | null>(null);
  const [task, setTask] = useState<TaskRecord | null>(null);
  const [result, setResult] = useState<DistanceReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const [display, setDisplay] = useState(() => defaultViewDisplay());
  const [selectedCount, setSelectedCount] = useState(0);
  const action = useRef<AbortController | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const lastStep = useRef(progress.step);
  useEffect(() => () => action.current?.abort(), []);
  useEffect(() => {
    if (lastStep.current !== progress.step) heading.current?.focus();
    lastStep.current = progress.step;
  }, [progress.step]);

  function advance(patch: Partial<Progress>) {
    const next = { ...progress, ...patch };
    setProgress(next);
    try { sessionStorage.setItem(key, JSON.stringify(next)); } catch { /* In-memory operation is supported. */ }
    setError("");
  }
  function resetPair(patch: Partial<Progress>) {
    setTask(null); setResult(null);
    advance({ taskId: "", attempt: "first", ...patch });
  }
  async function run(operation: (signal: AbortSignal) => Promise<void>) {
    if (action.current) return;
    const controller = new AbortController();
    action.current = controller; setBusy(true); setError("");
    try { await operation(controller.signal); }
    catch (reason) { if (!controller.signal.aborted) setError(textError(reason)); }
    finally { action.current = null; if (!controller.signal.aborted) setBusy(false); }
  }
  function checkFile(value: ProjectFile) {
    if (value.project_id !== projectId || value.format !== "cif" || value.sha256 !== digest) throw new Error("这份文件与当前项目的 1CRN 样例不匹配。请重新打开样例。");
  }

  useEffect(() => {
    if (!progress.fileId) return;
    const controller = new AbortController();
    const signal = controller.signal;
    setData(null); setFile(null); setError("");
    (async () => {
      const sample = await scienceApi<ProjectFile>(`/files/${progress.fileId}`, { signal });
      checkFile(sample);
      const [structure, options] = await Promise.all([
        scienceApi<StructureReport>(`/files/${sample.id}/structure`, { signal }),
        scienceApi<AtomOptions>(`/files/${sample.id}/atom-options?project_id=${projectId}`, { signal }),
      ]);
      if (structure.input_sha256 !== digest || structure.metadata.entry_id?.toUpperCase() !== "1CRN" ||
          options.schema_version !== 1 || options.input.sha256 !== digest || options.input.file_id !== sample.id)
        throw new Error("结构与原子目录校验失败，请重试读取。");
      if (!signal.aborted) { setFile(sample); setData({ structure, options }); }
    })().catch(reason => { if (!signal.aborted) setError(textError(reason)); });
    return () => controller.abort();
  }, [progress.fileId, projectId, retry]);

  const model = data?.structure.models[0];
  const chains = data?.structure.chains.filter(item => item.model_id === model?.model_id) || [];
  const chain = chains.find(item => item.key === progress.chain);
  const residues = data?.structure.residues.filter(item => chain && item.model_id === model?.model_id && item.auth_asym_id === chain.auth_asym_id) || [];
  const residue = residues.find(item => item.key === progress.residue) || null;
  const atoms = data?.options.atoms.filter(item => residue && item.model_id === residue.model_id &&
    item.auth_asym_id === residue.auth_asym_id && item.auth_seq_id === residue.auth_seq_id &&
    item.label_asym_id === residue.label_asym_id && item.label_seq_id === residue.label_seq_id &&
    item.insertion_code === residue.insertion_code && item.comp_id === residue.comp_id) || [];
  const a = atoms.find(atom => atom.source_atom_index === progress.a);
  const b = atoms.find(atom => atom.source_atom_index === progress.b);
  const pairReady = !!a && !!b && a !== b;
  const viewSource = useMemo<ViewSource | null>(() => file ? { kind: "original", project_id: projectId, file_id: file.id, task_id: null,
    result_id: null, sha256: digest, original_sha256: digest, name: file.name, format: "cif" } : null, [file, projectId]);
  const pairLabel = residue && a && b ? `${residue.auth_asym_id} 链 · ${residue.comp_id} ${residue.auth_seq_id} · ${a.name} → ${b.name}` : "";
  function checkTask(value: TaskRecord) {
    if (value.project_id !== projectId || value.file_id !== progress.fileId || value.input_sha256 !== digest || value.tool_id !== "atom_distance"
        || value.parameters.atom_a_index !== progress.a || value.parameters.atom_b_index !== progress.b || value.parameters.model_id !== model?.model_id)
      throw new Error("测距任务与当前文件或原子选择不一致。请返回上一步确认。");
  }

  useEffect(() => {
    if (!progress.taskId || !model) return;
    const controller = new AbortController();
    const signal = controller.signal;
    let timer: ReturnType<typeof setTimeout>;
    setError("");
    async function poll() {
      try {
        const record = await scienceApi<TaskRecord>(`/tasks/${progress.taskId}`, { signal });
        if (signal.aborted) return;
        checkTask(record); setTask(record);
        if (activeTaskStates.has(record.status)) timer = setTimeout(() => void poll(), 800);
        if (record.status === "completed" && progress.step === 4) {
          const artifact = record.results.find(item => item.name === "distance.json");
          if (!artifact) throw new Error("任务缺少测距报告。请查看运行记录。");
          const report = await readDistanceResult(artifact.id, digest, signal);
          if (report.parameters.atom_a_index !== progress.a || report.parameters.atom_b_index !== progress.b || report.parameters.model_id !== model?.model_id)
            throw new Error("结果原子与本次选区不一致。");
          if (!signal.aborted) setResult(report);
        }
      } catch (reason) { if (!signal.aborted) setError(textError(reason)); }
    }
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [projectId, progress.taskId, progress.fileId, progress.a, progress.b, progress.step, model?.model_id, retry]);

  function importSample() {
    void run(async signal => {
      const sample = await scienceApi<ProjectFile>(`/projects/${projectId}/samples/1crn`, { method: "POST", signal });
      if (signal.aborted) return;
      checkFile(sample); onSaved(sample); advance({ ...initial, step: 1, fileId: sample.id });
    });
  }
  function measure() {
    if (!file || !model || !pairReady) return;
    void run(async signal => {
      const id = await requestKey(projectId, progress);
      const record = await scienceApi<TaskRecord>("/tasks", { method: "POST", signal,
        headers: { "Content-Type": "application/json", "Idempotency-Key": id },
        body: JSON.stringify({ tool_id: "atom_distance", file_id: file.id,
          parameters: { model_id: model.model_id, atom_a_index: progress.a, atom_b_index: progress.b } }) });
      if (signal.aborted) return;
      checkTask(record); setTask(record); advance({ taskId: record.id });
      window.dispatchEvent(new CustomEvent("structuralab:task-created", { detail: { projectId, toolId: "atom_distance" } }));
    });
  }
  const ready = !!file && !!data;
  const back = () => advance({ step: Math.max(0, progress.step - 1) });
  return <div className="first-distance-guide">
    <ol className="tutorial-track" aria-label="1CRN 测距步骤">{steps.map((step, index) => <li key={step} aria-current={index === progress.step ? "step" : undefined} data-done={index < progress.step}>
      <span>{index < progress.step ? <Check size={14} aria-label="已完成" /> : index + 1}</span>{step}</li>)}</ol>
    <section className="panel tutorial-card" aria-labelledby="tutorial-step">
      <p className="tutorial-context">当前项目 · {projectName}</p>
      <h2 id="tutorial-step" tabIndex={-1} ref={heading}>第 {progress.step + 1} 步 · {steps[progress.step]}</h2>
      {progress.step === 0 && <><p>使用内置的 RCSB 样例 1CRN（Crambin）。点击后，完整 mmCIF 原件会保存到当前项目；这个项目再次导入会打开同一份样例。</p>
        <button className="button primary" disabled={busy} onClick={importSample}><Download size={16} />{busy ? "正在校验并导入…" : "导入 1CRN 样例"}</button></>}
      {progress.step > 0 && !ready && !error && <p role="status"><LoaderCircle className="spin" size={16} /> 正在读取并校验 1CRN 的模型和原子目录…</p>}
      {ready && model && progress.step === 1 && <><p><strong>{file.name}</strong> 已保存。模型 {model.model_id} 有 {model.atom_count} 个原子。从「作者链」选 A，再从「残基」选 THR 1。下方三维视图会高亮所选记录。</p>
        <div className="tutorial-fields"><label>作者链<select value={progress.chain} onChange={e => resetPair({ chain: e.target.value, residue: "", a: 0, b: 0 })}><option value="">选择作者链</option>{chains.map(item => <option key={item.key} value={item.key}>{item.auth_asym_id} 链</option>)}</select></label>
        <label>残基<select disabled={!chain} value={progress.residue} onChange={e => resetPair({ residue: e.target.value, a: 0, b: 0 })}><option value="">选择一个残基</option>{residues.map(item => <option key={item.key} value={item.key}>{item.comp_id} {item.auth_seq_id}{item.insertion_code}</option>)}</select></label></div>
        <p className="tutorial-feedback" role="status">{residue ? `已选 ${residue.auth_asym_id} 链 · ${residue.comp_id} ${residue.auth_seq_id}，源记录含 ${residue.atom_count} 个原子。` : chain ? "已选作者链，请继续选择残基。" : "请选择作者链。"}</p>
        <button className="button primary" disabled={!residue} onClick={() => advance({ step: 2 })}>下一步：选择两个原子 <ArrowRight size={15} /></button></>}
      {ready && progress.step === 2 && <><p>当前残基为 <strong>{residue?.auth_asym_id} 链 · {residue?.comp_id} {residue?.auth_seq_id}</strong>。试着将原子 A 选为 N（主链氮），将原子 B 选为 CA（α 碳）。下方高亮整个残基；结果页会单独标出两个测距原子。</p>
        <div className="tutorial-fields">{(["a", "b"] as const).map(side => <label key={side}>原子 {side.toUpperCase()}<select value={progress[side] || ""} onChange={e => resetPair({ [side]: Number(e.target.value) })}>
          <option value="">选择原子 {side.toUpperCase()}</option>{atoms.map(atom => <option key={atom.source_atom_index} value={atom.source_atom_index}>{atom.name} · {atom.element} · 源序号 {atom.source_atom_index}</option>)}</select></label>)}</div>
        <p className="tutorial-feedback" role="status">{a && b && a === b ? "两个选项指向同一原子。请给原子 B 选择另一条记录。" : pairReady ? `已选 ${a?.name} 和 ${b?.name}。下一步先核对，再提交。` : "需要两个不同的源原子记录。"}</p>
        <button className="button primary" disabled={!pairReady} onClick={() => advance({ step: 3 })}>下一步：核对测距 <ArrowRight size={15} /></button></>}
      {ready && progress.step === 3 && <><p><strong>{pairLabel}</strong></p><p>使用 {file.name} 模型 {model?.model_id} 的原始坐标计算直线距离，单位为 Å。点击「运行两原子测距」会在当前项目创建任务。</p>
        {!progress.taskId && <button className="button primary" disabled={busy || !pairReady} onClick={measure}><Ruler size={16} />{busy ? "正在提交测距…" : "运行两原子测距"}</button>}
        {progress.taskId && <><p className="tutorial-feedback" role="status">{task ? `任务状态：${taskLabels[task.status] || task.status}${task.error ? " · " + task.error : ""}` : "正在读取任务状态…"}</p>
          {task?.status === "completed" ? <button className="button primary" onClick={() => advance({ step: 4 })}>查看测距结果 <ArrowRight size={15} /></button> :
          task && !activeTaskStates.has(task.status) ? <button className="button" onClick={() => { setTask(null); setResult(null); advance({ taskId: "", attempt: crypto.randomUUID() }); }}>准备重新运行</button> : null}</>}</>}
      {ready && progress.step === 4 && <><p>{result ? `已读回任务结果：${pairLabel}，距离为 ${result.distance_angstrom.toFixed(4)} Å。` : "正在读取已保存的测距报告…"} 下方可以查看两个原子的源坐标与三维连线。</p>
        {result && <button className="button" onClick={() => navigate("workflow", { fileId: file.id, taskId: progress.taskId })}>打开此任务的运行记录 <ArrowRight size={15} /></button>}</>}
      {error && <div className="inline-error" role="alert">{error}{progress.step > 0 && <button className="text-button" onClick={() => setRetry(n => n + 1)}>重新读取</button>}</div>}
      {progress.step > 0 && <button className="text-button tutorial-back" disabled={busy} onClick={back}><ArrowLeft size={14} />上一步</button>}
    </section>
    {ready && model && viewSource && [1, 2].includes(progress.step) && <section className="panel tutorial-preview" aria-label="当前样例选区">
      <div className="section-heading"><h2>1CRN · {residue ? "残基选区" : "三维选区"}</h2><span>{residue ? "当前残基高亮" : chain ? "当前链高亮" : "已选"} {selectedCount} 个原子</span></div>
      <MolecularView hideExport source={viewSource} modelInfo={{ id: model.model_id, index: model.index, atom_count: model.atom_count }} chain={chain?.auth_asym_id ?? null}
        chainLabels={chain?.label_asym_ids} chainKey={chain?.key ?? null} residue={residue} onSelection={setSelectedCount}
        display={display} onDisplayChange={setDisplay} restoreRequest={null} onRestore={() => {}} onLockChange={() => {}} selectionRevision={0} navigate={navigate} />
    </section>}
    {progress.step === 4 && file && result && <DistanceResult report={result} taskId={progress.taskId} fileId={file.id} historyFile={file} />}
  </div>;
}
