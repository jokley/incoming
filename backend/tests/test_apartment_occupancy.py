from datetime import date
from types import SimpleNamespace

import pytest

from apartment_occupancy import evaluate
from accommodation_mutations import physical_room_usage
from test_accommodation_segments import state
from test_real_workbook_import import database
from models import HotelRoomInventory, RoomBooking, db


def booking(bedroom, people):
    return SimpleNamespace(bedroom_index=bedroom, occupants=[object()] * people,
        room_number='K1-1', check_in_date=date(2027, 3, 14), check_out_date=date(2027, 3, 27))


@pytest.mark.parametrize('bedrooms,showers,maximum', [(1,1,2),(2,1,2),(2,2,4),(3,1,2),(3,2,4),(3,3,6)])
def test_confirmed_layouts(bedrooms, showers, maximum):
    layout = {'bedrooms':[2]*bedrooms, 'showers':showers}
    start, end = date(2027,3,15), date(2027,3,20)
    # The beds may be filled in any order, including the last bedroom first.
    for room in range(1, bedrooms+1):
        assert evaluate(layout, maximum, room, 1, [], start, end) == (None, [])
        assert evaluate(layout, maximum, room, 2, [], start, end) == (None, [])
        assert evaluate(layout, maximum, room, 3, [], start, end)[0]
    if showers < bedrooms:
        occupied = [booking(index, 2) for index in range(1, showers+1)]
        assert evaluate(layout, maximum, showers+1, 1, occupied, start, end) == (None,['DU','MAX_PERSONS'])
        occupied = [booking(index, 1) for index in range(1, showers+1)]
        assert evaluate(layout, maximum, showers+1, 1, occupied, start, end) == (None,['DU'])
    else:
        occupied = [booking(index, 2) for index in range(1, bedrooms)]
        assert evaluate(layout, maximum, bedrooms, 2, occupied, start, end) == (None,[])


def test_mixed_layout_uses_same_shower_rule():
    layout = {'bedrooms':[2, 1], 'showers':1}
    start, end = date(2027,3,15), date(2027,3,20)
    assert evaluate(layout,2,2,1,[booking(1,1)],start,end) == (None,['DU'])
    assert evaluate(layout,2,2,2,[],start,end)[0]
    occupied = [booking(1,1), booking(2,1)]
    assert physical_room_usage(occupied) == 1
    assert evaluate(layout,2,2,1,[booking(None,1)],start,end)[0]


def test_apartment_segment_booking_enforces_limits_and_keeps_one_physical_unit(state):
    client, people, hotel, room_type = state
    room_type.name = 'APP: verified fixture'
    room_type.apartment_layout = {'bedrooms':[2,2], 'showers':1}
    inventory = HotelRoomInventory.query.one()
    inventory.room_count = 1
    db.session.commit()
    from app import _inventory_room_number
    base = dict(hotelId=str(hotel.id), roomTypeId=str(room_type.id), inventoryId=str(inventory.id),
                roomNumber=_inventory_room_number(inventory.id,1), checkInDate='2027-03-14',checkOutDate='2027-03-27')
    from test_assignment_availability import projection
    before = projection(state)
    assert before['hotels'][str(hotel.id)]['state'] == 'FIT_ALL'
    assert len([row for row in before['targets']['0'] if row['status'] == 'valid']) == 2
    result = client.post('/api/assignments/segments',json={**base,'bedroomIndex':1,
        'athleteIds':[str(person.id) for person in people[:2]]})
    assert result.status_code == 201, result.json
    assert result.json['booking']['bedroomIndex'] == 1
    assert result.json['booking']['countsAsSingle'] is False
    second = {**base,'bedroomIndex':2,'athleteIds':[str(people[2].id)]}
    refused = client.post('/api/assignments/segments',json=second)
    assert refused.json['reasonCode'] == 'APARTMENT_EXCEPTION_REQUIRED'
    assert RoomBooking.query.count() == 1
    assert client.post('/api/assignments/segments',json={**second,'bedroomIndex':1,
        'confirmApartmentException':True,'apartmentExceptionReason':'Test'}).json['reasonCode'] == 'APARTMENT_PHYSICAL_LIMIT'


