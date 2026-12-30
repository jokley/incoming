"""NO_ROOM is person metadata and suppresses demand, never participation."""
from copy import deepcopy
from datetime import date
import json
from types import SimpleNamespace
import pandas as pd
import pytest
from test_real_workbook_import import database, preview
from test_accommodation_segments import state, add, snapshot
from models import db, Athlete, Hotel, RoomBooking, RoomBookingOccupant, AuditEvent, ImportSession, ImportSessionVersion
from accommodation_requirements import requirement_projection, resolve_requirement, source_requirement, set_requirement, RequirementConflict, legacy_candidates
from accommodation_coverage import person_accommodation_coverage
import excel_import as imports


def test_model_defaults_and_clean_coverage(database):
    p=Athlete(firstname='One',lastname='Person',nation_code='AUS',room_type='No room');db.session.add(p);db.session.commit()
    assert requirement_projection(p)=={'accommodationRequirement':'REQUIRED','accommodationRequirementSource':'DEFAULT'}
    assert 'accommodation_requirement' not in RoomBooking.__table__.columns
    coverage=person_accommodation_coverage(None,None,[],'NO_ROOM')
    assert coverage['coverageStatus']=='NO_ROOM'
    assert all(coverage[k]==[] for k in ['segments','coveredIntervals','openIntervals','conflicts'])


@pytest.mark.parametrize('label,expected',[('No room','NO_ROOM'),(' no ROOM ','NO_ROOM'),('Single','REQUIRED'),('Double','REQUIRED'),('Double shared','REQUIRED'),('Double single','REQUIRED'),('Appartment','REQUIRED'),('no data available',None),('',None),('unknown',None),(None,None)])
def test_source_mapping_is_explicit(label,expected):
    assert source_requirement([label])==(expected,False)


def test_real_no_room_import_keeps_people_quota_and_removes_queue_demand(database,monkeypatch):
    import app as routes
    _,event=database
    result=preview('AUS',event,monkeypatch)
    assert not result['errors'],result['errors']
    assert len(result['people'])==58
    assert sum(p['accommodationRequirement']=='NO_ROOM' for p in result['people'])==24
    assert sum(p['function']=='Athlete' for p in result['people'])==19
    imports.confirm_fis_import(result['previewToken'])
    assert Athlete.query.count()==58
    units,_=routes._build_room_booking_units()
    assert len({p['athleteId'] for u in units for p in u['occupants']})==34
    rows=routes._build_official_quota_usage_rows('AUS')
    assert {(r['discipline'],r['gender'],r['athletesEntered']) for r in rows} >= {('Snowboard Alpine','M',1),('Snowboard Cross','M',4)}
    for row in rows:
        assert row['peopleTotal']==sum(g['count'] for g in row['functionGroups'])
        assert row['accommodationPeopleRequired']+row['noRoomPeople']==row['peopleTotal']
        assert row['noRoomPeople']>0


def test_reimport_transitions_and_manual_precedence(database,monkeypatch):
    _,event=database
    fixture=json.load(open('tests/fixtures/real_entries/AUS.json'))
    monkeypatch.setattr(imports,'load_first_sheet',lambda path:pd.DataFrame(fixture[path]))
    result=imports.create_fis_import_preview('entries','rooms',event);imports.confirm_fis_import(result['previewToken'])
    row=next(r for r in fixture['entries'] if r['Room_type']=='No room')
    p=Athlete.query.filter_by(competitor_id=str(row['Competitorid/Staff ID'])).one()
    assert p.accommodation_requirement=='NO_ROOM'
    row['Room_type']='Double shared'
    result=imports.create_fis_import_preview('entries','rooms',event);imports.confirm_fis_import(result['previewToken'])
    assert p.accommodation_requirement=='REQUIRED'
    set_requirement(p,'NO_ROOM','MANUAL');db.session.commit()
    result=imports.create_fis_import_preview('entries','rooms',event);imports.confirm_fis_import(result['previewToken'])
    assert (p.accommodation_requirement,p.accommodation_requirement_source)==('NO_ROOM','MANUAL')
    set_requirement(p,'REQUIRED','MANUAL');db.session.commit();row['Room_type']='No room'
    result=imports.create_fis_import_preview('entries','rooms',event);imports.confirm_fis_import(result['previewToken'])
    assert (p.accommodation_requirement,p.accommodation_requirement_source)==('REQUIRED','MANUAL')
    set_requirement(p,'REQUIRED','IMPORT');db.session.commit()
    result=imports.create_fis_import_preview('entries','rooms',event);imports.confirm_fis_import(result['previewToken'])
    assert p.accommodation_requirement=='NO_ROOM'


def test_missing_data_preserves_explicit_requirement_and_manual_release(database):
    p=Athlete(firstname='One',lastname='Person',nation_code='AUS',accommodation_requirement='NO_ROOM',accommodation_requirement_source='IMPORT');db.session.add(p);db.session.commit()
    value,proposed,review=resolve_requirement(p,['no data available'])
    assert value['accommodationRequirement']=='NO_ROOM' and proposed is None and review
    set_requirement(p,'REQUIRED','MANUAL');db.session.commit()
    value,_,_=resolve_requirement(p,['No room'],{'base':requirement_projection(p),'requirement':None})
    assert value=={'accommodationRequirement':'NO_ROOM','accommodationRequirementSource':'IMPORT'}


@pytest.mark.parametrize('external',[False,True])
def test_booking_conflict_blocks_switch_without_modifying_any_booking(state,external):
    client,people,_,_=state;add(state,14,27)
    if external:
        booking=RoomBooking.query.one();booking.hotel.accommodation_type='EXTERNAL';db.session.commit()
    before=snapshot()
    with pytest.raises(RequirementConflict,match='Bitte diese zuerst ausdrücklich entfernen'):
        set_requirement(people[0],'NO_ROOM','MANUAL')
    assert snapshot()==before and people[0].accommodation_requirement=='REQUIRED'
    people[0].accommodation_requirement='NO_ROOM';db.session.commit()
    from routes.accommodation_segments import coverage_for
    coverage=coverage_for(people[0]);assert coverage['coverageStatus']=='CONFLICT'
    assert coverage['segments'] and coverage['openIntervals']==[]
    assert any(c['code']=='NO_ROOM_HAS_BOOKINGS' for c in coverage['conflicts'])


def test_all_assignment_boundaries_reject_no_room_and_pair_rolls_back(state):
    import app as routes
    client,people,hotel,rt=state
    people[1].accommodation_requirement='NO_ROOM';db.session.commit()
    payload={'athleteIds':[str(p.id) for p in people[:2]],'hotelId':str(hotel.id),'roomTypeId':str(rt.id),'checkInDate':'2027-03-14','checkOutDate':'2027-03-27'}
    blocked=client.post('/api/assignments/segments',json=payload)
    assert blocked.status_code==400 and RoomBooking.query.count()==0
    blocked=client.post(f'/api/assignments/persons/{people[1].id}/segments',json=payload)
    assert blocked.status_code==400 and blocked.json['reasonCode']=='NO_ROOM_ASSIGNMENT_FORBIDDEN'
    _,_,error=routes._validate_booking_payload(payload)
    assert error and error[1]==400
    ext=Hotel(name='External',accommodation_type='EXTERNAL');db.session.add(ext);db.session.commit()
    from external_accommodation import external_plan
    from accommodation_split import SplitError
    with pytest.raises(SplitError,match='Unterkunftsbedarf'):
        external_plan({**payload,'hotelId':str(ext.id),'openInterval':{'checkInDate':payload['checkInDate'],'checkOutDate':payload['checkOutDate']}})
    result=add(state,14,27)
    assert result['accommodationCoverage']['coverageStatus']=='FULLY_ASSIGNED'
    assert len(RoomBooking.query.one().occupants)==1


