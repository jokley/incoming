from quota_rules import rules_for_event, accommodation_rule_event
from accommodation_scope import event_query, event_get, accommodation_event_id, ownership_clause, require_event_object, event_audit_refs
from accommodation_requirements import BOOKING_MESSAGE, NO_BOOKABLE_DEMAND, REQUIREMENTS, INVALID_REQUIREMENT, requirement_projection, RequirementConflict, set_requirement, resolve_requirement, apply_preview_requirements, require_assignable, accommodation_metrics
from flask import Flask, g, request, jsonify, has_request_context
from flask_cors import CORS
from models import db, AuditEvent, RoomType, Hotel, HotelRoomInventory, AccommodationEvent, Event, EventCompetition, EventRoomDemand, Athlete, Competition, RoomAssignment, RoomBooking, RoomBookingOccupant, ImportRun, FisRoomAssignment, ImportSession, ImportSessionVersion, ImportSessionEvent, ImportApproval
from auth import load_user_from_request, current_user
from quota_history import historical_approval_groups, applicable_approval_groups, approved_quota_disciplines, approved_quota_contexts, person_keys, quota_person
from competitions import quota_disciplines
from accommodation_coverage import booking_intervals_overlap, athlete_accommodation_coverage
from accommodation_mutations import lock_accommodation_writes, physical_room_usage
from routes.accommodation_segments import accommodation_segments
from quota_service import (quota_keys, disposition_by_quota_group, evaluate_quota_usage,
                           normalize_gender, QuotaGenderValidationError)
from datetime import date, datetime
import hashlib
import os
import re
import csv
import tempfile
import json
from pathlib import Path
import uuid
import time
from contextlib import contextmanager
from functools import wraps
from sqlalchemy import text, func, event, or_
from sqlalchemy.engine import Engine
from excel_import import (ImportValidationError, InvalidExcelFileError,
                          PREVIEW_STORE, apply_active_single_room_decision, confirm_fis_import,
                          create_fis_import_preview, detect_fis_file_type,
                          normalize_event_id, recalculate_fis_import_preview,
                          quota_requirement_errors,
                          validate_fis_import_token)
from accommodation_rates import rate_projection, validate_category, apply_preview_rates, function_groups
from simulation import DEFAULT_PERSON_COUNT, SIMULATION_OWNER, build_assignment_units, build_people
from config import RuntimeSettings
from logging_config import configure_logging
from database_admin import database_admin
from routes.hotels import hotels
from routes.events import events
from routes.athletes import athletes
from routes.room_types import room_types
from routes.analytics import analytics
from routes.competitions import competitions
from routes.admin_scenarios import admin_scenarios
from routes.import_mock_files import import_mock_files
from routes.booking_reads import booking_reads
from routes.identity import identity
from routes.user_access import user_access
from routes.audit_events import audit_events
from routes.world_champions import world_champions
from world_champions import audit_status, persisted_manual_revision

settings = RuntimeSettings.from_environment()
configure_logging(settings.log_level)
app = Flask(__name__)
settings.apply(app)
if settings.cors_origins:
    CORS(app, origins=list(settings.cors_origins))

app.config['MOCK_FILES_DIR'] = str(settings.mock_files_dir)
db.init_app(app)
from event_access_cli import event_access
app.cli.add_command(event_access)
app.register_blueprint(database_admin)
app.register_blueprint(hotels)
app.register_blueprint(events)
app.register_blueprint(athletes)
app.register_blueprint(room_types)
app.register_blueprint(analytics)
app.register_blueprint(competitions)
app.register_blueprint(admin_scenarios)
app.register_blueprint(import_mock_files)
app.register_blueprint(booking_reads)
app.register_blueprint(identity)
app.register_blueprint(user_access)
app.register_blueprint(audit_events)
app.register_blueprint(world_champions)
app.register_blueprint(accommodation_segments)


from event_ownership_runtime import OperationalEventError, validate_operational_import_event, configured_event_id


from imports.event_context import import_event_id, validate_session_event, revalidate_confirmation_event
from imports.workflow import refresh_plan, require_review, completed_result, load_version_preview, lock_import_snapshot, present_plan
from imports.change_plan import encoded, verify_plan


@app.errorhandler(ImportValidationError)
def import_context_error(error):
    db.session.rollback()
    return jsonify(error.to_dict()), 409


def validate_import_request_context():
    """Bind only import routes; never a server-global active event.

    Explicit request event must match the owning session. Legacy clients may use
    the configured single event, or derive it from a validated owning session.
    """
    if request.method == 'OPTIONS' or not request.path.startswith('/api/import/'):
        return
    data = request.get_json(silent=True) or {} if request.is_json else {}
    values = [v for v in (request.args.get('eventId'), request.form.get('eventId'), data.get('eventId'), request.headers.get('X-Championship-Event-ID')) if v is not None]
    if request.path.rstrip('/') == '/api/import/fis/preview' and not request.form.get('sessionId'):
        # Endpoint retains its existing EVENT_REQUIRED / 400 / 404 validation.
        if len(values) > 1 and len({str(v) for v in values}) != 1:
            raise ImportValidationError('IMPORT_EVENT_MISMATCH', 'Widersprüchliche Request-Event-IDs.')
        return
    selected = normalize_event_id(values[0]) if values else getattr(g, 'authorized_event_id', None)
    if any(normalize_event_id(v) != selected for v in values):
        raise ImportValidationError('IMPORT_EVENT_MISMATCH', 'Widersprüchliche Request-Event-IDs.')
    if selected is not None:
        selected = validate_operational_import_event(selected)
    args = request.view_args or {}
    session_id = args.get('session_id') or request.form.get('sessionId')
    session = db.session.get(ImportSession, normalize_event_id(session_id)) if session_id else None
    if session_id and session is None:
        return jsonify(error='IMPORT_SESSION_NOT_FOUND'), 404
    if args.get('approval_id') is not None:
        approval = db.session.get(ImportApproval, args['approval_id'])
        if approval is None:
            return jsonify(error='IMPORT_APPROVAL_NOT_FOUND'), 404
        if session and approval.session_id != session.id:
            raise ImportValidationError('IMPORT_EVENT_MISMATCH', 'Genehmigung gehört zu einer anderen Session.')
        session = session or approval.session
    token = data.get('previewToken')
    if token:
        raw = PREVIEW_STORE.get(token)
        if raw is not None and raw.get('eventId') is not None:
            token_event = normalize_event_id(raw.get('eventId'))
            if selected is not None and token_event != selected:
                raise ImportValidationError('IMPORT_EVENT_MISMATCH', 'Token und Request gehören zu verschiedenen Events.')
            selected = token_event
    if session:
        selected = selected if selected is not None else configured_event_id()
        validate_session_event(session, event_id=selected)
        _import_session_raw_preview(session)
        for version in session.versions:
            validate_session_event(session, json.loads(version.preview_json or '{}'), selected)
    if selected is None:
        if request.path.rstrip('/') == '/api/import/sessions':
            selected = import_event_id()
        else:
            return
    selected = validate_operational_import_event(selected)
    revalidate_confirmation_event(selected, [], validate_codes=False)
    g.import_event_id = selected


@app.errorhandler(OperationalEventError)
def operational_event_error(error):
    db.session.rollback()
    return jsonify(error='OPERATIONAL_EVENT_REQUIRED', message=str(error)), 409


@app.errorhandler(403)
def event_access_denied(error):
    db.session.rollback()
    return jsonify(error='EVENT_ACCESS_DENIED', message='Championship access not granted'), 403


@app.errorhandler(RequirementConflict)
def requirement_conflict_response(error):
    db.session.rollback()
    return jsonify(error=error.code, reasonCode=error.code, message=error.message), 409


@app.errorhandler(QuotaGenderValidationError)
def quota_gender_review_response(error):
    # A malformed legacy athlete may also be encountered while changing an
    # exemption. Roll back that operation rather than saving partial state.
    db.session.rollback()
    return jsonify({'error': str(error), 'code': 'QUOTA_GENDER_REVIEW_REQUIRED',
                    'validationErrors': error.errors}), 409


@app.route('/health', methods=['GET'])
def health_check():
    """Report application and selected database connectivity for orchestration."""
    from restore_gate import acquire_request_lease
    blocked = acquire_request_lease()
    if blocked is not None: return blocked
    try:
        db.session.execute(text('SELECT 1'))
    except Exception:
        db.session.rollback()
        app.logger.exception('Database health check failed')
        return jsonify({'status': 'unhealthy', 'databaseBackend': 'postgresql'}), 503
    return jsonify({'status': 'healthy', 'databaseBackend': 'postgresql'})


def _is_assignment_request():
    return (request.path.startswith('/api/assignments/')
            or request.path.startswith('/api/room-assignments')
            or request.path.startswith('/api/official-quota')
            or request.path.startswith('/api/fis/official-quotas'))


@app.before_request
def start_assignment_performance_measurement():
    performance_enabled = os.environ.get(
        'ASSIGNMENT_PERFORMANCE_ENABLED', 'true').lower() != 'false'
    if _is_assignment_request() and performance_enabled:
        g.assignment_perf = {
            'api_started': time.perf_counter(),
            'db': 0.0,
            'queries': 0,
            'method': request.method,
            'path': request.path,
        }


@event.listens_for(Engine, 'before_cursor_execute')
def _measure_query_start(conn, cursor, statement, parameters, context, executemany):
    if has_request_context() and hasattr(g, 'assignment_perf'):
        context._assignment_query_started = time.perf_counter()


@event.listens_for(Engine, 'after_cursor_execute')
def _measure_query_end(conn, cursor, statement, parameters, context, executemany):
    started = getattr(context, '_assignment_query_started', None)
    if started is not None and has_request_context() and hasattr(g, 'assignment_perf'):
        g.assignment_perf['db'] += (time.perf_counter() - started) * 1000
        g.assignment_perf['queries'] += 1


@contextmanager
def _assignment_phase(name):
    started = time.perf_counter()
    try:
        yield
    finally:
        if hasattr(g, 'assignment_perf'):
            g.assignment_perf[name] = g.assignment_perf.get(name, 0.0) + (time.perf_counter() - started) * 1000


def _assignment_jsonify(payload):
    with _assignment_phase('serialization'):
        return jsonify(payload)


def _measure_assignment_logic(function):
    @wraps(function)
    def measured(*args, **kwargs):
        mutation = request.method in {'POST', 'PUT', 'DELETE', 'PATCH'}
        try:
            if mutation:
                lock_accommodation_writes()
            with _assignment_phase('assignment'):
                return function(*args, **kwargs)
        except Exception:
            if mutation:
                db.session.rollback()
            raise
    return measured


@app.after_request
def report_assignment_performance(response):
    perf = getattr(g, 'assignment_perf', None)
    if not perf:
        return response
    perf['api'] = (time.perf_counter() - perf['api_started']) * 1000
    perf['response_bytes'] = response.calculate_content_length() or 0
    names = ('api', 'db', 'quota', 'rooms', 'assignment', 'serialization')
    response.headers['Server-Timing'] = ', '.join(
        f'{name};dur={perf.get(name, 0):.2f}' for name in names
    )
    response.headers['X-Assignment-Query-Count'] = str(perf['queries'])
    response.headers['X-Response-Size'] = str(perf['response_bytes'])
    response.headers['X-Assignment-Measurement'] = 'sprint-1'
    response.headers['Access-Control-Expose-Headers'] = (
        'Server-Timing, X-Assignment-Query-Count, X-Response-Size, '
        'X-Assignment-Measurement'
    )
    app.logger.info('assignment_performance %s', json.dumps({
        key: round(value, 2) if isinstance(value, float) else value
        for key, value in perf.items() if key != 'api_started'
    }))
    return response


def _canonical_api_path():
    """Resolve registered compatibility aliases for the shared security hooks.

    Do not infer API access from a resource prefix alone: the same endpoint and
    method must be registered under /api. Keep request.path for audit provenance.
    """
    if request.path.startswith('/api/'):
        return request.path
    if request.url_rule is not None:
        canonical_rule = '/api' + request.url_rule.rule
        if any(rule.rule == canonical_rule and request.method in rule.methods
               for rule in app.url_map.iter_rules(request.endpoint)):
            return '/api' + request.path
    return None


def _required_permission():
    path = g.api_path
    if request.blueprint == 'database_admin':
        from database_admin import database_permission
        return database_permission()
    if path == '/api/admin/test-data/reset': return 'database.reset'
    from admin_scope import EVENT_ENDPOINTS, CATALOGUE_ENDPOINTS
    if request.endpoint in EVENT_ENDPOINTS | CATALOGUE_ENDPOINTS:
        return 'events.manage' if current_user().is_superadmin else 'admin.reset'
    if path.startswith('/api/admin/users'):
        return 'users.manage'
    if path.startswith(('/api/admin/events','/api/admin/world-champion')) and current_user().is_superadmin:
        return 'events.manage'
    if path == '/api/assignments/availability':
        return 'data.read'
    if path == '/api/auth/me':
        return None
    if path.startswith('/api/audit-events'):
        return 'audit.read'
    if path.startswith('/api/admin/'):
        return 'admin.reset'
    if request.method in {'GET', 'HEAD', 'OPTIONS'}:
        return 'data.read'
    if path.startswith('/api/import/'):
        return 'data.read' if path.endswith('/nn-preview') else 'imports.write'
    if path.startswith('/api/assignments/') or path.startswith('/api/room-assignments'):
        return 'assignments.write'
    return 'data.write'


@app.route('/api/admin/test-data/reset', methods=['GET'])
def preview_admin_cleanup():
    from admin_cleanup import plan, preview
    try:
        return jsonify(preview(plan(accommodation_event_id(),request.args.get('scope','activities'),request.args.get('nation'))))
    except ImportValidationError as exc:
        return jsonify(exc.to_dict()),409


@app.route('/api/admin/test-data/reset', methods=['POST'])
def reset_test_data():
    from admin_cleanup import execute
    data=request.get_json(silent=True) or {}
    if data.get('confirmed') is not True and data.get('confirmation')!='RESET EVENT DATA':
        return jsonify(error='CLEANUP_CONFIRMATION_REQUIRED',message='Bitte die Löschung im Dialog bestätigen.'),400
    try:
        return jsonify(execute(accommodation_event_id(),data.get('scope'),data.get('nation'),current_user().username))
    except ImportValidationError as exc:
        db.session.rollback()
        return jsonify(exc.to_dict()),409
    except Exception:
        db.session.rollback()
        app.logger.exception('Administrative cleanup rolled back')
        return jsonify(error='CLEANUP_FAILED',message='Bereinigung wurde vollständig zurückgerollt. Keine Daten wurden gelöscht.'),409


def _delete_simulation_data():
    """Delete only explicitly owned rows and return auditable row counts."""
    booking_ids = [row[0] for row in db.session.query(RoomBooking.id).filter(ownership_clause(RoomBooking, accommodation_event_id())).filter_by(
        created_by=SIMULATION_OWNER).all()]
    athlete_ids = [row[0] for row in db.session.query(Athlete.id).filter(ownership_clause(Athlete, accommodation_event_id())).filter_by(
        created_by=SIMULATION_OWNER).all()]
    counts = {'roomAssignments': 0, 'people': 0}
    if booking_ids:
        counts['roomAssignmentOccupants'] = event_query(RoomBookingOccupant).filter(
            RoomBookingOccupant.room_booking_id.in_(booking_ids)).delete(synchronize_session=False)
        counts['roomAssignments'] = event_query(RoomBooking).filter(
            RoomBooking.id.in_(booking_ids)).delete(synchronize_session=False)
    if athlete_ids:
        # Defensive cleanup for simulation people manually assigned after a run.
        extra_memberships = event_query(RoomBookingOccupant).filter(
            RoomBookingOccupant.athlete_id.in_(athlete_ids)).all()
        extra_booking_ids = {membership.room_booking_id for membership in extra_memberships}
        for membership in extra_memberships:
            db.session.delete(membership)
        db.session.flush()
        for booking_id in extra_booking_ids:
            if not event_query(RoomBookingOccupant).filter_by(room_booking_id=booking_id).first():
                booking = event_get(RoomBooking, booking_id)
                if booking:
                    db.session.delete(booking)
                    counts['roomAssignments'] += 1
        counts['people'] = event_query(Athlete).filter(Athlete.id.in_(athlete_ids)).delete(
            synchronize_session=False)
    return counts


@app.route('/api/admin/simulation', methods=['POST'])
def create_simulation():
    """Replace the owned data set and persist its bookings directly through the ORM."""
    started = time.perf_counter()
    timings = {}
    try:
        step_started = time.perf_counter()
        deleted = _delete_simulation_data()
        timings['Delete simulation'] = (time.perf_counter() - step_started) * 1000

        step_started = time.perf_counter()
        people = [Athlete(**values) for values in build_people(DEFAULT_PERSON_COUNT)]
        db.session.add_all(people)
        timings['Generate people'] = (time.perf_counter() - step_started) * 1000

        step_started = time.perf_counter()
        db.session.flush()
        timings['Flush'] = (time.perf_counter() - step_started) * 1000

        step_started = time.perf_counter()
        inventories = event_query(HotelRoomInventory).options(
            db.joinedload(HotelRoomInventory.room_type)).order_by(
                HotelRoomInventory.hotel_id, HotelRoomInventory.room_type_id,
                HotelRoomInventory.available_from, HotelRoomInventory.id).all()
        existing_bookings = event_query(RoomBooking).with_entities(
            RoomBooking.hotel_id, RoomBooking.room_type_id,
            RoomBooking.check_in_date, RoomBooking.check_out_date,
        ).filter(
            RoomBooking.check_in_date.isnot(None),
            RoomBooking.check_out_date.isnot(None),
        ).all()
        timings['Load inventory'] = (time.perf_counter() - step_started) * 1000

        step_started = time.perf_counter()
        assignment_units = build_assignment_units(people)
        timings['Build assignment units'] = (time.perf_counter() - step_started) * 1000

        step_started = time.perf_counter()
        assignments = 0
        assigned_people = 0
        hotel_ids = set()
        bookings_by_slot = {str(booking.id): booking for booking in bookings}
        for hotel_id, room_type_id, check_in_date, check_out_date in existing_bookings:
            bookings_by_slot.setdefault((hotel_id, room_type_id), []).append(
                (check_in_date, check_out_date))
        candidate_slots = []
        seen_slots = set()
        for inventory in sorted(inventories, key=lambda item: (
                item.room_type.max_persons, item.hotel_id, item.room_type_id, item.id)):
            slot_key = (inventory.hotel_id, inventory.room_type_id)
            if slot_key not in seen_slots:
                seen_slots.add(slot_key)
                candidate_slots.append(inventory)
        for unit_index, unit in enumerate(assignment_units, start=1):
            candidates = sorted(candidate_slots, key=lambda item: (
                item.room_type.max_persons != len(unit), item.room_type.max_persons,
                item.hotel_id, item.room_type_id))
            for inventory in candidates:
                if inventory.room_type.max_persons < len(unit):
                    continue
                check_in_date = unit[0].arrival_date
                check_out_date = unit[0].departure_date
                inventory_rooms = sum(
                    item.room_count for item in inventories
                    if item.hotel_id == inventory.hotel_id
                    and item.room_type_id == inventory.room_type_id
                    and item.available_from <= check_in_date
                    and item.available_until >= check_out_date
                )
                if inventory_rooms <= 0:
                    continue
                slot_bookings = bookings_by_slot.setdefault(
                    (inventory.hotel_id, inventory.room_type_id), [])
                used_rooms = sum(
                    existing_start <= check_out_date and existing_end >= check_in_date
                    for existing_start, existing_end in slot_bookings
                )
                if used_rooms >= inventory_rooms:
                    continue
                counts_as_single = (
                    inventory.room_type.max_persons == 1
                    or (inventory.room_type.max_persons == 2 and len(unit) == 1
                        and unit[0].single_room_status in {'IN_QUOTA', 'APPROVED_EXTRA'})
                )
                booking = RoomBooking(
                    created_by=SIMULATION_OWNER,
                    hotel_id=inventory.hotel_id,
                    room_type_id=inventory.room_type_id,
                    room_number=f'SIM-{unit_index:04d}',
                    check_in_date=check_in_date,
                    check_out_date=check_out_date,
                    counts_as_single=counts_as_single,
                    occupants=[RoomBookingOccupant(athlete_id=person.id) for person in unit],
                )
                db.session.add(booking)
                slot_bookings.append((check_in_date, check_out_date))
                assignments += 1
                assigned_people += len(unit)
                hotel_ids.add(inventory.hotel_id)
                break
        timings['Assignments'] = (time.perf_counter() - step_started) * 1000

        step_started = time.perf_counter()
        db.session.commit()
        timings['Commit'] = (time.perf_counter() - step_started) * 1000
    except Exception:
        db.session.rollback()
        app.logger.exception('Simulation generation failed')
        return jsonify({'error': 'SIMULATION_FAILED',
                        'message': 'Simulation konnte nicht sicher erzeugt werden'}), 500
    total_duration_ms = (time.perf_counter() - started) * 1000
    timings['Total'] = total_duration_ms
    app.logger.info(
        'simulation_generation_performance\n%s',
        '\n'.join(f'{label + ":":<28}{duration:>12,.0f} ms'
                  for label, duration in timings.items()),
    )
    return jsonify({
        'peopleCreated': len(people),
        'hotelsUsed': len(hotel_ids),
        'roomAssignmentsCreated': assignments,
        'peopleUnassigned': len(people) - assigned_people,
        'durationMs': round(total_duration_ms),
        'replaced': deleted,
    }), 201


@app.route('/api/admin/simulation', methods=['DELETE'])
def delete_simulation():
    try:
        deleted = _delete_simulation_data()
        db.session.commit()
    except Exception:
        db.session.rollback()
        app.logger.exception('Simulation deletion failed')
        return jsonify({'error': 'SIMULATION_DELETE_FAILED',
                        'message': 'Simulation konnte nicht sicher gelöscht werden'}), 500
    return jsonify({'deleted': deleted})


@app.before_request
def authenticate_api_request():
    # Bind validation caches to this HTTP request even in nested test/app contexts.
    g._validated_accommodation_owner = None
    g.import_event_id = None
    g._quota_event_record = None
    g.authorized_event_id = None
    g._approval_read_projection = None
    g.api_path = _canonical_api_path()
    if g.api_path is None or request.method == 'OPTIONS':
        return None
    g.current_user = load_user_from_request()
    g.request_id = request.headers.get('X-Request-ID', str(uuid.uuid4()))[:100]
    if g.current_user is None:
        return jsonify({'error': 'UNAUTHENTICATED', 'message': 'Authentication required'}), 401
    permission = _required_permission()
    if permission and not g.current_user.has_permission(permission):
        return jsonify({'error': 'FORBIDDEN', 'message': 'Insufficient permissions'}), 403
    if app.config.get('DATABASE_MAINTENANCE_MODE') and request.method not in {'GET','HEAD','OPTIONS'} and request.blueprint != 'database_admin' and request.endpoint != 'reset_test_data' and g.api_path != '/api/auth/me':
        return jsonify(error='MAINTENANCE_MODE',message='Wartungsmodus: operative und administrative Änderungen sind vorübergehend gesperrt.'),503
    from restore_gate import acquire_request_lease
    blocked = acquire_request_lease()
    if blocked is not None: return blocked
    # Explicit UI context is validated after authentication/permissions and before
    # object snapshots or mutations. Legacy clients retain the configured owner.
    # These immutable/global catalogues contain no event-owned operational data.
    # An explicit header is still validated even on a global catalogue request.
    from admin_scope import EVENT_ENDPOINTS, CATALOGUE_ENDPOINTS, bind_admin_target
    configuration = request.endpoint in EVENT_ENDPOINTS | CATALOGUE_ENDPOINTS
    if configuration:
        bind_admin_target()
    global_backup = request.blueprint == 'database_admin'
    global_reset = request.endpoint in {'reset_test_data','preview_admin_cleanup'}
    if global_reset:
        from admin_scope import bind_reset_target
        bind_reset_target()
    global_catalogue = (g.api_path.rstrip('/') == '/api/competitions' and request.method in {'GET','HEAD'}
        or g.api_path.startswith('/api/admin/users') or g.api_path.startswith('/api/import/fis/mock-files')
        or g.api_path.startswith('/api/admin/scenarios'))
    if not configuration and not global_backup and not global_reset and g.api_path not in {'/api/auth/me', '/api/active-event-context'} and (not global_catalogue or request.headers.get('X-Championship-Event-ID') is not None):
        from event_ownership_runtime import bind_request_event
        bind_request_event()
    if g.api_path != '/api/assignments/availability' and request.method in {'POST', 'PUT', 'PATCH', 'DELETE'} and (
            g.api_path.startswith('/api/assignments/') or g.api_path.startswith('/api/room-assignments')):
        lock_accommodation_writes()
    # Keep the fachliche description of objects that may be deleted by the
    # endpoint. This snapshot is request-local and contains no transport data.
    g.audit_snapshot = None
    if request.method in {'PUT', 'PATCH', 'DELETE', 'POST'}:
        parts = [part for part in g.api_path.split('/') if part]
        numeric = [int(part) for part in parts if part.isdigit()]
        try:
            if g.api_path.startswith('/api/assignments/bookings/') and numeric:
                booking = event_get(RoomBooking, numeric[0])
                g.audit_snapshot = booking.to_dict() if booking else None
            elif g.api_path.startswith('/api/room-assignments/') and numeric:
                booking = event_get(RoomBooking, numeric[0])
                g.audit_snapshot = booking.to_dict() if booking else None
            elif g.api_path.startswith('/api/hotels/') and numeric:
                hotel = event_get(Hotel, numeric[0])
                g.audit_snapshot = hotel.to_dict() if hotel else None
            elif g.api_path.startswith('/api/athletes/') and numeric:
                athlete = event_get(Athlete, numeric[0])
                g.audit_snapshot = athlete.to_dict() if athlete else None
            elif g.api_path.startswith('/api/room-types/') and numeric:
                room_type = db.session.get(RoomType, numeric[0])
                g.audit_snapshot = room_type.to_dict() if room_type else None
        except (ValueError, TypeError):
            g.audit_snapshot = None
    return None


app.before_request(validate_import_request_context)


def _audit_entity():
    if g.api_path.startswith('/api/athletes/arrival-planning/'):
        return 'athlete-arrival-forecast',g.api_path.rsplit('/',1)[-1]
    parts = [part for part in g.api_path.removeprefix('/api/').split('/') if part]
    entity_type = parts[0] if parts else 'api'
    entity_id = next((part for part in parts[1:] if part.isdigit()), None)
    return entity_type, entity_id


def _business_activity(entity_type, entity_id, action, payload, response):
    """Turn a successful mutation into a stable, presentation-ready domain event."""
    payload, response = payload or {}, response if isinstance(response, dict) else {}
    snapshot = getattr(g, 'audit_snapshot', None)
    if isinstance(snapshot, dict):
        # Response values describe the new state; snapshot values fill details
        # that a delete/unassign response can no longer return.
        response = {**snapshot, **response}
    refs, details = {}, []
    category, title, label = 'Stammdaten', 'Stammdaten geändert', 'Stammdaten'

    def ref(name, value):
        if value is not None:
            refs[name] = str(value)

    if entity_type in {'assignments', 'room-assignments'}:
        category = 'Disposition'
        segment_operation = '/segments' in request.path or request.path.endswith('/split')
        booking = (response.get('booking') or snapshot or {}) if segment_operation else response
        occupants = booking.get('occupants') or []
        athletes = [item.get('athlete') or {} for item in occupants]
        athlete_ids = payload.get('athleteIds') or [a.get('id') for a in athletes]
        if segment_operation:
            athlete_ids = [item['personId'] for item in response.get('people', [])] or [response.get('personId')]
            athletes = [athlete for athlete in athletes if str(athlete.get('id')) in athlete_ids]
        path_ids = [part for part in request.path.split('/') if part.isdigit()]
        if '/occupants/' in request.path and path_ids:
            athlete_ids = [path_ids[-1]]
        for index, athlete_id in enumerate(filter(None, athlete_ids)):
            ref('personId' if index == 0 else f'personId{index + 1}', athlete_id)
        booking_id = booking.get('id') or (response.get('bookingId') if segment_operation else None) or (path_ids[0] if path_ids else entity_id)
        ref('bookingId', booking_id)
        hotel = booking.get('hotel') or {}
        room_type = booking.get('roomType') or {}
        ref('hotelId', hotel.get('id') or payload.get('hotelId'))
        ref('roomId', booking_id)
        names = [' '.join(filter(None, [a.get('firstname'), a.get('lastname')])).strip() for a in athletes]
        label = ', '.join(filter(None, names)) or 'Zimmerbelegung'
        if 'unassign' in request.path or action == 'delete':
            title = 'Zimmerzuweisung entfernt'
        elif request.method == 'PUT':
            title = 'Quotenbewertung auf EZ gesetzt' if set(payload) == {'countsAsSingle'} and payload.get('countsAsSingle') else ('Quotenbewertung auf DZ gesetzt' if set(payload) == {'countsAsSingle'} else 'Zimmerpartner geändert')
        else:
            title = 'Zimmer zugewiesen'
        if segment_operation:
            title = 'Unterkunftszuweisung entfernt' if request.method == 'DELETE' else 'Unterkunftszuweisung bearbeitet' if request.method == 'PUT' else 'Unterkunftszuweisung hinzugefügt'
        if segment_operation and getattr(g, 'released_single_use', False):
            title = 'EZ-Nutzung aufgehoben und Zimmerpartner hinzugefügt'
        if request.path.endswith('/split'):
            title = 'Zuweisung geteilt'
            details.append(f"Teilungsdatum: {response.get('splitDate', '')}; Personen: {', '.join(str(value) for value in payload.get('athleteIds', []))}")
        if hotel.get('name'):
            details.append(f"Hotel: {hotel['name']}")
        room = ' – '.join(filter(None, [room_type.get('name'), booking.get('roomNumber')]))
        if room:
            details.append(f'Zimmer: {room}')

    elif entity_type == 'athlete-arrival-forecast':
        ref('planningAreaId',entity_id)
        category,title='Anreiseplanung','Athletenprognose gespeichert'
        label=' · '.join(str(response.get(k) or '') for k in ('nationCode','discipline','personalGender'))
        details.append(f"Erwartete Gesamtzahl: {(snapshot or {}).get('expectedTotal')} → {response.get('expectedTotal')}")

    elif entity_type == 'hotels':
        hotel_id = entity_id or response.get('id')
        ref('hotelId', hotel_id)
        label = response.get('name') or payload.get('name') or 'Hotel'
        if '/inventory' in request.path:
            category = 'Hotels'
            ref('roomId', response.get('id') or (request.path.rstrip('/').split('/')[-1] if request.path.rstrip('/').split('/')[-1].isdigit() else None))
            title = {'create': 'Zimmerkontingent erstellt', 'update': 'Zimmerkontingent geändert', 'delete': 'Zimmerkontingent entfernt'}.get(action, 'Zimmerkontingent geändert')
            hotel = event_get(Hotel, int(hotel_id)) if hotel_id else None
            label = hotel.name if hotel else label
            room_type_id = response.get('roomTypeId') or payload.get('roomTypeId')
            room_type = RoomType.query.get(int(room_type_id)) if room_type_id else None
            if room_type:
                details.append(room_type.name)
            count = response.get('roomCount', payload.get('roomCount'))
            if count is not None:
                details.append(f'{count} Zimmer')
        else:
            category = 'Hotels'
            title = {'create': 'Hotel angelegt', 'update': 'Hotel bearbeitet', 'delete': 'Hotel entfernt'}.get(action, 'Hotel bearbeitet')

    elif entity_type == 'athletes':
        athlete_id = entity_id or response.get('id')
        ref('personId', athlete_id)
        label = ' '.join(filter(None, [response.get('firstname') or payload.get('firstname'), response.get('lastname') or payload.get('lastname')])).strip() or 'Athlet'
        title = 'Athlet angelegt' if action == 'create' else 'Athlet bearbeitet'
        if {'accommodationRequirement', 'roomType', 'sharedWithName', 'returnToFis'}.intersection(payload):
            reasons = response.get('fisAccommodationDeviationReasons') or []
            if reasons:
                details.append('Abweichung zur FIS-Meldung · ' + ', '.join(reasons))

        if 'accommodationRateCategory' in payload:
            old_rate = (snapshot or {}).get('accommodationRateCategory', 'STANDARD')
            details.append(f"Unterkunftstarif: {old_rate} → {response.get('accommodationRateCategory')}")
        if 'singleRoomQuotaExemptReason' in payload:
            labels = {'WORLD_CHAMPION': 'Weltmeister', 'OTHER': 'EZ-Ausnahme'}
            old_reason = (snapshot or {}).get('singleRoomQuotaExemptReason') if isinstance(snapshot, dict) else None
            new_reason = response.get('singleRoomQuotaExemptReason')
            if not new_reason:
                title = 'EZ-Sonderstatus entfernt'
            elif old_reason and old_reason != new_reason:
                title = f"EZ-Sonderstatus geändert: {labels.get(old_reason, old_reason)} → {labels.get(new_reason, new_reason)}"
            else:
                title = f"EZ-Sonderstatus gesetzt: {labels.get(new_reason, new_reason)}"

    elif entity_type == 'admin' and '/world-champions' in request.path:
        ref('worldChampionId', entity_id or response.get('id'))
        ref('eventId', response.get('eventId'))
        label = response.get('name') or 'World Champion'
        category = 'Administration'
        title = 'Weltmeisterreferenz angelegt' if action == 'create' else 'Weltmeisterreferenz geändert'
        details.extend([str(response.get('fisCode') or ''), str(response.get('championship') or ''),
                        str(response.get('championshipYear') or '')])

    elif entity_type == 'events':
        ref('eventId', entity_id or response.get('id'))
        label = response.get('discipline') or payload.get('discipline') or 'Event'
        title = 'Event geändert' if action != 'create' else 'Event angelegt'

    elif entity_type == 'room-types':
        ref('roomTypeId', entity_id or response.get('id'))
        label = response.get('name') or payload.get('name') or 'Zimmertyp'
        title = 'Zimmertyp geändert' if action != 'create' else 'Zimmertyp angelegt'

    elif entity_type == 'import':
        category = 'Entscheidungen' if '/approvals/' in request.path else 'Import'
        ids = [part for part in request.path.split('/') if part.isdigit()]
        session_id = ids[0] if '/sessions/' in request.path and ids else response.get('id')
        ref('importSessionId', session_id)
        if '/approvals/' in request.path and ids:
            decision_id = ids[-1]
            current_decision_ids = {
                str(item.get('id')) for item in response.get('approvals', [])
                if item.get('id') is not None
            }
            # A completed decision revision creates a new immutable decision;
            # link the audit activity to that current record, not the
            # superseded id from the PATCH URL.
            if current_decision_ids and decision_id not in current_decision_ids:
                decision_id = max(current_decision_ids, key=int)
            ref('decisionId', decision_id)
        ref('nationId', response.get('nation') or payload.get('nation'))
        label = response.get('nation') or payload.get('nation') or 'Importsession'
        if request.path.endswith('/approve'):
            title = 'Import freigegeben'
        elif request.path.endswith('/nn-planning'):
            title='NN-Unterkunftsplanung entschieden'
        elif request.path.endswith('/import'):
            title = 'Import durchgeführt'
        elif '/approvals/' in request.path:
            title = 'Einzelzimmerentscheidung getroffen'
            if payload.get('decision') == 'APPROVED':
                title = 'Einzelzimmerentscheidung genehmigt'
            if payload.get('costCoverage'):
                details.append('Mehrpreis genehmigt')
        elif response.get('status') == 'TECHNICALLY_REVIEWED':
            title = 'Import technisch geprüft'
        elif response.get('status') == 'PROFESSIONALLY_REVIEWED':
            title = 'Import fachlich geprüft'
        else:
            title = 'Import erstellt' if action == 'create' else 'Import bearbeitet'

    else:
        # Administrative/debug endpoints are not part of the business chronicle.
        return None
    return {'category': category, 'activity': title, 'entity_label': label,
            'details': details, 'entity_refs': refs}


