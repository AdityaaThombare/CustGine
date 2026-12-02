from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login as auth_login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.core.cache import cache
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from customs.db import set_db_actor
from portal.forms import OrganizationForm, PortalLoginForm, ProfileForm, RegistrationForm
from portal.mixins import home_for


def _client_ip(request):
    return request.META.get("REMOTE_ADDR", "")


def _key(request, username):
    return f"login-fail:{(username or '').lower()}:{_client_ip(request)}"


class PortalLoginView(LoginView):
    """Session login with a simple failed-attempt lockout (per username + IP)."""
    template_name = "portal/auth/login.html"
    authentication_form = PortalLoginForm
    redirect_authenticated_user = True

    def get_success_url(self):
        return self.get_redirect_url() or reverse(home_for(self.request.user))

    def post(self, request, *args, **kwargs):
        username = request.POST.get("username", "")
        if cache.get(_key(request, username), 0) >= settings.LOGIN_MAX_FAILURES:
            form = self.get_form()
            form.is_bound = True
            form.add_error(None, "Too many failed attempts. Please wait a few minutes and try again.")
            return self.render_to_response(self.get_context_data(form=form), status=429)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        cache.delete(_key(self.request, form.get_user().username))
        return super().form_valid(form)

    def form_invalid(self, form):
        k = _key(self.request, self.request.POST.get("username", ""))
        cache.set(k, cache.get(k, 0) + 1, settings.LOGIN_LOCKOUT_SECONDS)
        return super().form_invalid(form)


@require_http_methods(["GET", "POST"])
def register(request):
    if request.user.is_authenticated:
        return redirect(home_for(request.user))
    form = RegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        auth_login(request, user)
        messages.success(request, "Welcome! Your account has been created.")
        return redirect(home_for(user))
    return render(request, "portal/auth/register.html", {"form": form})


@login_required
def profile(request):
    user = request.user
    pform = ProfileForm(request.POST or None, instance=user, prefix="p")
    oform = OrganizationForm(request.POST or None, instance=user.organization, prefix="o") \
        if (user.is_trader and user.organization) else None
    if request.method == "POST":
        ok = pform.is_valid() and (oform is None or oform.is_valid())
        if ok:
            set_db_actor(user.username)
            pform.save()
            if oform is not None:
                org = oform.save()
                user.organization_name = org.name
                user.iec_code = org.iec_code if not type(user).objects.filter(iec_code=org.iec_code).exclude(pk=user.pk).exists() else user.iec_code
                user.save(update_fields=["organization_name", "iec_code"])
            messages.success(request, "Profile updated.")
            return redirect("portal:profile")
    return render(request, "portal/auth/profile.html", {"pform": pform, "oform": oform})


@login_required
def home(request):
    return redirect(home_for(request.user))
