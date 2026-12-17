# MSA acceptance fixtures

`cytochrome-c-public.fasta` concatenates three unedited public UniProt FASTA records: human P99999, horse P00004, yeast P00044. Individual downloaded records, original headers, source URLs, retrieval timestamp, lengths and SHA-256 values are retained in `manifest.json`. This file tests actual MAFFT input/output and mapping behavior; a computed alignment is not independent evidence of residue equivalence or function.

All remaining named fixtures are artificial software tests, not experimental results:

- `protein-positions.fasta`: insertion/deletion, mixed case, duplicated IDs, Unicode and HTML-like header text. More than 80 columns exercises the alignment browser's column windows.
- `protein-ambiguity.fasta`: protein ambiguous/nonstandard letters B/Z/J/X/U/O and mixed case.
- `dna-iupac.fasta`: DNA IUPAC ambiguity, insertion/deletion and case preservation.
- `rna-iupac.fasta`: corresponding RNA U symbols; no silent U/T conversion is permitted.

Original uploads stay immutable. The independent acceptance script reads actual exported aligned FASTA using Biopython, recovers each original sequence exactly, reconstructs both coordinate maps, compares every CSV cell and metadata row, and checks total/column statistics. Position indices are 1-based joined sequence positions; gaps have no original position.
