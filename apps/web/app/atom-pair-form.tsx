"use client";
import { useEffect, useMemo, useState } from "react";
import { ArrowLeftRight, Search } from "lucide-react";
import { atomName, type AtomOptions, type DistanceParameters, type SourceAtom } from "./iteration-types";
import { atomOccupancy } from "./atom-occupancy";

function AtomPicker({ label, atoms, modelId, index, change, disabled }: { label: string; atoms: SourceAtom[]; modelId: string; index: number; change: (index: number) => void; disabled: boolean }) {
  const [chainKey, setChainKey] = useState(""); const [residueKey, setResidueKey] = useState(""); const [search, setSearch] = useState("");
  const selected = atoms.find(atom => atom.source_atom_index === index && atom.model_id === modelId);
  useEffect(() => { setChainKey(""); setResidueKey(""); setSearch(""); }, [modelId]);
  useEffect(() => { if (selected) { setChainKey(selected.chain_key); setResidueKey(selected.residue_key); setSearch(""); } }, [selected?.source_atom_index, modelId]);
  const chains = useMemo(() => Array.from(new Map(atoms.filter(atom => atom.model_id === modelId).map(atom => [atom.chain_key, atom])).values()), [atoms, modelId]);
  const residues = useMemo(() => Array.from(new Map(atoms.filter(atom => atom.model_id === modelId && atom.chain_key === chainKey).map(atom => [atom.residue_key, atom])).values()), [atoms, modelId, chainKey]);
  const filtered = residues.filter(atom => !search || `${atom.auth_seq_id}${atom.insertion_code} ${atom.label_seq_id} ${atom.comp_id} ${atom.residue_key}`.toLowerCase().includes(search.toLowerCase()));
  const visible = filtered.slice(0, 200); const currentResidue = residues.find(atom => atom.residue_key === residueKey);
  if (currentResidue && !visible.some(atom => atom.residue_key === currentResidue.residue_key)) visible.unshift(currentResidue);
  const candidates = atoms.filter(atom => atom.model_id === modelId && atom.chain_key === chainKey && atom.residue_key === residueKey);
  return <fieldset className="atom-picker" disabled={disabled}><legend>原子 {label}</legend><label>完整链<select aria-label={`原子 ${label} 完整链`} value={chainKey} disabled={!modelId} onChange={event => { setChainKey(event.target.value); setResidueKey(""); setSearch(""); change(0); }}><option value="">选择完整链</option>{chains.map(atom => <option key={atom.chain_key} value={atom.chain_key}>auth {atom.auth_asym_id || "∅"} · label {atom.label_asym_id ?? "∅"} · segment {atom.segment_index}</option>)}</select></label>
    <label className="atom-search"><Search size={14} /><input aria-label={`搜索原子 ${label} 残基`} placeholder="残基编号 / 组分 ID" value={search} disabled={!chainKey} onChange={event => setSearch(event.target.value)} /></label>
    <label>源残基<select aria-label={`原子 ${label} 残基`} value={residueKey} disabled={!chainKey} onChange={event => { setResidueKey(event.target.value); change(0); }}><option value="">选择明确的残基记录</option>{visible.map(atom => <option key={atom.residue_key} value={atom.residue_key}>{atom.auth_seq_id || "∅"}{atom.insertion_code} {atom.comp_id} · label {atom.label_seq_id ?? "∅"}</option>)}</select></label>{filtered.length > 200 && <small>最多展示 200 个匹配残基，请搜索编号缩小范围。</small>}
    <label>原子记录<select aria-label={`原子 ${label} 记录`} value={selected?.source_atom_index || ""} disabled={!residueKey} onChange={event => change(Number(event.target.value))}><option value="">选择一个源原子记录</option>{candidates.map(atom => <option key={atom.source_atom_index} value={atom.source_atom_index}>#{atom.source_atom_index} · {atom.name} · alt {atom.altloc || "∅"} · {atomOccupancy(atom.occupancy)} · {atom.element} · serial {atom.serial ?? "∅"}</option>)}</select></label>
    {selected && <div className="atom-choice" data-testid={`distance-atom-${label.toLowerCase()}`} data-source-index={selected.source_atom_index}><strong>{atomName(selected)}</strong><p>auth atom {selected.auth_atom_id ?? "∅"} · label atom {selected.label_atom_id ?? "∅"} · {atomOccupancy(selected.occupancy)}</p><code>({selected.x}, {selected.y}, {selected.z}) Å</code><small>{selected.source_row_kind} {selected.source_row} · 源序号 {selected.source_atom_index}</small></div>}
  </fieldset>;
}

export default function AtomPairForm({ options, value, change, disabled = false }: { options: AtomOptions; value: DistanceParameters; change: (value: DistanceParameters) => void; disabled?: boolean }) {
  return <div className="atom-pair-form"><div className="atom-pair-model"><label>源模型<select aria-label="测距模型" value={value.model_id} disabled={disabled} onChange={event => change({ model_id: event.target.value, atom_a_index: 0, atom_b_index: 0 })}><option value="">明确选择同一个源模型</option>{options.models.map(model => <option key={`${model.model_id}:${model.model_index}`} value={model.model_id}>Model {model.model_id} · 第 {model.model_index + 1} 个模型 · {model.atom_count} atoms</option>)}</select></label><button type="button" className="button" disabled={disabled || !value.atom_a_index || !value.atom_b_index} onClick={() => change({ ...value, atom_a_index: value.atom_b_index, atom_b_index: value.atom_a_index })}><ArrowLeftRight size={14} />交换 A / B</button></div><div className="atom-pair-grid"><AtomPicker label="A" atoms={options.atoms} modelId={value.model_id} index={value.atom_a_index} change={index => change({ ...value, atom_a_index: index })} disabled={disabled} /><AtomPicker label="B" atoms={options.atoms} modelId={value.model_id} index={value.atom_b_index} change={index => change({ ...value, atom_b_index: index })} disabled={disabled} /></div>{value.atom_a_index > 0 && value.atom_a_index === value.atom_b_index && <p className="inline-error" role="alert">请选择两个不同的源原子记录。同一记录不能与自身测距。</p>}</div>;
}
export function validAtomPair(options: AtomOptions | null, value: DistanceParameters) {
  return !!options && value.atom_a_index !== value.atom_b_index && [value.atom_a_index, value.atom_b_index].every(index => options.atoms.some(atom => atom.source_atom_index === index && atom.model_id === value.model_id));
}
