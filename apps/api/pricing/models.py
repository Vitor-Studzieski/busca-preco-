import hashlib
import hmac
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import AbstractUser, UserManager
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

from .normalization import normalize_description, normalize_gtin


class AccountManager(UserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("O e-mail é obrigatório.")
        user = self.model(email=self.normalize_email(email), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("role", User.Role.BUYER)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("role", User.Role.PROGRAMMER)
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)
        if extra_fields.get("is_staff") is not True or extra_fields.get("is_superuser") is not True:
            raise ValueError("Superusuário precisa de is_staff e is_superuser.")
        return self._create_user(email, password, **extra_fields)


class User(AbstractUser):
    class Role(models.TextChoices):
        PROGRAMMER = "programador", "Programador"
        ADMIN = "administrador", "Administrador"
        BUYER = "comprador", "Comprador"

    username = None
    email = models.EmailField(unique=True)
    display_name = models.CharField(max_length=160)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.BUYER)
    created_at = models.DateTimeField(default=timezone.now)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["display_name"]
    objects = AccountManager()

    def __str__(self):
        return self.display_name or self.email


class Retailer(models.Model):
    slug = models.SlugField(max_length=60, unique=True)
    name = models.CharField(max_length=160)
    network = models.CharField(max_length=100)
    unit = models.CharField(max_length=100)
    base_url = models.URLField(max_length=500)
    connector_key = models.CharField(max_length=80)
    active = models.BooleanField(default=True)
    verified = models.BooleanField(default=False)
    order = models.PositiveSmallIntegerField(default=0)
    is_reference = models.BooleanField(default=False)
    public_config = models.JSONField(default=dict, blank=True)
    checked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return self.name


class MasterProduct(models.Model):
    erp_code = models.CharField(max_length=32, unique=True, db_index=True)
    description = models.CharField(max_length=300)
    normalized_description = models.CharField(max_length=400, db_index=True, blank=True)
    brand = models.CharField(max_length=160, blank=True)
    brand_source = models.CharField(max_length=40, blank=True)
    measure_amount = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True)
    measure_unit = models.CharField(max_length=10, blank=True)
    units_per_pack = models.PositiveSmallIntegerField(default=1)
    packaging = models.CharField(max_length=80, blank=True)
    variants = models.JSONField(default=list, blank=True)
    department = models.CharField(max_length=120, blank=True)
    supplier = models.CharField(max_length=160, blank=True)
    buyer = models.CharField(max_length=120, blank=True)
    image_url = models.URLField(max_length=500, blank=True)
    priority = models.PositiveSmallIntegerField(default=0)
    aliases = models.JSONField(default=list, blank=True)
    category = models.CharField(max_length=120, blank=True)
    family = models.CharField(max_length=120, blank=True)
    variant = models.CharField(max_length=120, blank=True)
    protected_tokens = models.JSONField(default=list, blank=True)
    active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="products_created",
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["erp_code"]

    def save(self, *args, **kwargs):
        self.normalized_description = normalize_description(self.description)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.erp_code} — {self.description}"


class ProductEAN(models.Model):
    product = models.ForeignKey(MasterProduct, on_delete=models.CASCADE, related_name="eans")
    gtin14 = models.CharField(max_length=14, unique=True)
    primary = models.BooleanField(default=False)
    source = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    def clean(self):
        normalized = normalize_gtin(self.gtin14)
        if not normalized:
            raise ValidationError({"gtin14": "O código GTIN tem dígito verificador inválido."})
        self.gtin14 = normalized

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class ProductList(models.Model):
    name = models.CharField(max_length=160)
    description = models.TextField(blank=True)
    retailers = models.ManyToManyField(Retailer, blank=True, related_name="lists")
    archived = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="lists_created"
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="lists_updated"
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    last_collection_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-updated_at", "name"]

    def __str__(self):
        return self.name


class ListItem(models.Model):
    product_list = models.ForeignKey(ProductList, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(MasterProduct, on_delete=models.PROTECT, related_name="list_items")
    position = models.PositiveIntegerField(default=0)
    note = models.CharField(max_length=300, blank=True)
    active = models.BooleanField(default=True)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="list_items_added",
    )
    added_at = models.DateTimeField(default=timezone.now)
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["product_list", "product"],
                condition=Q(active=True),
                name="unique_active_list_product",
            )
        ]


