from flask import (Blueprint, abort, current_app, flash, jsonify, redirect,
                   render_template, request, url_for)

import audit
from db import get_db
from models import ValidationError
from models.barangay import Barangay
from models.beneficiary import REMOVAL_REASONS, Beneficiary
from models.payout import PayoutClaim
from services.psgc import (PsgcServiceError, get_barangays, get_municipalities,
                           get_provinces)
from utils import (admin_required, staff_required, require_barangay_access,
                   scope_barangay_id)

bp = Blueprint("beneficiaries", __name__, url_prefix="/beneficiaries")

# Fields compared when a record is edited. Personal details are logged as "changed" only.
TRACKED = ("beneficiary_no", "first_name", "middle_name", "last_name", "birth_date",
           "address", "contact_number", "email", "representative_name",
           "representative_relationship", "representative_email",
           "representative_contact_number", "barangay_id", "is_indigent", "is_frail",
           "has_no_pension", "validated_on", "is_eligible", "is_active",
           "removal_reason", "removal_date")


def _get_or_404(beneficiary_id):
    beneficiary = Beneficiary.get(beneficiary_id)
    if beneficiary is None:
        abort(404)
    require_barangay_access(beneficiary.barangay_id)
    return beneficiary


def _province_exists(province_code):
    return any(province["code"] == province_code for province in get_provinces())


@bp.get("/locations/municipalities")
@admin_required
def municipalities():
    province_code = request.args.get("province", "")
    try:
        if not province_code or not _province_exists(province_code):
            return jsonify({"error": "Choose a valid province."}), 400
        return jsonify({"items": get_municipalities(province_code)})
    except PsgcServiceError as error:
        return jsonify({"error": str(error)}), 503


@bp.get("/locations/barangays")
@admin_required
def location_barangays():
    province_code = request.args.get("province", "")
    municipality_code = request.args.get("municipality", "")
    try:
        if not province_code or not _province_exists(province_code):
            return jsonify({"error": "Choose a valid province."}), 400
        municipalities_for_province = get_municipalities(province_code)
        if not any(place["code"] == municipality_code
                   for place in municipalities_for_province):
            return jsonify({"error": "Choose a valid city or municipality."}), 400
        return jsonify({"items": get_barangays(municipality_code)})
    except PsgcServiceError as error:
        return jsonify({"error": str(error)}), 503


def _resolve_location(form):
    """Validate the selected PSGC hierarchy and return its local barangay id."""
    if not any(key in form for key in
               ("psgc_province", "psgc_municipality", "psgc_barangay")):
        # Keep older clients working; new forms always submit the PSGC fields.
        return form.get("barangay_id"), None, {}

    errors = {}
    province_code = form.get("psgc_province", "")
    municipality_code = form.get("psgc_municipality", "")
    barangay_name = form.get("psgc_barangay", "")
    try:
        provinces = get_provinces()
        province = next((p for p in provinces if p["code"] == province_code), None)
        if province is None:
            errors["psgc_province"] = "Choose a province."
            return None, None, errors

        municipalities_for_province = get_municipalities(province_code)
        municipality = next((m for m in municipalities_for_province
                             if m["code"] == municipality_code), None)
        if municipality is None:
            errors["psgc_municipality"] = "Choose a city or municipality."
            return None, None, errors

        barangays = get_barangays(municipality_code)
        if barangay_name not in barangays:
            errors["psgc_barangay"] = "Choose a barangay."
            return None, None, errors
    except PsgcServiceError as error:
        return None, None, {"location": str(error)}

    barangay = Barangay.get_by_name(barangay_name)
    if barangay is None:
        return None, {"name": barangay_name, "municipality": municipality["name"],
                      "province": province["name"]}, {}

    if ((barangay.municipality and
         barangay.municipality.casefold() != municipality["name"].casefold()) or
            (barangay.province and
             barangay.province.casefold() != province["name"].casefold())):
        return None, None, {
            "psgc_barangay": "A barangay with this name is already assigned to a different location."
        }

    if not barangay.municipality or not barangay.province:
        db = get_db()
        db.execute(
            """UPDATE barangays
                  SET municipality = CASE WHEN municipality = '' THEN ? ELSE municipality END,
                      province = CASE WHEN province = '' THEN ? ELSE province END
                WHERE id = ?""",
            (municipality["name"], province["name"], barangay.id))
        db.commit()
    return barangay.id, None, {}


def _beneficiary_form_data(form):
    barangay_id, new_barangay, errors = _resolve_location(form)
    if errors:
        return {}, errors

    data = form.to_dict()
    if new_barangay:
        existing = get_db().execute("SELECT id FROM barangays ORDER BY id LIMIT 1").fetchone()
        data["barangay_id"] = existing["id"] if existing else 0
        _, errors = Beneficiary.validate(data, current_app.config["MIN_SENIOR_AGE"])
        errors.pop("barangay_id", None)
        if errors:
            return {}, errors
        try:
            data["barangay_id"] = Barangay.save(new_barangay)
        except ValidationError as error:
            return {}, {"psgc_barangay": error.errors.get("name", "Choose a barangay.")}
    elif barangay_id is not None:
        data["barangay_id"] = barangay_id
    return data, {}