@app.after_request
def audit_successful_mutation(response):
    if getattr(g,'atomic_import_audit',False) or getattr(g,'atomic_apartment_audit',False):
        response.headers['X-Request-ID']=getattr(g,'request_id','')
        return response
    user = current_user()
    if getattr(g, 'api_path', None) == '/api/assignments/availability' or request.endpoint=='preview_import_nn_planning':
        return response
    if (user is None or request.method not in {'POST', 'PUT', 'PATCH', 'DELETE'}
            or not getattr(g, 'api_path', None) or response.status_code >= 400):
        return response
    try:
        entity_type, entity_id = _audit_entity()
        payload = request.get_json(silent=True)
        if payload:
            payload = {key: value for key, value in payload.items()
                       if key.lower() not in {'password', 'token', 'previewtoken', 'secret'}}
        if payload and entity_type == 'athlete-arrival-forecast':
            payload={**payload,'previousForecast':getattr(g,'audit_snapshot',None),'newRevision':(response.get_json(silent=True) or {}).get('revision')}
        if payload and {'accommodationRequirement', 'roomType', 'sharedWithName', 'returnToFis'}.intersection(payload) and isinstance(getattr(g, 'audit_snapshot', None), dict):
            payload = {**payload, 'accommodation_requirement': {'old': g.audit_snapshot.get('accommodationRequirement', 'REQUIRED'), 'new': (response.get_json(silent=True) or {}).get('accommodationRequirement')},
                'accommodation_requirement_source': {'old': g.audit_snapshot.get('accommodationRequirementSource', 'DEFAULT'), 'new': (response.get_json(silent=True) or {}).get('accommodationRequirementSource')}}
        if payload and entity_type == 'athletes' and isinstance(getattr(g, 'audit_snapshot', None), dict):
            updated = response.get_json(silent=True) or {}
            for field, audit_key in (('roomType', 'room_type'), ('sharedWithName', 'shared_with_name'),
                                     ('arrivalDate', 'arrival_date'), ('departureDate', 'departure_date')):
                if field in updated and g.audit_snapshot.get(field) != updated[field]:
                    payload[audit_key] = {'old': g.audit_snapshot.get(field), 'new': updated[field]}
        if payload and 'accommodationRateCategory' in payload and isinstance(getattr(g, 'audit_snapshot', None), dict):
            payload = {**payload, 'accommodation_rate_category': {
                'old': g.audit_snapshot.get('accommodationRateCategory', 'STANDARD'),
                'new': payload['accommodationRateCategory']}}
        action = {'POST': 'create', 'PUT': 'update', 'PATCH': 'update', 'DELETE': 'delete'}[request.method]
        if 'unassign' in g.api_path:
            action = 'unassign'
        elif '/assign' in g.api_path:
            action = 'assign'
        elif g.api_path.startswith('/api/import/'):
            action = 'import'
        response_payload = response.get_json(silent=True)
        business = _business_activity(entity_type, entity_id, action, payload, response_payload)
        if business is None:
            return response
        # The primary reference remains available for old consumers; all target
        # references live in entityRefs and do not have to be reconstructed from URLs.
        primary_id = next(iter(business['entity_refs'].values()), entity_id)
        db.session.add(AuditEvent(
            username=user.username,
            display_name=user.display_name,
            email=user.email,
            groups_json=json.dumps(list(user.groups)),
            action=action,
            entity_type=entity_type,
            entity_id=primary_id,
            request_id=g.request_id,
            method=request.method,
            path=request.path,
            changes_json=json.dumps(payload, ensure_ascii=False, default=str) if payload else None,
            activity=business['activity'], category=business['category'],
            entity_label=business['entity_label'],
            details_json=json.dumps(business['details'], ensure_ascii=False),
            entity_refs_json=(event_audit_refs(business['entity_refs'])
                if getattr(g, 'authorized_event_id', None) else json.dumps(business['entity_refs'], ensure_ascii=False)),
        ))
        db.session.commit()
    except Exception:
        app.logger.exception('Unable to write audit event')
        db.session.rollback()
    response.headers['X-Request-ID'] = getattr(g, 'request_id', '')
    return response


def ensure_reference_data():
    from event_ownership_runtime import require_isolated_legacy_database
    require_isolated_legacy_database(app)
    room_types_seed = [
        ('DZ / DU', 2),
        ('EZ / DU', 1),
        ('3BZ / DU', 2),
        ('4BZ / DU', 2),
        ('APP: 1 DZ + DU', 2),
        ('APP: 2 DZ + DU', 2),
        ('APP: 2 DZ + 2 DU', 4),
        ('APP: 3 DZ + 2 DU', 4),
    ]

    hotels_seed = [
        ('Alpenlodge', 'Brand', 'Bludenz', 'DZ / DU', '2027-03-07', '2027-03-22', 31, True, False),
        ('Cube Alpine Stay', 'Bürs', 'Bludenz', 'DZ / DU', '2027-03-04', '2027-03-22', 17, False, False),
        ('Cube Alpine Stay', 'Bürs', 'Bludenz', 'APP: 3 DZ + 2 DU', '2027-03-04', '2027-03-22', 4, False, False),
        ('Cube Alpine Stay', 'Bürs', 'Bludenz', 'APP: 2 DZ + 2 DU', '2027-03-04', '2027-03-22', 6, False, False),
        ('Hotel Daneu', 'Nüziders', 'Bludenz', 'DZ / DU', '2027-03-03', '2027-03-22', 9, True, True),
        ('Hotel Daneu', 'Nüziders', 'Bludenz', 'EZ / DU', '2027-03-03', '2027-03-22', 5, True, True),
        ('Hotel Garni Madrisa', 'Brand', 'Bludenz', 'DZ / DU', '2027-03-07', '2027-03-21', 9, True, True),
        ('Hotel Garni Madrisa', 'Brand', 'Bludenz', 'EZ / DU', '2027-03-07', '2027-03-21', 2, True, True),
        ('Hotel Lagant', 'Brand', 'Bludenz', 'DZ / DU', '2027-03-07', '2027-03-21', 30, True, True),
        ('Hotel Lün', 'Brand', 'Bludenz', 'DZ / DU', '2027-03-07', '2027-03-22', 12, False, False),
        ('Hotel Lün', 'Brand', 'Bludenz', 'APP: 2 DZ + 2 DU', '2027-03-07', '2027-03-22', 3, False, False),
        ('Hotel Sarotla', 'Brand', 'Bludenz', 'DZ / DU', '2027-03-07', '2027-03-22', 40, True, True),
        ('Hotel Sonne', 'Brand', 'Bludenz', 'DZ / DU', '2027-03-07', '2027-03-21', 11, True, False),
        ('Hotel Sonne', 'Brand', 'Bludenz', 'EZ / DU', '2027-03-07', '2027-03-21', 3, True, False),
        ('Naturhotel Till', 'Satteins', 'Bludenz', 'DZ / DU', '2027-03-04', '2027-03-22', 9, True, True),
        ('Naturhotel Till', 'Satteins', 'Bludenz', 'EZ / DU', '2027-03-04', '2027-03-22', 9, True, True),
        ('Rössle', 'Braz', 'Bludenz', 'DZ / DU', '2027-03-14', '2027-03-21', 10, True, True),
        ('Rössle', 'Braz', 'Bludenz', 'EZ / DU', '2027-03-14', '2027-03-21', 1, True, True),
        ('Val Blu GmbH', 'Bludenz', 'Bludenz', 'DZ / DU', '2027-03-04', '2027-03-22', 26, True, True),
        ('Hotel Löwen', 'Feldkirch', 'Feldkirch', 'DZ / DU', '2027-03-03', '2027-03-22', 21, True, True),
        ('BergSPA & Hotel Zamangspitze', 'St. Gallenkirch', 'Montafon', 'DZ / DU', '2027-03-04', '2027-03-22', 5, True, True),
        ('BergSPA & Hotel Zamangspitze', 'St. Gallenkirch', 'Montafon', 'EZ / DU', '2027-03-04', '2027-03-22', 5, True, True),
        ('Chalet Sonne', 'Vandans', 'Montafon', 'DZ / DU', '2027-03-14', '2027-03-22', 27, True, False),
        ('Chalet Sonne', 'Vandans', 'Montafon', 'EZ / DU', '2027-03-14', '2027-03-22', 6, True, False),
        ('Christophorus', 'Partenen', 'Montafon', 'DZ / DU', '2027-03-06', '2027-03-22', 2, False, True),
        ('Christophorus', 'Partenen', 'Montafon', 'EZ / DU', '2027-03-06', '2027-03-22', 1, False, True),
    ]

    events_seed = [
        ('Big Air', '2027-03-07', '2027-03-14', [('DZ / DU', 141), ('EZ / DU', 139)]),
        ('Aerials', '2027-03-15', '2027-03-21', [('DZ / DU', 50), ('EZ / DU', 50)]),
        ('Moguls', '2027-03-12', '2027-03-20', [('DZ / DU', 57), ('EZ / DU', 56)]),
        ('Parallel', '2027-03-04', '2027-03-11', [('DZ / DU', 57), ('EZ / DU', 56)]),
        ('Slopestyle', '2027-03-12', '2027-03-21', [('DZ / DU', 142), ('EZ / DU', 140)]),
        ('Snowboard Cross', '2027-03-16', '2027-03-22', [('DZ / DU', 60), ('EZ / DU', 59)]),
        ('Ski Cross', '2027-03-09', '2027-03-15', [('DZ / DU', 54), ('EZ / DU', 53)]),
    ]

    changed = False

    room_type_map = {room_type.name: room_type for room_type in RoomType.query.all()}
    for name, max_persons in room_types_seed:
        if name not in room_type_map:
            room_type = RoomType(name=name, max_persons=max_persons)
            db.session.add(room_type)
            db.session.flush()
            room_type_map[name] = room_type
            changed = True

    hotel_map = {hotel.name: hotel for hotel in event_query(Hotel).all()}
    inventory_keys = {
        (inv.hotel_id, inv.room_type_id, inv.available_from, inv.available_until, inv.room_count)
        for inv in event_query(HotelRoomInventory).all()
    }

    for hotel_name, location, region, room_type_name, date_from, date_to, room_count, has_hp, has_sr in hotels_seed:
        hotel = hotel_map.get(hotel_name)
        if hotel is None:
            hotel = Hotel(name=hotel_name, location=location, region=region)
            db.session.add(hotel)
            db.session.flush()
            hotel_map[hotel_name] = hotel
            changed = True

        room_type = room_type_map.get(room_type_name)
        if room_type is None:
            continue

        key = (
            hotel.id,
            room_type.id,
            datetime.fromisoformat(date_from).date(),
            datetime.fromisoformat(date_to).date(),
            room_count,
        )
        if key in inventory_keys:
            continue

        db.session.add(HotelRoomInventory(
            hotel_id=hotel.id,
            room_type_id=room_type.id,
            available_from=key[2],
            available_until=key[3],
            room_count=room_count,
            has_half_board=has_hp,
            has_sr=has_sr,
        ))
        inventory_keys.add(key)
        changed = True

    event_map = {
        (event.discipline, event.start_date, event.end_date): event
        for event in event_query(AccommodationEvent).all()
    }
    existing_demands = {
        (demand.event_id, demand.room_type_id, demand.room_count)
        for demand in event_query(EventRoomDemand).all()
    }

    for discipline, start_date, end_date, demands in events_seed:
        event_key = (discipline, datetime.fromisoformat(start_date).date(), datetime.fromisoformat(end_date).date())
        event = event_map.get(event_key)
        if event is None:
            event = AccommodationEvent(discipline=discipline, start_date=event_key[1], end_date=event_key[2])
            db.session.add(event)
            db.session.flush()
            event_map[event_key] = event
            changed = True

        for room_type_name, room_count in demands:
            room_type = room_type_map.get(room_type_name)
            if room_type is None:
                continue
            demand_key = (event.id, room_type.id, room_count)
            if demand_key in existing_demands:
                continue
            db.session.add(EventRoomDemand(
                event_id=event.id,
                room_type_id=room_type.id,
                room_count=room_count,
            ))
            existing_demands.add(demand_key)
            changed = True

    if changed:
        db.session.commit()


def _normalize_gender(athlete):
    raw = (athlete.gender or athlete.for_gender or '').strip().lower()
    if raw in {'m', 'male', 'man', 'men', 'herr', 'herren'}:
        return 'male'
    if raw in {'f', 'female', 'woman', 'women', 'dame', 'damen'}:
        return 'female'
    return None


def _dates_overlap(start_a, end_a, start_b, end_b):
    return booking_intervals_overlap(start_a, end_a, start_b, end_b)


def _booking_error(reason_code, message, details=None):
    return jsonify({
        'error': 'VALIDATION_ERROR',
        'reasonCode': reason_code,
        'message': message,
        'details': details or {}
    }), 400


def _normalize_text(value):
    return (value or '').strip().lower()


def _room_type_label(name):
    value = _normalize_text(name)
    if 'single' in value or value.startswith('ez') or value.startswith('sr'):
        return 'single'
    if 'double' in value or value.startswith('dz'):
        return 'double'
    if 'app' in value:
        return 'appartment'
    if re.match(r'^[34]\s*bz\b', value):
        return 'multi'
    return value or 'unknown'


def _status_badges_for_athlete(athlete):
    badges = []
    if athlete.hasPendingRoomlistReview:
        badges.append('change-open')
    if athlete.changeTouchesAssignment:
        badges.append('assigned-change')
    if athlete.special_meal:
        badges.append('special-meal')
    if athlete.room_type and _room_type_label(athlete.room_type) == 'single':
        badges.append('single-request')
    return badges


def _has_pending_roomlist_review(athlete):
    return bool(
        athlete.roomlist_changed_at and (
            athlete.roomlist_change_acknowledged_at is None
            or athlete.roomlist_change_acknowledged_at < athlete.roomlist_changed_at
        )
    )


def _acknowledge_import_changes(athlete_ids):
    """Mark imported changes reviewed as part of an assignment save."""
    now = datetime.utcnow()
    for athlete in event_query(Athlete).filter(Athlete.id.in_(set(athlete_ids))).all():
        if _has_pending_roomlist_review(athlete):
            athlete.roomlist_change_acknowledged_at = now
            athlete.roomlist_change_acknowledged_summary = athlete.roomlist_change_summary


def _change_touches_assignment_for_athlete(athlete):
    return bool(_has_pending_roomlist_review(athlete) and event_query(RoomBookingOccupant).filter_by(athlete_id=athlete.id).first())


def _collect_booking_athlete_ids(booking):
    return sorted({occ.athlete_id for occ in (booking.occupants or []) if occ.athlete_id})


def _derive_assignment_warnings(athletes, room_type_name):
    warnings = []
    normalized_room_type = _room_type_label(room_type_name)
    occupant_count = len(athletes)
    if normalized_room_type == 'single' and occupant_count > 1:
        warnings.append({'code': 'OCCUPANCY_MISMATCH', 'level': 'error', 'message': 'Mehr als 1 Person in Single-Zimmer-Einheit'})
    if normalized_room_type == 'double' and occupant_count > 2:
        warnings.append({'code': 'OCCUPANCY_MISMATCH', 'level': 'error', 'message': 'Mehr als 2 Personen in Double-Zimmer-Einheit'})

    if len(athletes) == 2:
        if athletes[0].nation_code != athletes[1].nation_code:
            warnings.append({'code': 'NATION_MISMATCH', 'level': 'warning', 'message': 'Zimmerpartner haben unterschiedliche Nationen'})
        g1 = _normalize_gender(athletes[0])
        g2 = _normalize_gender(athletes[1])
        if not g1 or not g2:
            warnings.append({'code': 'GENDER_UNKNOWN', 'level': 'warning', 'message': 'Geschlecht eines Zimmerpartners ist unbekannt'})
        elif g1 != g2:
            warnings.append({'code': 'GENDER_MISMATCH', 'level': 'warning', 'message': 'Zimmerpartner haben unterschiedliches Geschlecht'})
    return warnings


def _calculate_unit_validation(unit, slot, existing_bookings):
    blocking_messages = []
    warning_messages = []
    unit_room_type = _room_type_label(unit['roomType'])
    slot_room_type = _room_type_label(slot['roomTypeName'])
    allowed_room_type_labels = unit.get('allowedRoomTypeLabels') or [unit_room_type]
    occupant_count = len(unit.get('occupants', []))

    if occupant_count <= 1 and slot['capacity'] < 1:
        blocking_messages.append('Zimmer hat keine Kapazität')
    elif occupant_count == 2 and slot['capacity'] < 2:
        blocking_messages.append('Zimmer passt nicht für DZ-Einheit')
    elif unit_room_type == 'appartment' and slot['capacity'] < max(1, occupant_count):
        blocking_messages.append('Zimmer passt nicht für Apartment-Einheit')

    from assignment_availability import (is_standard_multibed_room, shared_room_use,
        multibed_use_allowed, MULTIBED_USE_MISMATCH, MULTIBED_SINGLE_USE_NOTE)
    shared_multibed = is_standard_multibed_room(slot['capacity'], slot['roomTypeName'], slot.get('apartmentLayout'))
    if shared_multibed and occupant_count > slot['capacity']:
        blocking_messages.append(f"Nur {slot['capacity']} Plätze verfügbar")
    if shared_multibed:
        shared_use = all(shared_room_use(person.get('roomType') or unit['roomType'], person.get('single_room_status'))
                         for person in unit['occupants'])
        single_use = not shared_use and slot['capacity'] == 2 and occupant_count == 1
        if not multibed_use_allowed(slot['capacity'], occupant_count, shared_use=shared_use, counts_as_single=single_use):
            blocking_messages.append(MULTIBED_USE_MISMATCH)
        elif single_use:
            warning_messages.append(MULTIBED_SINGLE_USE_NOTE)
    if not shared_multibed and unit_room_type and slot_room_type and slot_room_type not in allowed_room_type_labels and not (unit_room_type == 'appartment' and slot_room_type == 'appartment'):
        blocking_messages.append(f'{unit["roomType"]} passt nicht auf {slot["roomTypeName"]}')

    if not slot['dateCoverage']['coversRequestedRange']:
        blocking_messages.append('Kontingent-Zeitraum deckt den gewünschten Aufenthalt nicht vollständig ab')

    for booking in existing_bookings:
        if booking.id == unit.get('assignedBookingId'):
            continue
        if str(booking.hotel_id) != str(slot['hotelId']) or str(booking.room_type_id) != str(slot['roomTypeId']):
            continue
        if _dates_overlap(
            booking.check_in_date,
            booking.check_out_date,
            datetime.fromisoformat(unit['checkInDate']).date() if unit.get('checkInDate') else None,
            datetime.fromisoformat(unit['checkOutDate']).date() if unit.get('checkOutDate') else None,
        ):
            blocking_messages.append(f'Zeitraum kollidiert mit bestehender Belegung {booking.check_in_date}–{booking.check_out_date}')
            break

    has_single_request = any(_room_type_label((occ.get('roomType') or unit['roomType'])) == 'single' for occ in unit['occupants'])
    if has_single_request and slot['capacity'] == 1:
        warning_messages.append('EZ-Wunsch prüfen / möglicher Aufpreis')

    status = 'valid'
    if blocking_messages:
        status = 'blocked'
    elif warning_messages:
        status = 'warning'

    return {
        'status': status,
        'messages': blocking_messages + warning_messages,
    }


def _planned_room_number(index):
    """Return the stable, user-facing identifier for an inventory room."""
    return f'Zimmer {index:02d}'


def _planned_room_key(room_number):
    """Match legacy Slot labels to their Zimmer successor during replanning."""
    match = re.fullmatch(r'(?:Slot|Zimmer)\s+(\d+)', (room_number or '').strip(), re.IGNORECASE)
    return _planned_room_number(int(match.group(1))) if match else None


def _inventory_room_number(inventory_id, index):
    # Store the inventory identity in the existing virtual room key (VARCHAR(20)).
    return f'K{inventory_id:x}-{index:x}'


def _inventory_room_coordinates(room_number):
    match = re.fullmatch(r'K([0-9a-f]{1,8})-([0-9a-f]{1,8})', room_number or '')
    return tuple(int(value, 16) for value in match.groups()) if match else (None, None)


def _build_virtual_slots(hotel, room_type, inventories, bookings):
    from assignment_availability import inventory_covers
    slots = []
    by_inventory = {}
    for inventory in sorted(inventories, key=lambda row: (row.available_from, row.available_until, row.id)):
        coverage = {'availableFrom': inventory.available_from.isoformat(),
                    'availableUntil': inventory.available_until.isoformat()}
        rows = [{
            'slotId': f'{hotel.id}:{room_type.id}:{inventory.id}:{index}',
            'inventoryId': str(inventory.id),
            'hotelId': str(hotel.id), 'hotelName': hotel.name,
            'roomTypeId': str(room_type.id), 'roomTypeName': room_type.name,
            'capacity': room_type.max_persons, 'slotIndex': index,
            'roomNumber': _inventory_room_number(inventory.id, index),
            'roomLabel': _planned_room_number(index),
            'inventoryRoomCount': inventory.room_count,
            'apartmentLayout': room_type.apartment_layout,
            'dateCoverage': {**coverage, 'coversRequestedRange': True, 'intervals': [coverage]},
            'bookings': [],
        } for index in range(1, inventory.room_count + 1)]
        by_inventory[inventory.id] = (inventory, rows)
        slots.extend(rows)

    def place(booking):
        inventory_id, index = _inventory_room_coordinates(booking.room_number)
        if inventory_id is not None:
            inventory, rows = by_inventory.get(inventory_id, (None, []))
            if 0 < index <= len(rows) and inventory_covers(inventory, booking.check_in_date, booking.check_out_date):
                return rows[index - 1]
            # A removed or modified contingent must never move a persisted virtual room.
            return None
        key = _planned_room_key(booking.room_number)
        preferred = int(key.split()[-1]) if key else None
        for inventory, rows in by_inventory.values():
            if not inventory_covers(inventory, booking.check_in_date, booking.check_out_date):
                continue
            ordered = ([rows[preferred - 1]] if preferred and preferred <= len(rows) else []) + rows
            for slot in ordered:
                if not any(_dates_overlap(b.check_in_date, b.check_out_date,
                                          booking.check_in_date, booking.check_out_date) for b in slot['bookings']):
                    return slot
        return None

    relevant = [b for b in bookings if b.hotel_id == hotel.id and b.room_type_id == room_type.id]
    # Place persisted virtual IDs first; use date coverage for legacy room numbers.
    for booking in sorted(relevant, key=lambda b: (_inventory_room_coordinates(b.room_number)[0] is None,
                                                   b.check_in_date or datetime.max.date(), b.id)):
        slot = place(booking)
        if slot is None:
            slot = {
                'slotId': f'{hotel.id}:{room_type.id}:legacy:{booking.id}', 'inventoryId': None,
                'hotelId': str(hotel.id), 'hotelName': hotel.name,
                'roomTypeId': str(room_type.id), 'roomTypeName': room_type.name,
                'capacity': room_type.max_persons, 'slotIndex': 0, 'roomNumber': booking.room_number,
                'inventoryRoomCount': 0, 'dateCoverage': {'coversRequestedRange': False, 'intervals': []},
                'bookings': [],
            }
            slots.append(slot)
        slot['bookings'].append(booking)
    return slots


def inventory_slot_guard(hotel, room_type, inventories, bookings, start, end, *, selected, room_number):
    from assignment_availability import inventory_guard, inventory_covers, NO_SINGLE_CONTINGENT
    candidates = [row for row in inventories if (selected is None or row.id == selected.id)
                  and inventory_covers(row, start, end)]
    if not candidates:
        return NO_SINGLE_CONTINGENT
    slots = _build_virtual_slots(hotel, room_type, inventories, bookings)
    historical = [booking for slot in slots if slot['inventoryId'] is None for booking in slot['bookings']]
    for inventory in candidates:
        rows = [slot for slot in slots if slot['inventoryId'] == str(inventory.id)]
        if inventory_guard([inventory], historical + [b for slot in rows for b in slot['bookings']], start, end):
            continue
        if selected and any(slot['roomNumber'] == room_number and any(
                _dates_overlap(b.check_in_date, b.check_out_date, start, end) for b in slot['bookings']) for slot in rows):
            return 'ROOM_BOOKING_OVERLAP', 'Zimmer ist im benötigten Zeitraum nicht verfügbar.'
        return None
    return 'KONTINGENT_EXCEEDED', 'Ausgewähltes Kontingent ist im benötigten Zeitraum belegt.'


def _find_booking_for_athlete(booking_map, athlete_id):
    bookings = booking_map.get(athlete_id) or []
    return bookings[0] if bookings else None


def _same_booking_for_all(bookings):
    filtered = [booking for booking in bookings if booking]
    if not filtered:
        return None
    first_id = filtered[0].id
    if all(booking.id == first_id for booking in filtered):
        return filtered[0]
    return None


def _room_category_label(room_type_name):
    normalized = _room_type_label(room_type_name)
    if normalized == 'single':
        return 'ez'
    if normalized == 'double':
        return 'dz'
    return normalized


def _build_partial_unit_variant(unit, occupant):
    return {
        **unit,
        'occupants': [occupant],
        'occupantCount': 1,
        'allowedRoomTypeLabels': ['single', 'double'],
        'roomType': occupant.get('roomType') or unit['roomType'],
        'roomTypeLabel': 'single',
    }


def _planning_competitions(athlete):
    from competitions import competition_athlete_family
    return [{'id': str(item.id), 'name': item.name, 'displayName': item.display_name,
             'sport': item.sport, 'family': competition_athlete_family(item)}
            for item in athlete.competitions]


