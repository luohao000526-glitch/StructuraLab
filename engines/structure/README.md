# Coordinate-preserving structure inspection

`parser.parse_structure(path, format)` returns JSON-serializable source-coordinate
information. `mapping.residue_mapping(parsed)` independently maps original IDs to
observed polymer-site ordinals. `parser.parse_fasta(path)` reads unaligned FASTA.

## Counting and identity rules

- Counts include every source atom row, alternate location and coordinate model.
  No biological assembly or symmetry expansion is performed.
- Model IDs are source identifiers; the separate zero-based model `index` selects
  the corresponding frame in a viewer. Model totals are not one physical assembly.
- Chains group by model plus author chain. mmCIF label chains remain separate in
  residue identities even when they share an author chain.
- Residue keys are unambiguous JSON tuples including model, author and label IDs,
  insertion code, component, record group and PDB TER segment. Original atom rows
  are retained, including alternate locations and zero occupancy.
- PDB lacks label identifiers. They remain null. Absent mmCIF author identifiers
  remain empty and are never silently replaced by label identifiers.
- `comp_id` and atom `name` use author names where provided. mmCIF
  `auth_comp_id`/`label_comp_id` and `auth_atom_id`/`label_atom_id` are additionally
  retained to support matching a viewer that uses label names.
- Coordinate lengths are angstroms. Missing occupancy/B factors are null;
  nonfinite coordinates and numeric values are rejected, not replaced by zero.

## Classification and sequences

mmCIF entity metadata takes precedence for polymer classification. PDB ATOM,
MODRES, and supported modified-amino-acid context are used because the legacy
format lacks entity identifiers. Contextual fallback is recorded in warnings.
Water classification uses recognized water residue names. A standalone single
atom-name metal component is a metal; a multiatom metal-containing ligand such
as heme remains a ligand. These labels do not establish binding or coordination.
Missing element symbols can be inferred with per-atom flags and a report warning.

Observed chain sequences contain coordinate sites in source order. Author
numbering gaps are not filled. Header SEQRES/entity-poly sequences are kept in
separate metadata. Alternative chemical identities at one sequence site remain
separate residue objects but share an observed sequence ordinal; conflicting
one-letter codes become X (protein) or N (nucleotide). Therefore polymer residue
identity counts can exceed observed sequence length. Neither ordinal is an MSA
index or a full biological sequence position.

Missing-residue entries come only from explicit REMARK 465 or
`_pdbx_unobs_or_zero_occ_residues` annotations. Zero-occupancy annotations are
marked separately and may overlap existing coordinate rows.

Experimental/predicted/unknown classification uses source provenance annotations.
A recognized experimental method takes precedence over supplementary mentions
of computational starting models (for example AlphaFold-assisted molecular
replacement). File format alone is never used as experimental evidence. The
API keeps the user's declared source type separately.

## Scope and limitations

This is source-coordinate inspection, not structure quality validation, a bond
or coordination assessment, an assembly reconstruction, activity prediction,
or gap completion. One coordinate data block per mmCIF file is supported.
Unrecognized polymer monomers are represented conservatively as X/N. Unsupported
or ambiguous malformed identity metadata is rejected. Full CIF dictionary
validation and all possible legacy PDB extensions are outside this version.

## Verification and source definitions

Public, unchanged RCSB fixtures and their source URLs, SHA-256 checksums and
deposited primary-citation metadata are in `tests/fixtures/manifest.json`.
`tests/test_scientific_reference.py` independently compares atom coordinates,
residue IDs and counts against Biopython. `tests/test_structure.py` labels all
synthetic edge examples as software tests, not experimental observations.

- [Gemmi CIF parser and typed values](https://gemmi.readthedocs.io/en/stable/cif.html)
- [RCSB author and label identifiers](https://www.rcsb.org/docs/general-help/identifiers-in-pdb)
- [wwPDB missing-residue annotations](https://www.wwpdb.org/documentation/procedure)
- [IUCr CIF syntax and case-insensitive data names](https://www.iucr.org/what-we-do/digital-standards/cif/cif1/file-syntax)
