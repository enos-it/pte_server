from configparser import ConfigParser, Error as ConfigParserError
import math
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tempfile import TemporaryFile
from uuid import UUID

from flask import Flask, jsonify, render_template, request, send_file
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from model import ChipDelivery, ChipSupplier, ChipWeighing, Group, Inspection, InspectionItem, InspectionPoint, Measures, Meter, MeterName, Site, SubGroup, Unit, get_session
from users import users


app = Flask(__name__, static_folder="static", static_url_path="/static")

class DatabaseConfigurationError(RuntimeError):
    pass


def load_database_config(path=None):
    if path is None:
        path = Path(__file__).with_name("param.ini")
    config = ConfigParser(interpolation=None)
    try:
        with open(path, encoding="utf-8") as file:
            config.read_file(file)
    except (OSError, UnicodeError, ConfigParserError):
        raise DatabaseConfigurationError("Unable to read or parse param.ini") from None
    if not config.has_section("database"):
        raise DatabaseConfigurationError("param.ini must contain a [database] section")
    fields = ("db_host", "db_user", "db_password", "db_name")
    values = tuple(config.get("database", field, fallback="").strip() for field in fields)
    for field, value in zip(fields, values):
        if not value:
            raise DatabaseConfigurationError(f"param.ini must contain a non-empty {field}")
    return values


app.config.update(
    LOAD_DATABASE_CONFIG=load_database_config,
    SECRET_KEY=os.environ.get("PTE_SESSION_SECRET"),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Strict",
    SESSION_COOKIE_SECURE=os.environ.get("PTE_SESSION_COOKIE_SECURE") == "1",
)
app.register_blueprint(users)


@app.errorhandler(DatabaseConfigurationError)
def handle_database_configuration_error(error):
    app.logger.error("%s", error)
    return jsonify(error="Database is not configured; check param.ini"), 503

REFERENCE_FIELDS = {
    "siteId": Site,
    "groupId": Group,
    "subGroupId": SubGroup,
    "unitId": Unit,
    "meterNameId": MeterName,
}


@app.get("/")
def measurements_page():
    return render_template("measurements.html")


@app.get("/api/measure-filters")
def measure_filters():
    session = None
    try:
        session = get_session(*load_database_config())
        return jsonify({
            key: [{"id": row.id, "name": row.name} for row in session.query(model).order_by(model.name).all()]
            for key, model in (("sites", Site), ("groups", Group), ("subGroups", SubGroup))
        })
    except SQLAlchemyError:
        app.logger.exception("Failed to retrieve measure filters")
        return jsonify(error="Unable to retrieve measure filters"), 500
    finally:
        if session is not None:
            session.close()


REFERENCE_DATA = (
    ("sites", Site),
    ("groups", Group),
    ("subGroups", SubGroup),
    ("units", Unit),
    ("meterNames", MeterName),
    ("chipSuppliers", ChipSupplier),
)


@app.get("/api/reference-data")
def reference_data():
    session = None
    try:
        session = get_session(*load_database_config())
        data = {
            key: [{"id": row.id, "name": row.name} for row in session.query(model).order_by(model.id).all()]
            for key, model in REFERENCE_DATA
        }
        data["meters"] = [
            {
                "id": row.id,
                "code": row.code,
                "reportCode": row.reportCode,
                "siteId": row.siteId,
                "groupId": row.groupId,
                "subGroupId": row.subGroupId,
                "unitId": row.unitId,
                "meterNameId": row.meterNameId,
                "name": row.name,
                "decimals": row.decimals,
                "cumulative": row.cumulative,
            }
            for row in session.query(Meter).order_by(Meter.id).all()
        ]
        data["inspectionPoints"] = [
            {
                "id": row.id,
                "area": row.area,
                "component": row.component,
                "text": row.text,
                "sortOrder": row.sortOrder,
                "active": row.active,
            }
            for row in session.query(InspectionPoint).order_by(InspectionPoint.id).all()
        ]
        return jsonify(data)
    except SQLAlchemyError:
        app.logger.exception("Failed to retrieve reference data")
        return jsonify(error="Unable to retrieve reference data"), 500
    finally:
        if session is not None:
            session.close()