def _build_room_booking_units(accommodation_decisions=None, *, open_accommodation=None, athlete_ids=None, hotel_ids=(), forecast_people=None):
    athletes_query = event_query(Athlete)
    if athlete_ids is not None:
        athletes_query = athletes_query.options(db.load_only(
            Athlete.id, Athlete.firstname, Athlete.lastname, Athlete.nation_code, Athlete.discipline,
            Athlete.gender, Athlete.room_type, Athlete.accommodation_requirement, Athlete.shared_with_name,
            Athlete.operative_stay_segments,
        ))
    if forecast_people is not None:
        athletes_query = athletes_query.options(db.selectinload(Athlete.competitions))
    athletes = athletes_query.order_by(
        Athlete.nation_code,
        Athlete.discipline,
        Athlete.gender,
        Athlete.room_type,
        Athlete.lastname,
        Athlete.firstname,
        Athlete.id,
    ).all()
    if forecast_people is not None:
        forecast_people.extend(athletes)
    if open_accommodation is not None:
        open_accommodation.extend({'personId': str(a.id), 'name': f'{a.firstname} {a.lastname}', 'nationCode': a.nation_code}
                                  for a in athletes if a.accommodation_requirement == 'UNRESOLVED')
    def normalized_name(value):
        return ' '.join((value or '').replace(',', ' ').strip().lower().split())

    def athlete_name_keys(athlete):
        return {
            normalized_name(f'{athlete.firstname} {athlete.lastname}'),
            normalized_name(f'{athlete.lastname} {athlete.firstname}'),
        }

    athletes_by_name_and_nation = {}
    athletes_by_name = {}
    for athlete in athletes:
        for name_key in athlete_name_keys(athlete):
            athletes_by_name_and_nation.setdefault((name_key, athlete.nation_code or ''), []).append(athlete)
            athletes_by_name.setdefault(name_key, []).append(athlete)

    def find_requested_partner(athlete):
        if athlete.operative_stay_segments or _normalize_text(athlete.room_type) == 'double alone':
            return None
        requested_name = normalized_name(athlete.shared_with_name)
        if not requested_name:
            return None
        same_nation = athletes_by_name_and_nation.get((requested_name, athlete.nation_code or ''), [])
        candidates = same_nation or athletes_by_name.get(requested_name, [])
        candidates = [candidate for candidate in candidates if candidate.id != athlete.id]
        if (len(candidates) == 1 and not candidates[0].operative_stay_segments
                and _normalize_text(candidates[0].room_type) != 'double alone'):
            return candidates[0]
        return None

    all_athletes = athletes
    athletes = [a for a in athletes if a.accommodation_requirement not in NO_BOOKABLE_DEMAND]
    athletes_by_name_and_nation = {k: [a for a in values if a.accommodation_requirement not in NO_BOOKABLE_DEMAND] for k, values in athletes_by_name_and_nation.items()}
    athletes_by_name = {k: [a for a in values if a.accommodation_requirement not in NO_BOOKABLE_DEMAND] for k, values in athletes_by_name.items()}
    consumed_ids = set()
    projected_groups = []
    for athlete in athletes:
        if athlete.id in consumed_ids:
            continue
        occupants = [athlete]
        partner = find_requested_partner(athlete)
        if partner and partner.id not in consumed_ids:
            occupants.append(partner)
            consumed_ids.add(partner.id)
        consumed_ids.add(athlete.id)
        projected_groups.append(occupants)

    booking_query = event_query(RoomBooking).options(
        db.joinedload(RoomBooking.occupants).joinedload(RoomBookingOccupant.athlete),
        db.joinedload(RoomBooking.hotel), db.joinedload(RoomBooking.room_type))
    if athlete_ids is not None:
        projected_groups = [group for group in projected_groups if any(a.id in athlete_ids for a in group)]
        projected_ids = {a.id for group in projected_groups for a in group}
        booking_query = booking_query.filter(or_(RoomBooking.hotel_id.in_(hotel_ids),
            RoomBooking.occupants.any(RoomBookingOccupant.athlete_id.in_(projected_ids))))
        bookings = booking_query.all()
        affected_people = projected_ids | {occ.athlete_id for booking in bookings for occ in booking.occupants
                                          if booking.hotel_id in hotel_ids}
        loaded = {a.id: a for a in event_query(Athlete).filter(Athlete.id.in_(affected_people))
                  .options(db.selectinload(Athlete.competitions)).all()}
        projected_groups = [[loaded[a.id] for a in group] for group in projected_groups]
        decision_people = loaded.values()
    else:
        bookings = booking_query.all()
        decision_people = all_athletes
    if accommodation_decisions is not None:
        from routes.athletes import fis_accommodation_decisions
        accommodation_decisions.update(fis_accommodation_decisions(decision_people))
    booking_index = {}
    athlete_booking_index = {}
    for booking in bookings:
        from accommodation_scope import validate_serialized_ownership
        validate_serialized_ownership(booking)
        booking_index[tuple(_collect_booking_athlete_ids(booking))] = booking
        for occupant in booking.occupants or []:
            athlete_booking_index.setdefault(occupant.athlete_id, []).append(booking)


    units = []
    for unit_athletes in projected_groups:
        athlete_ids = sorted(athlete.id for athlete in unit_athletes)
        room_type = next((athlete.room_type for athlete in unit_athletes if athlete.room_type), 'unknown')
        check_in_date = min((athlete.arrival_date for athlete in unit_athletes if athlete.arrival_date), default=None)
        check_out_date = max((athlete.departure_date for athlete in unit_athletes if athlete.departure_date), default=None)
        identity = '|'.join([
            ','.join(str(athlete_id) for athlete_id in athlete_ids),
            _room_type_label(room_type),
            check_in_date.isoformat() if check_in_date else '',
            check_out_date.isoformat() if check_out_date else '',
        ])
        unit_id = f'athlete-unit-{hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]}'
        linked_booking = booking_index.get(tuple(athlete_ids))
        occupants = []
        athlete_level_bookings = []
        for athlete in unit_athletes:
            pending_review = _has_pending_roomlist_review(athlete)
            athlete_booking = _find_booking_for_athlete(athlete_booking_index, athlete.id)
            # athlete_booking was populated from the eagerly loaded booking set above;
            # reusing it avoids one existence query per athlete.
            assigned_change = bool(pending_review and athlete_booking)
            athlete_level_bookings.append(athlete_booking)
            occupants.append({
                'athleteId': str(athlete.id),
                'name': f'{athlete.firstname} {athlete.lastname}'.strip(),
                'firstname': athlete.firstname,
                'lastname': athlete.lastname,
                'nationCode': athlete.nation_code,
                'discipline': athlete.discipline,
                'quotaDisciplines': quota_disciplines(athlete.competitions),
                'competitions': _planning_competitions(athlete),
                'approvedQuotaDisciplines': approved_quota_disciplines(athlete),
                'approvedQuotaContexts': approved_quota_contexts(athlete),
                'gender': normalize_gender(athlete.gender),
                **rate_projection(athlete),
                **requirement_projection(athlete),
                **((accommodation_decisions or {}).get(athlete.id, {})),
                'function': athlete.function,
                'specialMeal': athlete.special_meal,
                'roomType': athlete.room_type,
                'operativeStaySegments': athlete.operative_stay_segments or [],
                'arrivalDate': athlete.arrival_date.isoformat() if athlete.arrival_date else None,
                'departureDate': athlete.departure_date.isoformat() if athlete.departure_date else None,
                'importChangeTypes': json.loads(athlete.import_change_types_json) if athlete.import_change_types_json else [],
                'importChangeDetails': json.loads(athlete.import_change_details_json) if athlete.import_change_details_json else [],
                'statusBadges': _status_badges_for_athlete(type('A', (), {
                    'hasPendingRoomlistReview': pending_review,
                    'changeTouchesAssignment': assigned_change,
                    'special_meal': athlete.special_meal,
                    'room_type': athlete.room_type,
                })()),
                'single_room_status': athlete.single_room_status or 'NONE',
                'singleRoomQuotaExemptReason': athlete.single_room_quota_exempt_reason,
                'single_room_decision_id': str(athlete.single_room_decision_id) if athlete.single_room_decision_id else None,
                'hasPendingReview': assigned_change,
                'changeTouchesAssignment': assigned_change,
                'isAssigned': bool(athlete_booking),
                'accommodationCoverage': athlete_accommodation_coverage(athlete, athlete_booking_index.get(athlete.id, [])),
                'assignedBookingId': str(athlete_booking.id) if athlete_booking else None,
                'assignedHotelId': str(athlete_booking.hotel_id) if athlete_booking else None,
                'assignedHotelName': athlete_booking.hotel.name if athlete_booking and athlete_booking.hotel else None,
                'assignedRoomTypeId': str(athlete_booking.room_type_id) if athlete_booking else None,
                'assignedRoomNumber': athlete_booking.room_number if athlete_booking else None,
                'countsAsSingle': athlete_booking.effective_counts_as_single if athlete_booking else False,
            })

        warnings = _derive_assignment_warnings(unit_athletes, room_type)
        shared_booking = linked_booking or _same_booking_for_all(athlete_level_bookings)
        has_any_assigned = any(booking is not None for booking in athlete_level_bookings)
        is_fully_assigned = all(booking is not None for booking in athlete_level_bookings) if athlete_level_bookings else False
        units.append({
            'unitId': unit_id,
            'sourceRowKey': unit_id,
            'nationCode': unit_athletes[0].nation_code if unit_athletes else '',
            'occupants': occupants,
            'roomType': room_type,
            'roomTypeLabel': _room_type_label(room_type),
            'roomCategoryLabel': _room_category_label(room_type),
            'occupantCount': len(occupants),
            'checkInDate': check_in_date.isoformat() if check_in_date else None,
            'checkOutDate': check_out_date.isoformat() if check_out_date else None,
            'specialMealFlags': [occ['specialMeal'] for occ in occupants if occ.get('specialMeal')],
            'statusBadges': sorted({badge for occ in occupants for badge in occ.get('statusBadges', [])}),
            'assignmentWarnings': warnings,
            'assignedBookingId': str(shared_booking.id) if shared_booking and is_fully_assigned else None,
            'assignedHotelId': str(shared_booking.hotel_id) if shared_booking and is_fully_assigned else None,
            'assignedHotelName': shared_booking.hotel.name if shared_booking and shared_booking.hotel and is_fully_assigned else None,
            'assignedRoomTypeId': str(shared_booking.room_type_id) if shared_booking and is_fully_assigned else None,
            'assignedRoomNumber': shared_booking.room_number if shared_booking and is_fully_assigned else None,
            'hasAnyAssigned': has_any_assigned,
            'isFullyAssigned': is_fully_assigned,
            'allowedRoomTypeLabels': ['single', 'double'] if len(occupants) == 1 and _normalize_text(room_type) != 'double alone' else [_room_type_label(room_type)],
        })
    return units, bookings


def _build_unit_validations(unit, hotel_sections, bookings_by_slot):
    validations = []
    for hotel_section in hotel_sections:
        for slot in hotel_section['slots']:
            slot_copy = dict(slot)
            covers_requested_range = slot['inventoryId'] is not None
            date_coverage = slot['dateCoverage']
            if (date_coverage['availableFrom'] and date_coverage['availableUntil']
                    and unit.get('checkInDate') and unit.get('checkOutDate')):
                covers_requested_range = (
                    date_coverage['availableFrom'] <= unit['checkInDate']
                    and date_coverage['availableUntil'] >= unit['checkOutDate'])
            slot_copy['dateCoverage'] = dict(date_coverage)
            slot_copy['dateCoverage']['coversRequestedRange'] = covers_requested_range
            relevant_bookings = [bookings_by_slot[row['bookingId']] for row in slot['bookings']]
            validations.append({
                'slotId': slot['slotId'],
                **_calculate_unit_validation(unit, slot_copy, relevant_bookings),
            })
    return validations


def _build_assignment_planning_view(validation_keys=None, assignment_interval=None, *, athlete_ids=None, hotel_ids=()):
    with _assignment_phase('assignment'):
        accommodation_decisions = {}
        open_accommodation = []
        forecast_people = [] if athlete_ids is None else None
        units, bookings = _build_room_booking_units(accommodation_decisions,
            open_accommodation=open_accommodation if athlete_ids is None else None, athlete_ids=athlete_ids, hotel_ids=hotel_ids,
            forecast_people=forecast_people)
    rooms_started = time.perf_counter()
    hotel_query = event_query(Hotel).options(db.joinedload(Hotel.room_inventories).joinedload(HotelRoomInventory.room_type))
    hotels = hotel_query.all() if athlete_ids is None else hotel_query.filter(Hotel.id.in_(hotel_ids)).all()

    all_dates = []
    for unit in units:
        if unit.get('checkInDate'):
            all_dates.append(datetime.fromisoformat(unit['checkInDate']).date())
        if unit.get('checkOutDate'):
            all_dates.append(datetime.fromisoformat(unit['checkOutDate']).date())
    for booking in bookings:
        if booking.check_in_date:
            all_dates.append(booking.check_in_date)
        if booking.check_out_date:
            all_dates.append(booking.check_out_date)
    timeline_start = min(all_dates).isoformat() if all_dates else None
    timeline_end = max(all_dates).isoformat() if all_dates else None

    bookings_by_hotel_room_type = {}
    bookings_by_hotel = {}
    bookings_by_slot = {str(booking.id): booking for booking in bookings}
    for booking in bookings:
        hotel_room_type_key = (booking.hotel_id, booking.room_type_id)
        bookings_by_hotel_room_type.setdefault(hotel_room_type_key, []).append(booking)
        bookings_by_hotel.setdefault(booking.hotel_id, []).append(booking)

    hotel_sections = []
    for hotel in hotels:
        by_room_type = {}
        for inventory in ([] if hotel.accommodation_type == 'EXTERNAL' else hotel.room_inventories or []):
            by_room_type.setdefault(inventory.room_type_id, {'roomType': inventory.room_type, 'inventories': []})
            by_room_type[inventory.room_type_id]['inventories'].append(inventory)

        hotel_bookings = bookings_by_hotel.get(hotel.id, [])
        for booking in hotel_bookings:
            if booking.room_type and hotel.accommodation_type != 'EXTERNAL':
                by_room_type.setdefault(booking.room_type_id, {'roomType': booking.room_type, 'inventories': []})

        slots = []
        for room_type_id, payload in by_room_type.items():
            relevant_bookings = bookings_by_hotel_room_type.get((hotel.id, room_type_id), [])
            slots.extend(_build_virtual_slots(hotel, payload['roomType'], payload['inventories'], relevant_bookings))

        hotel_sections.append({
            'hotelId': str(hotel.id),
            'hotelName': hotel.name,
            'accommodationType': hotel.accommodation_type,
            'externalBookings': [booking.to_dict(accommodation_decisions=accommodation_decisions) for booking in hotel_bookings] if hotel.accommodation_type == 'EXTERNAL' else [],
            'location': hotel.location,
            'region': hotel.region,
            'comment': hotel.comment,
            'inventoryComments': [
                {'id': str(inv.id), 'roomTypeId': str(inv.room_type_id),
                 'availableFrom': inv.available_from.isoformat(),
                 'availableUntil': inv.available_until.isoformat(), 'comment': inv.comment}
                for inv in sorted(hotel.room_inventories or [], key=lambda row: row.id)
                if inv.comment and inv.comment.strip()
            ],
            'slots': [
                {
                    **slot,
                    'bookings': [
                        {
                            'bookingId': str(booking.id),
                            'bedroomIndex': booking.bedroom_index, 'apartmentException': booking.apartment_exception,
                            'sourceRoomNumber': booking.room_number,
                            'roomNumber': _planned_room_key(booking.room_number) or booking.room_number,
                            'hotelId': str(booking.hotel_id),
                            'roomTypeId': str(booking.room_type_id),
                            'checkInDate': booking.check_in_date.isoformat() if booking.check_in_date else None,
                            'checkOutDate': booking.check_out_date.isoformat() if booking.check_out_date else None,
                            'countsAsSingle': booking.effective_counts_as_single,
                            'capacity': (slot['apartmentLayout']['bedrooms'][booking.bedroom_index - 1]
                                         if booking.bedroom_index and slot.get('apartmentLayout') else slot['capacity']),
                            'occupants': [
                                {
                                    'athleteId': str(occ.athlete.id),
                                    'name': f'{occ.athlete.firstname} {occ.athlete.lastname}'.strip(),
                                    'nationCode': occ.athlete.nation_code,
                                    'firstname': occ.athlete.firstname,
                                    'lastname': occ.athlete.lastname,
                                    'discipline': occ.athlete.discipline,
                                    'quotaDisciplines': quota_disciplines(occ.athlete.competitions),
                                    'competitions': _planning_competitions(occ.athlete),
                                    'approvedQuotaDisciplines': approved_quota_disciplines(occ.athlete),
                                    'approvedQuotaContexts': approved_quota_contexts(occ.athlete),
                                    'gender': normalize_gender(occ.athlete.gender),
                                    **rate_projection(occ.athlete),
                                    **requirement_projection(occ.athlete),
                                    **accommodation_decisions.get(occ.athlete.id, {}),
                                    'function': occ.athlete.function,
                                    'arrivalDate': occ.athlete.arrival_date.isoformat() if occ.athlete.arrival_date else None,
                                    'departureDate': occ.athlete.departure_date.isoformat() if occ.athlete.departure_date else None,
                                    'hasPendingReview': _has_pending_roomlist_review(occ.athlete) or occ.athlete.accommodation_requirement in NO_BOOKABLE_DEMAND,
                                    'importChangeTypes': json.loads(occ.athlete.import_change_types_json) if occ.athlete.import_change_types_json else [],
                                    'importChangeDetails': json.loads(occ.athlete.import_change_details_json) if occ.athlete.import_change_details_json else [],
                                    'single_room_status': occ.athlete.single_room_status or 'NONE',
                                    'singleRoomQuotaExemptReason': occ.athlete.single_room_quota_exempt_reason,
                                    'single_room_decision_id': str(occ.athlete.single_room_decision_id) if occ.athlete.single_room_decision_id else None,
                                }
                                for occ in (booking.occupants or []) if occ.athlete
                            ],
                        }
                        for booking in slot['bookings']
                    ],
                }
                for slot in slots
            ],
        })
    if hasattr(g, 'assignment_perf'):
        g.assignment_perf['rooms'] = (time.perf_counter() - rooms_started) * 1000

    unassigned_units = []
    assigned_units = []
    validation_by_unit = {}
    for unit in units:
        unit_key = unit['unitId']
        validation_unit = {**unit, **(assignment_interval or {})}
        if assignment_interval:
            validation_unit['assignedBookingId'] = None
        if validation_keys is None or unit_key in validation_keys:
            validation_by_unit[unit_key] = _build_unit_validations(
                validation_unit, hotel_sections, bookings_by_slot)

        for occupant in unit.get('occupants', []):
            partial_key = f"{unit_key}:athlete:{occupant['athleteId']}"
            if validation_keys is None or partial_key in validation_keys:
                partial_unit = _build_partial_unit_variant(validation_unit, occupant)
                validation_by_unit[partial_key] = _build_unit_validations(
                    partial_unit, hotel_sections, bookings_by_slot)

        if unit.get('isFullyAssigned'):
            assigned_units.append(unit)
        else:
            unassigned_units.append(unit)

    if athlete_ids is not None:
        return {'units': {'unassigned': unassigned_units, 'assigned': assigned_units}, 'hotels': hotel_sections}

    from arrival_planning import project,operative_projection
    with _assignment_phase('forecast'):
        booked_ids = {occupant.athlete_id for booking in bookings for occupant in booking.occupants}
        athlete_planning = operative_projection(project(people_override=forecast_people, booked_person_ids=booked_ids))
    provisional=set(athlete_planning['provisionalPersonIds'])
    world_champions=set(athlete_planning['worldChampionPersonIds'])
    for unit in unassigned_units+assigned_units:
        for person in unit['occupants']:
            person['provisionalAccommodation']=person['athleteId'] in provisional
            person['provisionalWorldChampion']=person['athleteId'] in world_champions
    return {
        'athletePlanning':athlete_planning,
        'openAccommodation': open_accommodation,
        'timeline': {
            'startDate': timeline_start,
            'endDate': timeline_end,
        },
        'units': {
            'unassigned': unassigned_units,
            'assigned': assigned_units,
        },
        'hotels': hotel_sections,
        'validationByUnit': validation_by_unit,
    }


def _validate_booking_payload(data, existing_booking=None, person_booking_exclusion_id=None, legacy_apartment_slots=None, join_period=None):
    if existing_booking is not None:
        require_event_object(existing_booking)
    athlete_ids = data.get('athleteIds', [])
    if not isinstance(athlete_ids, list) or len(athlete_ids) < 1 or len(athlete_ids) > 4:
        return None, None, _booking_error('INVALID_OCCUPANTS', 'athleteIds must include between 1 and 4 athlete IDs')

    hotel_id = int(data['hotelId'])
    hotel = event_get(Hotel, hotel_id, required=True)
    external = hotel.accommodation_type == 'EXTERNAL'
    room_type_id = int(data['roomTypeId']) if data.get('roomTypeId') else None
    room_type = RoomType.query.get_or_404(room_type_id) if room_type_id else None
    if not external and not room_type:
        return None, None, _booking_error('ROOM_TYPE_REQUIRED', 'Standard accommodation requires a room type')

    unique_athlete_ids = []
    for athlete_id in athlete_ids:
        int_id = int(athlete_id)
        if int_id not in unique_athlete_ids:
            unique_athlete_ids.append(int_id)

    layout = room_type.apartment_layout if room_type and not external else None
    bedroom = data.get('bedroomIndex')
    exception = None
    if bedroom is not None and not layout:
        return None, None, _booking_error('APARTMENT_LAYOUT_REQUIRED', 'Für diesen Zimmertyp ist kein Schlafraum bestätigt.')
    if not external and not layout and len(unique_athlete_ids) > room_type.max_persons:
        return None, None, _booking_error('CAPACITY_EXCEEDED', f'Room type max occupancy is {room_type.max_persons}')

    if (existing_booking and not external and existing_booking.counts_as_single
            and data.get('countsAsSingle', True)
            and not set(unique_athlete_ids).issubset({o.athlete_id for o in existing_booking.occupants})):
        return None, None, _booking_error('ROOM_SINGLE_USE', 'Zimmer ist durch EZ-Nutzung gesperrt.')

    athletes = event_query(Athlete).filter(Athlete.id.in_(unique_athlete_ids)).all()
    if len(athletes) != len(unique_athlete_ids):
        return None, None, _booking_error('ATHLETE_NOT_FOUND', 'One or more athletes not found')

    from accommodation_split import SplitError
    try:
        if legacy_apartment_slots is None:
            for person in athletes:
                require_assignable(person)
    except SplitError as error:
        return None, None, _booking_error(error.code, error.message)
    if external:
        from external_accommodation import ensure_external_create_allowed
        from accommodation_split import SplitError
        try:
            ensure_external_create_allowed(unique_athlete_ids,
                person_booking_exclusion_id or (existing_booking.id if existing_booking else None))
        except SplitError as error:
            return None, None, _booking_error(error.code, error.message)

    try:
        check_in_date = datetime.fromisoformat(data['checkInDate']).date() if data.get('checkInDate') else None
        check_out_date = datetime.fromisoformat(data['checkOutDate']).date() if data.get('checkOutDate') else None
    except (ValueError, TypeError):
        return None, None, _booking_error('INVALID_DATES', 'Booking dates must be valid ISO dates')
    if not check_in_date or not check_out_date:
        return None, None, _booking_error('MISSING_DATES', 'Booking requires check-in and check-out dates')
    if check_in_date >= check_out_date:
        return None, None, _booking_error('INVALID_DATES', 'Check-in must be before check-out')

    from accommodation_coverage import operative_stay_segment
    if any(person.operative_stay_segments and not operative_stay_segment(person, check_in_date, check_out_date)
           for person in athletes):
        return None, None, _booking_error('SEGMENT_OUTSIDE_PERSON_STAY',
            'Zuweisung muss innerhalb eines bestätigten Aufenthaltsabschnitts liegen.')

    if not external and (existing_booking is None or existing_booking.room_type_id != room_type_id):
        from assignment_availability import (is_standard_multibed_room, multibed_use_allowed, shared_room_use,
                                             MULTIBED_USE_MISMATCH)
        if is_standard_multibed_room(room_type.max_persons, room_type.name, layout):
            shared_use = all(shared_room_use(
                (operative_stay_segment(person, check_in_date, check_out_date) or {}).get('roomType', person.room_type),
                person.single_room_status) for person in athletes)
            if not multibed_use_allowed(room_type.max_persons, len(athletes), shared_use=shared_use,
                                        counts_as_single=bool(data.get('countsAsSingle'))):
                return None, None, _booking_error('ROOM_USE_MISMATCH', MULTIBED_USE_MISMATCH)

    # Exclude only the booking being edited/moved, never another segment.
    person_bookings = event_query(RoomBooking).join(RoomBookingOccupant).filter(
        RoomBookingOccupant.athlete_id.in_(unique_athlete_ids),
        RoomBooking.check_in_date < check_out_date,
        RoomBooking.check_out_date > check_in_date)
    person_exclusion = person_booking_exclusion_id or (existing_booking.id if existing_booking else None)
    if person_exclusion:
        person_bookings = person_bookings.filter(RoomBooking.id != person_exclusion)
    if person_bookings.first():
        return None, None, _booking_error('PERSON_BOOKING_OVERLAP',
            'Der gewählte Zeitraum überschneidet sich mit einer bestehenden Zuweisung. Bitte zuerst die betroffene Zuweisung anpassen oder entfernen.'
            if external else 'Person already has accommodation during this period')

    if not external:
        from assignment_availability import inventory_guard
        room_start, room_end = join_period or (check_in_date, check_out_date)
        inventories = event_query(HotelRoomInventory).filter_by(hotel_id=hotel_id, room_type_id=room_type_id).all()
        query = event_query(RoomBooking).filter_by(hotel_id=hotel_id, room_type_id=room_type_id)
        if existing_booking:
            query = query.filter(RoomBooking.id != existing_booking.id)
        other_bookings = query.all()
        selected_id, selected_index = _inventory_room_coordinates(data.get('roomNumber'))
        explicit_id = data.get('inventoryId')
        if explicit_id is not None and str(selected_id) != str(explicit_id):
            return None, None, _booking_error('INVALID_INVENTORY', 'Zimmer gehört nicht zum ausgewählten Kontingent.')
        if selected_id is not None:
            selected = next((row for row in inventories if row.id == selected_id), None)
            if not selected or not 0 < selected_index <= selected.room_count:
                return None, None, _booking_error('INVALID_INVENTORY', 'Ausgewähltes Kontingent oder Zimmer ist nicht mehr verfügbar.')
        else:
            selected = None
        same_apartment = []
        if layout:
            if selected is None:
                return None, None, _booking_error('APARTMENT_SLOT_REQUIRED', 'Bitte ein konkretes Apartmentkontingent und einen Schlafraum wählen.')
            from apartment_occupancy import evaluate, exception_evidence
            unequal_join = (join_period is not None
                            and (existing_booking.check_in_date, existing_booking.check_out_date)
                            != (check_in_date, check_out_date))
            slot_bookings = [*other_bookings, existing_booking] if unequal_join else other_bookings
            slots = (legacy_apartment_slots if legacy_apartment_slots is not None else
                     _build_virtual_slots(hotel, room_type, inventories, slot_bookings))
            same_apartment = next(([row for row in slot['bookings']
                                    if not existing_booking or row.id != existing_booking.id]
                for slot in slots if slot['roomNumber'] == data.get('roomNumber')
                and slot['inventoryId'] == str(selected.id)), [])
            occupant_count = len(unique_athlete_ids)
            if unequal_join:
                # The existing occupants have their own stay. Count them for the
                # shared bedroom without validating them against the newcomer's dates.
                occupant_count += len(existing_booking.occupants)
            hard_failure, rules = evaluate(layout, room_type.max_persons, bedroom, occupant_count,
                                           same_apartment, room_start, room_end)
            if hard_failure:
                return None, None, _booking_error('APARTMENT_PHYSICAL_LIMIT', hard_failure)
            reason = data.get('apartmentExceptionReason')
            if rules:
                user = current_user()
                if data.get('confirmApartmentException') is not True or not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 1000 or not user:
                    return None, None, _booking_error('APARTMENT_EXCEPTION_REQUIRED',
                        'Reguläre Apartmentgrenze überschritten (' + ', '.join(rules) + '). Ausnahme bestätigen und begründen.')
                accepted = data.get('acceptedApartmentRules')
                if accepted is not None and accepted != rules:
                    return None, None, _booking_error('APARTMENT_EXCEPTION_CHANGED',
                        'Die betroffenen Apartmentregeln haben sich geändert. Ausnahme erneut prüfen.')
                exception = exception_evidence(rules, reason.strip(), user, selected.id, data['roomNumber'],
                                               bedroom, check_in_date, check_out_date)
        # An already occupied apartment still consumes exactly one physical slot.
        capacity_bookings = [row for row in other_bookings if row not in same_apartment]
        if join_period is not None and not layout:
            from assignment_availability import standard_join_inventory_guard
            slots = _build_virtual_slots(hotel, room_type, inventories, [*other_bookings, existing_booking])
            target_slot = next(slot for slot in slots if existing_booking in slot['bookings'])
            target_inventory = next((row for row in inventories if str(row.id) == target_slot['inventoryId']), None)
            assigned = [booking for slot in slots if slot['inventoryId'] in (None, target_slot['inventoryId'])
                        for booking in slot['bookings'] if booking != existing_booking]
            room_key = _planned_room_key(existing_booking.room_number) or existing_booking.room_number
            same_room = [booking for booking in other_bookings if booking in target_slot['bookings']
                         or (_planned_room_key(booking.room_number) or booking.room_number) == room_key]
            failure = standard_join_inventory_guard(inventories, target_inventory, capacity_bookings,
                room_start, room_end, assigned_rows=assigned, same_room=same_room)
        else:
            failure = inventory_guard(inventories, capacity_bookings, room_start, room_end)
        if not failure:
            if layout:
                # Reuse the projection with the occupied apartment still present. Removing
                # it before projecting would move an unrelated legacy booking into the target.
                selected_rows = [row for slot in slots
                                 if slot['inventoryId'] in (None, str(selected.id))
                                 for row in slot['bookings'] if row in capacity_bookings]
                failure = inventory_guard([selected], selected_rows, room_start, room_end)
            elif join_period is None:
                failure = inventory_slot_guard(hotel, room_type, inventories, capacity_bookings, room_start, room_end,
                                               selected=selected, room_number=data.get('roomNumber'))
        if failure:
            return None, None, _booking_error(*failure)
        if not layout and data.get('roomNumber') and any(
            (_planned_room_key(b.room_number) or b.room_number) == (_planned_room_key(data['roomNumber']) or data['roomNumber'])
            and _dates_overlap(b.check_in_date,b.check_out_date,room_start,room_end)
            for b in other_bookings):
            return None, None, _booking_error('ROOM_BOOKING_OVERLAP', 'Zimmer ist im benötigten Zeitraum nicht verfügbar.')

    counts_as_single = bool(data.get('countsAsSingle', existing_booking.counts_as_single if existing_booking else False))
    if layout:
        counts_as_single = len(unique_athlete_ids) == 1 and (room_type.bedroom_capacity(bedroom) == 1 or counts_as_single)
    elif not external and room_type.max_persons == 2 and len(unique_athlete_ids) == 2:
        counts_as_single = False
    return {
        'hotel_id': hotel_id,
        'room_type_id': room_type_id,
        'room_number': data.get('roomNumber'),
        'bedroom_index': bedroom,
        'apartment_exception': exception,
        'check_in_date': check_in_date,
        'check_out_date': check_out_date,
        'athlete_ids': unique_athlete_ids,
        'counts_as_single': counts_as_single,
    }, room_type, None


def _initialize_new_booking_counts_as_single(data, *, people=None):
    """Default only NEW bookings; explicit flags and saved overrides always win."""
    if 'countsAsSingle' in data:
        return data
    from accommodation_defaults import default_counts_as_single
    athlete_ids = {int(athlete_id) for athlete_id in data.get('athleteIds', [])}
    if people is None:
        people = event_query(Athlete).filter(Athlete.id.in_(athlete_ids)).all()
    hotel = event_get(Hotel, int(data['hotelId'])) if data.get('hotelId') else None
    room_type = db.session.get(RoomType, int(data['roomTypeId'])) if data.get('roomTypeId') else None
    capacity = room_type.max_persons if room_type and not (hotel and hotel.accommodation_type == 'EXTERNAL') else None
    if room_type and data.get('bedroomIndex') is not None:
        capacity = room_type.bedroom_capacity(data['bedroomIndex'])
    from accommodation_coverage import operative_stay_segment
    try:
        start, end = [date.fromisoformat(data[key]) for key in ('checkInDate', 'checkOutDate')]
    except (KeyError, TypeError, ValueError):
        start = end = None
    from assignment_availability import is_standard_multibed_room, shared_room_use
    requests = [(((operative_stay_segment(person, start, end) if start and end else None) or {})
                 .get('roomType', person.room_type), person.single_room_status) for person in people]
    initialized = dict(data)
    initialized['countsAsSingle'] = default_counts_as_single(capacity, len(athlete_ids),
        single_request=any(_room_type_label(room) == 'single' for room, _ in requests),
        approved_extra=any(status == 'APPROVED_EXTRA' for _, status in requests))
    if (room_type and capacity == 2 and len(athlete_ids) == 1
            and is_standard_multibed_room(capacity, room_type.name, room_type.apartment_layout)):
        initialized['countsAsSingle'] = any(not shared_room_use(room, status) for room, status in requests)
    return initialized


def _save_booking_from_payload(payload, existing_booking=None, commit=True):
    if existing_booking is not None:
        require_event_object(existing_booking)
    if existing_booking is None:
        booking = RoomBooking(
            event_id=accommodation_event_id(),
            created_by=payload.get('created_by'),
            hotel_id=payload['hotel_id'],
            room_type_id=payload['room_type_id'],
            room_number=payload['room_number'],
            bedroom_index=payload.get('bedroom_index'),
            apartment_exception=payload.get('apartment_exception'),
            check_in_date=payload['check_in_date'],
            check_out_date=payload['check_out_date'],
            counts_as_single=payload.get('counts_as_single', False),
        )
        db.session.add(booking)
        db.session.flush()
    else:
        booking = existing_booking
        booking.hotel_id = payload['hotel_id']
        booking.room_type_id = payload['room_type_id']
        booking.room_number = payload['room_number']
        booking.bedroom_index = payload.get('bedroom_index')
        booking.apartment_exception = payload.get('apartment_exception')
        booking.check_in_date = payload['check_in_date']
        booking.check_out_date = payload['check_out_date']
        booking.counts_as_single = payload.get('counts_as_single', False)
        event_query(RoomBookingOccupant).filter_by(room_booking_id=booking.id).delete()

    for athlete_id in payload['athlete_ids']:
        db.session.add(RoomBookingOccupant(room_booking_id=booking.id, athlete_id=athlete_id))
    db.session.flush()
    _acknowledge_import_changes(payload['athlete_ids'])
    from apartment_occupancy import audit_exception
    audit_exception(booking)
    if commit:
        db.session.commit()
    else:
        db.session.flush()
    return booking


