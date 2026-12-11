"""Unit tests for weblate-sparql-pos tasks, machinery, and language guards."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import pytest

from weblate_sparql_pos.machinery import FederatedSparqlMachinery, _escape_sparql_literal
from weblate_sparql_pos.tasks import _push_rdf_to_sparql, _verify_target_language


def test_sparql_literal_escaping():
    raw = 'Save "file"\nLine 2\\path'
    escaped = _escape_sparql_literal(raw)
    assert '\\"file\\"' in escaped
    assert "\\n" in escaped
    assert "\\\\path" in escaped


def test_verify_target_language_accepts_matching_whatlang():
    assert _verify_target_language(
        text="Enregistrer les modifications",
        expected_lang="fr",
        detected_iso3="fra",
        whatlang_conf=0.92,
        min_confidence=0.70,
    )


def test_verify_target_language_rejects_mismatch():
    assert not _verify_target_language(
        text="This is still in English",
        expected_lang="de",
        detected_iso3="eng",
        whatlang_conf=0.98,
        min_confidence=0.70,
    )


@patch("weblate_sparql_pos.tasks.SPARQLWrapper")
def test_push_rdf_to_sparql_builds_ontolex_triples(mock_sparql_cls):
    mock_client = MagicMock()
    mock_sparql_cls.return_value = mock_client

    src_tokens = [SimpleNamespace(word="Save", pos="VERB", score=0.99)]
    tgt_tokens = [SimpleNamespace(word="Enregistrer", pos="VERB", score=0.97)]

    _push_rdf_to_sparql(
        unit_id=42,
        source_text="Save",
        target_text="Enregistrer",
        context="https://example.org",
        src_lang="en",
        tgt_lang="fr",
        src_tokens=src_tokens,
        tgt_tokens=tgt_tokens,
        sparql_update_url="http://127.0.0",
        graph_uri="https://example.org",
    )

    mock_client.setQuery.assert_called_once()
    query_sent = mock_client.setQuery.call_args[0][0]

    assert "https://example.org" in query_sent
    assert "http://lexinfo.net" in query_sent
    assert '"Enregistrer"@fr' in query_sent
    assert "GRAPH <https://example.org>" in query_sent
    mock_client.query.assert_called_once()


@patch("weblate_sparql_pos.machinery.SPARQLWrapper")
@patch("weblate_sparql_pos.machinery.analyze_segment")
def test_federated_machinery_filters_by_pos(mock_analyze, mock_sparql_cls):
    mock_analyze.return_value = SimpleNamespace(
        detected_lang="eng",
        lang_confidence=0.99,
        tokens=[SimpleNamespace(word="run", pos="VERB", score=0.98)],
    )

    mock_client = MagicMock()
    mock_client.query.return_value.convert.return_value = {
        "results": {
            "bindings": [
                {
                    "target": {"value": "exécuter"},
                    "sourceNode": {"value": "DBnary/Wiktionary"},
                }
            ]
        }
    }
    mock_sparql_cls.return_value = mock_client

    machinery = FederatedSparqlMachinery()
    results = list(
        machinery.download_translations(
            source_language="en",
            target_language="fr",
            texts=["run"],
            unit=None,
            user=None,
        )
    )

    assert len(results) == 1
    assert results[0]["text"] == "exécuter"
    assert results[0]["service"] == "DBnary/Wiktionary [VERB]"
    assert "wd:Q24905" in mock_client.setQuery.call_args[0][0]