def measure_filter_args():
    filters = {}
    for field in ("siteId", "groupId", "subGroupId"):
        value = request.args.get(field, "")
        if value:
            if not value.isascii() or not value.isdigit() or len(value) > 10 or not 1 <= int(value) <= 2**31 - 1:
                raise ValueError(f"{field} must be a positive 32-bit integer")
            filters[field] = int(value)
    return filters, request.args.get("meterName", "").strip(), request.args.get("enteredBy", "").strip()


def filtered_measures_query(session, filter_args):
    filters, meter_name, entered_by = filter_args
    query = (
        session.query(Measures, Site.name, Group.name, SubGroup.name, Unit.name, MeterName.name)
        .join(Site, Measures.siteId == Site.id)
        .join(Group, Measures.groupId == Group.id)
        .join(SubGroup, Measures.subGroupId == SubGroup.id)
        .join(Unit, Measures.unitId == Unit.id)
        .join(MeterName, Measures.meterNameId == MeterName.id)
    )
    for field, value in filters.items():
        query = query.filter(getattr(Measures, field) == value)
    if meter_name:
        query = query.filter(func.lower(MeterName.name).contains(meter_name.lower(), autoescape=True))
    if entered_by:
        query = query.filter(func.lower(Measures.enteredBy).contains(entered_by.lower(), autoescape=True))
    return query.order_by(Measures.timestampMs.desc(), Measures.id.desc())


@app.get("/api/measures")
def list_measures():
    page_arg = request.args.get("page", "1")
    if not page_arg.isascii() or not page_arg.isdigit() or len(page_arg) > 7:
        return jsonify(error="Page must be an integer between 1 and 1000000"), 400
    page = int(page_arg)
    if not 1 <= page <= 1000000:
        return jsonify(error="Page must be an integer between 1 and 1000000"), 400
    try:
        filter_args = measure_filter_args()
    except ValueError as error:
        return jsonify(error=str(error)), 400

    page_size = 50
    session = None
    try:
        session = get_session(*load_database_config())
        rows = (
            filtered_measures_query(session, filter_args)
            .offset((page - 1) * page_size)
            .limit(page_size + 1)
            .all()
        )
        return jsonify(
            measures=[
                {
                    "id": measure.OID,
                    "site": site,
                    "group": group,
                    "subGroup": subgroup,
                    "unit": unit,
                    "meterName": meter_name,
                    "value": float(measure.value),
                    "timestampMs": measure.timestampMs,
                    "enteredBy": measure.enteredBy,
                }
                for measure, site, group, subgroup, unit, meter_name in rows[:page_size]
            ],
            page=page,
            hasNext=len(rows) > page_size and page < 1000000,
        )
    except SQLAlchemyError:
        app.logger.exception("Failed to retrieve measures")
        return jsonify(error="Unable to retrieve measures"), 500
    finally:
        if session is not None:
            session.close()


@app.get("/api/export/measures")
def export_measures():
    try:
        filter_args = measure_filter_args()
    except ValueError as error:
        return jsonify(error=str(error)), 400

    session = None
    output = None
    try:
        session = get_session(*load_database_config())
        output = TemporaryFile()
        workbook = Workbook(write_only=True)
        headers = ["Čas meritve (UTC)", "Lokacija", "Skupina", "Podskupina",
                   "Merilno mesto", "Vrednost", "Enota", "Vnesel", "OID"]
        sheet = workbook.create_sheet("Meritve")
        sheet.append(headers)
        row_count = 1
        sheet_number = 1
        for measure, site, group, subgroup, unit, meter_name in filtered_measures_query(session, filter_args).yield_per(500):
            if row_count == 1048576:
                sheet_number += 1
                sheet = workbook.create_sheet(f"Meritve {sheet_number}")
                sheet.append(headers)
                row_count = 1
            try:
                timestamp = (datetime(1970, 1, 1, tzinfo=timezone.utc) +
                             timedelta(milliseconds=measure.timestampMs)).isoformat(timespec="milliseconds")
            except OverflowError:
                timestamp = f"{measure.timestampMs} ms"
            values = [timestamp, site, group, subgroup, meter_name, float(measure.value),
                      unit, measure.enteredBy, measure.OID]
            cells = []
            for value in values:
                cell = WriteOnlyCell(sheet, value=value)
                if isinstance(value, str):
                    cell.data_type = "s"
                cells.append(cell)
            sheet.append(cells)
            row_count += 1
        workbook.save(output)
        output.seek(0)
        response = send_file(
            output,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            as_attachment=True,
            download_name="meritve.xlsx",
        )
        output = None
        return response
    except SQLAlchemyError:
        app.logger.exception("Failed to export measures")
        return jsonify(error="Unable to export measures"), 500
    finally:
        if output is not None:
            output.close()
        if session is not None:
            session.close()


