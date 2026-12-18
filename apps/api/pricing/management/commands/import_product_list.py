from pathlib import Path

from django.conf import settings
from django.core.management import BaseCommand, CommandError, call_command
from django.db import transaction

from pricing.models import ListItem, Mapping, MasterProduct, ProductList, Retailer
from pricing.normalization import parse_measurements

DEFAULT_SOURCE = settings.PROJECT_ROOT / "data" / "imports" / "BUSCA_PRECO_369_Produtos_Comuns.txt"


def read_source(path: Path) -> list[dict[str, str]]:
    rows = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if len(line) < 3 or not line[:3].isdigit() or "|" not in line:
            continue
        columns = [column.strip() for column in line.split("|")]
        if len(columns) < 3:
            continue
        rows.append(
            {
                "position": str(int(columns[0])),
                "erp_code": columns[1],
                "description": columns[2],
            }
        )
    if not rows:
        raise CommandError("O TXT não contém linhas de produtos reconhecíveis.")
    codes = [row["erp_code"] for row in rows]
    if len(codes) != len(set(codes)):
        raise CommandError("O TXT contém códigos ERP duplicados.")
    return rows


class Command(BaseCommand):
    help = "Importa produtos da lista TXT para a lista compartilhada inicial."

    def add_arguments(self, parser):
        parser.add_argument("--arquivo", type=Path, default=DEFAULT_SOURCE)
        parser.add_argument("--nome-lista", default="Produtos comuns 2026")

    @transaction.atomic
    def handle(self, *args, **options):
        path = options["arquivo"]
        if not path.is_file():
            raise CommandError(f"Arquivo não encontrado: {path}")
        rows = read_source(path)
        if not Retailer.objects.exists():
            call_command("seed_markets")
        product_list, _ = ProductList.objects.get_or_create(
            name=options["nome_lista"],
            defaults={"description": "Lista base importada do TXT fornecido."},
        )
        retailers = list(Retailer.objects.filter(active=True))
        product_list.retailers.set(retailers)
        imported = 0
        for row in rows:
            attributes = parse_measurements(row["description"])
            product, created = MasterProduct.objects.get_or_create(
                erp_code=row["erp_code"],
                defaults={
                    "description": row["description"],
                    "measure_amount": attributes["amount"],
                    "measure_unit": attributes["unit"],
                    "units_per_pack": attributes["units_per_pack"],
                },
            )
            item, item_created = ListItem.objects.get_or_create(
                product_list=product_list,
                product=product,
                defaults={"position": int(row["position"])},
            )
            for retailer in retailers:
                Mapping.objects.get_or_create(
                    product=product,
                    retailer=retailer,
                    defaults={"status": Mapping.Status.UNRESOLVED},
                )
            imported += int(created or item_created)
        self.stdout.write(
            self.style.SUCCESS(
                f"{len(rows)} produtos conferidos; {imported} produtos/itens novos; "
                f"lista {product_list.pk} com {len(retailers)} mercados."
            )
        )
