import sys

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

client = APIClient()
client.force_authenticate(user=get_user_model().objects.filter(is_active=True).first())
response = client.get("/api/v1/listas/1/exportar/?formato=csv", HTTP_HOST="localhost")
assert response.status_code == 200
sys.stdout.buffer.write(response.content)