def _detach_athletes_from_existing_bookings(athlete_ids, exclude_booking_id=None):
    for athlete_id in athlete_ids:
        memberships = event_query(RoomBookingOccupant).filter_by(athlete_id=athlete_id).all()
        for membership in memberships:
            booking = membership.room_booking
            if not booking:
                continue
            if exclude_booking_id and booking.id == exclude_booking_id:
                continue
            db.session.delete(membership)
            db.session.flush()
            remaining = event_query(RoomBookingOccupant).filter_by(room_booking_id=booking.id).count()
            if remaining == 0:
                db.session.delete(booking)
    # The caller saves and commits the entire replacement operation atomically.
    db.session.flush()


def _build_official_quota_usage_rows(nation_code=None, discipline=None, gender=None, *, include_unallocated=False, include_people=False,
                                     sport_family=None, person_type=None, personal_gender=None, requested_single_id=None):
    from approval_projection import projected_approval_groups
    athletes = event_query(Athlete).options(db.selectinload(Athlete.competitions))
    if include_people:
        athletes = athletes.options(db.selectinload(Athlete.single_room_decision).joinedload(ImportApproval.session))
    if nation_code:
        athletes = athletes.filter(Athlete.nation_code == nation_code)
    # Allocate across all eligible groups before applying display filters.
    athletes = athletes.all()
    if include_people:
        # Keep immutable version evidence alive in the identity map. The canonical
        # resolver uses session.get; distinct historical decisions must not turn
        # this read into one version query per person.
        version_ids = {a.single_room_decision.version_id for a in athletes
                       if a.single_room_decision and a.single_room_decision.version_id}
        approval_versions = ImportSessionVersion.query.join(ImportSession,
            ImportSession.id == ImportSessionVersion.session_id).filter(
            ImportSession.event_id == accommodation_event_id(), ImportSessionVersion.id.in_(version_ids)).all() if version_ids else []
    roster = [{'personId': a.id, 'nationCode': a.nation_code, 'discipline': a.discipline,
               'quotaDisciplines': quota_disciplines(a.competitions),
               'gender': a.gender, 'forGender': a.for_gender,
               **rate_projection(a), **requirement_projection(a), 'name': f'{a.firstname} {a.lastname}'.strip(),
               'function': a.function, 'matchKey': a.fis_code or a.competitor_id or next(iter(sorted(person_keys(a))), str(a.id)),
               'singleRoomQuotaExemptReason': a.single_room_quota_exempt_reason} for a in athletes]

    # Aggregate physical single use once per person across all their stays.
    booking_by_athlete = {}
    athlete_ids = [athlete.id for athlete in athletes]
    membership_rows = []
    if athlete_ids:
        membership_rows = db.session.query(
            RoomBookingOccupant.athlete_id,
            RoomBooking.effective_counts_as_single,
        ).filter(ownership_clause(RoomBooking, accommodation_event_id())).filter(ownership_clause(RoomBookingOccupant, accommodation_event_id())).join(
            RoomBooking,
            RoomBooking.id == RoomBookingOccupant.room_booking_id,
        ).filter(
            RoomBookingOccupant.athlete_id.in_(athlete_ids),
        ).order_by(RoomBookingOccupant.id).all()
    for athlete_id, counts_as_single in membership_rows:
        booking_by_athlete[athlete_id] = booking_by_athlete.get(athlete_id, False) or bool(counts_as_single)

    # Bedroom occupancy supplies physical usage. The quota engine still resolves entitlement.
    assigned = []
    person_approvals = {}
    for athlete, person in zip(athletes, roster):
        if athlete.id not in booking_by_athlete and not include_people and athlete.id != requested_single_id:
            continue
        evidence = projected_approval_groups(athlete.single_room_decision, athlete, roster=athletes)
        person_approvals[athlete.id] = evidence
        if athlete.id not in booking_by_athlete and athlete.id != requested_single_id:
            continue
        assigned.append({**person, 'countsAsSingle': booking_by_athlete.get(athlete.id, False) or athlete.id == requested_single_id,
            'singleRoomStatus': athlete.single_room_status,
            'approvedQuotaContexts': [{'nationCode': n, 'discipline': d, 'gender': g}
                for n, d, g in sorted(evidence)] if athlete.single_room_status == 'APPROVED_EXTRA' else []})
    from arrival_planning import project,operational_athlete_basis
    forecast=project(nation_code)
    forecast_basis=operational_athlete_basis(forecast)
    evaluation = evaluate_quota_usage(roster, assigned, rules_for_event(accommodation_event_id()),
        include_unallocated=True, include_allocations=include_people or requested_single_id is not None,
        operational_athletes=forecast_basis)
    if requested_single_id is not None:
        return next((item for item in evaluation['singleRoomAllocations']
                     if item['personId'] == requested_single_id), None)
    rows = evaluation['rows']
    disposition = disposition_by_quota_group(roster, booking_by_athlete)
    allocation_by_person = {item['personId']: item for row in rows for item in row['singleRoomAllocations']}
    approved_by_key = {}
    implemented_by_key = {}
    unresolved_approvals = []
    for athlete, person in zip(athletes, roster):
        allocation = allocation_by_person.get(athlete.id)
        groups = {tuple(allocation['context'])} if allocation else set()
        if athlete.single_room_entitlement == 'APPROVED_EXTRA':
            approved_groups = projected_approval_groups(athlete.single_room_decision, athlete, roster=athletes)
            if not approved_groups and athlete.single_room_decision_id:
                unresolved_approvals.append(athlete.single_room_decision_id)
            reviewed = approved_groups & groups if groups else set(sorted(approved_groups)[:1])
            for key in reviewed:
                approved_by_key.setdefault(key, set()).add(athlete.id)
        if athlete.single_room_entitlement and booking_by_athlete.get(athlete.id, False):
            for key in groups:
                implemented_by_key.setdefault(key, set()).add(athlete.id)
    approval_state = {}
    approval_rows = db.session.query(
        ImportApproval.quota_details_json,
        ImportApproval.decision,
        ImportSession.nation,
        ImportSession.discipline,
        ImportApproval.id,
        ImportApproval.approved_person_keys_json,
        ImportApproval,
    ).join(
        ImportSession,
        (ImportSession.id == ImportApproval.session_id)
        & (ImportSession.current_version_id == ImportApproval.version_id),
    ).filter(ImportSession.event_id == accommodation_event_id()).filter(~ImportApproval.id.in_(
        db.session.query(ImportSessionEvent.approval_id).filter(
            ImportSessionEvent.session_id.in_(db.select(ImportSession.id).where(ImportSession.event_id == accommodation_event_id())),
            ImportSessionEvent.event_type == 'QUOTA_DECISION_REVISED_FROM',
            ImportSessionEvent.approval_id.isnot(None),
        )
    )).all()
    people_by_key = {}
    for athlete in athletes:
        for identity in person_keys(athlete):
            if identity:
                people_by_key.setdefault(str(identity), {})[athlete.id] = athlete
    for details_json, decision, session_nation, session_discipline, approval_id, selected_json, approval in approval_rows:
        details = json.loads(details_json or '{}')
        if details.get('decisionKind')=='ATHLETE_QUOTA' or approval.approval_type == 'QUOTA_OFFICIALS_EXCEEDED' or approval.description.startswith('Officials überschritten'):
            continue
        if nation_code and (details.get('nationCode') or session_nation) != nation_code:
            continue
        groups = set()
        selected = json.loads(selected_json or '[]') if decision == 'APPROVED' else [
            c.get('personKey') for c in details.get('singleRoomCandidates', [])]
        unresolved = not selected
        for identity in selected:
            matches = list(people_by_key.get(str(identity), {}).values())
            applicable = set()
            if len(matches) == 1:
                applicable = (projected_approval_groups(approval, matches[0], identity, athletes)
                    if decision == 'APPROVED' else historical_approval_groups(details, matches[0], identity, athletes))
            if not applicable:
                unresolved = True
            groups |= applicable
        if unresolved:
            unresolved_approvals.append(approval_id)
            continue
        for key in groups:
            state = approval_state.setdefault(key, {'pending': set(), 'approved': set()})
            state['approved' if decision == 'APPROVED' else 'pending'].add(approval_id)
    invalid_decisions = set(unresolved_approvals)
    decision_by_person = {a.id: a.single_room_decision_id for a in athletes}
    for key, person_ids in approved_by_key.items():
        approved_by_key[key] = {person_id for person_id in person_ids
            if decision_by_person[person_id] not in invalid_decisions}
    if unresolved_approvals:
        app.logger.warning('Quota approvals require membership review: %s', sorted(set(unresolved_approvals)))
    all_person_bookings = {}
    for booking in event_query(RoomBooking).options(db.selectinload(RoomBooking.occupants), db.joinedload(RoomBooking.hotel), db.joinedload(RoomBooking.room_type)).all():
        for membership in booking.occupants:
            all_person_bookings.setdefault(membership.athlete_id, []).append(booking)
    coverage_by_id = {str(a.id): athlete_accommodation_coverage(a, all_person_bookings.get(a.id, [])) for a in athletes}
    allowance_contexts = {(r['nationCode'], r['discipline'], r['gender']) for r in rows}
    contexts_by_person = {}
    people_by_context = {}
    for person in roster:
        contexts = quota_keys(person, allowance_contexts=allowance_contexts)
        contexts_by_person[person['personId']] = contexts
        for key in contexts:
            people_by_context.setdefault(key, []).append(person)
    for row in rows:
        key = (row['nationCode'], row['discipline'], row['gender'])
        context_people = people_by_context.get(key, [])
        row.update(accommodation_metrics(context_people, coverage_by_id))
        row['functionGroups'] = function_groups(context_people, booking_by_athlete)
        row['specialRateCount'] = sum(p['accommodationRateCategory'] == 'SPECIAL' for group in row['functionGroups'] for p in group['people'])
        row.update(disposition.get(key, {'peopleTotal': 0, 'peopleAssigned': 0}))
        row['approvedExtraSingleRooms'] = len(approved_by_key.get(key, set()))
        row['requiredSingleRooms'] = row['singleRoomsUsed']
        row['implementedSingleRooms'] = len(implemented_by_key.get(key, set()))
        row['remainingSingleRooms'] = max(0, row['requiredSingleRooms'] - row['implementedSingleRooms'])
        decisions = approval_state.get(key, {'pending': set(), 'approved': set()})
        row['openApprovals'] = len(decisions['pending']) if row['singleRoomsPending'] > 0 else 0
        row['approvedExceptions'] = len(decisions['approved'])
        row['unresolvedHistoricalApprovalIds'] = sorted(set(unresolved_approvals))
        row['quotaStatus'] = ('DECISION_REQUIRED' if row['singleRoomsPending'] > 0 else
            'EXCEPTION_APPROVED' if decisions['approved'] else 'FULFILLED')
    rows = [row for row in rows if (not gender or row['gender'] == normalize_gender(gender))
            and (not discipline or row['discipline'] == discipline)]
    if include_unallocated or include_people:
        by_id = {p['personId']: p for p in roster}
        # These people have no group/gender to filter by. The roster is already
        # scoped to the authorized event and optional nation, before allocation.
        result = {'rows': rows, 'unallocatedSingleRooms': [dict(
            personId=str(item['personId']), name=by_id[item['personId']]['name'],
            nationCode=by_id[item['personId']]['nationCode'], status='PENDING', context=None,
            reason='Kein gültiger Quotenkontext zuordenbar')
            for item in evaluation['unallocatedSingleRooms']]}
        if include_people:
            from accommodation_coverage import person_disposition_status, summarize_person_disposition
            from competitions import competition_athlete_family
            allocations = {item['personId']: item for item in evaluation['singleRoomAllocations']}
            people = []
            for athlete, person in zip(athletes, roster):
                families = sorted({family for c in athlete.competitions if (family := competition_athlete_family(c))})
                kind = 'ATHLETE' if (athlete.function or '').strip().lower() == 'athlete' else 'OFFICIAL'
                if person_type and kind != person_type:
                    continue
                if personal_gender and normalize_gender(athlete.gender) != normalize_gender(personal_gender):
                    continue
                contexts = contexts_by_person[athlete.id]
                allocation = allocations.get(athlete.id)
                contextless = bool(allocation and allocation['status'] == 'PENDING' and allocation['context'] is None)
                matches = ((not sport_family or sport_family in families) and
                           (not discipline or discipline in person['quotaDisciplines']) and
                           (not gender or any(c[2] == normalize_gender(gender) for c in contexts)))
                if not matches and not contextless:
                    continue
                data = {**person, 'personId': str(athlete.id), 'eventId': str(athlete.event_id),
                        'personalGender': normalize_gender(athlete.gender), 'personType': kind,
                        'sportFamilies': families, 'roomRequest': athlete.room_type,
                        'operativeStaySegments': athlete.operative_stay_segments or [],
                        'singleRoomStatus': athlete.single_room_status,
                        'singleRoomDecisionId': str(athlete.single_room_decision_id) if athlete.single_room_decision_id else None}
                projected = person_disposition_status(data, coverage_by_id[str(athlete.id)],
                    all_person_bookings.get(athlete.id, []), allocation,
                    room_request_kind=_room_type_label(athlete.room_type), quota_contexts=contexts,
                    approved_contexts=person_approvals.get(athlete.id, set()))
                projected['matchesContextFilters'] = matches
                projected['competitions'] = _planning_competitions(athlete)
                people.append(projected)
            from arrival_planning import project,operative_projection
            forecast['rows']=[row for row in forecast['rows'] if (not person_type or person_type=='ATHLETE')
                and (not discipline or row['discipline']==discipline or not row['editable'])
                and (not sport_family or sport_family in row['sportFamilies'])
                and (not gender or row['personalGender']==normalize_gender(gender) or not row['editable'])
                and (not personal_gender or row['personalGender']==normalize_gender(personal_gender))]
            planning=operative_projection(forecast)
            summary=summarize_person_disposition(people)
            summary.update(virtualPlaces=0,virtualGroups=0,planningConflicts=planning['conflicts'],
                operationalAccommodationDemand=summary['accommodationPeopleRequired']+planning['virtualPlaces'])
            result.update(personPlanning=planning,personStatuses=people, personSummary=summary,
                          personFilters=dict(nationCode=nation_code, discipline=discipline, gender=gender,
                              sportFamily=sport_family, personType=person_type, personalGender=personal_gender,
                              contextlessPendingIncluded=True))
        return result
    return rows


CRITICAL_ROUTE_ALIASES = [
    '/api/room-bookings/grouped',
    '/api/room-bookings/grouped/',
    '/api/room-assignments/grouped',
    '/api/room-assignments/grouped/',
    '/api/room-assignments',
    '/api/room-assignments/',
    '/api/fis/official-quotas',
    '/api/fis/official-quotas/',
    '/api/official-quotas',
    '/api/official-quotas/',
]

# ============================================================================
# CSV IMPORT ENDPOINTS
# ============================================================================

def _save_uploaded_excel(file_storage):
    if not file_storage or file_storage.filename == '':
        raise ValueError('No file selected')
    if not file_storage.filename.endswith(('.xlsx', '.xls')):
        raise ValueError('Only Excel files (.xlsx, .xls) are supported')

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.xlsx')
    tmp.close()
    file_storage.save(tmp.name)
    return tmp.name


@app.route('/api/import/fis/preview', methods=['POST'])
@app.route('/api/import/fis/preview/', methods=['POST'])
def preview_fis_import():
    lock_accommodation_writes()
    db.session.expire_all()
    raw_event_id = request.form.get('eventId') or request.headers.get('X-Championship-Event-ID')
    if not raw_event_id:
        return jsonify({'error': 'EVENT_REQUIRED', 'message': 'Bitte ein Event für den Import auswählen.'}), 400
    try:
        event_id = normalize_event_id(raw_event_id)
    except ImportValidationError as exc:
        return jsonify(exc.to_dict()), 400
    event_id = validate_operational_import_event(event_id)
    event_context = Event.query.options(
        db.selectinload(Event.competition_mappings).joinedload(EventCompetition.competition)
    ).filter_by(id=event_id).first()
    if not event_context:
        return jsonify({'error': 'EVENT_NOT_FOUND', 'event_id': event_id,
                        'message': 'Das ausgewählte Event wurde nicht gefunden.'}), 404
    if not event_context.active:
        return jsonify({'error': 'EVENT_INACTIVE', 'event_id': event_id,
                        'message': f'Event {event_context.name} ist inaktiv.'}), 422
    g.import_event_id = event_context.id
    uploaded_files = []
    if request.files.get('entriesList'):
        uploaded_files.append(('entriesList', request.files.get('entriesList')))
    if request.files.get('roomListDetailed'):
        uploaded_files.append(('roomListDetailed', request.files.get('roomListDetailed')))
    for file_storage in request.files.getlist('files'):
        uploaded_files.append(('files', file_storage))

    if not uploaded_files:
        return jsonify({'error': 'Please upload the two required FIS Excel files'}), 400

    temp_files = []
    try:
        inspect_only = request.form.get('inspectOnly') == 'true'
        if inspect_only or len(uploaded_files) == 4:
            if not 1 <= len(uploaded_files) <= 4:
                raise ValueError('Bitte höchstens vier FIS-Dateien auswählen.')
            from excel_import import inspect_fis_upload
            sources = []
            for _, file_storage in uploaded_files:
                path = _save_uploaded_excel(file_storage)
                temp_files.append(path)
                sources.append((path, file_storage.filename))
            frames = {}
            assigned = inspect_fis_upload(sources, event_context, frames=frames)
            if inspect_only:
                return jsonify(files=assigned)
            if request.form.get('snapshotScope') != 'AUTO' or request.form.get('createSession') != 'true':
                raise ValueError('Gemeinsamer Upload benötigt die gemeinsame Nationsprüfung.')
            return _preview_fis_batch(event_context, sources, assigned, frames)
        if len(uploaded_files) != 2:
            raise ValueError('Eine Teilmeldung benötigt genau eine Entry List und eine Room List.')
        detected = {'entries': None, 'roomlist': None}
        detected_names = {'entries': None, 'roomlist': None}
        seen_names = set()
        for field_name, file_storage in uploaded_files:
            if not file_storage or file_storage.filename == '':
                continue
            filename_key = file_storage.filename.lower()
            if filename_key in seen_names:
                continue
            seen_names.add(filename_key)

            tmp_path = _save_uploaded_excel(file_storage)
            temp_files.append(tmp_path)
            if field_name == 'entriesList':
                detected['entries'] = tmp_path
                detected_names['entries'] = file_storage.filename
                continue
            if field_name == 'roomListDetailed':
                detected['roomlist'] = tmp_path
                detected_names['roomlist'] = file_storage.filename
                continue

            try:
                file_type = detect_fis_file_type(tmp_path, display_name=file_storage.filename)
            except InvalidExcelFileError as exc:
                return jsonify({
                    'error': str(exc),
                    'details': {
                        'filename': file_storage.filename,
                        'field': field_name,
                    },
                }), 400
            if file_type == 'entries' and detected['entries'] is None:
                detected['entries'] = tmp_path
                detected_names['entries'] = file_storage.filename
            elif file_type == 'roomlist' and detected['roomlist'] is None:
                detected['roomlist'] = tmp_path
                detected_names['roomlist'] = file_storage.filename

        if not detected['entries'] or not detected['roomlist']:
            return jsonify({
                'error': 'Could not identify both required files. Please upload one ENTRIES-LIST and one ENTRIES-ROOM-LIST-DETAILED file.'
            }), 400

        return _preview_fis_pair(event_context, detected, detected_names)
    except ImportValidationError as exc:
        db.session.rollback()
        return jsonify(exc.to_dict()), 422
    except (InvalidExcelFileError, ValueError) as exc:
        db.session.rollback()
        return jsonify({'error': 'INVALID_IMPORT_FILE', 'message': str(exc)}), 400
    except Exception:
        db.session.rollback()
        app.logger.exception('Unexpected FIS preview failure for event %s', event_id)
        return jsonify({'error': 'INTERNAL_SERVER_ERROR',
                        'message': 'Die Importvorschau konnte technisch nicht erstellt werden.'}), 500
    finally:
        for path in temp_files:
            if path and os.path.exists(path):
                os.unlink(path)


def _preview_fis_pair(event_context, detected, detected_names, *, frames=None, batch=None):
    entries_path = detected['entries']
    room_path = detected['roomlist']
    source_hash = hashlib.sha256(
        Path(entries_path).read_bytes() + b'\0' + Path(room_path).read_bytes()
        + b'\0event:' + str(event_context.id).encode('ascii')
    ).hexdigest()
    from imports.read_context import ImportReadContext
    read_context=ImportReadContext(event_context.id)
    from imports.official_links import proposals, issue_proposal
    from imports.normalization import normalize_whitespace,canonical_fis_code
    from excel_import import load_first_sheet
    frame=frames[entries_path] if frames is not None else load_first_sheet(entries_path)
    def preflight_fis(value):
        try:return canonical_fis_code(value) or None
        except ValueError:return '__INVALID_FIS__'
    raw_people=[dict(firstname=normalize_whitespace(r.get('Firstname')),lastname=normalize_whitespace(r.get('Lastname')),
        nationCode=normalize_whitespace(r.get('Nationcode')).upper(),function=normalize_whitespace(r.get('Function')),
        fisCode=preflight_fis(r.get('Fiscode')),competitorId=normalize_whitespace(r.get('Competitorid/Staff ID')),
        rowNumber=int(i)+2) for i,r in frame.iterrows() if normalize_whitespace(r.get('Present')).upper()!='CANCELLED']
    raw_nations={p['nationCode'] for p in raw_people if p['nationCode']}
    if len(raw_nations)==1:
        from imports.event_context import active_competition_mapping
        from competitions import competition_athlete_family
        mapping=active_competition_mapping(event_context)
        families={competition_athlete_family(mapping[c]) for c in frame.columns if c in mapping}
        prior=ImportSession.query.filter_by(event_id=event_context.id,nation=next(iter(raw_nations))).first()
        candidates=proposals(raw_people,next(iter(families)) if len(families)==1 else None,prior,read_context)
        if candidates:
            if batch is None:
                issue_proposal(prior,candidates,source_hash=source_hash)
            from imports.official_links import confirm_batch_links
            confirm_batch_links(prior, candidates, source_hash, batch, current_user().username)
            read_context = ImportReadContext(event_context.id)
    result = create_fis_import_preview(entries_path, room_path, event_context,read_context=read_context,snapshot_scope=request.form.get('snapshotScope'), **({'frames': frames} if frames is not None else {}))
    if batch is not None:
        batch['tokens'].append(result['previewToken'])
    session_id = request.form.get('sessionId')
    if request.form.get('createSession') == 'true' or session_id:
        nations = sorted({person.get('nationCode') for person in result['people'] + result.get('cancelledPeople', []) if person.get('nationCode')})
        if not nations and session_id:
            owner=db.session.get(ImportSession,normalize_event_id(session_id))
            validate_session_event(owner,event_id=event_context.id)
            nations=[owner.nation]
        if len(nations) != 1:
            return jsonify({'error': 'Eine Import Session muss genau eine Nation enthalten.', 'nations': nations}), 400
        nation = nations[0]
        user = current_user()
        session = ImportSession.query.get(int(session_id)) if session_id else None
        if session:
            validate_session_event(session, event_id=event_context.id)
        if session and session.nation != nation:
            return jsonify({'error': 'Eine Version kann nur zur Session derselben Nation hinzugefügt werden.'}), 409
        if not session:
            # There is exactly one durable workflow per nation, including completed workflows.
            session = ImportSession.query.filter_by(event_id=event_context.id, nation=nation).first()
        if (session and session.status not in {'ARCHIVED', 'CANCELLED', 'REPLACED'}
                and request.form.get('reuseKnownFiles') == 'true'
                and request.form.get('snapshotScope') == 'AUTO'):
            from imports.workflow import submission_heads, imported_submission_ids
            from imports.change_plan import digest, state
            scope = result.get('replacementScope') or {}
            heads = submission_heads(session)
            known = heads.get(scope.get('family')) if scope.get('kind') == 'SPORT_FAMILY' else None
            # A known workbook may need a fresh source revision when an old
            # parser discarded a row from a provably active/cancelled pair.
            reuse_known = known is not None and known.source_hash == source_hash
            if reuse_known:
                recovered_pairs = {frozenset((row['rowNumber'], row['supersededByActiveRow']))
                    for row in result.get('cancelledPeople', []) if row.get('supersededByActiveRow') is not None}
                if recovered_pairs:
                    reuse_known = not any(
                        error.get('code') == 'ENTRY_DUPLICATE_PERSON'
                        and frozenset((error['details'].get('row'), error['details'].get('previousRow'))) in recovered_pairs
                        for error in json.loads(known.preview_json).get('errors', []) if error.get('details')
                    )
            if reuse_known:
                def duplicate_rows_with_evidence(preview):
                    return {error['details']['row'] for error in preview.get('errors', [])
                            if error['code'] == 'ENTRY_DUPLICATE_PERSON'
                            and error.get('details', {}).get('identityEvidence')}
                duplicate_rows = duplicate_rows_with_evidence(result)
                if duplicate_rows:
                    reuse_known = duplicate_rows <= duplicate_rows_with_evidence(json.loads(known.preview_json))
            if reuse_known:
                imported = imported_submission_ids(session)
                payload = _current_session_payload(session, include_preview=True, read_context=read_context,
                                                   share_detail_context=True)
                current = load_version_preview(session.current_version)
                stored_context = (current.get('_workflow') or {}).get('importedStateFingerprint')
                rules_changed = any(current.get(key) != result.get(key) for key in ('quotaRulesRevision', 'quotaRulesDigest'))
                context_changed = rules_changed or (
                    digest(state(session.event_id, session.nation)) != stored_context if stored_context else
                    session.status != 'IMPORTED' and bool((payload.get('preview') or {}).get('planStale')))
                withheld = bool(current.get('withheldPeople'))
                complete = (session.status == 'IMPORTED' and not withheld
                            and all(version.id in imported for version in heads.values()))
                # Earlier takeovers could retain an explicit cancellation
                # and still record a successful import of these exact files.
                if complete and not context_changed and current.get('cancelledPeople'):
                    previous_plan = (current.get('_workflow') or {}).get('plan') or {}
                    retained = {person.get('personId') for person in previous_plan.get('people', {}).get('withheld', [])}
                    if retained:
                        from imports.change_plan import build_plan
                        plan = build_plan(payload['preview'], read_context, version=session.current_version,
                                          preserve_protected_removals=True)
                        context_changed = any(person['personId'] in retained and person.get('removalReason')
                                              for person in plan['people']['remove'])
                if context_changed:
                    message = 'Dateien unverändert. Der Prüfkontext hat sich geändert. Gemeinsame Prüfung erforderlich.'
                elif withheld and session.status == 'IMPORTED':
                    message = 'Dateien unverändert. Zurückgestellte Personen bleiben im Importplan sichtbar.'
                elif complete:
                    message = 'Dateien unverändert und bereits importiert.'
                    if not stored_context:
                        message += ' Für diese frühere Importversion ist kein vollständiger Kontextvergleich verfügbar.'
                else:
                    message = 'Dateien unverändert. Die vorhandene Prüfung kann fortgesetzt werden.'
                PREVIEW_STORE.pop(result['previewToken'], None)
                return jsonify({**(payload.get('preview') or {}), 'session': payload, 'knownFiles': True,
                                'reusedKnownFiles': True, 'alreadyImported': complete and not context_changed,
                                'knownFilesRequiresReview': context_changed, 'message': message})
        if session and session.status == 'ARCHIVED' and not any(h.event_type == 'ARCHIVED' for h in session.history):
            # Older archive calls had no history marker. Preserve their source boundary on first reuse.
            boundary = max(session.versions, key=lambda v: v.version, default=None)
            db.session.add(ImportSessionEvent(session_id=session.id, version_id=boundary.id if boundary else None,
                event_type='ARCHIVED', title='Früheren Sessionabschluss übernommen',
                description='Historische Quellen bleiben geschlossen; neue Dateien beginnen eine neue Prüfung.', username=user.username))
            db.session.flush()
            db.session.expire(session, ['history'])
        if session and session.current_version and session.status != 'ARCHIVED':
            previous_preview = json.loads(session.current_version.preview_json or '{}')
            keys = {p.get('matchKey') for p in result['people']}
            commands = {key: value for key, value in previous_preview.get('singleRoomQuotaExemptOverrides', {}).items()
                        if key in keys and value in {None, 'WORLD_CHAMPION'}}
            if commands:
                result['singleRoomQuotaExemptOverrides'] = commands
                result['carriedSingleRoomQuotaExemptKeys'] = list(commands)
                result['singleRoomQuotaExemptOverrideRevisions'] = {key: value for key, value in previous_preview.get('singleRoomQuotaExemptOverrideRevisions', {}).items() if key in commands}
                recalculate_fis_import_preview(result)
                raw = PREVIEW_STORE.get(result['previewToken'])
                if raw is not None:
                    raw['singleRoomQuotaExemptOverrides'] = dict(commands)
                    raw['carriedSingleRoomQuotaExemptKeys'] = list(commands)
                    raw['singleRoomQuotaExemptOverrideRevisions'] = dict(result['singleRoomQuotaExemptOverrideRevisions'])
                    recalculate_fis_import_preview(raw)
        quota_issues = [
            issue for issue in result['warnings']
            if issue.get('code') == 'QUOTA_SINGLE_ROOMS_EXCEEDED'
            and (issue.get('code') != 'QUOTA_SINGLE_ROOMS_EXCEEDED'
                 or (issue.get('details') or {}).get('openExcessCount',
                                                    (issue.get('details') or {}).get('excessCount', 0)) > 0)
        ]
        preserved_issues = [
            issue for issue in result['warnings']
            if issue.get('code') == 'QUOTA_SINGLE_ROOMS_EXCEEDED'
            and (issue.get('details') or {}).get('preservedApprovedPeople')
        ]
        status = 'DRAFT' if result['errors'] else ('WAITING_FOR_NATION' if quota_issues else 'PROFESSIONALLY_REVIEWED')
        if session and any(version.source_hash==source_hash for version in session.versions):
            result['knownFiles']=True
            result['message']='Bekannte Dateien wurden erneut gegen den aktuellen Stand geprüft.'
        is_new = session is None
        if is_new:
            session = ImportSession(event_id=event_context.id, nation=nation, discipline=result.get('detectedDiscipline'),
                status='DRAFT')
            db.session.add(session)
            db.session.flush()
        next_version = session.next_version_number()
        session.discipline = result.get('detectedDiscipline')
        # A new version has already completed its technical preview here.
        # Its workflow state must therefore be derived from the current
        # result, not from the mere fact that the session existed before.
        # In particular, an unchanged valid list has no open decision and
        # can proceed directly to professional approval.
        session.status = status
        session.archived_at = None
        session.approved_at = session.approved_by = None
        version = ImportSessionVersion(session_id=session.id, version=next_version,
            preview_token=result['previewToken'], preview_json=encoded(result),
            entries_filename=detected_names['entries'], room_filename=detected_names['roomlist'],
            source_hash=source_hash,
            uploaded_by=user.username)
        db.session.add(version)
        db.session.flush()
        session.current_version = version
        for person in result['people']:
            if person.get('singleRoomExemptionSource') == 'AUTO_REFERENCE' and person.get('worldChampionReferences'):
                audit_status(person.get('matchKey'), 'AUTO_REFERENCE', 'WORLD_CHAMPION', user.username,
                    person['worldChampionReferences'], result.get('eventId'), person.get('fisCode'),
                    person.get('existingAthleteId'), session.id)
                db.session.add(ImportSessionEvent(session_id=session.id, version_id=version.id,
                    event_type='WORLD_CHAMPION_AUTO_REFERENCE', title='Weltmeisterstatus automatisch angewendet',
                    description=json.dumps({'fisCode': person.get('fisCode'), 'references': person['worldChampionReferences']}, ensure_ascii=False), username=user.username))
        for issue in preserved_issues:
            details = issue.get('details') or {}
            people = details.get('preservedApprovedPeople') or []
            db.session.add(ImportApproval(
                session_id=session.id, version_id=version.id, nation=nation,
                approval_type='PRESERVED_APPROVED_EXTRA',
                description='Bestehende Genehmigung übernommen',
                quota_details_json=json.dumps(details, ensure_ascii=False),
                approved_person_keys_json=json.dumps([item['personKey'] for item in people]),
                decision='APPROVED', username=user.username))
        db.session.add(ImportSessionEvent(session_id=session.id, version_id=version.id,
            event_type='VERSION_RECEIVED', title=f'Version {next_version} erhalten',
            description='Neue Meldeliste gespeichert; technische Prüfung abgeschlossen.' if not result['errors'] else 'Neue Meldeliste gespeichert; technische Fehler gefunden.',
            username=user.username))
        for issue in quota_issues:
            details = dict(issue.get('details') or {})
            combination = ' • '.join(filter(None, [details.get('nationCode'), details.get('discipline'), details.get('gender')]))
            is_single_room = issue.get('code') == 'QUOTA_SINGLE_ROOMS_EXCEEDED'
            if is_single_room and 'openExcessCount' in details:
                preserved_keys = {
                    item.get('personKey')
                    for item in details.get('preservedApprovedPeople', [])
                }
                details['excessCount'] = details['openExcessCount']
                details['singleRoomCandidates'] = [
                    item for item in details.get('singleRoomCandidates', [])
                    if item.get('personKey') not in preserved_keys
                ]
            current = details.get('importedSingleRooms') if is_single_room else details.get('importedOfficials')
            allowed = details.get('singleRoomsAllowed') if is_single_room else details.get('officialQuota')
            quota_title = f"{'Single Rooms' if is_single_room else 'Officials'} überschritten ({current} / {allowed})"
            db.session.add(ImportApproval(session_id=session.id, version_id=version.id, nation=nation,
                approval_type=issue.get('code', 'QUOTA'), description=quota_title,
                quota_details_json=json.dumps(details, ensure_ascii=False), decision='PENDING', username=user.username))
            db.session.add(ImportSessionEvent(session_id=session.id, version_id=version.id, event_type='QUOTA_VIOLATION',
                title=quota_title,
                description=combination, username=user.username))
        if not quota_issues and not result['errors'] and not any(row.get('decisionStatus')=='PENDING' for row in result.get('athleteQuotaChecks',[])):
            db.session.add(ImportSessionEvent(session_id=session.id, version_id=version.id, event_type='QUOTA_PASSED',
                title='Quote erfüllt', description='Alle Kombinationen aus Nation, Disziplin und Gender sind erfüllt.',
                username=user.username))
        reviewed=refresh_plan(session,result,read_context=read_context,recalculate=False)
        if any(e.get('code')=='IMPORT_SHARED_ACCOMMODATION_CONFLICT' for e in reviewed.get('errors',[])):
            result.update(errors=reviewed['errors'],isValid=False)
            session.status='DRAFT'
        present_plan(result,reviewed['changePlan'])
        result['planStale']=False
        from import_control import build_import_control
        control = build_import_control(reviewed,read_context)
        from import_control import record_clarification_corrections
        record_clarification_corrections(session, reviewed, control, user.username, new_list=True)
        if batch is None:
            db.session.commit()
        else:
            db.session.flush()
            db.session.expire_all()
        response_context = (ImportReadContext(session.event_id)
                            if (reviewed.get('replacementScope') or {}).get('kind') == 'SPORT_FAMILY' else None)
        result['session'] = session.to_dict(include_preview=True, read_context=response_context)
        result['session']['importControl'] = control
        from import_control import nation_clarifications
        result['session']['nationClarifications'] = nation_clarifications(session, reviewed, control, read_context=response_context)
    return jsonify(result), 200


