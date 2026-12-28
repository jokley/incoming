"""Person HTTP routes; updates, authentication and mutation auditing remain in app."""
from accommodation_requirements import NO_BOOKABLE_DEMAND
from accommodation_scope import event_query, event_get

from datetime import datetime
import json

from flask import Blueprint, jsonify, request

from models import db, Athlete, ImportRun, ImportSession, ImportSessionVersion, ImportSessionEvent, RoomBooking, RoomBookingOccupant
from stay_window import assess_stay, assess_booked_stay, load_stay_schedule
from accommodation_scope import accommodation_event_id
from accommodation_coverage import athlete_accommodation_coverage


athletes = Blueprint('athletes', __name__)


# Columns read by the operational lists and the projections they share.
_OVERVIEW_FIELDS = {
    'fisCode': 'fis_code', 'firstname': 'firstname', 'lastname': 'lastname', 'nationCode': 'nation_code',
    'gender': 'gender', 'function': 'function', 'discipline': 'discipline', 'roomType': 'room_type',
    'sharedWithName': 'shared_with_name', 'firstMeal': 'first_meal', 'lastMeal': 'last_meal',
    'specialMeal': 'special_meal', 'lateCheckout': 'late_checkout', 'additionalItems': 'additional_items',
    'internalNote': 'internal_note', 'operativeStaySegments': 'operative_stay_segments',
    'singleRoomQuotaExemptReason': 'single_room_quota_exempt_reason',
    'single_room_decision_id': 'single_room_decision_id',
}


