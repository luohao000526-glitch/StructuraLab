"use client";
import { useEffect, useRef, useState } from "react";
import { LoaderCircle, Play, ShieldCheck } from "lucide-react";
import FeatureDialog from "./feature-dialog";
import PreparationForm from "./preparation-form";
import AtomPairForm, { validAtomPair } from "./atom-pair-form";
import { FeatureApiError, featureApi, type AtomOptions, type DistanceParameters, type ReuseDraft, type ReusedTask } from "./iteration-types";
import { toolLabels, type StructureReport, type TaskInput } from "./science-types";
import type { PreparationOptions, PreparationParameters } from "./preparation-types";
import { assertReuseResponse, clearPending, definiteFailure, PendingStorageError, readPending, writePending, type PendingReuse, type PendingScope } from "./pending-operation";

type Context = { draft: ReuseDraft; preparation?: PreparationOptions; atoms?: AtomOptions; mobile?: StructureReport; reference?: StructureReport };
type Params = Record<string, unknown>;
const basic = new Set(["structure_summary", "residue_mapping", "sequence_summary"]);
function valid(context: Context, parameters: Params) {
  const tool = context.draft.tool_id;
  if (basic.has(tool)) return Object.keys(parameters).length === 0;
  if (tool === "mafft_msa") return ["protein", "dna", "rna"].includes(String(parameters.sequence_type)) && parameters.strategy === "fft-ns-2" && parameters.threads === 1 && parameters.preserve_case === true;
  if (tool === "atom_distance") return validAtomPair(context.atoms || null, parameters as DistanceParameters);
  if (tool === "structure_prepare") { const p = parameters as PreparationParameters; return !!context.preparation && Array.isArray(p.component_kinds) && p.component_kinds.length > 0 && [p.model_ids, p.chain_keys, p.comp_ids].every(value => value === null || Array.isArray(value) && value.length > 0) && ["all", "highest_occupancy", "label"].includes(p.altloc_policy) && (p.altloc_policy !== "label" || !!p.altloc_label); }
  if (tool === "usalign_pairwise") return (["mobile", "reference"] as const).every(role => context[role]?.chains.some(chain => chain.model_id === parameters[`${role}_model_id`] && chain.auth_asym_id === parameters[`${role}_auth_asym_id`] && chain.polymer_residue_count > 0));
  return false;
}
function AlignmentFields({ role, report, input, parameters, change, disabled }: { role: "mobile" | "reference"; report?: StructureReport; input?: TaskInput; parameters: Params; change: (value: Params) => void; disabled: boolean }) {
  const name = role === "mobile" ? "移动" : "参考";
  const modelKey = `${role}_model_id`; const chainKey = `${role}_auth_asym_id`;
  const chains = report?.chains.filter(chain => chain.model_id === parameters[modelKey] && chain.polymer_residue_count > 0) || [];
  return <fieldset className="reuse-alignment-source" disabled={disabled}><legend>{name}结构 · {input?.name}</legend><label className="feature-field">{name}模型<select aria-label={`复用${name}模型`} value={String(parameters[modelKey] ?? "")} onChange={event => change({ ...parameters, [modelKey]: event.target.value, [chainKey]: null })}><option value="">选择源模型</option>{report?.models.map(model => <option key={model.model_id} value={model.model_id}>{model.model_id}</option>)}</select></label><label className="feature-field">{name}作者链<select aria-label={`复用${name}作者链`} value={parameters[chainKey] === null ? "unselected" : JSON.stringify(parameters[chainKey])} onChange={event => change({ ...parameters, [chainKey]: event.target.value === "unselected" ? null : JSON.parse(event.target.value) })}><option value="unselected">选择作者链</option>{chains.map(chain => <option key={chain.key} value={JSON.stringify(chain.auth_asym_id)}>{chain.auth_asym_id || "∅（空链）"} · {chain.polymer_residue_count} residues</option>)}</select></label></fieldset>;
}
export default function TaskReuseDialog({ projectId, sourceTaskId, onClose, onCreated, returnFocus }: { projectId: string; sourceTaskId: string; onClose: () => void; onCreated: (task: ReusedTask) => void; returnFocus: HTMLElement | null }) {
  const [context, setContext] = useState<Context | null>(null); const [parameters, setParameters] = useState<Params>({});
  const [error, setError] = useState(""); const [loading, setLoading] = useState(true); const [retry, setRetry] = useState(0); const [busy, setBusy] = useState(false); const [uncertain, setUncertain] = useState(false); const [invalidated, setInvalidated] = useState(false);
  const [savedRequest, setSavedRequest] = useState<PendingReuse | null>(null); const [storageError, setStorageError] = useState("");
  const request = useRef<PendingReuse | null>(null);
  const scope: PendingScope = { kind: "task-reuse", projectId, sourceTaskId };
  const mounted = useRef(false); const controller = useRef<AbortController | null>(null); const pending = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; controller.current?.abort(); }; }, []);
  useEffect(() => {
    const abort = new AbortController(); const timer = setTimeout(() => abort.abort(), 45000); let disposed = false;
    setLoading(true); setContext(null); setError(""); setStorageError(""); setInvalidated(false); setUncertain(false); setSavedRequest(null); request.current = null;
    void (async () => {
      const saved = readPending({ kind: "task-reuse", projectId, sourceTaskId }) as PendingReuse | null;
      if (saved) {
        if (!disposed) { request.current = saved; setSavedRequest(saved); setContext({ draft: saved.snapshot }); setParameters(structuredClone(saved.payload.parameters)); setUncertain(true); }
        return;
      }
      const draft = await featureApi<ReuseDraft>(`/tasks/${sourceTaskId}/reuse-draft?project_id=${encodeURIComponent(projectId)}`, { signal: abort.signal });
      if (draft.project_id !== projectId || draft.source_task_id !== sourceTaskId) throw new Error("历史任务与当前项目不一致。");
      const result: Context = { draft }; const primary = draft.inputs.find(input => input.role === "primary") || draft.inputs[0];
      if (!primary) throw new Error("历史任务缺少已锁定的输入记录。");
      if (draft.tool_id === "structure_prepare") { result.preparation = await featureApi<PreparationOptions>(`/files/${primary.file_id}/preparation-options`, { signal: abort.signal }); if (result.preparation.input.sha256 !== primary.sha256) throw new Error("准备选项的源文件校验值已改变。"); }
      if (draft.tool_id === "atom_distance") { result.atoms = await featureApi<AtomOptions>(`/files/${primary.file_id}/atom-options?project_id=${encodeURIComponent(projectId)}`, { signal: abort.signal }); if (result.atoms.input.sha256 !== primary.sha256) throw new Error("原子目录与历史输入不一致。"); }
      if (draft.tool_id === "usalign_pairwise") await Promise.all((["mobile", "reference"] as const).map(async role => { const input = draft.inputs.find(value => value.role === role); if (!input) throw new Error("历史比对缺少双输入记录。"); const report = await featureApi<StructureReport>(`/files/${input.file_id}/structure`, { signal: abort.signal }); if (report.input_sha256 !== input.sha256) throw new Error("比对输入校验值已改变。"); result[role] = report; }));
      if (!disposed) { setContext(result); setParameters(structuredClone(draft.parameters)); }
    })().catch(reason => { if (!disposed) { if (reason instanceof PendingStorageError) setStorageError(reason.message); else setError(abort.signal.aborted ? "读取草稿超时，请重试。" : reason.message); } }).finally(() => { clearTimeout(timer); if (!disposed) setLoading(false); });
    return () => { disposed = true; clearTimeout(timer); abort.abort(); };
  }, [projectId, sourceTaskId, retry]);
  function startNew() {
    try { clearPending(scope); request.current = null; setSavedRequest(null); setUncertain(false); setContext(null); setRetry(value => value + 1); }
    catch (reason) { setStorageError((reason as Error).message); }
  }
  async function submit() {
    if (!context || loading || storageError || pending.current || invalidated || !request.current && !valid(context, parameters)) return;
    const previouslyUnconfirmed = !!request.current;
    const operation: PendingReuse = request.current || { schema_version: 1, kind: "task-reuse", created_at: new Date().toISOString(), source_task_id: sourceTaskId, snapshot: structuredClone(context.draft), payload: { project_id: projectId, draft_fingerprint: context.draft.draft_fingerprint, parameters: structuredClone(parameters), request_id: crypto.randomUUID() } };
    try { writePending(scope, operation); request.current = operation; setSavedRequest(operation); }
    catch (reason) { setStorageError((reason as Error).message); return; }
    pending.current = true; setBusy(true); setError("");
    const abort = new AbortController(); controller.current = abort; const timer = setTimeout(() => abort.abort(), 90000);
    try {
      const task = await featureApi<ReusedTask>(`/tasks/${sourceTaskId}/reuse`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(operation.payload), signal: abort.signal });
      if (mounted.current) { assertReuseResponse(task, operation); clearPending(scope, operation.payload.request_id); request.current = null; setSavedRequest(null); setUncertain(false); onCreated(task); }
    } catch (reason) {
      if (mounted.current) {
        if (reason instanceof PendingStorageError) { setStorageError(reason.message); setUncertain(true); }
        else {
          const status = reason instanceof FeatureApiError ? reason.status : 0; const rejected = definiteFailure("task-reuse", status, previouslyUnconfirmed);
          setUncertain(!rejected); setInvalidated(status === 404 || status === 409);
          if (rejected) { try { clearPending(scope, operation.payload.request_id); request.current = null; setSavedRequest(null); } catch (failure) { setStorageError((failure as Error).message); } }
          setError(abort.signal.aborted || !status ? `暂未收到新任务确认。参数已锁定；请重试确认同一次提交，避免重复创建。${reason instanceof Error ? ` ${reason.message}` : ""}` : `${(reason as Error).message}（${status}）${rejected ? "。本次请求已被明确拒绝，可重新读取草稿。" : "。结果尚未确认，请保留原请求重试。"}`);
        }
      }
    }
    finally { clearTimeout(timer); controller.current = null; pending.current = false; if (mounted.current) setBusy(false); }
  }
  const locked = busy || uncertain || !!savedRequest; const draft = context?.draft;
  return <FeatureDialog title="复用历史参数" subtitle="先编辑草稿，确认后创建新的独立任务" onClose={onClose} locked={busy} returnFocus={returnFocus}><div className="feature-dialog-body" data-testid="reuse-draft" data-source-task-id={sourceTaskId}>
    {loading && <div className="empty small"><LoaderCircle className="spin" /><p>核对工具版本、输入原件与历史参数…</p></div>}
    {savedRequest && <div className="feature-note" data-testid="pending-operation"><strong>有一份尚未确认的复用请求</strong><p>保留原请求编号、工具版本、输入和确认参数。关闭弹窗或刷新后仍可确认同一次请求；不会用新草稿替换，也不会自动提交。记录仅在当前浏览器会话中保存。</p><details><summary>查看原确认参数</summary><pre data-testid="pending-parameters">{JSON.stringify(savedRequest.payload.parameters, null, 2)}</pre></details></div>}
    {storageError && <div className="inline-error" role="alert" data-testid="pending-storage-error">{storageError}<button className="text-button" disabled={busy} onClick={() => setRetry(value => value + 1)}>重新检查会话存储</button></div>}
    {!busy && (savedRequest || storageError) && <div className="feature-actions"><button className="button" onClick={startNew}>放弃未确认请求并发起新操作</button><p className="feature-note">只移除本地重试记录，不会撤销后端任务；新提交可能另建一项任务。</p></div>}
    {error && <div className="inline-error" role="alert">{error}{!busy && !uncertain && <button className="text-button" onClick={() => setRetry(value => value + 1)}>重新读取复用草稿</button>}</div>}
    {context && draft && <><div className="reuse-provenance"><span className="status-pill available"><ShieldCheck size={12} />原任务记录保持不变</span><h3>{toolLabels[draft.tool_id] || draft.tool_id} · {draft.tool_version}</h3><p>来源任务 <code>{draft.source_task_id}</code></p>{draft.inputs.map(input => <div key={input.role} className="reuse-locked-input" data-testid="reuse-locked-input"><strong>{input.role} · {input.name} · v{input.version}</strong><span>输入锁定</span><code>{input.sha256}</code></div>)}</div>
      {basic.has(draft.tool_id) && <p className="feature-note" data-testid="reuse-no-parameters">该工具没有可调整参数。确认后将使用同一输入创建一项新任务。</p>}
      {draft.tool_id === "mafft_msa" && <><label className="feature-field">序列类型<select aria-label="复用序列类型" disabled={locked} value={String(parameters.sequence_type || "")} onChange={event => setParameters({ ...parameters, sequence_type: event.target.value })}><option value="">请选择明确的序列类型</option><option value="protein">Protein · 蛋白质</option><option value="dna">DNA</option><option value="rna">RNA</option></select></label><p className="feature-note">固定请求 FFT-NS-2、单线程、保留源大小写。恰好两条序列时 MAFFT 实际采用 FFT-NS-1；方法以报告为准。</p></>}
      {draft.tool_id === "usalign_pairwise" && context.mobile && context.reference && <><div className="reuse-alignment-grid">{(["mobile", "reference"] as const).map(role => <AlignmentFields key={role} role={role} report={context[role]} input={draft.inputs.find(input => input.role === role)} parameters={parameters} change={setParameters} disabled={locked} />)}</div><p className="feature-note">固定 Cα、刚体比对、最高正占有率替代构象策略。</p></>}
      {draft.tool_id === "structure_prepare" && context.preparation && <PreparationForm options={context.preparation} parameters={parameters as PreparationParameters} change={setParameters} disabled={locked} />}
      {draft.tool_id === "atom_distance" && context.atoms && <AtomPairForm options={context.atoms} value={parameters as DistanceParameters} change={setParameters} disabled={locked} />}
      {draft.warnings.map((warning, index) => <p key={index} className="feature-note">{warning}</p>)}
      <div className="reuse-confirm"><p>工具与输入已锁定；仅尚未提交的草稿参数可修改。提交时再次核对源文件与工具版本，原任务及结果不会被覆盖。</p><div className="feature-actions"><button className="button primary" data-testid="reuse-confirm" disabled={busy || loading || !!storageError || invalidated || !savedRequest && !valid(context, parameters)} onClick={() => void submit()}>{busy ? <LoaderCircle className="spin" size={15} /> : <Play size={15} />}{savedRequest ? "重试确认同一次提交" : "确认创建新任务"}</button>{busy && <button className="button" onClick={() => controller.current?.abort()}>停止等待</button>}</div></div>
    </>}
  </div></FeatureDialog>;
}