def _preview_fis_batch(event_context, sources, assigned, frames):
    # The caller holds the accommodation lock throughout both sources and review.
    nation = assigned[0]['nation']
    from imports.change_plan import digest, state
    slots = {(item['family'], item['fileType']): sources[item['index']] for item in assigned}
    ordered = [(family, kind) for family in ('Freestyle', 'Snowboard') for kind in ('entries', 'roomlist')]
    if set(slots) != set(ordered):
        raise ValueError('Bitte beide vollständigen Dateipaare auswählen.')
    batch = dict(tokens=[], confirmed_tokens=[], confirmation=json.loads(request.form.get('officialConfirmation', '{}')),
                 base=digest(state(event_context.id, nation)),
                 hashes=[hashlib.sha256(Path(slots[key][0]).read_bytes()).hexdigest() for key in ordered])
    known, force = True, False
    committed = False
    try:
        for family in ('Freestyle', 'Snowboard'):
            paths, names = ({kind: slots[family, kind][index] for kind in ('entries', 'roomlist')} for index in (0, 1))
            response = app.make_response(_preview_fis_pair(event_context, paths, names, frames=frames, batch=batch))
            if response.status_code != 200:
                return response
            result = response.get_json()
            session = result['session']
            if session['nation'] != nation:
                raise ValueError('Die Teilmeldungen gehören nicht zur selben Nation.')
            known &= bool(result.get('reusedKnownFiles'))
            force |= bool(result.get('knownFilesRequiresReview'))
        sources = session.get('submissions') or []
        if len(sources) != 2:
            raise ValueError('Beide Teilmeldungen sind erforderlich.')
        preview = session['preview']
        selected = preview.get('submissionSources') or {}
        current = all(str(selected.get(row['family'])) == str(row['versionId']) for row in sources)
        recheck = force or not current or preview.get('planStale') or preview.get('quotaRulesChanged')
        if recheck:
            response = app.make_response(_recheck_import_session(int(session['id']),
                {'sourceVersionIds': [row['versionId'] for row in sources]}, commit=False))
            if response.status_code != 200:
                return response
            session = response.get_json()
        response = jsonify({**session['preview'], 'session': session, 'knownFiles': known,
            'reusedKnownFiles': True, 'knownFilesRequiresReview': False,
            'alreadyImported': bool(known and not recheck and result.get('alreadyImported')),
            'message': 'Dateien unverändert. Der gemeinsame Prüfstand wurde geladen.' if known else None})
        db.session.commit()
        committed = True
        for token in batch['confirmed_tokens']:
            PREVIEW_STORE.pop(token, None)
        return response
    finally:
        if not committed:
            db.session.rollback()
        for token in batch['tokens']:
            PREVIEW_STORE.pop(token, None)


@app.route('/api/import/fis/confirm', methods=['POST'])
@app.route('/api/import/fis/confirm/', methods=['POST'])
def confirm_previewed_fis_import():
    data = request.get_json(silent=True) or {}
    preview_token = data.get('previewToken')
    if not preview_token:
        return jsonify({'error': 'previewToken is required'}), 400

    try:
        # Preserve token errors before resolving workflow eligibility. A cached
        # token alone is not authority to import a nation snapshot.
        raw_preview = validate_fis_import_token(preview_token)
        session = ImportSession.query.join(
            ImportSessionVersion, ImportSession.current_version_id == ImportSessionVersion.id,
        ).filter(ImportSessionVersion.preview_token == preview_token).first()
        if session is None:
            return jsonify({'error': 'Preview token is not linked to a current import session version'}), 409
        validate_session_event(session, raw_preview, import_event_id())
        response = app.make_response(import_approved_session(session.id))
        if response.status_code == 200:
            # Keep the direct endpoint's established response shape while the
            # shared workflow records completion and applies approved decisions.
            result = response.get_json()
            result.pop('session', None)
            return jsonify(result), 200
        return response
    except ImportValidationError as exc:
        db.session.rollback()
        return jsonify(exc.to_dict()), 422
    except ValueError as exc:
        db.session.rollback()
        return jsonify({'error': 'INVALID_IMPORT', 'message': str(exc)}), 400
    except Exception:
        db.session.rollback()
        app.logger.exception('Unexpected FIS confirmation failure')
        return jsonify({'error': 'INTERNAL_SERVER_ERROR'}), 500


@app.route('/api/import/sessions', methods=['GET'])
def list_import_sessions():
    configured_event_id()  # Operational history cannot select an event without deployment configuration.
    view = request.args.get('view') if has_request_context() else None
    if view == 'queue':
        from imports.workflow import import_queue_rows
        return jsonify(import_queue_rows(import_event_id(), request.args.get('decisionId', type=int)))
    if view == 'summary':
        rows = (db.session.query(ImportSession.id, ImportSession.nation, ImportSession.discipline,
                                 ImportSession.status, ImportSessionVersion.version)
                .outerjoin(ImportSession.current_version)
                .filter(ImportSession.event_id == import_event_id())
                .order_by(ImportSession.created_at.desc()).all())
        return jsonify([dict(id=str(row.id), nation=row.nation, discipline=row.discipline,
                             status=row.status, version=row.version or 0) for row in rows])
    from sqlalchemy.orm import selectinload
    sessions = ImportSession.query.filter_by(event_id=import_event_id()).options(
        selectinload(ImportSession.current_version), selectinload(ImportSession.versions),
        selectinload(ImportSession.approvals), selectinload(ImportSession.history),
    ).order_by(ImportSession.created_at.desc()).all()
    # Dashboard/history lists show saved workflow evidence, never recalculate
    # every nation's rules as a side effect of reading a summary.
    return jsonify([_current_session_payload(session, resolve_preview=False) for session in sessions])


def _import_session_raw_preview(session):
    # Observe old cache entries for mismatches, but never require them to execute.
    raw=PREVIEW_STORE.get(session.current_version.preview_token) if session.current_version else None
    if raw is not None:validate_session_event(session,raw)
    return raw


def _current_session_preview(session, *, read_context=None, preview=None):
    """Transient current resolution; stored versions and approvals stay untouched."""
    if preview is None:
        preview = json.loads(session.current_version.preview_json or '{}') if session.current_version else {}
    if preview:
        validate_session_event(session, preview)
        if read_context is not None and read_context.event_id != session.event_id:
            raise ImportValidationError('IMPORT_EVENT_MISMATCH', 'Fremder ReadContext für Importsession.')
        from imports.workflow import review_approvals
        preview['_currentApprovalIds'] = [a.id for a in review_approvals(session,preview)]
        if session.status == 'IMPORTED':
            # Reviewed tariffs have already been applied; read the current live
            # person state rather than replaying an obsolete manual override.
            preview.pop('accommodationRateOverrides', None)
            preview.pop('accommodationRequirementOverrides', None)
            preview.pop('sharedAccommodationIssues', None)
            preview.pop('hasSharedDeferralPartners', None)
            for person in preview.get('people', []):
                person.pop('unresolvedSourceAccommodation', None)
            preview['carriedSingleRoomQuotaExemptKeys'] = list(preview.get('singleRoomQuotaExemptOverrides', {}))
        try:
            if preview.get('eventId') is None and (any(str(column).upper().startswith('WSC_')
                    for column in preview.get('entriesColumns', [])) or any(
                    str(code).upper().startswith('WSC_') for person in preview.get('people', [])
                    for code in person.get('affirmativeWscColumns', person.get('competitionImportCodes', [])))):
                raise ImportValidationError('IMPORT_EVENT_REQUIRED',
                    'Gespeicherte WSC-Preview benötigt ein aktives Import-Event mit exakten Competition-Zuordnungen.')
            recalculate_fis_import_preview(preview, read_context=read_context)
        except ImportValidationError as exc:
            preview.setdefault('errors', []).append({'code': exc.code, 'message': str(exc), 'details': exc.details})
            preview['isValid'] = False
            preview['quotaChecks'] = []
            preview['athleteQuotaChecks'] = []
            for person in preview.get('people', []):
                for key in ('competitionIds', 'competitionMemberships', 'quotaDisciplines',
                            'topLevelDisciplines', 'athleteTopLevelDisciplines'):
                    person[key] = []
            if 'summary' in preview:
                preview['summary']['validation'] = {'errorCount': len(preview['errors']),
                                                    'warningCount': len(preview.get('warnings', []))}
    return preview


def _current_session_payload(session, include_preview=False, *, read_context=None, resolve_preview=True, share_detail_context=False, freshly_planned=False, include_history=True):
    if include_preview and resolve_preview and session.status not in {'REPLACED','ARCHIVED','CANCELLED'}:
        from imports.read_context import ImportReadContext
        read_context=read_context or ImportReadContext(session.event_id)
    payload = session.to_dict(include_preview=include_preview, read_context=read_context if share_detail_context else None,
                              include_history=include_history)
    if resolve_preview and session.status not in {'REPLACED', 'ARCHIVED', 'CANCELLED'}:
        # The requirement PATCH can serialize its freshly saved plan while still
        # holding the same write lock and read context that produced it.
        saved = payload.get('preview')
        has_saved_revision = 'quotaRulesRevision' in (saved or {})
        saved_revision = (saved or {}).get('quotaRulesRevision', 1)
        preview = saved if freshly_planned else _current_session_preview(session, read_context=read_context, preview=saved)
        payload['errors'] = len(preview.get('errors', []))
        payload['warnings'] = len(preview.get('warnings', []))
        if preview.get('errors') and session.status not in {'APPROVED', 'IMPORTED'}:
            payload['status'] = 'DRAFT'
        if include_preview:
            plan=(preview.get('_workflow') or {}).get('plan')
            if plan:present_plan(preview,plan)
            else:preview['changePlan']=None
            preview['planStale']=False
            if plan and session.status not in {'APPROVED', 'IMPORTED'} and not freshly_planned:
                # Older upload responses omitted revision 1. Compare using their
                # original representation, without changing saved review evidence.
                compared = preview
                if not has_saved_revision and preview.get('quotaRulesRevision') == 1:
                    compared = dict(preview)
                    compared.pop('quotaRulesRevision', None)
                try:verify_plan(compared,plan)
                except ImportValidationError:preview['planStale']=True
            preview['quotaRulesChanged']=session.status!='IMPORTED' and saved_revision!=accommodation_rule_event(db.session.get(Event,session.event_id)).quota_rules_revision
            from types import SimpleNamespace
            from routes.athletes import accommodation_requests_from_preview, add_accommodation_decision
            source_cache = {v.id: (v, json.loads(v.preview_json or '{}')) for v in session.versions
                            if v.id in preview.get('submissionSources', {}).values()}
            people_by_row = {version_id: {p.get('sourceRowNumber', p.get('rowNumber')): p
                                          for p in source.get('people', [])}
                             for version_id, (_, source) in source_cache.items()}
            rooms_by_key = {}
            for room in preview.get('rooms', []):
                for key in (room.get('person1Key'), room.get('person2Key')):
                    if key:
                        rooms_by_key.setdefault(key, []).append(room)
            for person in preview.get('people', []):
                for field in ('arrivalDate', 'departureDate'):
                    if isinstance(person.get(field), date):
                        person[field] = person[field].isoformat()
                requests = accommodation_requests_from_preview(person, preview, session.current_version, source_cache,
                    people_by_row=people_by_row, related_rooms=rooms_by_key.get(person['matchKey'], []))
                person['reportedAccommodationRequests'] = requests
                if person.get('accommodationRequirementSource') != 'MANUAL':
                    continue
                fields = SimpleNamespace(accommodation_requirement=person['accommodationRequirement'],
                    accommodation_requirement_source='MANUAL', room_type=person.get('roomType'),
                    shared_with_name=person.get('sharedWithName'))
                add_accommodation_decision(person, fields, requests)
            payload['preview'] = preview
    if include_preview and payload.get('preview') and read_context is not None:
        from import_control import build_import_control
        payload['importControl'] = build_import_control(payload['preview'],read_context)
        from import_control import nation_clarifications
        payload['nationClarifications'] = nation_clarifications(
            session, payload['preview'], payload['importControl'],
            read_context=read_context if share_detail_context else None)
        from arrival_planning import import_projection
        payload['nnPlanning']=import_projection(session,payload['preview'],payload['importControl'],live=session.status in {'IMPORTED','ARCHIVED'},read_context=read_context)
    if include_preview and session.status=='ARCHIVED':
        from arrival_planning import import_projection
        payload['nnPlanning']=import_projection(session,{}, {},live=True)
        if payload.get('preview'):
            from imports.read_context import ImportReadContext
            from import_control import build_import_control
            payload['importControl']=build_import_control(payload['preview'],ImportReadContext(session.event_id))
    if include_preview and read_context is not None:
        payload['unresolvedAccommodationPeople'] = [
            {'id': str(person.id), 'name': f'{person.firstname} {person.lastname}'}
            for person in read_context.athletes
            if person.nation_code == session.nation and person.accommodation_requirement == 'UNRESOLVED'
        ]
    return payload


@app.route('/api/import/sessions/<int:session_id>', methods=['GET'])
def get_import_session(session_id):
    configured_event_id()
    session = ImportSession.query.get_or_404(session_id)
    view = request.args.get('view')
    if view == 'takeover':
        if session.status in {'IMPORTED', 'REPLACED', 'ARCHIVED', 'CANCELLED'}:
            return jsonify(error='IMPORT_REVIEW_REQUIRED', message='Bitte zuerst einen aktuellen Prüfstand öffnen.'), 409
        from imports.change_plan import build_plan
        from imports.read_context import ImportReadContext
        try:
            context = ImportReadContext(session.event_id)
            already_approved = session.status == 'APPROVED'
            preview, _, reviewed = require_review(session, approved=already_approved,
                                                  accept_open_decisions=True, allow_withholding=not already_approved,
                                                  read_context=context)
            if preview.get('errors'):
                return jsonify(message='Diese Meldung enthält Fehler, die vor dem Import geklärt werden müssen.',
                               validationErrors=preview['errors']), 409
            plan = reviewed if already_approved else build_plan(preview, context, version=session.current_version,
                              preserve_protected_removals=True)
        except ImportValidationError as exc:
            return jsonify(exc.to_dict()), 409
        return jsonify(plan=plan, reviewedDigest=reviewed['digest'], versionId=str(session.current_version_id))
    if view == 'history':
        return jsonify(history=[event.to_dict() for event in session.history])
    if view == 'recheck-context':
        from imports.workflow import submission_heads
        validate_session_event(session, event_id=import_event_id())
        current = session.current_version
        preview = json.loads(current.preview_json or '{}') if current else {}
        return jsonify(status=session.status, currentVersionId=str(current.id) if current else None,
                       submissions=[{'family': family, 'versionId': str(version.id)}
                                    for family, version in sorted(submission_heads(session).items())],
                       preview={'replacementScope': preview.get('replacementScope')})

    payload = _current_session_payload(session, include_preview=True, share_detail_context=True,
                                       include_history=view != 'workspace')
    if view == 'workspace' and 'unresolvedAccommodationPeople' not in payload:
        people = db.session.query(Athlete.id, Athlete.firstname, Athlete.lastname).filter_by(
            event_id=session.event_id, nation_code=session.nation, accommodation_requirement='UNRESOLVED')
        payload['unresolvedAccommodationPeople'] = [
            {'id': str(person.id), 'name': f'{person.firstname} {person.lastname}'} for person in people
        ]
    return jsonify(payload)


def check_import_correction(session, preview, data):
    """Check the reviewed draft and capture optional legacy correction metadata."""
    reason = data.get('reason', '')
    if not isinstance(reason, str) or len(reason.strip()) > 500:
        raise ImportValidationError('INVALID_CORRECTION_REASON', 'Die Begründung darf höchstens 500 Zeichen enthalten.')
    verified_state = None
    if 'versionId' in data or 'planDigest' in data:
        plan = (preview.get('_workflow') or {}).get('plan') or {}
        if (str(data.get('versionId')) != str(session.current_version_id)
                or not plan.get('digest') or data.get('planDigest') != plan['digest']):
            raise ImportValidationError('STALE_PREVIEW', 'Der Importentwurf wurde geändert. Bitte erneut öffnen und prüfen.')
        verified_state = verify_plan(preview, plan)
    return reason.strip(), verified_state


def record_import_official_fields(session, preview, person_key, commands, reason, *, persist=True, problems=None):
    from imports.official_links import record_field_review
    if (not isinstance(commands, list) or not 1 <= len(commands) <= 2
            or any(not isinstance(item, dict) or item.get('field') not in ('function', 'stay')
                   for item in commands)
            or len({item['field'] for item in commands}) != len(commands)):
        raise ImportValidationError('OFFICIAL_FIELD_REVIEW_INVALID', 'Bitte Funktion oder Aufenthalt prüfen.')
    events = []
    for item in commands:
        try:
            event = record_field_review(session, preview, {**item, 'personKey': person_key}, current_user().username, reason, persist=persist)
            if event is not None: events.append(event)
        except ImportValidationError as exc:
            exc.details = {**(exc.details or {}), 'field': item['field']}
            if problems is None: raise
            problems.append(dict(field=item['field'], message=str(exc), error=exc.code))
    return events


@app.route('/api/import/sessions/<int:session_id>/accommodation-rates/<path:person_key>', methods=['PATCH'])
def stage_accommodation_rate(session_id, person_key):
    return stage_accommodation_requirement(session_id, person_key, rates_only=True)


@app.route('/api/import/sessions/<int:session_id>/accommodation-requirements/<path:person_key>', methods=['PATCH'])
def stage_accommodation_requirement(session_id, person_key, *, rates_only=False):
    from accommodation_requirements import OPERATIVE_FIELDS, operative_value, operative_source_values, operative_source_evidence, partner_identity
    from imports.identity import _find_existing_athlete
    from imports.read_context import ImportReadContext
    from imports.workflow import review_approvals
    data = request.get_json(silent=True) or {}
    validate_only = data.get('validateOnly') is True
    if not validate_only:
        lock_accommodation_writes()
    db.session.expire_all()
    query = ImportSession.query.filter_by(id=session_id)
    session = (query if validate_only else query.with_for_update()).first_or_404()
    if session.status in {'APPROVED', 'IMPORTED', 'REPLACED', 'ARCHIVED', 'CANCELLED'} or not session.current_version:
        return jsonify(error='The current import version is no longer editable'), 409
    problems = []
    official_events = []
    def invalid():
        first = problems[0]
        return jsonify(**first, fieldErrors=problems, canSave=False), 409
    if rates_only:
        data = {**{key: data[key] for key in ('versionId', 'planDigest', 'reason') if key in data},
                'accommodationRateCategory': data.get('accommodationRateCategory')}
    operative = data.get('operativeAccommodation')
    confirmed_fields = data.get('confirmOperativeFields', [])
    if (not isinstance(confirmed_fields, list)
            or any(not isinstance(field, str) or field not in OPERATIVE_FIELDS for field in confirmed_fields)
            or len(set(confirmed_fields)) != len(confirmed_fields)
            or any(not isinstance(operative, dict) or field not in operative for field in confirmed_fields)):
        return jsonify(error='INVALID_OPERATIVE_CONFIRMATION', message='Bitte die zu bestätigenden Felder ausdrücklich angeben.'), 400
    has_requirement = 'accommodationRequirement' in data
    has_rate = 'accommodationRateCategory' in data
    has_official = 'officialFields' in data
    has_sections = 'staySections' in data
    if 'operativeAccommodation' in data and (not isinstance(operative, dict) or not operative
            or set(operative) - OPERATIVE_FIELDS.keys()):
        return jsonify(error='INVALID_OPERATIVE_ACCOMMODATION', message='Bitte Unterkunftsdaten überprüfen.'), 400
    requested = data.get('accommodationRequirement')
    if (not (has_requirement or has_rate or has_official or has_sections or operative)
            or has_requirement and requested is not None
            and (not isinstance(requested, str) or requested not in REQUIREMENTS | {'UNRESOLVED'})):
        return jsonify(error=INVALID_REQUIREMENT, message='Bitte Unterkunftsbedarf prüfen.', field='accommodationRequirement'), 400
    if has_rate:
        try:
            category = validate_category(data['accommodationRateCategory'])
        except ValueError:
            return jsonify(message='Bitte einen gültigen Tarif auswählen.', field='accommodationRateCategory'), 400
    preview = json.loads(session.current_version.preview_json or '{}')
    validate_session_event(session, preview)
    _import_session_raw_preview(session)
    target = next((p for p in preview.get('people', []) if p.get('matchKey') == person_key), None)
    if target is None:
        return jsonify(error='Person is not part of the current import version'), 404
    if target.get('operativeStaySegments') and (has_requirement or operative):
        return jsonify(error='STAY_SECTION_REVIEW_BLOCKED',
                       message='Bestätigte Aufenthaltsabschnitte bitte gemeinsam prüfen.'), 409
    read_context = ImportReadContext(session.event_id)
    existing = _find_existing_athlete(target, read_context.athlete_maps)
    try:
        reason, verified_state = check_import_correction(session, preview, data)
    except ImportValidationError as exc:
        return jsonify(exc.to_dict()), 409
    previous_sections_draft = json.loads(session.current_version.preview_json) if has_sections else None
    if confirmed_fields:
        from imports.workflow import require_submission_sources
        try:
            require_submission_sources(session, preview)
        except ImportValidationError as exc:
            return jsonify(exc.to_dict()), 409
    old = {}
    previous = {}
    if operative is not None:
        if ('stay' in (target.get('sharedOfficialReview') or {}).get('fields', {})
                and {'arrivalDate', 'departureDate'}.intersection(operative)):
            problems.append(dict(message='Aufenthalt über die gemeinsame Official-Entscheidung prüfen.', field='arrivalDate'))
        if not data.get('versionId') or not data.get('planDigest'):
            return jsonify(error='STALE_PREVIEW', message='Bitte die Vorschau erneut öffnen.'), 409
        changed_fields = {key for key, value in operative.items() if existing and (
            partner_identity(value, target['nationCode'], preview['people']) != partner_identity(existing.shared_with_name, target['nationCode'], preview['people'])
            if key == 'sharedWithName' else operative_value(key, value) != getattr(existing, OPERATIVE_FIELDS[key]))}
        protected_changes = changed_fields - ({'sharedWithName'} if operative.get('sharedWithName') == '' else set())
        if existing and protected_changes and (existing.room_booking_memberships or existing.fis_room_assignments_as_person1
                or existing.fis_room_assignments_as_person2):
            problems.extend(dict(message='Für diese Person bestehen Unterkunftszuweisungen.', field=key) for key in sorted(protected_changes))
        if existing and existing.operative_stay_segments:
            problems.append(dict(message='Operative Aufenthaltsabschnitte bitte in der Athletenverwaltung bearbeiten.', field=next(iter(operative))))
        if ('roomType' in changed_fields and existing
                and (existing.single_room_decision_id or existing.single_room_status == 'APPROVED_EXTRA')):
            problems.append(dict(message='Für den Zimmertyp besteht bereits eine Genehmigung.', field='roomType'))
        old = {key: target.get(key) for key in operative}
        source = target.get('operativeAccommodationSource') or operative_source_values(target)
        source_rooms = [room for room in preview.get('rooms', [])
                        if person_key in (room.get('person1Key'), room.get('person2Key'))]
        source_evidence = operative_source_evidence(target, source_rooms, preview.get('sharedAccommodationIssues', []))
        corrections = preview.setdefault('operativeAccommodationOverrides', {}).setdefault(person_key, {})
        for key, raw_value in operative.items():
            value = operative_value(key, raw_value)
            if value is None:
                message = {'roomType': 'Bitte einen gültigen Zimmertyp auswählen.',
                           'sharedWithName': 'Bitte einen Zimmerpartnerwunsch mit höchstens 200 Zeichen angeben.'}
                problems.append(dict(message=message.get(key, 'Bitte ein gültiges Datum eingeben.'), field=key))
                continue
            if key == 'sharedWithName' or value != operative_value(key, old[key]) or key in confirmed_fields:
                corrections[key] = {'old': old[key], 'new': str(value), 'source': source.get(key),
                                    'sourceEvidence': source_evidence[key], 'reason': reason}
        early, late = (operative_value(key, operative.get(key, target.get(key))) for key in ('arrivalDate', 'departureDate'))
        if {'arrivalDate', 'departureDate'}.intersection(operative) and early and late and early >= late:
            problems.append(dict(message='Die Abreise muss nach der Anreise liegen.', field='departureDate'))
    if has_requirement:
        old.update({key: target.get(key) for key in ('accommodationRequirement', 'accommodationRequirementSource')})
        overrides = preview.setdefault('accommodationRequirementOverrides', {})
        previous = overrides.get(person_key, {})
        requested = data['accommodationRequirement']
        shared_deferral = (requested == 'UNRESOLVED' and target.get('confirmedOfficialLinkId')
                           and preview.get('submissionSources') and any(
                               (issue.get('details') or {}).get('personKey') == person_key
                               for issue in preview.get('sharedAccommodationIssues', [])))
        deferred_source_decision = (target.get('unresolvedSourceAccommodation')
                                    and (existing is None or target.get('deferredImportedPersonId') == existing.id)
                                    and (target.get('fisCode') or target.get('competitorId')))
        if requested == 'UNRESOLVED':
            from accommodation_requirements import DEFERABLE_REQUIREMENT_ERRORS
            from imports.shared_accommodation import requires_stay_clarification
            if any(requires_stay_clarification(issue) and issue['details'].get('personKey') == person_key
                   for issue in preview.get('sharedAccommodationIssues', [])):
                return jsonify(error='ACCOMMODATION_DEFERRAL_UNSAFE',
                               message='Die Aufenthaltsdaten dieser Person widersprechen sich. Bitte zuerst die Daten klären.'), 409
            room_rows = {room.get('rowNumber') for room in preview.get('rooms', [])
                         if person_key == room.get('person1Key')}
            unresolved_partner = any(w.get('code') == 'ROOM_PARTNER_NOT_FOUND'
                                     and (w.get('details') or {}).get('row') in room_rows
                                     for w in preview.get('warnings', []))
            if ((existing is not None and not deferred_source_decision) or not (target.get('fisCode') or target.get('competitorId'))
                    or not (data.get('versionId') and data.get('planDigest'))
                    or not (shared_deferral or unresolved_partner or target.get('unresolvedSourceAccommodation') or any(issue['code'] in DEFERABLE_REQUIREMENT_ERRORS
                               and (issue.get('details') or {}).get('personKey') == person_key
                               for issue in preview.get('errors', [])))):
                return jsonify(error='ACCOMMODATION_DEFERRAL_UNSAFE',
                               message='Dieser Fall braucht eine getrennte Prüfung und kann hier nicht zurückgestellt werden.'), 409
        if requested is None and previous.get('requirement') == 'NO_DISPO':
            requested = previous.get('beforeNoDispo')
        override = {'requirement': requested, 'base': requirement_projection(existing)}
        releases = data.get('releaseBookingIds', previous.get('releaseBookingIds', []) if requested == 'NO_ROOM' else [])
        owned = {str(item.room_booking_id) for item in existing.room_booking_memberships} if existing else set()
        if (not isinstance(releases, list) or any(not isinstance(item, str) or item not in owned for item in releases)
                or len(set(releases)) != len(releases) or releases and requested != 'NO_ROOM'):
            problems.append(dict(field='accommodationRequirement', error='BOOKING_RELEASE_INVALID',
                                 message='Bitte nur eigene Belegungen für No Room auswählen.'))
        elif releases:
            override['releaseBookingIds'] = releases
        from imports.shared_accommodation import is_shared_requirement_conflict
        if requested in {'REQUIRED', 'NO_ROOM'} and (deferred_source_decision or any(
                is_shared_requirement_conflict(issue) and issue['details']['personKey'] == person_key
                for issue in preview.get('sharedAccommodationIssues', []))):
            if (requested == 'REQUIRED' and not deferred_source_decision
                    and 'sharedWithName' not in (operative or {})
                    and (target.get('sharedWithName') or any(
                    person_key in (room.get('person1Key'), room.get('person2Key'))
                    and (room.get('person2Key') or room.get('sharedWithRawName'))
                    for room in preview.get('rooms', [])))):
                problems.append(dict(message='Bitte Zimmerpartnerwunsch prüfen oder offenlassen.', field='sharedWithName'))
            if not data.get('versionId') or not data.get('planDigest'):
                return jsonify(error='STALE_PREVIEW', message='Bitte die Vorschau erneut öffnen.'), 409
            override['sharedRequirementDecision'] = True
        if requested == 'UNRESOLVED':
            # Reconfirming an open draft must keep the original wish available for undo.
            override['roomWish'] = previous.get('roomWish') if previous.get('requirement') == 'UNRESOLVED' else None
            if override['roomWish'] is None:
                override['roomWish'] = {key: target.get(key) for key in ('roomType', 'sharedWithName', 'arrivalDate', 'departureDate')}
            if shared_deferral:
                override['sharedDeferral'] = True
        if requested == 'NO_DISPO':
            override['beforeNoDispo'] = (previous.get('beforeNoDispo') if previous.get('requirement') == 'NO_DISPO'
                                         else previous.get('requirement'))
        overrides[person_key] = override
    effective_requirement = requested if has_requirement and requested is not None else target.get('accommodationRequirement')
    if operative and 'roomType' in operative and effective_requirement != 'REQUIRED':
        problems.append(dict(message='Bitte „Unterkunft benötigt“ wählen.', field='roomType'))
    if has_rate:
        if 'versionId' in data and (
                effective_requirement in NO_BOOKABLE_DEMAND
                or target.get('accommodationRateSource') == 'APPROVAL'
                or target.get('accommodationRateApprovalIds')
                or (existing and (existing.room_booking_memberships or existing.accommodation_rate_approval_id))):
            problems.append(dict(error='ACCOMMODATION_RATE_PROTECTED', field='accommodationRateCategory',
                           message='Der Tarif ist durch den Unterkunftsstatus, eine Buchung oder eine Genehmigung geschützt.'))
        old['accommodationRateCategory'] = target.get('accommodationRateCategory', 'STANDARD')
        preview.setdefault('accommodationRateOverrides', {})[person_key] = {
            'category': category, 'base': rate_projection(existing)}
    if has_official or has_sections:
        from imports.workflow import merge_submission_previews, require_submission_sources, submission_heads
        try:
            sources = preview.get('submissionSources', {})
            if len(sources) != 2 or not (data.get('versionId') and data.get('planDigest')):
                raise ImportValidationError('OFFICIAL_FIELD_REVIEW_INVALID', 'Bitte den gemeinsamen Entwurf erneut öffnen.')
            require_submission_sources(session, preview)
            versions = [version for version in submission_heads(session).values() if version.id in sources.values()]
            fresh = merge_submission_previews(versions, read_context=read_context, read_only=True)
            if has_sections:
                from imports.shared_accommodation import confirm_stay_sections
                section_review = confirm_stay_sections(session, fresh, previous_sections_draft, person_key,
                                                       read_context, current_user().username, reason,
                                                       rows=data['staySections'], events=official_events)
            if has_official:
                official_events += record_import_official_fields(session, fresh, person_key, data['officialFields'], reason, persist=False, problems=problems)
                records = [json.loads(event.description) for event in official_events if event.event_type == 'OFFICIAL_FIELD_REVIEW']
                read_context.official_field_reviews = {(record['personKey'], record['field']): record for record in records}
                read_context.merged_previews.clear()
            merged = merge_submission_previews(versions, read_context=read_context, read_only=True)
            for field in ('accommodationRequirementOverrides', 'accommodationRateOverrides',
                          'operativeAccommodationOverrides', 'staySectionReviews',
                          'singleRoomQuotaExemptOverrides', 'singleRoomQuotaExemptOverrideRevisions'):
                merged.setdefault(field, {}).update(preview.get(field, {}))
            if has_sections:
                merged['staySectionReviews'][person_key] = section_review
            preview = merged
        except ImportValidationError as exc:
            db.session.rollback()
            problems.append(dict(error=exc.code, message=str(exc), field=(exc.details or {}).get('field', 'stay')))
    preview['_currentApprovalIds'] = [a.id for a in review_approvals(session, preview)]
    if previous.get('requirement') == 'UNRESOLVED':
        target.update(previous.get('roomWish', {}))
    try:
        recalculate_fis_import_preview(preview, read_context=read_context)
        for issue in preview.get('errors', []):
            details = issue.get('details') or {}
            if details.get('personKey') != person_key:
                continue
            code = issue.get('code', '')
            if code.startswith('OPERATIVE_ACCOMMODATION_') or code == 'ACCOMMODATION_REQUIREMENT_BOOKINGS' or data.get('requireComplete'):
                fields = details.get('fields') or [details.get('field') or ('accommodationRequirement' if 'ACCOMMODATION' in code else 'stay')]
                for field in fields:
                    problems.append(dict(field=field, message=issue['message'], error=(f"{requested or target['accommodationRequirement']}_HAS_BOOKINGS" if code == 'ACCOMMODATION_REQUIREMENT_BOOKINGS' else code)))
    except (RequirementConflict, ImportValidationError) as exc:
        problems.append(dict(error=exc.code, message=str(exc), field='accommodationRequirement'))
    if problems:
        return invalid()
    if validate_only:
        from imports.change_plan import build_plan
        try:
            build_plan(preview, read_context, version=session.current_version, verified_state=verified_state)
        except ImportValidationError as exc:
            fields = (exc.details or {}).get('fields') or ['']
            problems.extend(dict(field=field, error=exc.code, message=str(exc)) for field in fields)
            return invalid()
        return jsonify(canSave=True, fieldErrors=[], versionId=str(session.current_version_id), planDigest=data.get('planDigest'))
    db.session.add_all(official_events)
    if official_events:
        db.session.flush()
        db.session.expire(session, ['history'])
    target = next(p for p in preview['people'] if p['matchKey'] == person_key)
    source_rows = target.get('sourceRows') or [{'versionId': preview.get('reviewSourceVersionId') or session.current_version_id,
                                               'row': target.get('sourceRowNumber', target.get('rowNumber'))}]
    changes = []
    if operative:
        confirmed_only = confirmed_fields and all(operative_value(key, value) == operative_value(key, old[key])
                                                 for key, value in operative.items())
        changes.append(('OPERATIVE_ACCOMMODATION_MANUAL',
                        'Operative Unterkunftsdaten ausdrücklich bestätigt' if confirmed_only else 'Operative Unterkunftsdaten geändert',
                        {key: old[key] for key in operative}, {key: target.get(key) for key in operative}, False))
    if has_requirement:
        keys = ('accommodationRequirement', 'accommodationRequirementSource')
        title = ('Unterkunft zur Klärung übernommen' if requested == 'UNRESOLVED'
                 else 'Unterkunftsbedarf ausdrücklich bestätigt' if requested in {'REQUIRED', 'NO_ROOM'}
                 and requested == old['accommodationRequirement'] else 'Unterkunftsbedarf manuell geändert')
        changes.append(('ACCOMMODATION_REQUIREMENT_MANUAL', title,
                        {key: old[key] for key in keys}, {key: target.get(key) for key in keys},
                        data['accommodationRequirement'] is None))
    if has_rate:
        changes.append(('ACCOMMODATION_RATE_MANUAL', 'Unterkunftstarif manuell geändert',
                        old['accommodationRateCategory'], category, False))
    for event_type, title, before, after, released in changes:
        db.session.add(ImportSessionEvent(session_id=session.id, version_id=session.current_version_id,
            event_type=event_type, title=title,
            description=json.dumps({'personKey': person_key, 'old': before, 'new': after, 'released': released,
                                     'reason': reason, 'sourceRows': source_rows,
                                     **({'confirmedFields': confirmed_fields} if confirmed_fields and event_type == 'OPERATIVE_ACCOMMODATION_MANUAL' else {})}, ensure_ascii=False, default=str),
            username=current_user().username))
    pending = []
    for approval in session.current_approvals:
        if approval.decision == 'PENDING':
            details = json.loads(approval.quota_details_json or '{}')
            if details.get('singleRoomCandidates') or 'Single Rooms' in approval.description:
                pending.append((approval, details))
    tasks_changed = False
    for issue in preview.get('warnings', []):
        if issue['code'] == 'QUOTA_SINGLE_ROOMS_EXCEEDED' and issue.get('details', {}).get('openExcessCount', issue.get('details', {}).get('excessCount', 0)) > 0:
            details = dict(issue['details'])
            preserved = {p['personKey'] for p in details.get('preservedApprovedPeople', [])}
            details['singleRoomCandidates'] = [p for p in details['singleRoomCandidates'] if p['personKey'] not in preserved]
            details['excessCount'] = details.get('openExcessCount', details.get('excessCount', 0))
            match = next((i for i, (approval, saved) in enumerate(pending)
                          if approval.approval_type == issue['code'] and approval.description == issue['message']
                          and saved == details), None)
            if match is not None:
                pending.pop(match)
                continue
            db.session.add(ImportApproval(session_id=session.id, version_id=session.current_version_id,
                nation=session.nation, approval_type=issue['code'], description=issue['message'],
                quota_details_json=json.dumps(details, ensure_ascii=False), decision='PENDING', username=current_user().username))
            tasks_changed = True
    for approval, _ in pending:
        db.session.delete(approval)
    if tasks_changed or pending:
        db.session.flush()
        db.session.expire(session, ['approvals'])
    session.status = ('DRAFT' if preview.get('errors') else 'WAITING_FOR_NATION'
        if any(a.decision == 'PENDING' for a in session.current_approvals) else 'PROFESSIONALLY_REVIEWED')
    # Only pending tasks were rebuilt. Approved evidence is already applied.
    refresh_plan(session, preview, read_context=read_context, recalculate=False, verified_state=verified_state)
    payload = _current_session_payload(session, include_preview=True, read_context=read_context,
                                       share_detail_context=True, freshly_planned=True,
                                       include_history=request.args.get('view') != 'workspace')
    db.session.commit()
    if has_rate:
        raw = _import_session_raw_preview(session)
        if raw is not None:
            raw['accommodationRateOverrides'] = preview['accommodationRateOverrides']
            raw_target = next((person for person in raw['people'] if person.get('matchKey') == person_key), None)
            if raw_target is not None:
                raw_target.update({key: target[key] for key in ('accommodationRateCategory', 'accommodationRateSource')})
    return jsonify(payload)