@athletes.route('/api/athletes', methods=['GET'])
@athletes.route('/api/athletes/', methods=['GET'])
@athletes.route('/athletes', methods=['GET'])
@athletes.route('/athletes/', methods=['GET'])
def get_athletes():
    from sqlalchemy.orm import load_only

    view = request.args.get('view')
    overview = view in {'overview', 'planning'}
    planning = view == 'planning'
    directory = view == 'directory'
    fields = {key: _OVERVIEW_FIELDS[key] for key in ('firstname', 'lastname', 'nationCode', 'function',
        'roomType', 'sharedWithName', 'lateCheckout', 'specialMeal', 'additionalItems')} if planning else _OVERVIEW_FIELDS
    columns = (Athlete.id, Athlete.fis_code, Athlete.firstname, Athlete.lastname,
               Athlete.created_at, Athlete.updated_at)
    query = event_query(Athlete)
    if directory:
        query = query.with_entities(*columns)
    else:
        memberships = db.selectinload(Athlete.competitions)
        if overview:
            from models import Competition

            memberships = memberships.load_only(Competition.name, Competition.display_name, Competition.sport,
                                                Competition.quota_discipline, raiseload=True)
            columns += (Athlete.arrival_date, Athlete.departure_date, Athlete.accommodation_requirement,
                        Athlete.accommodation_requirement_source, Athlete.operative_stay_segments,
                        Athlete.single_room_status, Athlete.roomlist_changed_at, Athlete.roomlist_change_acknowledged_at,
                        Athlete.import_change_types_json, Athlete.discipline)
            if not planning:
                columns += (Athlete.competitor_id, Athlete.accommodation_rate_category, Athlete.accommodation_rate_source,
                            Athlete.accommodation_rate_approval_id, Athlete.import_change_details_json)
            query = query.options(load_only(*columns, *(getattr(Athlete, name) for name in fields.values()), raiseload=True))
        if not planning:
            query = query.options(memberships)
    athletes = query.all()

    # Each public person uses the earliest ID and the newest row for names and fields.
    people = {}
    for athlete in athletes:
        identity = ('fis', athlete.fis_code.strip().upper()) if athlete.fis_code else ('legacy', athlete.id)
        people.setdefault(identity, []).append(athlete)
    people = [(max(records, key=lambda row: (row.updated_at or row.created_at or datetime.min, row.id)), records)
              for records in people.values()]
    if directory:
        return jsonify([dict(id=str(min(row.id for row in records)), firstname=person.firstname, lastname=person.lastname)
                        for person, records in people])

    schedule = None if planning else load_stay_schedule(accommodation_event_id())

    if not overview:
        latest = {row.import_type: row.started_at for row in event_query(ImportRun)
            .filter(ImportRun.import_type.in_(['athletes','roomlist']))
            .order_by(ImportRun.import_type, ImportRun.started_at.desc())
            .distinct(ImportRun.import_type).all()}

    # Assignment summaries belong to the athlete read model.  Eager-loading
    # keeps their query count constant as the number of people and rooms grows.
    booking_rows = event_query(RoomBookingOccupant).options(
        db.joinedload(RoomBookingOccupant.room_booking).joinedload(RoomBooking.hotel),
        db.joinedload(RoomBookingOccupant.room_booking).joinedload(RoomBooking.room_type),
        db.joinedload(RoomBookingOccupant.room_booking).joinedload(RoomBooking.occupants),
    ).all()
    assignment_map = {}
    bookings_by_person = {}
    for occupant in booking_rows:
        booking = occupant.room_booking
        if not booking:
            continue
        bookings_by_person.setdefault(occupant.athlete_id, []).append(booking)
        if occupant.athlete_id in assignment_map:
            continue
        assignment_map[occupant.athlete_id] = {
            'hasAssignment': True,
            'hotelName': booking.hotel.name if booking.hotel else None,
            'hotelId': str(booking.hotel_id) if booking.hotel_id else None,
            'roomNumber': booking.room_number,
            'roomTypeName': booking.room_type.name if booking.room_type else None,
            'checkInDate': booking.check_in_date.isoformat() if booking.check_in_date else None,
            'checkOutDate': booking.check_out_date.isoformat() if booking.check_out_date else None,
            'bookingId': str(booking.id),
            'countsAsSingle': booking.effective_counts_as_single,
        }

    from accommodation_rates import rate_projection
    from accommodation_requirements import requirement_projection
    from competitions import quota_disciplines

    accommodation_decisions = {} if planning else fis_accommodation_decisions(a for a, _ in people)
    result = []
    for a, records in people:
        if overview:
            data = {field: getattr(a, column) for field, column in fields.items()}
            if not planning:
                data.update(rate_projection(a))
            data.update(requirement_projection(a),
                        single_room_status=a.single_room_status or 'NONE',
                        arrivalDate=a.arrival_date.isoformat() if a.arrival_date else None,
                        departureDate=a.departure_date.isoformat() if a.departure_date else None,
                        importChangeTypes=json.loads(a.import_change_types_json or '[]'))
        else:
            data = a.to_dict()
        record_ids = {record.id for record in records}
        data['id'] = str(min(record_ids))
        if not overview:
            data['sourceRecordIds'] = [str(value) for value in sorted(record_ids)]
        actual_bookings = [booking for record_id in record_ids for booking in bookings_by_person.get(record_id, [])]
        data['accommodationCoverage'] = athlete_accommodation_coverage(a, actual_bookings)
        if not planning:
            if overview:
                data['quotaDisciplines'] = quota_disciplines(a.competitions)
            competitions = {competition.id: competition for record in records for competition in record.competitions}
            if schedule is not None:
                data['stayWindow'] = (assess_booked_stay(actual_bookings,list(competitions.values()),schedule,a.accommodation_requirement)
                    if actual_bookings else assess_stay(a.arrival_date,a.departure_date,list(competitions.values()),schedule,a.accommodation_requirement))
            memberships = sorted(competitions.values(), key=lambda item: item.name)
            data['competitions'] = ([dict(id=str(c.id), name=c.name, displayName=c.display_name, sport=c.sport,
                                         quotaDiscipline=c.quota_discipline)
                                     for c in memberships] if overview else [c.to_dict() for c in memberships])
            data['disciplines'] = [c.name for c in memberships]
            if not data['disciplines']:
                data['disciplines'] = sorted({record.discipline for record in records if record.discipline})
        data['stays'] = [
            {
                'arrivalDate': record.arrival_date.isoformat() if record.arrival_date else None,
                'departureDate': record.departure_date.isoformat() if record.departure_date else None,
                'discipline': record.discipline,
            }
            for record in records
            if record.arrival_date or record.departure_date
        ]

        if not overview:
            latest_athletes_at = latest.get('athletes')
            latest_roomlist_at = latest.get('roomlist')
            data['missingFromLatestAthletesImport'] = bool(latest_athletes_at and (
                a.athletes_last_seen_at is None or a.athletes_last_seen_at < latest_athletes_at))
            had_roomlist_data = a.roomlist_last_seen_at or a.arrival_date or a.departure_date or a.room_type or a.shared_with_name
            data['missingFromLatestRoomlistImport'] = bool(latest_roomlist_at and had_roomlist_data and (
                a.roomlist_last_seen_at is None or a.roomlist_last_seen_at < latest_roomlist_at))

        assignments = [assignment_map[value] for value in record_ids if value in assignment_map]
        if not overview:
            data['assignments'] = assignments
        data['assignment'] = assignments[0] if assignments else {
            'hasAssignment': False,
            'hotelName': None,
            'hotelId': None,
            'roomNumber': None,
            'roomTypeName': None,
            'checkInDate': None,
            'checkOutDate': None,
            'bookingId': None,
            'countsAsSingle': False,
        }
        raw_pending_review = bool(
            a.roomlist_changed_at and (
                a.roomlist_change_acknowledged_at is None
                or a.roomlist_change_acknowledged_at < a.roomlist_changed_at
            )
        )
        # Reviews are exclusively follow-up work for an existing disposition.
        # Unassigned/new people always stay in the normal assignment queue.
        data['hasPendingRoomlistReview'] = bool(raw_pending_review and data['assignment']['hasAssignment'])
        if overview:
            if not planning and data['hasPendingRoomlistReview'] and a.import_change_details_json:
                data['importChangeDetails'] = json.loads(a.import_change_details_json)
        else:
            data['changeTouchesAssignment'] = data['hasPendingRoomlistReview']
        import_types = data.get('importChangeTypes') or []
        # This is the authoritative workflow classification consumed by every
        # client surface. Import presence/change flags are operational history,
        # not master-data integrity failures. CONFLICT is intentionally reserved
        # for explicit integrity validation and must never be inferred from them.
        data['workflowStatus'] = (
            'CONFLICT' if data['accommodationCoverage']['coverageStatus'] == 'CONFLICT' and a.accommodation_requirement in NO_BOOKABLE_DEMAND else
            'NO_ROOM' if a.accommodation_requirement in NO_BOOKABLE_DEMAND else
            'REVIEW_ASSIGNMENT' if data['hasPendingRoomlistReview'] else
            'NEW_PERSON' if 'NEW_ATHLETE' in import_types and not data['assignment']['hasAssignment'] else
            'OPEN_ASSIGNMENT' if not data['assignment']['hasAssignment'] else
            'CURRENT'
        )

        data.update(accommodation_decisions.get(a.id, {}))
        result.append(data)

    return jsonify(result)


