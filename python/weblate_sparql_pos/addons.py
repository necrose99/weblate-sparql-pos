"""Weblate Add-on hook for POS classification, weblate.memory sync, and SPARQL updates."""

from django import forms
from django.conf import settings
from django.utils.translation import gettext_lazy as _
from weblate.addons.base import BaseAddon
from weblate.addons.events import AddonEvent
from weblate.addons.forms import BaseAddonForm

from .tasks import process_unit_pos_and_sparql


class SparqlPosAddonForm(BaseAddonForm):
    """Per-component or project-wide configuration form in Weblate's Add-on UI."""

    sparql_update_url = forms.URLField(
        label=_("SPARQL Update Endpoint"),
        required=True,
        initial=lambda: getattr(
            settings,
            "WEBLATE_SPARQL_ENDPOINT",
            "http://127.0.0",
        ),
        help_text=_(
            "Full HTTP URL of your SPARQL 1.1 Update endpoint (e.g., Fuseki, Oxigraph, GraphDB)."
        ),
    )
    graph_uri = forms.CharField(
        label=_("Named Graph URI (Optional)"),
        required=False,
        initial="http://example.org",
        help_text=_(
            "Optional RDF named graph URI where POS-tagged translation triples will be stored."
        ),
    )
    min_lang_confidence = forms.FloatField(
        label=_("Minimum Language Confidence"),
        min_value=0.0,
        max_value=1.0,
        initial=0.70,
        help_text=_(
            "Minimum whatlang/lingua confidence score (0.0–1.0) required before syncing to memory/SPARQL."
        ),
    )
    sync_weblate_memory = forms.BooleanField(
        label=_("Sync Validated Pairs to Weblate Memory"),
        required=False,
        initial=True,
        help_text=_(
            "Automatically populate weblate.memory when language and POS validation succeed."
        ),
    )
    only_approved = forms.BooleanField(
        label=_("Only Process Approved Strings"),
        required=False,
        initial=False,
        help_text=_(
            "Wait until a reviewer approves the unit before pushing triples to SPARQL."
        ),
    )


class SparqlPosTmxAddon(BaseAddon):
    """Triggers Rust/Candle POS tagging and SPARQL/Memory updates when units are saved."""

    events = {AddonEvent.EVENT_UNIT_POST_SAVE}
    name = "weblate_sparql_pos.sparql_pos_tmx"
    verbose = _("SPARQL & Rust POS Tagger")
    description = _(
        "Classifies words (POS) via Rust/Candle, validates target language, "
        "updates weblate.memory, and pushes OntoLex/NIF triples to a SPARQL endpoint."
    )
    settings_form = SparqlPosAddonForm
    icon = "language.svg"

    def unit_post_save(self, unit, created: bool) -> None:
        # Skip empty/untranslated strings
        if not unit.target or not unit.translated:
            return

        config = self.instance.configuration
        if config.get("only_approved", False) and not unit.approved:
            return

        sparql_url = config.get("sparql_update_url") or getattr(
            settings, "WEBLATE_SPARQL_ENDPOINT", ""
        )
        if not sparql_url:
            return

        process_unit_pos_and_sparql.delay(
            unit_id=unit.id,
            source_text=unit.source,
            target_text=unit.target,
            context=unit.context or "",
            src_lang=unit.translation.component.source_language.code,
            tgt_lang=unit.translation.language.code,
            sparql_update_url=sparql_url,
            graph_uri=config.get("graph_uri", ""),
            min_lang_confidence=float(config.get("min_lang_confidence", 0.70)),
            sync_memory=bool(config.get("sync_weblate_memory", True)),
        )
