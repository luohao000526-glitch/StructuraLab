"use client";

import { useEffect, useRef, useState } from "react";
import { Archive, ArrowDownToLine, CheckCircle2, CircleAlert, LoaderCircle, ShieldCheck } from "lucide-react";
import { scienceApi } from "./science-types";
import { bytes } from "./project-file-table";

type Status = {
  schema: string; build: string | null; python: string; sqlite: string; data_schema: number;
  worker: string; optional_tools: { mafft: boolean; usalign: boolean }; checked_at: string;
};
type Bucket = "originals" | "results" | "view_artifacts";
type Problem = "missing" | "size" | "sha256" | "unreadable";
type Audit = {
  checked: number; matched: number; failed: number; algorithm: string; finished_at: string;
  groups: Record<Bucket, {checked: number; matched: number; bytes_verified: number}>;
  issues: {bucket: Bucket; name: string; version: number | null; reason: Problem}[]; truncated: boolean;
};
const groups: Record<Bucket, string> = { originals: "原始文件", results: "任务结果", view_artifacts: "绘图附件" };
const reason: Record<Problem, string> = { missing: "文件缺失", size: "长度不符", sha256: "内容不符", unreadable: "无法读取" };
const failures = (e: unknown) => e instanceof Error ? e.message : "本地服务无法连接，请重试。";

function download(status: Status, audit: Audit | null) {
  // Only versions, momentary status and aggregate counts. Never spread the API response.
  const report = {
    schema: status.schema, build: status.build, python: status.python, sqlite: status.sqlite,
    data_schema: status.data_schema, worker: status.worker, checked_at: status.checked_at,
    optional_tools: { mafft: status.optional_tools.mafft, usalign: status.optional_tools.usalign },
    integrity: audit ? { checked: audit.checked, matched: audit.matched, failed: audit.failed,
      algorithm: audit.algorithm, finished_at: audit.finished_at } : null,
  };
  const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], {type: "application/json"}));
  const a = document.createElement("a");
  a.href = url;
  a.download = "StructuraLab-diagnostics.json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}

