"""EZ revisions retain exact provenance, history and bookings through reimports."""
import json
from copy import deepcopy
import pytest
from app import app
from models import (db, Athlete, Competition, ImportApproval, ImportSession,
                    ImportSessionEvent, RoomBooking, RoomBookingOccupant)
from test_import_event_identity import events
from test_safe_reimport import upload, run, booking

pytestmark = pytest.mark.explicit_event_ownership
KEYS = ('9300201', '9300202', '9300203')


def decision_request(key):
    return dict(decision='APPROVED', approvalType='NATION_APPROVED', approvalMethod='EMAIL',
                approvalBy='Isolated fixture team', approvalDate='2026-12-20T10:00:00Z',
                approvedPersonKeys=[key])


def ez_upload(event, session_id=None):
    def changes(rows):
        for index, row in enumerate(rows):
            row.pop('WSC_PGS_M_6170', None)
            row.update(Nationcode='BRA', Function='NSA Coach' if index < 2 else 'Athlete',
                       WSC_HP_M_6174='YES', Room_type='Single' if index < 2 else 'No room')
    rooms = [dict(Firstname=f'Person{i}', Lastname='Snapshot', Nationcode='BRA', Room_type='Single',
                  Arrival_date='03.03.2027', Departure_date='09.03.2027') for i in range(2)]
    return upload(event, codes=KEYS, changed=changes, session_id=session_id, room_data=rooms)


def values(row):
    return {column.name: getattr(row, column.name) for column in row.__table__.columns}


def bookings():
    return [[values(row) for row in model.query.order_by(model.id)]
            for model in (RoomBooking, RoomBookingOccupant)]


@pytest.fixture
def revision_case(events, monkeypatch):
    event, other = events
    monkeypatch.setitem(app.config, 'OPERATIONAL_EVENT_ID', str(event.id))
    first = ez_upload(event)
    session = db.session.get(ImportSession, int(first['session']['id']))
    pending = next(a for a in session.current_approvals if a.decision == 'PENDING')
    response = app.test_client().patch(f'/api/import/sessions/{session.id}/approvals/{pending.id}',
                                      json=decision_request(KEYS[0]))
    assert response.status_code == 200, response.json
    run(first, event)
    people = {p.fis_code: p for p in Athlete.query.filter_by(event_id=event.id)}
    first_booking = booking([people[KEYS[0]]], counts=True)
    second_booking = RoomBooking(event_id=event.id, hotel_id=first_booking.hotel_id,
        room_type_id=first_booking.room_type_id, counts_as_single=True,
        check_in_date=first_booking.check_in_date, check_out_date=first_booking.check_out_date)
    db.session.add(second_booking); db.session.flush()
    db.session.add(RoomBookingOccupant(room_booking_id=second_booking.id, athlete_id=people[KEYS[1]].id))
    foreign = Athlete(event_id=other.id, fis_code=KEYS[0], firstname='Foreign', lastname='Person',
        nation_code='BRA', function='Athlete', single_room_quota_exempt_reason='WORLD_CHAMPION',
        single_room_exemption_source='MANUAL_SET', single_room_status='NONE')
    db.session.add(foreign); db.session.commit()
    return event, session.id, people, foreign.id


@pytest.mark.parametrize('preserved', [False, True])
def test_repeated_revisions_survive_import_and_identical_reimport(revision_case, preserved):
    event, session_id, people, foreign_id = revision_case
    client = app.test_client()
    protected = bookings()
    foreign_before = values(db.session.get(Athlete, foreign_id))
    ids = {p.id for p in Athlete.query.all()}
    frozen = {}
    for iteration, selected in enumerate((KEYS[1], KEYS[0], KEYS[1])):
        if preserved or iteration:
            ez_upload(event, session_id)
        session = db.session.get(ImportSession, session_id)
        previous = next(a for a in session.current_approvals if a.decision == 'APPROVED')
        frozen[previous.id] = values(previous)
        response = client.patch(f'/api/import/sessions/{session_id}/approvals/{previous.id}',
                                json=decision_request(selected))
        assert response.status_code == 200, response.json
        db.session.expire_all()
        for key in KEYS[:2]:
            person = db.session.get(Athlete, people[key].id)
            assert person.single_room_status == ('APPROVED_EXTRA' if key == selected else 'IN_QUOTA')
            assert (person.single_room_decision_id is not None) == (key == selected)
        current = client.get(f'/api/import/sessions/{session_id}').json
        if current['status'] != 'IMPORTED':
            run({'session': current}, event)
        repeated = ez_upload(event, session_id)
        result = run(repeated, event)
        assert result['summary']['peopleCreated'] == result['summary']['peopleRemoved'] == 0
        db.session.expire_all()
        for key in KEYS[:2]:
            person = db.session.get(Athlete, people[key].id)
            assert person.single_room_status == ('APPROVED_EXTRA' if key == selected else 'IN_QUOTA')
            if key == selected:
                assert json.loads(person.single_room_decision.approved_person_keys_json) == [selected]
            else:
                assert person.single_room_decision_id is None
        assert {p.id for p in Athlete.query.all()} == ids
        assert bookings() == protected
        assert values(db.session.get(Athlete, foreign_id)) == foreign_before
        assert all(values(db.session.get(ImportApproval, key)) == value for key, value in frozen.items())
        assert ImportSessionEvent.query.filter_by(approval_id=previous.id,
            event_type='QUOTA_DECISION_REVISED_FROM').count() == 1