class Mapping(models.Model):
    class Equivalence(models.TextChoices):
        EXACT = "exato", "Exato"
        PACKAGE = "equivalente_mesma_marca_outra_embalagem", "Mesma marca, outra embalagem"
        CATEGORY = "equivalente_categoria", "Equivalente de categoria"

    class Status(models.TextChoices):
        CANDIDATE = "candidato", "Candidato"
        CONFIRMED = "confirmado", "Confirmado"
        NOT_SOLD = "nao_vendido", "Não vendido"
        UNRESOLVED = "sem_correspondencia", "Sem correspondência"
        DIVERGENT = "divergente", "Divergente"
        REJECTED = "rejeitado", "Rejeitado"

    class Method(models.TextChoices):
        GTIN = "gtin", "GTIN"
        AUTOMATIC = "automatico", "Automático"
        MANUAL = "manual", "Manual"
        URL = "url_colada", "URL colada"
        IMPORTED = "importado", "Importado"

    product = models.ForeignKey(MasterProduct, on_delete=models.CASCADE, related_name="mappings")
    equivalence = models.CharField(
        max_length=50, choices=Equivalence.choices, default=Equivalence.EXACT
    )
    catalog_item = models.ForeignKey(
        "CatalogItem", null=True, blank=True, on_delete=models.SET_NULL, related_name="mappings"
    )
    decision_layer = models.CharField(max_length=1, blank=True)
    decision_margin = models.FloatField(null=True, blank=True)
    rules_applied = models.JSONField(default=dict, blank=True)
    retailer = models.ForeignKey(Retailer, on_delete=models.PROTECT, related_name="mappings")
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.UNRESOLVED)
    external_id = models.CharField(max_length=160, blank=True)
    external_sku = models.CharField(max_length=160, blank=True)
    external_gtin = models.CharField(max_length=14, blank=True)
    product_url = models.URLField(max_length=1000, blank=True)
    catalog_name = models.CharField(max_length=300, blank=True)
    catalog_brand = models.CharField(max_length=160, blank=True)
    catalog_measure = models.CharField(max_length=100, blank=True)
    method = models.CharField(max_length=20, choices=Method.choices, blank=True)
    score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    evidence = models.JSONField(default=dict, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="mappings_confirmed",
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_validated_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["product_id", "retailer__order"]
        constraints = [
            models.UniqueConstraint(
                fields=["product", "retailer"], name="unique_product_retailer_mapping"
            ),
            models.CheckConstraint(
                condition=~Q(status="confirmado")
                | ~Q(external_id="", external_sku="", product_url=""),
                name="confirmed_mapping_has_key",
            ),
        ]

    @property
    def has_direct_key(self):
        return bool(self.external_id or self.external_sku or self.product_url)

    def __str__(self):
        return f"{self.product} → {self.retailer}"


class MappingCandidate(models.Model):
    product = models.ForeignKey(MasterProduct, on_delete=models.CASCADE, related_name="candidates")
    retailer = models.ForeignKey(Retailer, on_delete=models.CASCADE, related_name="candidates")
    external_id = models.CharField(max_length=160, blank=True)
    external_sku = models.CharField(max_length=160, blank=True)
    external_gtin = models.CharField(max_length=14, blank=True)
    product_url = models.URLField(max_length=1000, blank=True)
    name = models.CharField(max_length=300)
    brand = models.CharField(max_length=160, blank=True)
    measure = models.CharField(max_length=100, blank=True)
    score = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    reasons = models.JSONField(default=list, blank=True)
    vetoes = models.JSONField(default=list, blank=True)
    evidence = models.JSONField(default=dict, blank=True)
    observed_price = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.0001"))],
    )
    generated_at = models.DateTimeField(default=timezone.now)
    dismissed = models.BooleanField(default=False)

    class Meta:
        ordering = ["-score", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["product", "retailer", "external_id", "product_url"],
                name="unique_mapping_candidate",
            )
        ]


class CollectionRun(models.Model):
    class Kind(models.TextChoices):
        SCHEDULED = "agendada", "Agendada"
        LIST = "lista", "Lista"
        GLOBAL = "global", "Global"
        DISCOVERY = "mapeamento", "Mapeamento"

    class Status(models.TextChoices):
        QUEUED = "na_fila", "Na fila"
        RUNNING = "executando", "Executando"
        COMPLETE = "concluida", "Concluída"
        PARTIAL = "parcial", "Parcial"
        FAILED = "falhou", "Falhou"
        PAUSED = "pausada", "Pausada"

    kind = models.CharField(max_length=16, choices=Kind.choices)
    product_list = models.ForeignKey(
        ProductList, null=True, blank=True, on_delete=models.SET_NULL, related_name="runs"
    )
    started_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    totals = models.JSONField(default=dict, blank=True)
    coverage_by_retailer = models.JSONField(default=dict, blank=True)
    idempotency_key = models.CharField(max_length=120, unique=True, null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]


