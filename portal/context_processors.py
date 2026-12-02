from django.urls import reverse

from customs.models import Notification, User

R = User.Role

NAV = {
    R.IMPORTER: [("Dashboard", "portal:importer_home"), ("My imports", "portal:importer_shipments"),
                 ("New import", "portal:importer_new"), ("Notifications", "portal:notifications")],
    R.EXPORTER: [("Dashboard", "portal:exporter_home"), ("My exports", "portal:exporter_shipments"),
                 ("New export", "portal:exporter_new"), ("Compliance guide", "portal:exporter_guide"),
                 ("Notifications", "portal:notifications")],
    R.IMPORTER_EXPORTER: [("Import dashboard", "portal:importer_home"), ("My imports", "portal:importer_shipments"),
                          ("New import", "portal:importer_new"), ("Export dashboard", "portal:exporter_home"),
                          ("My exports", "portal:exporter_shipments"), ("New export", "portal:exporter_new"),
                          ("Notifications", "portal:notifications")],
    R.CUSTOMS_OFFICER: [("Dashboard", "portal:officer_home"), ("Assessment queue", "portal:officer_queue"),
                        ("My cases", "portal:officer_mine"), ("Release queue", "portal:officer_release"),
                        ("All shipments", "portal:officer_all"), ("Notifications", "portal:notifications")],
    R.INSPECTOR: [("Dashboard", "portal:inspector_home"), ("Inspection queue", "portal:inspector_queue"),
                  ("History", "portal:inspector_history"), ("Notifications", "portal:notifications")],
    R.DRI_ANALYST: [("Dashboard", "portal:analyst_home"), ("Risk-review queue", "portal:analyst_queue"),
                    ("Reviewed cases", "portal:analyst_reviewed"), ("Model performance", "portal:analyst_models"),
                    ("Notifications", "portal:notifications")],
    R.ADMIN: [("Dashboard", "portal:admin_home"), ("Users", "portal:admin_users"), ("Organizations", "portal:admin_orgs"), ("Roles & permissions", "portal:admin_roles"),
              ("Ports", "portal:admin_ports"), ("Tariff (HS codes)", "portal:admin_hscodes"),
              ("Workload", "portal:admin_workload"), ("Analytics", "portal:admin_analytics"),
              ("Risk settings", "portal:admin_settings"), ("Audit log", "portal:admin_audit"),
              ("System health", "portal:admin_health"), ("ML models", "portal:admin_models"),
              ("Reports", "portal:admin_reports")],
}

PORTAL_NAME = {
    R.IMPORTER: "Importer portal", R.EXPORTER: "Exporter portal", R.IMPORTER_EXPORTER: "Trader portal",
    R.CUSTOMS_OFFICER: "Officer workspace", R.INSPECTOR: "Inspector workspace",
    R.DRI_ANALYST: "DRI analyst workspace", R.ADMIN: "Administration",
}


def portal(request):
    u = getattr(request, "user", None)
    if not (u and u.is_authenticated):
        return {}
    role = u.effective_role
    nav = [{"label": label, "url": reverse(name), "name": name} for label, name in NAV.get(role, [])]
    current = getattr(getattr(request, "resolver_match", None), "view_name", "") or ""
    for item in nav:
        item["active"] = current == item["name"]
    return {
        "nav_items": nav, "portal_name": PORTAL_NAME.get(role, "Portal"), "role_display": dict(User.Role.choices).get(role, role),
        "unread_count": Notification.objects.filter(user=u, is_read=False).count(),
    }
