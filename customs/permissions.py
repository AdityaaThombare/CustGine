from rest_framework import permissions
from .models import User


class IsImporterExporterOwner(permissions.BasePermission):
    """Importers/exporters may only access their own shipments; staff roles
    (customs officer, inspector, DRI analyst, admin) see everything."""

    STAFF_ROLES = {
        User.Role.CUSTOMS_OFFICER, User.Role.INSPECTOR,
        User.Role.DRI_ANALYST, User.Role.ADMIN,
    }

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(self, request, view, obj):
        user = request.user
        if user.is_superuser or user.role in self.STAFF_ROLES:
            return True
        shipment = obj if hasattr(obj, "importer_exporter") else getattr(obj, "shipment", None)
        if shipment is None and hasattr(obj, "declaration"):
            shipment = getattr(obj.declaration, "shipment", None)
        return shipment is not None and shipment.importer_exporter_id == user.id


class IsCustomsOfficer(permissions.BasePermission):
    def has_permission(self, request, view):
        u = request.user
        return bool(u and u.is_authenticated and (u.is_superuser or u.role in (User.Role.CUSTOMS_OFFICER, User.Role.ADMIN)))


class IsInspector(permissions.BasePermission):
    def has_permission(self, request, view):
        u = request.user
        return bool(u and u.is_authenticated and (u.is_superuser or u.role in (User.Role.INSPECTOR, User.Role.ADMIN)))


class IsDRIAnalystOrAdmin(permissions.BasePermission):
    def has_permission(self, request, view):
        u = request.user
        return bool(u and u.is_authenticated and (u.is_superuser or u.role in (User.Role.DRI_ANALYST, User.Role.ADMIN)))
