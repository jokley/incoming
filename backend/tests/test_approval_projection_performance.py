"""Read projection budgets and exact equivalence to uncached canonical checks."""
import json
from datetime import date
from time import perf_counter
from contextlib import contextmanager
import pytest
from sqlalchemy import event as sql_event
from app import app
from models import (db, Event, Athlete, Competition, ImportApproval, RoomBooking,
                    RoomBookingOccupant, Hotel, RoomType)
from test_import_event_identity import events, session
from quota_history import applicable_approval_groups
from approval_projection import ApprovalReadProjection

pytestmark = pytest.mark.explicit_event_ownership


@pytest.fixture
def population(events, monkeypatch):
    a,b=events
    monkeypatch.setitem(app.config,'OPERATIONAL_EVENT_ID',a.id)
    competition=Competition.query.filter_by(quota_discipline='Snowboard Alpine',gender='M').first()
    people=[]
    for owner,nation,count in ((a,'JPN',300),(a,'FIN',24),(b,'JPN',24)):
        rows=[Athlete(event_id=owner.id,firstname=f'Person{i}',lastname=nation,
            fis_code=str(1000000+i),nation_code=nation,gender='M',
            function='Athlete' if i%2==0 else 'NSA Coach',room_type='Double shared',
            arrival_date=date(2027,3,3),departure_date=date(2027,3,9),
            competitions=[competition]) for i in range(count)]
        db.session.add_all(rows);people.append(rows)
    db.session.flush()
    decisions=[]
    for owner,rows in ((a,people[0]),(b,people[2])):
        upload=session(owner)
        upload.status='IMPORTED'
        keys=[p.fis_code for p in rows[:20]]
        decision=ImportApproval(session_id=upload.id,version_id=upload.current_version_id,
            nation='JPN',approval_type='QUOTA_SINGLE_ROOMS_EXCEEDED',description='Test evidence',
            decision='APPROVED',username='test',approved_person_keys_json=json.dumps(keys),
            quota_details_json=json.dumps(dict(eventId=owner.id,rulesRevision=1,
                nationCode='JPN',discipline=competition.quota_discipline,gender='M',quotaMembershipVersion=2,
                singleRoomCandidates=[{'personKey':k,'competitionIds':[str(competition.id)]} for k in keys])))
        db.session.add(decision);db.session.flush();decisions.append(decision)
        for p in rows[:20]:
            p.single_room_status='APPROVED_EXTRA';p.single_room_decision_id=decision.id
    hotel=Hotel(name='Fixture');rt=RoomType(name='DZ',max_persons=2)
    db.session.add_all([hotel,rt]);db.session.flush()
    for i,p in enumerate(people[0][:4]):
        booking=RoomBooking(event_id=a.id,hotel_id=hotel.id,room_type_id=rt.id,
            room_number=str(i),check_in_date=date(2027,3,3),check_out_date=date(2027,3,9),counts_as_single=False)
        booking.occupants=[RoomBookingOccupant(athlete=p)];db.session.add(booking)
    db.session.commit()
    return a,b,people,decisions


@contextmanager
def measured():
    count=[]
    def record(*args):count.append(args[2])
    sql_event.listen(db.engine,'before_cursor_execute',record)
    start=perf_counter()
    try:yield count
    finally:
        sql_event.remove(db.engine,'before_cursor_execute',record)
        print(f'queries={len(count)} elapsed_ms={(perf_counter()-start)*1000:.2f}')


@pytest.mark.parametrize('path,budget',[
    ('/api/athletes',30),('/api/room-bookings/grouped',30),
    ('/api/assignments/planning-view?includeValidations=false',35),
    ('/api/fis/official-quotas',35),('/api/fis/official-quotas?includePeople=true',35)])
def test_300_people_20_selected_exact_json_and_query_budget(population,monkeypatch,path,budget):
    client=app.test_client()
    import approval_projection
    with monkeypatch.context() as reference:
        reference.setattr(approval_projection,'projected_approval_groups',applicable_approval_groups)
        baseline=client.get(path)
    db.session.remove()
    with measured() as count:
        optimized=client.get(path)
    assert baseline.status_code==optimized.status_code==200
    assert baseline.json==optimized.json
    assert len(count)<=budget
    assert not any(sql.lstrip().upper().startswith(('INSERT ', 'UPDATE ', 'DELETE ')) for sql in count)