class CollectionJob(models.Model):
    class Kind(models.TextChoices):
        DISCOVERY = "mapear", "Mapear"
        COLLECT = "coletar", "Coletar"

    class Status(models.TextChoices):
        QUEUED = "na_fila", "Na fila"
        LEASED = "reservado", "Reservado"
        RETRY = "retentar", "Retentar"
        COMPLETE = "concluido", "Concluído"
        FAILED = "falhou", "Falhou"
        DEFERRED = "adiado", "Adiado"

    run = models.ForeignKey(CollectionRun, on_delete=models.CASCADE, related_name="jobs")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    product = models.ForeignKey(MasterProduct, on_delete=models.CASCADE, related_name="jobs")
    retailer = models.ForeignKey(Retailer, on_delete=models.PROTECT, related_name="jobs")
    mapping = models.ForeignKey(
        Mapping, null=True, blank=True, on_delete=models.CASCADE, related_name="jobs"
    )
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.QUEUED)
    attempts = models.PositiveSmallIntegerField(default=0)
    priority = models.SmallIntegerField(default=0)
    lease_until = models.DateTimeField(null=True, blank=True)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    http_status = models.PositiveSmallIntegerField(null=True, blank=True)
    error_code = models.CharField(max_length=60, blank=True)
    error_message = models.CharField(max_length=500, blank=True)
    idempotency_key = models.CharField(max_length=160, unique=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-priority", "created_at"]
        indexes = [
            models.Index(fields=["status", "priority", "next_attempt_at"]),
            models.Index(fields=["retailer", "status"]),
        ]


class PriceObservation(models.Model):
    class Status(models.TextChoices):
        SUCCESS = "sucesso", "Sucesso"
        EMPTY = "sem_preco", "Sem preço"
        ERROR = "erro", "Erro"
        LIMITED = "limitado", "Acesso limitado"
        DIVERGENT = "divergente", "Divergente"

    source = models.CharField(
        max_length=16,
        default="automatico",
        choices=[("automatico", "Automático"), ("manual", "Manual")],
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT
    )
    label_photo_url = models.URLField(max_length=1000, blank=True)
    mapping = models.ForeignKey(Mapping, on_delete=models.CASCADE, related_name="observations")
    run = models.ForeignKey(CollectionRun, null=True, blank=True, on_delete=models.SET_NULL)
    observed_at = models.DateTimeField(default=timezone.now, db_index=True)
    regular_price = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.0001"))],
    )
    promotional_price = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.0001"))],
    )
    club_price = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.0001"))],
    )
    quantity_offer = models.JSONField(default=list, blank=True)
    sale_unit = models.CharField(max_length=24, blank=True)
    price_per_measure = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.0001"))],
    )
    availability = models.CharField(max_length=20, blank=True)
    catalog_name = models.CharField(max_length=300, blank=True)
    product_url = models.URLField(max_length=1000, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.SUCCESS)
    error_code = models.CharField(max_length=60, blank=True)
    error_message = models.CharField(max_length=500, blank=True)
    response_hash = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["-observed_at"]
        indexes = [models.Index(fields=["mapping", "-observed_at"])]
        constraints = [
            models.CheckConstraint(
                condition=Q(regular_price__isnull=True) | Q(regular_price__gt=0),
                name="observation_regular_price_positive",
            ),
            models.CheckConstraint(
                condition=~Q(status="sucesso") | Q(regular_price__gt=0),
                name="successful_observation_has_price",
            ),
        ]

    def clean(self):
        if (
            self.source != "manual"
            and self.mapping_id
            and self.mapping.status != Mapping.Status.CONFIRMED
        ):
            raise ValidationError("Preço exige um mapeamento confirmado.")


class CurrentPrice(models.Model):
    mapping = models.OneToOneField(Mapping, on_delete=models.CASCADE, related_name="current_price")
    observation = models.ForeignKey(PriceObservation, on_delete=models.CASCADE)
    updated_at = models.DateTimeField(default=timezone.now)

    def clean(self):
        if self.mapping_id and self.mapping.status != Mapping.Status.CONFIRMED:
            raise ValidationError("Preço atual exige um mapeamento confirmado.")
        if self.observation_id and self.observation.mapping_id != self.mapping_id:
            raise ValidationError("A observação pertence a outro mapeamento.")
        if self.observation_id and self.observation.status != PriceObservation.Status.SUCCESS:
            raise ValidationError("Somente observações bem-sucedidas viram preço atual.")

    @property
    def is_fresh(self):
        cutoff = timezone.now() - timedelta(hours=settings.PRICING_STALE_PRICE_HOURS)
        return self.observation.observed_at >= cutoff


