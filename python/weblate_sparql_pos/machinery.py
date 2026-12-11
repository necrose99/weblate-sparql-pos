"""Weblate Machinery backend for POS-filtered federated SPARQL lookups."""

from django.conf import settings
from SPARQLWrapper import JSON, SPARQLWrapper
from weblate.machinery.base import BaseMachinery, DownloadTranslations

from . import analyze_segment

# Map Universal Dependencies POS tags (from Rust/Candle) to LexInfo IRIs
UD_TO_LEXINFO = {
    "NOUN": "http://lexinfo.net",
    "PROPN": "http://lexinfo.net",
    "VERB": "http://lexinfo.net",
    "ADJ": "http://lexinfo.net",
    "ADV": "http://lexinfo.net",
    "ADP": "http://lexinfo.net",
    "CONJ": "http://lexinfo.net",
    "CCONJ": "http://lexinfo.net",
    "NUM": "http://lexinfo.net",
}

# Map UD POS tags to Wikidata Lexeme Q-items for wikibase:lexicalCategory
UD_TO_WIKIDATA_POS = {
    "NOUN": "Q1084",
    "PROPN": "Q147276",
    "VERB": "Q24905",
    "ADJ": "Q34698",
    "ADV": "Q380057",
}


def _escape_sparql_literal(value: str) -> str:
    """Safely escape string literals for SPARQL 1.1 queries."""
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def _normalize_lang(code: str) -> str:
    """Normalize Weblate locale codes (e.g., 'ja_JP' -> 'ja', 'pt_BR' -> 'pt')."""
    return code.replace("_", "-").split("-")[0].lower()