def test_pair_projection_omits_no_room_but_preserves_other_person(state):
    import app as routes
    _,people,_,_=state
    people[0].shared_with_name=f'{people[1].firstname} {people[1].lastname}'
    people[1].accommodation_requirement='NO_ROOM';db.session.commit()
    units,_=routes._build_room_booking_units()
    assert all(str(people[1].id) not in [p['athleteId'] for p in u['occupants']] for u in units)
    assert any([p['athleteId'] for p in u['occupants']]==[str(people[0].id)] for u in units)


def test_manual_api_audit_and_lock(state,monkeypatch):
    import app as routes
    from flask import g
    app=state[0].application;p=state[1][0]
    app.config.update(AUTH_DEV_USER='tester',AUTH_DEV_GROUPS='incoming-admin',AUTH_PROXY_SECRET='')
    app.before_request(routes.authenticate_api_request);app.after_request(routes.audit_successful_mutation)
    app.register_error_handler(RequirementConflict,routes.requirement_conflict_response)
    app.add_url_rule('/api/athletes/<int:athlete_id>',endpoint='update_athlete',view_func=routes.update_athlete,methods=['PATCH'])
    locks=[];monkeypatch.setattr(routes,'lock_accommodation_writes',lambda:locks.append(True))
    p.single_room_status='APPROVED_EXTRA';p.accommodation_rate_category='SPECIAL';p.accommodation_rate_source='MANUAL';db.session.commit()
    result=state[0].patch(f'/api/athletes/{p.id}',json={'accommodationRequirement':'NO_ROOM'})
    assert result.status_code==200,result.json
    assert locks and result.json['single_room_status']=='APPROVED_EXTRA' and result.json['accommodationRateCategory']=='SPECIAL'
    audit=AuditEvent.query.order_by(AuditEvent.id.desc()).first()
    assert json.loads(audit.changes_json)['accommodation_requirement']=={'old':'REQUIRED','new':'NO_ROOM'}
    assert json.loads(audit.changes_json)['accommodation_requirement_source']=={'old':'DEFAULT','new':'MANUAL'}
    released=state[0].patch(f'/api/athletes/{p.id}',json={'accommodationRequirement':None})
    assert released.status_code==200 and released.json['accommodationRequirement']=='REQUIRED'


def test_import_booking_conflict_and_stale_override(database,monkeypatch):
    from accommodation_requirements import apply_preview_requirements
    from models import RoomType
    _,event=database
    result=preview('AUS',event,monkeypatch);imports.confirm_fis_import(result['previewToken'])
    p=Athlete.query.filter_by(accommodation_requirement='NO_ROOM').first()
    set_requirement(p,'REQUIRED','MANUAL');db.session.commit()
    person={'matchKey':p.competitor_id,'competitorId':p.competitor_id,'firstname':p.firstname,'lastname':p.lastname,'nationCode':p.nation_code,'roomType':'No room'}
    base=requirement_projection(p)
    set_requirement(p,'NO_ROOM','MANUAL');db.session.commit()
    with pytest.raises(imports.ImportValidationError,match='zwischenzeitlich'):
        apply_preview_requirements([person],[],{p.competitor_id:{'base':base,'requirement':'REQUIRED'}})
    set_requirement(p,'REQUIRED','IMPORT');h=Hotel(name='Hotel');rt=RoomType(name='Double',max_persons=2);db.session.add_all([h,rt]);db.session.flush()
    b=RoomBooking(hotel=h,room_type=rt,check_in_date=p.arrival_date,check_out_date=p.departure_date,room_number='Zimmer 01',counts_as_single=True);db.session.add(b);db.session.flush();db.session.add(RoomBookingOccupant(athlete=p,room_booking=b));db.session.commit()
    again=preview('AUS',event,monkeypatch)
    assert any(e['code']=='ACCOMMODATION_REQUIREMENT_BOOKINGS' for e in again['errors'])
    with pytest.raises(ValueError,match='blocking'):
        imports.confirm_fis_import(again['previewToken'])
    assert p.accommodation_requirement=='REQUIRED' and RoomBooking.query.count()==1


def test_legacy_reconciliation_is_reviewable_and_explicit(state):
    from pathlib import Path
    import sys
    sys.path.insert(0,str(Path(__file__).parents[2]))
    from scripts.reconcile_accommodation_requirements import reconcile
    _,people,_,_=state
    people[0].room_type='No room';people[1].room_type='no data available';db.session.commit()
    candidates=reconcile();assert [p['personId'] for p in candidates]==[people[0].id]
    assert people[0].accommodation_requirement=='REQUIRED'
    reconcile([people[0].id]);assert requirement_projection(people[0])=={'accommodationRequirement':'NO_ROOM','accommodationRequirementSource':'IMPORT'}
    assert AuditEvent.query.count()==1


def test_no_room_preserves_historical_single_approval_and_special_on_reimport(database,monkeypatch):
    _,event=database
    result=preview('AUS',event,monkeypatch);imports.confirm_fis_import(result['previewToken'])
    person=Athlete.query.filter_by(accommodation_requirement='NO_ROOM').first()
    person.single_room_status='APPROVED_EXTRA';person.single_room_entitlement='APPROVED_EXTRA'
    person.accommodation_rate_category='SPECIAL';person.accommodation_rate_source='MANUAL';db.session.commit()
    again=preview('AUS',event,monkeypatch)
    row=next(p for p in again['people'] if p['existingAthleteId']==person.id)
    assert row['singleRoomAllocation'] is None and row['singleRoomEntitlement'] is None
    imports.confirm_fis_import(again['previewToken'])
    assert person.single_room_status=='APPROVED_EXTRA' and person.single_room_entitlement=='APPROVED_EXTRA'
    assert person.accommodation_rate_category=='SPECIAL'


def _register_reviewed_import_routes(app, routes):
    app.add_url_rule('/api/import/sessions/<int:session_id>/approve',
                     view_func=routes.approve_import_session, methods=['POST'])
    app.add_url_rule('/api/import/fis/confirm',
                     view_func=routes.confirm_previewed_fis_import, methods=['POST'])


def _confirm_reviewed_import(client, session_id, preview):
    # Confirmation must use the persisted revision, even without the upload cache.
    imports.PREVIEW_STORE.clear()
    plan = preview['changePlan']
    approved = client.post(f'/api/import/sessions/{session_id}/approve', json={
        'planDigest': plan['digest'], 'snapshotScope': plan['snapshotScope'], 'acceptOpenDecisions': True,
    })
    assert approved.status_code == 200, approved.json
    response = client.post('/api/import/fis/confirm', json={'previewToken': preview['previewToken']})
    assert response.status_code == 200, response.json


