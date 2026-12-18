from .models import AuditLog


def record_audit(user, action, instance, *, before=None, after=None, request_id=""):
    AuditLog.objects.create(
        user=user if getattr(user, "is_authenticated", False) else None,
        action=action,
        entity=instance._meta.label_lower,
        entity_id=str(instance.pk),
        before=before or {},
        after=after or {},
        request_id=request_id,
    )