def fis_accommodation_decisions(athletes):
    """Resolve the latest imported evidence per person without retaining review history."""
    from types import SimpleNamespace
    from sqlalchemy import select

    manual = [a for a in athletes if a.accommodation_requirement_source == 'MANUAL']
    pending = {}
    for athlete in manual:
        if identity := athlete.fis_code or athlete.competitor_id:
            pending.setdefault(athlete.nation_code, set()).add(identity)

    version_columns = (ImportSessionVersion.id, ImportSessionVersion.session_id,
                       ImportSessionVersion.version, ImportSessionVersion.preview_json)
    matches = {}
    sources = set()
    if pending:
        reviews = (select(ImportSession.nation, *version_columns)
                   .select_from(ImportSession)
                   .join(ImportSessionVersion, ImportSessionVersion.session_id == ImportSession.id)
                   .join(ImportSessionEvent, ImportSessionEvent.version_id == ImportSessionVersion.id)
                   .where(ImportSession.event_id == accommodation_event_id(), ImportSession.nation.in_(pending),
                          ImportSessionEvent.event_type == 'IMPORTED')
                   .order_by(ImportSessionEvent.id.desc()).execution_options(yield_per=4))
        with db.session.execute(reviews) as rows:
            for nation, version_id, session_id, version, raw in rows:
                identities = pending.get(nation)
                if not identities:
                    continue
                preview = json.loads(raw or '{}')
                view = {key: preview[key] for key in ('rooms', 'submissionSources', 'replacementScope') if key in preview}
                review = SimpleNamespace(id=version_id, session_id=session_id, version=version)
                source_versions = set(view.get('submissionSources', {}).values())
                for person in preview.get('people', []):
                    identity = person.get('matchKey')
                    if identity in identities:
                        identities.remove(identity)
                        matches[nation, identity] = (person, view, review)
                        sources.update(row['versionId'] for row in person.get('sourceRows') or []
                                       if row.get('versionId') in source_versions)
                if not identities:
                    del pending[nation]
                    if not pending:
                        break

    source_cache = dict.fromkeys(sources, (None, {}))
    if sources:
        query = select(*version_columns).where(ImportSessionVersion.id.in_(sources)).execution_options(yield_per=4)
        with db.session.execute(query) as rows:
            for version_id, session_id, version, raw in rows:
                source = SimpleNamespace(id=version_id, session_id=session_id, version=version)
                source_cache[version_id] = (source, {'people': json.loads(raw or '{}').get('people', [])})

    result = {}
    for athlete in manual:
        data = {}
        match = matches.get((athlete.nation_code, athlete.fis_code or athlete.competitor_id))
        requests = accommodation_requests_from_preview(*match, source_cache) if match else []
        add_accommodation_decision(data, athlete, requests)
        result[athlete.id] = data
    return result


