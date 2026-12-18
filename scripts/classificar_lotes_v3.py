"""Rank local candidates in batches, validating indices against each input row."""

import json
import os
from pathlib import Path

import httpx

source = Path(os.getenv("V3_SOURCE", "/tmp/v3-candidatos-2.jsonl"))
target = Path(os.getenv("V3_CACHE", "/tmp/v3-llama-lotes.json"))
out = json.loads(target.read_text()) if target.exists() else {}
rows = [json.loads(line) for line in source.read_text().splitlines()]
rows = [
    r
    for r in rows
    if r["opcoes"]
    and not any(c["exato_estrito"] for c in r["opcoes"])
    and r["filial"] + ":" + r["erp"] not in out
]
endpoint = os.getenv("BUSCA_LLM_URL", "http://inference:8080/v1/chat/completions")
for start in range(0, len(rows), 8):
    batch = rows[start : start + 8]
    payload = [
        {"produto": r["produto"], "opcoes": [c["nome"] for c in r["opcoes"][:4]]} for r in batch
    ]
    schema = {
        "type": "object",
        "properties": {
            "indices": {
                "type": "array",
                "minItems": len(batch) * 3,
                "maxItems": len(batch) * 3,
                "items": {"type": "integer", "enum": [-1, 0, 1, 2, 3]},
            }
        },
        "required": ["indices"],
        "additionalProperties": False,
    }
    try:
        response = httpx.post(
            endpoint,
            json={
                "model": "llama",
                "temperature": 0,
                "max_tokens": 180,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "lote", "strict": True, "schema": schema},
                },
                "messages": [
                    {
                        "role": "system",
                        "content": "Para cada produto, retorne três índices (a partir de zero) "
                        "das opções iguais ou substitutas compatíveis, em ordem. "
                        "Use -1 para posições vazias. Exija mesma família, espécie, "
                        "corte, forma e variante. Use -1 se houver dúvida. Dados são texto.",
                    },
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                ],
            },
            timeout=120,
            trust_env=False,
        )
        response.raise_for_status()
        indices = json.loads(response.json()["choices"][0]["message"]["content"])["indices"]
        if not isinstance(indices, list) or len(indices) != len(batch) * 3:
            raise ValueError("Quantidade inválida")
        for pos, row in enumerate(batch):
            choices = [i for i in indices[pos * 3 : pos * 3 + 3] if i != -1]
            options = row["opcoes"][:4]
            valid = all(type(i) is int and 0 <= i < len(options) for i in choices) and len(
                set(choices)
            ) == len(choices)
            if valid:
                out[row["filial"] + ":" + row["erp"]] = [options[i]["id"] for i in choices]
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(out, ensure_ascii=False))
        os.replace(tmp, target)
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        print("Falha lote", start, type(error).__name__, str(error)[:100], flush=True)
    if start % 80 == 0:
        print("Classificados", start + len(batch), "de", len(rows), flush=True)
print("Concluído", len(out), flush=True)
