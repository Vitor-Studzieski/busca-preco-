import csv
import json
import sys
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from pricing.comparison import comparable_observation
from pricing.models import (
    CollectionRun,
    GroundTruth,
    ManualPrice,
    Mapping,
    MatchAttempt,
)
from pricing.special_categories import category_policy


class Command(BaseCommand):
    help = "Exporta a situação operacional por produto e unidade."

    def add_arguments(self, parser):
        parser.add_argument("--run", type=int, default=212)
        parser.add_argument("--include-run", type=int, action="append", default=[])

    def handle(self, *args, **options):
        run = CollectionRun.objects.get(pk=options["run"])
        run_ids = [run.pk]
        current = run
        while current.totals.get("continued_by") and current.totals["continued_by"] not in run_ids:
            current = CollectionRun.objects.get(pk=current.totals["continued_by"])
            run_ids.append(current.pk)
        from pricing.models import CollectionJob

        run_ids.extend(pk for pk in options["include_run"] if pk not in run_ids)
        jobs = {
            (j.product_id, j.retailer_id): j
            for j in CollectionJob.objects.filter(run_id__in=run_ids).order_by("pk")
        }
        attempts = {
            (a.product_id, a.retailer_id): a
            for a in MatchAttempt.objects.filter(run_id__in=run_ids).order_by("pk")
        }
        manual = {}
        cutoff = timezone.now() - timedelta(hours=24)
        for p in ManualPrice.objects.filter(observed_at__gte=cutoff).order_by("observed_at"):
            manual[p.mapping_id] = p
        truth = {}
        for row in GroundTruth.objects.filter(split="teste").values(
            "product_id", "retailer_id", "label"
        ):
            key = row["product_id"], row["retailer_id"]
            truth.setdefault(key, []).append(row["label"])
        writer = csv.writer(sys.stdout)
        writer.writerow(
            [
                "erp",
                "mercado",
                "descricao",
                "vinculo",
                "equivalencia",
                "metodo",
                "preco_automatico",
                "preco_manual",
                "data_manual",
                "job",
                "erro",
                "causa",
                "categoria",
                "candidatos_top5",
                "gtin",
                "consultas",
                "evidencia",
                "proximo_passo",
            ]
        )
        mappings = (
            Mapping.objects.filter(product__active=True, retailer__active=True)
            .select_related("product", "retailer", "current_price__observation")
            .prefetch_related("product__eans")
        )
        for m in mappings.iterator(chunk_size=500):
            key = m.product_id, m.retailer_id
            job, attempt = jobs.get(key), attempts.get(key)
            obs = comparable_observation(m)
            mp = manual.get(m.pk)
            category = category_policy(m.product.description)
            if obs:
                cause, action = "preco_automatico", ""
            elif job and job.status in ["na_fila", "reservado", "retentar"]:
                cause, action = job.status, "Aguardar processamento"
            elif job and job.error_code in [
                "tauste_feed_missing",
                "access_limited",
                "network_paused",
            ]:
                cause, action = job.error_code, "Solicitar autorização ou registrar preço manual"
            elif job and job.error_code == "format_changed":
                cause, action = "fonte_formato_alterado", "Verificar a resposta da fonte e retentar"
            elif job and job.error_code in {"timeout", "network_unavailable"}:
                cause, action = "falha_rede", "Retentar após verificar a disponibilidade"
            elif job and job.error_code == "revalidacao_pendente":
                cause, action = "revalidacao_pendente", "Conferir a identidade preservada"
            elif m.evidence.get("not_sold"):
                cause, action = "sem_equivalente_confirmado", "Revisar decisão humana"
            elif category["categoria"] == "producao_propria":
                cause, action = "sem_equivalente_provavel", "Confirmar equivalência com comprador"
            elif job and job.error_code == "unavailable_price_captured":
                cause, action = "indisponivel", "Aguardar disponibilidade"
            elif (
                attempt and attempt.metrics.get("paginas_pendentes") and not attempt.top_candidates
            ):
                cause, action = "busca_limitada", "Revisar termos ou consultar páginas adicionais"
            elif m.status == "confirmado":
                cause, action = "coleta_pendente_ou_vencida", "Revalidar coleta direta"
            elif attempt and sum(not row.get("vetoes") for row in attempt.top_candidates[:5]) > 1:
                cause, action = "ambiguo", "Revisar atributos no detalhe"
            elif attempt and attempt.top_candidates:
                cause, action = "revisar_candidatos", "Revisar atributos no detalhe"
            else:
                cause, action = "revisar_identidade", "Conferir candidato ou informar URL"
            writer.writerow(
                [
                    m.product.erp_code,
                    m.retailer.slug,
                    m.product.description,
                    m.status,
                    m.equivalence,
                    m.method,
                    obs.regular_price if obs else "",
                    mp.price if mp else "",
                    mp.observed_at if mp else "",
                    job.status if job else "",
                    job.error_code if job else "",
                    cause,
                    category["categoria"],
                    len(attempt.top_candidates[:5]) if attempt else 0,
                    ",".join(e.gtin14 for e in m.product.eans.all()),
                    json.dumps(attempt.queries_executed if attempt else [], ensure_ascii=False),
                    json.dumps(
                        {
                            "mapping": m.evidence,
                            "labels_teste": truth.get(key, []),
                            "tentativa": {
                                "motivo": attempt.reason_code,
                                "metricas": attempt.metrics,
                            }
                            if attempt
                            else {},
                        },
                        ensure_ascii=False,
                    ),
                    action,
                ]
            )
