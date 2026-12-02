from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .dashboards import (
    inspection_analytics, payment_analytics, performance_metrics, risk_analytics, shipment_statistics,
)
from .views import (
    AnalyticsViewSet, AuditLogViewSet, DeclarationViewSet, DocumentViewSet, DutyAssessmentViewSet,
    HSCodeViewSet, InspectionViewSet, MLPredictionLogViewSet, MLToolsViewSet, NotificationViewSet,
    PaymentViewSet, ShipmentViewSet, UserProfileView,
)
from .usage_demo import UsageDemoControlView, UsageDemoView

router = DefaultRouter()
router.register("hs-codes", HSCodeViewSet, basename="hscode")
router.register("shipments", ShipmentViewSet, basename="shipment")
router.register("declarations", DeclarationViewSet, basename="declaration")
router.register("duty-assessments", DutyAssessmentViewSet, basename="dutyassessment")
router.register("inspections", InspectionViewSet, basename="inspection")
router.register("payments", PaymentViewSet, basename="payment")
router.register("documents", DocumentViewSet, basename="document")
router.register("notifications", NotificationViewSet, basename="notification")
router.register("ml-tools", MLToolsViewSet, basename="mltools")
router.register("analytics", AnalyticsViewSet, basename="analytics")
router.register("ml-prediction-logs", MLPredictionLogViewSet, basename="mlpredictionlog")
router.register("audit-logs", AuditLogViewSet, basename="auditlog")

urlpatterns = [
    path("api/", include(router.urls)),
    path("api/usage-demo/", UsageDemoView.as_view(), name="usage_demo"),
    path("api/usage-demo/control/", UsageDemoControlView.as_view(), name="usage_demo_control"),
    path("api/profile/", UserProfileView.as_view(), name="user_profile"),

    path("api/statistics/shipments/", shipment_statistics, name="api_shipment_stats"),
    path("api/statistics/risk/", risk_analytics, name="api_risk_stats"),
    path("api/statistics/payments/", payment_analytics, name="api_payment_stats"),
    path("api/statistics/inspections/", inspection_analytics, name="api_inspection_stats"),
    path("api/statistics/performance/", performance_metrics, name="api_performance"),
]
