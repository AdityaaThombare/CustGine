from django.contrib import admin
from django.urls import path, include
from django.views.generic import RedirectView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

urlpatterns = [
    # Redirect root URL to the API
    path("", RedirectView.as_view(url='/api/', permanent=False), name="index"),
    
    path("admin/", admin.site.urls),
    path("api/token/", TokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("api/token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    
    # customs.urls internally prefixes its own routes with 'api/' and 'dashboard/'
    path("", include("customs.urls")),
]