export default function WorkspaceHealth({projectId, online}: {projectId: string; online: boolean}) {
  const [status, setStatus] = useState<Status | null>(null);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [audit, setAudit] = useState<Audit | null>(null);
  const [auditError, setAuditError] = useState("");
  const [running, setRunning] = useState(false);
  const active = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setError(""); setStatus(null);
    void scienceApi<Status>("/local/status", { signal: controller.signal })
      .then(v => { if (!controller.signal.aborted) setStatus(v); })
      .catch(e => { if (!controller.signal.aborted) setError(failures(e)); });
    return () => controller.abort();
  }, [refresh]);
  useEffect(() => () => active.current?.abort(), []);

  async function check() {
    if (!online || !projectId || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setRunning(true); setAudit(null); setAuditError("");
    try {
      const result = await scienceApi<Audit>(`/projects/${encodeURIComponent(projectId)}/integrity`, {method:"POST", signal: controller.signal});
      if (!controller.signal.aborted) setAudit(result);
    } catch (e) {
      if (!controller.signal.aborted) setAuditError(failures(e));
    } finally {
      if (!controller.signal.aborted) setRunning(false);
      active.current = null;
    }
  }

  return <section className="panel settings-card health-panel" aria-label="数据与运行检查">
    <div className="section-heading"><h2>数据与运行检查</h2><ShieldCheck size={19} aria-hidden="true" /></div>
    <div className="health-columns">
      <div>
        <h3>当前项目完整性</h3>
        <p>按保存的 SHA-256 逐份核对原始文件、任务结果和绘图附件。检查不改文件，也不判断结构质量。</p>
        <button type="button" disabled={!projectId || !online || running} className="button" onClick={() => void check()}>
          {running ? <LoaderCircle aria-hidden="true" className="spin" size={16} /> : <ShieldCheck aria-hidden="true" size={16} />}
          {running ? "正在核对文件…" : "校验当前项目"}
        </button>
        <div role="status" aria-live="polite" data-testid="audit-result">
          {running && <p>按启动检查时的文件清单核对。大项目可能需要一些时间。</p>}
          {auditError && <p className="health-warning">{auditError}</p>}
          {audit && <>
            <div className="health-summary" data-failed={audit.failed > 0}>
              {audit.checked > 0 && (audit.failed ? <CircleAlert size={17} /> : <CheckCircle2 size={17} />)}
              <strong>{!audit.checked ? "当前项目还没有可校验的文件" : audit.failed ? `${audit.failed} 份异常，共核对 ${audit.checked} 份` : `${audit.matched} / ${audit.checked} 份校验一致`}</strong>
              <time dateTime={audit.finished_at}>{new Date(audit.finished_at).toLocaleTimeString("zh-CN",{hour12:false})}</time>
            </div>
            {audit.checked>0 && <dl className="health-ledger">{(Object.keys(groups) as Bucket[]).map(k => <div key={k}>
              <dt>{groups[k]}</dt><dd>{audit.groups[k].matched} / {audit.groups[k].checked} 份 · 已核对 {bytes(audit.groups[k].bytes_verified)}</dd>
            </div>)}</dl>}
            {audit.failed > 0 && <>
              <p className="health-warning">请保留原目录，优先在新目录验证之前的可信备份。{audit.truncated ? "这里只列出前 10 份异常。" : ""}</p>
              <ul>{audit.issues.map((x,i) => <li key={i}>{groups[x.bucket]}：{x.name}{x.version ? " v"+x.version : ""}（{reason[x.reason]}）</li>)}</ul>
            </>}
          </>}
        </div>
      </div>
      <div>
        <h3>本机环境</h3>
        {error ? <p className="health-warning" role="alert">{error}</p> : !status ? <p role="status">正在读取本机状态…</p> : <>
          <dl className="health-ledger" data-testid="runtime-info">
            <div><dt>后台任务</dt><dd>{status.worker === "running" ? "运行中" : "未运行"}</dd></div>
            <div><dt>Python / SQLite</dt><dd>{status.python} / {status.sqlite}</dd></div>
            <div><dt>MAFFT</dt><dd>{status.optional_tools.mafft ? "已就绪" : "未就绪（可选）"}</dd></div>
            <div><dt>US-align</dt><dd>{status.optional_tools.usalign ? "已就绪" : "未就绪（可选）"}</dd></div>
          </dl>
          <p>缺少可选工具不影响浏览和出图。诊断只含版本、状态与校验汇总，不含文件名、路径或项目内容。</p>
        </>}
        <div className="health-actions">
          <button type="button" className="button" disabled={!status || running} onClick={() => status && download(status,audit)}><ArrowDownToLine size={16} aria-hidden="true" />下载诊断 JSON</button>
          <button type="button" className="text-button" onClick={() => setRefresh(n => n+1)}>刷新状态</button>
        </div>
      </div>
    </div>
    <details className="backup-guidance">
      <summary><Archive size={16} aria-hidden="true" />如何备份和恢复全部项目？</summary>
      <ol>
        <li>等任务完成，使用 <code>Stop-StructuraLab.cmd</code> 关闭应用，再双击 <code>Backup-StructuraLab.cmd</code>。</li>
        <li>将 <code>backups</code> 中的 <code>.slab.zip</code> 另存到安全位置。备份含全部项目及其数据，未加密，请勿公开。</li>
        <li>在新目录解压相同版本，运行 Setup，先别启动。将自己的备份拖到 <code>Restore-StructuraLab.cmd</code> 上；已有数据目录不会被覆盖。</li>
        <li>启动新副本，在此校验各项目，确认无误再决定是否保留旧目录。偏好设置、运行日志和外部工具不在备份内。</li>
      </ol>
      <p>从 r6、r7、r8 或 1.0 升级？停止旧版后，把旧版的 data 文件夹拖到全新安装的 <code>Migrate-StructuraLab.cmd</code> 上。它逐项比对后复制，不写回旧版。若要回退，请打开原版和原数据，不要用已升级的数据替换它。</p>
    </details>
  </section>;
}