@app.route('/api/import/sessions/<int:session_id>/single-room-exemptions/<path:person_key>', methods=['PATCH'])
def stage_single_room_quota_exemption(session_id, person_key):
    lock_accommodation_writes()
    """Stage an exemption in review state without changing the live person.

    The stored JSON projection and the typed confirmation cache are updated
    together because reviewers must see the same derived quota state that a
    later confirmation will consume.  Pending approval tasks are disposable
    derivations and may be rebuilt; completed decisions remain audit records and
    are only superseded when the confirmed person state is eventually applied.
    """
    session = ImportSession.query.get_or_404(session_id)
    if session.status in {'APPROVED', 'IMPORTED', 'REPLACED', 'ARCHIVED', 'CANCELLED'}:
        return jsonify({'error': 'The current import version is no longer editable'}), 409
    if not session.current_version:
        return jsonify({'error': 'Import session has no current version'}), 409
    data = request.get_json(silent=True) or {}
    reason = data.get('reason')
    if reason not in {None, 'WORLD_CHAMPION'}:
        return jsonify({'error': 'reason must be WORLD_CHAMPION or null'}), 400
    preview = json.loads(session.current_version.preview_json or '{}')
    validate_session_event(session, preview)
    _import_session_raw_preview(session)
    if person_key not in {person.get('matchKey') for person in preview.get('people', [])}:
        return jsonify({'error': 'Person is not part of the current import version'}), 404
    from excel_import import apply_single_room_quota_exemptions
    apply_single_room_quota_exemptions(preview['people'], preview.get('singleRoomQuotaExemptOverrides'), preview.get('eventId'),
        preview.get('carriedSingleRoomQuotaExemptKeys', []),
        preview.get('singleRoomQuotaExemptOverrideRevisions', {}))
    target = next(person for person in preview['people'] if person.get('matchKey') == person_key)
    if target.get('singleRoomQuotaExemptReason') == 'OTHER':
        return jsonify({'error': 'Historical OTHER requires documented workflow review'}), 409
    if (target.get('function') or '').strip().lower() != 'athlete':
        return jsonify({'error': 'World Champion status applies only to Athletes'}), 400
    audit_status(person_key, 'MANUAL_SET' if reason else 'MANUAL_REMOVE', reason, current_user().username, event_id=preview.get('eventId'), fis_code=target.get('fisCode'), person_id=target.get('existingAthleteId'), session_id=session.id)
    db.session.add(ImportSessionEvent(session_id=session.id, version_id=session.current_version_id,
        event_type='WORLD_CHAMPION_MANUAL', title='Weltmeisterstatus manuell geändert',
        description=f'{person_key}: {reason or "MANUAL_REMOVE"}', username=current_user().username))
    preview['_currentApprovalIds'] = [a.id for a in session.current_approvals]
    overrides = preview.setdefault('singleRoomQuotaExemptOverrides', {})
    from imports.identity import _build_existing_athlete_maps, _find_existing_athlete
    existing = _find_existing_athlete(target, _build_existing_athlete_maps(event_id=session.event_id))
    preview.setdefault('singleRoomQuotaExemptOverrideRevisions', {})[person_key] = persisted_manual_revision(existing)
    overrides[person_key] = reason
    preview['carriedSingleRoomQuotaExemptKeys'] = [key for key in preview.get('carriedSingleRoomQuotaExemptKeys', []) if key != person_key]
    try:
        recalculate_fis_import_preview(preview)
    except ImportValidationError as exc:
        return jsonify(exc.to_dict()), 400
    session.current_version.preview_json = json.dumps(preview, ensure_ascii=False)
    raw_preview = _import_session_raw_preview(session)
    if raw_preview is not None:
        raw_preview['_currentApprovalIds'] = [a.id for a in session.current_approvals]
        raw_preview.setdefault('singleRoomQuotaExemptOverrides', {})[person_key] = reason
        raw_preview['carriedSingleRoomQuotaExemptKeys'] = list(preview['carriedSingleRoomQuotaExemptKeys'])
        raw_preview['singleRoomQuotaExemptOverrideRevisions'] = dict(preview['singleRoomQuotaExemptOverrideRevisions'])
        recalculate_fis_import_preview(raw_preview)

    # Pending tasks are derived review state and may be rebuilt. Completed
    # decisions remain immutable; an exemption merely supersedes active use.
    other_open_approval = False
    for approval in list(session.current_approvals):
        approval_details = json.loads(approval.quota_details_json or '{}')
        is_single_approval = bool(approval_details.get('singleRoomCandidates')) or 'Single Rooms' in approval.description
        if approval.decision == 'PENDING' and is_single_approval:
            db.session.delete(approval)
        elif approval.decision == 'PENDING':
            other_open_approval = True
    db.session.flush()
    quota_issues = [issue for issue in preview.get('warnings', [])
                    if issue.get('code') == 'QUOTA_SINGLE_ROOMS_EXCEEDED'
                    and (issue.get('details') or {}).get(
                        'openExcessCount', (issue.get('details') or {}).get('excessCount', 0)) > 0]
    for issue in quota_issues:
        details = dict(issue.get('details') or {})
        is_single = issue.get('code') == 'QUOTA_SINGLE_ROOMS_EXCEEDED'
        if is_single and 'openExcessCount' in details:
            preserved_keys = {item.get('personKey') for item in details.get('preservedApprovedPeople', [])}
            details['excessCount'] = details['openExcessCount']
            details['singleRoomCandidates'] = [item for item in details.get('singleRoomCandidates', [])
                                               if item.get('personKey') not in preserved_keys]
        current = details.get('importedSingleRooms') if is_single else details.get('importedOfficials')
        allowed = details.get('singleRoomsAllowed') if is_single else details.get('officialQuota')
        db.session.add(ImportApproval(
            session_id=session.id, version_id=session.current_version_id,
            nation=session.nation, approval_type=issue.get('code', 'QUOTA'),
            description=f"{'Single Rooms' if is_single else 'Officials'} überschritten ({current} / {allowed})",
            quota_details_json=json.dumps(details, ensure_ascii=False),
            decision='PENDING', username=current_user().username))
    # Derived pending tasks were replaced; do not pass their deleted IDs to
    # the existing event-bound approval validation during refresh.
    db.session.flush()
    db.session.expire(session, ['approvals'])
    session.status = ('WAITING_FOR_NATION'
                      if quota_issues or other_open_approval
                      else 'PROFESSIONALLY_REVIEWED')
    refresh_plan(session)
    db.session.commit()
    return jsonify(_current_session_payload(session, include_preview=True))


@app.route('/api/import/approvals/<int:approval_id>', methods=['GET'])
def get_import_approval(approval_id):
    """Return the canonical, read-only projection of one business decision."""
    configured_event_id()
    approval = ImportApproval.query.get_or_404(approval_id)
    session = approval.session
    version = next((item for item in session.versions if item.id == approval.version_id), None)
    decision_details=json.loads(approval.quota_details_json or '{}')
    candidates = (decision_details.get('singleRoomCandidates') or decision_details.get('candidates') or [])
    linked = Athlete.query.filter_by(event_id=session.event_id, single_room_decision_id=approval.id).all()
    people = [{
        'id': athlete.id, 'name': f'{athlete.firstname} {athlete.lastname}'.strip(),
        'nation': athlete.nation_code, 'singleRoomStatus': athlete.single_room_status or 'NONE',
    } for athlete in linked]
    linked_names = {person['name'] for person in people}
    approved_keys = set(json.loads(approval.approved_person_keys_json or '[]'))
    for candidate in candidates:
        if candidate.get('name') not in linked_names and candidate.get('personKey') in approved_keys:
            people.append({'id': candidate.get('personKey'), 'name': candidate.get('name') or '—',
                           'nation': approval.nation, 'singleRoomStatus': None if decision_details.get('decisionKind')=='ATHLETE_QUOTA' else 'APPROVED_EXTRA'})
    payload = approval.to_dict()
    payload.update({'discipline': payload['quotaDetails'].get('family') or payload['quotaDetails'].get('discipline'), 'gender': payload['quotaDetails'].get('gender'),
                    'importVersion': version.version if version else None,
                    'importSession': {'id': str(session.id), 'nation': session.nation},
                    'people': people})
    if approval.version_id == session.current_version_id and session.status not in {'IMPORTED', 'REPLACED', 'ARCHIVED', 'CANCELLED'}:
        preview = _current_session_preview(session)
        payload['validationErrors'] = preview.get('errors', [])
        payload['isValid'] = not payload['validationErrors']
    return jsonify(payload)


@app.route('/api/import/sessions/<int:session_id>/approvals/<int:approval_id>', methods=['PATCH'])
def decide_import_approval(session_id, approval_id):
    lock_accommodation_writes()
    db.session.expire_all()
    session = ImportSession.query.get_or_404(session_id)
    if session.status == 'ARCHIVED':
        return jsonify(error='IMPORT_SESSION_CLOSED', message='Importsession geschlossen. Dateien erneut hochladen, um eine neue Prüfung zu beginnen.'), 409
    approval = ImportApproval.query.filter_by(
        id=approval_id, session_id=session.id,
        version_id=session.current_version_id,
    ).first_or_404()
    if approval.id not in {item.id for item in session.current_approvals}:
        return jsonify({'error': 'This decision has been superseded'}), 404
    if session.status == 'IMPORTED' and approval.decision != 'APPROVED':
        return jsonify(error='IMPORT_REVIEW_REQUIRED',
                       message='Für eine offene Entscheidung zuerst den aktuellen Bestand erneut prüfen.'), 409
    from imports.read_context import ImportReadContext
    from quota_history import approval_event_matches, historical_approval_evidence, preview_approval_person
    if not approval_event_matches(approval, session.event_id):
        return jsonify(error='QUOTA_REQUIREMENTS_UNREVIEWED',
                       message='Diese Entscheidung gehört zu einem anderen Prüfstand oder zu früheren Quotenregeln.'), 409
    read_context = ImportReadContext(session.event_id)
    preview = _current_session_preview(session, read_context=read_context)
    data = request.get_json(silent=True) or {}
    decision = data.get('decision')
    if decision not in {'APPROVED', 'NEW_LIST_ANNOUNCED'}:
        return jsonify({'error': 'decision must be APPROVED or NEW_LIST_ANNOUNCED'}), 400
    approval_type = data.get('approvalType')
    if decision == 'APPROVED' and approval_type not in {'NATION_APPROVED', 'ORGANIZER_APPROVED'}:
        return jsonify({'error': 'approvalType must identify the approving party'}), 400
    method = data.get('approvalMethod', 'EMAIL')
    if method not in {'EMAIL', 'PHONE'}:
        return jsonify({'error': 'approvalMethod must be EMAIL or PHONE'}), 400
    approval_by = str(data.get('approvalBy') or '').strip()
    if not approval_by:
        return jsonify({'error': 'approvalBy is required'}), 400
    try:
        approval_date = datetime.fromisoformat(str(data.get('approvalDate')).replace('Z', '+00:00')).replace(tzinfo=None)
        deadline_at = datetime.fromisoformat(str(data.get('deadlineAt')).replace('Z', '+00:00')).replace(tzinfo=None) if data.get('deadlineAt') else None
    except (TypeError, ValueError):
        return jsonify({'error': 'approvalDate or deadlineAt is invalid'}), 400
    if approval_type == 'ORGANIZER_APPROVED' and not deadline_at:
        return jsonify({'error': 'deadlineAt is required for organizer approval'}), 400
    approved_person_keys = data.get('approvedPersonKeys') or []
    details = json.loads(approval.quota_details_json or '{}')
    if details.get('decisionKind')=='ATHLETE_QUOTA':
        from athlete_quota import validated_extent
        completed=approval.decision=='APPROVED'
        current_row=next((row for row in preview.get('athleteQuotaChecks',[]) if row['evidence']['scopeDigest']==details.get('scopeDigest')),None)
        if current_row is None:
            return jsonify(error='ATHLETE_DECISION_SCOPE_STALE', message='Der Umfang dieser Athletenquote hat sich geändert. Bitte den Prüfstand neu laden.'),409
        bounds={key:current_row['uncoveredExtent'][key]+(details.get('approvedExtent',{}).get(key,0) if completed else 0) for key in ('total','M','F')}
        if decision=='APPROVED':
            try:details,approved_person_keys=validated_extent({**details,'uncoveredExtent':bounds,'candidates':current_row['evidence']['candidates']},data,allow_zero=completed)
            except ValueError as exc:return jsonify(error=str(exc)),400
            from athlete_quota_tariffs import bind_tariff_selection
            try:bind_tariff_selection(details, approved_person_keys, approval.id, current_row['approvalIds'])
            except ValueError as exc:return jsonify(error=str(exc)),400
        if completed and session.status in {'IMPORTED','ARCHIVED','REPLACED'}:
            from imports.workflow import fork_review_version
            fork_review_version(session,preview,current_user().username)
    is_single_room_approval = bool(details.get('singleRoomCandidates')) or 'Single Rooms' in approval.description
    if is_single_room_approval and decision == 'APPROVED':
        context = (approval.nation, details.get('discipline'), normalize_gender(details.get('gender')))
        other_approved = {key for key, evidence in preview.get('preservedSingleRoomApprovals', {}).items()
                          if evidence.get('decisionId') != approval.id}
        valid_keys = {person.get('personKey') for person in details.get('singleRoomCandidates', [])} - other_approved
        if approval.decision == 'APPROVED':
            maximum = len(json.loads(approval.approved_person_keys_json or '[]'))
        else:
            current_check = next((w['details'] for w in preview.get('warnings', [])
                if w['code'] == 'QUOTA_SINGLE_ROOMS_EXCEEDED'
                and (w['details'].get('nationCode'), w['details'].get('discipline'),
                     normalize_gender(w['details'].get('gender'))) == context), {})
            maximum = min(details.get('excessCount', 0),
                          current_check.get('openExcessCount', current_check.get('excessCount', 0)))
            valid_keys &= {person.get('personKey') for person in current_check.get('singleRoomCandidates', [])}
        if (not isinstance(approved_person_keys, list) or not approved_person_keys
                or any(not isinstance(key, str) for key in approved_person_keys)
                or len(set(approved_person_keys)) != len(approved_person_keys)
                or len(approved_person_keys) > maximum
                or not set(approved_person_keys) <= valid_keys):
            return jsonify(error='INVALID_SINGLE_ROOM_SELECTION',
                           message='Bitte nur Personen mit aktuell offenem EZ-Antrag bis zur zulässigen Anzahl auswählen.'), 400
        people = preview.get('evaluationPeople', preview.get('people', []))
        roster = [preview_approval_person(person, competitions_by_id=read_context.competitions_by_id) for person in people]
        evidence = historical_approval_evidence(approval)
        for key in approved_person_keys:
            matches = [current for person, current in zip(people, roster) if person.get('matchKey') == key
                       and person.get('accommodationRequirement') not in NO_BOOKABLE_DEMAND]
            if len(matches) != 1 or context not in historical_approval_groups(evidence, matches[0], key, roster):
                return jsonify(error='APPROVAL_MEMBERSHIP_UNRESOLVED',
                               message='Für eine ausgewählte Person fehlt der eindeutige aktuelle Nachweis zur EZ-Quote. Bitte die Auswahl prüfen.'), 409
    username = current_user().username
    superseded_decision_id = approval.id
    was_completed = approval.decision == 'APPROVED'
    if was_completed and decision != 'APPROVED':
        return jsonify({'error': 'A completed approval can only revise its approved persons'}), 400
    old_keys = json.loads(approval.approved_person_keys_json or '[]')
    if was_completed:
        # Never rewrite the evidence behind a completed business decision.  A
        # changed person selection becomes a new current approval while history
        # links the superseded selection; otherwise an audit performed later
        # could not reconstruct who was approved at the original decision time.
        old_names = {person.get('personKey'): person.get('name') or person.get('personKey')
                     for person in details.get('singleRoomCandidates', [])}
        db.session.add(ImportSessionEvent(
            session_id=session.id, version_id=session.current_version_id,
            approval_id=approval.id, event_type='QUOTA_DECISION_REVISED_FROM',
            title='Vorherige Quotenauswahl',
            description=', '.join(old_names.get(key, key) for key in old_keys),
            username=username))
        approval = ImportApproval(
            session_id=session.id, version_id=session.current_version_id,
            nation=approval.nation, approval_type=approval_type or approval.approval_type,
            description=approval.description, decision=decision,
            quota_details_json=json.dumps(details, ensure_ascii=False),
            approved_person_keys_json=json.dumps(approved_person_keys),
            approval_method=method, approval_by=approval_by, approval_date=approval_date,
            contact_subject=str(data.get('contactSubject') or '').strip() or None,
            cost_coverage=str(data.get('costCoverage') or '').strip() or None,
            deadline_at=deadline_at, comment=data.get('comment'), username=username)
        db.session.add(approval)
        db.session.flush()
        if is_single_room_approval and decision == 'APPROVED':
            current_preview = json.loads(session.current_version.preview_json or '{}')
            try:
                apply_active_single_room_decision(
                    details, approved_person_keys, approval.id, current_preview.get('people', []), superseded_decision_id)
            except ImportValidationError as exc:
                db.session.rollback()
                return jsonify(exc.to_dict()), 400
    else:
        approval.quota_details_json=json.dumps(details,ensure_ascii=False)
        approval.decision = decision
        approval.approval_type = approval_type or approval.approval_type
        approval.approval_method = method
        approval.approval_by = approval_by
        approval.approval_date = approval_date
        approval.contact_subject = str(data.get('contactSubject') or '').strip() or None
        approval.cost_coverage = str(data.get('costCoverage') or '').strip() or None
        approval.deadline_at = deadline_at
        approval.approved_person_keys_json = json.dumps(approved_person_keys)
        approval.comment = data.get('comment')
        approval.username = username
        approval.created_at = datetime.utcnow()
    if not was_completed:
        session.status = ('EXCEPTION_APPROVED'
                          if all(a.decision == 'APPROVED' for a in session.current_approvals)
                          else 'WAITING_FOR_NATION')
    db.session.add(ImportSessionEvent(session_id=session.id, version_id=session.current_version_id, event_type='NATION_CONTACT',
        title=f'Rückfrage an Nation per {"E-Mail" if method == "EMAIL" else "Telefon"}',
        description=f'{approval_by}' + (f' · {data.get("contactSubject")}' if data.get('contactSubject') else ''),
        username=username))
    result_title = ('Neue Meldeliste angekündigt' if decision == 'NEW_LIST_ANNOUNCED' else
                    ('Organisatorische Freigabe' if approval_type == 'ORGANIZER_APPROVED' else 'Ausnahme durch Nation genehmigt'))
    person_count = len(approved_person_keys)
    selected_names = {person.get('personKey'): person.get('name') or person.get('personKey')
                      for person in details.get('singleRoomCandidates', [])}
    db.session.add(ImportSessionEvent(session_id=session.id, version_id=session.current_version_id,
        approval_id=approval.id,
        event_type='QUOTA_DECISION_REVISED' if was_completed else 'QUOTA_DECISION',
        title='Quotenauswahl geändert' if was_completed else result_title,
        description=(', '.join(selected_names.get(key, key) for key in approved_person_keys)
                     if was_completed else
                     f'{person_count} betroffene {"Person" if person_count == 1 else "Personen"}'),
        username=username))
    db.session.add(ImportSessionEvent(session_id=session.id, version_id=session.current_version_id, event_type='STATUS_CHANGED',
        title='Status', description='Warten auf Nation' if decision == 'NEW_LIST_ANNOUNCED' else 'Ausnahme genehmigt',
        username=username))
    db.session.flush()
    if is_single_room_approval and decision == 'APPROVED':
        for key in approved_person_keys:
            db.session.add(ImportSessionEvent(session_id=session.id, version_id=session.current_version_id,
                approval_id=approval.id, event_type='SINGLE_ROOM_PERSON_APPROVED',
                title='Zusätzliches Einzelzimmer genehmigt', description=str(key), username=username))
        # A completed batch remains immutable; the remainder is a new task.
        if was_completed:
            db.session.expire(session, ['approvals', 'history'])
        previous_status = session.status
        reconcile_single_room_tasks(session)
        if was_completed and not any(a.decision == 'PENDING' for a in session.current_approvals):
            session.status = previous_status
    refresh_plan(session)
    db.session.commit()
    return jsonify(_current_session_payload(session, include_preview=True))


def reconcile_single_room_tasks(session, preview=None):
    if preview is None:
        preview = _current_session_preview(session)
    for item in list(session.current_approvals):
        details = json.loads(item.quota_details_json or '{}')
        if item.decision == 'PENDING' and (details.get('singleRoomCandidates') or 'Single Rooms' in item.description):
            db.session.delete(item)
    db.session.flush()
    for issue in preview.get('warnings', []):
        if issue.get('code') != 'QUOTA_SINGLE_ROOMS_EXCEEDED':
            continue
        details = dict(issue['details'])
        remaining = details.get('openExcessCount', details.get('excessCount', 0))
        if not remaining:
            continue
        approved = {p['personKey'] for p in details.get('preservedApprovedPeople', [])}
        details['singleRoomCandidates'] = [p for p in details['singleRoomCandidates'] if p['personKey'] not in approved]
        details['excessCount'] = remaining
        db.session.add(ImportApproval(session_id=session.id, version_id=session.current_version_id,
            nation=session.nation, approval_type='QUOTA_SINGLE_ROOMS_EXCEEDED',
            description=f"Zusätzliche EZ · {details['discipline']} · {details['gender']}",
            quota_details_json=json.dumps(details, ensure_ascii=False), decision='PENDING', username=current_user().username))
    db.session.flush()
    db.session.expire(session, ['approvals'])
    session.status = 'WAITING_FOR_NATION' if any(a.decision != 'APPROVED' for a in session.current_approvals) else 'EXCEPTION_APPROVED'


