import os
import sys
import unittest
from datetime import date, datetime
import json


sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from test_support import configure_test_app, postgres_test_url

database_url = postgres_test_url()
os.environ['DATABASE_URL'] = database_url

from app import app  # noqa: E402
from models import (  # noqa: E402
    Athlete,
    Competition,
    Event,
    EventCompetition,
    FisRoomAssignment,
    Hotel,
    HotelRoomInventory,
    RoomBooking,
    RoomBookingOccupant,
    RoomType,
    db,
)


class AssignmentPlanningProjectionTest(unittest.TestCase):
    def setUp(self):
        configure_test_app(app)
        with app.app_context():
            db.drop_all()
            db.create_all()
            double = RoomType(name='Double', max_persons=2)
            hotel = Hotel(name='Projection Hotel', location='Test', region='Test')
            db.session.add_all([double, hotel])
            db.session.flush()
            db.session.add(HotelRoomInventory(
                hotel_id=hotel.id,
                room_type_id=double.id,
                available_from=date(2027, 3, 1),
                available_until=date(2027, 3, 31),
                room_count=5,
            ))
            db.session.commit()

    def tearDown(self):
        with app.app_context():
            db.session.remove()

    def test_person_and_planning_coverage_expose_adjacent_segments_without_rewriting_bookings(self):
        with app.app_context():
            athlete=self.athlete('Split','Person')
            athlete.arrival_date=date(2027,3,14)
            athlete.departure_date=date(2027,3,27)
            db.session.add(athlete); db.session.flush()
            person_id=athlete.id
            for start,end in [(14,20),(20,27)]:
                booking=RoomBooking(hotel=Hotel.query.one(),room_type=RoomType.query.one(),
                    check_in_date=date(2027,3,start),check_out_date=date(2027,3,end),counts_as_single=False)
                db.session.add(RoomBookingOccupant(athlete=athlete,room_booking=booking))
            db.session.commit()
            frozen=[(b.id,b.check_in_date,b.check_out_date,b.counts_as_single) for b in RoomBooking.query.order_by(RoomBooking.id).all()]
        client=app.test_client()
        person=client.get(f'/api/athletes/{person_id}').get_json()
        coverage=person['accommodationCoverage']
        self.assertEqual(coverage['coverageStatus'],'FULLY_ASSIGNED')
        self.assertEqual(coverage['openIntervals'],[])
        self.assertEqual(len(coverage['segments']),2)
        self.assertEqual(client.get('/api/athletes').get_json()[0]['accommodationCoverage'],coverage)
        planning=client.get('/api/assignments/planning-view?includeValidations=false').get_json()
        self.assertEqual(planning['units']['assigned'][0]['occupants'][0]['accommodationCoverage'],coverage)
        with app.app_context():
            self.assertEqual([(b.id,b.check_in_date,b.check_out_date,b.counts_as_single) for b in RoomBooking.query.order_by(RoomBooking.id).all()],frozen)

    def test_booking_state_matches_full_projection_only_for_affected_scope(self):
        with app.app_context():
            hotel = Hotel.query.one()
            other = Hotel(name='Unchanged Hotel')
            first = self.athlete('First', 'Pair', partner='Second Pair')
            second = self.athlete('Second', 'Pair', partner='First Pair')
            unrelated = self.athlete('Unchanged', 'Person')
            db.session.add_all([other, first, second, unrelated])
            db.session.flush()
            booking = RoomBooking(hotel=hotel, room_type=RoomType.query.one(), room_number='K1-1',
                check_in_date=first.arrival_date, check_out_date=first.departure_date, counts_as_single=False)
            db.session.add(RoomBookingOccupant(athlete=first, room_booking=booking))
            db.session.commit()
            first_id, second_id, hotel_id, booking_id = first.id, second.id, hotel.id, booking.id

        client = app.test_client()
        path = f'/api/assignments/booking-state?athleteIds={first_id}&hotelIds={hotel_id}'
        for remove in (False, True):
            if remove:
                result = client.post(f'/api/assignments/bookings/{booking_id}/unassign').get_json()
                self.assertEqual(result['athleteIds'], [str(first_id)])
                self.assertEqual(result['hotelId'], str(hotel_id))
            response = client.get(path)
            self.assertEqual(response.status_code, 200)
            scoped = response.get_json()
            full = client.get('/api/assignments/planning-view?includeValidations=false').get_json()
            self.assertEqual(scoped['hotels'], [hotel for hotel in full['hotels'] if hotel['hotelId'] == str(hotel_id)])
            self.assertEqual(scoped['units']['assigned'], [])
            scoped_unit, = scoped['units']['unassigned']
            self.assertEqual({person['athleteId'] for person in scoped_unit['occupants']}, {str(first_id), str(second_id)})
            full_unit = next(unit for unit in full['units']['unassigned'] if unit['unitId'] == scoped_unit['unitId'])
            for person in full_unit['occupants']:
                person.pop('provisionalAccommodation')
                person.pop('provisionalWorldChampion')
            self.assertEqual(scoped_unit, full_unit)

    def test_existing_hotel_and_contingent_comments_are_projected_without_capacity_changes(self):
        with app.app_context():
            hotel=Hotel.query.one()
            inventory=HotelRoomInventory.query.one()
            hotel.comment='Hotel operational note'
            inventory.comment='Contingent operational note'
            inventory_id=str(inventory.id)
            room_type_id=str(inventory.room_type_id)
            db.session.commit()
        response=app.test_client().get('/api/assignments/planning-view?includeValidations=false')
        self.assertEqual(response.status_code,200)
        projected=response.get_json()['hotels'][0]
        self.assertEqual(projected['comment'],'Hotel operational note')
        self.assertEqual(projected['inventoryComments'],[{'id':inventory_id,'roomTypeId':room_type_id,
            'availableFrom':'2027-03-01','availableUntil':'2027-03-31','comment':'Contingent operational note'}])
        self.assertEqual(len(projected['slots']),5)
        with app.app_context():
            Hotel.query.one().comment=None
            HotelRoomInventory.query.one().comment='   '
            db.session.commit()
        projected=app.test_client().get('/api/assignments/planning-view?includeValidations=false').get_json()['hotels'][0]
        self.assertIsNone(projected['comment'])
        self.assertEqual(projected['inventoryComments'],[])

    @staticmethod
    def athlete(firstname, lastname, nation='AUT', discipline='Big Air', gender='F', partner=None):
        return Athlete(
            firstname=firstname,
            lastname=lastname,
            nation_code=nation,
            discipline=discipline,
            gender=gender,
            function='Athlete',
            room_type='Double shared' if partner else 'Single',
            shared_with_name=partner,
            arrival_date=date(2027, 3, 10),
            departure_date=date(2027, 3, 14),
        )

    def planning(self):
        response = app.test_client().get('/api/assignments/planning-view')
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def test_slim_planning_defers_validations_without_changing_results(self):
        with app.app_context():
            db.session.add(self.athlete('Mia', 'Berger'))
            db.session.commit()

        client = app.test_client()
        full_response = client.get('/api/assignments/planning-view')
        slim_response = client.get(
            '/api/assignments/planning-view?includeValidations=false')
        self.assertEqual(full_response.status_code, 200)
        self.assertEqual(slim_response.status_code, 200)

        full = full_response.get_json()
        slim = slim_response.get_json()
        slash_response = client.get('/api/assignments/planning-view/')
        self.assertEqual(slash_response.status_code, 200)
        self.assertEqual(slash_response.get_json(), full)
        self.assertEqual(slim['timeline'], full['timeline'])
        self.assertEqual(slim['units'], full['units'])
        self.assertEqual(slim['hotels'], full['hotels'])
        self.assertEqual(slim['validationByUnit'], {})
        self.assertLess(len(slim_response.data), len(full_response.data))

        for validation_key, expected in full['validationByUnit'].items():
            targeted = client.get(
                f'/api/assignments/planning-view/validations/{validation_key}')
            self.assertEqual(targeted.status_code, 200)
            self.assertEqual(targeted.get_json(), {
                'validationKey': validation_key,
                'validations': expected,
            })

        missing = client.get(
            '/api/assignments/planning-view/validations/missing-unit')
        self.assertEqual(missing.status_code, 404)

    def test_new_athletes_and_nations_appear_without_persisted_units_or_rebuild(self):
        with app.app_context():
            db.session.add(self.athlete('Mia', 'Berger'))
            db.session.commit()

        first = self.planning()
        self.assertEqual([unit['nationCode'] for unit in first['units']['unassigned']], ['AUT'])

        with app.app_context():
            db.session.add(self.athlete('Noah', 'Keller', nation='SUI', discipline='Moguls', gender='M'))
            db.session.commit()

        second = self.planning()
        units = second['units']['unassigned']
        self.assertEqual({unit['nationCode'] for unit in units}, {'AUT', 'SUI'})
        with app.app_context():
            self.assertEqual(FisRoomAssignment.query.count(), 0)
        sui = next(unit for unit in units if unit['nationCode'] == 'SUI')
        self.assertEqual(sui['occupants'][0]['discipline'], 'Moguls')
        self.assertEqual(sui['occupants'][0]['gender'], 'M')

    def test_partner_projection_is_deterministic_and_ignores_legacy_fis_units(self):
        with app.app_context():
            mia = self.athlete('Mia', 'Berger', partner='KELLER, Noah')
            noah = self.athlete('Noah', 'Keller', gender='F', partner='BERGER, Mia')
            db.session.add_all([mia, noah])
            db.session.flush()
            db.session.add(FisRoomAssignment(
                source_row_key='stale-legacy-row',
                room_type='Single',
                person1_id=mia.id,
                check_in_date=date(2020, 1, 1),
                check_out_date=date(2020, 1, 2),
            ))
            db.session.commit()

        first = self.planning()['units']['unassigned']
        second = self.planning()['units']['unassigned']
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]['unitId'], second[0]['unitId'])
        self.assertTrue(first[0]['unitId'].startswith('athlete-unit-'))
        self.assertEqual({occupant['name'] for occupant in first[0]['occupants']}, {'Mia Berger', 'Noah Keller'})
        self.assertEqual(first[0]['checkInDate'], '2027-03-10')

    def test_room_booking_marks_projected_athletes_assigned_and_is_displayed(self):
        with app.app_context():
            mia = self.athlete('Mia', 'Berger', partner='KELLER, Noah')
            noah = self.athlete('Noah', 'Keller', gender='F', partner='BERGER, Mia')
            db.session.add_all([mia, noah])
            db.session.flush()
            hotel = Hotel.query.one()
            room_type = RoomType.query.one()
            booking = RoomBooking(
                hotel_id=hotel.id,
                room_type_id=room_type.id,
                room_number='Slot 01',
                check_in_date=date(2027, 3, 10),
                check_out_date=date(2027, 3, 14),
            )
            db.session.add(booking)
            db.session.flush()
            db.session.add_all([
                RoomBookingOccupant(room_booking_id=booking.id, athlete_id=mia.id),
                RoomBookingOccupant(room_booking_id=booking.id, athlete_id=noah.id),
            ])
            db.session.commit()
            booking_id = str(booking.id)

        planning = self.planning()
        self.assertEqual(planning['units']['unassigned'], [])
        unit = planning['units']['assigned'][0]
        self.assertTrue(unit['isFullyAssigned'])
        self.assertEqual(unit['assignedBookingId'], booking_id)
        self.assertEqual(unit['assignedHotelName'], 'Projection Hotel')
        self.assertEqual(unit['occupants'][0]['assignedHotelName'], 'Projection Hotel')
        grid_bookings = [
            booking
            for hotel in planning['hotels']
            for slot in hotel['slots']
            for booking in slot['bookings']
        ]
        self.assertEqual(grid_bookings[0]['bookingId'], booking_id)
        self.assertEqual(grid_bookings[0]['roomNumber'], 'Zimmer 01')
        self.assertEqual(grid_bookings[0]['occupants'][0]['arrivalDate'], '2027-03-10')
        self.assertEqual(grid_bookings[0]['occupants'][0]['departureDate'], '2027-03-14')
        client = app.test_client()
        grouped = client.get('/api/room-bookings/grouped')
        self.assertEqual(grouped.status_code, 200)
        for path in ['/api/room-bookings/grouped/', '/room-bookings/grouped',
                     '/room-bookings/grouped/', '/api/room-assignments/grouped',
                     '/api/room-assignments/grouped/']:
            with self.subTest(path=path):
                alias = client.get(path)
                self.assertEqual(alias.status_code, 200)
                self.assertEqual(alias.get_json(), grouped.get_json())

    def test_quota_api_projects_one_person_assignment_to_all_memberships(self):
        with app.app_context():
            big_air = Competition(import_code='BA', code='6182', name='Big Air M',
                display_name='Snowboard Big Air', sport='Snowboard', gender='M',
                team_competition=False, quota_discipline='Snowboard Big Air')
            slopestyle = Competition(import_code='SS', code='6188', name='Slopestyle M',
                display_name='Snowboard Slopestyle', sport='Snowboard', gender='M',
                team_competition=False, quota_discipline='Snowboard Slopestyle')
            luca = self.athlete('Luca', 'MERIMEE MANTOVANI', nation='BRA', gender='M')
            luca.competitions = [big_air, slopestyle]
            event = db.session.get(Event, int(app.config['OPERATIONAL_EVENT_ID']))
            mapping = EventCompetition(event=event, competition=big_air,
                fis_codex='6182', import_code='WSC_BA_M_6182', official_name="Men's Big Air")
            db.session.add_all([big_air, slopestyle, luca, event, mapping])
            db.session.flush()
            booking = RoomBooking(hotel_id=Hotel.query.one().id,
                room_type_id=RoomType.query.one().id, room_number='Slot 01',
                check_in_date=date(2027, 3, 10), check_out_date=date(2027, 3, 14))
            db.session.add(booking)
            db.session.flush()
            db.session.add(RoomBookingOccupant(room_booking_id=booking.id, athlete_id=luca.id))
            db.session.commit()
            booking_id = booking.id

        planning = app.test_client().get('/api/assignments/planning-view?includeValidations=false').get_json()
        occupant = planning['units']['assigned'][0]['occupants'][0]
        self.assertEqual([(item['name'], item['displayName']) for item in occupant['competitions']],
                         [('Big Air M', 'Snowboard Big Air'), ('Slopestyle M', 'Snowboard Slopestyle')])
        self.assertEqual(len({item['id'] for item in occupant['competitions']}), 2)
        self.assertEqual({(item['sport'], item['family']) for item in occupant['competitions']}, {('Snowboard', 'Snowboard')})
        booked = next(b for h in planning['hotels'] for slot in h['slots'] for b in slot['bookings'])
        self.assertEqual(booked['occupants'][0]['competitions'], occupant['competitions'])

        response = app.test_client().get('/api/fis/official-quotas?nationCode=BRA')
        self.assertEqual(response.status_code, 200)
        disposition = {row['discipline']: (row['peopleAssigned'], row['peopleTotal'])
                       for row in response.get_json()}
        self.assertEqual(disposition, {
            'Snowboard Big Air': (1, 1),
            'Snowboard Slopestyle': (1, 1),
        })
        self.assertEqual({row['discipline']: row['singleRoomsUsed']
                          for row in response.get_json()}, {
            'Snowboard Big Air': 0,
            'Snowboard Slopestyle': 0,
        })
        self.assertFalse(app.test_client().get('/api/athletes').get_json()[0]
                         ['assignment']['countsAsSingle'])

        toggled = app.test_client().put(
            f'/api/assignments/bookings/{booking_id}', json={'countsAsSingle': True})
        self.assertEqual(toggled.status_code, 200)
        self.assertTrue(toggled.get_json()['countsAsSingle'])
        self.assertEqual(toggled.get_json()['roomType']['name'], 'Double')
        quota_with_override = app.test_client().get(
            '/api/fis/official-quotas?nationCode=BRA').get_json()
        self.assertEqual({row['discipline']: row['singleRoomsUsed']
                          for row in quota_with_override}, {
            'Snowboard Big Air': 1,
            'Snowboard Slopestyle': 0,
        })
        athlete_payload = app.test_client().get('/api/athletes').get_json()[0]
        self.assertTrue(athlete_payload['assignment']['countsAsSingle'])
        self.assertEqual(athlete_payload['assignment']['roomTypeName'], 'Double')

        with app.app_context():
            mapping = EventCompetition.query.one()
            mapping.fis_codex = '9999'
            mapping.import_code = 'CHANGED_BA_M'
            db.session.commit()
        changed = app.test_client().get('/api/fis/official-quotas?nationCode=BRA').get_json()
        self.assertEqual({row['discipline']: (row['peopleAssigned'], row['peopleTotal'])
                          for row in changed}, disposition)
        self.assertEqual({row['discipline']: row['singleRoomsUsed'] for row in changed}, {
            'Snowboard Big Air': 1,
            'Snowboard Slopestyle': 0,
        })

        untoggled = app.test_client().put(
            f'/api/assignments/bookings/{booking_id}', json={'countsAsSingle': False})
        self.assertEqual(untoggled.status_code, 200)
        self.assertFalse(untoggled.get_json()['countsAsSingle'])
        self.assertEqual(untoggled.get_json()['roomType']['name'], 'Double')
        quota_without_override = app.test_client().get(
            '/api/fis/official-quotas?nationCode=BRA').get_json()
        self.assertEqual({row['discipline']: row['singleRoomsUsed']
                          for row in quota_without_override}, {
            'Snowboard Big Air': 0,
            'Snowboard Slopestyle': 0,
        })
        self.assertEqual({row['discipline']: (row['peopleAssigned'], row['peopleTotal'])
                          for row in quota_without_override}, disposition)

        with app.app_context():
            single = RoomType(name='Single', max_persons=1)
            db.session.add(single)
            db.session.flush()
            db.session.add(HotelRoomInventory(hotel_id=Hotel.query.one().id,
                room_type_id=single.id, available_from=date(2027, 3, 1),
                available_until=date(2027, 3, 31), room_count=1))
            db.session.commit()
            single_id = single.id
        physical_single = app.test_client().put(
            f'/api/assignments/bookings/{booking_id}', json={'roomTypeId': str(single_id)})
        self.assertEqual(physical_single.status_code, 200)
        self.assertEqual(physical_single.get_json()['roomType']['name'], 'Single')
        self.assertFalse(physical_single.get_json()['countsAsSingle'])
        quota_in_physical_single = app.test_client().get(
            '/api/fis/official-quotas?nationCode=BRA').get_json()
        self.assertEqual({row['discipline']: row['singleRoomsUsed']
                          for row in quota_in_physical_single}, {
            'Snowboard Big Air': 0,
            'Snowboard Slopestyle': 0,
        })
        self.assertFalse(app.test_client().get('/api/athletes').get_json()[0]
                         ['assignment']['countsAsSingle'])

        physical_single_with_override = app.test_client().put(
            f'/api/assignments/bookings/{booking_id}', json={'countsAsSingle': True})
        self.assertEqual(physical_single_with_override.status_code, 200)
        self.assertEqual(physical_single_with_override.get_json()['roomType']['name'], 'Single')
        self.assertTrue(physical_single_with_override.get_json()['countsAsSingle'])
        quota_in_overridden_physical_single = app.test_client().get(
            '/api/fis/official-quotas?nationCode=BRA').get_json()
        self.assertEqual({row['discipline']: row['singleRoomsUsed']
                          for row in quota_in_overridden_physical_single}, {
            'Snowboard Big Air': 1,
            'Snowboard Slopestyle': 0,
        })
        self.assertTrue(app.test_client().get('/api/athletes').get_json()[0]
                        ['assignment']['countsAsSingle'])

    def test_pending_import_context_is_projected_into_assigned_booking(self):
        with app.app_context():
            athlete = self.athlete('Lina', 'Frei')
            athlete.roomlist_changed_at = datetime(2027, 2, 1, 10, 0)
            athlete.import_change_types_json = json.dumps(['DATE_CHANGED'])
            athlete.import_change_details_json = json.dumps([
                {'type': 'DATE_CHANGED', 'field': 'arrivalDate', 'old': '2027-03-11', 'new': '2027-03-10'},
            ])
            db.session.add(athlete)
            db.session.flush()
            booking = RoomBooking(
                hotel_id=Hotel.query.one().id,
                room_type_id=RoomType.query.one().id,
                room_number='Slot 01',
                check_in_date=date(2027, 3, 11),
                check_out_date=date(2027, 3, 14),
            )
            db.session.add(booking)
            db.session.flush()
            db.session.add(RoomBookingOccupant(room_booking_id=booking.id, athlete_id=athlete.id))
            db.session.commit()

        planning = self.planning()
        grid_booking = next(
            booking
            for hotel in planning['hotels']
            for slot in hotel['slots']
            for booking in slot['bookings']
        )
        occupant = grid_booking['occupants'][0]
        self.assertTrue(occupant['hasPendingReview'])
        self.assertEqual(occupant['importChangeTypes'], ['DATE_CHANGED'])
        self.assertEqual(occupant['importChangeDetails'][0]['old'], '2027-03-11')

    def test_room_label_survives_unassign_and_replanning(self):
        with app.app_context():
            athlete = self.athlete('Lina', 'Frei')
            db.session.add(athlete)
            db.session.commit()
            athlete_id = str(athlete.id)
            hotel_id = str(Hotel.query.one().id)
            room_type_id = str(RoomType.query.one().id)

        client = app.test_client()
        created = client.post('/api/assignments/bookings', json={
            'athleteIds': [athlete_id], 'hotelId': hotel_id, 'roomTypeId': room_type_id,
            'roomNumber': 'Zimmer 01', 'checkInDate': '2027-03-10', 'checkOutDate': '2027-03-14',
        })
        self.assertEqual(created.status_code, 201)
        booking_id = created.get_json()['id']
        self.assertEqual(client.post(f'/api/assignments/bookings/{booking_id}/unassign').status_code, 200)

        replanned = self.planning()
        room = replanned['hotels'][0]['slots'][0]
        self.assertEqual(room['roomLabel'], 'Zimmer 01')

        reassigned = client.post('/api/assignments/bookings', json={
            'athleteIds': [athlete_id], 'hotelId': hotel_id, 'roomTypeId': room_type_id,
            'roomNumber': room['roomNumber'], 'checkInDate': '2027-03-10', 'checkOutDate': '2027-03-14',
        })
        self.assertEqual(reassigned.status_code, 201)
        self.assertEqual(reassigned.get_json()['roomNumber'], room['roomNumber'])

    def test_booking_creation_accepts_athlete_ids_without_unit_id(self):
        with app.app_context():
            athlete = self.athlete('Lina', 'Frei')
            db.session.add(athlete)
            db.session.commit()
            athlete_id = str(athlete.id)
            hotel_id = str(Hotel.query.one().id)
            room_type_id = str(RoomType.query.one().id)

        response = app.test_client().post('/api/assignments/bookings', json={
            'athleteIds': [athlete_id],
            'hotelId': hotel_id,
            'roomTypeId': room_type_id,
            'roomNumber': 'Slot 01',
            'checkInDate': '2027-03-10',
            'checkOutDate': '2027-03-14',
        })
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()['occupants'][0]['athlete']['id'], athlete_id)

    def test_explicit_false_is_preserved_independent_of_entitlement_or_occupancy(self):
        with app.app_context():
            entitled = self.athlete('Lina', 'Frei')
            entitled.single_room_status = 'IN_QUOTA'
            partner = self.athlete('Mia', 'Berger')
            db.session.add_all([entitled, partner])
            db.session.commit()
            entitled_id, partner_id = str(entitled.id), str(partner.id)
            hotel_id = str(Hotel.query.one().id)
            room_type_id = str(RoomType.query.one().id)

        client = app.test_client()
        created = client.post('/api/assignments/bookings', json={
            'athleteIds': [entitled_id], 'hotelId': hotel_id, 'roomTypeId': room_type_id, 'countsAsSingle': False,
            'roomNumber': 'Slot 01', 'checkInDate': '2027-03-10', 'checkOutDate': '2027-03-14',
        })
        self.assertEqual(created.status_code, 201)
        self.assertFalse(created.get_json()['countsAsSingle'])
        booking_id = created.get_json()['id']

        shared = client.post('/api/assignments/bookings', json={
            'assignedBookingId': booking_id, 'athleteIds': [entitled_id, partner_id],
            'hotelId': hotel_id, 'roomTypeId': room_type_id, 'roomNumber': 'Slot 01',
            'checkInDate': '2027-03-10', 'checkOutDate': '2027-03-14',
        })
        self.assertEqual(shared.status_code, 200)
        self.assertFalse(shared.get_json()['countsAsSingle'])

        removed = client.post(f'/api/assignments/bookings/{booking_id}/occupants/{partner_id}/unassign')
        self.assertEqual(removed.status_code, 200)
        with app.app_context():
            self.assertFalse(db.session.get(RoomBooking, int(booking_id)).counts_as_single)

        overridden = client.put(f'/api/assignments/bookings/{booking_id}', json={'countsAsSingle': True})
        self.assertEqual(overridden.status_code, 200)
        self.assertTrue(overridden.get_json()['countsAsSingle'])

    def test_approved_extra_initializes_single_flag_independent_of_room_type(self):
        with app.app_context():
            approved_double = self.athlete('Patrick', 'Burgener')
            approved_double.single_room_status = 'APPROVED_EXTRA'
            approved_single = self.athlete('Anna', 'Single')
            approved_single.single_room_status = 'APPROVED_EXTRA'
            approved_explicit_false = self.athlete('Eva', 'Override')
            approved_explicit_false.single_room_status = 'APPROVED_EXTRA'
            ordinary_single = self.athlete('Nina', 'Ordinary')
            single = RoomType(name='Single', max_persons=1)
            db.session.add_all([
                approved_double, approved_single, approved_explicit_false,
                ordinary_single, single,
            ])
            db.session.flush()
            hotel = Hotel.query.one()
            db.session.add(HotelRoomInventory(
                hotel_id=hotel.id,
                room_type_id=single.id,
                available_from=date(2027, 3, 1),
                available_until=date(2027, 3, 31),
                room_count=2,
            ))
            db.session.commit()
            hotel_id = str(hotel.id)
            double_id = str(RoomType.query.filter_by(name='Double').one().id)
            single_id = str(single.id)
            athlete_ids = {
                'approved_double': str(approved_double.id),
                'approved_single': str(approved_single.id),
                'approved_explicit_false': str(approved_explicit_false.id),
                'ordinary_single': str(ordinary_single.id),
            }

        client = app.test_client()

        def assign(athlete_key, room_type_id, room_number):
            return client.post('/api/assignments/bookings', json={
                'athleteIds': [athlete_ids[athlete_key]],
                'hotelId': hotel_id,
                'roomTypeId': room_type_id,
                'roomNumber': room_number,
                'checkInDate': '2027-03-10',
                'checkOutDate': '2027-03-14',
            })

        approved_in_double = assign('approved_double', double_id, 'DZ 01')
        self.assertEqual(approved_in_double.status_code, 201)
        self.assertTrue(approved_in_double.get_json()['countsAsSingle'])
        approved_double_id = approved_in_double.get_json()['id']

        disabled = client.put(
            f'/api/assignments/bookings/{approved_double_id}',
            json={'countsAsSingle': False},
        )
        self.assertEqual(disabled.status_code, 200)
        self.assertFalse(disabled.get_json()['countsAsSingle'])

        unrelated_update = client.put(
            f'/api/assignments/bookings/{approved_double_id}',
            json={'roomNumber': 'DZ 01 updated'},
        )
        self.assertEqual(unrelated_update.status_code, 200)
        self.assertFalse(unrelated_update.get_json()['countsAsSingle'])
        with app.app_context():
            self.assertEqual(
                db.session.get(Athlete, int(athlete_ids['approved_double'])).single_room_status,
                'APPROVED_EXTRA',
            )

        explicit_false = client.post('/api/assignments/bookings', json={
            'athleteIds': [athlete_ids['approved_explicit_false']],
            'hotelId': hotel_id,
            'roomTypeId': double_id,
            'roomNumber': 'DZ 02',
            'checkInDate': '2027-03-10',
            'checkOutDate': '2027-03-14',
            'countsAsSingle': False,
        })
        self.assertEqual(explicit_false.status_code, 201)
        self.assertFalse(explicit_false.get_json()['countsAsSingle'])

        approved_in_single = assign('approved_single', single_id, 'EZ 01')
        self.assertEqual(approved_in_single.status_code, 201)
        self.assertTrue(approved_in_single.get_json()['countsAsSingle'])

        ordinary_in_single = assign('ordinary_single', single_id, 'EZ 02')
        self.assertEqual(ordinary_in_single.status_code, 201)
        self.assertTrue(ordinary_in_single.get_json()['countsAsSingle'])  # Physical EZ creation default; saved overrides remain authoritative.

    def test_non_entitled_single_occupant_is_not_marked_exclusive(self):
        with app.app_context():
            athlete = self.athlete('Noah', 'Keller')
            athlete.single_room_status = 'PENDING_APPROVAL'
            athlete.room_type = 'Double shared'  # No EZ request and no approved extra.
            db.session.add(athlete)
            db.session.commit()
            athlete_id = str(athlete.id)
            hotel_id = str(Hotel.query.one().id)
            room_type_id = str(RoomType.query.one().id)

        response = app.test_client().post('/api/assignments/bookings', json={
            'athleteIds': [athlete_id], 'hotelId': hotel_id, 'roomTypeId': room_type_id,
            'roomNumber': 'Slot 01', 'checkInDate': '2027-03-10', 'checkOutDate': '2027-03-14',
        })
        self.assertEqual(response.status_code, 201)
        self.assertFalse(response.get_json()['countsAsSingle'])


if __name__ == '__main__':
    unittest.main()
