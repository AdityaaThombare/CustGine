from customs.models import Notification, User
from customs.services.access import trader_org_members


def notify(users, title, message="", shipment=None, level=Notification.Level.INFO):
    users = [u for u in users if u is not None]
    if not users:
        return []
    return Notification.objects.bulk_create([
        Notification(user=u, shipment=shipment, title=title[:140], message=message[:500], level=level)
        for u in users
    ])


def notify_trader(shipment, title, message="", level=Notification.Level.INFO):
    return notify(trader_org_members(shipment), title, message, shipment, level)


def notify_role(role, title, message="", shipment=None, level=Notification.Level.INFO):
    return notify(list(User.objects.filter(role=role, is_active=True)), title, message, shipment, level)