class RetailerNetworkState(models.Model):
    retailer = models.OneToOneField(
        Retailer, on_delete=models.CASCADE, related_name="network_state"
    )
    paused_until = models.DateTimeField(null=True, blank=True)
    last_http_status = models.PositiveSmallIntegerField(null=True, blank=True)
    last_error = models.CharField(max_length=500, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def is_paused(self):
        return bool(self.paused_until and self.paused_until > timezone.now())


class CollectionEvent(models.Model):
    retailer = models.ForeignKey(Retailer, null=True, blank=True, on_delete=models.SET_NULL)
    run = models.ForeignKey(CollectionRun, null=True, blank=True, on_delete=models.SET_NULL)
    job = models.ForeignKey(CollectionJob, null=True, blank=True, on_delete=models.SET_NULL)
    stage = models.CharField(max_length=40)
    url = models.URLField(max_length=1000, blank=True)
    message = models.CharField(max_length=500)
    http_status = models.PositiveSmallIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at"]


class AuditLog(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    action = models.CharField(max_length=80)
    entity = models.CharField(max_length=80)
    entity_id = models.CharField(max_length=100)
    before = models.JSONField(default=dict, blank=True)
    after = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    request_id = models.CharField(max_length=100, blank=True)

    class Meta:
        ordering = ["-created_at"]


class LoginThrottle(models.Model):
    email_digest = models.CharField(max_length=64, unique=True)
    failed_count = models.PositiveSmallIntegerField(default=0)
    lock_level = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    @staticmethod
    def digest(email: str) -> str:
        key = settings.SECRET_KEY.encode("utf-8")
        value = (email or "").strip().lower().encode("utf-8")
        return hmac.new(key, hashlib.sha256(value).digest(), hashlib.sha256).hexdigest()

    @property
    def is_locked(self):
        return bool(self.locked_until and self.locked_until > timezone.now())


class AutomationPlan(models.Model):
    last_digest = models.DateField(blank=True, null=True)
    slots = models.JSONField(default=list)
    updated_at = models.DateTimeField(auto_now=True)


class DailyReport(models.Model):
    product_list = models.ForeignKey(ProductList, on_delete=models.CASCADE)
    day = models.DateField()
    content = models.BinaryField()
    generated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["product_list", "day"], name="one_report_per_day")
        ]


class CatalogItem(models.Model):
    retailer = models.ForeignKey(Retailer, on_delete=models.CASCADE, related_name="catalog_items")
    external_id = models.CharField(max_length=160)
    external_sku = models.CharField(max_length=160, blank=True, db_index=True)
    external_gtin = models.CharField(max_length=14, blank=True, db_index=True)
    name = models.CharField(max_length=300)
    name_normalized = models.CharField(max_length=400, db_index=True)
    brand = models.CharField(max_length=160, blank=True)
    measure_value = models.DecimalField(max_digits=14, decimal_places=3, null=True)
    measure_unit = models.CharField(max_length=10, blank=True)
    pack_quantity = models.PositiveIntegerField(default=1)
    category = models.CharField(max_length=160, blank=True)
    product_url = models.URLField(max_length=1000, blank=True)
    first_seen_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)
    source = models.CharField(max_length=20)
    search_price_hint = models.DecimalField(max_digits=12, decimal_places=4, null=True)
    evidence = models.JSONField(default=dict)
    parser_version = models.CharField(max_length=30, default="1")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["retailer", "external_id"], name="unique_catalog_id")
        ]


class CatalogSyncRun(models.Model):
    retailer = models.ForeignKey(Retailer, on_delete=models.CASCADE)
    strategy = models.CharField(max_length=40)
    status = models.CharField(max_length=16, default="parcial")
    cursor = models.JSONField(default=dict)
    pages_read = models.PositiveIntegerField(default=0)
    items_seen_unique = models.PositiveIntegerField(default=0)
    http_requests = models.PositiveIntegerField(default=0)
    retries = models.PositiveIntegerField(default=0)
    stop_reason = models.CharField(max_length=160, blank=True)
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True)
    lease_until = models.DateTimeField(null=True)
    connector_version = models.CharField(max_length=30, default="1")
    seen_items = models.ManyToManyField(CatalogItem, related_name="sync_runs", blank=True)


