from django.contrib.auth.password_validation import validate_password
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .models import (
    AuditLog,
    CollectionEvent,
    CollectionRun,
    CurrentPrice,
    ListItem,
    ManualPrice,
    Mapping,
    MappingCandidate,
    MasterProduct,
    PriceObservation,
    ProductEAN,
    ProductList,
    Retailer,
    User,
)
from .normalization import hard_match_veto


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(trim_whitespace=False, write_only=True)
    remember = serializers.BooleanField(default=True)


class AccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "email", "display_name", "role", "is_active", "last_login", "date_joined"]
        read_only_fields = ["id", "last_login", "date_joined"]


class AccountCreateSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=12)

    class Meta:
        model = User
        fields = ["id", "email", "display_name", "role", "password", "is_active"]
        read_only_fields = ["id"]

    def validate_password(self, value):
        validate_password(value)
        return value

    def create(self, validated_data):
        password = validated_data.pop("password")
        return User.objects.create_user(password=password, **validated_data)


class PasswordResetSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True, min_length=12)

    def validate_password(self, value):
        validate_password(value)
        return value


class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(write_only=True, trim_whitespace=False)
    new_password = serializers.CharField(write_only=True, min_length=12, trim_whitespace=False)
    confirm_password = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate(self, attrs):
        user = self.context["request"].user
        if not user.check_password(attrs["current_password"]):
            raise serializers.ValidationError({"current_password": "A senha atual está incorreta."})
        if attrs["new_password"] != attrs["confirm_password"]:
            raise serializers.ValidationError(
                {"confirm_password": "As senhas novas não coincidem."}
            )
        if attrs["current_password"] == attrs["new_password"]:
            raise serializers.ValidationError(
                {"new_password": "Escolha uma senha diferente da atual."}
            )
        validate_password(attrs["new_password"], user=user)
        return attrs


class PasteUrlSerializer(serializers.Serializer):
    product_id = serializers.PrimaryKeyRelatedField(queryset=MasterProduct.objects.all())
    retailer_id = serializers.PrimaryKeyRelatedField(queryset=Retailer.objects.filter(active=True))
    url = serializers.URLField(max_length=1000)


class RetailerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Retailer
        fields = [
            "id",
            "slug",
            "name",
            "network",
            "unit",
            "base_url",
            "connector_key",
            "active",
            "verified",
            "order",
            "is_reference",
            "public_config",
            "checked_at",
        ]
        read_only_fields = ["id", "checked_at"]


class ProductEANSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductEAN
        fields = ["id", "gtin14", "primary"]
        read_only_fields = ["id"]


class MasterProductSerializer(serializers.ModelSerializer):
    eans = ProductEANSerializer(many=True, read_only=True)
    mapping_status = serializers.SerializerMethodField()

    class Meta:
        model = MasterProduct
        fields = [
            "id",
            "erp_code",
            "description",
            "normalized_description",
            "brand",
            "measure_amount",
            "measure_unit",
            "units_per_pack",
            "packaging",
            "variants",
            "department",
            "buyer",
            "supplier",
            "priority",
            "aliases",
            "image_url",
            "category",
            "active",
            "eans",
            "mapping_status",
            "created_at",
        ]
        read_only_fields = ["id", "normalized_description", "created_at", "mapping_status", "eans"]

    def get_mapping_status(self, obj) -> dict[str, str]:
        return {mapping.retailer.slug: mapping.status for mapping in obj.mappings.all()}


class ListItemSerializer(serializers.ModelSerializer):
    product = MasterProductSerializer(read_only=True)
    product_id = serializers.PrimaryKeyRelatedField(
        source="product", queryset=MasterProduct.objects.filter(active=True), write_only=True
    )

    class Meta:
        model = ListItem
        fields = ["id", "product", "product_id", "position", "note", "active", "added_at"]
        read_only_fields = ["id", "added_at"]


