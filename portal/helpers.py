import csv

from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse

from customs.models import Shipment

SORTS = {
    "newest": "-created_at", "oldest": "created_at", "ref": "shipment_ref", "status": "status",
    "port": "port_of_entry",
}
STAFF_SORTS = {"risk": "-risk_score", "value": "-id"}


def paginate(request, qs, per_page=15):
    page = Paginator(qs, per_page).get_page(request.GET.get("page"))
    q = request.GET.copy()
    q.pop("page", None)
    return page, q.urlencode()


def filter_shipments(request, qs, staff=False):
    """Search / filter / sort driven by the query string. Only whitelisted
    fields are used; risk-based filters are available to staff only."""
    g = request.GET
    if g.get("q"):
        term = g["q"].strip()
        qs = qs.filter(Q(shipment_ref__icontains=term) | Q(carrier_name__icontains=term) |
                       Q(declarations__product_description__icontains=term)).distinct()
    if g.get("status") in Shipment.Status.values:
        qs = qs.filter(status=g["status"])
    if g.get("port"):
        qs = qs.filter(port_of_entry=g["port"])
    if g.get("origin"):
        qs = qs.filter(origin_country__icontains=g["origin"])
    if g.get("direction") in Shipment.Direction.values:
        qs = qs.filter(direction=g["direction"])
    if staff:
        if g.get("risk") == "flagged":
            qs = qs.filter(fraud_flag=True)
        try:
            if g.get("risk_min"):
                qs = qs.filter(risk_score__gte=float(g["risk_min"]))
        except ValueError:
            pass
    sorts = {**SORTS, **(STAFF_SORTS if staff else {})}
    return qs.order_by(sorts.get(g.get("sort"), "-created_at"), "-id")


def shipments_csv(qs, filename, staff=False):
    resp = HttpResponse(content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    w = csv.writer(resp)
    head = ["Reference", "Direction", "Status", "Port", "Country", "Carrier", "Filed", "Cleared", "Est. days"]
    if staff:
        head += ["Risk score", "High-risk flag"]
    w.writerow(head)
    for s in qs.iterator(chunk_size=500):
        row = [s.shipment_ref, s.direction, s.status, s.port_of_entry, s.origin_country, s.carrier_name,
               s.created_at.date().isoformat(), s.cleared_at.date().isoformat() if s.cleared_at else "",
               s.predicted_clearance_days if s.predicted_clearance_days is not None else ""]
        if staff:
            row += [s.risk_score if s.risk_score is not None else "", "yes" if s.fraud_flag else "no"]
        w.writerow([_safe(c) for c in row])
    return resp


def _safe(v):
    """Neutralise CSV/Excel formula injection from user-supplied text."""
    s = str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s


def csv_response(filename, header, rows):
    resp = HttpResponse(content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    w = csv.writer(resp)
    w.writerow(header)
    for r in rows:
        w.writerow([_safe(c) for c in r])
    return resp
