from .models import MatchLabel


def record_label(mapping, *, label, user=None, candidate=None):
    source = candidate or mapping
    MatchLabel.objects.update_or_create(
        product=mapping.product,
        retailer=mapping.retailer,
        external_id=source.external_id,
        product_url=source.product_url,
        defaults={
            "catalog_name": getattr(source, "name", "") or getattr(source, "catalog_name", ""),
            "label": label,
            "source": "revisao_manual",
            "user": user,
        },
    )
    if label == "igual":
        from .catalog_service import enrich_reference

        enrich_reference(mapping)
        name = getattr(source, "name", "") or getattr(source, "catalog_name", "")
        if name and name not in mapping.product.aliases:
            mapping.product.aliases = [*mapping.product.aliases, name]
            mapping.product.save(update_fields=["aliases", "normalized_description", "updated_at"])