class ProductListSerializer(serializers.ModelSerializer):
    item_count = serializers.SerializerMethodField()
    created_by_name = serializers.CharField(source="created_by.display_name", read_only=True)
    updated_by_name = serializers.CharField(source="updated_by.display_name", read_only=True)

    class Meta:
        model = ProductList
        fields = [
            "id",
            "name",
            "description",
            "retailers",
            "archived",
            "item_count",
            "created_by",
            "created_by_name",
            "updated_by",
            "updated_by_name",
            "created_at",
            "updated_at",
            "last_collection_at",
        ]
        read_only_fields = [
            "id",
            "item_count",
            "created_by",
            "created_by_name",
            "updated_by",
            "updated_by_name",
            "created_at",
            "updated_at",
            "last_collection_at",
        ]

    def get_item_count(self, obj) -> int:
        if hasattr(obj, "active_item_count"):
            return obj.active_item_count
        return obj.items.filter(active=True).count()


class MappingCandidateSerializer(serializers.ModelSerializer):
    retailer_slug = serializers.CharField(source="retailer.slug", read_only=True)
    vetoes = serializers.SerializerMethodField()

    def get_vetoes(self, obj) -> list[str]:
        if any(reason.startswith("Camada ") for reason in obj.reasons):
            return obj.vetoes
        product = self.context.get("master_product") or obj.product
        return hard_match_veto(
            {"description": product.description, "brand": product.brand},
            {"name": obj.name, "brand": obj.brand, "measure": obj.measure},
        )

    class Meta:
        model = MappingCandidate
        fields = [
            "id",
            "product",
            "retailer",
            "retailer_slug",
            "external_id",
            "external_sku",
            "external_gtin",
            "product_url",
            "name",
            "brand",
            "measure",
            "score",
            "reasons",
            "vetoes",
            "evidence",
            "observed_price",
            "generated_at",
            "dismissed",
        ]
        read_only_fields = ["id", "generated_at"]


class ManualPriceSerializer(serializers.ModelSerializer):
    label_photo_url = serializers.URLField(required=False, allow_blank=True, write_only=True)
    product_url = serializers.URLField(required=False, allow_blank=True)

    def validate(self, attrs):
        if not attrs.get("product_url") and not attrs.get("label_photo_url"):
            raise serializers.ValidationError(
                "Informe o endereço do produto ou da foto da etiqueta."
            )
        return attrs

    def create(self, validated_data):
        validated_data.pop("label_photo_url", None)
        return super().create(validated_data)

    author_name = serializers.CharField(source="author.display_name", read_only=True)

    def validate_observed_at(self, value):
        from django.utils import timezone

        if value > timezone.now():
            raise serializers.ValidationError("A data da leitura não pode ser futura.")
        return value

    class Meta:
        model = ManualPrice
        fields = [
            "price",
            "observed_at",
            "product_url",
            "label_photo_url",
            "author_name",
            "source",
            "created_at",
        ]
        read_only_fields = ["source", "created_at"]


class MappingSerializer(serializers.ModelSerializer):
    manual_price = serializers.SerializerMethodField()

    @extend_schema_field(ManualPriceSerializer(allow_null=True))
    def get_manual_price(self, obj):
        price = next(iter(obj.manual_prices.all()), None)
        return ManualPriceSerializer(price).data if price else None

    product = MasterProductSerializer(read_only=True)
    retailer = RetailerSerializer(read_only=True)
    candidates = serializers.SerializerMethodField()
    candidate_id = serializers.IntegerField(write_only=True, required=False)

    @extend_schema_field(MappingCandidateSerializer(many=True))
    def get_candidates(self, obj):
        prefetched = getattr(obj.product, "active_candidates", None)
        candidates = (
            [candidate for candidate in prefetched if candidate.retailer_id == obj.retailer_id]
            if prefetched is not None
            else obj.product.candidates.filter(retailer_id=obj.retailer_id, dismissed=False)
        )
        return MappingCandidateSerializer(
            candidates,
            many=True,
            context={**self.context, "master_product": obj.product},
        ).data

    class Meta:
        model = Mapping
        fields = [
            "id",
            "product",
            "retailer",
            "status",
            "equivalence",
            "candidates",
            "manual_price",
            "external_id",
            "external_sku",
            "external_gtin",
            "product_url",
            "catalog_name",
            "catalog_brand",
            "catalog_measure",
            "method",
            "score",
            "evidence",
            "confirmed_by",
            "confirmed_at",
            "last_validated_at",
            "candidate_id",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "confirmed_by",
            "confirmed_at",
            "last_validated_at",
            "updated_at",
        ]


