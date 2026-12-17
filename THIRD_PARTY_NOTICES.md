# Third-party notices and data sources

This notice covers third-party materials referenced by the StructuraLab source tree. Any license granted for original StructuraLab code does not replace third-party terms.

## Protein Data Bank

The coordinate records in [tests/fixtures](tests/fixtures) are from the wwPDB archive, accessed through RCSB PDB. The [fixture manifest](tests/fixtures/manifest.json) records download URLs, SHA-256 digests and primary publication metadata for [1CRN](https://www.rcsb.org/structure/1CRN), [1CA2](https://www.rcsb.org/structure/1CA2), [1D3Z](https://www.rcsb.org/structure/1D3Z) and [1STP](https://www.rcsb.org/structure/1STP).

[The tutorial copy of 1CRN](apps/api/samples/1CRN.cif) and the [derived crambin visualization data](apps/web/app/crambin.json) use the same public entry. See the [wwPDB usage policies](https://www.wwpdb.org/about/usage-policies) and [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/). Please cite the original depositions and primary publications as appropriate. These terms do not cover journal articles or third-party trademarks.

## UniProt

© The UniProt Consortium. The [cytochrome c test file](tests/msa-fixtures/cytochrome-c-public.fasta) combines UniProtKB entries [P99999](https://www.uniprot.org/uniprotkb/P99999/entry), [P00004](https://www.uniprot.org/uniprotkb/P00004/entry) and [P00044](https://www.uniprot.org/uniprotkb/P00044/entry), in that order, without sequence edits. The [sequence manifest](tests/msa-fixtures/manifest.json) provides source URLs, checksums and details of the combination. Copyrightable parts of the UniProt databases are offered under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). See the [UniProt documentation](https://www.uniprot.org/api-documentation/).

## Software

The [Python runtime lock](requirements-win-x64.lock), [Python test lock](requirements-dev-win-x64.lock) and [frontend lock](apps/web/package-lock.json) identify the dependencies. Their respective licenses apply. The source repository does not bundle installed packages, MAFFT or US-align. Native tools must be obtained separately in accordance with their upstream terms.

The Windows packaging process records frontend notices and wheel metadata separately. See [Windows package notices](packaging/windows/THIRD_PARTY_NOTICES.md). Anyone distributing a compiled bundle should review the exact files included and preserve all applicable terms and notices.
