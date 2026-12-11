"""Celery tasks for Rust POS tagging, language verification, weblate.memory, and SPARQL sync."""
#tasks.py
import logging
from celery import shared_task
from django.conf import settings
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, RDFS, XSD
from SPARQLWrapper import POST, SPARQLWrapper
from weblate.lang.models import Language
from weblate.memory.models import Memory

from . import analyze_segment
from .machinery import UD_TO_LEXINFO, _normalize_lang

logger = logging.getLogger(__name__)

# Standard RDF linguistic & TMX namespaces
NIF = Namespace("http://uni-leipzig.org")
ONTOLEX = Namespace("http://w3.org")
LEXINFO = Namespace("http://lexinfo.net")
TMX = Namespace("http://example.org")

# Map ISO 639-3 codes (returned by whatlang) to ISO 639-1 codes (used by Weblate)
ISO3_TO_ISO1 = {
    "eng": "en",
    "fra": "fr",
    "deu": "de",
    "spa": "es",
    "ita": "it",
    "por": "pt",
    "rus": "ru",
    "jpn": "ja",
    "cmn": "zh",
    "zho": "zh",
    "kor": "ko",
    "ara": "ar",
    "nld": "nl",
    "pol": "pl",
    "swe": "sv",
    "ukr": "uk",
}


def _verify_target_language(
    text: str,
    expected_lang: str,
    detected_iso3: str | None,
    whatlang_conf: float,
    min_confidence: float,
) -> bool:
    """Validate target language using Rust whatlang output with lingua-py fallback on short strings."""
    expected_norm = _normalize_lang(expected_lang)

    # 1. Check fast Rust whatlang result first
    if detected_iso3:
        detected_iso1 = ISO3_TO_ISO1.get(detected_iso3.lower(), detected_iso3.lower())
        if detected_iso1 == expected_norm and whatlang_conf >= min_confidence:
            return True

    # 2. Fallback to lingua-py for short UI strings (1–3 words) where n-grams need extra precision
    try:
        from lingua import LanguageDetectorBuilder

        detector = LanguageDetectorBuilder.from_all_languages().build()
        conf_values = detector.compute_language_confidence_values(text)
        if conf_values:
            top = conf_values[0]
            top_iso1 = top.language.iso_code_639_1.name.lower()
            if top_iso1 == expected_norm and top.value >= min_confidence:
                return True
    except ImportError:
        # lingua-py is optional; rely on whatlang confidence if not installed
        pass

    # Allow very short single-token strings (e.g., "OK", "ID") if confidence threshold is relaxed
    return len(text.split()) == 1 and min_confidence <= 0.5


def _sync_weblate_memory(
    source_text: str,
    target_text: str,
    src_code: str,
    tgt_code: str,
    origin: str = "sparql-pos-rust",
) -> None:
    """Upsert validated translation pair into Weblate's internal translation memory."""
    try:
        src_lang = Language.objects.get(code=src_code)
        tgt_lang = Language.objects.get(code=tgt_code)
    except Language.DoesNotExist:
        logger.warning("Skipping Memory sync: unknown language pair %s -> %s", src_code, tgt_code)
        return

    # category=1 corresponds to Weblate's shared/imported memory pool
    Memory.objects.update_or_create(
        source=source_text,
        source_language=src_lang,
        target_language=tgt_lang,
        origin=origin,
        defaults={
            "target": target_text,
            "category": 1,
            "status": Memory.STATUS_ACTIVE,
        },
    )


