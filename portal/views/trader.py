"""Importer and exporter workspaces. One implementation parameterised by
direction, but with distinct URLs, navigation, labels, requirements and
dashboards for each."""
from datetime import timedelta

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Sum
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views import View

from customs.models import Payment, Shipment
from customs.services import access, documents as docsvc, workflow
from customs.services.workflow import WorkflowError
from portal.forms import LineFormSet, ShipmentHeaderForm
from portal.helpers import filter_shipments, paginate, shipments_csv
from portal.mixins import TraderRequiredMixin

S = Shipment.Status
IN_PROGRESS = [S.FILED, S.UNDER_ASSESSMENT, S.MORE_INFO_REQUIRED, S.INSPECTION_PENDING, S.DUTY_PENDING, S.DUTY_PAID]

CONFIG = {
    "IMPORT": {
        "key": "importer", "title": "Imports", "noun": "import", "new_label": "New import",
        "partner": "Country of origin", "port": "Port of entry",
        "intro": "Bring goods into India: declare, classify, pay duty and track release.",
    },
    "EXPORT": {
        "key": "exporter", "title": "Exports", "noun": "export", "new_label": "New export",
        "partner": "Destination country", "port": "Port of exit",
        "intro": "Send goods out of India: file the export declaration, supply compliance documents and track release.",
    },
}

EXPORT_GUIDE = [
    ("Shipping bill", "The export declaration itself. Required for every export shipment."),
    ("Commercial invoice & packing list", "Must match the declared value and quantities on the declaration."),
    ("Permits for restricted goods", "Goods under restricted HS codes (e.g. live animals, certain foods, medical devices) need agency permission before customs will release them."),
    ("Quality / phytosanitary certificates", "Often required by the destination country for food and agricultural products."),
    ("Correct HS code", "Use the suggestion tool, then confirm against the tariff. Wrong classification delays release."),
    ("Know your milestones", "Assessment -> (inspection) -> duty/fees -> release. Each step shows on the shipment timeline."),
]


class DirectionMixin(TraderRequiredMixin):
    direction = None

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and request.user.is_active and self.direction not in request.user.allowed_directions:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    @property
    def cfg(self):
        return CONFIG[self.direction]

    def base_qs(self):
        return access.visible_shipments(self.request.user).filter(direction=self.direction)


class Dashboard(DirectionMixin, View):
    def get(self, request):
        qs = self.base_qs()
        counts = dict(qs.values_list("status").annotate(n=Count("id")))
        attention = qs.filter(status__in=[S.MORE_INFO_REQUIRED, S.DUTY_PENDING]).order_by("-updated_at")[:6]
        recent = qs.order_by("-created_at")[:6]
        eta = qs.filter(status__in=IN_PROGRESS, predicted_clearance_days__isnull=False).order_by("predicted_clearance_days")[:5]
        month = timezone.now() - timedelta(days=180)
        monthly = {}
        for s in qs.filter(created_at__gte=month).values_list("created_at", flat=True):
            k = s.strftime("%Y-%m")
            monthly[k] = monthly.get(k, 0) + 1
        pending_total = Payment.objects.filter(shipment__in=qs.filter(status=S.DUTY_PENDING).values("pk"),
                                               status="PENDING").aggregate(t=Sum("amount_inr"))["t"] or 0
        ctx = {
            "cfg": self.cfg, "direction": self.direction,
            "kpis": [
                ("Total", sum(counts.values()), "all shipments"),
                ("In progress", sum(counts.get(s, 0) for s in IN_PROGRESS), "being processed"),
                ("Pending payments", counts.get(S.DUTY_PENDING, 0), f"INR {pending_total:,.2f} due (sandbox)"),
                ("Inspections", counts.get(S.INSPECTION_PENDING, 0), "awaiting inspection"),
                ("Cleared", counts.get(S.CLEARED, 0), "released"),
                ("Needs attention", counts.get(S.MORE_INFO_REQUIRED, 0) + counts.get(S.DUTY_PENDING, 0), "action required from you"),
            ],
            "attention": attention, "recent": recent, "eta": eta,
            "chart": {"labels": [dict(S.choices)[k] for k in counts], "data": list(counts.values())},
            "monthly": {"labels": sorted(monthly), "data": [monthly[k] for k in sorted(monthly)]},
        }
        return render(request, "portal/trader/dashboard.html", ctx)


class ShipmentList(DirectionMixin, View):
    def get(self, request):
        qs = filter_shipments(request, self.base_qs().select_related("importer_exporter"))
        if request.GET.get("export") == "csv":
            return shipments_csv(qs, f"my-{self.cfg['noun']}s.csv")
        page, qstr = paginate(request, qs)
        ports = self.base_qs().values_list("port_of_entry", flat=True).distinct().order_by("port_of_entry")
        return render(request, "portal/trader/list.html", {
            "cfg": self.cfg, "direction": self.direction, "page": page, "qstr": qstr,
            "statuses": Shipment.Status.choices, "ports": ports, "sorts": ["newest", "oldest", "ref", "status", "port"],
            "params": request.GET,
        })


class NewShipment(DirectionMixin, View):
    def _forms(self, request):
        data = request.POST if request.method == "POST" else None
        return ShipmentHeaderForm(data, direction=self.direction), LineFormSet(data, prefix="lines")

    def get(self, request):
        header, lines = self._forms(request)
        return render(request, "portal/trader/new.html", {"cfg": self.cfg, "direction": self.direction, "header": header, "lines": lines,
                                                           "required": docsvc.REQUIRED_BY_DIRECTION[self.direction]})

    def post(self, request):
        header, lines = self._forms(request)
        if header.is_valid() and lines.is_valid():
            data = [f.cleaned_data for f in lines.forms if f.cleaned_data]
            try:
                s = workflow.file_shipment(
                    request.user, direction=self.direction, carrier_name=header.cleaned_data["carrier_name"],
                    port_of_entry=header.cleaned_data["port_of_entry"], origin_country=header.cleaned_data["origin_country"],
                    lines=data)
            except WorkflowError as e:
                header.add_error(None, str(e))
            else:
                messages.success(request, f"Shipment {s.shipment_ref} filed. Next: upload the supporting documents.")
                return redirect("portal:shipment_detail", pk=s.pk)
        return render(request, "portal/trader/new.html", {"cfg": self.cfg, "direction": self.direction, "header": header, "lines": lines,
                                                          "required": docsvc.REQUIRED_BY_DIRECTION[self.direction]}, status=400)


class ExporterGuide(DirectionMixin, View):
    direction = "EXPORT"

    def get(self, request):
        restricted = list(__import__("customs.models", fromlist=["HSCode"]).HSCode.objects.filter(is_restricted=True)[:15])
        return render(request, "portal/trader/guide.html", {"guide": EXPORT_GUIDE, "restricted": restricted})
