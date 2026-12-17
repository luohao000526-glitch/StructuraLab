"""Reproducibly fetch the small public scientific-validation set from RCSB.

Existing files are retained. No application data directory is used.
"""
from pathlib import Path
import hashlib
import json
import urllib.request

import gemmi

ROOT = Path(__file__).resolve().parent
FILES = ["1CRN.pdb", "1CRN.cif", "1STP.cif", "1CA2.cif", "1D3Z.cif"]


def main():
    records = []
    for filename in FILES:
        path = ROOT / filename
        url = "https://files.rcsb.org/download/" + filename
        if not path.exists():
            request = urllib.request.Request(url, headers={"User-Agent": "StructuraLab/0.2 scientific-format-validation"})
            with urllib.request.urlopen(request, timeout=60) as response:
                content = response.read()
            with path.open("xb") as stream:
                stream.write(content)
        content = path.read_bytes()
        entry = filename.split(".")[0]
        record = {"filename": filename, "entry_id": entry, "source_url": url,
                  "rcsb_entry_url": "https://www.rcsb.org/structure/" + entry,
                  "retrieved_client_date": "2026-11-13", "sha256": hashlib.sha256(content).hexdigest(),
                  "size_bytes": len(content), "purpose": "Public coordinate-format and parser validation; not a new experimental result"}
        if filename.endswith(".cif"):
            block = gemmi.cif.read_string(content.decode("utf-8"), check_level=2).sole_block()
            citation_ids = list(block.find_values("_citation.id"))
            primary = next((i for i, value in enumerate(citation_ids) if gemmi.cif.as_string(value) == "primary"), 0)
            citation = {}
            for tag in ["title", "journal_abbrev", "journal_volume", "page_first", "page_last", "year", "pdbx_database_id_PubMed", "pdbx_database_id_DOI"]:
                values = block.find_values("_citation." + tag)
                if len(values) > primary and not gemmi.cif.is_null(values[primary]):
                    value = gemmi.cif.as_string(values[primary])
                    if tag == "pdbx_database_id_PubMed" and (not value.isdecimal() or int(value) <= 0):
                        continue
                    citation[tag] = value
            record["primary_citation_from_source"] = citation
        records.append(record)
        print(filename, len(content), record["sha256"], flush=True)
    citations = {row["entry_id"]: row["primary_citation_from_source"] for row in records if "primary_citation_from_source" in row}
    for row in records:
        if "primary_citation_from_source" not in row and row["entry_id"] in citations:
            row["primary_citation_from_source"] = citations[row["entry_id"]]
            row["citation_metadata_source"] = row["entry_id"] + ".cif"
    manifest = {"fixture_kind": "Real publicly deposited structures; no coordinate modifications", "client_date": "2026-11-13", "files": records}
    (ROOT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