def _confirm_reimport(client, session, preview):
    from imports.workflow import refresh_plan

    version = ImportSessionVersion(session=session, version=session.current_version.version + 1,
                                   preview_json=json.dumps(preview), preview_token=preview['previewToken'],
                                   uploaded_by='reviewer')
    db.session.add(version)
    session.current_version = version
    session.status = 'DRAFT'
    db.session.flush()
    db.session.expire(session, ['versions'])
    reviewed = refresh_plan(session)
    db.session.commit()
    _confirm_reviewed_import(client, session.id, reviewed)


def test_review_staging_confirmation_release_and_stale_protection(database,monkeypatch):
    import app as routes
    from models import ImportSessionEvent
    app,event=database
    monkeypatch.setattr(routes,'current_user',lambda:SimpleNamespace(username='reviewer'))
    app.add_url_rule('/requirements/<int:session_id>/<path:person_key>',view_func=routes.stage_accommodation_requirement,methods=['PATCH'])
    app.register_error_handler(RequirementConflict,routes.requirement_conflict_response)
    _register_reviewed_import_routes(app, routes)
    result=preview('AUS',event,monkeypatch)
    session=ImportSession(nation='AUS',status='DRAFT');db.session.add(session);db.session.flush()
    version=ImportSessionVersion(session_id=session.id,version=1,preview_json=json.dumps(result),preview_token=result['previewToken'],uploaded_by='test');db.session.add(version);db.session.flush();session.current_version=version;db.session.commit()
    target=next(p for p in result['people'] if p['accommodationRequirement']=='NO_ROOM');key=target['matchKey']
    client=app.test_client();path=f'/requirements/{session.id}/{key}'
    staged=client.patch(path,json={'accommodationRequirement':'REQUIRED'})
    assert staged.status_code==200,staged.json
    assert Athlete.query.count()==0
    row=next(p for p in staged.json['preview']['people'] if p['matchKey']==key)
    assert (row['accommodationRequirement'],row['accommodationRequirementSource'])==('REQUIRED','MANUAL')
    audit_event=ImportSessionEvent.query.filter_by(event_type='ACCOMMODATION_REQUIREMENT_MANUAL').one()
    assert json.loads(audit_event.description)['new']['accommodationRequirementSource']=='MANUAL'
    _confirm_reviewed_import(client, session.id, staged.json['preview'])
    person=Athlete.query.filter_by(competitor_id=target['competitorId']).one()
    assert requirement_projection(person)=={'accommodationRequirement':'REQUIRED','accommodationRequirementSource':'MANUAL'}
    assert person.accommodation_requirement_import_value == 'NO_ROOM'
    _confirm_reimport(client, session, preview('AUS', event, monkeypatch))
    assert requirement_projection(person)=={'accommodationRequirement':'REQUIRED','accommodationRequirementSource':'MANUAL'}
    new=preview('AUS',event,monkeypatch)
    raw=imports.PREVIEW_STORE[new['previewToken']]
    raw['accommodationRequirementOverrides']={key:{'base':requirement_projection(person),'requirement':None}}
    imports.recalculate_fis_import_preview(raw)
    assert next(p for p in raw['people'] if p['matchKey']==key)['accommodationRequirement']=='NO_ROOM'
    set_requirement(person,'NO_ROOM','MANUAL');db.session.commit()
    before=Athlete.query.count()
    with pytest.raises(imports.ImportValidationError,match='zwischenzeitlich'):
        imports.confirm_fis_import(new['previewToken'])
    db.session.rollback();assert Athlete.query.count()==before