class MatchAttempt(models.Model):
    product = models.ForeignKey(MasterProduct, on_delete=models.CASCADE)
    retailer = models.ForeignKey(Retailer, on_delete=models.CASCADE)
    run = models.ForeignKey(CollectionRun, null=True, on_delete=models.SET_NULL)
    queries_executed = models.JSONField(default=list)
    metrics = models.JSONField(default=dict)
    candidates_considered = models.PositiveIntegerField(default=0)
    top_candidates = models.JSONField(default=list)
    vetoes = models.JSONField(default=list)
    decision_layer = models.CharField(max_length=1, blank=True)
    reason_code = models.CharField(max_length=80)
    connector_version = models.CharField(max_length=30, default="1")
    normalizer_version = models.CharField(max_length=30, default="1")
    created_at = models.DateTimeField(default=timezone.now)


class CellState(models.Model):
    class State(models.TextChoices):
        PRICE = "preco_atual_coletado"
        CANDIDATE = "candidato_encontrado_aguardando_confirmacao"
        AMBIGUOUS = "mais_de_um_candidato_ambiguo"
        EMPTY = "nenhum_resultado_nas_consultas_executadas"
        REJECTED = "candidatos_rejeitados_com_motivos"
        UNAVAILABLE = "produto_indisponivel_com_evidencia_de_detalhe"
        NOT_SOLD = "fora_de_sortimento_confirmado_por_pessoa_ou_fonte_confiavel"
        NETWORK = "falha_de_rede_ou_limite_de_acesso"
        UNVERIFIED = "conector_nao_verificado_ou_desabilitado"
        SOURCE = "fonte_de_catalogo_ausente_ou_vencida"
        IDENTITY = "identidade_divergente_na_coleta"
        PARTIAL = "rodada_parcial_ou_interrompida"

    run = models.ForeignKey(CollectionRun, on_delete=models.CASCADE, related_name="cell_states")
    product = models.ForeignKey(MasterProduct, on_delete=models.CASCADE)
    retailer = models.ForeignKey(Retailer, on_delete=models.CASCADE)
    state = models.CharField(max_length=80, choices=State.choices)
    reason_code = models.CharField(max_length=80)
    evidence = models.JSONField(default=dict)
    price_observation = models.ForeignKey(PriceObservation, null=True, on_delete=models.SET_NULL)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["run", "product", "retailer"], name="unique_run_cell")
        ]


class ConnectorHealth(models.Model):
    retailer = models.OneToOneField(Retailer, on_delete=models.CASCADE, related_name="health")
    verified = models.BooleanField(default=False)
    verified_reason = models.CharField(max_length=200, blank=True)
    mode = models.CharField(max_length=30, blank=True)
    source_freshness = models.DateTimeField(null=True)
    paused_until = models.DateTimeField(null=True)
    last_http = models.PositiveSmallIntegerField(null=True)
    last_error = models.CharField(max_length=500, blank=True)
    last_success_at = models.DateTimeField(null=True)


class HostRateLimit(models.Model):
    hostname = models.CharField(max_length=253, unique=True)
    next_request_at = models.DateTimeField(default=timezone.now)
    paused_until = models.DateTimeField(null=True)
    last_http = models.PositiveSmallIntegerField(null=True)


class MatchLabel(models.Model):
    product = models.ForeignKey(MasterProduct, on_delete=models.CASCADE)
    retailer = models.ForeignKey(Retailer, on_delete=models.CASCADE)
    external_id = models.CharField(max_length=160, blank=True)
    product_url = models.URLField(max_length=1000, blank=True)
    catalog_name = models.CharField(max_length=300, blank=True)
    label = models.CharField(
        max_length=12,
        choices=[("igual", "Igual"), ("diferente", "Diferente"), ("ausente", "Ausente")],
    )
    source = models.CharField(max_length=40)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["product", "retailer", "external_id", "product_url"],
                name="unique_match_label",
            )
        ]


class ManualPrice(models.Model):
    mapping = models.ForeignKey(Mapping, on_delete=models.PROTECT, related_name="manual_prices")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    source = models.CharField(max_length=10, default="manual", editable=False)
    product_url = models.URLField(max_length=1000)
    price = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )
    observed_at = models.DateTimeField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-observed_at", "-pk"]


class GroundTruth(models.Model):
    product = models.ForeignKey(MasterProduct, on_delete=models.PROTECT)
    retailer = models.ForeignKey(Retailer, on_delete=models.PROTECT)
    url = models.URLField(max_length=1000)
    search_term = models.CharField(max_length=300)
    label = models.CharField(
        max_length=16,
        choices=[
            ("igual", "Igual"),
            ("diferente", "Diferente"),
            ("sem_equivalente", "Sem equivalente"),
        ],
    )
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    reviewed_at = models.DateTimeField()
    split = models.CharField(max_length=8)
    source = models.CharField(max_length=20, default="humano")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["product", "retailer", "url"], name="unique_ground_truth"
            )
        ]
