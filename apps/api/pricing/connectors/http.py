import ipaddress
import socket
import time
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qsl, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from django.conf import settings

from .base import (
    AccessLimited,
    ConnectorError,
    FormatChanged,
    NetworkUnavailable,
    NotFound,
    RequestTimeout,
)

REDIRECT_CODES = {301, 302, 303, 307, 308}
SECRET_QUERY_KEYS = {"api_key", "auth", "password", "secret", "session", "token"}
MAX_RESPONSE_BYTES = 8 * 1024 * 1024


class SafeHTTPClient:
    _robots = {}

    def __init__(self, allowed_hosts: frozenset[str], *, min_interval: float | None = None):
        self.allowed_hosts = frozenset(host.lower() for host in allowed_hosts)
        self.min_interval = (
            settings.COLETA_INTERVALO_MIN_POR_HOST_SEGUNDOS
            if min_interval is None
            else min_interval
        )
        self.request_count = 0

    def validate_url(self, url: str) -> str:
        parts = urlsplit(url)
        hostname = (parts.hostname or "").lower().rstrip(".")
        if (
            parts.scheme != "https"
            or hostname not in self.allowed_hosts
            or parts.username
            or parts.password
            or parts.port not in (None, 443)
            or parts.fragment
        ):
            raise ConnectorError("A URL não pertence ao domínio público permitido.")
        if any(key.lower() in SECRET_QUERY_KEYS for key, _ in parse_qsl(parts.query)):
            raise ConnectorError("A URL contém um parâmetro que não pode ser armazenado.")
        return url

    def _validate_public_dns(self, hostname: str) -> None:
        try:
            records = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
        except OSError as error:
            raise NetworkUnavailable("Não foi possível resolver o domínio do mercado.") from error
        addresses = {record[4][0].split("%", 1)[0] for record in records}
        if not addresses or any(
            not ipaddress.ip_address(address).is_global for address in addresses
        ):
            raise ConnectorError("O domínio resolveu para um endereço que não é público.")

    def _wait_for_host(self, hostname: str) -> None:
        from django.db import transaction
        from django.utils import timezone

        from ..models import HostRateLimit

        while True:
            with transaction.atomic():
                gate, _ = HostRateLimit.objects.get_or_create(hostname=hostname)
                gate = HostRateLimit.objects.select_for_update().get(pk=gate.pk)
                now = timezone.now()
                if gate.paused_until and gate.paused_until > now:
                    raise AccessLimited(gate.last_http or 429, "A rede está pausada.")
                wait = (gate.next_request_at - now).total_seconds()
                if wait <= 0:
                    gate.next_request_at = now + timedelta(seconds=self.min_interval)
                    gate.save(update_fields=["next_request_at"])
                    return
            time.sleep(wait)

    def _pause_host(self, hostname, status):
        from django.utils import timezone

        from ..models import HostRateLimit

        HostRateLimit.objects.update_or_create(
            hostname=hostname,
            defaults={
                "paused_until": timezone.now() + timedelta(minutes=30 if status == 429 else 360),
                "last_http": status,
            },
        )

    def _check_robots(self, url):
        parts = urlsplit(url)
        origin = f"https://{parts.hostname}"
        cached = self._robots.get(origin)
        if not cached or time.monotonic() - cached[0] > 3600:
            try:
                body, _, _ = self._request(
                    "GET",
                    f"{origin}/robots.txt",
                    max_bytes=512 * 1024,
                    headers=None,
                    check_robots=False,
                )
                rules = RobotFileParser()
                rules.parse(body.decode("utf-8", "replace").splitlines())
            except NotFound:
                rules = RobotFileParser()
                rules.parse([])
            self._robots[origin] = (time.monotonic(), rules)
        if not self._robots[origin][1].can_fetch("BuscaPreco", url):
            raise ConnectorError("A consulta foi bloqueada pelas regras de robots.txt.")

    def get(
        self,
        url: str,
        *,
        max_bytes: int = MAX_RESPONSE_BYTES,
        headers: dict[str, str] | None = None,
    ) -> tuple[bytes, str, int]:
        return self._request("GET", url, max_bytes=max_bytes, headers=headers)

    def post_json(
        self,
        url: str,
        payload: dict[str, Any],
        *,
        max_bytes: int = MAX_RESPONSE_BYTES,
        headers: dict[str, str] | None = None,
    ) -> tuple[bytes, str, int]:
        return self._request("POST", url, max_bytes=max_bytes, headers=headers, json_body=payload)

    def _request(
        self,
        method: str,
        url: str,
        *,
        max_bytes: int,
        headers: dict[str, str] | None,
        json_body: dict[str, Any] | None = None,
        check_robots: bool = True,
    ) -> tuple[bytes, str, int]:
        current_url = self.validate_url(url)
        request_headers = {
            "User-Agent": "BuscaPreco/1.0 (public price comparison)",
            "Accept-Language": "pt-BR,pt;q=0.9",
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.5",
        }
        request_headers.update(headers or {})
        for redirect_count in range(4):
            parts = urlsplit(current_url)
            self._validate_public_dns(parts.hostname or "")
            if check_robots:
                self._check_robots(current_url)
            self._wait_for_host(parts.hostname or "")
            try:
                with httpx.Client(
                    timeout=httpx.Timeout(12, connect=4),
                    follow_redirects=False,
                    trust_env=False,
                    headers=request_headers,
                ) as client:
                    self.request_count += 1
                    with client.stream(method, current_url, json=json_body) as response:
                        if response.status_code in (401, 403, 405, 429):
                            self._pause_host(parts.hostname or "", response.status_code)
                            raise AccessLimited(
                                response.status_code,
                                "O mercado limitou o acesso. A rede foi pausada.",
                            )
                        if response.status_code in REDIRECT_CODES:
                            if method != "GET":
                                raise ConnectorError(
                                    "Redirecionamento inesperado na consulta POST."
                                )
                            if redirect_count == 3:
                                raise ConnectorError(
                                    "O mercado excedeu o limite de redirecionamentos."
                                )
                            location = response.headers.get("location")
                            if not location:
                                raise ConnectorError("O redirecionamento não informou um destino.")
                            target = self.validate_url(urljoin(current_url, location))
                            destination = urlsplit(target)
                            if destination.hostname != parts.hostname:
                                same_domain = destination.hostname.removeprefix(
                                    "www."
                                ) == parts.hostname.removeprefix("www.")
                                atacadao_sitemap = (
                                    parts.hostname == "www.atacadao.com.br"
                                    and destination.hostname == "new.atacadao.com.br"
                                    and (
                                        parts.path.startswith("/sitemap")
                                        or parts.path == "/robots.txt"
                                    )
                                    and destination.path == parts.path
                                )
                                if not same_domain and not atacadao_sitemap:
                                    raise ConnectorError("Redirecionamento entre domínios negado.")
                            current_url = target
                            continue
                        if response.status_code == 404:
                            raise NotFound("O produto não foi encontrado no mercado.")
                        if response.status_code >= 500:
                            raise RequestTimeout("O mercado está temporariamente indisponível.")
                        if response.status_code >= 400:
                            raise ConnectorError(
                                f"Resposta HTTP {response.status_code} do mercado."
                            )
                        declared_length = response.headers.get("content-length")
                        if declared_length and int(declared_length) > max_bytes:
                            raise FormatChanged("A resposta excedeu o limite de tamanho.")
                        chunks = []
                        size = 0
                        for chunk in response.iter_bytes():
                            size += len(chunk)
                            if size > max_bytes:
                                raise FormatChanged("A resposta excedeu o limite de tamanho.")
                            chunks.append(chunk)
                        return b"".join(chunks), current_url, response.status_code
            except httpx.TimeoutException as error:
                raise RequestTimeout("A consulta ao mercado excedeu o tempo limite.") from error
            except httpx.RequestError as error:
                raise NetworkUnavailable(
                    "Falha de rede temporária ao consultar o mercado."
                ) from error
        raise ConnectorError("O mercado não retornou uma resposta válida.")
