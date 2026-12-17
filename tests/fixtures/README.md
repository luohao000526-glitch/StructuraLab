# Public reference structures

These are unchanged coordinate files downloaded from the official RCSB file
service. `manifest.json` records each URL, size, SHA-256, entry page and deposited
primary citation. `fetch_fixtures.py` downloads only missing files and retains
existing files; it does not modify coordinate contents.

| Entry | Purpose | Verified source-row counts |
| --- | --- | --- |
| 1CRN PDB + mmCIF | Cross-format agreement, single-chain crambin | 327 atoms, 46 polymer residues |
| 1STP mmCIF | Biotin ligand and waters | 1,001 atoms, 121 polymer residues, 1 BTN, 84 waters |
| 1CA2 mmCIF | Zinc, waters and missing-residue annotations | 2,207 atoms, 256 observed polymer residues, 1 Zn, 167 waters |
| 1D3Z mmCIF | NMR ensemble and hydrogen-inclusive model totals | 10 models, 12,310 atoms total, 76 polymer residues per model |

Counts include all deposited models and alternate-location atom rows. They do
not expand biological assemblies. Website headline atom counts can use different
conventions, such as heavy atoms in one model. The independent reference tests
compare like-for-like against Biopython unpacked residues and atoms.

All artificial edge examples are created only in pytest temporary directories
and explicitly named `SYNTHETIC`; they are not experimental validation data.
