"""Observed coordinate-site mapping, independent of MSA or full sequence indices."""
from __future__ import annotations

COLUMNS = ["model_id", "auth_asym_id", "label_asym_id", "auth_seq_id", "label_seq_id",
           "insertion_code", "comp_id", "kind", "observed_sequence_index"]


def chain_identity(residue: dict) -> tuple:
    return residue["model_id"], residue["auth_asym_id"]


def site_identity(residue: dict) -> tuple:
    """Alternate chemical identities share a source site, not an extra position."""
    return (residue.get("label_asym_id"), residue["auth_seq_id"], residue.get("label_seq_id"),
            residue["insertion_code"], residue.get("segment_index", 0))


def residue_mapping(parsed: dict) -> list[dict]:
    sites: dict[tuple, dict[tuple, int]] = {}
    result = []
    for residue in parsed["residues"]:
        index = None
        if residue["kind"] == "polymer":
            chain_sites = sites.setdefault(chain_identity(residue), {})
            site = site_identity(residue)
            if site not in chain_sites:
                chain_sites[site] = len(chain_sites) + 1
            index = chain_sites[site]
        row = {name: residue.get(name) for name in COLUMNS[:-1]}
        row["observed_sequence_index"] = index
        result.append(row)
    return result
