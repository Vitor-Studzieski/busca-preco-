import json
import time
from pathlib import Path
from pricing.decision_policy import arbitrate

cases = [{'erp': 'REFRIG.SPRITE S/ACUCAR 2L', 'mercado': 'confianca-marilia', 'candidato': 'refrigerante sprite sem acucar 2 litros', 'esperado': 'igual', 'motivo': 'sinônimo de açúcar e de litro; hoje terminou em veto'}, {'erp': 'MOLHO TOM.FUGINI TRAD.SC 300G', 'mercado': 'pompeia-l02', 'candidato': 'MOLHO TOMATE FUGINI TRADICIONAL 300G', 'esperado': 'igual', 'motivo': 'abreviações; hoje em revisar_candidato'}, {'erp': 'MILHO VERDE FUGINI SC 170G', 'mercado': 'pompeia-l02', 'candidato': 'MILHO VERDE FUGINI SC 200G', 'esperado': 'diferente', 'motivo': 'medida diferente'}, {'erp': 'REFRESCO MID MARACUJA 20G', 'mercado': 'pompeia-l02', 'candidato': 'REFRESCO MID MARACUJA 25G', 'esperado': 'diferente', 'motivo': 'medida diferente'}, {'erp': 'CERV.SKOL LT 350ML MULTIPACK C/12UN', 'mercado': 'confianca-marilia', 'candidato': 'cerveja skol lata 350ml pack 12 un', 'esperado': 'igual', 'motivo': 'empate entre listagens quase idênticas; resolver no detalhe'}, {'erp': 'CERV.HEINEKEN L.NECK 330ML', 'mercado': 'confianca-marilia', 'candidato': 'cerveja heineken 00 alcool long neck 330ml', 'esperado': 'diferente', 'motivo': 'variante 00 não existe no ERP'}, {'erp': 'AGUA MIN.CRYSTAL 500ML', 'mercado': 'pompeia-l02', 'candidato': 'AGUA MINERAL CRYSTAL COM GAS 500ML', 'esperado': 'diferente', 'motivo': 'variante com gás rebaixada pela regra de variante padrão; confirmar o padrão com o usuário'}, {'erp': 'ROT.MARMITEX 27 550G', 'mercado': 'confianca-marilia', 'candidato': 'tremoco macarico 1112mm 550g', 'esperado': 'sem_equivalente', 'motivo': 'produção própria'}, {'erp': 'REFRIG.COCA PET 200ML C/12UN', 'mercado': 'pompeia-l02', 'candidato': 'REFRIGERANTE COCACOLA PET 200ML', 'esperado': 'diferente', 'motivo': 'unidade avulsa contra pack de 12'}, {'erp': 'FLV CENOURA EXTRA KG', 'mercado': 'lider-pompeia', 'candidato': 'FLV COENTRO FAVARO UN', 'esperado': 'diferente', 'motivo': 'produto errado; o top 5 não continha cenoura, então a consulta é o problema'}]
results = []
for model, endpoint in [("llama", "http://inference:8080/v1/chat/completions"), ("qwen", "http://busca-v2-qwen:8080/v1/chat/completions")]:
    for case in cases:
        started = time.monotonic()
        row = {"modelo": model, "erp": case["erp"], "mercado": case["mercado"], "esperado": case["esperado"]}
        try:
            result = arbitrate(endpoint, model, {"name": case["erp"]}, [{"id": "1", "name": case["candidato"], "rules_approved": False}])
            actual = "igual" if result["escolha_id"] == "1" else "diferente"
            expected = "diferente" if case["esperado"] == "sem_equivalente" else case["esperado"]
            row.update(resultado=actual, correto=actual == expected, resposta=result)
        except Exception as error:
            row.update(erro=str(error)[:300], correto=False)
        row["segundos"] = round(time.monotonic() - started, 2)
        results.append(row)
        print(json.dumps({"modelo": model, "erp": case["erp"], "segundos": row["segundos"], "erro": row.get("erro")}, ensure_ascii=False), file=__import__("sys").stderr, flush=True)
print(json.dumps({"aviso": "Rótulos provisórios, sem validação humana. Sem equivalente contado como rejeição.", "resultados": results, "resumo": {model: {"acertos": sum(r["correto"] for r in results if r["modelo"] == model), "casos": sum(r["modelo"] == model for r in results), "erros": sum("erro" in r for r in results if r["modelo"] == model)} for model in ("llama", "qwen")}}, ensure_ascii=False, indent=2))