@bp.route("/")
@staff_required
def index():
    scope = scope_barangay_id()
    filters = {
        "q": request.args.get("q", "").strip(),
        "barangay_id": scope or request.args.get("barangay", type=int),
        "eligibility": request.args.get("eligibility", ""),
        "status": request.args.get("status", ""),
    }
    result = Beneficiary.search(
        page=request.args.get("page", 1, type=int),
        per_page=current_app.config["PER_PAGE"], **filters)
    query_args = {k: v for k, v in request.args.items() if k != "page" and v}
    return render_template(
        "beneficiaries/list.html", result=result, filters=filters,
        query_args=query_args, barangays=Barangay.all() if scope is None else [])


@bp.route("/new", methods=["GET", "POST"])
@admin_required
def new():
    errors = {}
    form = {"beneficiary_no": Beneficiary.next_number(), "is_active": "1"}
    provinces, location_error = [], None
    try:
        provinces = get_provinces()
    except PsgcServiceError as error:
        location_error = str(error)
    if request.method == "POST":
        form = request.form
        data, errors = _beneficiary_form_data(form)
        if not errors:
            try:
                beneficiary_id = Beneficiary.create(
                    data, current_app.config["MIN_SENIOR_AGE"])
                created = Beneficiary.get(beneficiary_id)
                audit.record("registered", "beneficiary", beneficiary_id,
                             f"{created.beneficiary_no}, eligible: {'yes' if created.is_eligible else 'no'}")
                flash("Beneficiary registered.", "success")
                return redirect(url_for("beneficiaries.detail",
                                        beneficiary_id=beneficiary_id))
            except ValidationError as error:
                errors = error.errors
    return render_template("beneficiaries/form.html", form=form, errors=errors,
                           barangays=Barangay.all(), editing=False,
                           removal_reasons=REMOVAL_REASONS, provinces=provinces,
                           location_error=location_error)


@bp.route("/<int:beneficiary_id>")
@staff_required
def detail(beneficiary_id):
    beneficiary = _get_or_404(beneficiary_id)
    return render_template("beneficiaries/detail.html", b=beneficiary,
                           min_age=current_app.config["MIN_SENIOR_AGE"],
                           claims=PayoutClaim.for_beneficiary(beneficiary_id))


@bp.route("/<int:beneficiary_id>/edit", methods=["GET", "POST"])
@admin_required
def edit(beneficiary_id):
    beneficiary = _get_or_404(beneficiary_id)
    errors = {}
    form = {k: v for k, v in beneficiary._data.items()}
    for key in ("is_indigent", "is_frail", "has_no_pension", "is_active"):
        form[key] = str(form[key])
    barangay = Barangay.get(beneficiary.barangay_id)
    provinces, location_error = [], None
    try:
        provinces = get_provinces()
    except PsgcServiceError as error:
        location_error = str(error)
    if request.method == "GET" and barangay:
        province = next((p for p in provinces if p["name"] == barangay.province), None)
        if province:
            form["psgc_province"] = province["code"]
            try:
                municipality = next((m for m in get_municipalities(province["code"])
                                     if m["name"] == barangay.municipality), None)
                if municipality:
                    form["psgc_municipality"] = municipality["code"]
                    form["psgc_barangay"] = barangay.name
            except PsgcServiceError as error:
                location_error = str(error)
    if request.method == "POST":
        form = request.form
        data, errors = _beneficiary_form_data(form)
        if not errors:
            try:
                Beneficiary.update(beneficiary_id, data, current_app.config["MIN_SENIOR_AGE"])
                audit.record("updated", "beneficiary", beneficiary_id,
                             f"{beneficiary.beneficiary_no}: " + audit.changes(
                                 beneficiary, Beneficiary.get(beneficiary_id), TRACKED))
                flash("Changes saved.", "success")
                return redirect(url_for("beneficiaries.detail", beneficiary_id=beneficiary_id))
            except ValidationError as error:
                errors = error.errors
    return render_template("beneficiaries/form.html", form=form, errors=errors,
                           barangays=Barangay.all(), editing=True, b=beneficiary,
                           removal_reasons=REMOVAL_REASONS, provinces=provinces,
                           location_error=location_error)


@bp.route("/<int:beneficiary_id>/delete", methods=["GET", "POST"])
@admin_required
def delete(beneficiary_id):
    beneficiary = _get_or_404(beneficiary_id)
    errors = {}
    if request.method == "POST":
        try:
            Beneficiary.delete(beneficiary_id)
            audit.record("deleted", "beneficiary", beneficiary_id, beneficiary.beneficiary_no)
            flash("Beneficiary deleted.", "success")
            return redirect(url_for("beneficiaries.index"))
        except ValidationError as error:
            errors = error.errors
    return render_template(
        "confirm_delete.html", what="beneficiary", errors=errors,
        summary=f"{beneficiary.full_name}, {beneficiary.beneficiary_no}.",
        back=url_for("beneficiaries.detail", beneficiary_id=beneficiary_id))


@bp.post("/<int:beneficiary_id>/reactivate")
@admin_required
def reactivate(beneficiary_id):
    beneficiary = _get_or_404(beneficiary_id)
    Beneficiary.reactivate(beneficiary_id)
    audit.record("reactivated", "beneficiary", beneficiary_id,
                 f"{beneficiary.beneficiary_no} was {beneficiary.removal_reason or 'inactive'}")
    flash(f"{beneficiary.first_name} {beneficiary.last_name} is active again.", "success")
    return redirect(url_for("beneficiaries.detail", beneficiary_id=beneficiary_id))
