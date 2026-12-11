# weblate-sparql-pos
### adds tags ie pos Adverb,  nouns etc... 
if doing basic dictionaries etc , or enhancing nlp... instead of having to add pos data by hand , unless absolutely necessary... 

A hybrid Python + Rust/PyO3 plugin for **Weblate** that integrates:
- **Outbound SPARQL & TMX Sync (`SparqlPosTmxAddon`):** Runs pure-Rust `candle` POS tagging and `whatlang`/`lingua` language verification on saved translations, syncs validated pairs to `weblate.memory`, and pushes `OntoLex-Lemon` + `NIF` triples to a SPARQL 1.1 endpoint.
- **Inbound Federated SPARQL Machinery (`FederatedSparqlMachinery`):** Queries your local triplestore and federates across **DBnary (Wiktionary)**, **Wikidata Lexemes**, **EU Cellar (EuroVoc)**, and **Japan Search**, filtered by the source string's Part-of-Speech (`lexinfo:partOfSpeech`).

## Installation

Install from PyPI (or build locally with `uv build`):

```bash
uv pip install weblate-sparql-pos
```

## Weblate Configuration (`settings_override.py`)

Add the following to your Weblate `settings_override.py` (or `settings.py`):

```python
# 1. Register the Django app (enables Celery task discovery & system checks)
INSTALLED_APPS += ("weblate_sparql_pos",)

# 2. Register the Weblate Add-on (outbound POS tagging, Memory sync & SPARQL UPDATE)
WEBLATE_ADDONS += ("weblate_sparql_pos.addons.SparqlPosTmxAddon",)

# 3. Register the Machinery backend (inbound POS-filtered federated SPARQL lookups)
WEBLATE_MACHINERY += ("weblate_sparql_pos.machinery.FederatedSparqlMachinery",)

# 4. Endpoint & NLP Settings
WEBLATE_SPARQL_ENDPOINT = "http://127.0.0"
WEBLATE_SPARQL_QUERY_ENDPOINT = "http://127.0.0"
WEBLATE_SPARQL_ENABLE_FEDERATION = True
WEBLATE_SPARQL_SYNC_MEMORY = True
WEBLATE_SPARQL_POS_MODEL = "vblagoje/bert-english-uncased-finetuned-pos"
WEBLATE_SPARQL_USER_AGENT = "Weblate-SPARQL-POS/0.1 (contact@yourdomain.org)"
```

Once restarted, open any component in Weblate and enable **SPARQL & Rust POS Tagger** under **Manage → Add-ons**.

## Building from Source

Requires Python 3.11+, `uv`, and a Rust toolchain (`cargo`):

```bash
uv build
```

## Well-Known Public SPARQL Endpoints

When `WEBLATE_SPARQL_ENABLE_FEDERATION = True` is configured, `FederatedSparqlMachinery` queries your local triplestore and federates across public linguistic and institutional nodes via `SERVICE SILENT` blocks. You can also query or add any of the following endpoints to your local federation hub:

### Linguistic & Lexical Knowledge Graphs

| Endpoint | SPARQL URL | Vocabularies / Schema | Best Used For |
| :--- | :--- | :--- | :--- |
| **[DBnary (Wiktionary RDF)](https://kaiko.getalp.org/about-dbnary/)** | `http://kaiko.getalp.org/sparql` | `ontolex`, `lexinfo`, `dbnary`, `olia` | Multilingual Wiktionary entries, POS tags (`lexinfo:partOfSpeech`), senses, and translations across 28 languages. |
| **[Wikidata Query Service](https://query.wikidata.org/)** (v1) | `https://query.wikidata.org/sparql` | `wd`, `wdt`, `ontolex`, `wikibase` | Entity labels (`rdfs:label`) and Wikidata Lexemes (`wikibase:lemma`, `wikibase:lexicalCategory`). |
| **Wikidata QLever** (v2) | `https://query-next.wikidata.org/sparql` | `wd`, `wdt`, `ontolex`, `wikibase` | Next-generation QLever backend for Wikidata (v1 → v2 migration runs through 2026–2027). |
| **DBpedia (Global & Localized)** | `https://dbpedia.org` (`ja.dbpedia.org/sparql`, `fr.dbpedia.org/sparql`, `de.dbpedia.org/sparql`) | `rdfs`, `dbo`, `skos` | Cross-lingual Wikipedia entity labels and abstracts. |

### Institutional, Terminological & Cultural Graphs

| Endpoint | SPARQL URL | Vocabularies / Schema | Best Used For |
| :--- | :--- | :--- | :--- |
| **[EU Publications Office (Cellar)](https://op.europa.eu/en/web/cellar/cellar-data/metadata/knowledge-graph)** | `https://publications.europa.eu/webapi/rdf/sparql` | `cdm`, `skos`, `dct` | Official EU legal acts, EuroVoc concepts, and multilingual terminology across 24+ EU languages. |
| **European Data Portal (EDP)** | `https://data.europa.eu/data/sparql` | `dcat`, `skos`, `dct` | EU public-sector dataset metadata and multilingual controlled vocabularies. |
| **[Japan Search (JPS)](https://jpsearch.go.jp/static/developer/en.html)** | `https://jpsearch.go.jp/rdf/sparql/` | `jps`, `schema`, `skos`, `rdfs` | Japanese cultural, bibliographic, and archival RDF metadata (~1.58B triples). |
| **Japan e-Stat LOD** | `http://data.e-stat.go.jp/lod/sparql/alldata/query` | `qb`, `rdfs`, `skos` | Japanese government statistical classifications and bilingual labels. |
| **Getty Vocabularies (AAT / TGN / ULAN)** | `http://vocab.getty.edu/sparql` | `skos`, `gvp`, `xl` | Multilingual art, architecture, cultural heritage, and geographic terminology. |
| **NIH MeSH (Medical Subject Headings)** | `http://id.nlm.nih.gov/mesh/sparql` | `meshv`, `rdfs`, `skos` | Biomedical and clinical multilingual terminology. |

### Federation Best Practices
* **Always Route Through a Local Hub:** Point `WEBLATE_SPARQL_QUERY_ENDPOINT` to a local triplestore (such as Apache Jena Fuseki, Oxigraph, or GraphDB) rather than querying public endpoints directly from Weblate's web workers.
* **Wrap Remote Calls in `SERVICE SILENT`:** Public endpoints enforce strict query timeouts and rate limits. Using `SERVICE SILENT <...>` ensures a slow or rate-limited external node degrades gracefully without failing the entire suggestion lookup.
* **Set a Descriptive `User-Agent`:** Wikidata and EU endpoints reject default `Python-urllib` user agents. Always configure `WEBLATE_SPARQL_USER_AGENT` with a project identifier and contact URL or email.
