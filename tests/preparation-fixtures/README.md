# Structure preparation fixtures

`selection-complex.cif` and `equal-occupancy.cif` are synthetic coordinate tables for software verification, not experimental structures. Rebuild with the project's Python and `build_synthetic.py`.

Each has models 7/19, two different label chains sharing author A, blank author chains, a residue insertion code, negative residue number, polymer/ligand/metal/water, A/B alternate groups, >6-decimal coordinates and an extra atom_site column. Annotation categories include connections, assemblies and an unknown custom category; the preparation output must explicitly list omitted categories and cannot retain dangling references. The equal-occupancy variant must reject automatic highest-occupancy choice.

`blank-duplicate-serial.pdb` is derived from the existing synthetic TER fixture by making author chains blank and repeating atom serials in the second model. It checks explicit unique output-ID mapping without loss of original serial/model/segment identity.

Existing public cases are read unchanged from `tests/fixtures`: 1CRN PDB/mmCIF, 1CA2 zinc structure, 1STP biotin structure, 1D3Z NMR ensemble. Original retrieval provenance is in that directory's manifest. Existing artificial blank/TER/altloc and identifier fixtures remain under `tests/browser-fixtures`.
