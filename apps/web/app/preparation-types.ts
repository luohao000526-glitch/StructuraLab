import type { StructureReport } from "./science-types";

export type ComponentKind = "polymer" | "ligand" | "metal" | "water";
export const componentLabels: Record<ComponentKind, string> = { polymer: "聚合物", ligand: "配体", metal: "金属", water: "水" };
export const allComponentKinds: ComponentKind[] = ["polymer", "ligand", "metal", "water"];
export type PreparationParameters = { model_ids: string[] | null; chain_keys: string[] | null; component_kinds: ComponentKind[]; comp_ids: string[] | null; altloc_policy: "all" | "highest_occupancy" | "label"; altloc_label: string | null };
export const defaultPreparationParameters = (): PreparationParameters => ({ model_ids: null, chain_keys: null, component_kinds: [...allComponentKinds], comp_ids: null, altloc_policy: "all", altloc_label: null });
export type PreparationOptions = {
  schema_version: string; file_id?: string; input: { sha256: string; format: string; atom_count: number; file_id?: string };
  models: { model_id: string; atom_count: number }[];
  chains: { key: string; model_id: string; auth_asym_id: string; label_asym_id: string | null; segment_index: number; atom_count: number }[];
  components: { comp_id: string; kind: ComponentKind; atom_count: number; residue_count: number }[];
  altloc_labels: string[]; warnings: string[]; limits: Record<string, unknown>;
};
export type PreparationAtom = {
  source_index: number; source_row: unknown; action: "kept" | "removed"; reason: string; chain_key: string; kind: ComponentKind;
  source: { model_id: string; auth_asym_id: string; label_asym_id: string | null; auth_seq_id: string; label_seq_id: string | null; insertion_code: string; comp_id: string; atom_name: string; altloc: string; serial: string | number | null; segment_index: number; x: number; y: number; z: number; [key: string]: unknown };
  output: { atom_id: string | number; [key: string]: unknown } | null;
};
export type PreparationReport = {
  schema_version: string; tool: { name: string; version: string };
  input: { sha256: string; format: string; atom_count: number; file_id?: string }; parameters: PreparationParameters;
  metrics: { input_atoms: number; output_atoms: number; removed_atoms: number; input_models: number; output_models: number; input_chains: number; output_chains: number };
  conformer_decisions: Record<string, unknown>[]; annotations: Record<string, unknown>[]; warnings: string[]; limitations: string[]; atoms: PreparationAtom[];
};
export type PreparedStructureReport = StructureReport & { result_id: string; task_id: string; project_id: string; original_file_id: string; original_input_sha256: string; source_type: "derived" };
