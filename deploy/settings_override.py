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
