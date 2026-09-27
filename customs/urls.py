from django.urls import path, include
from rest_framework.routers import DefaultRouter
from . import dashboards

from .views import (
    HSCodeViewSet, ShipmentViewSet, DeclarationViewSet, DutyAssessmentViewSet,
    InspectionViewSet, PaymentViewSet, MLToolsViewSet, AnalyticsViewSet,
    MLPredictionLogViewSet, AuditLogViewSet, UserProfileView,
)

from .dashboards import (
    shipment_statistics,
    risk_analytics,
    payment_analytics,
    inspection_analytics,
    performance_metrics,
)

router = DefaultRouter()
router.register("hs-codes", HSCodeViewSet, basename="hscode")
router.register("shipments", ShipmentViewSet, basename="shipment")
router.register("declarations", DeclarationViewSet, basename="declaration")
router.register("duty-assessments", DutyAssessmentViewSet, basename="dutyassessment")
router.register("inspections", InspectionViewSet, basename="inspection")
router.register("payments", PaymentViewSet, basename="payment")
router.register("ml-tools", MLToolsViewSet, basename="mltools")
router.register("analytics", AnalyticsViewSet, basename="analytics")
router.register("ml-prediction-logs", MLPredictionLogViewSet, basename="mlpredictionlog")
router.register("audit-logs", AuditLogViewSet, basename="auditlog")

urlpatterns = [
    # API endpoints
    path('api/', include(router.urls)),
    path('api/profile/', UserProfileView.as_view(), name='user_profile'),


    # API Statistics Endpoints
    path('api/statistics/shipments/', shipment_statistics, name='api_shipment_stats'),
    path('api/statistics/risk/', risk_analytics, name='api_risk_stats'),
    path('api/statistics/payments/', payment_analytics, name='api_payment_stats'),
    path('api/statistics/inspections/', inspection_analytics, name='api_inspection_stats'),
    path('api/statistics/performance/', performance_metrics, name='api_performance'),
]
