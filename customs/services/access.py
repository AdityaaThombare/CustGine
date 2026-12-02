"""Object-level visibility rules — the single source of truth.

Every list/detail view, API viewset and download goes through these helpers,
so changing an ID in a URL can never reveal another organization's data:
out-of-scope objects are simply absent from the queryset (-> 404, which also
avoids confirming that the object exists).
"""
from django.db.models import Exists, OuterRef, Q
from django.http import Http404

from customs.models import Document, Inspection, Notification, Shipment, User

ROLE = User.Role


def has_role(user, *roles) -> bool:
    return bool(user and user.is_authenticated and user.is_active and user.effective_role in roles)


def visible_shipments(user):
    """Shipments this user may see at all (read scope)."""
    qs = Shipment.objects.all()
    if not (user and user.is_authenticated and user.is_active):
        return qs.none()
    role = user.effective_role
    if role in User.TRADER_ROLES:
        org = user.organization
        if org is not None and not org.is_active:
            return qs.none()
        if user.organization_id:
            qs = qs.filter(importer_exporter__organization_id=user.organization_id)
        else:
            qs = qs.filter(importer_exporter_id=user.id)
        return qs.filter(direction__in=user.allowed_directions)
    if role == ROLE.INSPECTOR:
        mine_or_open = Inspection.objects.filter(shipment=OuterRef("pk")).filter(
            Q(inspector=user) | Q(inspector__isnull=True, result=Inspection.Result.PENDING)
        )
        return qs.filter(Exists(mine_or_open))
    if role in (ROLE.CUSTOMS_OFFICER, ROLE.DRI_ANALYST, ROLE.ADMIN):
        return qs
    return qs.none()


def get_visible_shipment(user, pk, queryset=None):
    qs = queryset if queryset is not None else Shipment.objects.all()
    try:
        return qs.filter(pk__in=visible_shipments(user).values("pk")).get(pk=pk)
    except (Shipment.DoesNotExist, ValueError):
        raise Http404("Shipment not found")


def visible_documents(user):
    docs = Document.objects.filter(shipment__in=visible_shipments(user).values("pk"))
    if user.is_trader:
        docs = docs.filter(is_internal=False)
    return docs


def visible_inspections(user):
    qs = Inspection.objects.all()
    role = user.effective_role
    if role == ROLE.INSPECTOR:
        return qs.filter(Q(inspector=user) | Q(inspector__isnull=True, result=Inspection.Result.PENDING))
    if role in (ROLE.CUSTOMS_OFFICER, ROLE.DRI_ANALYST, ROLE.ADMIN):
        return qs
    if user.is_trader:
        return qs.filter(shipment__in=visible_shipments(user).values("pk"))
    return qs.none()


def own_notifications(user):
    return Notification.objects.filter(user=user)


def trader_org_members(shipment):
    """Accounts that should hear about a shipment: the owner plus active
    colleagues in the same organization (who can also see it)."""
    owner = shipment.importer_exporter
    if owner.organization_id:
        return list(User.objects.filter(organization_id=owner.organization_id, is_active=True,
                                        role__in=User.TRADER_ROLES))
    return [owner]
