"""Django AppConfig and system checks for weblate-sparql-pos."""

from django.apps import AppConfig
from django.conf import settings
from django.core.checks import Error, Warning, register


class WeblateSparqlPosConfig(AppConfig):
    name = "weblate_sparql_pos"
    label = "weblate_sparql_pos"
    verbose_name = "Weblate SPARQL & Rust POS Integration"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        # Ensure Celery discovers tasks.py when Weblate boots
        from . import tasks  # noqa: F401


@register()
def check_sparql_pos_settings(app_configs, **kwargs):
    """Validate extension availability and endpoint settings during Django startup."""
    issues = []

    # 1. Verify the compiled PyO3 extension is importable
    try:
        from . import _rust_nlp  # noqa: F401
    except ImportError as exc:
        issues.append(
            Error(
                f"Rust extension '_rust_nlp' failed to load: {exc}",
                hint="Run 'uv build' or 'uv pip install --no-build-isolation -e .' to compile the crate.",
                id="weblate_sparql_pos.E001",
            )
        )

    # 2. Warn if no local SPARQL update/query endpoint is configured
    sparql_endpoint = getattr(settings, "WEBLATE_SPARQL_ENDPOINT", None)
    if not sparql_endpoint:
        issues.append(
            Warning(
                "WEBLATE_SPARQL_ENDPOINT is not set in Django settings.",
                hint=(
                    "Set WEBLATE_SPARQL_ENDPOINT (e.g., 'http://127.0.0') "
                    "in settings_override.py to enable triplestore sync and federation."
                ),
                id="weblate_sparql_pos.W001",
            )
        )

    return issues
