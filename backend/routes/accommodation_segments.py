from accommodation_scope import event_query, event_get
from accommodation_requirements import require_assignable
"""Explicit person-segment operations; no implicit replacement of other stays."""
from datetime import datetime
from flask import Blueprint, jsonify, request, g
from models import db, Athlete, RoomBooking, RoomBookingOccupant, Hotel, RoomType
from accommodation_coverage import athlete_accommodation_coverage
from accommodation_mutations import lock_accommodation_writes
from accommodation_split import SplitError

accommodation_segments = Blueprint('accommodation_segments', __name__)


class InvalidSegment(ValueError):
    def __init__(self, code, message):
        self.code, self.message = code, message


def bookings_for(person_id):
    return event_query(RoomBooking).join(RoomBookingOccupant).filter(
        RoomBookingOccupant.athlete_id == person_id).options(
            db.joinedload(RoomBooking.hotel), db.joinedload(RoomBooking.room_type)).all()


def coverage_for(person):
    return athlete_accommodation_coverage(person, bookings_for(person.id))


def _require(condition, code, message):
    if not condition:
        raise InvalidSegment(code, message)


@accommodation_segments.route('/api/assignments/persons/<int:person_id>/segments', methods=['POST'])
@accommodation_segments.route('/api/assignments/persons/<int:person_id>/segments/<int:booking_id>', methods=['PUT', 'DELETE'])
def mutate_segment(person_id, booking_id=None):
    return _mutate_segment(person_id, booking_id)


