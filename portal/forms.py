from decimal import Decimal

from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.core.exceptions import ValidationError
from django.forms import formset_factory

from customs.models import Document, HSCode, Inspection, Organization, Port, RiskReview, User
from customs.services.countries import allowed_countries
from customs.validators import validate_gstin, validate_iec



class PortalLoginForm(AuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if user.is_trader and user.organization is not None and not user.organization.is_active:
            raise ValidationError("Your organization has been suspended. Contact the customs administrator.",
                                  code="org_suspended")


class RegistrationForm(UserCreationForm):
    """Public sign-up. ONLY importer/exporter accounts can be created here:
    the role is chosen from a two-value list and re-checked on the server;
    staff roles are created by administrators."""
    ACCOUNT_TYPES = [(User.Role.IMPORTER, "Importer (bringing goods into India)"),
                     (User.Role.EXPORTER, "Exporter (sending goods out of India)")]
    account_type = forms.ChoiceField(choices=ACCOUNT_TYPES)
    organization_name = forms.CharField(max_length=255)
    iec_code = forms.CharField(label="Import Export Code (IEC)", max_length=10, validators=[validate_iec],
                               help_text="10 letters/digits. Format check only - not verified with DGFT.")
    gstin = forms.CharField(label="GSTIN (optional)", max_length=15, required=False, validators=[validate_gstin])
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)
    email = forms.EmailField()
    phone_number = forms.CharField(max_length=15, required=False)

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "first_name", "last_name", "email")

    def clean_account_type(self):
        v = self.cleaned_data["account_type"]
        if v not in (User.Role.IMPORTER, User.Role.EXPORTER):
            raise ValidationError("Invalid account type.")
        return v

    def clean_iec_code(self):
        v = self.cleaned_data["iec_code"].strip().upper()
        if Organization.objects.filter(iec_code=v).exists() or User.objects.filter(iec_code=v).exists():
            raise ValidationError("This IEC is already registered. Ask your organization's administrator to invite you.")
        return v

    def save(self, commit=True):
        from django.db import transaction
        with transaction.atomic():
            d = self.cleaned_data
            org = Organization.objects.create(name=d["organization_name"], iec_code=d["iec_code"], gstin=d.get("gstin", "").upper())
            user = super().save(commit=False)
            user.role = d["account_type"]          # never taken from raw request data
            user.is_staff = user.is_superuser = False
            user.organization = org
            user.organization_name = org.name
            user.iec_code = org.iec_code
            user.phone_number = d.get("phone_number", "")
            user.save()
        return user


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ("first_name", "last_name", "email", "phone_number")


class OrganizationForm(forms.ModelForm):
    iec_code = forms.CharField(max_length=10, required=False, validators=[validate_iec], label="IEC")
    gstin = forms.CharField(max_length=15, required=False, validators=[validate_gstin], label="GSTIN")

    class Meta:
        model = Organization
        fields = ("name", "iec_code", "gstin", "address")

    def clean_iec_code(self):
        v = (self.cleaned_data.get("iec_code") or "").strip().upper() or None
        if v and Organization.objects.filter(iec_code=v).exclude(pk=self.instance.pk).exists():
            raise ValidationError("This IEC is already registered to another organization.")
        return v


# ---- shipment filing --------------------------------------------------------
class ShipmentHeaderForm(forms.Form):
    carrier_name = forms.CharField(max_length=255, label="Carrier / shipping line")
    port_of_entry = forms.ChoiceField(label="Port")
    origin_country = forms.ChoiceField(label="Country")

    def __init__(self, *args, direction="IMPORT", **kw):
        super().__init__(*args, **kw)
        ports = list(Port.objects.filter(is_active=True).values_list("name", flat=True))
        self.fields["port_of_entry"].choices = [("", "Select a port")] + [(p, p) for p in ports]
        self.fields["origin_country"].choices = [("", "Select a country")] + [(c, c) for c in allowed_countries()]
        if direction == "EXPORT":
            self.fields["port_of_entry"].label = "Port of exit"
            self.fields["origin_country"].label = "Destination country"
        else:
            self.fields["port_of_entry"].label = "Port of entry"
            self.fields["origin_country"].label = "Country of origin"


class LineForm(forms.Form):
    product_description = forms.CharField(max_length=500, label="Product description")
    hs_code = forms.CharField(max_length=10, label="HS code")
    declared_value_inr = forms.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0"), label="Declared value (INR)")
    quantity = forms.DecimalField(max_digits=12, decimal_places=3, min_value=Decimal("0.001"), label="Quantity")
    unit = forms.CharField(max_length=20, initial="units")

    def clean_hs_code(self):
        code = self.cleaned_data["hs_code"].strip()
        if not HSCode.objects.filter(pk=code).exists():
            raise ValidationError("Not found in the tariff reference. Use the suggestions or search the tariff.")
        return code