class FederatedSparqlMachinery(BaseMachinery):
    """Queries local and federated public SPARQL nodes filtered by Rust POS analysis."""

    name = "Federated SPARQL (Local / DBnary / Wikidata / EU / JP)"
    max_score = 95

    def __init__(self) -> None:
        super().__init__()
        self.query_endpoint = getattr(
            settings,
            "WEBLATE_SPARQL_QUERY_ENDPOINT",
            "http://127.0.0",
        )
        self.user_agent = getattr(
            settings,
            "WEBLATE_SPARQL_USER_AGENT",
            "Weblate-SPARQL-POS/0.1 (https://weblate.org)",
        )
        self.enable_federation = getattr(
            settings, "WEBLATE_SPARQL_ENABLE_FEDERATION", True
        )

    def _detect_primary_pos(self, text: str) -> tuple[str | None, str | None]:
        """Use Rust/Candle POS tagger to extract the head POS tag for short terms/phrases."""
        model_id = getattr(
            settings,
            "WEBLATE_SPARQL_POS_MODEL",
            "vblagoje/bert-english-uncased-finetuned-pos",
        )
        analysis = analyze_segment(text, model_id=model_id)
        if not analysis.tokens:
            return None, None

        # For single words or short UI terms, take the highest-confidence content token
        content_tokens = [
            t for t in analysis.tokens if t.pos in UD_TO_LEXINFO
        ]
        target_tok = content_tokens[0] if content_tokens else analysis.tokens[0]
        return target_tok.pos, UD_TO_LEXINFO.get(target_tok.pos)

    def _build_federated_query(
        self,
        text: str,
        src_lang: str,
        tgt_lang: str,
        ud_pos: str | None,
        lexinfo_iri: str | None,
    ) -> str:
        safe_text = _escape_sparql_literal(text.strip())
        pos_filter_local = (
            f"?entry lexinfo:partOfSpeech <{lexinfo_iri}> ." if lexinfo_iri else ""
        )
        wd_pos_q = UD_TO_WIKIDATA_POS.get(ud_pos or "")
        wd_pos_filter = (
            f"?lexeme wikibase:lexicalCategory wd:{wd_pos_q} ." if wd_pos_q else ""
        )

        # If federation is disabled, only query your local triplestore
        if not self.enable_federation:
            return f"""
            PREFIX ontolex: <http://w3.org>
            PREFIX lexinfo: <http://lexinfo.net>
            PREFIX rdfs: <http://w3.org>

            SELECT DISTINCT ?target ?sourceNode WHERE {{
              ?entry a ontolex:LexicalEntry ;
                     rdfs:label "{safe_text}"@{src_lang} ;
                     rdfs:label ?target .
              {pos_filter_local}
              FILTER(LANG(?target) = "{tgt_lang}")
              BIND("Local SPARQL" AS ?sourceNode)
            }} LIMIT 5
            """

        # Federated UNION across:
        # 1. Local Triplestore (your POS-tagged TMX/OntoLex graph)
        # 2. DBnary / Wiktionary (http://getalp.org)
        # 3. Wikidata Entities & Lexemes (https://wikidata.org)
        # 4. EU Cellar / EuroVoc (https://europa.eu)
        # 5. Japan Search (https://jpsearch.go.jp) when ja is involved
        jp_block = ""
        if "ja" in (src_lang, tgt_lang):
            jp_block = f"""
            UNION {{
              SERVICE SILENT <https://jpsearch.go.jp> {{
                ?item rdfs:label "{safe_text}"@{src_lang} ;
                      rdfs:label ?target .
                FILTER(LANG(?target) = "{tgt_lang}")
                BIND("Japan Search" AS ?sourceNode)
              }}
            }}
            """

        return f"""
        PREFIX ontolex: <http://w3.org>
        PREFIX lexinfo: <http://lexinfo.net>
        PREFIX dbnary: <http://getalp.org>
        PREFIX rdfs: <http://w3.org>
        PREFIX skos: <http://w3.org>
        PREFIX wd: 
        PREFIX wikibase: <http://wikiba.se>
        PREFIX dct: <http://purl.org>

        SELECT DISTINCT ?target ?sourceNode WHERE {{
          {{
            ?entry rdfs:label "{safe_text}"@{src_lang} ;
                   rdfs:label ?target .
            {pos_filter_local}
            FILTER(LANG(?target) = "{tgt_lang}")
            BIND("Local SPARQL" AS ?sourceNode)
          }}
          UNION {{
            SERVICE SILENT <http://getalp.org> {{
              ?entry a ontolex:LexicalEntry ;
                     rdfs:label "{safe_text}"@{src_lang} ;
                     dbnary:describes ?sense .
              {pos_filter_local}
              ?trans dbnary:isTranslationOf ?sense ;
                     dbnary:writtenForm ?target .
              FILTER(LANG(?target) = "{tgt_lang}")
              BIND("DBnary/Wiktionary" AS ?sourceNode)
            }}
          }}
          UNION {{
            SERVICE SILENT <https://wikidata.org> {{
              {{
                ?item rdfs:label "{safe_text}"@{src_lang} ;
                      rdfs:label ?target .
                FILTER(LANG(?target) = "{tgt_lang}")
              }} UNION {{
                ?lexeme a ontolex:LexicalEntry ;
                        wikibase:lemma "{safe_text}"@{src_lang} ;
                        ontolex:sense ?wdSense .
                {wd_pos_filter}
                ?wdSense skos:Concept ?concept .
                ?tgtLex ontolex:sense/skos:Concept ?concept ;
                        wikibase:lemma ?target .
                FILTER(LANG(?target) = "{tgt_lang}")
              }}
              BIND("Wikidata" AS ?sourceNode)
            }}
          }}
          UNION {{
            SERVICE SILENT <https://europa.eu> {{
              ?concept skos:prefLabel "{safe_text}"@{src_lang} ;
                       skos:prefLabel ?target .
              FILTER(LANG(?target) = "{tgt_lang}")
              BIND("EU Cellar/EuroVoc" AS ?sourceNode)
            }}
          }}
          {jp_block}
        }} LIMIT 10
        """

    def download_translations(
        self,
        source_language,
        target_language,
        texts,
        unit,
        user,
        threshold: int = 75,
    ) -> DownloadTranslations:
        src_lang = _normalize_lang(source_language)
        tgt_lang = _normalize_lang(target_language)

        sparql = SPARQLWrapper(self.query_endpoint)
        sparql.setReturnFormat(JSON)
        sparql.agent = self.user_agent
        sparql.setTimeout(8)

        for text in texts:
            cleaned = text.strip()
            if not cleaned:
                continue

            ud_pos, lexinfo_iri = self._detect_primary_pos(cleaned)
            query = self._build_federated_query(
                cleaned, src_lang, tgt_lang, ud_pos, lexinfo_iri
            )
            sparql.setQuery(query)

            try:
                response = sparql.query().convert()
            except Exception:
                # Fail gracefully so other Weblate machinery backends still render
                continue

            seen = set()
            for binding in response.get("results", {}).get("bindings", []):
                target_val = binding.get("target", {}).get("value", "").strip()
                node_name = binding.get("sourceNode", {}).get("value", "SPARQL")
                if not target_val or target_val in seen:
                    continue
                seen.add(target_val)

                pos_suffix = f" [{ud_pos}]" if ud_pos else ""
                yield {
                    "text": target_val,
                    "quality": 92 if node_name == "Local SPARQL" else 85,
                    "service": f"{node_name}{pos_suffix}",
                    "source": cleaned,
                }
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class LanguageCodes:
    raw: str
    iso1: str | None = None
    iso3: str | None = None
    glottocode: str | None = None
    wals_code: str | None = None

    @property
    def preferred_rdf_tag(self) -> str:
        """BCP-47 / RDF language tag: prefers ISO 639-1, falls back to ISO 639-3."""
        return self.iso1 or self.iso3 or self.raw

    @property
    def dbnary_tags(self) -> list[str]:
        """DBnary uses ISO 639-1 for major languages and ISO 639-3 for smaller ones."""
        tags = []
        if self.iso1:
            tags.append(self.iso1)
        if self.iso3 and self.iso3 not in tags:
            tags.append(self.iso3)
        return tags or [self.raw]