def _push_rdf_to_sparql(
    unit_id: int,
    source_text: str,
    target_text: str,
    context: str,
    src_lang: str,
    tgt_lang: str,
    src_tokens: list,
    tgt_tokens: list,
    sparql_update_url: str,
    graph_uri: str = "",
) -> None:
    """Build OntoLex + NIF + TMX triples via rdflib and execute an idempotent SPARQL UPDATE."""
    g = Graph()

    # Link directly to an external ontology IRI if provided in Weblate's context field
    if context.startswith(("http://", "https://")):
        subject_uri = URIRef(context.strip())
    else:
        subject_uri = URIRef(f"http://example.org{unit_id}")

    src_norm = _normalize_lang(src_lang)
    tgt_norm = _normalize_lang(tgt_lang)

    g.add((subject_uri, RDF.type, TMX.TranslationUnit))
    g.add((subject_uri, RDF.type, ONTOLEX.LexicalEntry))
    g.add((subject_uri, RDFS.label, Literal(source_text, lang=src_norm)))
    g.add((subject_uri, RDFS.label, Literal(target_text, lang=tgt_norm)))

    # Attach source-side POS tokens
    for idx, tok in enumerate(src_tokens):
        tok_uri = URIRef(f"{subject_uri}/src_token/{idx}")
        g.add((subject_uri, NIF.word, tok_uri))
        g.add((tok_uri, NIF.anchorOf, Literal(tok.word, lang=src_norm)))
        g.add((tok_uri, NIF.posTag, Literal(tok.pos)))
        g.add((tok_uri, TMX.confidence, Literal(round(tok.score, 4), datatype=XSD.float)))
        if tok.pos in UD_TO_LEXINFO:
            g.add((tok_uri, LEXINFO.partOfSpeech, URIRef(UD_TO_LEXINFO[tok.pos])))
            # For single-word UI labels, also annotate the parent LexicalEntry POS
            if len(src_tokens) == 1:
                g.add((subject_uri, LEXINFO.partOfSpeech, URIRef(UD_TO_LEXINFO[tok.pos])))

    # Attach target-side POS tokens
    for idx, tok in enumerate(tgt_tokens):
        tok_uri = URIRef(f"{subject_uri}/tgt_token/{idx}")
        g.add((subject_uri, NIF.word, tok_uri))
        g.add((tok_uri, NIF.anchorOf, Literal(tok.word, lang=tgt_norm)))
        g.add((tok_uri, NIF.posTag, Literal(tok.pos)))
        g.add((tok_uri, TMX.confidence, Literal(round(tok.score, 4), datatype=XSD.float)))
        if tok.pos in UD_TO_LEXINFO:
            g.add((tok_uri, LEXINFO.partOfSpeech, URIRef(UD_TO_LEXINFO[tok.pos])))

    nt_payload = g.serialize(format="nt")

    # Delete stale triples for this unit/language before inserting updated analysis
    if graph_uri:
        update_query = f"""
        PREFIX rdfs: <http://w3.org>
        WITH <{graph_uri}>
        DELETE {{
          <{subject_uri}> rdfs:label ?oldLabel .
          <{subject_uri}> ?p ?tok .
          ?tok ?tp ?to .
        }}
        WHERE {{
          OPTIONAL {{
            <{subject_uri}> rdfs:label ?oldLabel .
            FILTER(LANG(?oldLabel) = "{tgt_norm}")
          }}
          OPTIONAL {{
            <{subject_uri}> ?p ?tok .
            FILTER(STRSTARTS(STR(?tok), "{subject_uri}/"))
            ?tok ?tp ?to .
          }}
        }};
        INSERT DATA {{
          GRAPH <{graph_uri}> {{
            {nt_payload}
          }}
        }}
        """
    else:
        update_query = f"""
        PREFIX rdfs: <http://w3.org>
        DELETE {{
          <{subject_uri}> rdfs:label ?oldLabel .
          <{subject_uri}> ?p ?tok .
          ?tok ?tp ?to .
        }}
        WHERE {{
          OPTIONAL {{
            <{subject_uri}> rdfs:label ?oldLabel .
            FILTER(LANG(?oldLabel) = "{tgt_norm}")
          }}
          OPTIONAL {{
            <{subject_uri}> ?p ?tok .
            FILTER(STRSTARTS(STR(?tok), "{subject_uri}/"))
            ?tok ?tp ?to .
          }}
        }};
        INSERT DATA {{
          {nt_payload}
        }}
        """

    sparql = SPARQLWrapper(sparql_update_url)
    sparql.setMethod(POST)
    sparql.agent = getattr(
        settings,
        "WEBLATE_SPARQL_USER_AGENT",
        "Weblate-SPARQL-POS/0.1 (https://weblate.org)",
    )
    sparql.setQuery(update_query)
    sparql.query()