def reported_accommodation_requests(athlete, reviews=None, cache=None):
    cache = {} if cache is None else cache
    identity = athlete.fis_code or athlete.competitor_id
    if identity:
        if reviews is None:
            reviews = (ImportSessionVersion.query.join(ImportSession, ImportSessionVersion.session_id == ImportSession.id)
            .join(ImportSessionEvent, ImportSessionEvent.version_id == ImportSessionVersion.id)
            .filter(ImportSession.event_id == athlete.event_id, ImportSession.nation == athlete.nation_code,
                    ImportSessionEvent.event_type == 'IMPORTED')
            .order_by(ImportSessionEvent.id.desc()))
        for review in reviews:
            if review.id not in cache:
                cache[review.id] = (review, json.loads(review.preview_json or '{}'))
            _, preview = cache[review.id]
            person = next((p for p in preview.get('people', []) if p.get('matchKey') == identity), None)
            if not person:
                continue
            return accommodation_requests_from_preview(person, preview, review, cache)
    return []


def accommodation_requests_from_preview(person, preview, review, cache, *, people_by_row=None, related_rooms=None):
    def source_date(value):
        return value.isoformat() if hasattr(value, 'isoformat') else value

    def room_partner(room):
        if identity == room.get('person1Key'):
            return room.get('person2Name') or room.get('sharedWithRawName')
        return room.get('person1Name')

    identity = person['matchKey']
    if related_rooms is None:
        related_rooms = [room for room in preview.get('rooms', [])
                         if identity in (room.get('person1Key'), room.get('person2Key'))]
    if person.get('sourceRows') and preview.get('submissionSources'):
        requests = []
        families = {version_id: family for family, version_id in preview.get('submissionSources', {}).items()}
        for row in person.get('sourceRows', []):
            source_id = row['versionId']
            if source_id not in families:
                continue
            if source_id not in cache:
                source = db.session.get(ImportSessionVersion, source_id)
                cache[source_id] = (source, json.loads(source.preview_json or '{}') if source else {})
            source, source_preview = cache[source_id]
            if not source or source.session_id != review.session_id:
                continue
            if people_by_row is None:
                original = next((p for p in source_preview.get('people', [])
                                 if p.get('sourceRowNumber', p.get('rowNumber')) == row.get('row')), None)
            else:
                original = people_by_row.get(source_id, {}).get(row.get('row'))
            if original is None:
                continue
            evidence = original.get('entryAccommodationSource') or original.get('operativeAccommodationSource') or original
            rooms = [(room, ref.get('row')) for room in related_rooms
                     for ref in room.get('sourceRows', []) if ref.get('versionId') == source.id]
            partner = evidence.get('sharedWithName')
            if not partner:
                # A reciprocal Room List can contain a separate row for each
                # person's dates. Prefer the person's own recorded request.
                own_rooms = [room for room, _ in rooms if room.get('person1Key') == person.get('matchKey')]
                if len(own_rooms) == 1:
                    partner = room_partner(own_rooms[0])
                elif len(rooms) == 1:
                    partner = room_partner(rooms[0][0])
            requests.append(dict(family=families.get(source.id), version=source.version, reviewVersionId=review.id, entryRow=row.get('row'),
                roomType=evidence.get('roomType'), partner=partner,
                arrivalDate=source_date(evidence.get('arrivalDate', original.get('arrivalDate'))),
                departureDate=source_date(evidence.get('departureDate', original.get('departureDate'))),
                roomRows=[number for _, number in rooms if number is not None]))
        return requests
    evidence = person.get('entryAccommodationSource') or person.get('operativeAccommodationSource') or person
    partner = evidence.get('sharedWithName')
    if not partner and len(related_rooms) == 1:
        partner = room_partner(related_rooms[0])
    return [dict(family=(preview.get('replacementScope') or {}).get('family'), version=review.version, reviewVersionId=review.id,
        entryRow=evidence.get('row', person.get('rowNumber')), roomType=evidence.get('roomType'), partner=partner,
        arrivalDate=source_date(evidence.get('arrivalDate')), departureDate=source_date(evidence.get('departureDate')),
        roomRows=[room['rowNumber'] for room in related_rooms if room.get('rowNumber') is not None])]


