# weblate-sparql-pos
# weblate-sparql-pos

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