def _mutate_segment(person_id, booking_id=None, *, data_override=None, commit=True, new_booking_default=None, additional_people=()):
    # Import lazily: app owns the existing validator/defaults and audit behavior.
    from app import (_validate_booking_payload, _initialize_new_booking_counts_as_single,
                     _save_booking_from_payload, _acknowledge_import_changes,
                     _planned_room_key, _dates_overlap)
    try:
        lock_accommodation_writes()
        person = event_get(Athlete, person_id, required=True)
        existing = event_get(RoomBooking, booking_id, required=True) if booking_id else None
        membership = event_query(RoomBookingOccupant).filter_by(
            athlete_id=person.id, room_booking_id=booking_id).first() if existing else None
        _require(not existing or membership, 'SEGMENT_NOT_FOUND', 'Diese Person gehört nicht zur gewählten Zuweisung.')
        if existing:
            g.audit_snapshot = existing.to_dict()
        data = data_override if data_override is not None else (request.get_json(silent=True) or {})
        if request.method == 'DELETE':
            scope = {'hotelId': str(existing.hotel_id), 'athleteIds': [str(o.athlete_id) for o in existing.occupants]}
            db.session.delete(membership)
            db.session.flush()
            remaining = event_query(RoomBookingOccupant).filter_by(room_booking_id=existing.id).count()
            if not remaining:
                db.session.delete(existing)
            _acknowledge_import_changes([person.id])
            db.session.flush()
            result = {'success': True, 'bookingId': str(booking_id), 'personId': str(person.id),
                      'booking': None, 'accommodationCoverage': coverage_for(person), **scope}
            if commit:
                db.session.commit()
            return jsonify(result)

        require_assignable(person)
        other_bookings = [b for b in bookings_for(person.id) if not existing or b.id != existing.id]
        other_coverage = athlete_accommodation_coverage(person, other_bookings)
        _require(other_coverage['coverageStatus'] != 'CONFLICT', 'ACCOMMODATION_REVIEW_REQUIRED',
                 'Bestehende Aufenthaltskonflikte müssen zuerst geklärt werden.')
        try:
            start = datetime.fromisoformat(data['checkInDate']).date()
            end = datetime.fromisoformat(data['checkOutDate']).date()
        except (KeyError, TypeError, ValueError):
            raise InvalidSegment('INVALID_DATES', 'Gültige Anreise und Abreise angeben.')
        _require(start < end, 'INVALID_DATES', 'Anreise muss vor Abreise liegen.')
        from accommodation_coverage import operative_stay_segment
        _require(operative_stay_segment(person, start, end) if person.operative_stay_segments else
                 person.arrival_date and person.departure_date and person.arrival_date <= start < end <= person.departure_date,
                 'SEGMENT_OUTSIDE_PERSON_STAY', 'Zuweisung muss innerhalb des Gesamtaufenthalts liegen.')

        target = event_get(RoomBooking, int(data['joinBookingId']), required=True) if data.get('joinBookingId') else None
        _require(not target or not existing, 'INVALID_JOIN', 'Beitreten ist nur beim Hinzufügen möglich.')
        release_single_use = data.get('confirmReleaseSingleUse') is True
        if release_single_use:
            _require(target and target.is_double_room and len(target.occupants) == 1 and target.effective_counts_as_single,
                     'SINGLE_USE_CHANGED', 'Die EZ-Nutzung oder Zimmerbelegung hat sich geändert. Bitte erneut prüfen.')
        from assignment_availability import (is_standard_multibed_room, shared_room_use, standard_join_period,
            multibed_use_allowed, MULTIBED_USE_MISMATCH)
        people = [person, *additional_people]
        shared_use = all(shared_room_use(
            (operative_stay_segment(member, start, end) or {}).get('roomType', member.room_type),
            member.single_room_status) for member in people)
        room_period = (start, end)
        unequal_join = False
        if target:
            _require(target.hotel.accommodation_type == 'EXTERNAL' or release_single_use or not target.effective_counts_as_single,
                     'ROOM_SINGLE_USE', 'Bitte das Aufheben der EZ-Nutzung bestätigen.')
            _require(not {member.id for member in people}.intersection(o.athlete_id for o in target.occupants),
                     'ALREADY_ATTACHED', 'Person ist diesem Zimmer bereits zugewiesen.')
            room_period, reason = standard_join_period(target, start, end, shared_use=shared_use)
            _require(not reason, 'SHARED_DATES_DIFFER', reason)
            unequal_join = (target.check_in_date, target.check_out_date) != (start, end)
            _require(target.hotel.accommodation_type == 'EXTERNAL' or (target.room_type and len(target.occupants) + len(people) <= target.room_type.max_persons),
                     'CAPACITY_EXCEEDED', 'Zimmer ist bereits voll belegt.')

        shared = bool(existing and len(existing.occupants) > 1)
        payload_data = {
            'athleteIds': [str(member.id) for member in people],
            'hotelId': str(target.hotel_id) if target else data.get('hotelId'),
            'roomTypeId': target.room_type_id if target else data.get('roomTypeId'),
            'roomNumber': target.room_number if target else data.get('roomNumber'),
            'inventoryId': data.get('inventoryId'),
            'bedroomIndex': target.bedroom_index if target else data.get('bedroomIndex', existing.bedroom_index if existing else None),
            'confirmApartmentException': data.get('confirmApartmentException'),
            'apartmentExceptionReason': data.get('apartmentExceptionReason'),
            'checkInDate': data['checkInDate'], 'checkOutDate': data['checkOutDate'],
        }
        if existing or target:
            payload_data['countsAsSingle'] = False if release_single_use else (existing or target).counts_as_single
        else:
            if new_booking_default is not None:
                payload_data['countsAsSingle'] = new_booking_default
            elif 'countsAsSingle' in data:
                payload_data['countsAsSingle'] = data['countsAsSingle']
            payload_data = _initialize_new_booking_counts_as_single(payload_data)
        if (shared and start == existing.check_in_date and end == existing.check_out_date
                and str(payload_data['hotelId']) == str(existing.hotel_id)
                and str(payload_data['roomTypeId']) == str(existing.room_type_id)
                and payload_data['bedroomIndex'] == existing.bedroom_index
                and (_planned_room_key(payload_data['roomNumber']) or payload_data['roomNumber'])
                == (_planned_room_key(existing.room_number) or existing.room_number)):
            # Saving an unchanged shared segment must not force a new reservation.
            result = {'success': True, 'personId': str(person.id), 'booking': existing.to_dict(),
                      'accommodationCoverage': coverage_for(person)}
            if commit:
                db.session.commit()
            return jsonify(result)
        # A shared edit creates a separate room booking. Its old room still
        # consumes capacity for the other occupants, but is excluded for this person.
        if target and target.bedroom_index is not None and not unequal_join:
            payload_data['athleteIds'].extend(str(o.athlete_id) for o in target.occupants)
        room_type = target.room_type if target else db.session.get(RoomType, int(payload_data['roomTypeId'])) if payload_data['roomTypeId'] else None
        if room_type and not existing and is_standard_multibed_room(room_type.max_persons, room_type.name, room_type.apartment_layout):
            _require(not target or multibed_use_allowed(room_type.max_persons, len(people),
                shared_use=shared_use, counts_as_single=False), 'ROOM_USE_MISMATCH', MULTIBED_USE_MISMATCH)
        payload, _, error = _validate_booking_payload(payload_data,
            existing_booking=target or (existing if not shared else None),
            person_booking_exclusion_id=existing.id if existing else None,
            join_period=room_period if target else None)
        if error:
            db.session.rollback()
            return error
        external = event_get(Hotel, payload['hotel_id']).accommodation_type == 'EXTERNAL'
        _require(external or bool(payload['room_number']), 'ROOM_REQUIRED', 'Ein Zimmer auswählen.')
        excluded = {b.id for b in (target, existing if not shared else None) if b}
        same_room = event_query(RoomBooking).filter_by(hotel_id=payload['hotel_id'], room_type_id=payload['room_type_id']).all()
        for other in ([] if external else same_room):
            if other.id in excluded or (payload.get('bedroom_index') is not None
                    and other.bedroom_index is not None and other.bedroom_index != payload['bedroom_index']):
                continue
            same_number = (_planned_room_key(other.room_number) or other.room_number) == (
                _planned_room_key(payload['room_number']) or payload['room_number'])
            _require(not (same_number and _dates_overlap(other.check_in_date, other.check_out_date, start, end)),
                     'ROOM_BOOKING_OVERLAP', 'Zimmer ist in diesem Zeitraum belegt. Für einen abweichenden geteilten Aufenthalt ein anderes freies Zimmer wählen.')

        if target:
            if unequal_join:
                g.audit_snapshot = {'bookingId': str(target.id), 'hotelId': str(target.hotel_id),
                    'roomNumber': target.room_number, 'checkInDate': target.check_in_date.isoformat(),
                    'checkOutDate': target.check_out_date.isoformat(), 'countsAsSingle': target.counts_as_single,
                    'athleteIds': [str(member.athlete_id) for member in target.occupants]}
                original_start, original_end = target.check_in_date, target.check_out_date
                original_members = [(member.athlete_id, member.role) for member in target.occupants]
                incoming_members = [(member.id, None) for member in people]
                overlap_start, overlap_end = max(start, original_start), min(end, original_end)
                for left, right, members in (
                    (room_period[0], overlap_start, incoming_members if start < original_start else original_members),
                    (overlap_end, room_period[1], incoming_members if end > original_end else original_members),
                ):
                    if left < right:
                        segment = RoomBooking(event_id=target.event_id, hotel_id=target.hotel_id,
                            room_type_id=target.room_type_id, room_number=target.room_number,
                            bedroom_index=target.bedroom_index,
                            apartment_exception=target.apartment_exception if members is original_members else None,
                            check_in_date=left, check_out_date=right, counts_as_single=False,
                            created_by=target.created_by if members is original_members else None)
                        segment.occupants = [RoomBookingOccupant(athlete_id=identity, role=role) for identity, role in members]
                        db.session.add(segment)
                target.check_in_date, target.check_out_date = overlap_start, overlap_end
            for member in people:
                db.session.add(RoomBookingOccupant(athlete_id=member.id, room_booking_id=target.id))
            _acknowledge_import_changes([member.id for member in people])
            booking = target
            if target.is_double_room or target.bedroom_index is not None:
                target.counts_as_single = False
            if target.bedroom_index is not None and payload.get('apartment_exception'):
                from apartment_occupancy import audit_exception
                target.apartment_exception = payload['apartment_exception']
                audit_exception(target)
            if release_single_use:
                g.released_single_use = True
        else:
            role = membership.role if membership else None
            if shared:
                db.session.delete(membership)
                db.session.flush()
            booking = _save_booking_from_payload(payload, existing_booking=existing if not shared else None, commit=False)
            selected_membership = event_query(RoomBookingOccupant).filter_by(room_booking_id=booking.id, athlete_id=person.id).one()
            selected_membership.role = role
        db.session.flush()
        db.session.expire(booking, ['occupants'])
        result = {'success': True, 'personId': str(person.id), 'booking': booking.to_dict(),
                  'accommodationCoverage': coverage_for(person)}
        if commit:
            db.session.commit()
        return jsonify(result), 201 if request.method == 'POST' else 200
    except SplitError as error:
        db.session.rollback()
        return jsonify(error='VALIDATION_ERROR', reasonCode=error.code, message=error.message), error.status
    except InvalidSegment as error:
        db.session.rollback()
        return jsonify(error='VALIDATION_ERROR', reasonCode=error.code, message=error.message), 400
    except (ValueError, TypeError):
        db.session.rollback()
        return jsonify(error='VALIDATION_ERROR', reasonCode='INVALID_SEGMENT', message='Ungültige Zuweisungsdaten.'), 400
    except Exception:
        db.session.rollback()
        raise