@app.post("/api/measures")
def create_measure():
    payload = request.get_json(silent=True)
    if not isinstance(payload, list) or not payload:
        return jsonify(error="Request body must be a non-empty JSON array"), 400

    measures = []
    for index, item in enumerate(payload):
        if not isinstance(item, dict):
            return jsonify(error=f"Item {index} must be a JSON object"), 400

        reference_ids = {field: item.get(field) for field in REFERENCE_FIELDS}
        if type(reference_ids["subGroupId"]) is int and reference_ids["subGroupId"] == 0:
            reference_ids["subGroupId"] = 17
        oid = item.get("id")
        value = item.get("value")
        timestamp_ms = item.get("timestampMs")
        entered_by = item.get("enteredBy")

        if not isinstance(oid, str) or not oid.strip():
            return jsonify(error=f"Item {index}: 'OID' must be a non-empty string"), 400
        for field, reference_id in reference_ids.items():
            if isinstance(reference_id, bool) or not isinstance(reference_id, int) or not 1 <= reference_id <= 2**31 - 1:
                return jsonify(error=f"Item {index}: '{field}' must be a positive 32-bit integer"), 400
        try:
            valid_value = (
                not isinstance(value, bool)
                and isinstance(value, (int, float))
                and math.isfinite(value)
            )
        except OverflowError:
            valid_value = False
        if not valid_value:
            return jsonify(error=f"Item {index}: 'value' must be a finite number"), 400
        if (
            isinstance(timestamp_ms, bool)
            or not isinstance(timestamp_ms, int)
            or not -(2**63) <= timestamp_ms < 2**63
        ):
            return jsonify(error=f"Item {index}: 'timestampMs' must be a signed 64-bit integer"), 400
        if not isinstance(entered_by, str) or not entered_by.strip():
            return jsonify(error=f"Item {index}: 'enteredBy' must be a non-empty string"), 400

        measures.append(
            Measures(
                OID=oid.strip(),
                **reference_ids,
                value=value,
                timestampMs=timestamp_ms,
                enteredBy=entered_by.strip(),
            )
        )

    session = None
    try:
        session = get_session(*load_database_config())
        for field, model in REFERENCE_FIELDS.items():
            ids = {getattr(measure, field) for measure in measures}
            existing_ids = {row[0] for row in session.query(model.id).filter(model.id.in_(ids)).all()}
            if ids - existing_ids:
                return jsonify(error=f"Unknown {field}: {sorted(ids - existing_ids)}"), 400
        session.add_all(measures)
        session.commit()
        return jsonify(ids=[measure.id for measure in measures], count=len(measures)), 201
    except IntegrityError:
        if session is not None:
            session.rollback()
        app.logger.info("Rejected measure due to a database integrity constraint")
        return jsonify(error="Measure conflicts with existing data or reference values"), 409
    except SQLAlchemyError:
        if session is not None:
            session.rollback()
        app.logger.exception("Failed to insert measure")
        return jsonify(error="Unable to save measure"), 500
    finally:
        if session is not None:
            session.close()


DELIVERY_DECIMALS = {
    "netKg": (10, 1),
    **{f"{name}{n}G": (8, 1) for name in ("wet", "dry", "tare") for n in (1, 2, 3)},
    **{f"moisture{n}": (5, 2) for n in (1, 2, 3)},
    "moistureAvg": (5, 2),
}
DELIVERY_STRINGS = {"number": 20, "plate": 12, "createdBy": 50, "sampledBy": 50,
                    "driedBy": 50, "updatedBy": 50, "sentBy": 50}