def test_migration_preserves_all_existing_requests_as_required_default():
    import importlib.util
    from pathlib import Path
    from sqlalchemy import create_engine,text
    from sqlalchemy.exc import IntegrityError
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    spec=importlib.util.spec_from_file_location('requirement_migration',Path(__file__).parents[1]/'migrations/versions/20261016_02_accommodation_requirements.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    with create_engine('sqlite://').begin() as connection:
        connection.execute(text('CREATE TABLE athlete(id INTEGER PRIMARY KEY, room_type VARCHAR(50))'))
        connection.execute(text("INSERT INTO athlete VALUES (1,'No room'),(2,'no data available')"))
        with Operations.context(MigrationContext.configure(connection)):
            module.upgrade()
            assert connection.execute(text('SELECT accommodation_requirement,accommodation_requirement_source FROM athlete')).all()==[('REQUIRED','DEFAULT'),('REQUIRED','DEFAULT')]
            with pytest.raises(IntegrityError):connection.execute(text("UPDATE athlete SET accommodation_requirement='EXTERNAL'"))
            module.downgrade()
            assert connection.execute(text('SELECT room_type FROM athlete ORDER BY id')).scalars().all()==['No room','no data available']


def test_manual_release_uses_last_explicit_room_list_source_even_if_entries_were_blank(database):
    p=Athlete(firstname='One',lastname='Person',nation_code='AUS',accommodation_requirement='REQUIRED',accommodation_requirement_source='MANUAL',accommodation_requirement_import_value='NO_ROOM',room_type=None)
    db.session.add(p);db.session.commit()
    effective,_,_=resolve_requirement(p,[None],{'base':requirement_projection(p),'requirement':None})
    assert effective=={'accommodationRequirement':'NO_ROOM','accommodationRequirementSource':'IMPORT'}


def test_staged_no_room_single_request_produces_no_ez_or_room_demand(database,monkeypatch):
    _,event=database
    result=preview('AUS_FREESTYLE',event,monkeypatch)
    raw=imports.PREVIEW_STORE[result['previewToken']]
    target=next(p for p in raw['people'] if p['singleRoomAllocation'])
    raw['accommodationRequirementOverrides']={target['matchKey']:{'base':{'accommodationRequirement':'REQUIRED','accommodationRequirementSource':'DEFAULT'},'requirement':'NO_ROOM'}}
    imports.recalculate_fis_import_preview(raw)
    assert target['singleRoomAllocation'] is None and target['singleRoomEntitlement'] is None
    assert not any(target['matchKey']==c['personKey'] for w in raw['warnings'] for c in w.get('details',{}).get('singleRoomCandidates',[]))
    imports.confirm_fis_import(result['previewToken'])
    person=Athlete.query.filter_by(competitor_id=target['competitorId']).one()
    assert person.accommodation_requirement=='NO_ROOM' and person.single_room_status=='NONE'


def test_no_room_cannot_receive_new_active_single_room_approval(database):
    p=Athlete(firstname='One',lastname='Person',nation_code='AUS',fis_code='123',function='Athlete',accommodation_requirement='NO_ROOM',single_room_status='APPROVED_EXTRA')
    db.session.add(p);db.session.commit()
    with pytest.raises(imports.ImportValidationError,match='Genehmigung nicht gefunden'):
        imports.apply_active_single_room_decision({'singleRoomCandidates':[{'personKey':'123'}]},['123'],None)
    assert p.single_room_status=='APPROVED_EXTRA'  # old history is retained, no new decision applied


def test_zero_required_metrics_retain_roster_and_partial_stays_remain_open():
    from accommodation_requirements import accommodation_metrics
    people=[{'personId':1,'accommodationRequirement':'NO_ROOM'},{'personId':2,'accommodationRequirement':'NO_ROOM'}]
    metrics=accommodation_metrics(people,{})
    assert metrics=={'accommodationPeopleRequired':0,'accommodationPeopleFullyAssigned':0,'accommodationPeoplePartiallyAssigned':0,'accommodationPeopleOpen':0,'noRoomPeople':2}
    people.append({'personId':3,'accommodationRequirement':'REQUIRED'})
    metrics=accommodation_metrics(people,{'3':{'coverageStatus':'PARTIALLY_ASSIGNED'}})
    assert metrics['accommodationPeopleOpen']==1 and metrics['accommodationPeopleFullyAssigned']==0 and metrics['accommodationPeoplePartiallyAssigned']==1


@pytest.mark.parametrize(('entry_end', 'room_start', 'room_end', 'resolved'), [
    ('11.03.2027', '02.03.2027', '11.03.2027', True),
    ('06.03.2027', '06.03.2027', '11.03.2027', True),
    ('06.03.2027', '05.03.2027', '11.03.2027', False),
    ('06.03.2027', '09.03.2027', '11.03.2027', False),
])
def test_room_evidence_only_resolves_identical_or_adjacent_entry_stays(
        database, monkeypatch, entry_end, room_start, room_end, resolved):
    _, event = database
    entry = {'Firstname':'Test', 'Lastname':'Person', 'Nationcode':'AUS', 'Function':'Athlete',
        'Gender':'M', 'Fiscode':'9300953', 'Competitorid/Staff ID':'123',
        'WSC_PGS_M_6170':'YES', 'Room_type':'No room', 'Arrival_date':'02.03.2027',
        'Departure_date':entry_end}
    room = {**entry, 'Room_type':'Double', 'Arrival_date':room_start, 'Departure_date':room_end}
    monkeypatch.setattr(imports, 'load_first_sheet', lambda path: pd.DataFrame([entry if path=='entries' else room]))
    result = imports.create_fis_import_preview('entries', 'rooms', event)
    assert len(result['people']) == 1
    person = result['people'][0]
    assert person['departureDate'] == ('2027-03-11' if resolved else '2027-03-06')
    if resolved:
        assert person['accommodationRequirement'] == 'REQUIRED'
        assert person['entryAccommodationSource']['roomType'] == 'No room'
        assert result['rooms'][0]['checkInDate'] == '2027-03-02'
        assert not any(e['code']=='ACCOMMODATION_REQUIREMENT_SOURCE_CONFLICT' for e in result['errors'])
    else:
        assert any(e['code']=='ACCOMMODATION_REQUIREMENT_SOURCE_CONFLICT' for e in result['errors'])


@pytest.mark.parametrize('first_room_type', ['Double', 'No room'])
@pytest.mark.parametrize(('second_start','intervals'), [
    ('06.03.2027', [('2027-03-02', '2027-03-11')]),
    ('09.03.2027', [('2027-03-02', '2027-03-06'), ('2027-03-09', '2027-03-11')]),
])
def test_room_list_combines_only_contiguous_compatible_rows(second_start, intervals, first_room_type):
    person = {'matchKey':'123', 'fisCode':'123', 'firstname':'Test', 'lastname':'Person', 'nationCode':'AUS'}
    room = {'Firstname':'Test', 'Lastname':'Person', 'Nationcode':'AUS', 'Room_type':'Double'}
    rows = [{**room, 'Room_type':first_room_type, 'Arrival_date':'02.03.2027', 'Departure_date':'06.03.2027'},
            {**room, 'Arrival_date':second_start, 'Departure_date':'11.03.2027'}]
    result = imports.parse_room_list(pd.DataFrame(rows), [person])
    assert not result['errors']
    projected = [imports._serialize_room_preview(row) for row in result['rooms']]
    assert [(room['checkInDate'], room['checkOutDate']) for room in projected] == intervals
    if len(intervals) == 1:
        assert projected[0]['roomType'] == 'Double'
        assert [row['roomType'] for row in projected[0]['sourceRows']] == [first_room_type, 'Double']
        assert [row['row'] for row in projected[0]['sourceRows']] == [2, 3]


def test_matching_name_does_not_override_conflicting_room_list_identifier():
    person = {'matchKey':'123', 'fisCode':'123', 'firstname':'Test', 'lastname':'Person', 'nationCode':'AUS'}
    row = {'Firstname':'Test', 'Lastname':'Person', 'Nationcode':'AUS', 'Room_type':'Double',
           'Arrival_date':'02.03.2027', 'Departure_date':'11.03.2027', 'Fiscode':'456'}
    result = imports.parse_room_list(pd.DataFrame([row]), [person])
    assert not result['rooms']
    assert [error['code'] for error in result['errors']] == ['ROOM_IDENTITY_CONFLICT']


def test_room_list_keeps_incompatible_overlapping_requests_visible():
    person = {'matchKey':'123', 'fisCode':'123', 'firstname':'Test', 'lastname':'Person', 'nationCode':'AUS'}
    dates = {'Firstname':'Test', 'Lastname':'Person', 'Nationcode':'AUS',
             'Arrival_date':'02.03.2027', 'Departure_date':'11.03.2027'}
    result = imports.parse_room_list(pd.DataFrame([
        {**dates, 'Room_type':'Double'}, {**dates, 'Room_type':'Single'}
    ]), [person])
    assert len(result['rooms']) == 2
    assert any(issue['code'] == 'ROOM_CONFLICTING_STAY' for issue in result['warnings'])


@pytest.fixture
def athlete_stay_client(state):
    import app as routes
    client, _, _, _ = state
    app = client.application
    app.config.update(AUTH_DEV_USER='tester', AUTH_DEV_GROUPS='incoming-admin', AUTH_PROXY_SECRET='')
    app.before_request(routes.authenticate_api_request)
    app.after_request(routes.audit_successful_mutation)
    app.register_error_handler(RequirementConflict, routes.requirement_conflict_response)
    app.add_url_rule('/api/athletes/<int:athlete_id>', endpoint='update_athlete',
                     view_func=routes.update_athlete, methods=['PATCH'])
    return client


@pytest.mark.parametrize(('fields', 'field'), [
    ({'arrivalDate': '2027-03-14T12:00:00'}, 'arrivalDate'),
    ({'arrivalDate': '2027-02-29'}, 'arrivalDate'),
    ({'arrivalDate': '2027-03-15', 'departureDate': '2027-03-15'}, 'departureDate'),
])
def test_athlete_stay_rejects_invalid_field(state, athlete_stay_client, fields, field):
    _, people, _, _ = state
    athlete = people[0]
    before = (athlete.arrival_date, athlete.departure_date)
    response = athlete_stay_client.patch(f'/api/athletes/{athlete.id}', json=fields)
    assert response.status_code == 400
    assert response.json['field'] == field
    db.session.refresh(athlete)
    assert (athlete.arrival_date, athlete.departure_date) == before


def test_athlete_stay_change_protects_existing_booking(state, athlete_stay_client):
    _, people, _, _ = state
    add(state, 14, 27)
    before = snapshot()
    athlete = people[0]
    response = athlete_stay_client.patch(f'/api/athletes/{athlete.id}', json={
        'arrivalDate': '2027-03-15', 'departureDate': '2027-03-27',
    })
    assert response.status_code == 409
    assert response.json['reasonCode'] == 'ACCOMMODATION_STAY_HAS_BOOKINGS'
    room_change = athlete_stay_client.patch(f'/api/athletes/{athlete.id}', json={'roomType': 'Double alone'})
    assert room_change.status_code == 409, room_change.json
    assert snapshot() == before


def test_athlete_stay_audits_previous_and_new_date_without_comment(state, athlete_stay_client):
    _, people, _, _ = state
    athlete = people[0]
    response = athlete_stay_client.patch(f'/api/athletes/{athlete.id}', json={'arrivalDate': '2027-03-15'})
    assert response.status_code == 200
    assert response.json['arrivalDate'] == '2027-03-15'
    audit = AuditEvent.query.order_by(AuditEvent.id.desc()).first()
    assert json.loads(audit.changes_json)['arrival_date'] == {'old': '2027-03-14', 'new': '2027-03-15'}


def test_import_operative_fields_are_used_and_preserved_on_reimport(database, monkeypatch):
    from imports.workflow import refresh_plan
    from models import ImportSessionEvent
    import app as routes

    app, event = database
    _register_reviewed_import_routes(app, routes)
    monkeypatch.setattr(routes, 'current_user', lambda: SimpleNamespace(username='reviewer'))
    app.add_url_rule('/requirements/<int:session_id>/<path:person_key>',
                     view_func=routes.stage_accommodation_requirement, methods=['PATCH'])
    app.add_url_rule('/api/athletes/<int:athlete_id>', view_func=routes.update_athlete, methods=['PATCH'])
    fixture = json.load(open('tests/fixtures/real_entries/AUS.json'))
    monkeypatch.setattr(imports, 'load_first_sheet', lambda name: pd.DataFrame(fixture[name]))
    original = imports.create_fis_import_preview('entries', 'rooms', event)
    room = next(r for r in original['rooms'] if r['roomType'] == 'Single' and not r['person2Key']
                and not r['sharedWithRawName'])
    key = room['person1Key']
    target = next(p for p in original['people'] if p['matchKey'] == key)
    session = ImportSession(nation='AUS', status='DRAFT', event_id=event.id)
    db.session.add(session)
    db.session.flush()
    version = ImportSessionVersion(session_id=session.id, version=1, preview_json=json.dumps(original),
                                   preview_token=original['previewToken'], uploaded_by='reviewer')
    db.session.add(version)
    db.session.flush()
    session.current_version = version
    reviewed = refresh_plan(session)
    db.session.commit()
    client = app.test_client()
    path = f'/requirements/{session.id}/{key}'
    protected = {'versionId': version.id, 'planDigest': reviewed['_workflow']['plan']['digest']}
    changes = {'arrivalDate': '2027-03-08', 'departureDate': '2027-03-20', 'roomType': 'Double alone'}
    before = (version.preview_json, ImportSessionEvent.query.count(), Athlete.query.count(), RoomBooking.query.count())
    invalid = {**protected, 'operativeAccommodation': {'arrivalDate': 'invalid', 'roomType': 'invalid'}}
    locks = []
    lock = routes.lock_accommodation_writes
    def track_lock():
        locks.append(True)
        return lock()
    monkeypatch.setattr(routes, 'lock_accommodation_writes', track_lock)
    versions = ImportSessionVersion.query.count()
    validation = client.patch(path, json={**invalid, 'validateOnly': True})
    assert not locks
    rejected = client.patch(path, json=invalid)
    locks.clear()
    assert validation.status_code == rejected.status_code == 409
    assert validation.json == rejected.json
    assert {'arrivalDate', 'roomType'} <= {issue['field'] for issue in validation.json['fieldErrors']}
    checked = client.patch(path, json={**protected, 'operativeAccommodation': changes, 'validateOnly': True})
    assert not locks and ImportSessionVersion.query.count() == versions
    assert checked.status_code == 200 and checked.json['canSave'], checked.json
    db.session.refresh(version)
    assert before == (version.preview_json, ImportSessionEvent.query.count(), Athlete.query.count(), RoomBooking.query.count())
    stored = client.patch(path, json={**protected, 'operativeAccommodation': changes})
    assert stored.status_code == 200, stored.json
    assert locks
    stored_preview = stored.json['preview']
    stored_person = next(p for p in stored_preview['people'] if p['matchKey'] == key)
    assert {field: stored_person[field] for field in changes} == changes
    assert stored_person['singleRoomAllocation'] is None
    assert next(r for r in stored_preview['rooms'] if r['person1Key'] == key)['roomType'] == 'Single'
    assert ImportSessionEvent.query.filter_by(event_type='OPERATIVE_ACCOMMODATION_MANUAL').count() == 1
    stale = client.patch(path, json={**protected, 'operativeAccommodation': {'arrivalDate': '2027-03-09'}})
    assert stale.status_code == 409

    _confirm_reviewed_import(client, session.id, stored_preview)
    athlete = Athlete.query.filter_by(competitor_id=target['competitorId']).one()
    assert athlete.arrival_date == date(2027, 3, 8)
    assert athlete.departure_date == date(2027, 3, 20)
    assert athlete.room_type == 'Double alone'
    same = imports.create_fis_import_preview('entries', 'rooms', event)
    same_raw = imports.PREVIEW_STORE[same['previewToken']]
    imports.recalculate_fis_import_preview(same_raw)
    same_person = next(p for p in same_raw['people'] if p['matchKey'] == key)
    assert {field for field in changes if not same_person['operativeAccommodationDeviations'][field]['reviewRequired']} == set(changes)
    assert same_person['roomType'] == 'Double alone'
    _confirm_reimport(client, session, same)
    assert (athlete.arrival_date, athlete.departure_date, athlete.room_type) == (
        date(2027, 3, 8), date(2027, 3, 20), 'Double alone')
    # A newly reported source date follows the source path through a fresh parse.
    row = next(r for r in fixture['entries'] if str(r['Competitorid/Staff ID']) == target['competitorId'])
    row.update(Arrival_date='2027-03-13', Departure_date='2027-03-21', Room_type='Apartment')
    changed = imports.create_fis_import_preview('entries', 'rooms', event)
    changed_raw = imports.PREVIEW_STORE[changed['previewToken']]
    imports.recalculate_fis_import_preview(changed_raw)
    changed_person = next(p for p in changed_raw['people'] if p['matchKey'] == key)
    assert changed_person['arrivalDate'] == date(2027, 3, 8)
    assert changed_person['departureDate'] == date(2027, 3, 20)
    assert changed_person['roomType'] == 'Double alone'
    assert all(changed_person['operativeAccommodationDeviations'][field]['reviewRequired'] for field in changes)
    assert RoomBooking.query.count() == 0

    direct = client.patch(f'/api/athletes/{athlete.id}', json={'arrivalDate': '2027-03-09', 'roomType': 'Apartment'})
    assert direct.status_code == 200, direct.json
    replay = imports.create_fis_import_preview('entries', 'rooms', event)
    replay_raw = imports.PREVIEW_STORE[replay['previewToken']]
    imports.recalculate_fis_import_preview(replay_raw)
    replay_person = next(p for p in replay_raw['people'] if p['matchKey'] == key)
    assert replay_person['arrivalDate'] == date(2027, 3, 9)
    assert replay_person['roomType'] == 'Apartment'
    assert replay_person['departureDate'] == date(2027, 3, 20)

    split = client.patch(f'/api/athletes/{athlete.id}', json={'expectedStaySegments': [], 'operativeStaySegments': [
        dict(checkInDate='2027-03-09', checkOutDate='2027-03-12', roomType='Double shared', sharedWithName='Partner Eins'),
        dict(checkInDate='2027-03-15', checkOutDate='2027-03-20', roomType='Double shared', sharedWithName='Partner Zwei'),
    ]})
    assert split.status_code == 200, split.json
    saved = split.json['operativeStaySegments']
    row['Departure_date'] = '22.03.2027'
    for room_source in fixture['rooms']:
        if room_source.get('Firstname') == row['Firstname'] and room_source.get('Lastname') == row['Lastname']:
            room_source['Room_type'] = 'Double alone'
            room_source['Single'] = None
    next_import = imports.create_fis_import_preview('entries', 'rooms', event)
    _confirm_reimport(client, session, next_import)
    assert athlete.operative_stay_segments == saved
    assert [row['sharedWithName'] for row in saved] == ['Partner Eins', 'Partner Zwei']
    assert athlete.departure_date == date(2027, 3, 20)
    assert row['Departure_date'] == '22.03.2027'
    assert RoomBooking.query.count() == 0


def test_athlete_room_type_uses_quota_and_does_not_auto_approve(state, athlete_stay_client):
    _, people, _, _ = state
    athlete = people[0]
    path = f'/api/athletes/{athlete.id}'
    response = athlete_stay_client.patch(path, json={'roomType': 'EZ'})
    assert response.status_code == 200, response.json
    assert response.json['roomType'] == 'Single'
    assert response.json['single_room_status'] == 'PENDING_APPROVAL'
    assert athlete.single_room_decision_id is None
    assert RoomBooking.query.count() == 0

    athlete.single_room_status = 'APPROVED_EXTRA'  # Existing decision status is protected.
    db.session.commit()
    blocked = athlete_stay_client.patch(path, json={'roomType': 'Double alone'})
    assert blocked.status_code == 409
    assert blocked.json['field'] == 'roomType'
    assert athlete.room_type == 'Single'
    assert athlete.single_room_status == 'APPROVED_EXTRA'


def test_athlete_double_room_wishes_require_explicit_partner_resolution(state, athlete_stay_client):
    _, people, _, _ = state
    athlete, partner = people[:2]
    partner.nation_code = athlete.nation_code
    partner_name = f'{partner.firstname} {partner.lastname}'
    db.session.commit()
    path = f'/api/athletes/{athlete.id}'
    client = athlete_stay_client
    for payload in ({'roomType': 'Double shared'}, {'roomType': 'Double shared', 'sharedWithName': partner_name}):
        response = client.patch(path, json=payload)
        assert response.status_code == 200, response.json
        db.session.expire_all()
        assert athlete.room_type == 'Double shared'
        assert athlete.shared_with_name == payload.get('sharedWithName')
    for payload in ({'roomType': 'Double alone'}, {'roomType': 'Double alone', 'sharedWithName': None}):
        blocked = client.patch(path, json=payload)
        assert blocked.status_code == 409, blocked.json
        assert blocked.json['error'] == 'ACCOMMODATION_PARTNER_RESOLUTION_REQUIRED'
        db.session.expire_all()
        assert athlete.shared_with_name == partner_name
    result = client.patch(path, json={'roomType': 'Double alone', 'sharedWithName': None, 'confirmPartnerRemoval': True})
    assert result.status_code == 200, result.json
    db.session.expire_all()
    assert athlete.room_type == 'Double alone'
    assert athlete.shared_with_name is None
    assert athlete.single_room_status == 'NONE'
    assert athlete.single_room_decision_id is None
    assert RoomBooking.query.count() == 0
    from app import _build_room_booking_units
    partner.shared_with_name = f'{athlete.firstname} {athlete.lastname}'
    db.session.commit()
    with client.application.test_request_context():
        units, _ = _build_room_booking_units()
    unit = next(unit for unit in units if any(p['athleteId'] == str(athlete.id) for p in unit['occupants']))
    assert unit['occupantCount'] == 1
    assert unit['allowedRoomTypeLabels'] == ['double']


def test_room_type_only_does_not_extend_room_list_stay():
    from accommodation_requirements import apply_operative_accommodation
    from imports.identity import _build_existing_athlete_maps

    person = {'matchKey': 'solo', 'arrivalDate': date(2027, 3, 5), 'departureDate': date(2027, 3, 20),
              'roomType': 'Double', 'accommodationRequirement': 'REQUIRED'}
    room = {'person1Key': 'solo', 'roomType': 'Double',
            'checkInDate': date(2027, 3, 9), 'checkOutDate': date(2027, 3, 17)}
    preview = {'operativeAccommodationOverrides': {'solo': {
        'roomType': {'new': 'Single', 'source': 'Double'},
    }}}
    context = SimpleNamespace(operative_accommodation={}, athlete_maps=_build_existing_athlete_maps([], event_id=1))
    operative, issues = apply_operative_accommodation(preview, [person], [room], context)
    assert issues == []
    assert operative == [{**room, 'roomType': 'Single'}]
    assert room['roomType'] == 'Double'


def test_existing_operative_date_audit_requires_matching_event_and_live_value(state):
    from accommodation_scope import event_audit_refs
    from imports.read_context import load_operative_accommodation

    _, people, _, _ = state
    accepted, stale, foreign = people
    for athlete, date_value, owner in (
        (accepted, '2027-03-14', accepted.event_id),
        (stale, '2027-03-15', stale.event_id),
        (foreign, '2027-03-14', foreign.event_id + 1),
    ):
        db.session.add(AuditEvent(username='reviewer', action='update', entity_type='athletes',
            entity_id=str(athlete.id), category='Stammdaten', request_id=f'legacy-{athlete.id}',
            method='PATCH', path=f'/api/athletes/{athlete.id}', changes_json=json.dumps({'arrivalDate': date_value}),
            entity_refs_json=event_audit_refs({'personId': str(athlete.id)}, owner=owner)))
    db.session.flush()

    assert load_operative_accommodation(people) == {
        accepted.id: {'arrivalDate': {'new': '2027-03-14', 'source': None, 'legacy': True}},
    }


def test_operative_stay_segments_are_audited_and_protect_booking_gaps(state, athlete_stay_client):
    from app import _build_room_booking_units
    from routes.accommodation_segments import coverage_for
    from routes.athletes import get_athlete
    from models import ImportApproval

    _, people, _, _ = state
    athlete = people[0]
    athlete.room_type = 'Double shared'
    db.session.commit()
    path = f'/api/athletes/{athlete.id}'
    rows = [
        dict(checkInDate='2027-03-14', checkOutDate='2027-03-17', roomType='Double shared', sharedWithName='Wunschpartner'),
        dict(checkInDate='2027-03-19', checkOutDate='2027-03-27', roomType='Double shared', sharedWithName='Zweiter Wunschpartner'),
    ]

    def save(segments, expected=()):
        return athlete_stay_client.patch(path, json={
            'operativeStaySegments': segments, 'expectedStaySegments': list(expected),
        })

    assert save([rows[0], {**rows[1], 'checkInDate': '2027-03-16'}]).status_code == 400
    assert save([rows[0], {**rows[1], 'roomType': 'Single', 'sharedWithName': None}]).status_code == 409
    response = save(rows)
    assert response.status_code == 200, response.json
    saved = response.json['operativeStaySegments']
    assert [row['source'] for row in saved] == ['MANUAL', 'MANUAL']
    assert len({row['id'] for row in saved}) == 2
    assert save(rows).status_code == 409
    db.session.expire_all()
    with athlete_stay_client.application.test_request_context():
        reloaded = get_athlete(athlete.id).get_json()
    assert reloaded['operativeStaySegments'] == saved
    assert [row['sharedWithName'] for row in saved] == ['Wunschpartner', 'Zweiter Wunschpartner']

    for dates in ({'arrivalDate': '2027-03-15'}, {'departureDate': '2027-03-26'}):
        rejected = athlete_stay_client.patch(path, json=dates)
        assert rejected.status_code == 409, rejected.json
    assert (athlete.arrival_date, athlete.departure_date) == (date(2027, 3, 14), date(2027, 3, 27))
    assert athlete.operative_stay_segments == saved
    assert save([{**saved[0], 'checkInDate': '2027-03-13'}, saved[1]], saved).status_code == 400
    assert athlete.operative_stay_segments == saved
    updated = save([saved[0], {**saved[1], 'checkInDate': '2027-03-20', 'accommodationRateCategory': 'SPECIAL'}], saved)
    assert updated.status_code == 200, updated.json
    assert [row['id'] for row in updated.json['operativeStaySegments']] == [row['id'] for row in saved]
    assert AuditEvent.query.filter(AuditEvent.changes_json.contains('staySegments')).count() >= 2
    assert RoomBooking.query.count() == 0
    with athlete_stay_client.application.test_request_context():
        units, _ = _build_room_booking_units()
    unit = next(unit for unit in units if any(p['athleteId'] == str(athlete.id) for p in unit['occupants']))
    assert unit['occupantCount'] == 1
    assert unit['occupants'][0]['operativeStaySegments'] == updated.json['operativeStaySegments']
    assert [row['checkInDate'] for row in coverage_for(athlete)['openIntervals']] == ['2027-03-14', '2027-03-20']
    session = ImportSession(event_id=athlete.event_id, nation=athlete.nation_code, status='IMPORTED')
    db.session.add(session)
    db.session.flush()
    decision = ImportApproval(session_id=session.id, nation=athlete.nation_code, approval_type='NATION_APPROVED',
                              decision='APPROVED', description='Genehmigtes zusätzliches EZ', username='reviewer')
    db.session.add(decision)
    db.session.flush()
    athlete.single_room_decision_id = decision.id
    athlete.single_room_status = 'APPROVED_EXTRA'
    athlete.single_room_entitlement = 'APPROVED_EXTRA'
    db.session.commit()
    before = updated.json['operativeStaySegments']
    blocked = save(rows, before)
    assert blocked.status_code == 409 and 'Genehmigung' in blocked.json['message']
    assert (athlete.single_room_decision_id, athlete.single_room_status, decision.decision) == (decision.id, 'APPROVED_EXTRA', 'APPROVED')
    assert athlete.operative_stay_segments == before
    assert RoomBooking.query.count() == 0

    from test_accommodation_segments import data, path as segment_path
    second = add(state, 20, 27)
    assert second['booking']['occupants'][0]['athlete']['accommodationRateCategory'] == 'SPECIAL'
    assert second['accommodationCoverage']['openIntervals'] == [
        {'checkInDate': '2027-03-14', 'checkOutDate': '2027-03-17'},
    ]
    assert athlete_stay_client.post(segment_path(athlete), json=data(state, 17, 20)).status_code == 400
    first = add(state, 14, 17)
    assert first['booking']['id'] != second['booking']['id']
    assert coverage_for(athlete)['coverageStatus'] == 'FULLY_ASSIGNED'
    before_bookings = snapshot()
    booked = save(rows, before)
    assert booked.status_code == 409 and booked.json['reasonCode'] == 'ACCOMMODATION_STAY_HAS_BOOKINGS'
    assert snapshot() == before_bookings
    assert len(before_bookings) == 2


def test_adjacent_stay_segments_keep_independent_partner_wishes(state, athlete_stay_client, monkeypatch):
    _, people, _, _ = state
    athlete = people[0]
    athlete.arrival_date, athlete.departure_date = date(2027, 3, 9), date(2027, 3, 15)
    athlete.room_type = 'Double shared'
    athlete.shared_with_name = 'Erster Wunschpartner'
    db.session.commit()
    from routes import athletes as athlete_routes
    reports = [
        dict(family='Freestyle', arrivalDate='2027-03-09', departureDate='2027-03-15',
             roomType='Double shared', partner='Erster Wunschpartner'),
        dict(family='Snowboard', arrivalDate='2027-03-16', departureDate='2027-03-21',
             roomType='Double shared', partner='Zweiter Wunschpartner'),
    ]
    monkeypatch.setattr(athlete_routes, 'reported_accommodation_requests', lambda _: [dict(row) for row in reports])
    url = f'/api/athletes/{athlete.id}'
    assert athlete_stay_client.patch(url, json={'departureDate': '2027-03-16'}).status_code == 200
    edit = {'expectedStayDates': {'arrivalDate': '2027-03-09', 'departureDate': '2027-03-16'},
            'departureDate': '2027-03-21'}
    rows = [
        dict(checkInDate='2027-03-09', checkOutDate='2027-03-16', roomType='Double shared', sharedWithName='Erster Wunschpartner'),
        dict(checkInDate='2027-03-16', checkOutDate='2027-03-21', roomType='Double shared', sharedWithName='Zweiter Wunschpartner', accommodationRateCategory='SPECIAL'),
    ]

    for updates, field in (
        ({'checkInDate': '2027-03-15'}, 'checkInDate'),
        ({'checkOutDate': '2027-03-22'}, 'checkOutDate'),
        ({'roomType': 'Double alone'}, 'sharedWithName'),
        ({'accommodationRateCategory': 'INVALID'}, 'accommodationRateCategory'),
    ):
        rejected = athlete_stay_client.patch(url, json={
            **edit, 'expectedStaySegments': [], 'operativeStaySegments': [rows[0], {**rows[1], **updates}],
        })
        assert rejected.status_code == 400
        assert rejected.json['field'] == f'operativeStaySegments.1.{field}'

    result = athlete_stay_client.patch(url, json={**edit, 'expectedStaySegments': [], 'operativeStaySegments': rows})
    assert result.status_code == 200, result.json
    saved = result.json['operativeStaySegments']
    assert [row['sharedWithName'] for row in saved] == ['Erster Wunschpartner', 'Zweiter Wunschpartner']
    assert saved[0]['checkOutDate'] == saved[1]['checkInDate']
    assert saved[1]['accommodationRateCategory'] == 'SPECIAL'
    assert athlete.departure_date == date(2027, 3, 21)
    assert result.json['fisAccommodationDeviationReasons'] == ['Aufenthaltszeitraum']
    assert [row['matchesDecision'] for row in result.json['reportedAccommodationRequests']] == [False, True]
    assert [row['departureDate'] for row in result.json['reportedAccommodationRequests']] == ['2027-03-15', '2027-03-21']
    assert RoomBooking.query.count() == 0


@pytest.mark.parametrize('official', [False, True])
def test_joint_upload_atomic_and_reusable(database, monkeypatch, official):
    import io
    import app as routes
    from models import ImportSessionEvent, ImportApproval

    app, event = database
    app.config['OPERATIONAL_EVENT_ID'] = str(event.id)
    app.add_url_rule('/api/import/fis/preview', view_func=routes.preview_fis_import, methods=['POST'])
    monkeypatch.setattr(routes, 'current_user', lambda: SimpleNamespace(username='reviewer'))
    files = []
    for family, code in [('SB', 'WSC_HP_M_6174'), ('FS', 'WSC_HP_M_8171')]:
        person = dict(Firstname=family, Lastname='Test', Nationcode='ARG', Function='Athlete',
                      Gender='M', Fiscode=str(9000100 + len(files)), Room_type='Single',
                      Arrival_date='04.03.2027', Departure_date='22.03.2027',
                      **{'Competitorid/Staff ID': family, code: 'YES'})
        if official:
            person.update(Firstname='Shared', Function='NSA Coach', Fiscode=None)
        for kind, frame in [('LIST', pd.DataFrame([person])),
                            ('ROOM-LIST-DETAILED', pd.DataFrame(columns=['no data available']))]:
            buf = io.BytesIO()
            frame.to_excel(buf, index=False, sheet_name='Data')
            files.append((buf.getvalue(), f'ENTRIES-{kind}_2027_{family}_WSC_Montafon_ARG_2026_12_19-12.xlsx'))

    reads = []
    load = imports.load_first_sheet
    def track(path, **kwargs):
        reads.append(path)
        return load(path, **kwargs)
    monkeypatch.setattr(imports, 'load_first_sheet', track)
    def submit(reuse=True, confirmation=None):
        reads.clear()
        return app.test_client().post('/api/import/fis/preview', data=dict(
            eventId=str(event.id), createSession='true', snapshotScope='AUTO',
            reuseKnownFiles='true' if reuse else 'false', officialConfirmation=json.dumps(confirmation or {}),
            files=[(io.BytesIO(raw), name) for raw, name in files]))

    def state():
        return ([(s.id, s.status, s.current_version_id) for s in ImportSession.query.all()],
                [(v.id, v.preview_json) for v in ImportSessionVersion.query.all()],
                ImportSessionEvent.query.count(), ImportApproval.query.count(), set(imports.PREVIEW_STORE))

    create = routes.create_fis_import_preview
    def check_failure():
        before = state()
        calls = []
        def fail_second(*args, **kwargs):
            calls.append(True)
            if len(calls) == 2:
                raise ValueError('second pair')
            return create(*args, **kwargs)
        with monkeypatch.context() as patch:
            patch.setattr(routes, 'create_fis_import_preview', fail_second)
            failed = submit(False)
            assert failed.status_code == 400 and failed.json['message'] == 'second pair', failed.json
        assert state() == before

    if not official:
        check_failure()
    result = submit()
    if official:
        assert result.status_code == 422 and result.json['error'] == 'OFFICIAL_IDENTITY_REVIEW_REQUIRED', result.json
        proposal = result.json['details']
        assert ImportSession.query.count() == ImportSessionVersion.query.count() == 0
        assert ImportSessionEvent.query.count() == 0
        result = submit(confirmation=dict(token=proposal['token'], confirmed=True,
                                         candidateKeys=[item['key'] for item in proposal['candidates']]))
        assert result.status_code == 200, result.json
        assert len(result.json['session']['preview']['people']) == 1
        assert ImportSessionEvent.query.filter_by(event_type='OFFICIAL_SOURCE_LINK').count() == 1
        assert proposal['token'] not in imports.PREVIEW_STORE
    assert result.status_code == 200, result.json
    assert len(reads) == len(set(reads)) == 4
    assert ImportSession.query.count() == 1
    assert set(result.json['session']['preview']['submissionSources']) == {'Snowboard', 'Freestyle'}
    check_failure()
    session = ImportSession.query.one()
    session.status = 'APPROVED'
    db.session.commit()
    before = state()
    repeated = submit()
    assert repeated.status_code == 200 and repeated.json['knownFiles'], repeated.json
    assert state() == before


def test_batch_confirms_both_families_after_prior_snowboard_upload(database, monkeypatch):
    import io
    import app as routes
    from models import ImportSessionEvent

    app, event = database
    app.config['OPERATIONAL_EVENT_ID'] = str(event.id)
    app.add_url_rule('/api/import/fis/preview', view_func=routes.preview_fis_import, methods=['POST'])
    monkeypatch.setattr(routes, 'current_user', lambda: SimpleNamespace(username='reviewer'))
    files = []
    for family, code in [('SB', 'WSC_HP_M_6174'), ('FS', 'WSC_HP_M_8171')]:
        person = dict(Firstname=family, Lastname='Test', Nationcode='ARG', Function='Athlete',
                      Gender='M', Fiscode=str(9000100 + len(files)), Room_type='Single',
                      Arrival_date='04.03.2027', Departure_date='22.03.2027',
                      **{'Competitorid/Staff ID': family, code: 'YES'})
        people = [dict(person, Firstname=name, Function='NSA Coach', Fiscode=None,
                       **{'Competitorid/Staff ID': family + name}) for name in ('Anna','Eva')]
        for kind, frame in [('LIST', pd.DataFrame(people)),
                            ('ROOM-LIST-DETAILED', pd.DataFrame(columns=['no data available']))]:
            buf = io.BytesIO()
            frame.to_excel(buf, index=False, sheet_name='Data')
            files.append((buf.getvalue(), f'ENTRIES-{kind}_2027_{family}_WSC_Montafon_ARG_2026_12_19-12.xlsx'))


    def submit(selected, confirmation=None):
        return app.test_client().post('/api/import/fis/preview', data=dict(
            eventId=str(event.id), createSession='true', snapshotScope='AUTO', reuseKnownFiles='true',
            officialConfirmation=json.dumps(confirmation or {}),
            files=[(io.BytesIO(raw), name) for raw, name in selected]))

    # Only Anna was in the old Snowboard source. Eva first appears in the new pair.
    prior = io.BytesIO()
    pd.read_excel(io.BytesIO(files[0][0])).iloc[:1].to_excel(prior, index=False, sheet_name='Data')
    initial = submit([(prior.getvalue(), files[0][1]), files[1]])
    assert initial.status_code == 200, initial.json
    original = ImportSession.query.one().current_version_id
    response = submit(files)
    for name in ('Anna', 'Eva'):
        assert response.status_code == 422 and response.json['error'] == 'OFFICIAL_IDENTITY_REVIEW_REQUIRED', response.json
        proposal = response.json['details']
        assert len(proposal['candidates']) == 1 and name in proposal['candidates'][0]['name']
        assert ImportSession.query.one().current_version_id == original
        assert ImportSessionVersion.query.count() == 1
        assert not ImportSessionEvent.query.filter_by(event_type='OFFICIAL_SOURCE_LINK').count()
        response = submit(files, dict(token=proposal['token'], confirmed=True,
                                      candidateKeys=[proposal['candidates'][0]['key']]))
    assert response.status_code == 200, response.json
    assert len(response.json['session']['preview']['people']) == 2
    assert ImportSession.query.count() == 1
    assert ImportSessionEvent.query.filter_by(event_type='OFFICIAL_SOURCE_LINK').count() == 2