@pytest.mark.parametrize('suffix', ['', '?includeUnallocated=true&includePeople=true'])
def test_official_quota_response_resolves_contexts_once_per_person(population, monkeypatch, suffix):
    import app as routes

    _, _, (jpn, fin, _), _ = population
    expected_ids = {person.id for person in jpn + fin}
    calls = []
    quota_keys = routes.quota_keys

    def record(person, *, allowance_contexts):
        calls.append(person['personId'])
        return quota_keys(person, allowance_contexts=allowance_contexts)

    monkeypatch.setattr(routes, 'quota_keys', record)
    response = app.test_client().get('/api/fis/official-quotas' + suffix)

    assert response.status_code == 200
    assert len(calls) == len(expected_ids)
    assert set(calls) == expected_ids


def test_booking_overview_preserves_fields_needed_by_the_frontend(population):
    client = app.test_client()
    full = client.get('/api/room-bookings/grouped')
    overview = client.get('/api/room-bookings/grouped?view=overview')
    assert full.status_code == overview.status_code == 200
    assert len(overview.data) < len(full.data)
    for expected, compact in zip(full.json, overview.json, strict=True):
        assert {k: v for k, v in compact.items() if k != 'occupants'} == {
            k: v for k, v in expected.items() if k != 'occupants'}
        for full_occupant, occupant in zip(expected['occupants'], compact['occupants'], strict=True):
            athlete = occupant['athlete']
            reference = full_occupant['athlete']
            assert 'phone' not in athlete
            assert athlete['competitions'] == [{'quotaDiscipline': c['quotaDiscipline']}
                                               for c in reference['competitions']]
            assert {k: v for k, v in athlete.items() if k != 'competitions'} == {
                k: reference[k] for k in athlete if k != 'competitions'}
            assert athlete['approvedQuotaContexts']



def test_multiple_events_nations_and_changed_evidence_match_canonical(population):
    a,b,people,decisions=population
    for case in ('valid','stale_revision','changed_membership','foreign_event','foreign_nation'):
        if case=='stale_revision':
            db.session.execute(db.update(Event).where(Event.id==a.id).values(quota_rules_revision=2));db.session.commit()
        elif case=='changed_membership':
            db.session.execute(db.update(Event).where(Event.id==a.id).values(quota_rules_revision=1))
            people[0][0].competitions=[];db.session.commit()
        context=ApprovalReadProjection()
        for decision,rows in ((decisions[0],people[0][:20]),(decisions[1],people[2][:20])):
            if case=='foreign_event':rows=people[2][:20] if decision==decisions[0] else people[0][:20]
            if case=='foreign_nation':rows=people[1][:20]
            for person in rows:
                assert context.groups(decision,person)==applicable_approval_groups(decision,person)
    # Invalidating one member rejects the entire selected cohort, not only that person.
    assert not ApprovalReadProjection().groups(decisions[0],people[0][1])


def test_explicit_import_roster_caches_only_its_own_cohort(population):
    _, _, people, decisions = population
    roster = people[0]
    decision = decisions[0]
    projection = ApprovalReadProjection()
    for person in roster[:20]:
        assert applicable_approval_groups(decision, person, person.fis_code, roster, _projection=projection) == (
            applicable_approval_groups(decision, person, person.fis_code, roster))
    assert len(projection.cohorts) == 1

    # A missing approved member invalidates the whole group in the new roster.
    incomplete = roster[1:]
    person = incomplete[0]
    assert not applicable_approval_groups(decision, person, person.fis_code, incomplete, _projection=projection)
    assert applicable_approval_groups(decision, person, person.fis_code, roster, _projection=projection)
    assert len(projection.cohorts) == 2


def test_unapproved_decisions_keep_the_canonical_short_circuit():
    from types import SimpleNamespace
    decision=SimpleNamespace(decision='PENDING',quota_details_json='not JSON')
    person=SimpleNamespace()
    assert applicable_approval_groups(decision,person)==set()
    assert ApprovalReadProjection().groups(decision,person)==set()