def add_accommodation_decision(data, athlete, requests):
    from accommodation_requirements import source_requirement, accommodation_wish

    requirement = athlete.accommodation_requirement
    manual = athlete.accommodation_requirement_source == 'MANUAL'
    current = accommodation_wish(requirement, athlete.room_type, athlete.shared_with_name)
    matches = []
    reasons = set()
    requirement_sources = set()
    segments = getattr(athlete, 'operative_stay_segments', None) or []
    if (manual or segments) and requirement != 'UNRESOLVED':
        for reported in requests:
            source = source_requirement([reported['roomType']])[0]
            if source:
                wish = accommodation_wish(source, reported['roomType'], reported['partner'])
                differences = set()
                actual = current
                if requirement == 'NO_DISPO':
                    differences.add('No Dispo')
                elif requirement != source:
                    differences.add('Unterkunftsbedarf')
                elif requirement == 'REQUIRED':
                    if segments:
                        arrival = str(reported.get('arrivalDate') or '')[:10]
                        departure = str(reported.get('departureDate') or '')[:10]
                        segment = next((row for row in segments if reported.get('family') and row.get('family') == reported['family']), None)
                        if not segment and arrival and departure:
                            segment = next((row for row in segments if row['checkInDate'] == arrival), None)
                            segment = segment or next((row for row in segments
                                if row['checkInDate'] < departure and arrival < row['checkOutDate']), None)
                        if segment:
                            actual = accommodation_wish(requirement, segment['roomType'], segment.get('sharedWithName'))
                        if not segment or (arrival, departure) != (segment['checkInDate'], segment['checkOutDate']):
                            differences.add('Aufenthaltszeitraum')
                    if actual[1] != wish[1]:
                        differences.add('Zimmertyp')
                    if (segments or wish[2]) and actual[2] != wish[2]:
                        differences.add('Zimmerpartner')
                if differences & {'No Dispo', 'Unterkunftsbedarf'}:
                    requirement_sources.add(source)
                reasons.update(differences)
                if differences or actual == wish:
                    matches.append(not differences)
                    reported['matchesDecision'] = matches[-1]

    deviation = False in matches
    if requirement == 'UNRESOLVED':
        label = 'Unterkunft klären'
    elif requirement == 'NO_DISPO':
        label = 'Nicht disponieren'
    elif manual or (segments and any(row.get('source') == 'MANUAL' for row in segments)):
        label = 'Abweichung FIS' if deviation else 'FIS-Meldung bestätigt' if matches else 'Manuell festgelegt'
    else:
        label = 'FIS-Meldung' if requests else None
    data.update(accommodationDecisionLabel=label, hasFisAccommodationDeviation=deviation)
    if reasons:
        data['fisAccommodationDeviationReasons'] = sorted(reasons)
    if requirement_sources:
        data['fisAccommodationRequirementSources'] = sorted(requirement_sources)


