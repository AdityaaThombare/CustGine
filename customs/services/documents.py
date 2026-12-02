"""Private document handling: validation, versioning and the per-direction
document checklist.

Security rules enforced here:
  * extension allow-list AND magic-byte sniffing (a renamed .exe is rejected),
  * size cap from settings.MAX_UPLOAD_MB,
  * the client filename is never used for storage (see models.document_upload_path)
    and is sanitised before being kept for display,
  * files are stored outside any public path and only streamed by
    portal.views.common.download_document after an access check.
"""
import hashlib
import os
import re

from django.conf import settings
from django.core.exceptions import ValidationError

from customs.models import Document, Shipment

ALLOWED_TYPES = {
    ".pdf": ({"application/pdf"}, (b"%PDF-",)),
    ".png": ({"image/png"}, (b"\x89PNG\r\n\x1a\n",)),
    ".jpg": ({"image/jpeg"}, (b"\xff\xd8\xff",)),
    ".jpeg": ({"image/jpeg"}, (b"\xff\xd8\xff",)),
    ".xlsx": ({"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "application/octet-stream"}, (b"PK\x03\x04",)),
    ".docx": ({"application/vnd.openxmlformats-officedocument.wordprocessingml.document", "application/octet-stream"}, (b"PK\x03\x04",)),
}

DT = Document.DocType

REQUIRED_BY_DIRECTION = {
    Shipment.Direction.IMPORT: [
        (DT.COMMERCIAL_INVOICE, "Needed to verify the declared value."),
        (DT.PACKING_LIST, "Needed to match quantities and packages."),
        (DT.BILL_OF_LADING, "Transport document (bill of lading / airway bill)."),
    ],
    Shipment.Direction.EXPORT: [
        (DT.COMMERCIAL_INVOICE, "Needed to verify the declared value."),
        (DT.PACKING_LIST, "Needed to match quantities and packages."),
        (DT.SHIPPING_BILL, "Export declaration document."),
    ],
}
RECOMMENDED_BY_DIRECTION = {
    Shipment.Direction.IMPORT: [(DT.CERTIFICATE_OF_ORIGIN, "Supports origin claims and any preferential duty.")],
    Shipment.Direction.EXPORT: [(DT.EXPORT_CERTIFICATE, "Quality / phytosanitary certificate where the goods require one.")],
}
TRADER_UPLOADABLE = {t for t in DT.values} - {DT.INSPECTION_EVIDENCE, DT.RECEIPT}
LABELS = dict(DT.choices)


def sanitize_filename(name: str) -> str:
    base = os.path.basename(name or "").replace("\x00", "")
    stem, ext = os.path.splitext(base)
    stem = re.sub(r"[^\w\- .]", "_", stem).strip(" ._")[:100] or "document"
    return f"{stem}{ext.lower()[:8]}"


def validate_upload(uploaded_file):
    """Raises ValidationError with a user-readable message. Returns (ext, head bytes)."""
    if uploaded_file is None:
        raise ValidationError("Choose a file to upload.")
    max_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024
    if uploaded_file.size <= 0:
        raise ValidationError("The file is empty.")
    if uploaded_file.size > max_bytes:
        raise ValidationError(f"File is too large (limit {settings.MAX_UPLOAD_MB} MB).")
    ext = os.path.splitext(uploaded_file.name or "")[1].lower()
    if ext not in ALLOWED_TYPES:
        raise ValidationError("Unsupported file type. Allowed: " + ", ".join(sorted(ALLOWED_TYPES)))
    content_types, magics = ALLOWED_TYPES[ext]
    declared = (getattr(uploaded_file, "content_type", "") or "").split(";")[0].strip().lower()
    if declared and declared not in content_types and declared != "application/octet-stream":
        raise ValidationError("The file's content type does not match its extension.")
    head = uploaded_file.read(16)
    uploaded_file.seek(0)
    if not any(head.startswith(m) for m in magics):
        raise ValidationError("The file contents do not match its extension.")
    return ext, head


def _sha256(uploaded_file) -> str:
    h = hashlib.sha256()
    for chunk in uploaded_file.chunks():
        h.update(chunk)
    uploaded_file.seek(0)
    return h.hexdigest()


def create_document(shipment, uploader, doc_type, uploaded_file, *, inspection=None, is_internal=False):
    """Validated creation + version bump. Authorisation is the caller's job
    (see customs.services.workflow.upload_document)."""
    validate_upload(uploaded_file)
    if doc_type not in DT.values:
        raise ValidationError("Unknown document type.")
    previous = None
    if inspection is None:
        previous = (Document.objects.filter(shipment=shipment, doc_type=doc_type, inspection__isnull=True, is_current=True)
                    .order_by("-version").first())
    doc = Document(
        shipment=shipment, inspection=inspection, doc_type=doc_type, uploaded_by=uploader,
        original_filename=sanitize_filename(uploaded_file.name),
        content_type=(getattr(uploaded_file, "content_type", "") or "")[:100],
        size_bytes=uploaded_file.size, sha256=_sha256(uploaded_file),
        is_internal=is_internal, version=(previous.version + 1) if previous else 1,
    )
    doc.file.save(uploaded_file.name, uploaded_file, save=False)
    doc.save()
    if previous is not None:
        Document.objects.filter(pk=previous.pk).update(is_current=False)
    return doc


def checklist(shipment):
    """Per-document status for the shipment's direction, including conditional
    requirements (restricted goods need a permit)."""
    current = {d.doc_type: d for d in
               Document.objects.filter(shipment=shipment, is_current=True, inspection__isnull=True)}
    restricted = shipment.declarations.filter(hs_code__is_restricted=True).exists()
    items = []

    def add(doc_type, reason, required):
        d = current.get(doc_type)
        items.append({
            "doc_type": doc_type, "label": LABELS[doc_type], "reason": reason, "required": required,
            "document": d,
            "uploaded": d is not None,
            "satisfied": d is not None and d.review_status != Document.ReviewStatus.REJECTED,
            "accepted": d is not None and d.review_status == Document.ReviewStatus.ACCEPTED,
        })

    for t, reason in REQUIRED_BY_DIRECTION[shipment.direction]:
        add(t, reason, True)
    if restricted:
        add(DT.PERMIT_LICENSE, "Goods under this HS code are restricted and need agency permission.", True)
    for t, reason in RECOMMENDED_BY_DIRECTION[shipment.direction]:
        add(t, reason, False)
    return items


def missing_required(shipment):
    return [i for i in checklist(shipment) if i["required"] and not i["satisfied"]]