def test_person_projection_batches_distinct_historical_versions_and_keeps_decisions_immutable(population):
    from models import ImportSessionVersion
    a,_,people,decisions=population
    upload=decisions[0].session
    original=json.loads(decisions[0].quota_details_json)
    for index,p in enumerate(people[0][:20],start=2):
        version=ImportSessionVersion(session=upload,version=index,preview_json=json.dumps({'eventId':a.id}),uploaded_by='test')
        db.session.add(version);db.session.flush()
        details={**original,'singleRoomCandidates':[{'personKey':p.fis_code,'competitionIds':[str(p.competitions[0].id)]}]}
        decision=ImportApproval(session_id=upload.id,version_id=version.id,nation='JPN',
            approval_type='QUOTA_SINGLE_ROOMS_EXCEEDED',description='Historical reference',decision='APPROVED',username='test',
            approved_person_keys_json=json.dumps([p.fis_code]),quota_details_json=json.dumps(details))
        db.session.add(decision);db.session.flush();p.single_room_decision=decision
    booking=RoomBooking.query.filter_by(event_id=a.id).first();booking.counts_as_single=True
    db.session.commit()
    before={d.id:(d.quota_details_json,d.approved_person_keys_json) for d in ImportApproval.query.all()}
    db.session.remove()
    with measured() as queries:
        response=app.test_client().get('/api/fis/official-quotas?includePeople=true')
    assert response.status_code==200,response.json
    assert len(queries)<=38
    assert not any(sql.lstrip().upper().startswith(('INSERT ','UPDATE ','DELETE ')) for sql in queries)
    records=response.json['personStatuses']
    active=next(p for p in records if p['singleRoom']['hasSingleUse'])
    assert active['singleRoom']['status']=='APPROVED_EXTRA'
    assert active['singleRoom']['applicableApprovalId']==active['singleRoom']['storedApprovalId']
    inactive=[p for p in records if p['singleRoom']['approvalApplicable'] and not p['singleRoom']['hasSingleUse']]
    assert inactive and all(p['singleRoom']['status']=='NO_SINGLE_USE' for p in inactive)
    booked_person=db.session.get(Athlete,int(active['personId']))
    booked_person.competitions=[];db.session.commit()
    after=app.test_client().get('/api/fis/official-quotas?includePeople=true').json
    lost=next(p for p in after['personStatuses'] if p['personId']==active['personId'])
    assert lost['singleRoom']['status']=='PENDING' and lost['singleRoom']['context'] is None
    assert lost['singleRoom']['storedApprovalId']==active['singleRoom']['storedApprovalId']
    assert lost['singleRoom']['applicableApprovalId'] is None
    assert before=={d.id:(d.quota_details_json,d.approved_person_keys_json) for d in ImportApproval.query.all()}


def test_accommodation_overview_reads_latest_matching_review_and_only_referenced_sources(events, monkeypatch):
    from types import SimpleNamespace
    from models import ImportSessionEvent, ImportSessionVersion
    from routes import athletes as routes

    owner, _ = events
    monkeypatch.setitem(app.config, 'OPERATIONAL_EVENT_ID', owner.id)
    import_session = session(owner)
    newest, fallback = [Athlete(event_id=owner.id, firstname=key, lastname='Test', nation_code='JPN', fis_code=key, room_type='Double shared',
                                accommodation_requirement='REQUIRED', accommodation_requirement_source='MANUAL')
                        for key in ('9000001', '9000002')]
    db.session.add_all([newest, fallback])

    def version(number, preview, *, imported=False):
        record = ImportSessionVersion(session_id=import_session.id, version=number,
                                      preview_json=json.dumps(preview), uploaded_by='test')
        db.session.add(record)
        db.session.flush()
        if imported:
            db.session.add(ImportSessionEvent(session_id=import_session.id, version_id=record.id,
                                              event_type='IMPORTED', title='Imported', username='test'))
        return record

    ancient = version(2, {'people': [{'matchKey': newest.fis_code, 'roomType': 'Single'}]}, imported=True)
    version(3, {'people': [{'matchKey': fallback.fis_code, 'roomType': 'No room'}]}, imported=True)
    source = version(4, {'people': [{'sourceRowNumber': 7, 'roomType': 'Double shared'}]})
    unrelated = version(5, {'people': [{'sourceRowNumber': 7, 'roomType': 'No room'}]})
    version(6, {'submissionSources': {'Snowboard': source.id, 'Freestyle': unrelated.id},
                'people': [{'matchKey': newest.fis_code, 'sourceRows': [{'versionId': source.id, 'row': 7}]}]},
            imported=True)
    db.session.commit()

    db.session.refresh(newest)
    db.session.refresh(fallback)

    decoded = []
    def track(raw):
        decoded.append(raw)
        return json.loads(raw)

    monkeypatch.setattr(routes, 'json', SimpleNamespace(loads=track))
    with measured() as queries:
        decisions = routes.fis_accommodation_decisions([newest, fallback])
    assert decisions[newest.id]['accommodationDecisionLabel'] == 'FIS-Meldung bestätigt'
    assert decisions[fallback.id]['fisAccommodationDeviationReasons'] == ['Unterkunftsbedarf']
    assert ancient.preview_json not in decoded
    assert unrelated.preview_json not in decoded
    assert len(queries) == 2
