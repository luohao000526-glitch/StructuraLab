"use client";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { ArrowRight, Download, LoaderCircle } from "lucide-react";
import FeatureDialog from "./feature-dialog";
import { FeatureApiError, featureApi, type ProjectFile } from "./iteration-types";
import { assertImportResponse, canonicalPdbId, clearPending, definiteFailure, readPending, writePending, type PendingImport, type PendingScope } from "./pending-operation";

export default function PdbImportDialog({ projectId, projectName, returnFocus, onClose, onBusy, onSaved, onImported }: { projectId: string; projectName: string; returnFocus: HTMLElement | null; onClose: () => void; onBusy: (busy: boolean) => void; onSaved: (file: ProjectFile) => void; onImported: (file: ProjectFile, target: "files" | "explorer") => Promise<void> }) {
  const [entry, setEntry] = useState(""); const [busy, setBusy] = useState(false); const [error, setError] = useState("");
  const [result, setResult] = useState<ProjectFile | null>(null); const [opening, setOpening] = useState(false);
  const [savedRequest, setSavedRequest] = useState<PendingImport | null>(null); const [storageError, setStorageError] = useState(""); const [restored, setRestored] = useState(false);
  const request = useRef<PendingImport | null>(null);
  const active = useRef<AbortController | null>(null); const mounted = useRef(false); const pending = useRef(false);
  const busyRef = useRef(onBusy); busyRef.current = onBusy;
  const scope: PendingScope = { kind: "pdb-import", projectId };
  function restore() {
    try { const saved = readPending(scope) as PendingImport | null; request.current = saved; setSavedRequest(saved); if (saved) setEntry(saved.payload.pdb_id); setStorageError(""); }
    catch (reason) { setStorageError((reason as Error).message); }
    finally { setRestored(true); }
  }
  useEffect(() => { mounted.current = true; restore(); return () => { mounted.current = false; active.current?.abort(); busyRef.current(false); }; }, [projectId]); // Scope is fixed by the project-keyed dialog.
  function startNew() {
    try { clearPending(scope); request.current = null; setSavedRequest(null); setStorageError(""); setError(""); setEntry(""); }
    catch (reason) { setStorageError((reason as Error).message); }
  }
  async function submit(event: FormEvent) {
    event.preventDefault(); if (pending.current || !restored || storageError || !entry.trim()) return;
    if (!request.current && !canonicalPdbId(entry)) { setError("请输入有效的传统或扩展 PDB ID，不接受网址。"); return; }
    const previouslyUnconfirmed = !!request.current;
    const operation: PendingImport = request.current || { schema_version: 1, kind: "pdb-import", created_at: new Date().toISOString(), payload: { project_id: projectId, pdb_id: entry.trim(), request_id: crypto.randomUUID() } };
    try { writePending(scope, operation); request.current = operation; setSavedRequest(operation); }
    catch (reason) { setStorageError((reason as Error).message); return; }
    pending.current = true; setBusy(true); onBusy(true); setError("");
    const controller = new AbortController(); active.current = controller;
    const timer = setTimeout(() => controller.abort(), 90000);
    try {
      const file = await featureApi<ProjectFile>("/files/import-pdb", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(operation.payload), signal: controller.signal });
      if (!mounted.current) return; assertImportResponse(file, operation);
      try { clearPending(scope, operation.payload.request_id); request.current = null; setSavedRequest(null); } catch (reason) { setError((reason as Error).message); }
      setResult(file); onSaved(file);
    } catch (reason) {
      if (mounted.current) {
        if (reason instanceof FeatureApiError && definiteFailure("pdb-import", reason.status, previouslyUnconfirmed)) {
          try { clearPending(scope, operation.payload.request_id); request.current = null; setSavedRequest(null); } catch (failure) { setStorageError((failure as Error).message); }
          setError(`${reason.message}（${reason.status}）。本次请求已被明确拒绝；可检查项目文件后重新发起。`);
        } else setError(controller.signal.aborted ? "等待已停止。后端可能已经保存文件；继续使用本次请求重试可确认结果，不会重复创建。" : reason instanceof FeatureApiError ? `${reason.message}（${reason.status}）。结果尚未确认，请保留原请求重试。` : `暂未收到确认。可使用同一请求重试，不会重复创建文件。${reason instanceof Error ? ` ${reason.message}` : ""}`);
      }
    }
    finally { clearTimeout(timer); active.current = null; pending.current = false; if (mounted.current) { setBusy(false); onBusy(false); } }
  }
  async function open(target: "files" | "explorer") { if (!result || opening) return; setOpening(true); setError(""); try { await onImported(result, target); } catch { setError("文件已保存，但项目列表刷新失败。请重试打开；不会再次导入。"); } finally { if (mounted.current) setOpening(false); } }
  return <FeatureDialog title="从 PDB 导入" subtitle={`目标项目：${projectName}`} onClose={onClose} locked={busy || opening} returnFocus={returnFocus}><div className="feature-dialog-body">
    {!result && savedRequest && <div className="feature-note" data-testid="pending-operation"><strong>有一份尚未确认的导入请求</strong><p>已保留原 PDB ID 和请求编号；关闭弹窗或刷新后仍可确认同一次请求。记录仅在当前浏览器会话中保存，不会公开，也不会自动提交。</p></div>}
    {!result && storageError && <div className="inline-error" role="alert" data-testid="pending-storage-error">{storageError}<button className="text-button" disabled={busy} onClick={restore}>重新检查会话存储</button></div>}
    {!result ? <form onSubmit={event => void submit(event)}><label className="feature-field">PDB ID<input data-initial-focus aria-label="PDB ID" autoComplete="off" spellCheck={false} placeholder="例如 1CRN 或 pdb_00001crn" value={entry} maxLength={32} disabled={busy || !!savedRequest || !restored || !!storageError} onChange={event => { setEntry(event.target.value); setError(""); }} /></label><p className="feature-note">仅从固定 RCSB PDB 来源获取完整 mmCIF，核验条目身份、坐标和文件大小后保存原件。接受传统及扩展 PDB ID，不接受任意网址。</p><p className="feature-note">相同导入请求重试不会新增版本；发起新的导入会按项目同名文件规则留存新版本。</p><div className="feature-actions"><button className="button primary" disabled={busy || !restored || !!storageError || !entry.trim()} type="submit">{busy ? <LoaderCircle size={16} className="spin" /> : <Download size={16} />}{busy ? "获取、校验并保存…" : savedRequest ? "重试本次导入" : "导入到当前项目"}</button>{busy && <button type="button" className="button" onClick={() => active.current?.abort()}>停止等待</button>}{!busy && (savedRequest || storageError) && <button type="button" className="button" onClick={startNew}>放弃未确认请求并发起新操作</button>}</div>{!busy && (savedRequest || storageError) && <p className="feature-note">放弃只移除本地重试记录，不会撤销后端已保存的文件；重新导入可能生成新版本。</p>}</form> : <div className="import-success" data-testid="pdb-import-result" data-file-id={result.id}><span className="status-pill available">原件已保存</span><h3>{result.name} · v{result.version}</h3><p>{result.import_source?.entry_id || result.import_source?.canonical_id} · {result.size.toLocaleString()} bytes</p><code>{result.sha256}</code>{result.import_source && <a href={result.import_source.url} target="_blank" rel="noopener noreferrer">查看实际获取来源 ↗</a>}<div className="feature-actions"><button className="button primary" disabled={opening} onClick={() => void open("explorer")}>打开导入结构<ArrowRight size={15} /></button><button className="button" disabled={opening} onClick={() => void open("files")}>查看导入文件</button></div></div>}
    {error && <div className="inline-error" role="alert">{error}</div>}
  </div></FeatureDialog>;
}
