import json

import httpx

from .product_specs import compare_specs, specification


def protected_clear(verdict: dict) -> bool:
    protected = (
        "marca",
        "medida_unitaria",
        "quantidade",
        "medida_total",
        "sabor",
        "variante",
        "gtin",
    )
    return all(verdict.get(k) != "conflitante" for k in protected)


def default_preference(master: str, candidate: str) -> int:
    import re

    from .normalization import fold_text
    from .product_specs import canonical_text

    def markers(name):
        tokens = set(canonical_text(name).split()) & {"zero", "00", "diet", "light"}
        text = fold_text(name).lower()
        if re.search(r"\b(?:com|c[./ ]*)\s*gas\b", text):
            tokens.add("com_gas")
        return tokens

    return -len(markers(candidate) - markers(master))


def arbitrate(endpoint: str, model: str, product: dict, candidates: list[dict]) -> dict:
    choices = candidates[:5]
    left = specification(product["name"], product.get("brand", ""), product.get("gtins", []))

    def compact(spec):
        return {key: value for key, value in spec.json().items() if value and key != "origins"}

    structured_choices = []
    for choice in choices:
        right = specification(choice["name"], choice.get("brand", ""), choice.get("gtins", []))
        structured_choices.append(
            {
                "id": choice["id"],
                "nome": choice["name"],
                "especificacao": compact(right),
                "vereditos": compare_specs(left, right),
            }
        )
    schema = {
        "type": "object",
        "properties": {
            "escolha_id": {"type": ["string", "null"], "enum": [None, *[c["id"] for c in choices]]},
            "motivo_curto": {"type": "string", "maxLength": 120},
            "atributos_decisivos": {
                "type": "array",
                "maxItems": 4,
                "items": {"type": "string", "maxLength": 40},
            },
        },
        "required": ["escolha_id", "motivo_curto", "atributos_decisivos"],
        "additionalProperties": False,
    }
    response = httpx.post(
        endpoint,
        json={
            "model": model,
            "temperature": 0,
            "max_tokens": 256,
            "response_format": {"type": "json_object", "schema": schema},
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Escolha o mesmo produto ou null. Rejeite diferenças de medida, "
                        "quantidade, marca, sabor e variante. Preserve marca, variante, "
                        "medida e embalagem. Use apenas IDs fornecidos. "
                        "Responda com motivo de até dez palavras."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "produto": compact(left),
                            "nome": product["name"],
                            "candidatos": structured_choices,
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
        },
        timeout=httpx.Timeout(20, connect=2),
        trust_env=False,
    )
    response.raise_for_status()
    result = json.loads(response.json()["choices"][0]["message"]["content"])
    chosen = next((c for c in choices if c["id"] == result.get("escolha_id")), None)
    if chosen is None:
        return {"escolha_id": None, "automatico": False}
    right = specification(chosen["name"], chosen.get("brand", ""), chosen.get("gtins", []))
    verdict = compare_specs(left, right)
    complete = all(
        verdict.get(k) == "igual"
        for k in ("marca", "medida_unitaria", "quantidade", "medida_total")
    )
    return {
        "escolha_id": chosen["id"],
        "motivo_curto": str(result.get("motivo_curto", ""))[:300],
        "atributos_decisivos": result.get("atributos_decisivos", []),
        "vereditos": verdict,
        "automatico": bool(
            complete and protected_clear(verdict) and chosen.get("rules_approved") is True
        ),
    }