DELIVERY_OPTIONAL_STRINGS = {"deletedBy": 50}
DELIVERY_BIGINTS = ("dryingStartedMs", "driedMs", "updatedMs")
DELIVERY_OPTIONAL_BIGINTS = ("deletedMs",)


def valid_bigint(value):
    return not isinstance(value, bool) and isinstance(value, int) and -(2**63) <= value < 2**63


DELIVERY_ARRAYS = {"wetG": "wet{}G", "dryG": "dry{}G", "tareG": "tare{}G", "moisture": "moisture{}"}


def to_decimal(value, precision, scale):
    try:
        valid = not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
        number = Decimal(str(value)).quantize(Decimal(1).scaleb(-scale)) if valid else None
    except (InvalidOperation, OverflowError):
        return None
    if number is None or abs(number) >= Decimal(10) ** (precision - scale):
        return None
    return number


def parse_weighings(weighings):
    if not isinstance(weighings, list):
        return None, "'weighings' must be a JSON array"
    result, seen = [], set()
    for index, weighing in enumerate(weighings):
        prefix = f"weighings[{index}]"
        if not isinstance(weighing, dict):
            return None, f"{prefix} must be a JSON object"
        weighing_id = weighing.get("weighingId")
        if isinstance(weighing_id, int) and not isinstance(weighing_id, bool):
            weighing_id = str(weighing_id)
        if not isinstance(weighing_id, str) or not weighing_id.strip() or len(weighing_id.strip()) > 50:
            return None, f"{prefix}: 'weighingId' must be a non-empty string of at most 50 characters"
        weighing_id = weighing_id.strip()
        if weighing_id in seen:
            return None, f"{prefix}: duplicate 'weighingId' {weighing_id}"
        seen.add(weighing_id)
        if not valid_bigint(weighing.get("arrivedMs")):
            return None, f"{prefix}: 'arrivedMs' must be a signed 64-bit integer"
        row = {"weighingId": weighing_id, "arrivedMs": weighing["arrivedMs"]}
        for field in ("grossKg", "tareKg", "netKg"):
            number = to_decimal(weighing.get(field), 10, 1)
            if number is None:
                return None, f"{prefix}: '{field}' must be a finite number with at most 9 integer digits"
            row[field] = number
        result.append(row)
    return result, None


def parse_delivery(item):
    """Validate one delivery payload item; return (fields, weighings, None) or (None, None, error)."""
    if not isinstance(item, dict):
        return None, None, "must be a JSON object"
    item = dict(item)
    for array_field, pattern in DELIVERY_ARRAYS.items():
        if array_field in item:
            values = item[array_field]
            if not isinstance(values, list) or len(values) != 3:
                return None, None, f"'{array_field}' must be an array of 3 numbers"
            for n, value in enumerate(values, 1):
                item[pattern.format(n)] = value
    weighings, error = parse_weighings(item.get("weighings"))
    if error:
        return None, None, error
    oid = item.get("OID", item.get("id"))
    if not isinstance(oid, str) or not oid.strip() or len(oid.strip()) > 36:
        return None, None, "'OID' must be a non-empty string of at most 36 characters"
    fields = {"OID": oid.strip()}

    supplier_id = item.get("supplierId")
    if isinstance(supplier_id, bool) or not isinstance(supplier_id, int) or not 1 <= supplier_id <= 2**31 - 1:
        return None, None, "'supplierId' must be a positive 32-bit integer"
    fields["supplierId"] = supplier_id

    sample_set = item.get("sampleSet")
    if isinstance(sample_set, bool) or not isinstance(sample_set, int) or not 1 <= sample_set <= 4:
        return None, None, "'sampleSet' must be an integer between 1 and 4"
    fields["sampleSet"] = sample_set

    status = item.get("status")
    if status not in ("FINISHED", "DELETED"):
        return None, None, "'status' must be 'FINISHED' or 'DELETED'"
    fields["status"] = status

    for field, max_length in DELIVERY_STRINGS.items():
        value = item.get(field)
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > max_length:
            return None, None, f"'{field}' must be a non-empty string of at most {max_length} characters"
        fields[field] = value.strip()
    for field, max_length in DELIVERY_OPTIONAL_STRINGS.items():
        value = item.get(field)
        if value is None:
            fields[field] = None
        elif not isinstance(value, str) or len(value.strip()) > max_length:
            return None, None, f"'{field}' must be a string of at most {max_length} characters or null"
        else:
            fields[field] = value.strip() or None

    for field, (precision, scale) in DELIVERY_DECIMALS.items():
        number = to_decimal(item.get(field), precision, scale)
        if number is None:
            return None, None, f"'{field}' must be a finite number with at most {precision - scale} integer digits"
        fields[field] = number

    for field in DELIVERY_BIGINTS:
        if not valid_bigint(item.get(field)):
            return None, None, f"'{field}' must be a signed 64-bit integer"
        fields[field] = item[field]
    for field in DELIVERY_OPTIONAL_BIGINTS:
        value = item.get(field)
        if value is not None and not valid_bigint(value):
            return None, None, f"'{field}' must be a signed 64-bit integer or null"
        fields[field] = value
    return fields, weighings, None


