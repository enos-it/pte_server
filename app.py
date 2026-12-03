from configparser import ConfigParser, Error as ConfigParserError
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryFile

from flask import Flask, jsonify, render_template, request, send_file
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from model import Group, Measures, MeterName, Site, SubGroup, Unit, get_session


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
    print(payload)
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