@accommodation_segments.route('/api/assignments/segments', methods=['POST'])
def add_shared_segment():
    """One explicit ADD for up to four people; all occupants succeed or all roll back."""
    try:
        lock_accommodation_writes()
        data = request.get_json(silent=True) or {}
        _require(isinstance(data, dict), 'INVALID_SEGMENT', 'Ungültige Zuweisungsdaten.')
        ids = data.get('athleteIds')
        _require(isinstance(ids, list) and 1 <= len(ids) <= 4,
                 'INVALID_PEOPLE', 'Zwischen einer und vier Personen auswählen.')
        ids = [int(value) for value in ids]
        _require(len(set(ids)) == len(ids), 'INVALID_PEOPLE', 'Personen müssen unterschiedlich sein.')
        if data.get('confirmReleaseSingleUse') is True:
            _require(len(ids) == 1, 'INVALID_PEOPLE', 'Genau eine zweite Person auswählen.')
        from external_accommodation import external_plan, release_standard_period
        hotel = event_get(Hotel, int(data.get('hotelId', 0)))
        external = bool(hotel and hotel.accommodation_type == 'EXTERNAL')
        if data.get('previewToken') and not external:
            raise SplitError('STALE_EXTERNAL_STAY', 'Externe Unterkunft hat sich geändert. Bitte Vorschau erneut prüfen.', 409)
        replaced = []
        if external:
            _require(not data.get('joinBookingId'), 'INVALID_JOIN', 'Externe Aufenthalte als neue Zuweisung anlegen.')
            if not data.get('previewToken'):
                raise SplitError('STALE_EXTERNAL_STAY', 'Bitte Vorschau vor dem Speichern prüfen.', 409)
            try:
                plan = external_plan(data)
            except SplitError as error:
                raise SplitError(error.code, error.message, 409) from error
            if data['previewToken'] != plan['previewToken']:
                raise SplitError('STALE_EXTERNAL_STAY', 'Aufenthalt hat sich geändert. Bitte Vorschau erneut prüfen.', 409)
            if plan['replacedBookings']:
                replaced = [event_get(RoomBooking, int(row['bookingId'])).to_dict() for row in plan['replacedBookings']]
                g.audit_snapshot = {'replacedBookings': replaced}
                release_standard_period(plan)
        interval = {key: data.get(key) for key in ('checkInDate', 'checkOutDate')}
        # Exact frozen selection, no implicit intersection or replacement.
        people = [event_get(Athlete, identity, required=True) for identity in ids]
        for person in people:
            require_assignable(person)
            coverage = coverage_for(person)
            _require(coverage['coverageStatus'] != 'CONFLICT' and (external or interval in coverage['openIntervals']),
                     'OPEN_INTERVAL_CHANGED', 'Der gewählte offene Zeitraum muss für alle Personen identisch und noch offen sein. Bitte Ansicht aktualisieren.')
        from app import _initialize_new_booking_counts_as_single
        initialized = _initialize_new_booking_counts_as_single({**data, 'athleteIds': ids}, people=people)
        if data.get('bedroomIndex') is not None and not data.get('joinBookingId'):
            from app import _validate_booking_payload, _save_booking_from_payload
            validated, _, error = _validate_booking_payload(initialized)
            if error:
                db.session.rollback()
                return error
            booking = _save_booking_from_payload(validated, commit=False)
            result = {'success': True, 'booking': booking.to_dict(),
                      'people': [{'personId': str(person.id), 'accommodationCoverage': coverage_for(person)} for person in people]}
            db.session.commit()
            return jsonify(result), 201
        default_flag = initialized['countsAsSingle']
        response = _mutate_segment(people[0].id, data_override=data, commit=False,
                                   new_booking_default=default_flag, additional_people=people[1:])
        body, status = response if isinstance(response, tuple) else (response, 200)
        if status >= 400:
            db.session.rollback()
            return response
        booking = event_get(RoomBooking, int(body.get_json()['booking']['id']))
        db.session.expire(booking, ['occupants'])
        result = {'success': True, 'booking': booking.to_dict(),
                  'people': [{'personId': str(person.id), 'accommodationCoverage': coverage_for(person)} for person in people]}
        if replaced:
            result['affectedHotelIds'] = sorted({row['hotel']['id'] for row in replaced})
            result['affectedAthleteIds'] = sorted({occ['athlete']['id'] for row in replaced for occ in row['occupants']})
        db.session.commit()
        return jsonify(result), 201
    except SplitError as error:
        db.session.rollback()
        return jsonify(error='VALIDATION_ERROR', reasonCode=error.code, message=error.message), error.status
    except InvalidSegment as error:
        db.session.rollback()
        return jsonify(error='VALIDATION_ERROR', reasonCode=error.code, message=error.message), 400
    except (ValueError, TypeError):
        db.session.rollback()
        return jsonify(error='VALIDATION_ERROR', reasonCode='INVALID_PEOPLE', message='Ungültige Personenauswahl.'), 400
    except Exception:
        db.session.rollback()
        raise


