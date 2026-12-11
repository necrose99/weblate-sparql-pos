"""
Weblate add-on and machinery backend for federated SPARQL,
Rust/Candle POS tagging, and TMX / weblate.memory synchronization.
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("weblate-sparql-pos")
except PackageNotFoundError:
    __version__ = "0.1.0-dev"

try:
    from ._rust_nlp import SegmentAnalysis, TokenPos, analyze_segment
except ImportError as exc:
    raise ImportError(
        "The compiled Rust extension 'weblate_sparql_pos._rust_nlp' could not be loaded. "
        "Build or install the package via 'uv build' or 'uv pip install -e .'."
    ) from exc

default_app_config = "weblate_sparql_pos.apps.WeblateSparqlPosConfig"

__all__ = [
    "__version__",
    "analyze_segment",
    "SegmentAnalysis",
    "TokenPos",
]