@shared_task(
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def process_unit_pos_and_sparql(
    unit_id: int,
    source_text: str,
    target_text: str,
    context: str,
    src_lang: str,
    tgt_lang: str,
    sparql_update_url: str,
    graph_uri: str = "",
    min_lang_confidence: float = 0.70,
    sync_memory: bool = True,
) -> dict:
    """Run Rust/Candle POS analysis, verify target language, update Memory, and push to SPARQL."""
    model_id = getattr(
        settings,
        "WEBLATE_SPARQL_POS_MODEL",
        "vblagoje/bert-english-uncased-finetuned-pos",
    )

    # 1. Analyze both source and target segments via Rust/Candle + whatlang
    src_analysis = analyze_segment(source_text, model_id=model_id)
    tgt_analysis = analyze_segment(target_text, model_id=model_id)

    # 2. Guard against wrong-language translations before polluting Memory or SPARQL
    is_valid_lang = _verify_target_language(
        text=target_text,
        expected_lang=tgt_lang,
        detected_iso3=tgt_analysis.detected_lang,
        whatlang_conf=tgt_analysis.lang_confidence,
        min_confidence=min_lang_confidence,
    )
    if not is_valid_lang:
        logger.info(
            "Skipped unit %s: target language mismatch (expected=%s, detected=%s, conf=%.2f)",
            unit_id,
            tgt_lang,
            tgt_analysis.detected_lang,
            tgt_analysis.lang_confidence,
        )
        return {"status": "skipped_lang_mismatch", "unit_id": unit_id}

    # 3. Populate Weblate's internal translation memory if enabled
    if sync_memory and getattr(settings, "WEBLATE_SPARQL_SYNC_MEMORY", True):
        _sync_weblate_memory(
            source_text=source_text,
            target_text=target_text,
            src_code=src_lang,
            tgt_code=tgt_lang,
        )

    # 4. Push OntoLex + NIF + TMX triples to the SPARQL endpoint
    _push_rdf_to_sparql(
        unit_id=unit_id,
        source_text=source_text,
        target_text=target_text,
        context=context,
        src_lang=src_lang,
        tgt_lang=tgt_lang,
        src_tokens=src_analysis.tokens,
        tgt_tokens=tgt_analysis.tokens,
        sparql_update_url=sparql_update_url,
        graph_uri=graph_uri,
    )

    return {
        "status": "synced",
        "unit_id": unit_id,
        "src_tokens": len(src_analysis.tokens),
        "tgt_tokens": len(tgt_analysis.tokens),
    }
import gzip
from urllib.parse import urlencode
import requests


def _upload_ttl_to_fuseki(
    ttl_bytes: bytes,
    graph_store_url: str,
    graph_uri: str,
    user_agent: str,
) -> None:
    """Replace a named graph in Fuseki via the SPARQL 1.1 Graph Store HTTP Protocol (PUT)."""
    resp = requests.put(
        graph_store_url,
        params={"graph": graph_uri},
        data=ttl_bytes,
        headers={
            "Content-Type": "text/turtle; charset=utf-8",
            "User-Agent": user_agent,
        },
        timeout=60,
    )
    resp.raise_for_status()


@shared_task(
    autoretry_for=(requests.RequestException,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def sync_linguistic_ttl_graphs(
    wals_languoids: list[str] | None = None,
    include_glottolog: bool = True,
    include_wikidata_languages: bool = True,
) -> dict:
    """
    Fetch external linguistic Turtle (.ttl / .ttl.gz) datasets and load them into
    named graphs in the local Fuseki Graph Store (/data).
    """
    # Derive Fuseki Graph Store URL (e.g., http://fuseki:3030/weblate/data)
    base_endpoint = getattr(
        settings,
        "WEBLATE_SPARQL_ENDPOINT",
        "http://127.0.0",
    ).rsplit("/", 1)[0]
    graph_store_url = f"{base_endpoint}/data"
    user_agent = getattr(
        settings,
        "WEBLATE_SPARQL_USER_AGENT",
        "Weblate-SPARQL-POS/0.1 (https://weblate.org)",
    )

    synced = {}

    # 1. Glottolog full language taxonomy (.ttl.gz)
    if include_glottolog:
        glottolog_url = "https://glottolog.org"
        resp = requests.get(glottolog_url, headers={"User-Agent": user_agent}, timeout=60)
        resp.raise_for_status()
        ttl_raw = gzip.decompress(resp.content)
        _upload_ttl_to_fuseki(
            ttl_bytes=ttl_raw,
            graph_store_url=graph_store_url,
            graph_uri="https://glottolog.org",
            user_agent=user_agent,
        )
        synced["glottolog_bytes"] = len(ttl_raw)

    # 2. WALS Online languoid .ttl resources (e.g., ["eng", "jpn", "fra", "deu", "spa"])
    if wals_languoids:
        combined_wals = bytearray()
        for code in wals_languoids:
            wals_url = f"https://wals.info_{code}.ttl"
            resp = requests.get(
                wals_url,
                headers={"Accept": "text/turtle", "User-Agent": user_agent},
                timeout=30,
            )
            if resp.status_code == 200:
                combined_wals.extend(resp.content)
                combined_wals.extend(b"\n")
        if combined_wals:
            _upload_ttl_to_fuseki(
                ttl_bytes=bytes(combined_wals),
                graph_store_url=graph_store_url,
                graph_uri="https://wals.info",
                user_agent=user_agent,
            )
            synced["wals_bytes"] = len(combined_wals)

    # 3. Wikidata QLever CONSTRUCT snapshot (ISO 639-1 / ISO 639-3 / Glottocode / WALS crosswalk)
    if include_wikidata_languages:
        construct_query = """
        PREFIX wd: 
        PREFIX wdt: <http://wikidata.org>
        PREFIX rdfs: <http://w3.org>
        PREFIX skos: <http://w3.org>

        CONSTRUCT {
          ?lang a wd:Q34770 ;
                rdfs:label ?label ;
                wdt:P218 ?iso1 ;
                wdt:P220 ?iso3 ;
                wdt:P1394 ?glottocode ;
                wdt:P1466 ?walsCode .
        }
        WHERE {
          ?lang wdt:P220 ?iso3 .
          OPTIONAL { ?lang wdt:P218 ?iso1 . }
          OPTIONAL { ?lang wdt:P1394 ?glottocode . }
          OPTIONAL { ?lang wdt:P1466 ?walsCode . }
          OPTIONAL { ?lang rdfs:label ?label . FILTER(LANG(?label) = "en") }
        }
        """
        qlever_url = "https://wikidata.org"
        resp = requests.post(
            qlever_url,
            data=urlencode({"query": construct_query}),
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "text/turtle",
                "User-Agent": user_agent,
            },
            timeout=60,
        )
        resp.raise_for_status()
        _upload_ttl_to_fuseki(
            ttl_bytes=resp.content,
            graph_store_url=graph_store_url,
            graph_uri="https://wikidata.org",
            user_agent=user_agent,
        )
        synced["wikidata_lang_bytes"] = len(resp.content)

    logger.info("Completed linguistic TTL graph sync: %s", synced)
    return synced
