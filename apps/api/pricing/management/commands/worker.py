import logging
import time
from concurrent.futures import ThreadPoolExecutor

from django.core.management.base import BaseCommand
from django.db import DatabaseError, close_old_connections

from pricing.worker import process_one_job


class Command(BaseCommand):
    help = "Processa jobs de descoberta e coleta da fila PostgreSQL."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")
        parser.add_argument("--idle-seconds", type=float, default=1.0)
        parser.add_argument("--concurrency", type=int, default=1)

    def handle(self, *args, **options):
        idle_seconds = max(0.25, min(options["idle_seconds"], 30))
        concurrency = max(1, min(options["concurrency"], 8))
        self.stdout.write(
            self.style.SUCCESS(f"Worker Busca-Preço iniciado ({concurrency} workers em paralelo).")
        )
        with ThreadPoolExecutor(
            max_workers=concurrency,
            thread_name_prefix="busca-preco-worker",
        ) as executor:
            futures = [
                executor.submit(self._run_loop, idle_seconds, options["once"])
                for _ in range(concurrency)
            ]
            for future in futures:
                future.result()

    @staticmethod
    def _run_loop(idle_seconds, once):
        while True:
            close_old_connections()
            try:
                did_work = process_one_job()
            except DatabaseError:
                if once:
                    raise
                logging.exception("Conexão com banco interrompida, retomando fila")
                time.sleep(5)
                continue
            finally:
                close_old_connections()
            if once:
                return
            if not did_work:
                time.sleep(idle_seconds)