@app.post("/api/chip/deliveries")
def upsert_chip_deliveries():
    payload = request.get_json(silent=True)
    if not isinstance(payload, list) or not payload:
        return jsonify(error="Request body must be a non-empty JSON array"), 400

    deliveries = {}
    for index, item in enumerate(payload):
        fields, weighings, error = parse_delivery(item)
        if error:
            return jsonify(error=f"Item {index}: {error}"), 400
        deliveries[fields["OID"]] = (fields, weighings)

    session = None
    try:
        session = get_session(*load_database_config())
        supplier_ids = {fields["supplierId"] for fields, _ in deliveries.values()}
        existing_suppliers = {row[0] for row in session.query(ChipSupplier.id).filter(ChipSupplier.id.in_(supplier_ids)).all()}
        if supplier_ids - existing_suppliers:
            return jsonify(error=f"Unknown supplierId: {sorted(supplier_ids - existing_suppliers)}"), 400

        existing = {
            row.OID: row
            for row in session.query(ChipDelivery).filter(ChipDelivery.OID.in_(list(deliveries))).all()
        }
        created = updated = 0
        for oid, (fields, weighings) in deliveries.items():
            row = existing.get(oid)
            if row is None:
                row = ChipDelivery(**fields)
                session.add(row)
                session.flush()
                created += 1
            else:
                for field, value in fields.items():
                    setattr(row, field, value)
                session.query(ChipWeighing).filter(ChipWeighing.deliveryId == row.id).delete()
                updated += 1
            session.add_all(ChipWeighing(deliveryId=row.id, **weighing) for weighing in weighings)
        session.commit()
        return jsonify(count=len(deliveries), created=created, updated=updated), 200
    except IntegrityError:
        if session is not None:
            session.rollback()
        app.logger.info("Rejected delivery due to a database integrity constraint")
        return jsonify(error="Delivery conflicts with existing data or reference values"), 409
    except SQLAlchemyError:
        if session is not None:
            session.rollback()
        app.logger.exception("Failed to save deliveries")
        return jsonify(error="Unable to save deliveries"), 500
    finally:
        if session is not None:
            session.close()