@accommodation_segments.route('/api/assignments/bookings/<int:booking_id>/split-preview', methods=['GET'])
@accommodation_segments.route('/api/assignments/bookings/<int:booking_id>/split', methods=['POST'])
def split_booking(booking_id):
    from accommodation_split import SplitError, split_plan, preview_token, apply_split
    try:
        lock_accommodation_writes()
        booking = event_get(RoomBooking, booking_id)
        if not booking:
            raise SplitError('STALE_SPLIT', 'Zuweisung wurde entfernt. Bitte Ansicht aktualisieren.', 409)
        if request.method == 'GET':
            data = {'athleteIds': request.args.get('athleteIds', '').split(','), 'splitDate': request.args.get('splitDate')}
        else:
            data = request.get_json(silent=True) or {}
            if not isinstance(data, dict):
                raise SplitError('INVALID_SPLIT', 'Ungültige Teilungsdaten.')
            if not data.get('previewToken') or data.get('previewToken') != preview_token(booking, data.get('athleteIds'), data.get('splitDate')):
                raise SplitError('STALE_SPLIT', 'Zuweisungen haben sich geändert. Bitte Vorschau erneut prüfen.', 409)
        plan = split_plan(booking, data.get('athleteIds'), data.get('splitDate'))
        if request.method == 'GET':
            db.session.rollback()  # release the preview's transaction lock; no writes
            response = jsonify(plan)
            response.headers['Cache-Control'] = 'no-store'
            return response
        g.audit_snapshot = booking.to_dict()
        result = apply_split(booking, plan)
        db.session.commit()
        return jsonify(result)
    except SplitError as error:
        db.session.rollback()
        return jsonify(error='VALIDATION_ERROR', reasonCode=error.code, message=error.message), error.status
    except Exception:
        db.session.rollback()
        raise


