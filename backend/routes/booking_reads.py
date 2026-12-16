"""Booking read aliases; writes, planning and security retain their ownership."""
from accommodation_scope import event_query, accommodation_event_id
from stay_window import assess_stay, load_stay_schedule

from flask import Blueprint, jsonify, request

from models import RoomBooking, RoomBookingOccupant, Athlete
from sqlalchemy.orm import selectinload, joinedload


booking_reads = Blueprint('booking_reads', __name__)


def _get_grouped_room_bookings_response(*, overview=False):
    bookings = event_query(RoomBooking).options(
        joinedload(RoomBooking.hotel), joinedload(RoomBooking.room_type),
        selectinload(RoomBooking.occupants).joinedload(RoomBookingOccupant.athlete)
            .selectinload(Athlete.competitions),
    ).order_by(RoomBooking.hotel_id, RoomBooking.room_number, RoomBooking.id).all()
    schedule = load_stay_schedule(accommodation_event_id())
    people = {o.athlete_id: o.athlete for booking in bookings for o in booking.occupants if o.athlete}
    if overview:
        from quota_history import approved_quota_contexts

        occupant_athletes = {}
        for person in people.values():
            contexts = approved_quota_contexts(person)
            occupant_athletes[person.id] = {
                'id': str(person.id), 'firstname': person.firstname, 'lastname': person.lastname,
                'nationCode': person.nation_code, 'gender': person.gender, 'function': person.function,
                'competitions': [{'quotaDiscipline': c.quota_discipline} for c in person.competitions],
                'accommodationRateCategory': person.accommodation_rate_category or 'STANDARD',
                'single_room_status': person.single_room_status or 'NONE',
                'singleRoomQuotaExemptReason': person.single_room_quota_exempt_reason,
                'approvedQuotaContexts': contexts,
                'approvedQuotaDisciplines': sorted({context['discipline'] for context in contexts}),
            }
        decisions = None
    else:
        from routes.athletes import fis_accommodation_decisions

        occupant_athletes = None
        decisions = fis_accommodation_decisions(people.values())
    rows = []
    for booking in bookings:
        row = booking.to_dict(accommodation_decisions=decisions, occupant_athletes=occupant_athletes)
        for occupant in row['occupants']:
            person = people[int(occupant['athlete']['id'])]
            occupant['athlete']['stayWindow'] = assess_stay(booking.check_in_date,booking.check_out_date,
                person.competitions,schedule,person.accommodation_requirement)
        rows.append(row)
    return jsonify(rows)


@booking_reads.route('/api/room-bookings/grouped', methods=['GET'])
@booking_reads.route('/api/room-bookings/grouped/', methods=['GET'])
@booking_reads.route('/room-bookings/grouped', methods=['GET'])
@booking_reads.route('/room-bookings/grouped/', methods=['GET'])
@booking_reads.route('/api/room-assignments/grouped', methods=['GET'])
@booking_reads.route('/api/room-assignments/grouped/', methods=['GET'])
def get_grouped_room_bookings():
    return _get_grouped_room_bookings_response(overview=request.args.get('view') == 'overview')


@booking_reads.route('/api/room-assignments', methods=['GET'])
@booking_reads.route('/api/room-assignments/', methods=['GET'])
@booking_reads.route('/room-assignments', methods=['GET'])
@booking_reads.route('/room-assignments/', methods=['GET'])
def get_room_assignments():
    # Backward-compatible alias. Canonical read endpoint is /api/room-bookings/grouped.
    return _get_grouped_room_bookings_response()
