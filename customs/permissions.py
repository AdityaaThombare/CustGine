"""DRF permission classes. Deny by default: each class names the exact roles
it admits (superusers count as ADMIN). Object-level scoping is done in the
querysets (customs.services.access) so that out-of-scope objects 404."""
from rest_framework import permissions

from .models import User

R = User.Role


def _roles(*names):
    class _Perm(permissions.BasePermission):
        allowed = names

        def has_permission(self, request, view):
            u = request.user
            return bool(u and u.is_authenticated and u.is_active and u.effective_role in self.allowed)

    return _Perm


IsTrader = _roles(R.IMPORTER_EXPORTER, R.IMPORTER, R.EXPORTER)
IsCustomsOfficer = _roles(R.CUSTOMS_OFFICER)
IsInspector = _roles(R.INSPECTOR)
IsDRIAnalyst = _roles(R.DRI_ANALYST)
IsAdminRole = _roles(R.ADMIN)
IsDRIAnalystOrAdmin = _roles(R.DRI_ANALYST, R.ADMIN)
IsOfficerOrAnalystOrAdmin = _roles(R.CUSTOMS_OFFICER, R.DRI_ANALYST, R.ADMIN)
IsOfficerOrAdmin = _roles(R.CUSTOMS_OFFICER, R.ADMIN)
IsInspectorOrOfficerOrAdmin = _roles(R.INSPECTOR, R.CUSTOMS_OFFICER, R.ADMIN)
IsAnyRole = _roles(R.IMPORTER_EXPORTER, R.IMPORTER, R.EXPORTER, R.CUSTOMS_OFFICER, R.INSPECTOR, R.DRI_ANALYST, R.ADMIN)
