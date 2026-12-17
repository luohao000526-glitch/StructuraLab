import { Structure, StructureElement, Unit } from "molstar/lib/mol-model/structure";
import { OrderedSet } from "molstar/lib/mol-data/int";
import type { UnitIndex } from "molstar/lib/mol-model/structure/structure/element/element";
import type { ViewCamera } from "./view-state";

// These indices are only meaningful for the exact bytes/model/Molstar version.
export function flattenSelection(structure: Structure, loci: StructureElement.Loci | { kind: "empty-loci" }): number[] {
  if (loci.kind !== "element-loci") return [];
  const groups = new Map(loci.elements.map(group => [group.unit.id, group.indices]));
  const selected: number[] = []; let offset = 0;
  for (const unit of structure.units) {
    if (!Unit.isAtomic(unit)) continue;
    const indices = groups.get(unit.id);
    if (indices) for (let i = 0; i < unit.elements.length; i++) if (OrderedSet.has(indices, i as UnitIndex)) selected.push(offset + i);
    offset += unit.elements.length;
  }
  return selected;
}
export function selectionFromIndices(structure: Structure, indices: number[]) {
  const groups: StructureElement.Loci["elements"][number][] = []; let offset = 0; let cursor = 0;
  for (const unit of structure.units) {
    if (!Unit.isAtomic(unit)) continue;
    const local: number[] = []; const end = offset + unit.elements.length;
    while (cursor < indices.length && indices[cursor] < end) { if (indices[cursor] < offset) throw new Error("恢复索引不属于当前原子顺序。"); local.push(indices[cursor++] - offset); }
    if (local.length) groups.push({ unit, indices: OrderedSet.ofSortedArray(local) as OrderedSet<UnitIndex> });
    offset = end;
  }
  if (cursor !== indices.length) throw new Error("恢复索引超出当前模型。");
  return StructureElement.Loci(structure, groups);
}
export function sameIndices(a: number[], b: number[]) { return a.length === b.length && a.every((value, index) => value === b[index]); }
export function sameCamera(actual: ViewCamera, expected: ViewCamera) { return (Object.keys(expected) as (keyof ViewCamera)[]).every(key => { const a = actual[key]; const b = expected[key]; return Array.isArray(a) && Array.isArray(b) ? a.every((value, index) => Math.abs(value - b[index]) <= 1e-6) : typeof a === "number" && typeof b === "number" ? Math.abs(a - b) <= 1e-6 : a === b; }); }