def parse_inspection(item):
    if not isinstance(item, dict):
        return None, None, "must be a JSON object"
    oid = item.get("id", item.get("OID"))
    if not isinstance(oid, str):
        return None, None, "'id' must be a UUID"
    try:
        normalized_oid = str(UUID(oid))
    except ValueError:
        return None, None, "'id' must be a UUID"
    if normalized_oid != oid.lower():
        return None, None, "'id' must be a UUID in canonical format"
    if "id" in item and "OID" in item and item["OID"] != item["id"]:
        return None, None, "'id' and 'OID' must match"
    fields = {"OID": normalized_oid}

    for field in ("performedBy", "sentBy"):
        value = item.get(field)
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 50:
            return None, None, f"'{field}' must be a non-empty string of at most 50 characters"
        fields[field] = value.strip()
    for field in ("updatedBy", "deletedBy"):
        value = item.get(field)
        if value is not None and (not isinstance(value, str) or len(value.strip()) > 50):
            return None, None, f"'{field}' must be a string of at most 50 characters or null"
        fields[field] = value.strip() or None if value is not None else None
    for field in ("startedMs", "finishedMs", "updatedMs"):
        if not valid_bigint(item.get(field)):
            return None, None, f"'{field}' must be a signed 64-bit integer"
        fields[field] = item[field]
    deleted_ms = item.get("deletedMs")
    if deleted_ms is not None and not valid_bigint(deleted_ms):
        return None, None, "'deletedMs' must be a signed 64-bit integer or null"
    fields["deletedMs"] = deleted_ms
    if item.get("status") not in ("FINISHED", "DELETED"):
        return None, None, "'status' must be 'FINISHED' or 'DELETED'"
    fields["status"] = item["status"]

    items = item.get("items")
    if not isinstance(items, list) or len(items) != 27:
        return None, None, "'items' must contain exactly 27 answers"
    answers, seen = [], set()
    for index, answer in enumerate(items):
        prefix = f"items[{index}]"
        if not isinstance(answer, dict):
            return None, None, f"{prefix} must be a JSON object"
        point_id = answer.get("pointId")
        if not isinstance(point_id, str) or not point_id.strip() or len(point_id.strip()) > 30:
            return None, None, f"{prefix}: 'pointId' must be a non-empty string of at most 30 characters"
        point_id = point_id.strip()
        if point_id in seen:
            return None, None, f"{prefix}: duplicate 'pointId' {point_id}"
        seen.add(point_id)
        point_text = answer.get("pointText")
        if not isinstance(point_text, str) or not point_text.strip() or len(point_text) > 250:
            return None, None, f"{prefix}: 'pointText' must be a non-empty string of at most 250 characters"
        ok = answer.get("ok")
        if type(ok) is not bool:
            return None, None, f"{prefix}: 'ok' must be a boolean"
        comment = answer.get("comment")
        if comment is not None and (not isinstance(comment, str) or len(comment) > 500):
            return None, None, f"{prefix}: 'comment' must be a string of at most 500 characters or null"
        if ok and comment == "":
            comment = None
        if ok and comment is not None:
            return None, None, f"{prefix}: 'comment' must be null when 'ok' is true"
        answered_ms = answer.get("answeredMs")
        if not valid_bigint(answered_ms):
            return None, None, f"{prefix}: 'answeredMs' must be a signed 64-bit integer"
        answers.append({"pointId": point_id, "pointText": point_text, "ok": ok,
                        "comment": comment, "answeredMs": answered_ms})

    for field, count in (("okCount", sum(answer["ok"] for answer in answers)),
                         ("failCount", sum(not answer["ok"] for answer in answers))):
        if type(item.get(field)) is not int or item[field] != count:
            return None, None, f"'{field}' must match the number of answers"
        fields[field] = count
    return fields, answers, None


@app.post("/api/inspections")
def upsert_inspections():
    payload = request.get_json(silent=True)
    if not isinstance(payload, list) or not payload:
        return jsonify(error="Request body must be a non-empty JSON array"), 400

    inspections = {}
    for index, item in enumerate(payload):
        fields, answers, error = parse_inspection(item)
        if error:
            return jsonify(error=f"Item {index}: {error}"), 400
        if fields["OID"] in inspections:
            return jsonify(error=f"Item {index}: duplicate inspection id {fields['OID']}"), 400
        inspections[fields["OID"]] = (fields, answers)

    session = None
    try:
        session = get_session(*load_database_config())
        point_ids = {answer["pointId"] for _, answers in inspections.values() for answer in answers}
        existing_points = {row[0] for row in session.query(InspectionPoint.id)
                           .filter(InspectionPoint.id.in_(point_ids)).all()}
        if point_ids - existing_points:
            return jsonify(error=f"Unknown pointId: {sorted(point_ids - existing_points)}"), 400

        existing = {
            row.OID: row
            for row in session.query(Inspection).filter(Inspection.OID.in_(list(inspections)))
            .with_for_update().all()
        }
        created = updated = 0
        for oid, (fields, answers) in inspections.items():
            row = existing.get(oid)
            if row is None:
                session.add(Inspection(**fields))
                session.flush()
                created += 1
            else:
                for field, value in fields.items():
                    setattr(row, field, value)
                session.query(InspectionItem).filter(InspectionItem.inspectionOID == oid).delete()
                updated += 1
            session.add_all(InspectionItem(inspectionOID=oid, **answer) for answer in answers)
        session.commit()
        return jsonify(count=len(inspections), created=created, updated=updated), 200
    except IntegrityError:
        if session is not None:
            session.rollback()
        app.logger.info("Rejected inspection due to a database integrity constraint")
        return jsonify(error="Inspection conflicts with existing data or reference values"), 400
    except SQLAlchemyError:
        if session is not None:
            session.rollback()
        app.logger.exception("Failed to save inspections")
        return jsonify(error="Unable to save inspections"), 500
    finally:
        if session is not None:
            session.close()


