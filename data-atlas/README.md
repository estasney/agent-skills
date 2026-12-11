# data-atlas

`make build` writes `schema/data-atlas.schema.json` and `schema/context.jsonld` from `src/data_atlas/model.py`. `make check` fails when they are stale.

| Prefix | Vocabulary | Source |
|---|---|---|
| prov | W3C PROV-O, Recommendation 2013-04-30 | rdflib 7.6 `rdflib.namespace.PROV`, generated from http://www.w3.org/ns/prov |
| dcat | W3C DCAT 3, Recommendation 2024-08-22 | `sources/dcat3.ttl`, w3c/dxwg branch rec-snapshot-2024 commit 2bc58b9 |
| skos | W3C SKOS, Recommendation 2009-08-18 | rdflib 7.6 `rdflib.namespace.SKOS`, generated from https://www.w3.org/2009/08/skos-reference/skos.rdf |
| oa | W3C Web Annotation Vocabulary, Recommendation 2017-02-23 | `sources/oa.ttl` and `sources/anno.jsonld`, w3c/web-annotation branch gh-pages |
| adms | ADMS 2.0, SEMIC | `sources/adms.ttl`, SEMICeu/ADMS commit 7b0a1bf, drafts/latest/voc |
| dct | DCMI Metadata Terms | rdflib 7.6 `rdflib.namespace.DCTERMS`, generated from dublin_core_terms.ttl |
| schema | schema.org | rdflib 7.6 `rdflib.namespace.SDO`, generated from schemaorg-current-https.jsonld |
| cr | MLCommons Croissant 1.1 | `sources/croissant.ttl`, mlcommons/croissant commit 4a987a4 |
| owl, rdf, rdfs, xsd | W3C OWL 2, RDF 1.1 | rdflib 7.6 namespaces |
| atlas | Local SKOS lists in `vocab/` | transformation kinds from OpenLineage ColumnLineageDatasetFacet 1-2-0 |
