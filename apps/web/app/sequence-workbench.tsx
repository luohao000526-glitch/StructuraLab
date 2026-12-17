"use client";
import { useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Dna, FileDown, FolderOpen, Info, LoaderCircle } from "lucide-react";
import { scienceApi, type ScientificFile, type Navigate, type TaskRecord } from "./science-types";
import MsaWorkbench from "./msa-workbench";
type SequenceReport = { records: { id: string; description: string; sequence: string; length: number }[]; summary: { record_count: number; residue_count: number }; warnings: string[]; input_sha256: string };

export default function SequenceWorkbench({ files, navigate, initialFileId, projectId, taskId }: { files: ScientificFile[]; navigate: Navigate; initialFileId?: string; projectId: string; taskId?: string }) {
  const sequences = files.filter(file => file.format === "fasta");
  const [fileId, setFileId] = useState(sequences.some(item => item.id === initialFileId) ? initialFileId! : sequences[0]?.id || "");
  const [report, setReport] = useState<SequenceReport | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [retry, setRetry] = useState(0);
  const [rawOpen, setRawOpen] = useState(false);
  const [rawPage, setRawPage] = useState(0);
  const submitGeneration = useRef(0);
  const activeFile = useRef(fileId); activeFile.current = fileId;
  useEffect(() => { if (!sequences.some(file => file.id === fileId)) setFileId(sequences[0]?.id || ""); }, [files, fileId]);
  useEffect(() => { if (initialFileId && sequences.some(item => item.id === initialFileId)) setFileId(initialFileId); }, [initialFileId, files]);
  useEffect(() => { submitGeneration.current++; setBusy(false); setRawPage(0); setRawOpen(false); return () => { submitGeneration.current++; }; }, [fileId]);
  useEffect(() => { setReport(null); setError(""); if (!fileId) return; const controller = new AbortController(); void scienceApi<SequenceReport>(`/files/${fileId}/sequence`, { signal: controller.signal }).then(value => { if (!controller.signal.aborted) setReport(value); }).catch(reason => { if (!controller.signal.aborted) setError(reason.message); }); return () => controller.abort(); }, [fileId, retry]);
  function selectFile(id: string) { setFileId(id); navigate("sequence", { fileId: id }); }
  async function submit() {
    if (!fileId || busy) return; setBusy(true); setError("");
    const token = submitGeneration.current; const current = () => token === submitGeneration.current && activeFile.current === fileId;
    try { const task = await scienceApi<TaskRecord>("/tasks", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tool_id: "sequence_summary", file_id: fileId, parameters: {} }) }); if (current()) navigate("workflow", { taskId: task.id, fileId }); }
    catch (reason) { if (current()) setError(reason instanceof Error ? reason.message : "提交失败"); }
    finally { if (current()) setBusy(false); }
  }
  if (!sequences.length) return <section className="panel empty"><div className="empty-icon"><Dna size={29} /></div><h3>添加一个 FASTA 文件</h3><p>查看真实序列记录，或选择至少两条未比对序列运行 MAFFT。</p><button className="button primary" onClick={() => navigate("files")}><FolderOpen size={16} />上传序列</button></section>;
  return <div className="science-workspace">
    <section className="panel science-controls"><label>序列文件<select aria-label="序列文件" value={fileId} onChange={event => selectFile(event.target.value)}>{sequences.map(file => <option key={file.id} value={file.id}>{file.name} · v{file.version}</option>)}</select></label><button className="button" disabled={!report || busy} onClick={() => void submit()}><FileDown size={16} />保存序列报告</button></section>
    {error && <div className="inline-error" role="alert">{error}<button className="text-button" onClick={() => setRetry(value => value + 1)}>重试</button></div>}
    {!report && !error && <div className="panel empty"><LoaderCircle className="spin" /><p>正在读取序列记录…</p></div>}
    {report && <div className="science-stats sequence-stats" data-testid="sequence-summary"><div><span>序列记录</span><strong>{report.summary.record_count}</strong></div><div><span>序列符号总数</span><strong>{report.summary.residue_count}</strong></div></div>}
    <MsaWorkbench files={sequences} fileId={fileId} selectFile={selectFile} projectId={projectId} navigate={navigate} taskId={taskId} />
    {report && <>
      <details className="panel sequence-source-records" open={rawOpen} onToggle={event => setRawOpen(event.currentTarget.open)}><summary>FASTA 记录预览与基础统计</summary>{rawOpen && <><div className="info-strip"><Info size={17} /><div><strong>基础解析预览以大写显示，原始文件不变</strong><p>MAFFT 独立读取原始字节并保留原始大小写。以下长度是序列字符数量，不是结构残基编号。</p></div></div>{report.records.slice(rawPage * 10, (rawPage + 1) * 10).map((record, offset) => <section key={`${record.id}-${rawPage * 10 + offset}`} className="sequence-preview"><div className="section-heading"><div><h2><Dna size={16} />#{rawPage * 10 + offset + 1} · {record.id}</h2><p>{record.description}</p></div><span className="mini-badge">{record.length} symbols</span></div><pre>{record.sequence.slice(0, 4096)}{record.sequence.length > 4096 ? "\n… 预览仅显示前 4,096 个符号；完整内容保留在原始文件。" : ""}</pre></section>)}<div className="mapping-pagination"><span>每页最多 10 条记录</span><button className="icon-button" aria-label="原始序列上一页" disabled={rawPage === 0} onClick={() => setRawPage(value => value - 1)}><ChevronLeft size={15} /></button><span>{rawPage + 1} / {Math.max(1, Math.ceil(report.records.length / 10))}</span><button className="icon-button" aria-label="原始序列下一页" disabled={(rawPage + 1) * 10 >= report.records.length} onClick={() => setRawPage(value => value + 1)}><ChevronRight size={15} /></button></div></>}</details>
      <details className="panel provenance-details"><summary>当前 FASTA 输入 SHA-256</summary><code>{report.input_sha256}</code></details>
      {report.warnings.map((warning, index) => <p key={index} className="science-method">{warning}</p>)}
    </>}
  </div>;
}