def parse_page_arg():
    page_arg = request.args.get("page", "1")
    if not page_arg.isascii() or not page_arg.isdigit() or len(page_arg) > 7 or not 1 <= int(page_arg) <= 1000000:
        raise ValueError("Page must be an integer between 1 and 1000000")
    return int(page_arg)


def parse_status_arg():
    status = request.args.get("status", "")
    if status not in ("", "FINISHED", "DELETED"):
        raise ValueError("Status must be FINISHED or DELETED")
    return status


@app.get("/deliveries")
def deliveries_page():
    return render_template("deliveries.html")


@app.get("/inspections")
def inspections_page():
    return render_template("inspections.html")


@app.get("/api/chip/deliveries")
def list_chip_deliveries():
    try:
        page = parse_page_arg()
        status = parse_status_arg()
        supplier_arg = request.args.get("supplierId", "")
        if supplier_arg and (not supplier_arg.isascii() or not supplier_arg.isdigit()
                             or not 1 <= int(supplier_arg) <= 2**31 - 1):
            raise ValueError("supplierId must be a positive 32-bit integer")
    except ValueError as error:
        return jsonify(error=str(error)), 400
    search = request.args.get("q", "").strip().lower()

    page_size = 50
    session = None
    try:
        session = get_session(*load_database_config())
        query = session.query(ChipDelivery, ChipSupplier.name).join(
            ChipSupplier, ChipDelivery.supplierId == ChipSupplier.id)
        if supplier_arg:
            query = query.filter(ChipDelivery.supplierId == int(supplier_arg))
        if status:
            query = query.filter(ChipDelivery.status == status)
        if search:
            query = query.filter(
                func.lower(ChipDelivery.number).contains(search, autoescape=True)
                | func.lower(ChipDelivery.plate).contains(search, autoescape=True))
        rows = (query.order_by(ChipDelivery.dryingStartedMs.desc(), ChipDelivery.id.desc())
                .offset((page - 1) * page_size).limit(page_size + 1).all())
        page_rows = rows[:page_size]
        weighings = {}
        if page_rows:
            for weighing in (session.query(ChipWeighing)
                             .filter(ChipWeighing.deliveryId.in_([delivery.id for delivery, _ in page_rows]))
                             .order_by(ChipWeighing.arrivedMs, ChipWeighing.id).all()):
                weighings.setdefault(weighing.deliveryId, []).append({
                    "weighingId": weighing.weighingId,
                    "arrivedMs": weighing.arrivedMs,
                    "grossKg": float(weighing.grossKg),
                    "tareKg": float(weighing.tareKg),
                    "netKg": float(weighing.netKg),
                })
        return jsonify(
            deliveries=[
                {
                    "id": delivery.OID,
                    "number": delivery.number,
                    "supplier": supplier,
                    "plate": delivery.plate,
                    "netKg": float(delivery.netKg),
                    "sampleSet": delivery.sampleSet,
                    "samples": [
                        {
                            "wetG": float(getattr(delivery, f"wet{i}G")),
                            "dryG": float(getattr(delivery, f"dry{i}G")),
                            "tareG": float(getattr(delivery, f"tare{i}G")),
                            "moisture": float(getattr(delivery, f"moisture{i}")),
                        }
                        for i in (1, 2, 3)
                    ],
                    "moistureAvg": float(delivery.moistureAvg),
                    "dryingStartedMs": delivery.dryingStartedMs,
                    "driedMs": delivery.driedMs,
                    "status": delivery.status,
                    "createdBy": delivery.createdBy,
                    "sampledBy": delivery.sampledBy,
                    "driedBy": delivery.driedBy,
                    "updatedBy": delivery.updatedBy,
                    "updatedMs": delivery.updatedMs,
                    "sentBy": delivery.sentBy,
                    "deletedBy": delivery.deletedBy,
                    "deletedMs": delivery.deletedMs,
                    "weighings": weighings.get(delivery.id, []),
                }
                for delivery, supplier in page_rows
            ],
            page=page,
            hasNext=len(rows) > page_size and page < 1000000,
        )
    except SQLAlchemyError:
        app.logger.exception("Failed to retrieve chip deliveries")
        return jsonify(error="Unable to retrieve chip deliveries"), 500
    finally:
        if session is not None:
            session.close()