@accommodation_segments.route('/api/assignments/segments/preview', methods=['GET'])
def preview_external_segment():
    """Read-only preview; confirmation reuses the atomic shared ADD endpoint."""
    from external_accommodation import external_plan
    try:
        lock_accommodation_writes()
        data = {'athleteIds': request.args.get('athleteIds', '').split(','),
                'hotelId': request.args.get('hotelId'), 'checkInDate': request.args.get('checkInDate'),
                'checkOutDate': request.args.get('checkOutDate'),
                'replaceStandard': request.args.get('replaceStandard') == 'true',
                'openInterval': {'checkInDate': request.args.get('openCheckInDate'), 'checkOutDate': request.args.get('openCheckOutDate')}}
        plan = external_plan(data)
        response = jsonify(plan)
        response.headers['Cache-Control'] = 'no-store'
        return response
    except SplitError as error:
        return jsonify(error='VALIDATION_ERROR', reasonCode=error.code, message=error.message), error.status
    finally:
        db.session.rollback()


@accommodation_segments.post('/api/assignments/bookings/<int:booking_id>/bedroom')
def resolve_legacy_bedroom(booking_id):
    """Bind the current apartment booking in place, without replacing occupants."""
    from app import _build_virtual_slots, _validate_booking_payload
    from apartment_occupancy import audit_apartment_change
    from models import HotelRoomInventory

    try:
        lock_accommodation_writes()
        booking = event_get(RoomBooking, booking_id, required=True)
        data = request.get_json(silent=True) or {}
        _require(isinstance(data, dict), 'INVALID_BEDROOM', 'Ungültige Schlafraumzuordnung.')
        _require(booking.hotel.accommodation_type != 'EXTERNAL' and booking.bedroom_index is None
                 and booking.room_type and booking.room_type.apartment_layout,
                 'LEGACY_APARTMENT_REQUIRED', 'Die Buchung hat keinen offenen Schlafraumbezug.')
        people = sorted(str(row.athlete_id) for row in booking.occupants)
        before = booking.to_dict()
        expected = {key: before[key] for key in ('checkInDate', 'checkOutDate', 'roomNumber', 'countsAsSingle')}
        expected['athleteIds'] = people
        _require(data.get('expected') == expected, 'STALE_LEGACY_BOOKING',
                 'Die Buchung wurde geändert. Bitte Ansicht aktualisieren und die Personen erneut prüfen.')
        _require(not booking.counts_as_single or len(people) == 1,
                 'LEGACY_SINGLE_USE_CONFLICT', 'Mehrere Personen mit hinterlegter EZ-Nutzung. Bitte Belegung fachlich klären.')
        scope = {'hotel_id': booking.hotel_id, 'room_type_id': booking.room_type_id}
        inventories = event_query(HotelRoomInventory).filter_by(**scope).all()
        bookings = event_query(RoomBooking).filter_by(**scope).options(db.joinedload(RoomBooking.occupants)).all()
        slots = _build_virtual_slots(booking.hotel, booking.room_type, inventories, bookings)
        slot = next((row for row in slots if row['inventoryId'] and booking in row['bookings']), None)
        _require(slot and data.get('inventoryId') == slot['inventoryId'] and data.get('roomNumber') == slot['roomNumber'],
                 'STALE_APARTMENT_SLOT', 'Das bestätigte Apartment ist nicht mehr eindeutig verfügbar. Bitte Ansicht aktualisieren.')
        payload, _, error = _validate_booking_payload({
            **expected, 'hotelId': booking.hotel_id, 'roomTypeId': booking.room_type_id,
            'roomNumber': slot['roomNumber'], 'inventoryId': slot['inventoryId'],
            'bedroomIndex': data.get('bedroomIndex'),
        }, existing_booking=booking, legacy_apartment_slots=slots)
        if error:
            db.session.rollback()
            return error
        booking.room_number = payload['room_number']
        booking.bedroom_index = payload['bedroom_index']
        audit_apartment_change(booking, 'Schlafraum zugeordnet', {
            **expected, 'previousRoomNumber': expected['roomNumber'], 'roomNumber': booking.room_number,
            'inventoryId': slot['inventoryId'], 'bedroomIndex': booking.bedroom_index,
        })
        result = booking.to_dict()
        db.session.commit()
        g.atomic_apartment_audit = True
        return jsonify(result)
    except InvalidSegment as error:
        db.session.rollback()
        return jsonify(error='VALIDATION_ERROR', reasonCode=error.code, message=error.message), 400
    except Exception:
        db.session.rollback()
        raise