@pytest.mark.parametrize('protection', ['missing_origin', 'independent_decision', 'different_group', 'unselected_person'])
def test_origin_only_releases_explicitly_replaced_person_in_same_scope(revision_case, protection):
    from excel_import import apply_active_single_room_decision
    event, session_id, people, foreign_id = revision_case
    ez_upload(event, session_id)
    session = db.session.get(ImportSession, session_id)
    previous = next(a for a in session.current_approvals if a.decision == 'APPROVED')
    details = json.loads(previous.quota_details_json)
    target = people[KEYS[0]]
    original_id = target.single_room_decision_id
    if protection == 'missing_origin':
        details['preservedApprovedPeople'] = []
    else:
        independent_details = deepcopy(details)
        if protection == 'different_group':
            competition = Competition.query.filter_by(import_code='WSC_SX_M_8180').one()
            target.competitions.append(competition)
            people[KEYS[2]].competitions.append(competition)
            independent_details.update(discipline='Ski Cross', singleRoomCandidates=[{
                'personKey': KEYS[0], 'competitionIds': [str(competition.id)]}])
        key = KEYS[2] if protection == 'unselected_person' else KEYS[0]
        if protection == 'unselected_person':
            candidate = {**details['singleRoomCandidates'][0], 'personKey': key, 'function': 'Athlete'}
            details['singleRoomCandidates'].append(candidate)
            independent_details['singleRoomCandidates'].append(candidate)
        independent = ImportApproval(session_id=session_id, version_id=session.current_version_id,
            nation='BRA', approval_type='NATION_APPROVED', description='Independent', decision='APPROVED',
            quota_details_json=json.dumps(independent_details), approved_person_keys_json=json.dumps([key]), username='fixture')
        db.session.add(independent); db.session.flush()
        if protection == 'unselected_person':
            target = people[KEYS[2]]
            target.accommodation_requirement = 'REQUIRED'
            details['preservedApprovedPeople'].append({'personKey': key, 'decisionId': independent.id})
        elif protection == 'different_group':
            details['preservedApprovedPeople'][0]['decisionId'] = independent.id
        target.single_room_status = target.single_room_entitlement = 'APPROVED_EXTRA'
        target.single_room_decision_id = independent.id
        original_id = independent.id
    previous.quota_details_json = json.dumps(details)
    replacement = ImportApproval(session_id=session_id, version_id=session.current_version_id,
        nation='BRA', approval_type='NATION_APPROVED', description='Replacement', decision='APPROVED',
        quota_details_json=json.dumps(details), approved_person_keys_json=json.dumps([KEYS[1]]), username='fixture')
    db.session.add(replacement); db.session.commit()
    protected = bookings(); before = values(target); foreign_before = values(db.session.get(Athlete, foreign_id))
    preview = json.loads(session.current_version.preview_json)
    if protection == 'unselected_person':
        next(p for p in preview['people'] if p['matchKey'] == KEYS[2])['accommodationRequirement'] = 'REQUIRED'
    apply_active_single_room_decision(details, [KEYS[1]], replacement.id, preview['people'], previous.id)
    db.session.commit(); db.session.expire_all()
    assert values(db.session.get(Athlete, target.id)) == before
    assert target.single_room_decision_id == original_id
    assert values(db.session.get(Athlete, foreign_id)) == foreign_before
    assert bookings() == protected