@app.route('/api/import/sessions/<int:session_id>/nn-preview',methods=['POST'])
def preview_import_nn_planning(session_id):
    # Read-only POST: no decision, forecast, session or audit mutation.
    configured_event_id()
    session=ImportSession.query.get_or_404(session_id)
    data=request.get_json(silent=True) or {}
    if not session.current_version or str(data.get('versionId'))!=str(session.current_version_id) or session.status in {'CANCELLED','REPLACED'}:
        return jsonify(error='STALE_PREVIEW',message='Aktuelle Importversion neu laden.'),409
    from arrival_planning import import_projection
    try:
        live=session.status in {'IMPORTED','ARCHIVED'}
        preview={} if live else _current_session_preview(session)
        if not live:verify_plan(preview,(preview.get('_workflow') or {}).get('plan'))
        return jsonify(import_projection(session,preview,{},live=live,choices=data.get('nnPlanning',[])))
    except ImportValidationError as exc:
        return jsonify(exc.to_dict()),409


@app.route('/api/import/sessions/<int:session_id>/nn-planning',methods=['POST'])
def decide_import_nn_planning(session_id):
    lock_accommodation_writes()
    session=ImportSession.query.filter_by(id=session_id).with_for_update().first_or_404()
    data=request.get_json(silent=True) or {}
    if session.status not in {'IMPORTED','ARCHIVED'} or str(data.get('versionId'))!=str(session.current_version_id):
        return jsonify(error='STALE_PREVIEW',message='Nur den aktuell übernommenen Bestand bearbeiten.'),409
    from arrival_planning import import_projection,prepare_import_decisions,apply_import_decisions
    try:
        decisions=prepare_import_decisions(session,import_projection(session,{}, {},live=True),data.get('nnPlanning',[]))
        apply_import_decisions(session,decisions,current_user().username)
        db.session.commit()
        return jsonify(_current_session_payload(session,include_preview=True))
    except ImportValidationError as exc:
        db.session.rollback();return jsonify(exc.to_dict()),409
    except Exception:
        db.session.rollback();app.logger.exception('NN decision rolled back')
        return jsonify(error='NN_PLANNING_FAILED',message='NN-Planung vollständig zurückgerollt.'),400


@app.route('/api/import/sessions/<int:session_id>/approve', methods=['POST'])
def approve_import_session(session_id):
    lock_accommodation_writes()
    db.session.expire_all()
    session = ImportSession.query.filter_by(id=session_id).with_for_update().first_or_404()
    data = request.get_json(silent=True) or {}
    accept_open = data.get('acceptOpenDecisions') is True
    review = None
    from imports.read_context import ImportReadContext
    takeover = 'takeoverDigest' in data
    read_context = ImportReadContext(session.event_id) if takeover else None
    if session.current_version and (json.loads(session.current_version.preview_json or '{}').get('_workflow') or {}).get('plan'):
        try:
            already_approved = takeover and session.status == 'APPROVED'
            review = require_review(session, approved=already_approved, accept_open_decisions=accept_open,
                                    allow_withholding=takeover and accept_open and not already_approved, read_context=read_context)
        except ImportValidationError as exc:
            return jsonify({**exc.to_dict(), 'validationErrors': [{'code': exc.code, 'message': str(exc)}]}), 409
    preview = review[0] if takeover and review else _current_session_preview(session, read_context=read_context)
    if preview.get('errors'):
        return jsonify({'error': 'Blockierende Fehler müssen zuerst behoben werden.',
                        'validationErrors': preview['errors']}), 409
    if not accept_open and any(approval.decision != 'APPROVED' for approval in session.current_approvals):
        return jsonify({'error': 'Alle erforderlichen Entscheidungen müssen getroffen werden.'}), 409
    if session.status in {'IMPORTED', 'REPLACED', 'ARCHIVED'}:
        return jsonify({'error': 'Diese Session kann nicht mehr freigegeben werden.'}), 409
    try:stored,workflow,plan=review or require_review(session, accept_open_decisions=accept_open)
    except ImportValidationError as exc:return jsonify({**exc.to_dict(),'validationErrors':[{'code':exc.code,'message':str(exc)}]}),409
    if data.get('planDigest')!=plan['digest'] or data.get('snapshotScope',plan['snapshotScope'])!=plan['snapshotScope']:
        return jsonify(error='IMPORT_SCOPE_CONFIRMATION_REQUIRED',message='Aktuellen Ersetzungsbereich und Änderungsplan bestätigen.'),409
    if 'takeoverDigest' in data:
        if str(data.get('expectedVersionId')) != str(session.current_version_id):
            return jsonify(error='STALE_PREVIEW', message='Die Importversion wurde geändert.'), 409
        if session.status == 'APPROVED':
            if data['takeoverDigest'] != plan['digest']:
                return jsonify(error='STALE_PREVIEW', message='Der Übernahmeumfang hat sich geändert.'), 409
            return jsonify(_current_session_payload(session, include_preview=True, share_detail_context=True))
        from imports.change_plan import build_plan
        try:
            plan = build_plan(stored, read_context, version=session.current_version,
                              preserve_protected_removals=True)
        except ImportValidationError as exc:
            return jsonify(exc.to_dict()), 409
        if data['takeoverDigest'] != plan['digest']:
            return jsonify(error='STALE_PREVIEW', message='Der Übernahmeumfang hat sich geändert.'), 409
        workflow['plan'] = plan
    if plan['requiresDestructiveConfirmation'] and data.get('confirmDestructiveChanges') is not True:
        return jsonify(error='IMPORT_DELETION_CONFIRMATION_REQUIRED',message='Entfernungen einschließlich Buchungsfolgen ausdrücklich bestätigen.'),409
    requirements = quota_requirement_errors(preview, session.current_approvals, require_approved=not accept_open)
    if requirements and takeover and accept_open and any(item.get('name') for item in preview.get('withheldPeople', [])):
        # A narrower roster can change the evidence for pending tasks. Refresh
        # those tasks only after the user confirmed the exact write set.
        from athlete_quota import reconcile_tasks
        reconcile_single_room_tasks(session, preview)
        reconcile_tasks(session, preview)
        requirements = quota_requirement_errors(preview, session.current_approvals, require_approved=False)
        if not requirements:
            try:
                updated = build_plan(stored, read_context, version=session.current_version,
                                     preserve_protected_removals=True)
                if any(updated[key] != plan[key] for key in ('people', 'memberships', 'operations')):
                    raise ImportValidationError('STALE_PREVIEW', 'Der Übernahmeumfang hat sich geändert.')
            except ImportValidationError as exc:
                db.session.rollback()
                return jsonify(exc.to_dict()), 409
            workflow['plan'] = plan = updated
    if requirements:
        db.session.rollback()
        return jsonify(error='QUOTA_REQUIREMENTS_UNREVIEWED',
                       message='Offene Quotenprüfung konnte nicht für den Änderungsplan dokumentiert werden.',
                       validationErrors=requirements), 409
    from arrival_planning import import_projection,prepare_import_decisions
    from quota_rules import fingerprint
    try:
        nn=prepare_import_decisions(session,import_projection(session,stored,{}),data.get('nnPlanning',[]))
    except ImportValidationError as exc:
        db.session.rollback();return jsonify(exc.to_dict()),409
    workflow.update(nnPlanning=nn,nnPlanningDigest=fingerprint(nn))
    workflow.update(state='APPROVED',approvedDigest=plan['digest'],confirmedScope=plan['snapshotScope'],
        destructiveConfirmed=data.get('confirmDestructiveChanges') is True, acceptOpenDecisions=accept_open)
    if takeover and stored.get('withheldPeople'):
        stored = load_version_preview(session.current_version)
    stored['_workflow']=workflow
    session.current_version.preview_json=encoded(stored)
    session.status, session.approved_at = 'APPROVED', datetime.utcnow()
    session.approved_by = current_user().username
    db.session.add(ImportSessionEvent(session_id=session.id, version_id=session.current_version_id, event_type='APPROVED',
        title='Import freigegeben', description=('Übernahme mit offenen Entscheidungen bestätigt.' if accept_open
                     else 'Technische und fachliche Prüfung abgeschlossen.'),
        username=current_user().username))
    db.session.commit()
    return jsonify(_current_session_payload(session, include_preview=True, share_detail_context=True))


@app.route('/api/import/sessions/<int:session_id>/import', methods=['POST'])
def import_approved_session(session_id):
    lock_accommodation_writes()
    lock_import_snapshot()
    db.session.expire_all()
    session=ImportSession.query.filter_by(id=session_id).with_for_update().first_or_404()
    data=request.get_json(silent=True) or {}
    if not session.current_version:return jsonify(error='IMPORT_REVIEW_REQUIRED',message='Keine aktuelle Prüfversion.'),409
    if data.get('versionId') is not None and str(data['versionId'])!=str(session.current_version_id):
        return jsonify(error='STALE_PREVIEW',message='Es gibt eine neuere Importversion.'),409
    if session.status in {'APPROVED','IMPORTED'} and data.get('versionId') is None and data.get('previewToken')!=session.current_version.preview_token:
        return jsonify(error='IMPORT_VERSION_REQUIRED',message='Die ausdrücklich geprüfte Importversion muss angegeben werden.'),409
    done=completed_result(session)
    if session.status=='IMPORTED' and done:
        g.atomic_import_audit=True
        return jsonify({**done,'session':session.to_dict(),'idempotent':True})
    if session.status!='APPROVED' or not session.approved_at:
        return jsonify(error='Die Session muss vor dem Import explizit freigegeben werden.'),409
    try:
        preview,workflow,plan=require_review(session,approved=True)
        if data.get('planDigest') is not None and data['planDigest'] != plan['digest']:
            raise ImportValidationError('STALE_PREVIEW', 'Der bestätigte Übernahmeumfang hat sich geändert.')
        requirements = quota_requirement_errors(preview, session.current_approvals,
                                               require_approved=workflow.get('acceptOpenDecisions') is not True)
        if preview.get('errors') or requirements:
            raise ImportValidationError('QUOTA_REQUIREMENTS_UNREVIEWED','Aktuelle Validierung benötigt eine neue Prüfung.',details={'requirements':requirements})
        decisions={key:a.id for a in session.current_approvals if a.decision=='APPROVED' and a.approval_type in {
            'NATION_APPROVED','ORGANIZER_APPROVED','PRESERVED_APPROVED_EXTRA'} for key in json.loads(a.approved_person_keys_json or '[]') if json.loads(a.quota_details_json or '{}').get('decisionKind')!='ATHLETE_QUOTA'}
        decisions.update({key:value['decisionId'] for key,value in preview.get('preservedSingleRoomApprovals',{}).items()})
        token=session.current_version.preview_token
        result=confirm_fis_import(token,decisions,confirmer=current_user().username,persisted_preview=preview,change_plan=plan)
        from arrival_planning import apply_import_decisions
        from quota_rules import fingerprint
        if workflow.get('nnPlanning'):
            if fingerprint(workflow['nnPlanning'])!=workflow.get('nnPlanningDigest'):
                raise ImportValidationError('STALE_PREVIEW','NN-Entscheidung wurde nach Freigabe geändert.')
            apply_import_decisions(session,workflow['nnPlanning'],current_user().username)
        session.status,session.imported_at='IMPORTED',datetime.utcnow()
        workflow.update(state='IMPORTED',result=result)
        if preview.get('withheldPeople'):
            preview = load_version_preview(session.current_version)
        preview['_workflow']=workflow
        session.current_version.preview_json=encoded(preview)
        db.session.add(ImportSessionEvent(session_id=session.id,version_id=session.current_version_id,event_type='IMPORTED',
            title=f'Version {session.current_version.version} importiert',
            description=encoded({'summary':result['summary'],'planDigest':plan['digest'],
                'removedPeople':plan['people']['remove'],'approvalEvidence':plan['approvalEvidence']}),username=current_user().username))
        user=current_user()
        db.session.add(AuditEvent(username=user.username,display_name=getattr(user,'display_name',None),
            email=getattr(user,'email',None),groups_json=json.dumps(list(getattr(user,'groups',[]))),
            action='import',entity_type='import',entity_id=str(session.id),request_id=getattr(g,'request_id',str(uuid.uuid4())),
            method='POST',path=request.path,activity='Import durchgeführt',category='Import',entity_label=session.nation,
            details_json=encoded(result['summary']),entity_refs_json=event_audit_refs({'importSessionId':str(session.id),'eventId':str(session.event_id)}, session.event_id)))
        from imports.change_plan import digest, state
        db.session.flush()
        workflow['importedStateFingerprint'] = digest(state(session.event_id, session.nation))
        session.current_version.preview_json = encoded(preview)
        db.session.commit()
        g.atomic_import_audit=True
        PREVIEW_STORE.pop(token,None)
        return jsonify({**result,'session':session.to_dict()})
    except ImportValidationError as exc:
        db.session.rollback()
        return jsonify(exc.to_dict()),409
    except Exception:
        db.session.rollback()
        app.logger.exception('Atomic FIS import failed')
        return jsonify(error='IMPORT_FAILED',message='Import vollständig zurückgerollt.'),400


@app.route('/api/import/sessions/<int:session_id>/archive', methods=['POST'])
def archive_import_session(session_id):
    lock_accommodation_writes()
    db.session.expire_all()
    session = ImportSession.query.filter_by(id=session_id).with_for_update().first_or_404()
    data = request.get_json(silent=True) or {}
    if str(data.get('versionId')) != str(session.current_version_id):
        return jsonify(error='STALE_PREVIEW', message='Die aktuelle Importsession muss ausdrücklich bestätigt werden.'), 409
    if session.status == 'ARCHIVED':
        return jsonify(session.to_dict())
    session.status, session.archived_at = 'ARCHIVED', datetime.utcnow()
    session.approved_at = session.approved_by = None
    # Keep every saved preview and approval immutable; end the entire source set.
    boundary = max(session.versions, key=lambda v: v.version, default=None)
    db.session.add(ImportSessionEvent(session_id=session.id, version_id=boundary.id if boundary else None,
        event_type='ARCHIVED', title='Importsession geschlossen',
        description='Gesamter Nationsworkflow beendet. Bereits importierte Daten und historische Entscheidungen bleiben unverändert.',
        username=current_user().username))
    db.session.commit()
    for version in session.versions:
        PREVIEW_STORE.pop(version.preview_token, None)
    return jsonify(session.to_dict())


@app.route('/api/import/sessions/<int:session_id>/cancel', methods=['POST'])
def cancel_import_session(session_id):
    lock_accommodation_writes()
    db.session.expire_all()
    session=ImportSession.query.filter_by(id=session_id).with_for_update().first_or_404()
    current=session.current_version
    if not current or session.status in {'IMPORTED','REPLACED','ARCHIVED'}:
        return jsonify(error='Eine abgeschlossene Session kann nicht abgebrochen werden.'),409
    data=request.get_json(silent=True) or {}
    if str(data.get('versionId'))!=str(current.id):
        return jsonify(error='STALE_PREVIEW',message='Die abzubrechende Prüfversion muss ausdrücklich angegeben werden.'),409
    preview=load_version_preview(current)
    preview.setdefault('_workflow',{})['state']='CANCELLED'
    current.preview_json=encoded(preview)
    from imports.workflow import submission_heads, versions_after_archive
    imported_version_ids={h.version_id for h in session.history if h.event_type=='IMPORTED'}
    previous=list(submission_heads(session).values())
    if not previous:
        previous=[v for v in versions_after_archive(session) if v.id!=current.id and v.id in imported_version_ids]
    db.session.add(ImportSessionEvent(session_id=session.id,version_id=current.id,event_type='CANCELLED',
        title='Aktuelle Prüfversion abgebrochen',description='Frühere Versionen, Genehmigungen und operative Daten bleiben erhalten.',username=current_user().username))
    if previous:
        session.current_version=max(previous,key=lambda v:v.version)
        prior=json.loads(session.current_version.preview_json or '{}')
        session.status='IMPORTED' if (prior.get('_workflow') or {}).get('state')=='IMPORTED' or session.current_version.id in imported_version_ids else 'DRAFT' if prior.get('errors') else 'PROFESSIONALLY_REVIEWED'
    else:
        session.status='CANCELLED'
    session.approved_at=session.approved_by=None
    session.error_message=None
    db.session.commit()
    PREVIEW_STORE.pop(current.preview_token,None)
    return jsonify(_current_session_payload(session,include_preview=True))


@app.route('/api/import/sessions/<int:session_id>/recheck',methods=['POST'])
def recheck_import_session(session_id):
    lock_accommodation_writes()
    return _recheck_import_session(session_id, request.get_json(silent=True) or {}, commit=True)


def _recheck_import_session(session_id, data, *, commit):
    db.session.flush()
    db.session.expire_all()
    session=ImportSession.query.filter_by(id=session_id).with_for_update().first_or_404()
    if session.status == 'ARCHIVED':
        return jsonify(error='IMPORT_SESSION_CLOSED', message='Importsession geschlossen. Dateien erneut hochladen, um eine neue Prüfung zu beginnen.'), 409
    if not session.current_version:return jsonify(error='IMPORT_REVIEW_REQUIRED'),409
    if 'expectedVersionId' in data and str(data['expectedVersionId']) != str(session.current_version_id):
        return jsonify(error='STALE_PREVIEW', message='Die Importversion wurde geändert. Bitte Prüfstand neu laden.'), 409
    if ('officialFieldReview' in data or 'staySectionsPersonKey' in data) and (not data.get('sourceVersionIds') or data.get('sourceVersionId') is not None):
        return jsonify(error='STALE_PREVIEW', message='Bitte den gemeinsamen Entwurf erneut öffnen.'), 409
    from imports.read_context import ImportReadContext
    from imports.workflow import review_approvals
    withheld = set()
    if session.status == 'IMPORTED':
        previous = load_version_preview(session.current_version)
        withheld = {item['groupKey'] for item in previous.get('_workflow', {}).get('plan', {}).get('people', {}).get('withheld', [])
                    if item.get('groupKey') and item.get('name')}
    source_version=None
    read_context=None
    composed=None
    if data.get('sourceVersionIds') is not None:
        from imports.workflow import submission_heads, merge_submission_previews
        identities=data['sourceVersionIds']
        heads={str(v.id):v for v in submission_heads(session).values()}
        if not isinstance(identities,list) or not identities or len(set(map(str,identities)))!=len(identities) or any(str(i) not in heads for i in identities):
            return jsonify(error='STALE_PREVIEW',message='Nur aktuelle Teilmeldungen dieser Nation auswählen.'),409
        versions=[heads[str(i)] for i in identities]
        read_context = ImportReadContext(session.event_id)
        if 'officialFieldReview' in data or 'staySectionsPersonKey' in data:
            command = data.get('officialFieldReview', {})
            previous = load_version_preview(session.current_version)
            if (not isinstance(command, dict) or len(versions) != 2 or not previous.get('submissionSources')
                    or set(previous['submissionSources'].values()) != {version.id for version in versions}
                    or session.status in {'APPROVED', 'IMPORTED', 'REPLACED', 'CANCELLED'}
                    or str(data.get('versionId')) != str(session.current_version_id) or not data.get('planDigest')):
                return jsonify(error='STALE_PREVIEW', message='Bitte den gemeinsamen Entwurf erneut öffnen.'), 409
            try:
                reason, _ = check_import_correction(session, previous, data)
                fresh = merge_submission_previews(versions, read_context=read_context)
                if 'staySectionsPersonKey' in data:
                    from imports.shared_accommodation import confirm_stay_sections
                    section_review = confirm_stay_sections(session, fresh, previous, data['staySectionsPersonKey'],
                                                           read_context, current_user().username, reason,
                                                           rows=data.get('staySections'))
                else:
                    record_import_official_fields(session, fresh, command.get('personKey'),
                                                  command.get('fields', [command]), reason)
                    read_context.merged_previews.clear()
            except ImportValidationError as exc:
                db.session.rollback()
                return jsonify({**exc.to_dict(), 'field': (exc.details or {}).get('field')}), 409
        composed=merge_submission_previews(versions, read_context=read_context)
        if withheld or session.status not in {'IMPORTED', 'REPLACED', 'CANCELLED'}:
            previous = load_version_preview(session.current_version)
            if (previous.get('submissionSources') == composed['submissionSources']
                    and previous.get('submissionSourceDigests') == composed['submissionSourceDigests']):
                # A recheck of precisely the same source versions must not discard
                # staged corrections. Recalculation still validates each command
                # against the current operational state and original evidence.
                for field in ('accommodationRequirementOverrides', 'accommodationRateOverrides',
                              'operativeAccommodationOverrides', 'staySectionReviews'):
                    overrides = previous.get(field, {})
                    composed.setdefault(field, {}).update(
                        {key: value for key, value in overrides.items() if not withheld or key in withheld})
                if 'staySectionsPersonKey' in data:
                    composed['staySectionReviews'][data['staySectionsPersonKey']] = section_review
        source_version=versions[0]
    if data.get('sourceVersionId') is not None:
        from imports.workflow import submission_heads
        source_version=next((v for v in submission_heads(session).values() if str(v.id)==str(data['sourceVersionId'])),None)
        if source_version is None:
            return jsonify(error='STALE_PREVIEW',message='Teilmeldung ist nicht mehr aktuell oder gehört zu einer anderen Session.'),409
    preview=composed or load_version_preview(source_version or session.current_version)
    if withheld and not source_version:
        for field in ('accommodationRequirementOverrides', 'accommodationRateOverrides',
                      'operativeAccommodationOverrides', 'staySectionReviews'):
            if field in preview:
                preview[field] = {key: value for key, value in preview[field].items() if key in withheld}
    active_revision=accommodation_rule_event(db.session.get(Event,session.event_id)).quota_rules_revision
    if source_version or session.status in {'IMPORTED','ARCHIVED','REPLACED','CANCELLED'} or preview.get('quotaRulesRevision',1)!=active_revision:
        from imports.workflow import fork_review_version, imported_submission_ids
        preview=fork_review_version(session,preview,current_user().username,source_version=source_version,
            preserve_overrides=bool((withheld and not source_version) or
                                    source_version and (composed or source_version.id not in imported_submission_ids(session))))
    session.status='PROFESSIONALLY_REVIEWED'
    read_context = read_context or ImportReadContext(session.event_id)
    preview = refresh_plan(session, preview, read_context=read_context)
    # This only replaces pending tasks. Approved evidence and the booking
    # snapshot already informed the preview, but the plan needs the new task IDs.
    reconcile_single_room_tasks(session, preview)
    if {a.id for a in review_approvals(session, preview)} != set(preview['_currentApprovalIds']):
        preview = refresh_plan(session, preview, read_context=read_context, recalculate=False)
    if source_version and not session.current_approvals:
        session.status='PROFESSIONALLY_REVIEWED'
    from import_control import build_import_control, record_clarification_corrections
    if any(entry.event_type == 'NATION_QUESTION' for entry in session.history):
        control = build_import_control(preview, read_context)
        record_clarification_corrections(session, preview, control, current_user().username)

    db.session.add(ImportSessionEvent(session_id=session.id,version_id=session.current_version_id,event_type='RECHECKED',
        title='Geparste Meldung erneut geprüft',description='Aktueller Datenstand, keine Personenänderung. Excel wird nicht erneut geparst.',username=current_user().username))
    db.session.flush()
    db.session.expire(session, ['history'])
    response = jsonify(_current_session_payload(session, include_preview=True, read_context=read_context,
                                               share_detail_context=True, freshly_planned=True))
    if commit:
        db.session.commit()
    return response


@app.route('/api/import/sessions/<int:session_id>/history', methods=['POST'])
def add_import_session_history(session_id):
    lock_accommodation_writes()
    session = ImportSession.query.filter_by(id=session_id).populate_existing().with_for_update().first_or_404()
    data = request.get_json(silent=True) or {}
    if data.get('officialLinkAction')=='CONFIRM':
        from imports.official_links import confirm_links
        try:confirm_links(session,data,current_user().username)
        except ImportValidationError as exc:return jsonify(exc.to_dict()),409
        except (TypeError,ValueError) as exc:return jsonify(error='INVALID_OFFICIAL_LINK',message=str(exc)),409
        db.session.commit()
        from excel_import import PREVIEW_STORE
        PREVIEW_STORE.pop(data.get('token'),None)
        return jsonify(_current_session_payload(session,include_preview=True)),201
    if 'clarificationAction' in data:
        if not session.current_version:
            return jsonify(error='IMPORT_REVIEW_REQUIRED'),409
        from import_control import build_import_control, document_nation_clarification
        from imports.read_context import ImportReadContext
        context = ImportReadContext(session.event_id)
        preview = _current_session_preview(session, read_context=context)
        try:
            document_nation_clarification(session, data, preview, build_import_control(preview, context), current_user().username)
        except (ValueError, TypeError) as exc:
            return jsonify(error='INVALID_NATION_CLARIFICATION', message=str(exc)), 409
        db.session.commit()
        return jsonify(_current_session_payload(session, include_preview=True)), 201
    if data.get('waitingForNation') and session.status in {'APPROVED','IMPORTED','REPLACED','ARCHIVED','CANCELLED'}:
        return jsonify(error='IMPORT_SESSION_LOCKED'),409
    description = str(data.get('description') or '').strip()
    if not description:
        return jsonify({'error': 'description is required'}), 400
    event = ImportSessionEvent(session_id=session.id,
        version_id=session.current_version.id if session.current_version else None, event_type='NOTE',
        title=str(data.get('title') or 'Rücksprache dokumentiert'), description=description,
        username=current_user().username)
    db.session.add(event)
    if data.get('waitingForNation'):
        session.status = 'WAITING_FOR_NATION'
    db.session.commit()
    return jsonify(session.to_dict(include_preview=True)), 201


@app.route('/api/import/excel', methods=['POST'])
@app.route('/api/import/excel/', methods=['POST'])
@app.route('/import/excel', methods=['POST'])
@app.route('/import/excel/', methods=['POST'])
def import_excel():
    return jsonify({
        'error': 'Legacy single-file import has been replaced. Use /api/import/fis/preview and /api/import/fis/confirm with both FIS files.'
    }), 410


def import_data_from_csv(csv_content):
    """Parse and import CSV data"""
    from event_ownership_runtime import require_isolated_legacy_database
    require_isolated_legacy_database(app)
    lines = csv_content.strip().split('\n')

    # Find section boundaries
    sections = {}
    current_section = None

    for i, line in enumerate(lines):
        line_lower = line.lower().strip()
        if line_lower.startswith('zimmertyp'):
            current_section = 'room_types'
            sections[current_section] = {'start': i, 'headers': lines[i].split()}
        elif line_lower.startswith('hotel'):
            current_section = 'hotels'
            sections[current_section] = {'start': i, 'headers': lines[i].split()}
        elif line_lower.startswith('disziplin'):
            current_section = 'events'
            sections[current_section] = {'start': i, 'headers': lines[i].split()}
        elif line_lower.startswith('athlets'):
            current_section = 'athletes'
            sections[current_section] = {'start': i, 'headers': lines[i].split()}
        elif line_lower.startswith('roomlist'):
            current_section = 'roomlist'
            sections[current_section] = {'start': i, 'headers': lines[i].split()}

    # Import Room Types
    if 'room_types' in sections:
        import_room_types(lines, sections['room_types'], sections.get('hotels', {}).get('start', len(lines)))

    # Import Hotels
    if 'hotels' in sections:
        import_hotels(lines, sections['hotels'], sections.get('events', {}).get('start', len(lines)))

    # Import Events
    if 'events' in sections:
        import_events(lines, sections['events'], sections.get('athletes', {}).get('start', len(lines)))

    # Import Athletes
    if 'athletes' in sections:
        import_athletes(lines, sections['athletes'], sections.get('roomlist', {}).get('start', len(lines)))

    db.session.commit()


def import_room_types(lines, section_info, end_line):
    """Import room types"""
    from event_ownership_runtime import require_isolated_legacy_database
    require_isolated_legacy_database(app)
    RoomType.query.delete()

    for i in range(section_info['start'] + 1, end_line):
        if not lines[i].strip():
            continue

        parts = lines[i].split()
        if len(parts) >= 4:
            try:
                # Format: Zimmertyp ZimmerTypID Zimmer MaxPersonen
                # Example: 1 DZ / DU 2
                zimmer_typ_id = int(parts[0])
                zimmer_name = ' '.join(parts[1:-1])
                max_persons = int(parts[-1])

                room_type = RoomType(
                    name=zimmer_name,
                    max_persons=max_persons
                )
                db.session.add(room_type)
            except (ValueError, IndexError):
                continue

    db.session.flush()


def import_hotels(lines, section_info, end_line):
    """Import hotels and room inventories"""
    from event_ownership_runtime import require_isolated_legacy_database
    require_isolated_legacy_database(app)
    hotels_dict = {}

    for i in range(section_info['start'] + 1, end_line):
        if not lines[i].strip():
            continue

        parts = lines[i].split()
        if len(parts) < 8:
            continue

        try:
            hotel_name = parts[0]
            zimmer_typ = parts[1]
            von = datetime.strptime(parts[2], '%d.%m.%Y').date()
            bis = datetime.strptime(parts[3], '%d.%m.%Y').date()
            zimmer_count = int(parts[4])
            ort = parts[5]
            region = parts[6]
            hp = parts[7].lower() == 'ja'
            sr = parts[8].lower() == 'ja' if len(parts) > 8 else False

            # Get or create hotel
            if hotel_name not in hotels_dict:
                hotel = event_query(Hotel).filter_by(name=hotel_name).first()
                if not hotel:
                    hotel = Hotel(
                        name=hotel_name,
                        location=ort,
                        region=region
                    )
                    db.session.add(hotel)
                    db.session.flush()
                hotels_dict[hotel_name] = hotel
            else:
                hotel = hotels_dict[hotel_name]

            # Find room type
            room_type = RoomType.query.filter_by(name=zimmer_typ).first()
            if not room_type:
                # Create if not exists
                max_persons = 2 if 'DZ' in zimmer_typ or 'APP' in zimmer_typ else 1
                room_type = RoomType(name=zimmer_typ, max_persons=max_persons)
                db.session.add(room_type)
                db.session.flush()

            # Create inventory
            inventory = HotelRoomInventory(
                hotel_id=hotel.id,
                room_type_id=room_type.id,
                available_from=von,
                available_until=bis,
                room_count=zimmer_count,
                has_half_board=hp,
                has_sr=sr
            )
            db.session.add(inventory)

        except (ValueError, IndexError) as e:
            print(f"Error importing hotel line {i}: {e}")
            continue

    db.session.flush()


def import_events(lines, section_info, end_line):
    """Import events and room demands"""
    from event_ownership_runtime import require_isolated_legacy_database
    require_isolated_legacy_database(app)
    events_dict = {}

    for i in range(section_info['start'] + 1, end_line):
        if not lines[i].strip():
            continue

        parts = lines[i].split()
        if len(parts) < 5:
            continue

        try:
            discipline = parts[0]
            zimmer_typ = parts[1]
            von = datetime.strptime(parts[2], '%d.%m.%Y').date()
            bis = datetime.strptime(parts[3], '%d.%m.%Y').date()
            zimmer_count = int(parts[4])

            # Get or create event
            event_key = f"{discipline}_{von}_{bis}"
            if event_key not in events_dict:
                event = AccommodationEvent(
                    discipline=discipline,
                    start_date=von,
                    end_date=bis
                )
                db.session.add(event)
                db.session.flush()
                events_dict[event_key] = event
            else:
                event = events_dict[event_key]

            # Find room type
            room_type = RoomType.query.filter_by(name=zimmer_typ).first()
            if room_type:
                demand = EventRoomDemand(
                    event_id=event.id,
                    room_type_id=room_type.id,
                    room_count=zimmer_count
                )
                db.session.add(demand)

        except (ValueError, IndexError) as e:
            print(f"Error importing event line {i}: {e}")
            continue

    db.session.flush()


