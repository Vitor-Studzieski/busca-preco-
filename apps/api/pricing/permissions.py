from rest_framework.permissions import BasePermission

from .models import User


class IsProgrammer(BasePermission):
    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and request.user.role == User.Role.PROGRAMMER
        )


class IsAdminOrProgrammer(BasePermission):
    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and request.user.role in {User.Role.PROGRAMMER, User.Role.ADMIN}
        )


class CanManageUsers(IsAdminOrProgrammer):
    pass