@pytest.mark.parametrize('case', ['overlap', 'identical', 'full', 'contingent', 'occupied_extension', 'ez', 'approved', 'other_layout'])
def test_join_single_double_apartment(state, case):
    from app import _inventory_room_number, get_assignment_availability
    from routes.accommodation_segments import coverage_for
    from test_accommodation_segments import data, snapshot

    client, people, _, room_type = state
    client.application.add_url_rule('/api/assignments/availability', view_func=get_assignment_availability, methods=['POST'])
    resident, newcomer, third = people
    resident.arrival_date, resident.departure_date = date(2027, 3, 6), date(2027, 3, 20)
    third.arrival_date, third.departure_date = resident.arrival_date, resident.departure_date
    start, end = (6, 20) if case == 'identical' else (4, 13)
    newcomer.arrival_date, newcomer.departure_date = date(2027, 3, start), date(2027, 3, end)
    if case == 'occupied_extension':
        third.arrival_date, third.departure_date = date(2027, 3, 4), resident.arrival_date
    for person in people:
        person.room_type = 'Double shared'
        person.operative_stay_segments = [{
            'checkInDate': person.arrival_date.isoformat(), 'checkOutDate': person.departure_date.isoformat(),
            'roomType': person.room_type,
        }]
    if case == 'approved':
        newcomer.single_room_status = 'APPROVED_EXTRA'
    room_type.name = 'APP: verified fixture'
    room_type.apartment_layout = {'bedrooms': [2, 2] if case == 'other_layout' else [2], 'showers': 1}
    inventory = HotelRoomInventory.query.one()
    inventory.room_count = 1
    if case == 'contingent':
        inventory.available_from = resident.arrival_date
    db.session.commit()

    def assign(start, end, members, **extra):
        return client.post('/api/assignments/segments', json=data(
            state, start, end, room=_inventory_room_number(inventory.id, 1),
            athleteIds=[str(person.id) for person in members], **extra))

    if case == 'occupied_extension':
        occupied = assign(4, 6, [third], bedroomIndex=1)
        assert occupied.status_code == 201, occupied.json

    original = assign(6, 20, [resident, third] if case == 'full' else [resident],
                      bedroomIndex=1, countsAsSingle=case == 'ez')
    assert original.status_code == 201, original.json
    booking_id = original.json['booking']['id']
    booking = db.session.get(RoomBooking, int(booking_id))
    booking.occupants[0].role = 'resident-role'
    db.session.commit()
    before = snapshot()

    preview = client.post('/api/assignments/availability', json={'needs': [{
        'key': 'newcomer', 'athleteIds': [str(newcomer.id)],
        'checkInDate': newcomer.arrival_date.isoformat(), 'checkOutDate': newcomer.departure_date.isoformat(),
    }]})
    assert preview.status_code == 200, preview.json
    target = next(row for row in preview.json['targets']['newcomer'] if row['slotId'] == f'booking:{booking_id}')
    assert snapshot() == before
    result = assign(start, end, [newcomer], joinBookingId=booking_id)
    blocked = {'full': 'CAPACITY_EXCEEDED', 'contingent': 'NO_KONTINGENT', 'ez': 'ROOM_SINGLE_USE',
               'occupied_extension': 'APARTMENT_PHYSICAL_LIMIT', 'approved': 'SHARED_DATES_DIFFER',
               'other_layout': 'SHARED_DATES_DIFFER'}
    if case in blocked:
        assert target['status'] == 'blocked'
        assert result.status_code == 400 and result.json['reasonCode'] == blocked[case]
        assert snapshot() == before
        return

    assert target['status'] == 'valid', target
    assert result.status_code == 201, result.json
    assert result.json['booking']['id'] == booking_id
    assert all(coverage_for(person)['coverageStatus'] == 'FULLY_ASSIGNED' for person in (resident, newcomer))
    rows = RoomBooking.query.order_by(RoomBooking.check_in_date).all()
    assert len(rows) == (1 if case == 'identical' else 3)
    assert all(row.bedroom_index == 1 and row.room_number == booking.room_number
               and not row.effective_counts_as_single for row in rows)
    assert all(member.role == 'resident-role' for row in rows for member in row.occupants
               if member.athlete_id == resident.id)
    for day in range(start, 20):
        night = date(2027, 3, day)
        active = [row for row in rows if row.check_in_date <= night < row.check_out_date]
        assert len(active) == 1
        assert {member.athlete_id for member in active[0].occupants} == {
            person.id for person in (resident, newcomer) if person.arrival_date <= night < person.departure_date}
