import json
from pricing.catalog_engine import match_product
from pricing.models import Mapping

keys = [('14884', 'confianca-marilia'), ('193474', 'lider-herculandia'), ('193474', 'lider-pompeia'), ('200989', 'lider-herculandia'), ('200989', 'lider-pompeia'), ('201721', 'lider-herculandia'), ('201721', 'lider-pompeia'), ('203059', 'lider-herculandia'), ('203059', 'lider-pompeia'), ('58230', 'lider-pompeia')]
for erp, market in keys:
    mapping = Mapping.objects.select_related("product", "retailer").get(product__erp_code=erp, retailer__slug=market)
    layer, selected, ranked = match_product(mapping.product, mapping.retailer)
    rows = [{"nome": item.name, "id": item.external_id, "vetoes": result["vetoes"], "score": result["score"], "completo": result["complete"], "gtin": result["gtin"], "atributos": result["attributes"], "vereditos": result["spec_verdicts"], "identidade_igual": result["identity_equal"], "faltantes": result["missing_identity"], "provisorio": item.evidence.get("provisional", False), "fonte": item.source} for item, result in ranked[:5]]
    print(json.dumps({"erp": erp, "mercado": market, "descricao": mapping.product.description, "status": mapping.status, "catalogo_anterior": mapping.catalog_name, "camada": layer, "selecionado": selected.name if selected else None, "candidatos": rows}, ensure_ascii=False, default=str))