LineFormSet = formset_factory(LineForm, extra=0, min_num=1, validate_min=True, max_num=20)


# ---- documents, comments, workflow actions ---------------------------------
class DocumentUploadForm(forms.Form):
    doc_type = forms.ChoiceField(label="Document type")
    file = forms.FileField()

    def __init__(self, *a, allowed=None, **kw):
        super().__init__(*a, **kw)
        types = [(v, l) for v, l in Document.DocType.choices if allowed is None or v in allowed]
        self.fields["doc_type"].choices = types


class MessageForm(forms.Form):
    message = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}), max_length=2000)


class CommentForm(forms.Form):
    body = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}), max_length=2000, label="Add a comment")
    internal = forms.BooleanField(required=False, label="Staff-only note")


class ReasonForm(forms.Form):
    reason = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}), max_length=1000)


class RouteForm(forms.Form):
    order_inspection = forms.BooleanField(required=False, label="Order an inspection")
    inspection_type = forms.ChoiceField(choices=Inspection.InspectionType.choices, required=False)
    reason = forms.CharField(max_length=500, required=False, label="Reason / instructions")


class DocReviewForm(forms.Form):
    status = forms.ChoiceField(choices=[("ACCEPTED", "Accept"), ("REJECTED", "Reject")])
    comment = forms.CharField(max_length=500, required=False)


class InspectionRecordForm(forms.Form):
    result = forms.ChoiceField(choices=[("PASS", "Pass"), ("FAIL", "Fail")])
    notes = forms.CharField(widget=forms.Textarea(attrs={"rows": 4}), required=False, label="Findings / notes")
    docs_match = forms.BooleanField(required=False, label="Documents match the goods")
    qty_match = forms.BooleanField(required=False, label="Quantity matches the declaration")
    seals_intact = forms.BooleanField(required=False, label="Seals / packaging intact")
    description_match = forms.BooleanField(required=False, label="Goods match the declared description")


class InspectionAssignForm(forms.Form):
    inspector = forms.ModelChoiceField(queryset=User.objects.filter(role=User.Role.INSPECTOR, is_active=True))
    scheduled_for = forms.DateTimeField(required=False, widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
                                        input_formats=["%Y-%m-%dT%H:%M"])


class OfficerAssignForm(forms.Form):
    officer = forms.ModelChoiceField(queryset=User.objects.filter(role=User.Role.CUSTOMS_OFFICER, is_active=True))


class RiskReviewForm(forms.Form):
    decision = forms.ChoiceField(choices=RiskReview.Decision.choices)
    notes = forms.CharField(widget=forms.Textarea(attrs={"rows": 4}), max_length=2000, label="Reasoning (required)")


# ---- administration --------------------------------------------------------
class AdminUserCreateForm(UserCreationForm):
    role = forms.ChoiceField(choices=User.Role.choices)
    organization = forms.ModelChoiceField(queryset=Organization.objects.all(), required=False)

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "first_name", "last_name", "email")

    def save(self, commit=True):
        u = super().save(commit=False)
        u.role = self.cleaned_data["role"]
        u.organization = self.cleaned_data.get("organization")
        u.organization_name = u.organization.name if u.organization else ""
        if u.role in User.TRADER_ROLES and not u.organization:
            raise ValidationError("Traders need an organization.")
        u.save()
        return u

    def clean(self):
        d = super().clean()
        if d.get("role") in User.TRADER_ROLES and not d.get("organization"):
            self.add_error("organization", "Importer/exporter accounts need an organization.")
        return d


class AdminUserEditForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ("first_name", "last_name", "email", "role", "organization", "is_active")


class PortForm(forms.ModelForm):
    class Meta:
        model = Port
        fields = ("name", "code", "port_type", "is_active")


class HSCodeForm(forms.ModelForm):
    class Meta:
        model = HSCode
        fields = ("hs_code", "description", "chapter", "duty_rate_percent", "igst_rate_percent", "is_restricted")

    def clean_hs_code(self):
        v = self.cleaned_data["hs_code"].strip()
        if not v.isdigit() or len(v) not in (6, 8, 10):
            raise ValidationError("HS code must be 6, 8 or 10 digits.")
        return v

    def clean(self):
        d = super().clean()
        for f in ("duty_rate_percent", "igst_rate_percent"):
            if d.get(f) is not None and not (0 <= d[f] <= 300):
                self.add_error(f, "Rate must be between 0 and 300 percent.")
        if d.get("hs_code") and d.get("chapter") and d["hs_code"][:2] != d["chapter"].zfill(2)[:2]:
            self.add_error("chapter", "Chapter must match the first two digits of the HS code.")
        return d