class PriceObservationSerializer(serializers.ModelSerializer):
    class Meta:
        model = PriceObservation
        fields = [
            "id",
            "observed_at",
            "regular_price",
            "promotional_price",
            "club_price",
            "quantity_offer",
            "sale_unit",
            "price_per_measure",
            "availability",
            "catalog_name",
            "product_url",
            "status",
            "error_code",
            "error_message",
        ]
        read_only_fields = fields


class CurrentPriceSerializer(serializers.ModelSerializer):
    observation = PriceObservationSerializer(read_only=True)
    is_fresh = serializers.BooleanField(read_only=True)

    class Meta:
        model = CurrentPrice
        fields = ["observation", "updated_at", "is_fresh"]
        read_only_fields = fields


class CollectionRunSerializer(serializers.ModelSerializer):
    completed_jobs = serializers.SerializerMethodField()
    total_jobs = serializers.SerializerMethodField()

    class Meta:
        model = CollectionRun
        fields = [
            "id",
            "kind",
            "product_list",
            "started_by",
            "started_at",
            "finished_at",
            "status",
            "totals",
            "coverage_by_retailer",
            "created_at",
            "completed_jobs",
            "total_jobs",
        ]
        read_only_fields = fields

    def get_completed_jobs(self, obj) -> int:
        return obj.jobs.filter(status="concluido").count()

    def get_total_jobs(self, obj) -> int:
        return obj.jobs.count()


class CollectionEventSerializer(serializers.ModelSerializer):
    retailer_slug = serializers.CharField(source="retailer.slug", read_only=True)

    class Meta:
        model = CollectionEvent
        fields = ["id", "retailer_slug", "stage", "url", "message", "http_status", "created_at"]
        read_only_fields = fields


class ImportPreviewSerializer(serializers.Serializer):
    file = serializers.FileField()
    columns = serializers.JSONField(required=False, default=dict)

    def validate_file(self, file):
        if file.size > 5 * 1024 * 1024:
            raise serializers.ValidationError("O arquivo excede 5 MiB.")
        name = file.name.lower()
        if not name.endswith((".csv", ".xlsx")):
            raise serializers.ValidationError("Envie um arquivo CSV ou XLSX.")
        return file


class ListImportConfirmSerializer(serializers.Serializer):
    product_list = serializers.PrimaryKeyRelatedField(queryset=ProductList.objects.all())
    rows = serializers.ListField(child=serializers.DictField(), max_length=5000)


class AddListItemSerializer(serializers.Serializer):
    product_id = serializers.PrimaryKeyRelatedField(
        source="product", queryset=MasterProduct.objects.filter(active=True)
    )
    note = serializers.CharField(max_length=300, allow_blank=True, required=False, default="")


class MappingConfirmSerializer(serializers.Serializer):
    candidate_id = serializers.IntegerField(required=False)
    equivalence = serializers.ChoiceField(choices=Mapping.Equivalence.choices, required=False)
    external_id = serializers.CharField(max_length=160, required=False, allow_blank=True)
    external_sku = serializers.CharField(max_length=160, required=False, allow_blank=True)
    external_gtin = serializers.CharField(max_length=64, required=False, allow_blank=True)
    product_url = serializers.URLField(max_length=1000, required=False, allow_blank=True)
    catalog_name = serializers.CharField(max_length=300, required=False, allow_blank=True)
    catalog_brand = serializers.CharField(max_length=160, required=False, allow_blank=True)
    catalog_measure = serializers.CharField(max_length=100, required=False, allow_blank=True)

    def validate(self, attrs):
        if not attrs.get("candidate_id") and not any(
            attrs.get(field) for field in ("external_id", "external_sku", "product_url")
        ):
            raise serializers.ValidationError("Informe um candidato ou uma chave direta.")
        return attrs


class BatchConfirmSerializer(serializers.Serializer):
    preview_token = serializers.CharField()
    candidate_ids = serializers.ListField(
        child=serializers.IntegerField(), min_length=1, max_length=250
    )


class SearchSerializer(serializers.Serializer):
    q = serializers.CharField(max_length=200)


class AuditLogSerializer(serializers.ModelSerializer):
    user_name = serializers.CharField(source="user.display_name", read_only=True)

    class Meta:
        model = AuditLog
        fields = [
            "id",
            "user_name",
            "action",
            "entity",
            "entity_id",
            "before",
            "after",
            "created_at",
        ]
        read_only_fields = fields
