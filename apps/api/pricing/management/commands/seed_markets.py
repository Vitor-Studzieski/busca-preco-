from django.core.management.base import BaseCommand

from pricing.models import Retailer

MARKETS = [
    {
        "slug": "pompeia-l02",
        "name": "Super Pompeia, Loja 02",
        "network": "Super Pompeia",
        "unit": "Pompéia Loja 02",
        "base_url": "https://onlinesim.com.br/pompeia/",
        "connector_key": "pompeia",
        "order": 0,
        "verified": True,
        "is_reference": True,
        "public_config": {
            "unit_id": "897",
            "city": "Pompéia",
            "zip_code": "17580-000",
            "isu": "0",
            "api_path": "/pompeia/api",
            "app_version": "v2.7.2",
        },
    },
    {
        "slug": "lider-pompeia",
        "name": "Super Líder, Pompéia",
        "network": "Super Líder",
        "unit": "Pompéia",
        "base_url": "https://www.smlider.com.br/1",
        "connector_key": "lider",
        "order": 1,
        "verified": True,
        "public_config": {"store_path": "/1"},
    },
    {
        "slug": "lider-herculandia",
        "name": "Super Líder, Herculândia",
        "network": "Super Líder",
        "unit": "Herculândia",
        "base_url": "https://www.smlider.com.br/2",
        "connector_key": "lider",
        "order": 2,
        "verified": True,
        "public_config": {"store_path": "/2"},
    },
    {
        "slug": "tauste-marilia",
        "name": "Tauste, Marília",
        "network": "Tauste",
        "unit": "Marília",
        "base_url": "https://tauste.com.br/marilia/",
        "connector_key": "tauste",
        "order": 3,
        "verified": True,
        "public_config": {"store_path": "/marilia"},
    },
    {
        "slug": "confianca-marilia",
        "name": "Confiança, Marília",
        "network": "Confiança",
        "unit": "Marília",
        "base_url": "https://www.confianca.com.br/marilia",
        "connector_key": "confianca",
        "order": 4,
        "verified": True,
        "public_config": {"price_list": "DefaultPriceListEsmeralda"},
    },
    {
        "slug": "atacadao-marilia",
        "name": "Atacadão, Marília",
        "network": "Atacadão",
        "unit": "Marília",
        "base_url": "https://www.atacadao.com.br/loja/marilia",
        "connector_key": "atacadao",
        "order": 5,
        "verified": True,
        "public_config": {
            "seller": "atacadaobr630",
            "sales_channel": "1",
            "region_id": "v2.204F50363558023C62BD34905DEC53C2",
            "postal_code": "17507-650",
        },
    },
]


class Command(BaseCommand):
    help = "Cria ou atualiza o cadastro das seis unidades de mercado."

    def handle(self, *args, **options):
        for fields in MARKETS:
            defaults = {key: value for key, value in fields.items() if key != "verified"}
            market, created = Retailer.objects.get_or_create(
                slug=fields["slug"], defaults={**defaults, "verified": False}
            )
            if not created:
                changed = (
                    market.base_url != defaults["base_url"]
                    or market.connector_key != defaults["connector_key"]
                    or market.public_config != defaults["public_config"]
                )
                for key, value in defaults.items():
                    setattr(market, key, value)
                if changed:
                    market.verified = False
                market.save()
        self.stdout.write(self.style.SUCCESS(f"{len(MARKETS)} mercados cadastrados."))
