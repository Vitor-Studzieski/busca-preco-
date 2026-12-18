from .normalization import fold_text, parse_measurements


def category_policy(description: str) -> dict:
    text = fold_text(description).lower().strip()
    if text.startswith(("rot.", "rot ", "marmitex")):
        return {
            "categoria": "producao_propria",
            "estado": "sem_equivalente_provavel",
            "revisao": True,
        }
    if text.startswith("flv"):
        return {"categoria": "flv", "estado": "revisar_equivalencia", "revisao": True}
    if parse_measurements(description)["unit"] == "g" and "kg" not in text:
        return {"categoria": "embalado", "estado": "exato", "revisao": False}
    if "kg" in text:
        return {
            "categoria": "peso_variavel",
            "estado": "verificar_corte_e_unidade",
            "revisao": True,
        }
    return {"categoria": "geral", "estado": "exato", "revisao": False}


def coverage_denominator(total: int, confirmed_exclusions: int) -> dict:
    return {"total": total, "elegivel": max(0, total - confirmed_exclusions)}
