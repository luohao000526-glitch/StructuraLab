"use client";
import { useEffect, useState } from "react";
import { ArrowUpRight, ScanLine } from "lucide-react";
import "./workbench-effects.css";

export function motionPreference(value: string | null | undefined) {
  return value === "quiet" || value === "full" ? value : "system";
}

export function MotionPreference() {
  const [choice, setChoice] = useState<ReturnType<typeof motionPreference>>("system");
  useEffect(() => {
    try { setChoice(motionPreference(localStorage.getItem("structuralab.motion"))); }
    catch { setChoice(motionPreference(document.documentElement.dataset.motion)); }
  }, []);
  function change(value: ReturnType<typeof motionPreference>) {
    document.documentElement.dataset.motion = value;
    setChoice(value);
    try { localStorage.setItem("structuralab.motion", value); } catch { /* Remains effective for this visit. */ }
  }
  return <div className="motion-choice"><div><label htmlFor="ui-motion"><strong>界面动效</strong></label><p>跟随系统时，自动采用设备的减少动态效果偏好。</p></div>
    <select id="ui-motion" value={choice} onChange={event => change(motionPreference(event.target.value))}>
      <option value="system">跟随系统</option><option value="full">开启动效</option><option value="quiet">关闭动效</option>
    </select></div>;
}

const formats = [["pdb", "PDB"], ["cif", "mmCIF"], ["fasta", "FASTA"]] as const;
export function FormatSpectrum({ counts, loading, onOpen }: { counts: Record<string, number>; loading: boolean; onOpen: (key:string)=>void }) {
  const [active, setActive] = useState<string | null>(null);
  const total = formats.reduce((sum, [key]) => sum + (counts[key] || 0), 0);
  return <section className="format-spectrum" aria-label="项目文件构成" data-active={active ?? ""}>
    <div className="spectrum-heading"><ScanLine size={15} aria-hidden="true" /><strong>文件构成</strong><span>{loading ? "读取中…" : total ? `共 ${total} 份` : "暂无文件"}</span></div>
    <div className="spectrum-scale" aria-hidden="true">{!loading && formats.map(([key]) => counts[key] > 0 && <i key={key} data-format={key} data-dimmed={Boolean(active && active !== key)} style={{ flex: counts[key] }} />)}</div>
    <div className="spectrum-keys">{formats.map(([key,label])=><button key={key} type="button" disabled={loading || !total}
      aria-label={`查看 ${label} 文件，${counts[key] || 0} 份`} data-format={key}
      onPointerEnter={()=>setActive(key)} onPointerLeave={()=>setActive(null)} onFocus={()=>setActive(key)} onBlur={()=>setActive(null)} onClick={()=>onOpen(key)}>
      <i aria-hidden="true" />{label} <b>{loading ? "—" : counts[key] || 0}</b><ArrowUpRight size={13} aria-hidden="true" />
    </button>)}</div>
  </section>;
}
