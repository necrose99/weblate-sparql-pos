INSTALLED_APPS += ("weblate_sparql_pos",)

WEBLATE_ADDONS += ("weblate_sparql_pos.addons.SparqlPosTmxAddon",)

WEBLATE_MACHINERY += ("weblate_sparql_pos.machinery.FederatedSparqlMachinery",)

# Internal Docker network DNS resolves 'fuseki' directly
WEBLATE_SPARQL_ENDPOINT = "http://fuseki:3030/weblate/update"
WEBLATE_SPARQL_QUERY_ENDPOINT = "http://fuseki:3030/weblate/sparql"
WEBLATE_SPARQL_ENABLE_FEDERATION = True
WEBLATE_SPARQL_SYNC_MEMORY = True
WEBLATE_SPARQL_POS_MODEL = "vblagoje/bert-english-uncased-finetuned-pos"
WEBLATE_SPARQL_USER_AGENT = "Weblate-SPARQL-POS/0.1 (admin@example.org)"
from celery.schedules import crontab

CELERY_BEAT_SCHEDULE["sync-linguistic-ttl-graphs"] = {
    "task": "weblate_sparql_pos.tasks.sync_linguistic_ttl_graphs",
    "schedule": crontab(hour=3, minute=30, day_of_week="sunday"),
    "kwargs": {
        "wals_languoids": ["eng", "jpn", "fra", "deu", "spa", "zho", "rus", "ara"],
        "include_glottolog": True,
        "include_wikidata_languages": True,
    },
}
