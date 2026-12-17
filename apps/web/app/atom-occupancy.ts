// Occupancy is metadata from the selected source row, not model confidence.
export function atomOccupancy(occupancy: number | null | undefined): string {
  if (typeof occupancy !== "number" || !Number.isFinite(occupancy)) return "占有率未记录";
  const suffix = occupancy < 0 || occupancy > 1 ? "（超出 0–1）" : "";
  return "占有率 " + occupancy + suffix;
}