@athletes.route('/api/athletes/<int:athlete_id>', methods=['GET'])
@athletes.route('/api/athletes/<int:athlete_id>/', methods=['GET'])
def get_athlete(athlete_id):
    athlete = event_get(Athlete, athlete_id, required=True)
    bookings = event_query(RoomBooking).join(RoomBookingOccupant).filter(
        RoomBookingOccupant.athlete_id == athlete.id).options(
            db.joinedload(RoomBooking.hotel), db.joinedload(RoomBooking.room_type)).all()
    data = athlete.to_dict()
    schedule = load_stay_schedule(athlete.event_id)
    data['stayWindow'] = (assess_booked_stay(bookings,athlete.competitions,schedule,athlete.accommodation_requirement)
        if bookings else assess_stay(athlete.arrival_date,athlete.departure_date,athlete.competitions,schedule,athlete.accommodation_requirement))
    data['accommodationCoverage'] = athlete_accommodation_coverage(athlete, bookings)
    coverage = data['accommodationCoverage']['coverageStatus']
    data['workflowStatus'] = ('CONFLICT' if athlete.accommodation_requirement in NO_BOOKABLE_DEMAND and coverage == 'CONFLICT' else
        'NO_ROOM' if athlete.accommodation_requirement in NO_BOOKABLE_DEMAND else
        'CURRENT' if coverage == 'FULLY_ASSIGNED' else 'OPEN_ASSIGNMENT')
    data['reportedAccommodationRequests'] = reported_accommodation_requests(athlete)
    add_accommodation_decision(data, athlete, data['reportedAccommodationRequests'])
    from imports.read_context import load_operative_accommodation
    decisions = load_operative_accommodation([athlete]).get(athlete.id, {})
    deviations = {}
    for field, decision in decisions.items():
        reported = {str(row[field]) for row in data['reportedAccommodationRequests'] if row.get(field)}
        if reported and reported != {str(data.get(field))}:
            deviations[field] = {'source': ' / '.join(sorted(reported)),
                                 'reviewRequired': bool(decision.get('legacy') or (decision['source'] and reported != {decision['source']}))}
    if deviations:
        data['operativeAccommodationDeviations'] = deviations
    return jsonify(data)


@athletes.route('/api/athletes', methods=['POST'])
@athletes.route('/api/athletes/', methods=['POST'])
@athletes.route('/athletes', methods=['POST'])
@athletes.route('/athletes/', methods=['POST'])
def create_athlete():
    data = request.json
    athlete = Athlete(
        lastname=data['lastname'],
        firstname=data['firstname'],
        nation_code=data['nationCode'],
        function=data.get('function')
    )
    db.session.add(athlete)
    db.session.commit()
    return jsonify(athlete.to_dict()), 201


@athletes.route('/api/athletes/<int:athlete_id>/acknowledge-roomlist-change', methods=['POST'])
@athletes.route('/api/athletes/<int:athlete_id>/acknowledge-roomlist-change/', methods=['POST'])
def acknowledge_athlete_roomlist_change(athlete_id):
    athlete = event_get(Athlete, athlete_id, required=True)
    if athlete.roomlist_changed_at is None:
        return jsonify({'error': 'No roomlist change to acknowledge'}), 400

    athlete.roomlist_change_acknowledged_at = datetime.utcnow()
    athlete.roomlist_change_acknowledged_summary = athlete.roomlist_change_summary
    db.session.commit()

    data = athlete.to_dict()
    data['hasPendingRoomlistReview'] = False
    return jsonify(data)


@athletes.route('/api/athletes/arrival-planning', methods=['GET'])
def get_arrival_planning():
    from arrival_planning import project
    return jsonify(project(request.args.get('nationCode') or None))


@athletes.route('/api/athletes/arrival-planning/<area_id>', methods=['PUT'])
def save_arrival_forecast(area_id):
    from arrival_planning import save, ForecastConflict
    from auth import current_user
    try:
        return jsonify(save(area_id,request.get_json(silent=True) or {},current_user().username))
    except ForecastConflict as exc:
        return jsonify(error='STALE_ARRIVAL_FORECAST',message=str(exc)),409
    except (ValueError,TypeError) as exc:
        db.session.rollback()
        return jsonify(error='INVALID_ARRIVAL_FORECAST',message=str(exc)),400
