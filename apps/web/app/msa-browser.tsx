"use client";
import { useLayoutEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, CornerDownRight, Crosshair, Info } from "lucide-react";
import type { MsaReport, MsaSequenceType } from "./science-types";

const ROWS_PER_PAGE = 10;
function symbolClass(symbol: string, type: MsaSequenceType) {
  const letter = symbol.toUpperCase();
  if (symbol === "-") return "msa-gap";
  if (type !== "protein") return ["A", "C", "G", "T", "U"].includes(letter) ? `msa-base-${letter.toLowerCase()}` : "msa-ambiguous";
  if ("DE".includes(letter)) return "msa-acidic";
  if ("KRH".includes(letter)) return "msa-basic";
  if ("STNQ".includes(letter)) return "msa-polar";
  if ("AVILMFWY".includes(letter)) return "msa-hydrophobic";
  if ("CGP".includes(letter)) return "msa-other";
  return "msa-ambiguous";
}

export default function MsaBrowser({ report }: { report: MsaReport }) {
  const gridViewport = useRef<HTMLDivElement>(null);
  const [revealEpoch, setRevealEpoch] = useState(0);
  const [rowPage, setRowPage] = useState(0);
  const [columnStart, setColumnStart] = useState(1);
  const [windowSize, setWindowSize] = useState(40);
  const [selectedRow, setSelectedRow] = useState(0);
  const [selectedColumn, setSelectedColumn] = useState(1);
  const [sourceInput, setSourceInput] = useState(String(report.records[0]?.alignment_to_source[0] ?? ""));
  const [columnInput, setColumnInput] = useState("1");
  const [navigationError, setNavigationError] = useState("");
  const row = report.records[selectedRow];
  const sourcePosition = row.alignment_to_source[selectedColumn - 1];
  const symbol = row.aligned_sequence[selectedColumn - 1];
  const column = report.columns[selectedColumn - 1];
  const columnEnd = Math.min(columnStart + windowSize - 1, report.metrics.column_count);
  const visibleColumns = Array.from({ length: columnEnd - columnStart + 1 }, (_, index) => columnStart + index);
  const visibleRows = report.records.slice(rowPage * ROWS_PER_PAGE, (rowPage + 1) * ROWS_PER_PAGE);
  const rowPages = Math.ceil(report.records.length / ROWS_PER_PAGE);
  useLayoutEffect(() => {
    const viewport = gridViewport.current; if (!viewport) return;
    let frame = 0;
    const reveal = () => {
      const cell = viewport.querySelector<HTMLButtonElement>('.msa-symbol[data-selected="true"]');
      if (!cell) { viewport.scrollLeft = 0; return; }
      const bounds = viewport.getBoundingClientRect();
      const stickyHeader = viewport.querySelector<HTMLTableCellElement>("thead th.msa-row-heading");
      const header = stickyHeader?.getBoundingClientRect();
      const target = cell.getBoundingClientRect();
      // Scroll this grid only. The sticky identity column and column ruler
      // occupy part of its viewport and must not cover the selected character.
      const left = Math.max(bounds.left + viewport.clientLeft, header?.right ?? bounds.left) + 2;
      const right = bounds.left + viewport.clientLeft + viewport.clientWidth - 2;
      const top = Math.max(bounds.top + viewport.clientTop, header?.bottom ?? bounds.top) + 2;
      const bottom = bounds.top + viewport.clientTop + viewport.clientHeight - 2;
      if (target.left < left) viewport.scrollLeft += target.left - left;
      else if (target.right > right) viewport.scrollLeft += target.right - right;
      if (target.top < top) viewport.scrollTop += target.top - top;
      else if (target.bottom > bottom) viewport.scrollTop += target.bottom - bottom;
    };
    reveal();
    const resize = new ResizeObserver(() => { cancelAnimationFrame(frame); frame = requestAnimationFrame(reveal); });
    resize.observe(viewport);
    return () => { cancelAnimationFrame(frame); resize.disconnect(); };
  }, [selectedRow, selectedColumn, rowPage, columnStart, windowSize, revealEpoch]);
  function focus(record: number, alignmentColumn: number) {
    const target = report.records[record]; if (!target || alignmentColumn < 1 || alignmentColumn > report.metrics.column_count) return;
    setSelectedRow(record); setSelectedColumn(alignmentColumn); setRowPage(Math.floor(record / ROWS_PER_PAGE));
    setColumnStart(Math.floor((alignmentColumn - 1) / windowSize) * windowSize + 1);
    setSourceInput(String(target.alignment_to_source[alignmentColumn - 1] ?? "")); setColumnInput(String(alignmentColumn)); setNavigationError("");
    setRevealEpoch(value => value + 1);
  }
  function jumpSource() {
    const value = Number(sourceInput);
    if (!Number.isInteger(value) || value < 1 || value > row.source_length) { setNavigationError(`原始位置必须是 1–${row.source_length} 的整数。`); return; }
    focus(selectedRow, row.source_to_alignment[value - 1]);
  }
  function jumpColumn() {
    const value = Number(columnInput);
    if (!Number.isInteger(value) || value < 1 || value > report.metrics.column_count) { setNavigationError(`比对列必须是 1–${report.metrics.column_count} 的整数。`); return; }
    focus(selectedRow, value);
  }
  return <section className="panel msa-browser" data-testid="msa-browser" data-row-count={report.records.length} data-column-count={report.metrics.column_count}>
    <div className="section-heading"><div><h2>多序列比对浏览器</h2><p>保留原始大小写 · 双向位置映射 · 重复 ID 按记录序号区分</p></div><span className="mini-badge">1-based positions</span></div>
    <div className="msa-navigation"><label className="msa-row-selector">定位序列<select aria-label="MSA 定位序列" value={row.row_id} onChange={event => { const index = report.records.findIndex(record => record.row_id === event.target.value); if (index >= 0) focus(index, selectedColumn); }}>{report.records.map(record => <option key={record.row_id} value={record.row_id}>#{record.record_index} · {record.source_id} · {record.source_length} symbols</option>)}</select></label>
      <form onSubmit={event => { event.preventDefault(); jumpSource(); }}><label>原始序列位置<input aria-label="MSA 原始序列位置" type="number" min={1} max={row.source_length} step={1} value={sourceInput} placeholder="空位无原始位置" onChange={event => setSourceInput(event.target.value)} /></label><button className="button" type="submit"><CornerDownRight size={14} />定位原始位置</button></form>
      <form onSubmit={event => { event.preventDefault(); jumpColumn(); }}><label>比对列<input aria-label="MSA 比对列" type="number" min={1} max={report.metrics.column_count} step={1} value={columnInput} onChange={event => setColumnInput(event.target.value)} /></label><button className="button" type="submit"><Crosshair size={14} />定位比对列</button></form>
    </div>
    {navigationError && <div className="inline-error" role="alert">{navigationError}</div>}
    <div className="msa-window-controls"><div><span>记录 {rowPage * ROWS_PER_PAGE + 1}–{Math.min((rowPage + 1) * ROWS_PER_PAGE, report.records.length)} / {report.records.length}</span><button className="icon-button" aria-label="MSA 上一页序列" disabled={rowPage === 0} onClick={() => setRowPage(value => value - 1)}><ChevronLeft size={15} /></button><span>{rowPage + 1} / {rowPages}</span><button className="icon-button" aria-label="MSA 下一页序列" disabled={rowPage + 1 >= rowPages} onClick={() => setRowPage(value => value + 1)}><ChevronRight size={15} /></button></div><div><label>窗口<select aria-label="MSA 列窗口大小" value={windowSize} onChange={event => { const size = Number(event.target.value); setWindowSize(size); setColumnStart(Math.floor((selectedColumn - 1) / size) * size + 1); }}>{[20, 40, 80].map(value => <option key={value} value={value}>{value} 列</option>)}</select></label><button className="icon-button" aria-label="MSA 上一列窗口" disabled={columnStart <= 1} onClick={() => setColumnStart(value => Math.max(1, value - windowSize))}><ChevronLeft size={15} /></button><span data-testid="msa-column-range">列 {columnStart}–{columnEnd} / {report.metrics.column_count}</span><button className="icon-button" aria-label="MSA 下一列窗口" disabled={columnEnd >= report.metrics.column_count} onClick={() => setColumnStart(value => value + windowSize)}><ChevronRight size={15} /></button></div></div>
    <div ref={gridViewport} className="msa-grid-scroll" tabIndex={0} aria-label="多序列比对字符表"><table className="msa-grid" data-testid="msa-grid" style={{ width: `calc(var(--msa-row-width) + ${visibleColumns.length * 25}px)` }}><colgroup><col style={{ width: "var(--msa-row-width)" }} /><col span={visibleColumns.length} style={{ width: 25 }} /></colgroup><thead><tr><th className="msa-row-heading">记录序号 · 原始 ID</th>{visibleColumns.map(value => <th key={value} data-selected={selectedColumn === value}><button aria-label={`选择比对列 ${value}`} onClick={() => focus(selectedRow, value)}>{value}</button></th>)}</tr></thead><tbody>{visibleRows.map((record, offset) => { const actualRow = rowPage * ROWS_PER_PAGE + offset; return <tr key={record.row_id} data-record-index={record.record_index} data-testid="msa-row"><th className="msa-row-heading"><button title={record.source_header} className={selectedRow === actualRow ? "selected" : ""} aria-label={`选择序列记录 ${record.record_index}`} onClick={() => focus(actualRow, selectedColumn)}><strong>#{record.record_index} · {record.source_id}</strong><small>{record.row_id}</small></button></th>{visibleColumns.map(value => { const letter = record.aligned_sequence[value - 1]; const position = record.alignment_to_source[value - 1]; return <td key={value}><button className={`msa-symbol ${symbolClass(letter, report.parameters.sequence_type)}`} data-testid="msa-cell" data-record-index={record.record_index} data-alignment-column={value} data-source-position={position === null ? "null" : position} data-selected={selectedRow === actualRow && selectedColumn === value} data-column-selected={selectedColumn === value} aria-pressed={selectedRow === actualRow && selectedColumn === value} aria-label={`记录 ${record.record_index}，比对列 ${value}，${letter === "-" ? "空位，原始位置 null" : `${letter}，原始位置 ${position}`}`} onClick={() => focus(actualRow, value)}>{letter}</button></td>; })}</tr>; })}</tbody></table></div>
    <div className="msa-grid-note"><Info size={13} /><p>颜色仅区分字母类别。空位 “−” 不对应原始字符；不生成共识序列、同源性或功能判断。每次最多显示 10 条序列 × 80 列。</p><button className="text-button" onClick={() => focus(selectedRow, selectedColumn)}>返回选中位置</button></div>
    <div className="msa-selection" data-testid="msa-selection" data-record-index={row.record_index} data-alignment-column={selectedColumn} data-source-position={sourcePosition === null ? "null" : sourcePosition}>
      <div className="msa-selected-position"><span>当前单元格</span><h3>记录 #{row.record_index} · 比对列 {selectedColumn}</h3><p className={sourcePosition === null ? "msa-gap-readout" : ""}>{sourcePosition === null ? "空位（null）：此列没有原始序列位置" : `原始位置 ${sourcePosition} / ${row.source_length} · 符号 ${symbol}`}</p><code>{row.row_id}</code></div>
      <div className="msa-source-header"><span>原始完整标题</span><p data-testid="msa-source-header">{row.source_header}</p><small>source_id：{row.source_id} · 长度 {row.source_length} · 空位 {row.gap_count}</small></div>
      <div className="msa-column-stats"><span>第 {selectedColumn} 列</span><p>非空位 {column.non_gap_count} · 空位 {column.gap_count}</p><small>{Object.entries(column.counts).sort(([a], [b]) => a.localeCompare(b)).map(([letter, count]) => `${letter}: ${count}`).join(" · ")}</small><small>列计数忽略大小写；显示字符保持原样。</small></div>
    </div>
    <p className="msa-coordinate-note">原始位置按 FASTA 序列行拼接后的字符从 1 计数，不是文件字节位置、结构残基编号或基因组坐标。</p>
  </section>;
}
