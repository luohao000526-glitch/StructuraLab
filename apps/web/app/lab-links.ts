export type LabKind = "comparison" | "plate";
export type LabRow = { id: string; project_id: string; kind: LabKind; title: string; created_at: string; task_id: string | null };
export type LabListing = { records: LabRow[]; next_offset: number | null };
export function projectLabPath(projectId: string) { return "/projects/" + encodeURIComponent(projectId); }
export function recordLabPath(projectId: string, id: string) { return projectLabPath(projectId) + "/lab-records/" + encodeURIComponent(id); }

