from django.contrib.auth import views as av
from django.contrib.auth.views import LogoutView
from django.urls import path, reverse_lazy
from django.views.generic import RedirectView

from portal.views import admin as adm
from portal.views import auth, common, staff, trader

app_name = "portal"

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="portal:home", permanent=False)),
    path("healthz", common.healthz, name="healthz"),

    # ---- accounts
    path("accounts/login/", auth.PortalLoginView.as_view(), name="login"),
    path("accounts/logout/", LogoutView.as_view(), name="logout"),
    path("accounts/register/", auth.register, name="register"),
    path("accounts/profile/", auth.profile, name="profile"),
    path("accounts/password/change/", av.PasswordChangeView.as_view(
        template_name="portal/auth/form_card.html", success_url=reverse_lazy("portal:password_change_done"),
        extra_context={"title": "Change password"}), name="password_change"),
    path("accounts/password/change/done/", av.PasswordChangeDoneView.as_view(
        template_name="portal/auth/done_card.html", extra_context={"title": "Password changed", "text": "Your password was updated."}),
        name="password_change_done"),
    path("accounts/password/reset/", av.PasswordResetView.as_view(
        template_name="portal/auth/form_card.html", email_template_name="portal/auth/reset_email.txt",
        subject_template_name="portal/auth/reset_subject.txt", success_url=reverse_lazy("portal:password_reset_done"),
        extra_context={"title": "Reset your password", "hint": "We will email you a link if the address matches an account."}),
        name="password_reset"),
    path("accounts/password/reset/sent/", av.PasswordResetDoneView.as_view(
        template_name="portal/auth/done_card.html", extra_context={"title": "Check your email", "text": "If that address has an account, a reset link is on its way."}),
        name="password_reset_done"),
    path("accounts/password/reset/<uidb64>/<token>/", av.PasswordResetConfirmView.as_view(
        template_name="portal/auth/form_card.html", success_url=reverse_lazy("portal:password_reset_complete"),
        extra_context={"title": "Choose a new password"}), name="password_reset_confirm"),
    path("accounts/password/reset/complete/", av.PasswordResetCompleteView.as_view(
        template_name="portal/auth/done_card.html", extra_context={"title": "Password reset", "text": "You can now sign in with your new password.", "login": True}),
        name="password_reset_complete"),

    # ---- role redirect + shared
    path("portal/", auth.home, name="home"),
    path("portal/notifications/", common.notifications, name="notifications"),
    path("portal/shipments/<int:pk>/", common.shipment_detail, name="shipment_detail"),
    path("portal/shipments/<int:pk>/do/<slug:name>/", common.shipment_action, name="shipment_action"),
    path("portal/shipments/<int:pk>/pdf/<slug:kind>/", common.shipment_pdf, name="shipment_pdf"),
    path("portal/documents/<int:pk>/download/", common.download_document, name="document_download"),
    path("portal/api/hs-suggest/", common.api_hs_suggest, name="api_hs_suggest"),
    path("portal/api/hs-search/", common.api_hs_search, name="api_hs_search"),
    path("portal/api/duty-preview/", common.api_duty_preview, name="api_duty_preview"),

    # ---- importer
    path("portal/importer/", trader.Dashboard.as_view(direction="IMPORT"), name="importer_home"),
    path("portal/importer/shipments/", trader.ShipmentList.as_view(direction="IMPORT"), name="importer_shipments"),
    path("portal/importer/new/", trader.NewShipment.as_view(direction="IMPORT"), name="importer_new"),
    # ---- exporter
    path("portal/exporter/", trader.Dashboard.as_view(direction="EXPORT"), name="exporter_home"),
    path("portal/exporter/shipments/", trader.ShipmentList.as_view(direction="EXPORT"), name="exporter_shipments"),
    path("portal/exporter/new/", trader.NewShipment.as_view(direction="EXPORT"), name="exporter_new"),
    path("portal/exporter/guide/", trader.ExporterGuide.as_view(direction="EXPORT"), name="exporter_guide"),

    # ---- officer
    path("portal/officer/", staff.OfficerHome.as_view(), name="officer_home"),
    path("portal/officer/queue/", staff.OfficerQueue.as_view(), name="officer_queue"),
    path("portal/officer/mine/", staff.OfficerMine.as_view(), name="officer_mine"),
    path("portal/officer/release/", staff.OfficerRelease.as_view(), name="officer_release"),
    path("portal/officer/all/", staff.OfficerAll.as_view(), name="officer_all"),

    # ---- inspector
    path("portal/inspector/", staff.InspectorHome.as_view(), name="inspector_home"),
    path("portal/inspector/queue/", staff.InspectorQueue.as_view(), name="inspector_queue"),
    path("portal/inspector/history/", staff.InspectorHistory.as_view(), name="inspector_history"),

    # ---- DRI analyst
    path("portal/analyst/", staff.AnalystHome.as_view(), name="analyst_home"),
    path("portal/analyst/queue/", staff.AnalystQueue.as_view(), name="analyst_queue"),
    path("portal/analyst/reviewed/", staff.AnalystReviewed.as_view(), name="analyst_reviewed"),
    path("portal/analyst/models/", staff.AnalystModels.as_view(), name="analyst_models"),

    # ---- administrator
    path("portal/admin/", adm.Home.as_view(), name="admin_home"),
    path("portal/admin/usage-demo/", adm.UsageDemo.as_view(), name="admin_usage_demo"),
    path("portal/admin/users/", adm.Users.as_view(), name="admin_users"),
    path("portal/admin/users/<int:pk>/", adm.UserEdit.as_view(), name="admin_user_edit"),
    path("portal/admin/organizations/", adm.Orgs.as_view(), name="admin_orgs"),
    path("portal/admin/roles/", adm.Roles.as_view(), name="admin_roles"),
    path("portal/admin/ports/", adm.Ports.as_view(), name="admin_ports"),
    path("portal/admin/ports/<int:pk>/", adm.Ports.as_view(), name="admin_port_edit"),
    path("portal/admin/tariff/", adm.HSCodes.as_view(), name="admin_hscodes"),
    path("portal/admin/tariff/<str:pk>/", adm.HSCodes.as_view(), name="admin_hscode_edit"),
    path("portal/admin/workload/", adm.Workload.as_view(), name="admin_workload"),
    path("portal/admin/analytics/", adm.Analytics.as_view(), name="admin_analytics"),
    path("portal/admin/settings/", adm.Settings.as_view(), name="admin_settings"),
    path("portal/admin/audit/", adm.Audit.as_view(), name="admin_audit"),
    path("portal/admin/health/", adm.Health.as_view(), name="admin_health"),
    path("portal/admin/models/", adm.Models.as_view(), name="admin_models"),
    path("portal/admin/reports/", adm.Reports.as_view(), name="admin_reports"),
]
