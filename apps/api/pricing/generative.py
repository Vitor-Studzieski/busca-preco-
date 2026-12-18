"""Local inference suggests search terms and candidate matches, never IDs or prices."""

import json
import logging
import os
import re
import threading
import time
from functools import lru_cache

import httpx

from .auto_mapping import _name_match_text

log = logging.getLogger(__name__)
_lock = threading.Lock()
_retry_at = 0.0


@lru_cache(maxsize=2048)
def _generate(endpoint, title):
    response = httpx.post(
        endpoint,
        json={
            "model": "llama",
            "temperature": 0,
            "max_tokens": 28,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Gere apenas uma busca curta para um supermercado brasileiro. "
                        "Use de duas a quatro palavras do produto, incluindo marca e sabor. "
                        "Expanda abreviações. Sem quantidade, preço, pontuação ou explicação. "
                        "Exemplo: ACHOC.TODDYNHO 200ML -> achocolatado toddynho."
                    ),
                },
                {"role": "user", "content": title},
            ],
        },
        timeout=httpx.Timeout(15, connect=2),
        trust_env=False,
    )
    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"]
    if not isinstance(content, str) or not re.fullmatch(r"[A-Za-zÀ-ÿ0-9 -]{3,70}", content):
        return ""
    allowed = set(_name_match_text(title).split())
    selected = [w for w in _name_match_text(content).split() if w in allowed and w.isalpha()]
    return (
        " ".join(dict.fromkeys(selected))
        if 1 <= len(selected) <= 5 and any(len(w) >= 3 for w in selected)
        else ""
    )


@lru_cache(maxsize=2048)
def _select_candidate(endpoint, title, choices_json):
    choices = json.loads(choices_json)
    allowed_choices = [str(choice["index"]) for choice in choices] + ["null"]
    response = httpx.post(
        endpoint,
        json={
            "model": "llama",
            "temperature": 0,
            "max_tokens": 48,
            "response_format": {
                "type": "json_object",
                "schema": {
                    "type": "object",
                    "properties": {
                        "choice": {"type": "string", "enum": allowed_choices},
                    },
                    "required": ["choice"],
                    "additionalProperties": False,
                },
            },
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Compare produtos de supermercado com os resultados da busca. "
                        "Escolha o mesmo produto comercial, mesmo quando "
                        "o cadastro usa abreviações ou descrição curta. Ignore códigos "
                        "internos que não mudem o produto. "
                        "Não escolha o candidato mais parecido se não for o mesmo item. "
                        "Preserve tipo, corte, espécie, marca, sabor, versão, medida e quantidade. "
                        "Candidato mais específico pode corresponder ao cadastro genérico se não "
                        "houver conflito. Se nenhum for igual, escolha null. Não invente "
                        'informação. Responda só JSON curto no formato {"choice": "índice"}. '
                        'Se nenhum candidato for o mesmo produto, use "null". '
                        f"O campo choice deve ser uma das opções {', '.join(allowed_choices)}. "
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {"product": title, "candidates": json.loads(choices_json)},
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                },
            ],
        },
        timeout=httpx.Timeout(35, connect=2),
        trust_env=False,
    )
    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"]
    if not isinstance(content, str):
        return None
    match = re.search(r"\{[^{}]*\}", content)
    if not match:
        return None
    try:
        result = json.loads(match.group())
        choice = result.get("choice")
        if isinstance(choice, str) and choice.casefold() == "null":
            return None
        if isinstance(choice, str) and choice.strip().isdigit():
            choice = int(choice.strip())
        raw_confidence = result.get("confidence")
        confidence = (
            int(raw_confidence)
            if raw_confidence is not None and str(raw_confidence).isdigit()
            else None
        )
    except (ValueError, TypeError, AttributeError):
        return None
    count = len(choices)
    if isinstance(choice, bool) or not isinstance(choice, int) or not 1 <= choice <= count:
        return None
    reason = result.get("reason", "")
    return {
        "choice": choice,
        "confidence": min(confidence, 100) if confidence is not None else None,
        "reason": reason[:180] if isinstance(reason, str) else "",
    }


def select_candidate(title, candidates):
    """Select a likely same product from candidates; never supplies price or identity data."""
    global _retry_at
    endpoint = os.getenv("BUSCA_LLM_URL")
    if not endpoint or time.monotonic() < _retry_at or not candidates:
        return None
    choices = [
        {
            "index": index,
            "name": str(candidate.get("name", ""))[:180],
            "brand": str(candidate.get("brand", ""))[:100],
            "measure": str(candidate.get("measure", ""))[:60],
        }
        for index, candidate in enumerate(candidates, start=1)
    ]
    choices_json = json.dumps(choices, ensure_ascii=False, separators=(",", ":"))
    with _lock:
        if time.monotonic() < _retry_at:
            return None
        try:
            return _select_candidate(endpoint, title[:180], choices_json)
        except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError) as error:
            _retry_at = time.monotonic() + 60
            log.warning(
                "IA local indisponível para comparar candidatos (%s). Regras existentes mantidas.",
                type(error).__name__,
            )
            return None


def extra_term(title, previous):
    global _retry_at
    endpoint = os.getenv("BUSCA_LLM_URL")
    if not endpoint or time.monotonic() < _retry_at:
        return ""
    with _lock:
        if time.monotonic() < _retry_at:
            return ""
        try:
            result = _generate(endpoint, title[:180])
        except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError) as error:
            _retry_at = time.monotonic() + 60
            log.warning(
                "IA local indisponível (%s). Busca convencional mantida.", type(error).__name__
            )
            return ""
    return result if result not in {v.casefold() for v in previous} else ""