def import_athletes(lines, section_info, end_line):
    """Import athletes"""
    from event_ownership_runtime import require_isolated_legacy_database
    require_isolated_legacy_database(app)
    event_query(Athlete).delete()

    for i in range(section_info['start'] + 1, end_line):
        if not lines[i].strip():
            continue

        parts = lines[i].split()
        if len(parts) < 6:
            continue

        try:
            athlete = Athlete(
                function=parts[0] if parts[0] else None,
                competitor_id=parts[1] if len(parts) > 1 else None,
                accred_id=parts[2] if len(parts) > 2 else None,
                fis_code=parts[3] if len(parts) > 3 else None,
                lastname=parts[4] if len(parts) > 4 else '',
                firstname=parts[5] if len(parts) > 5 else '',
                nation_code=parts[6] if len(parts) > 6 else '',
                for_gender=parts[7] if len(parts) > 7 else None,
                gender=parts[8] if len(parts) > 8 else None,
                phone=parts[9] if len(parts) > 9 else None,
                email=parts[10] if len(parts) > 10 else None
            )

            # Parse dates
            if len(parts) > 14 and parts[14]:
                try:
                    athlete.arrival_date = datetime.strptime(parts[14], '%d.%m.%Y').date()
                except:
                    pass

            if len(parts) > 21 and parts[21]:
                try:
                    athlete.departure_date = datetime.strptime(parts[21], '%d.%m.%Y').date()
                except:
                    pass

            if len(parts) > 28:
                athlete.room_type = parts[28]
            if len(parts) > 29:
                athlete.shared_with_name = parts[29]

            db.session.add(athlete)

        except (ValueError, IndexError) as e:
            print(f"Error importing athlete line {i}: {e}")
            continue

    db.session.flush()


# ============================================================================
# API ENDPOINTS
# ============================================================================

# Athletes
def _update_athlete_operations(athlete, data):
    """Update only accommodation-team-owned fields; FIS fields stay read-only."""
    if 'arrivalStatus' in data:
        return jsonify(error='REMOVED_PERSON_FIELD',message='Individueller Anreisestatus wird nicht mehr verwendet.'),400
    if 'accommodationRateCategory' in data:
        try:
            category = validate_category(data['accommodationRateCategory'])
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 400
    from accommodation_requirements import OPERATIVE_FIELDS, operative_value, record_operative_accommodation
    requirement_change = None
    room_fields = {'roomType': ('room_type', 50), 'sharedWithName': ('shared_with_name', 200)}
    room_changes = {}
    date_fields = {'arrivalDate': 'arrival_date', 'departureDate': 'departure_date'}
    date_changes = {}
    reason = data.get('operativeReason', '')
    if not isinstance(reason, str) or len(reason) > 500:
        return jsonify(field='operativeReason', message='Bitte höchstens 500 Zeichen als Begründung angeben.'), 400
    official_change = None
    if 'officialFunction' in data:
        from imports.official_links import REVIEW_ROLES
        lock_accommodation_writes()
        db.session.refresh(athlete)
        requested_role = data['officialFunction']
        if athlete.function not in REVIEW_ROLES or requested_role not in REVIEW_ROLES:
            return jsonify(field='officialFunction', message='Bitte eine zulässige Official-Funktion wählen.'), 400
        if data.get('expectedOfficialFunction') != athlete.function:
            return jsonify(field='officialFunction', message='Funktion wurde geändert. Bitte Person erneut öffnen.'), 409
        if requested_role != athlete.function:
            if (athlete.single_room_decision_id or athlete.single_room_status == 'APPROVED_EXTRA'
                    or athlete.accommodation_rate_approval_id):
                return jsonify(field='officialFunction', message='Die Funktion ist durch eine Genehmigung geschützt.'), 409
            official_change = dict(old=athlete.function, new=requested_role, source='MANUAL', reason=reason.strip())
    restore_source = data.get('returnToFis') is True
    if 'operativeStaySegments' in data:
        if set(data) - {'operativeStaySegments', 'expectedStaySegments', 'expectedStayDates', 'arrivalDate', 'departureDate',
                        'operativeReason', 'officialFunction', 'expectedOfficialFunction'}:
            return jsonify(message='Aufenthaltsabschnitte bitte separat speichern.'), 400
        from accommodation_requirements import save_operative_stay_segments
        return save_operative_stay_segments(athlete, data, official_change)

    if restore_source or {'accommodationRequirement', *room_fields, *date_fields}.intersection(data):
        from accommodation_requirements import ensure_no_bookings
        lock_accommodation_writes()
        db.session.refresh(athlete)
        if 'expectedStayDates' in data:
            expected = data['expectedStayDates']
            if not isinstance(expected, dict) or set(expected) != date_fields.keys():
                return jsonify(message='Bitte den Aufenthalt erneut öffnen.', field='arrivalDate'), 400
            for field, attr in date_fields.items():
                current = getattr(athlete, attr)
                if expected[field] != (current.isoformat() if current else None):
                    return jsonify(error='STALE_OPERATIVE_STAY', field=field,
                                   message='Der Aufenthalt wurde inzwischen geändert. Bitte das Detail erneut öffnen.'), 409
        g.audit_snapshot = athlete.to_dict()
        if athlete.operative_stay_segments and (restore_source or {*room_fields, *date_fields}.intersection(data)
                or data.get('accommodationRequirement', athlete.accommodation_requirement) != athlete.accommodation_requirement):
            return jsonify(message='Bitte die Unterkunft in den operativen Aufenthaltsabschnitten bearbeiten.'), 409
    if restore_source or {'accommodationRequirement', *room_fields}.intersection(data):
        from accommodation_requirements import accommodation_wish, source_requirement
        value = data.get('accommodationRequirement', athlete.accommodation_requirement)
        requests = []
        if restore_source or (value is None and athlete.accommodation_requirement_source == 'MANUAL'):
            from routes.athletes import reported_accommodation_requests
            requests = reported_accommodation_requests(athlete)
        if restore_source or requests:
            wishes = {accommodation_wish(source_requirement([r['roomType']])[0], r['roomType'], r['partner']) for r in requests}
            if len(wishes) != 1 or next(iter(wishes))[0] not in {'REQUIRED', 'NO_ROOM'}:
                return jsonify(error='FIS_ACCOMMODATION_AMBIGUOUS', message='Die FIS-Meldung ist nicht eindeutig. Bitte den Unterkunftsbedarf ausdrücklich entscheiden.'), 409
            value = next(iter(wishes))[0]
            room_changes = {'room_type': requests[0]['roomType'] if value == 'REQUIRED' else None,
                            'shared_with_name': requests[0]['partner'] if value == 'REQUIRED' else None}
            requirement_change = {'accommodationRequirement': value, 'accommodationRequirementSource': 'IMPORT'}
        else:
            if value is not None and (not isinstance(value, str) or value not in REQUIREMENTS):
                return jsonify(error=INVALID_REQUIREMENT), 400
            requirement_change, _, _ = resolve_requirement(athlete, [athlete.room_type],
                {'requirement': value, 'base': requirement_projection(athlete)})
            for key, (attribute, limit) in room_fields.items():
                if key not in data:
                    continue
                text = data[key]
                if text is not None and (not isinstance(text, str) or len(text.strip()) > limit):
                    return jsonify(error='INVALID_ACCOMMODATION_WISH', message='Zimmertyp oder Zimmerpartner ist ungültig.'), 400
                room_changes[attribute] = text.strip() or None if text is not None else None
                if key == 'roomType' and text and text != athlete.room_type:
                    normalized = operative_value(key, text)
                    if not normalized:
                        return jsonify(message='Bitte einen gültigen Zimmertyp auswählen.', field=key), 400
                    room_changes[attribute] = normalized
            if room_changes and value != 'REQUIRED':
                return jsonify(error='ACCOMMODATION_WISH_REQUIRES_ROOM', message='Bitte zuerst „Unterkunft benötigt“ wählen.'), 400
            room_type = room_changes.get('room_type', athlete.room_type)
            if value == 'REQUIRED' and source_requirement([room_type])[0] == 'NO_ROOM':
                if 'room_type' in room_changes:
                    return jsonify(error='INVALID_ACCOMMODATION_WISH', message='„Kein Zimmer“ ist kein Zimmertyp.'), 400
                if athlete.accommodation_requirement != 'REQUIRED':
                    room_changes.update(room_type=None, shared_with_name=None)
                    room_type = None
            if room_changes.get('shared_with_name') and not room_type:
                return jsonify(error='ACCOMMODATION_WISH_REQUIRES_SHARED_ROOM', field='sharedWithName', message='Bitte einen gemeinsamen Zimmertyp wählen.'), 400
            if 'shared' not in (room_type or '').casefold():
                if room_changes.get('shared_with_name'):
                    return jsonify(error='ACCOMMODATION_WISH_REQUIRES_SHARED_ROOM', field='sharedWithName', message='Ein Wunschpartner ist nur bei gemeinsamer Zimmernutzung möglich.'), 400
                if ('room_type' in room_changes and room_type != athlete.room_type
                        and athlete.shared_with_name
                        and not (data.get('confirmPartnerRemoval') is True and 'sharedWithName' in data
                                 and data['sharedWithName'] is None)):
                    return jsonify(error='ACCOMMODATION_PARTNER_RESOLUTION_REQUIRED', field='roomType',
                                   message='Bitte den bestehenden Zimmerpartnerwunsch ausdrücklich klären.'), 409
            if room_changes.get('shared_with_name'):
                from excel_import import _match_room_partner
                candidates = [{'firstname': a.firstname, 'lastname': a.lastname, 'nationCode': a.nation_code}
                              for a in event_query(Athlete).filter(Athlete.nation_code == athlete.nation_code, Athlete.id != athlete.id)]
                if not _match_room_partner(room_changes['shared_with_name'], athlete.nation_code, candidates):
                    return jsonify(error='ACCOMMODATION_PARTNER_UNCLEAR', field='sharedWithName', message='Der Wunschpartner ist in dieser Nation nicht eindeutig zugeordnet.'), 409
        if room_changes.get('room_type', athlete.room_type) != athlete.room_type and (
                athlete.single_room_decision_id or athlete.single_room_status == 'APPROVED_EXTRA'):
            return jsonify(message='Für den Zimmertyp besteht bereits eine Genehmigung.', field='roomType'), 409
        if requirement_change['accommodationRequirement'] == 'NO_ROOM':
            ensure_no_bookings(athlete, 'NO_ROOM')
        if any(getattr(athlete, key) != value for key, value in room_changes.items()):
            ensure_no_bookings(athlete, 'ACCOMMODATION_WISH')
    previous_exempt_reason = athlete.single_room_quota_exempt_reason
    protected = {'additionalItems', 'additional_items'}
    if protected.intersection(data):
        return jsonify({'error': 'additionalItems is managed exclusively by the FIS import'}), 400
    for field, attribute in date_fields.items():
        if field not in data:
            continue
        raw = data[field]
        parsed = operative_value(field, raw)
        if raw is not None and parsed is None:
            return jsonify(error='INVALID_STAY_DATE', field=field,
                           message='Bitte ein gültiges Datum eingeben.'), 400
        if parsed != getattr(athlete, attribute):
            date_changes[attribute] = parsed
    if date_changes:
        arrival = date_changes.get('arrival_date', athlete.arrival_date)
        departure = date_changes.get('departure_date', athlete.departure_date)
        if arrival and departure and departure <= arrival:
            return jsonify(error='INVALID_STAY_PERIOD', field='departureDate',
                           message='Die Abreise muss nach der Anreise liegen.'), 400
        ensure_no_bookings(athlete, 'ACCOMMODATION_STAY')
        requirement = (requirement_change or requirement_projection(athlete))['accommodationRequirement']
        if requirement == 'REQUIRED' and (not arrival or not departure):
            return jsonify(field='arrivalDate' if not arrival else 'departureDate',
                           message='Für Unterkunft werden Anreise und Abreise benötigt.'), 400
        if athlete.single_room_decision_id or athlete.single_room_status == 'APPROVED_EXTRA' or athlete.accommodation_rate_approval_id:
            return jsonify(field=next(key for key, attribute in date_fields.items() if attribute in date_changes),
                           message='Für diese Unterkunft besteht eine Genehmigung. Bitte zuerst die Genehmigung klären.'), 409

    if 'internalNote' in data:
        note = data['internalNote']
        if note is not None and not isinstance(note, str):
            return jsonify({'error': 'internalNote must be a string or null'}), 400
        athlete.internal_note = note.strip() or None if note is not None else None
    if 'singleRoomQuotaExemptReason' in data:
        reason = data['singleRoomQuotaExemptReason']
        if reason not in {None, 'WORLD_CHAMPION'}:
            return jsonify({'error': 'singleRoomQuotaExemptReason must be WORLD_CHAMPION or null'}), 400
        if (athlete.function or '').strip().lower() != 'athlete':
            return jsonify({'error': 'World Champion status applies only to Athletes'}), 400
        if previous_exempt_reason == 'OTHER':
            return jsonify({'error': 'Historical OTHER requires documented workflow review'}), 409
        athlete.single_room_quota_exempt_reason = reason
        athlete.single_room_exemption_source = 'MANUAL_SET' if reason else 'MANUAL_REMOVE'
        audit_status(athlete.id, athlete.single_room_exemption_source, reason, current_user().username, fis_code=athlete.fis_code, person_id=athlete.id)
        if reason:
            # The immutable approval remains in history; only active person state
            # ceases to behave as an approved surcharge.
            if athlete.single_room_decision:
                decision = athlete.single_room_decision
                db.session.add(ImportSessionEvent(
                    session_id=decision.session_id, version_id=decision.version_id,
                    approval_id=decision.id, event_type='QUOTA_DECISION_REVISED_FROM',
                    title='Quotenentscheidung durch EZ-Sonderstatus abgelöst',
                    description=f'{athlete.firstname} {athlete.lastname}'.strip(),
                    username=current_user().username))
            athlete.single_room_status = 'NONE'
            athlete.single_room_entitlement = None
            athlete.single_room_decision_id = None
        elif previous_exempt_reason:
            membership = event_query(RoomBookingOccupant).filter_by(athlete_id=athlete.id).first()
            if membership and membership.room_booking and membership.room_booking.effective_counts_as_single:
                rows = _build_official_quota_usage_rows(nation_code=athlete.nation_code)
                allocation = next((item for row in rows for item in row['singleRoomAllocations']
                    if item['personId'] == athlete.id), None)
                over_quota = allocation is None or allocation['status'] == 'PENDING'
                athlete.single_room_status = 'PENDING_APPROVAL' if over_quota else 'IN_QUOTA'
                athlete.single_room_entitlement = 'IN_QUOTA' if not over_quota else None
                athlete.single_room_decision_id = None
    operative_changes = {}
    source_revision = None
    if date_changes or 'roomType' in data:
        from routes.athletes import reported_accommodation_requests
        for field, attribute in OPERATIVE_FIELDS.items():
            if field not in data or (field == 'roomType' and attribute not in room_changes):
                continue
            old = getattr(athlete, attribute)
            new = date_changes.get(attribute, room_changes.get(attribute, old))
            if new != old:
                operative_changes[field] = {'old': old, 'new': new, 'source': None}
        if operative_changes:
            reported = reported_accommodation_requests(athlete)
            source_revision = next((row['reviewVersionId'] for row in reported if row.get('reviewVersionId')), None)
            for field, change in operative_changes.items():
                candidates = {str(row[field]) for row in reported if row.get(field) is not None}
                if len(candidates) == 1:
                    change['source'] = next(iter(candidates))
    if restore_source or (requirement_change and requirement_change['accommodationRequirementSource'] == 'IMPORT'):
        operative_changes['roomType'] = {'released': True}
    for attribute, value in date_changes.items():
        setattr(athlete, attribute, value)
    if requirement_change:
        set_requirement(athlete, requirement_change['accommodationRequirement'], requirement_change['accommodationRequirementSource'])
    if ('room_type' in room_changes and room_changes['room_type'] != athlete.room_type
            and not athlete.single_room_decision_id and not athlete.single_room_quota_exempt_reason):
        if operative_value('roomType', room_changes['room_type']) == 'Single':
            allocation = _build_official_quota_usage_rows(nation_code=athlete.nation_code, requested_single_id=athlete.id)
            covered = allocation and allocation['status'] == 'COVERED'
            athlete.single_room_status = 'IN_QUOTA' if covered else 'PENDING_APPROVAL'
            athlete.single_room_entitlement = 'IN_QUOTA' if covered else None
        else:
            athlete.single_room_status = 'NONE'
            athlete.single_room_entitlement = None
    for attribute, value in room_changes.items():
        setattr(athlete, attribute, value)
    if 'accommodationRateCategory' in data:
        athlete.accommodation_rate_category = category
        athlete.accommodation_rate_source = 'MANUAL'
        athlete.accommodation_rate_approval_id = None
    if official_change:
        athlete.function = official_change['new']
        operative_changes['officialFunction'] = official_change
    if operative_changes:
        user = current_user()
        record_operative_accommodation(athlete, operative_changes, user.username if user else None,
                                       revision=source_revision, reason=reason.strip())
    db.session.commit()
    from routes.athletes import get_athlete
    return get_athlete(athlete.id)


@app.route('/api/athletes/<int:athlete_id>', methods=['PUT', 'PATCH'])
@app.route('/api/athletes/<int:athlete_id>/', methods=['PUT', 'PATCH'])
def update_athlete(athlete_id):
    athlete = event_get(Athlete, athlete_id, required=True)
    data = request.get_json(silent=True) or {}
    return _update_athlete_operations(athlete, data)


# Room Assignments
@app.route('/api/fis/official-quotas', methods=['GET'])
@app.route('/api/fis/official-quotas/', methods=['GET'])
@app.route('/fis/official-quotas', methods=['GET'])
@app.route('/fis/official-quotas/', methods=['GET'])
@app.route('/api/official-quotas', methods=['GET'])
@app.route('/api/official-quotas/', methods=['GET'])
def get_official_quotas():
    nation_code = request.args.get('nationCode')
    discipline = request.args.get('discipline')
    gender = request.args.get('gender')
    if request.args.get('includePeople') == 'true':
        if (request.args.get('personType') not in {None, 'ATHLETE', 'OFFICIAL'} or
                (request.args.get('personalGender') and normalize_gender(request.args['personalGender']) not in {'M', 'W'})):
            return jsonify(error='INVALID_PERSON_FILTER', message='Personenart oder persönliches Geschlecht ungültig.'), 400
    try:
        with _assignment_phase('quota'):
            rows = _build_official_quota_usage_rows(
                nation_code=nation_code,
                discipline=discipline,
                gender=gender,
                include_unallocated=request.args.get('includeUnallocated') == 'true',
                include_people=request.args.get('includePeople') == 'true',
                sport_family=request.args.get('sportFamily'), person_type=request.args.get('personType'),
                personal_gender=request.args.get('personalGender')
            )
    except QuotaGenderValidationError as error:
        return quota_gender_review_response(error)
    if request.args.get('includeOperational')=='true':
        from types import SimpleNamespace
        from arrival_planning import import_projection
        projection=import_projection(SimpleNamespace(event_id=accommodation_event_id(),nation=nation_code,current_version_id=None),{}, {},live=True)
        operative=projection['operationalQuota']
        operative['rows']=[row for row in operative['rows'] if (not discipline or row['discipline']==discipline) and (not gender or row['gender']==normalize_gender(gender))]
        rows={**(rows if isinstance(rows,dict) else {'rows':rows}),'operationalQuota':operative}
    return _assignment_jsonify(rows)


@app.route('/api/assignments/availability', methods=['POST'])
def get_assignment_availability():
    from assignment_availability import project, load_context
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict) or not isinstance(payload.get('needs', []), list) or not isinstance(payload.get('populationIds', []), list):
        return jsonify(error='INVALID_NEEDS', message='Offene Zeiträume prüfen.'), 400
    try:
        hotel_id = int(payload['hotelId']) if payload.get('hotelId') is not None else None
        planning, loaded = load_context(hotel_id=hotel_id)
        return _assignment_jsonify(project(planning,
            payload.get('needs', []), set(map(str, payload.get('populationIds', []))), loaded=loaded,
            include_fit=hotel_id is None))
    except (KeyError, ValueError, TypeError):
        return jsonify(error='INVALID_NEEDS', message='Offene Zeiträume prüfen.'), 400


@app.route('/api/assignments/planning-view', methods=['GET'])
@app.route('/api/assignments/planning-view/', methods=['GET'])
def get_assignments_planning_view():
    include_validations = request.args.get('includeValidations', 'true').lower() != 'false'
    validation_keys = None if include_validations else set()
    return _assignment_jsonify(_build_assignment_planning_view(validation_keys))


@app.route('/api/assignments/booking-state', methods=['GET'])
def get_assignment_booking_state():
    try:
        athlete_ids = {int(value) for value in request.args.get('athleteIds', '').split(',') if value}
        hotel_ids = {int(value) for value in request.args.get('hotelIds', '').split(',') if value}
        if not athlete_ids or any(value <= 0 for value in athlete_ids | hotel_ids):
            raise ValueError()
    except ValueError:
        return jsonify(error='INVALID_BOOKING_SCOPE', message='Betroffene Personen und Hotels prüfen.'), 400
    from accommodation_mutations import lock_accommodation_reads
    lock_accommodation_reads()
    response = _assignment_jsonify(_build_assignment_planning_view(set(), athlete_ids=athlete_ids, hotel_ids=hotel_ids))
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/api/assignments/planning-view/validations/<path:validation_key>', methods=['GET'])
def get_assignment_planning_validations(validation_key):
    interval = None
    if request.args.get('checkInDate') or request.args.get('checkOutDate'):
        try:
            start = datetime.fromisoformat(request.args['checkInDate']).date()
            end = datetime.fromisoformat(request.args['checkOutDate']).date()
            if start >= end:
                raise ValueError()
            interval = {'checkInDate': start.isoformat(), 'checkOutDate': end.isoformat()}
        except (KeyError, ValueError, TypeError):
            return jsonify(error='INVALID_DATES', message='Gültigen Zeitraum auswählen.'), 400
    if request.args.get('athleteIds'):
        try:
            ids = [str(int(value)) for value in request.args['athleteIds'].split(',')]
            if not interval or not 1 <= len(ids) <= 4 or len(set(ids)) != len(ids):
                raise ValueError()
        except (TypeError, ValueError):
            return jsonify(error='INVALID_OCCUPANTS', message='Personen und Zeitraum prüfen.'), 400
        planning = _build_assignment_planning_view(set())
        index = {p['athleteId']: (p, u) for u in planning['units']['assigned'] + planning['units']['unassigned'] for p in u['occupants']}
        if any(identity not in index or index[identity][0]['accommodationCoverage']['coverageStatus'] == 'CONFLICT'
               or interval not in index[identity][0]['accommodationCoverage']['openIntervals'] for identity in ids):
            return jsonify(error='OPEN_INTERVAL_CHANGED', message='Offener Zeitraum hat sich geändert. Bitte aktualisieren.'), 400
        unit = {**index[ids[0]][1], **interval, 'assignedBookingId': None,
                'occupants': [index[identity][0] for identity in ids],
                'allowedRoomTypeLabels': ['single', 'double'] if len(ids) == 1 else ['double']}
        by_slot = {str(booking.id): booking for booking in event_query(RoomBooking).all()}
        return _assignment_jsonify({'validationKey': validation_key,
            'validations': _build_unit_validations(unit, planning['hotels'], by_slot)})
    planning = _build_assignment_planning_view({validation_key}, assignment_interval=interval)
    validations = planning['validationByUnit'].get(validation_key)
    if validations is None:
        return _assignment_jsonify({
            'error': 'VALIDATION_UNIT_NOT_FOUND',
            'message': 'Die ausgewählte Dispositionseinheit wurde nicht gefunden.',
        }), 404
    return _assignment_jsonify({
        'validationKey': validation_key,
        'validations': validations,
    })


@app.route('/api/assignments/bookings', methods=['POST'])
@app.route('/api/assignments/bookings/', methods=['POST'])
@_measure_assignment_logic
def create_room_booking():
    data = request.json or {}
    payload_data = {
        'athleteIds': data.get('athleteIds') or [],
        'hotelId': data.get('hotelId'),
        'inventoryId': data.get('inventoryId'),
        'roomTypeId': data.get('roomTypeId'),
        'roomNumber': data.get('roomNumber'),
        'checkInDate': data.get('checkInDate'),
        'checkOutDate': data.get('checkOutDate'),
    }
    if 'countsAsSingle' in data:
        payload_data['countsAsSingle'] = data['countsAsSingle']

    multiple = db.session.query(RoomBookingOccupant.athlete_id).filter(ownership_clause(RoomBookingOccupant, accommodation_event_id())).filter(
        RoomBookingOccupant.athlete_id.in_([int(value) for value in payload_data['athleteIds']])
    ).group_by(RoomBookingOccupant.athlete_id).having(func.count(RoomBookingOccupant.id) > 1).first()
    if multiple:
        return _booking_error('SEGMENT_OPERATION_REQUIRED', 'Mehrere Aufenthalte vorhanden. Bitte die einzelne Unterkunftszuweisung bearbeiten.')

    existing_booking = None
    if data.get('assignedBookingId'):
        existing_booking = event_get(RoomBooking, int(data['assignedBookingId']), required=True)
    else:
        athlete_id_tuple = tuple(sorted(int(athlete_id) for athlete_id in payload_data['athleteIds']))
        for booking in event_query(RoomBooking).options(db.joinedload(RoomBooking.occupants)).all():
            if tuple(_collect_booking_athlete_ids(booking)) == athlete_id_tuple:
                existing_booking = booking
                break

    if existing_booking is None:
        payload_data = _initialize_new_booking_counts_as_single(payload_data)

    payload, _, error = _validate_booking_payload(payload_data, existing_booking=existing_booking)
    if error:
        return error
    _detach_athletes_from_existing_bookings(payload['athlete_ids'], exclude_booking_id=existing_booking.id if existing_booking else None)
    booking = _save_booking_from_payload(payload, existing_booking=existing_booking)
    return _assignment_jsonify(booking.to_dict()), 200 if existing_booking else 201


@app.route('/api/assignments/bookings/<int:booking_id>', methods=['PUT'])
@app.route('/api/assignments/bookings/<int:booking_id>/', methods=['PUT'])
@_measure_assignment_logic
def update_assigned_unit(booking_id):
    booking = event_get(RoomBooking, booking_id, required=True)
    data = request.json or {}
    if data.keys() == {'countsAsSingle'} and (booking.is_double_room or booking.bedroom_index is not None):
        # Update the valuation in place, preserving memberships and exception evidence.
        if (not booking.is_double_room or len(booking.occupants) != 1
                or type(data['countsAsSingle']) is not bool):
            return _booking_error('INVALID_SINGLE_USE', 'Die EZ-Wertung kann bei einem DZ mit genau einer Person geändert werden.')
        booking.counts_as_single = data['countsAsSingle']
        db.session.commit()
        return _assignment_jsonify(booking.to_dict())
    payload_data = {
        'athleteIds': [str(occ.athlete_id) for occ in (booking.occupants or []) if occ.athlete_id],
        'hotelId': data.get('hotelId') or str(booking.hotel_id),
        'inventoryId': data.get('inventoryId'),
        'bedroomIndex': data.get('bedroomIndex', booking.bedroom_index),
        'confirmApartmentException': data.get('confirmApartmentException'),
        'apartmentExceptionReason': data.get('apartmentExceptionReason'),
        'roomTypeId': data.get('roomTypeId') or str(booking.room_type_id),
        'roomNumber': data.get('roomNumber', booking.room_number),
        'checkInDate': data.get('checkInDate') or (booking.check_in_date.isoformat() if booking.check_in_date else None),
        'checkOutDate': data.get('checkOutDate') or (booking.check_out_date.isoformat() if booking.check_out_date else None),
        'countsAsSingle': data.get('countsAsSingle', booking.counts_as_single),
    }
    payload, _, error = _validate_booking_payload(payload_data, existing_booking=booking)
    if error:
        return error
    booking = _save_booking_from_payload(payload, existing_booking=booking)
    return _assignment_jsonify(booking.to_dict())


@app.route('/api/assignments/bookings/<int:booking_id>/unassign', methods=['POST'])
@app.route('/api/assignments/bookings/<int:booking_id>/unassign/', methods=['POST'])
@_measure_assignment_logic
def unassign_room_booking_unit(booking_id):
    booking = event_get(RoomBooking, booking_id, required=True)
    scope = {'hotelId': str(booking.hotel_id), 'athleteIds': list(map(str, _collect_booking_athlete_ids(booking)))}
    _acknowledge_import_changes(_collect_booking_athlete_ids(booking))
    db.session.delete(booking)
    db.session.commit()
    return _assignment_jsonify({'success': True, 'bookingId': str(booking_id), **scope})


@app.route('/api/assignments/bookings/<int:booking_id>/occupants/<int:athlete_id>/unassign', methods=['POST'])
@app.route('/api/assignments/bookings/<int:booking_id>/occupants/<int:athlete_id>/unassign/', methods=['POST'])
@_measure_assignment_logic
def unassign_room_booking_occupant(booking_id, athlete_id):
    booking = event_get(RoomBooking, booking_id, required=True)
    membership = event_query(RoomBookingOccupant).filter_by(room_booking_id=booking.id, athlete_id=athlete_id).first()
    if not membership:
        return _assignment_jsonify({'error': 'Not found', 'message': 'Occupant is not part of the booking'}), 404

    scope = {'hotelId': str(booking.hotel_id), 'athleteIds': list(map(str, _collect_booking_athlete_ids(booking)))}
    _acknowledge_import_changes([athlete_id])
    db.session.delete(membership)
    db.session.flush()
    remaining = event_query(RoomBookingOccupant).filter_by(room_booking_id=booking.id).count()
    if remaining == 0:
        db.session.delete(booking)
    db.session.commit()
    return _assignment_jsonify({'success': True, 'bookingId': str(booking_id), 'athleteId': str(athlete_id), **scope})


@app.route('/api/debug/routes', methods=['GET'])
def get_debug_routes():
    is_production = (
        str(app.config.get('ENV', '')).lower() == 'production'
        or app.config.get('RUNTIME_ENV', '').lower() == 'production'
    )
    if is_production:
        return jsonify({'error': 'Not found'}), 404

    available_routes = sorted(
        [rule.rule for rule in app.url_map.iter_rules() if rule.rule in CRITICAL_ROUTE_ALIASES]
    )
    return jsonify({
        'availableRoutes': available_routes
    })


@app.route('/api/room-assignments', methods=['POST'])
@app.route('/api/room-assignments/', methods=['POST'])
@app.route('/room-assignments', methods=['POST'])
@app.route('/room-assignments/', methods=['POST'])
@_measure_assignment_logic
def create_room_assignment():
    data = _initialize_new_booking_counts_as_single(request.json or {})
    payload, _, error = _validate_booking_payload(data)
    if error:
        return error
    booking = _save_booking_from_payload(payload)
    return _assignment_jsonify(booking.to_dict()), 201


@app.route('/api/room-assignments/<int:assignment_id>', methods=['PUT'])
@app.route('/api/room-assignments/<int:assignment_id>/', methods=['PUT'])
@app.route('/room-assignments/<int:assignment_id>', methods=['PUT'])
@app.route('/room-assignments/<int:assignment_id>/', methods=['PUT'])
@_measure_assignment_logic
def update_room_assignment(assignment_id):
    booking = event_get(RoomBooking, assignment_id, required=True)
    data = request.json
    payload, _, error = _validate_booking_payload(data, existing_booking=booking)
    if error:
        return error
    booking = _save_booking_from_payload(payload, existing_booking=booking)
    return _assignment_jsonify(booking.to_dict())


@app.route('/api/room-assignments/<int:assignment_id>', methods=['DELETE'])
@app.route('/api/room-assignments/<int:assignment_id>/', methods=['DELETE'])
@app.route('/room-assignments/<int:assignment_id>', methods=['DELETE'])
@app.route('/room-assignments/<int:assignment_id>/', methods=['DELETE'])
@_measure_assignment_logic
def delete_room_assignment(assignment_id):
    booking = event_get(RoomBooking, assignment_id, required=True)
    db.session.delete(booking)
    db.session.commit()
    return '', 204




@app.teardown_request
def release_restore_lease(error=None):
    lease = g.pop('_restore_lease', None)
    if lease is not None:
        try: db.session.remove()
        finally: lease.close()


@app.after_request
def restore_generation_header(response):
    generation=getattr(g,'database_generation',None)
    if generation:response.headers['X-Database-Generation']=generation
    return response


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000)