@app.get("/api/inspections")
def list_inspections():
    try:
        page = parse_page_arg()
        status = parse_status_arg()
    except ValueError as error:
        return jsonify(error=str(error)), 400
    performed_by = request.args.get("performedBy", "").strip().lower()
    only_failed = request.args.get("failed") == "1"

    page_size = 50
    session = None
    try:
        session = get_session(*load_database_config())
        query = session.query(Inspection)
        if status:
            query = query.filter(Inspection.status == status)
        if performed_by:
            query = query.filter(func.lower(Inspection.performedBy).contains(performed_by, autoescape=True))
        if only_failed:
            query = query.filter(Inspection.failCount > 0)
        rows = (query.order_by(Inspection.finishedMs.desc(), Inspection.id.desc())
                .offset((page - 1) * page_size).limit(page_size + 1).all())
        page_rows = rows[:page_size]
        items = {}
        if page_rows:
            for answer, area, component, sort_order in (
                session.query(InspectionItem, InspectionPoint.area, InspectionPoint.component,
                               InspectionPoint.sortOrder)
                .join(InspectionPoint, InspectionItem.pointId == InspectionPoint.id)
                .filter(InspectionItem.inspectionOID.in_([row.OID for row in page_rows]))
                .order_by(InspectionPoint.sortOrder).all()
            ):
                items.setdefault(answer.inspectionOID, []).append({
                    "pointId": answer.pointId,
                    "area": area,
                    "component": component,
                    "pointText": answer.pointText,
                    "ok": bool(answer.ok),
                    "comment": answer.comment,
                    "answeredMs": answer.answeredMs,
                })
        return jsonify(
            inspections=[
                {
                    "id": row.OID,
                    "performedBy": row.performedBy,
                    "startedMs": row.startedMs,
                    "finishedMs": row.finishedMs,
                    "okCount": row.okCount,
                    "failCount": row.failCount,
                    "status": row.status,
                    "updatedBy": row.updatedBy,
                    "updatedMs": row.updatedMs,
                    "sentBy": row.sentBy,
                    "deletedBy": row.deletedBy,
                    "deletedMs": row.deletedMs,
                    "items": items.get(row.OID, []),
                }
                for row in page_rows
            ],
            page=page,
            hasNext=len(rows) > page_size and page < 1000000,
        )
    except SQLAlchemyError:
        app.logger.exception("Failed to retrieve inspections")
        return jsonify(error="Unable to retrieve inspections"), 500
    finally:
        if session is not None:
            session.close()


@app.get("/api/measures/<user_id>")
def get_user_measures(user_id):
    session = None
    try:
        session = get_session(*load_database_config())
        measures = session.query(Measures).filter(Measures.enteredBy == user_id).all()
        return jsonify(
            [
                {
                    "id": measure.OID,
                    "siteId": measure.siteId,
                    "groupId": measure.groupId,
                    "subGroupId": measure.subGroupId,
                    "unitId": measure.unitId,
                    "meterNameId": measure.meterNameId,
                    "value": measure.value,
                    "timestampMs": measure.timestampMs,
                    "enteredBy": measure.enteredBy,
                }
                for measure in measures
            ]
        ), 200
    except SQLAlchemyError:
        app.logger.exception("Failed to retrieve measures")
        return jsonify(error="Unable to retrieve measures"), 500
    finally:
        if session is not None:
            session.close()


if __name__ == "__main__":
    app.run(host='0.0.0.0', port=5000, debug=True)
