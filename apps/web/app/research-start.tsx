import { ArrowRight, ArrowUpRight, Atom, FileUp, SlidersHorizontal, Aperture, type LucideIcon } from "lucide-react";
import StructurePlate from "./structure-plate";

type Props = { hasStructure: boolean; hasSequence: boolean; loading: boolean; navigate: (id: string) => void };
const steps: { id: string; name: string; detail: string; action: string; icon: LucideIcon }[] = [
  { id: "files", name: "导入原始数据", detail: "结构坐标与序列", action: "项目文件", icon: FileUp },
  { id: "explorer", name: "阅读结构", detail: "定位链、残基与原子", action: "结构浏览", icon: Atom },
  { id: "preparation", name: "准备与比对", detail: "筛选组分或比较构象", action: "结构准备", icon: SlidersHorizontal },
  { id: "figures", name: "记录视图", detail: "保存镜头、选区与图片", action: "科学绘图", icon: Aperture },
];

export default function ResearchStart({ hasStructure, hasSequence, loading, navigate }: Props) {
  const destination = hasStructure ? "explorer" : hasSequence ? "sequence" : "files";
  return <section className="research-start" aria-label="研究流程入口">
    <div className="atlas-opening">
      <div className="atlas-intro">
        <div className="atlas-title-en" lang="en">Structure Atlas</div>
        <h2>{loading ? "正在读取研究项目…" : hasStructure || hasSequence ? "数据就位，继续研究。" : "从第一份数据开始。"}</h2>
        <p>从坐标到结构，从序列到比对。选择一个入口，在当前项目中开展研究。</p>
        <button className="atlas-open" data-testid="atlas-project-entry" disabled={loading} onClick={() => navigate(destination)}>
          {loading ? "读取中…" : hasStructure ? "浏览项目结构" : hasSequence ? "查看项目序列" : "打开项目文件"}<ArrowRight size={16} aria-hidden="true" />
        </button>
      </div>
      <StructurePlate />
    </div>
    <div className="atlas-index-heading"><h3>研究路径</h3><span lang="en">Workflow</span></div>
    <div className="research-flow">{steps.map(({ id, name, detail, action, icon: Icon }, i) => {
      const body = <><span className="research-step-top"><small>{String(i + 1).padStart(2, "0")}</small><Icon size={18} aria-hidden="true" /></span>
        <strong>{name}</strong><p>{detail}</p></>;
      return id === "preparation"
        ? <div key={id} className="research-step research-step-group">{body}<div className="research-step-actions">
          <button data-testid="research-step-preparation" onClick={() => navigate(id)}>{action}<ArrowUpRight size={14} aria-hidden="true" /></button>
          <button data-testid="research-step-alignment" onClick={() => navigate("alignment")}>结构比对<ArrowUpRight size={14} aria-hidden="true" /></button>
        </div></div>
        : <button key={id} className="research-step" data-testid={`research-step-${id}`} onClick={() => navigate(id)}>{body}
          <span className="research-step-link">{action}<ArrowUpRight size={15} aria-hidden="true" /></span></button>;
    })}</div>
  </section>;
}
