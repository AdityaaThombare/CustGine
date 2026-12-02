"""Role gating for the server-rendered portals (deny by default)."""
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied

from customs.models import User

R = User.Role

HOME = {
    R.IMPORTER: "portal:importer_home", R.EXPORTER: "portal:exporter_home",
    R.IMPORTER_EXPORTER: "portal:importer_home", R.CUSTOMS_OFFICER: "portal:officer_home",
    R.INSPECTOR: "portal:inspector_home", R.DRI_ANALYST: "portal:analyst_home", R.ADMIN: "portal:admin_home",
}


def home_for(user):
    return HOME.get(user.effective_role, "portal:login")


class RoleRequiredMixin(LoginRequiredMixin):
    """Subclasses set `roles` (tuple of Role values). Anyone else gets 403 -
    never a redirect that would hint the page exists for another role."""
    roles = ()
    raise_exception = False

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if not request.user.is_active or request.user.effective_role not in self.roles:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


class TraderRequiredMixin(RoleRequiredMixin):
    roles = (R.IMPORTER, R.EXPORTER, R.IMPORTER_EXPORTER)


def require_roles(*roles):
    def deco(view):
        from functools import wraps
        from django.contrib.auth.decorators import login_required

        @login_required
        @wraps(view)
        def wrapper(request, *a, **kw):
            if request.user.effective_role not in roles:
                raise PermissionDenied
            return view(request, *a, **kw)
        return wrapper
    return deco
