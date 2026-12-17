import { BookOpen, ChevronDown } from "lucide-react";
import type { ReactNode } from "react";
import type { Navigate, ScientificFile } from "./science-types";

export function QuickstartGuide({ title, children }: { title: string; children: ReactNode }) {
  return <details className="quickstart-guide">
    <summary><BookOpen size={16} aria-hidden="true" /><span>{title}</span><ChevronDown size={15} aria-hidden="true" /></summary>
    <div className="guide-body">{children}</div>
  </details>;
}

export function InputGuide({ file, ready, onUpload, onImport, navigate }: {
  file?: Pick<ScientificFile, "id" | "name" | "format">; ready: boolean;
  onUpload: () => void; onImport: () => void; navigate: Navigate;
}) {
  const isSequence = file?.format === "fasta";
  return <QuickstartGuide title="使用指南 · 从文件开始">
    <p>有本地文件时，选择 PDB、mmCIF 坐标或 FASTA 序列。只有 PDB 编号时，可从官方档案导入。</p>
    <div className="guide-actions">
      <button className="button" disabled={!ready} onClick={onUpload}>选择要导入的文件</button>
      <button className="button" disabled={!ready} onClick={onImport}>输入 PDB 编号</button>
    </div>
    <p>第一次使用？用 <strong>1CRN</strong> 从选择 A 链的 THR 1 做到两原子测距。</p>
    <button className="text-button" onClick={() => navigate("tutorial", {})}>打开分步引导 <ChevronDown size={14} /></button>
    {file && <><p><strong>{file.name}</strong> · {isSequence ? "在序列分析中查看记录和序列位置。" : "在结构浏览器选择模型、作者链和残基，即可在三维视图中定位。"}</p>
      <button className="button" disabled={!ready} onClick={() => navigate(isSequence ? "sequence" : "explorer", { fileId: file.id })}>{isSequence ? "查看这份序列" : "浏览这份结构"}</button></>}
  </QuickstartGuide>;
}
