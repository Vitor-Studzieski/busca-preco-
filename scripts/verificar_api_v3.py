import csv
import io
import json
from collections import Counter, defaultdict

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

user = get_user_model().objects.filter(is_active=True, is_superuser=True).first()
if user is None:
    user = get_user_model().objects.filter(is_active=True).first()
assert user, "Nenhum usuário ativo para validar a API"
client = APIClient()
client.force_authenticate(user=user)
response = client.get("/api/v1/listas/1/comparacao/", HTTP_HOST="localhost")
assert response.status_code == 200, response.status_code
data = response.json()
counts = defaultdict(Counter)
for row in data["results"]:
    for cell in row["cells"]:
        c = counts[cell["retailer"]["slug"]]
        exact = cell["state"] == "comparavel" and cell["equivalence"] == "exato"
        similar = bool(cell.get("correlacao_auditada"))
        unknown = cell["state"] == "estoque_desconhecido" or bool(cell.get("oferta_estoque_desconhecido"))
        c["pares"] += 1
        c["exatos_disponiveis"] += int(exact)
        c["similares_disponiveis"] += int(similar)
        c["exatos_ou_similares"] += int(exact or similar)
        c["anunciados_estoque_desconhecido"] += int(unknown)
export = client.get("/api/v1/listas/1/exportar/?formato=csv", HTTP_HOST="localhost")
assert export.status_code == 200, export.status_code
reader = csv.DictReader(io.StringIO(export.content.decode("utf-8-sig")), delimiter=";")
export_rows = list(reader)
assert len(export_rows) == sum(c["pares"] for c in counts.values())
print(json.dumps({"produtos_api": data["count"], "linhas_exportacao": len(export_rows),
                  "filiais": counts}, ensure_ascii=False))
