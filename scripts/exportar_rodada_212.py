import csv
import json
import sys

from pricing.comparison import comparable_observation
from pricing.models import CollectionJob, CollectionRun, Mapping, MatchAttempt
from pricing.states import resolve_cell


def export_snapshot() -> None:
    r = CollectionRun.objects.get(pk=212)
    attempts = {
        (a.product_id, a.retailer_id): a for a in MatchAttempt.objects.filter(run=r).order_by("pk")
    }
    cells = {(c.product_id, c.retailer_id): c for c in r.cell_states.all()}
    jobs = {(j.product_id, j.retailer_id): j for j in r.jobs.order_by("pk")}
    latest = {
        j.mapping_id: j
        for j in CollectionJob.objects.filter(kind="coletar")
        .order_by("pk")
        .only("mapping_id", "error_code", "error_message")
    }
    w = csv.writer(sys.stdout)
    w.writerow(
        (
            "erp mercado descricao vinculo preco estado motivo consultas candidatos_top5 "
            "job erro proximo_passo nomes_top5"
        ).split()
    )
    for m in Mapping.objects.filter(product__active=True, retailer__active=True).select_related(
        "product", "retailer", "current_price__observation"
    ):
        k = m.product_id, m.retailer_id
        o = comparable_observation(m)
        a = attempts.get(k)
        c = cells.get(k)
        j = jobs.get(k)
        hist = c.evidence.get("cursor", {}).get("history", []) if c else []
        queries = [x["term"] for x in hist] if hist else a.queries_executed if a else []
        reason = j.error_code if j and j.error_code else c.reason_code if c else "vinculo_anterior"
        action = (
            "Conferir detalhe e disponibilidade"
            if m.status == "confirmado"
            else "Verificar candidatos e identidade"
        )
        if m.retailer.connector_key == "tauste":
            action = "Aguardar acesso permitido ou feed autorizado"
        elif j and j.status in ["na_fila", "reservado", "retentar"]:
            action = "Aguardar processamento da fila"
        elif m.retailer.connector_key == "confianca":
            action = "Conferir página de produto pelo sitemap"
        if o:
            reason = "preco_vigente"
        elif m.status == "divergente":
            reason = "identidade_divergente " + str(m.evidence.get("divergence", ""))
        elif not j:
            reason = (
                latest[m.pk].error_code or "sem_preco_vigente" if m.pk in latest else "sem_coleta"
            )
        elif j.status in ["na_fila", "reservado", "retentar"]:
            reason = "paginas_pendentes"
        elif j.status == "concluido" and a:
            _, reason, _, _ = resolve_cell(m, [j], candidates=a.top_candidates)
            if a.metrics.get("paginas_pendentes"):
                reason = "pagina_repetida"
        if j and j.error_code == "tauste_feed_missing":
            queries = []
            reason = j.error_code
        if j and j.status in ["na_fila", "reservado", "retentar"]:
            reason = "paginas_pendentes"
        if not o and reason.startswith("identidade_divergente"):
            action = "Revisar identidade e marca na página da unidade"
        w.writerow(
            [
                m.product.erp_code,
                m.retailer.slug,
                m.product.description,
                m.status,
                o.regular_price if o else "",
                c.state if c and r.finished_at else j.status if j else "",
                reason,
                json.dumps(list(dict.fromkeys(queries)), ensure_ascii=False),
                len(a.top_candidates[:5]) if a else 0,
                j.status if j else "",
                j.error_code if j else "",
                action if not o else "",
                json.dumps(
                    [x["name"] for x in a.top_candidates[:5]] if a else [], ensure_ascii=False
                ),
            ]
        )


export_snapshot()
