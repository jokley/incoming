"""Audit listing; security and mutation audit hooks remain app-wide."""

from flask import Blueprint, jsonify, request
from sqlalchemy import and_, any_, case, cast, func, or_, select
from sqlalchemy.dialects.postgresql import JSONB

import json
from accommodation_scope import accommodation_event_id
from models import AuditEvent


audit_events = Blueprint('audit_events', __name__)


ENTITY_REFERENCES = {
    'athletes': ('personId', 'personId2', 'personId3', 'personId4'),
    'hotels': ('hotelId', 'inventoryId'),
    'assignments': ('bookingId', 'roomId'),
    'events': ('eventId',),
    'room-types': ('roomTypeId',),
    'import': ('importSessionId', 'decisionId', 'nationId'),
}


def related_entity(entity_type, entity_id):
    refs = cast(func.nullif(AuditEvent.entity_refs_json, ''), JSONB)
    direct = AuditEvent.entity_type == entity_type
    path_match = entity_id == any_(func.regexp_split_to_array(AuditEvent.path, r'[/?]'))
    matches = [
        *(refs[key].astext == entity_id for key in ENTITY_REFERENCES.get(entity_type, ())),
        and_(direct, or_(AuditEvent.entity_id == entity_id,
                         and_(AuditEvent.entity_id.is_(None), path_match))),
    ]
    if entity_type == 'athletes':
        athlete_ids = cast(func.nullif(AuditEvent.changes_json, ''), JSONB)['athleteIds']
        array = case((func.jsonb_typeof(athlete_ids) == 'array', athlete_ids), else_=func.jsonb_build_array())
        ids = func.jsonb_array_elements_text(array).column_valued('related_athlete_id')
        matches.append(and_(AuditEvent.entity_type != entity_type, or_(
            and_(AuditEvent.entity_type == 'assignments', path_match),
            select(1).where(ids == entity_id).correlate(AuditEvent).exists(),
        )))
    return or_(*matches)


@audit_events.route('/api/audit-events', methods=['GET'])
def get_audit_events():
    page = max(request.args.get('page', 1, type=int), 1)
    per_page = min(max(request.args.get('perPage', 50, type=int), 1), 200)
    # Only canonical, server-stamped ownership evidence is trusted. Legacy
    # entries and global technical records remain untouched and excluded.
    owner = accommodation_event_id()
    prefix = json.dumps({'championshipEventId': str(owner), '_scope': 'OPERATIONAL_EVENT'})[:-1]
    # PR3/4 atomic confirms already persisted an explicit championship owner in
    # this exact canonical envelope. Do not confuse planning-event IDs with it.
    legacy_import_prefix = json.dumps({'eventId': str(owner)}, separators=(',', ':'))[:-1] + ','
    query = AuditEvent.query.filter(or_(
        AuditEvent.entity_refs_json.startswith(prefix, autoescape=True),
        and_(AuditEvent.entity_type == 'import', AuditEvent.action == 'import',
            AuditEvent.method == 'POST', AuditEvent.path.like('/api/import/sessions/%/import'),
            AuditEvent.entity_refs_json.startswith(legacy_import_prefix, autoescape=True))))
    if request.args.get('username'):
        query = query.filter(AuditEvent.username == request.args['username'])
    if request.args.get('action'):
        query = query.filter(AuditEvent.action == request.args['action'])
    if request.args.get('entityType'):
        query = query.filter(AuditEvent.entity_type == request.args['entityType'])
    object_type = request.args.get('objectType')
    object_id = request.args.get('objectId')
    if object_type is not None or object_id is not None:
        if not object_type or not object_id or len(object_type) > 100 or len(object_id) > 100:
            return jsonify(error='INVALID_AUDIT_OBJECT', message='Objekttyp und Objekt-ID angeben.'), 400
        query = query.filter(related_entity(object_type, object_id))
    query = query.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
    if per_page == 1 and page == 1 and object_id and request.args.get('latestOnly') == 'true':
        # The activity card needs only the most recent event, without counting history.
        item = query.first()
        return jsonify(items=[item.to_dict()] if item else [], page=1, perPage=1,
                       total=int(item is not None), pages=int(item is not None))
    result = query.paginate(page=page, per_page=per_page, error_out=False)
    return jsonify({
        'items': [event.to_dict() for event in result.items],
        'page': result.page,
        'perPage': result.per_page,
        'total': result.total,
        'pages': result.pages,
    })
