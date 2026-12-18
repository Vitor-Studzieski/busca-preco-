from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import (
    AuditLog,
    CollectionEvent,
    CollectionJob,
    CollectionRun,
    CurrentPrice,
    ListItem,
    LoginThrottle,
    Mapping,
    MappingCandidate,
    MasterProduct,
    PriceObservation,
    ProductEAN,
    ProductList,
    Retailer,
    RetailerNetworkState,
    User,
)


class AccountCreationForm(forms.ModelForm):
    password1 = forms.CharField(label="Senha", widget=forms.PasswordInput, min_length=12)
    password2 = forms.CharField(label="Confirme a senha", widget=forms.PasswordInput, min_length=12)

    class Meta:
        model = User
        fields = ("email", "display_name", "role")

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("password1") != cleaned.get("password2"):
            self.add_error("password2", "As senhas não coincidem.")
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data["password1"])
        if commit:
            user.save()
            self.save_m2m()
        return user


class AccountChangeForm(forms.ModelForm):
    class Meta:
        model = User
        fields = (
            "email",
            "display_name",
            "role",
            "is_active",
            "is_staff",
            "is_superuser",
            "groups",
            "user_permissions",
        )


@admin.register(User)
class AccountAdmin(UserAdmin):
    model = User
    form = AccountChangeForm
    add_form = AccountCreationForm
    list_display = ["email", "display_name", "role", "is_active", "last_login"]
    list_filter = ["role", "is_active", "is_staff"]
    search_fields = ["email", "display_name"]
    ordering = ["email"]
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Perfil", {"fields": ("display_name", "role")}),
        (
            "Permissões",
            {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")},
        ),
        ("Datas", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("email", "display_name", "role", "password1", "password2"),
            },
        ),
    )
    readonly_fields = ["last_login", "date_joined"]


@admin.register(Retailer)
class RetailerAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "active", "verified", "is_reference"]
    list_filter = ["active", "verified", "is_reference"]
    search_fields = ["name", "slug", "network", "unit"]


@admin.register(MasterProduct)
class MasterProductAdmin(admin.ModelAdmin):
    list_display = ["erp_code", "description", "brand", "active"]
    list_filter = ["active", "category"]
    search_fields = ["erp_code", "description", "normalized_description"]


@admin.register(ProductList)
class ProductListAdmin(admin.ModelAdmin):
    list_display = ["name", "archived", "created_at", "updated_at"]
    list_filter = ["archived"]
    search_fields = ["name", "description"]


for model in [
    ProductEAN,
    ListItem,
    Mapping,
    MappingCandidate,
    PriceObservation,
    CurrentPrice,
    CollectionRun,
    CollectionJob,
    RetailerNetworkState,
    CollectionEvent,
    AuditLog,
    LoginThrottle,
]:
    admin.site.register(model)
