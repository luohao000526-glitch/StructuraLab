"use client";
import { useMemo, useState } from "react";
import { ArrowDownToLine, ChevronLeft, ChevronRight, Search } from "lucide-react";
import type { TaskResult } from "./science-types";
import type { PreparationReport } from "./preparation-types";

function show(value: unknown) { return value === null || value === undefined ? "null" : value === "" ? "∅" : String(value); }
function DecisionRecords({ title, entries, testId, empty }: { title: string; entries: Record<string, unknown>[]; testId: string; empty: string }) {
  const [page, setPage] = useState(0);
  return <section className="panel preparation-decisions" data-testid={testId}><div className="section-heading"><div><h2>{title} <span className="count-tag">{entries.length}</span></h2><p>引擎逐项记录，保留原因与原始字段</p></div></div>{!entries.length ? <p className="preparation-empty-records">{empty}</p> : <><div className="preparation-decision-list">{entries.slice(page * 10, (page + 1) * 10).map((entry, index) => <div key={page * 10 + index} className="preparation-decision"><strong>#{page * 10 + index + 1} · {show(entry.category ?? entry.record_type ?? entry.residue_key ?? entry.name ?? "处理记录")}</strong><pre>{JSON.stringify(entry, null, 2)}</pre></div>)}</div><div className="mapping-pagination"><span>每页最多 10 条记录</span><button className="icon-button" aria-label={`${title}上一页`} disabled={page === 0} onClick={() => setPage(value => value - 1)}><ChevronLeft size={15} /></button><span>{page + 1} / {Math.ceil(entries.length / 10)}</span><button className="icon-button" aria-label={`${title}下一页`} disabled={(page + 1) * 10 >= entries.length} onClick={() => setPage(value => value + 1)}><ChevronRight size={15} /></button></div></>}</section>;
}

export default function PreparationReportView({ report, mappingResult }: { report: PreparationReport; mappingResult?: TaskResult }) {
  const [action, setAction] = useState("all");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const visible = useMemo(() => {
    const search = query.toLowerCase();
    return report.atoms.filter(atom => (action === "all" || atom.action === action) && (!search || `${atom.source_index} ${atom.reason} ${atom.chain_key} ${atom.source.model_id} ${atom.source.auth_asym_id} ${atom.source.label_asym_id ?? ""} ${atom.source.auth_seq_id}${atom.source.insertion_code} ${atom.source.comp_id} ${atom.source.atom_name} ${atom.source.serial ?? ""} ${atom.output?.atom_id ?? ""}`.toLowerCase().includes(search)));
  }, [report, action, query]);
  const reasons = useMemo(() => { const values = new Map<string, number>(); for (const atom of report.atoms) if (atom.action === "removed") values.set(atom.reason, (values.get(atom.reason) || 0) + 1); return Array.from(values); }, [report]);
  return <>
    <section className="panel preparation-changes" data-testid="preparation-atom-changes"><div className="section-heading"><div><h2>原子修改清单 <span className="count-tag">{report.atoms.length}</span></h2><p>每个源原子对应一条记录；保留 / 删除、原因及源 serial → 输出 atom_id</p></div>{mappingResult && <a className="button" href={mappingResult.download_url}><ArrowDownToLine size={14} />下载完整原子修改 CSV</a>}</div>
      {!!reasons.length && <div className="preparation-reason-list">{reasons.map(([reason, count]) => <span key={reason}><code>{reason}</code><strong>{count}</strong></span>)}</div>}
      <div className="residue-filters"><label>操作筛选<select aria-label="原子修改操作筛选" value={action} onChange={event => { setAction(event.target.value); setPage(0); }}><option value="all">全部记录</option><option value="kept">保留 kept</option><option value="removed">删除 removed</option></select></label><label><Search size={14} /><input aria-label="搜索原子修改记录" value={query} onChange={event => { setQuery(event.target.value); setPage(0); }} placeholder="源编号 / 组分 / 原因" /></label></div>
      <div className="table-scroll"><table><thead><tr><th>源索引</th><th>操作 / 原因</th><th>模型 / 链</th><th>残基 / 插入码</th><th>组分 / 原子</th><th>Altloc</th><th>源 serial</th><th>输出 atom_id</th></tr></thead><tbody>{visible.slice(page * 50, (page + 1) * 50).map(atom => <tr key={atom.source_index} data-testid="preparation-atom-row" data-action={atom.action} data-source-index={atom.source_index}><td>{atom.source_index}</td><td><span className={`task-status ${atom.action === "kept" ? "completed" : "cancelled"}`}>{atom.action === "kept" ? "保留" : "删除"}</span><small>{atom.reason}</small></td><td>Model {show(atom.source.model_id)}<small>auth {show(atom.source.auth_asym_id)} · label {show(atom.source.label_asym_id)} · segment {atom.source.segment_index}</small></td><td>auth {show(atom.source.auth_seq_id)} · ins {show(atom.source.insertion_code)}<small>label {show(atom.source.label_seq_id)}</small></td><td>{show(atom.source.comp_id)} · {show(atom.source.atom_name)}<small>{atom.kind}</small></td><td>{show(atom.source.altloc)}</td><td>{show(atom.source.serial)}</td><td>{atom.output ? show(atom.output.atom_id) : "—"}</td></tr>)}</tbody></table>{!visible.length && <div className="empty small"><p>没有匹配的原子修改记录。</p></div>}</div>
      <div className="mapping-pagination"><span>{visible.length} 条匹配 · 每页最多 50 条</span><button className="icon-button" aria-label="原子修改上一页" disabled={page === 0} onClick={() => setPage(value => value - 1)}><ChevronLeft size={15} /></button><span>{page + 1} / {Math.max(1, Math.ceil(visible.length / 50))}</span><button className="icon-button" aria-label="原子修改下一页" disabled={(page + 1) * 50 >= visible.length} onClick={() => setPage(value => value + 1)}><ChevronRight size={15} /></button></div>
      <p className="preparation-view-note">null 表示缺失字段，∅ 表示空字符串。PDB 转为 mmCIF 时可能派生缺失的 label / entity 标识；若源 serial 不唯一，输出 atom_id 会明确另行映射。原始身份与精度以原始文件及报告记录为准。</p>
    </section>
    <DecisionRecords title="替代构象决策" entries={report.conformer_decisions} testId="preparation-conformer-decisions" empty="本次未产生替代构象选择决策；具体策略见任务参数。" />
    <DecisionRecords title="注释类别处理" entries={report.annotations} testId="preparation-annotations" empty="报告未提供注释类别处理记录。" />
    {!!(report.warnings.length || report.limitations.length) && <section className="panel science-warnings" data-testid="preparation-warnings"><h3>处理警告与适用范围</h3>{[...report.warnings, ...report.limitations].map((item, index) => <p key={index}>{item}</p>)}</section>}
  </>;
}
