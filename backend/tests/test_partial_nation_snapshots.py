"""Synthetic SB/FS source pairs: scoped replacement through the real workflow."""
import io
import json
import pandas as pd
import pytest
from test_import_event_identity import events
from test_event_quota_rules import bind,housing_revision
from test_safe_reimport import run, review, booking
from app import app
from models import db, Athlete, ImportSession, ImportSessionVersion, ImportApproval
from imports.change_plan import input_fingerprint
pytestmark=[pytest.mark.explicit_event_ownership,pytest.mark.quota_rule_lifecycle]
CODES={'SB':'WSC_HP_M_6174','FS':'WSC_HP_M_8171'}


def rows(part):
    count,athletes,base=(4,2,9000100) if part=='SB' else (7,5,9000200)
    return [dict(Firstname=f'Synthetic{part}{i}',Lastname='Partial',Nationcode='ARG',
        Function='Athlete' if i<athletes else 'NSA Coach',Gender='M',Fiscode=str(base+i),
        **{'Competitorid/Staff ID':f'staff{base+i}',CODES[part]:'YES'},Room_type='Double shared',
        Arrival_date='04.03.2027',Departure_date='22.03.2027') for i in range(count)]


def upload(owner,part,data=None,scope=None,expected=200,session_id=None,room_data=None,workbooks=None):
    records=rows(part) if data is None else data
    if workbooks is not None and part in workbooks:
        a,b=map(io.BytesIO, workbooks[part])
    else:
        a,b=io.BytesIO(),io.BytesIO()
        pd.DataFrame(records,columns=list(records[0]) if records else list(rows(part)[0])).to_excel(a,index=False,sheet_name='Data')
        (pd.DataFrame(room_data,columns=['Firstname','Lastname','Nationcode','Room_type','Arrival_date','Departure_date','Shared with Name']) if room_data is not None else pd.DataFrame(columns=['no data available'])).to_excel(b,index=False,sheet_name='Data')
        if workbooks is not None:
            workbooks[part] = (a.getvalue(), b.getvalue())
        a.seek(0);b.seek(0)
    payload=dict(eventId=str(owner.id),files=[(a,'same-uninformative-name.xlsx'),(b,'rooms.xlsx')])
    payload.update({'sessionId':str(session_id)} if session_id else {'createSession':'true'})
    if scope:payload['snapshotScope']=scope
    response=app.test_client().post('/api/import/fis/preview',data=payload)
    assert response.status_code==expected, response.json
    return response.json


@pytest.fixture
def owner(events,monkeypatch):
    event,_=events;bind(event);monkeypatch.setitem(app.config,'OPERATIONAL_EVENT_ID',str(event.id))
    return event


def snapshot(people):
    return {p.id:({c.name:getattr(p,c.name) for c in Athlete.__table__.columns},sorted(c.id for c in p.competitions)) for p in people}


def test_upload_assignment_is_read_only_and_rejects_ambiguous_sets(owner):
    def workbook(frame):
        value = io.BytesIO()
        frame.to_excel(value, index=False, sheet_name='Data')
        return value.getvalue()
    entries = workbook(pd.DataFrame(rows('SB')))
    empty = workbook(pd.DataFrame(columns=['no data available']))
    def inspect(sources):
        return app.test_client().post('/api/import/fis/preview', data={
            'eventId':str(owner.id), 'inspectOnly':'true',
            'files':[(io.BytesIO(content),name) for content,name in sources]})
    # Generic names still work for one family, including the empty-room sentinel.
    result = inspect([(empty,'rooms.xlsx'),(entries,'entries.xlsx')])
    assert result.status_code == 200, result.json
    assert [(item['family'],item['fileType'],item['nation']) for item in result.json['files']] == [
        ('Snowboard','roomlist','ARG'),('Snowboard','entries','ARG')]
    assert ImportSession.query.count() == ImportSessionVersion.query.count() == Athlete.query.count() == 0
    assert inspect([(entries,'entries.xlsx')]*5).status_code == 400
    assert inspect([(entries,'entries.xlsx'),(entries,'duplicate.xlsx')]).status_code == 400
    assert inspect([(entries,'ENTRIES-LIST_2027_FS_WSC_Montafon_ARG_2026_12_19-15-43-54.xlsx')]).status_code == 400
    foreign = workbook(pd.DataFrame([{**row,'Nationcode':'AUT'} for row in rows('FS')]))
    assert inspect([(entries,'sb.xlsx'),(foreign,'fs.xlsx')]).status_code == 400


def test_nzl_original_four_file_assignment_and_common_review(owner):
    """Optional original-file acceptance: no personal workbooks committed to fixtures."""
    import os
    from pathlib import Path
    from itertools import permutations
    root = os.environ.get('FIS_ORIGINALS_DIR')
    if not root:
        pytest.skip('FIS_ORIGINALS_DIR is required for the original NZL acceptance case')
    files = sorted(Path(root).glob('ENTRIES-*2027_*_WSC_Montafon_NZL_2026_12_19-*.xlsx'))
    assert len(files) == 4
    content = {path.name:path.read_bytes() for path in files}
    client = app.test_client()
    for order in permutations(content):
        response = client.post('/api/import/fis/preview', data={'eventId':str(owner.id),'inspectOnly':'true',
            'files':[(io.BytesIO(content[name]),name) for name in order]})
        assert response.status_code == 200, response.json
        assigned = response.json['files']
        assert len({(item['family'],item['fileType']) for item in assigned}) == 4
        for item in assigned:
            assert item['nation'] == 'NZL'
            assert item['family'] == ('Snowboard' if '_SB_' in item['filename'] else 'Freestyle')
            assert item['fileType'] == ('roomlist' if 'ROOM-LIST' in item['filename'] else 'entries')
            assert item['filename'] == order[item['index']]
    assert ImportSession.query.count() == 0
    # Same existing pair APIs used by the UI; no person correction between sources.
    def upload_pair(pair):
        return client.post('/api/import/fis/preview', data={'eventId':str(owner.id),
            'createSession':'true','reuseKnownFiles':'true','snapshotScope':'AUTO',
            'files':[(io.BytesIO(content[item['filename']]),item['filename']) for item in pair]})
    for family in ('Freestyle','Snowboard'):
        pair = [item for item in assigned if item['family'] == family]
        response = upload_pair(pair)
        if response.status_code == 422 and response.json.get('error') == 'OFFICIAL_IDENTITY_REVIEW_REQUIRED':
            # One explicit collective identity decision; no individual source corrections.
            proposal = response.json['details']
            assert len(proposal['candidates']) == 4
            confirmed = client.post(f"/api/import/sessions/{proposal['sessionId']}/history", json={
                'officialLinkAction':'CONFIRM','token':proposal['token'],
                'candidateKeys':[item['key'] for item in proposal['candidates']],'confirmed':True})
            assert confirmed.status_code == 201, confirmed.json
            response = upload_pair(pair)
        assert response.status_code == 200, response.json
    session = response.json['session']
    merged = client.post(f"/api/import/sessions/{session['id']}/recheck", json={
        'sourceVersionIds':[item['versionId'] for item in session['submissions']]})
    assert merged.status_code == 200, merged.json
    joint = merged.json
    people = joint['preview']['people']
    assert set(joint['preview']['submissionSources']) == {'Freestyle','Snowboard'}
    assert len({person['matchKey'] for person in people}) == len(people)
    assert sum(person['firstname'].upper() == 'NICK' and person['lastname'].upper() == 'BROWN' for person in people) == 1
    # Re-uploading each immutable pair must return the same joint review/version.
    version_count = ImportSessionVersion.query.count()
    for family in ('Snowboard','Freestyle'):
        pair = [item for item in assigned if item['family'] == family]
        repeat = client.post('/api/import/fis/preview', data={'eventId':str(owner.id),
            'createSession':'true','reuseKnownFiles':'true','snapshotScope':'AUTO',
            'files':[(io.BytesIO(content[item['filename']]),item['filename']) for item in pair]})
        assert repeat.status_code == 200, repeat.json
        assert repeat.json['reusedKnownFiles']
        assert repeat.json['session']['currentVersionId'] == joint['currentVersionId']
    assert ImportSessionVersion.query.count() == version_count
    # Conflicting roles are edited only in the common review, with both sources visible.
    originals = {identity:db.session.get(ImportSessionVersion,identity).preview_json
                 for identity in joint['preview']['submissionSources'].values()}
    for firstname,lastname in (('Luke','HETZEL'),('Jamie','MIDDLETON')):
        person = next(p for p in joint['preview']['people'] if p['firstname'] == firstname and p['lastname'].upper() == lastname)
        field = person['sharedOfficialReview']['fields']['function']
        response = client.post(f"/api/import/sessions/{joint['id']}/recheck", json={
            'versionId':joint['currentVersionId'],'planDigest':joint['preview']['changePlan']['digest'],
            'sourceVersionIds':[str(identity) for identity in joint['preview']['submissionSources'].values()],
            'officialFieldReview':{'personKey':person['matchKey'],'fields':[
                {'field':'function','origin':'Freestyle','fingerprint':field['fingerprint']}]},
            'reason':'Isolated acceptance: choose reported FS function'})
        assert response.status_code == 200, response.json
        joint = response.json
    nick = next(p for p in joint['preview']['people'] if p['firstname'] == 'Nick')
    response = client.patch(f"/api/import/sessions/{joint['id']}/accommodation-requirements/{nick['matchKey']}", json={
        'versionId':joint['currentVersionId'],'planDigest':joint['preview']['changePlan']['digest'],
        'operativeAccommodation':{'departureDate':'2027-03-14'},
        'reason':'Isolated acceptance: confirm the reported SB departure'})
    assert response.status_code == 200, response.json
    joint = response.json
    assert not joint['preview']['errors'], joint['preview']['errors']
    assert {identity:db.session.get(ImportSessionVersion,identity).preview_json for identity in originals} == originals
    from test_cancelled_entries import confirm_takeover
    from models import RoomBooking, RoomBookingOccupant
    confirm_takeover({'session':joint})
    person_ids = {person.id for person in Athlete.query.filter_by(event_id=owner.id)}
    assert len(person_ids) == 44
    housed = Athlete.query.filter_by(event_id=owner.id,accommodation_requirement='REQUIRED').first()
    booked = booking([housed])
    booked.check_in_date,booked.check_out_date = housed.arrival_date,housed.departure_date
    db.session.commit()
    booking_before = {column.name:getattr(booked,column.name) for column in RoomBooking.__table__.columns}
    occupants_before = [(row.id,row.athlete_id) for row in RoomBookingOccupant.query.all()]
    for family in ('Snowboard','Freestyle'):
        repeated = upload_pair([item for item in assigned if item['family'] == family])
        assert repeated.status_code == 200 and repeated.json['reusedKnownFiles'], repeated.json
    rechecked = compose({'session':joint},owner)
    assert rechecked.status_code == 200, rechecked.json
    _, imported = confirm_takeover({'session':rechecked.json})
    assert imported['peopleCreated'] == 0
    assert {person.id for person in Athlete.query.filter_by(event_id=owner.id)} == person_ids
    assert {column.name:getattr(db.session.get(RoomBooking,booked.id),column.name)
            for column in RoomBooking.__table__.columns} == booking_before
    assert [(row.id,row.athlete_id) for row in RoomBookingOccupant.query.all()] == occupants_before


@pytest.mark.parametrize('first,second',[('SB','FS'),('FS','SB')])
@pytest.mark.parametrize('selected',[False,True])
def test_union_in_both_orders_with_unchanged_foreign_data_and_identical_reimport(owner,first,second,selected):
    initial=upload(owner,first);run(initial,owner)
    original=Athlete.query.all();before=snapshot(original)
    room=booking(original[:2]);room_id=room.id
    following=upload(owner,second,session_id=initial['session']['id'] if selected else None);plan=following['session']['preview']['changePlan']
    assert following['session']['id']==initial['session']['id']  # One nation session, two partial-file versions.
    assert following['session']['currentVersionId']!=initial['session']['currentVersionId']
    assert following['session']['version']==2
    assert following['replacementScope']=={'kind':'SPORT_FAMILY','family':'Snowboard' if second=='SB' else 'Freestyle'}
    assert len(plan['people']['create'])==len(rows(second))
    assert not following['dispositionAnalysis']['categories']['removedAthletes']['records']
    assert plan['snapshotScope']=='SPORT_FAMILY' and not plan['people']['remove']
    assert len(plan['people']['unchanged'])==len(original)
    fresh=app.test_client().get(f"/api/import/sessions/{following['session']['id']}?eventId={owner.id}").json
    assert not fresh['preview']['planStale']
    run(following,owner)
    assert Athlete.query.count()==11
    assert Athlete.query.filter_by(function='Athlete').count()==7
    assert snapshot(Athlete.query.filter(Athlete.id.in_(before)).all())==before
    assert db.session.get(type(room),room_id) is not None
    current=app.test_client().get(f"/api/import/sessions/{following['session']['id']}?eventId={owner.id}").json
    assert not current['preview']['planStale']
    assert len(current['preview']['people'])==len(rows(second))  # Dateivorschau, not the combined nation roster.
    assert current['preview']['changePlan']['digest']==plan['digest']
    assert not current['preview']['dispositionAnalysis']['categories']['removedAthletes']['records']
    again=upload(owner,first,session_id=following['session']['id'] if selected else None);assert not again['session']['preview']['changePlan']['people']['remove']
    run(again,owner);assert Athlete.query.count()==11


def test_corrected_sb_only_removes_sb_and_preserves_fs_columns_memberships_and_approvals(owner):
    run(upload(owner,'SB'),owner);run(upload(owner,'FS'),owner)
    fs=Athlete.query.filter(Athlete.fis_code.in_([r['Fiscode'] for r in rows('FS')])).all();before=snapshot(fs)
    corrected=rows('SB')[1:];corrected[0]['Arrival_date']='05.03.2027'
    changed=upload(owner,'SB',corrected);plan=changed['session']['preview']['changePlan']
    assert len(plan['people']['remove'])==1
    assert plan['people']['remove'][0]['fisCode']==rows('SB')[0]['Fiscode']
    assert review(changed,owner).status_code==409
    run(changed,owner,destructive=True)
    assert Athlete.query.count()==10
    assert snapshot(Athlete.query.filter(Athlete.id.in_(before)).all())==before


def test_explicit_full_nation_replacement_keeps_existing_destructive_protection(owner):
    run(upload(owner,'SB'),owner);run(upload(owner,'FS'),owner)
    full=upload(owner,'FS',scope='FULL_NATION');plan=full['session']['preview']['changePlan']
    assert plan['snapshotScope']=='FULL_NATION' and len(plan['people']['remove'])==4
    assert review(full,owner).status_code==409
    run(full,owner,destructive=True);assert Athlete.query.count()==7


def shared_fs():
    records=rows('FS');base=rows('SB')[0]
    for key in ('Firstname','Fiscode','Competitorid/Staff ID'):
        records[0][key]=base[key]
    records[0]['Lastupdate']='01.11.2026 12:00'  # A different source export timestamp is not a housing conflict.
    return records


def test_shared_identity_unions_memberships_and_partial_withdrawal_keeps_person(owner):
    run(upload(owner,'SB'),owner)
    joined=upload(owner,'FS',shared_fs());assert not joined['session']['preview']['changePlan']['memberships']['remove']
    assert {r['topLevelDiscipline']:r['athleteQuotaUsed'] for r in joined['athleteQuotaChecks']}=={'Freestyle':5,'Snowboard':2}  # Full effective SB roster, not just its shared athlete.
    run(joined,owner);assert Athlete.query.count()==10
    shared=Athlete.query.filter_by(fis_code=rows('SB')[0]['Fiscode']).one();identity=shared.id
    before={c.code for c in shared.competitions};assert before=={'6174','8171'}
    withdrawn=upload(owner,'SB',rows('SB')[1:]);plan=withdrawn['session']['preview']['changePlan']
    assert not plan['people']['remove']
    assert any(m['personId']==identity for m in plan['memberships']['remove'])
    run(withdrawn,owner,destructive=True);db.session.expire_all()
    assert {c.code for c in db.session.get(Athlete,identity).competitions}=={'8171'}
    assert Athlete.query.count()==10


@pytest.mark.parametrize('field,value',[('Arrival_date','02.03.2027'),('Firstname','Contradictory person')])
def test_shared_identity_conflicts_stop_without_changes(owner,field,value):
    run(upload(owner,'SB'),owner);before=snapshot(Athlete.query.all())
    incoming=shared_fs();incoming[0][field]=value
    response=upload(owner,'FS',incoming,expected=422)
    assert response['error'] in {'IMPORT_SHARED_PERSON_CONFLICT','IMPORT_IDENTITY_CONFLICT'}
    assert snapshot(Athlete.query.all())==before


def test_mixed_or_missing_source_family_requires_explicit_scope(owner):
    run(upload(owner,'SB'),owner);before=snapshot(Athlete.query.all())
    mixed=rows('SB')
    for person in mixed:person[CODES['FS']]=''
    assert upload(owner,'SB',mixed,expected=422)['error']=='IMPORT_SNAPSHOT_SCOPE_REQUIRED'
    assert snapshot(Athlete.query.all())==before
    full=upload(owner,'SB',mixed,scope='FULL_NATION');assert full['session']['preview']['changePlan']['snapshotScope']=='FULL_NATION'
    legacy={'people':[]}
    frozen=input_fingerprint(legacy)
    legacy['unrelatedDisplay']='same historical fingerprint'
    assert input_fingerprint(legacy)==frozen
    legacy['replacementScope']={'kind':'SPORT_FAMILY','family':'Snowboard'}
    assert input_fingerprint(legacy)!=frozen


def test_scope_is_frozen_in_review(owner):
    payload=upload(owner,'SB');session=db.session.get(ImportSession,int(payload['session']['id']))
    parsed=json.loads(session.current_version.preview_json)
    parsed['replacementScope']['family']='Freestyle';session.current_version.preview_json=json.dumps(parsed);db.session.commit()
    assert review(payload,owner).status_code==409
    assert Athlete.query.count()==0


def test_other_event_identity_and_unassigned_source_do_not_expand_replacement(owner,events):
    from models import Competition
    other=events[1]
    foreign=Athlete(event_id=other.id,firstname='Other',lastname='Event',nation_code='ARG',fis_code=rows('SB')[0]['Fiscode'],function='Athlete',gender='M')
    foreign.competitions=[Competition.query.filter_by(code='8171').one()];db.session.add(foreign);db.session.commit()
    before=snapshot([foreign]);run(upload(owner,'SB'),owner)
    assert Athlete.query.filter_by(event_id=owner.id).count()==4 and snapshot([foreign])==before
    missing=rows('SB')
    for person in missing:person.pop(CODES['SB']);person['Function']='NSA Coach'
    assert upload(owner,'SB',missing,expected=422)['error']=='IMPORT_SNAPSHOT_SCOPE_REQUIRED'
    assert Athlete.query.filter_by(event_id=owner.id).count()==4 and snapshot([foreign])==before


def test_shared_existing_approval_tariff_and_room_state_are_not_rewritten(owner):
    first=upload(owner,'SB');run(first,owner)
    session=db.session.get(ImportSession,int(first['session']['id']))
    person=Athlete.query.filter_by(fis_code=rows('SB')[0]['Fiscode']).one()
    approval=ImportApproval(session_id=session.id,version_id=session.current_version_id,nation='ARG',approval_type='NATION_APPROVED',description='Historical synthetic evidence',decision='APPROVED',username='reviewer',quota_details_json='{}')
    db.session.add(approval);db.session.flush()
    person.single_room_decision_id=approval.id;person.single_room_status='APPROVED_EXTRA'
    person.accommodation_rate_category='SPECIAL';person.accommodation_rate_source='MANUAL';db.session.commit()
    original=snapshot([person]);evidence=approval.to_dict()
    run(upload(owner,'FS',shared_fs()),owner);db.session.expire_all()
    assert snapshot([db.session.get(Athlete,person.id)])[person.id][0]==original[person.id][0]
    assert db.session.get(ImportApproval,approval.id).to_dict()==evidence
    withdrawn=upload(owner,'SB',rows('SB')[1:],expected=422)
    assert withdrawn['error']=='IMPORT_SHARED_PERSON_CONFLICT'
    assert db.session.get(ImportApproval,approval.id).to_dict()==evidence


def test_old_implicit_full_plan_cannot_delete_other_family_but_explicit_full_still_works(owner):
    from imports.change_plan import digest
    run(upload(owner,'SB'),owner)
    old=upload(owner,'FS',scope='FULL_NATION')
    session=db.session.get(ImportSession,int(old['session']['id']))
    preview=json.loads(session.current_version.preview_json);preview.pop('replacementScope')
    plan=preview['_workflow']['plan'];plan['inputFingerprint']=input_fingerprint(preview)
    plan.pop('digest');plan['digest']=digest(plan)
    session.current_version.preview_json=json.dumps(preview);db.session.commit()
    frozen=session.current_version.preview_json
    response=review(old,owner,destructive=True)
    assert response.status_code==409 and response.json['error']=='IMPORT_SNAPSHOT_SCOPE_REQUIRED'
    assert session.current_version.preview_json==frozen and Athlete.query.count()==4
    explicit=upload(owner,'FS',scope='FULL_NATION');run(explicit,owner,destructive=True)
    assert Athlete.query.count()==7


def select_submission(payload,event,source):
    return app.test_client().post(f"/api/import/sessions/{payload['session']['id']}/recheck?eventId={event.id}",json={'sourceVersionId':str(source)})


@pytest.mark.parametrize('first,second',[('SB','FS'),('FS','SB')])
def test_collect_select_and_cancel_drafts_before_any_import(owner,first,second):
    a=upload(owner,first);b=upload(owner,second)
    sid=int(a['session']['id']);session=db.session.get(ImportSession,sid)
    original={v.id:v.preview_json for v in session.versions}
    assert Athlete.query.count()==0
    assert {r['family']:r['people'] for r in b['session']['submissions']}=={'Snowboard':4,'Freestyle':7}
    chosen=select_submission(b,owner,a['session']['currentVersionId'])
    assert chosen.status_code==200,chosen.json
    assert len(chosen.json['preview']['people'])==len(rows(first))
    assert all(db.session.get(type(session.current_version),key).preview_json==value for key,value in original.items())
    cancel=app.test_client().post(f'/api/import/sessions/{sid}/cancel?eventId={owner.id}',json={'versionId':chosen.json['currentVersionId']})
    assert cancel.status_code==200,cancel.json
    assert len(cancel.json['preview']['people'])==len(rows(second))
    assert Athlete.query.count()==0
    chosen = select_submission(b, owner, a['session']['currentVersionId'])
    assert chosen.status_code == 200, chosen.json
    person = chosen.json['preview']['people'][0]
    staged = app.test_client().patch(
        f"/api/import/sessions/{sid}/accommodation-requirements/{person['matchKey']}?eventId={owner.id}",
        json={'accommodationRequirement': 'NO_DISPO'})
    assert staged.status_code == 200, staged.json
    chosen = select_submission(b, owner, chosen.json['currentVersionId'])
    assert chosen.status_code == 200, chosen.json
    assert next(p for p in chosen.json['preview']['people'] if p['matchKey'] == person['matchKey'])['accommodationRequirement'] == 'NO_DISPO'
    assert Athlete.query.count()==0


def test_new_invalid_correction_is_visible_and_superseded_source_cannot_be_selected(owner):
    a=upload(owner,'SB');b=upload(owner,'FS')
    invalid=rows('SB');invalid[0]['Arrival_date']='not a date'
    latest=upload(owner,'SB',invalid)
    source=next(r for r in latest['session']['submissions'] if r['family']=='Snowboard')
    assert source['versionId']==latest['session']['currentVersionId'] and source['errors']>0
    assert select_submission(latest,owner,a['session']['currentVersionId']).status_code==409
    assert next(r for r in latest['session']['submissions'] if r['family']=='Freestyle')['versionId']==b['session']['currentVersionId']


def test_partial_import_keeps_the_other_unimported_draft(owner):
    a=upload(owner,'SB');b=upload(owner,'FS')
    selected=select_submission(b,owner,a['session']['currentVersionId'])
    assert selected.status_code==200,selected.json
    run({'session':selected.json},owner)
    current=app.test_client().get(f"/api/import/sessions/{a['session']['id']}?eventId={owner.id}").json
    statuses={p['family']:p['status'] for p in current['submissions']}
    assert statuses=={'Snowboard':'IMPORTED','Freestyle':'PROFESSIONALLY_REVIEWED'}
    selected=select_submission(b,owner,b['session']['currentVersionId'])
    assert selected.status_code==200,selected.json
    run({'session':selected.json},owner)
    assert Athlete.query.count()==11


def compose(payload,event,ids=None):
    current=app.test_client().get(f"/api/import/sessions/{payload['session']['id']}?eventId={event.id}").json
    return app.test_client().post(f"/api/import/sessions/{payload['session']['id']}/recheck?eventId={event.id}",json={'sourceVersionIds':ids or [s['versionId'] for s in current['submissions']]})


@pytest.mark.parametrize('first,second',[('SB','FS'),('FS','SB')])
def test_composed_review_uses_current_sources_and_one_atomic_confirm(owner,first,second):
    a=upload(owner,first);b=upload(owner,second)
    combined=compose(b,owner)
    assert combined.status_code==200,combined.json
    assert combined.json['status']=='PROFESSIONALLY_REVIEWED'
    preview=combined.json['preview']
    assert len(preview['people'])==11 and len(preview['submissionSources'])==2
    assert preview['changePlan']['snapshotScope']=='SPORT_FAMILY'
    assert not preview['changePlan']['people']['remove']
    assert Athlete.query.count()==0
    run({'session':combined.json},owner)
    assert Athlete.query.count()==11 and Athlete.query.filter_by(function='Athlete').count()==7
    current=app.test_client().get(f"/api/import/sessions/{b['session']['id']}?eventId={owner.id}").json
    assert len(current['submissions'])==2 and all(s['status']=='IMPORTED' for s in current['submissions'])


@pytest.mark.parametrize('female_alias',[False,True])
def test_composed_shared_person_is_one_person_with_both_memberships(owner,female_alias):
    sb=rows('SB');fs=shared_fs()
    if female_alias:
        sb[0].update(Gender='W',WSC_HP_M_6174='',WSC_HP_W_6175='YES')
        fs[0].update(Gender='F',WSC_HP_M_8171='',WSC_HP_W_8172='YES')
    upload(owner,'SB',sb);b=upload(owner,'FS',fs)
    result=compose(b,owner);assert result.status_code==200,result.json
    assert len(result.json['preview']['people'])==10
    shared=next(p for p in result.json['preview']['people'] if p['fisCode']==rows('SB')[0]['Fiscode'])
    assert len(shared['sourceRows'])==2 and len(shared['competitionIds'])==2
    run({'session':result.json},owner)
    assert Athlete.query.count()==10
    assert len(Athlete.query.filter_by(fis_code=shared['fisCode']).one().competitions)==2


@pytest.mark.parametrize('field,value',[('Arrival_date','02.03.2027'),('Room_type','No room')])
def test_shared_draft_conflicts_cannot_be_bypassed_by_individual_import(owner,field,value):
    upload(owner,'SB');fs=shared_fs();fs[0][field]=value
    b=upload(owner,'FS',fs)
    assert review(b,owner).status_code==409
    combined=compose(b,owner)
    if field=='Room_type':
        assert combined.status_code==200,combined.json
        shared=next(p for p in combined.json['preview']['people'] if p['fisCode']==fs[0]['Fiscode'])
        assert shared['accommodationRequirement']=='UNRESOLVED'
    else:
        assert combined.status_code==409
    assert Athlete.query.count()==0


@pytest.mark.parametrize('part',['SB','FS'])
def test_source_correction_invalidates_composed_release_and_does_not_replace_other_draft(owner,part):
    a=upload(owner,'SB');b=upload(owner,'FS');combined=compose(b,owner)
    assert combined.status_code==200,combined.json
    assert review({'session':combined.json},owner).status_code==200
    corrected=rows(part)[1:];c=upload(owner,part,corrected)
    assert next(s for s in c['session']['submissions'] if s['family']==('Freestyle' if part=='SB' else 'Snowboard'))['versionId']==(b if part=='SB' else a)['session']['currentVersionId']
    response=app.test_client().post(f"/api/import/sessions/{b['session']['id']}/import?eventId={owner.id}",json={'versionId':combined.json['currentVersionId']})
    assert response.status_code==409 and Athlete.query.count()==0
    combined=compose(c,owner);assert combined.status_code==200,combined.json
    run({'session':combined.json},owner);assert Athlete.query.count()==10


def test_composed_confirm_rolls_back_every_source_on_failure(owner,monkeypatch):
    import app as application
    from imports.event_context import ImportValidationError
    from models import ImportRun
    upload(owner,'SB');b=upload(owner,'FS');combined=compose(b,owner)
    assert review({'session':combined.json},owner).status_code==200
    original=application.confirm_fis_import
    def fail_after_writes(*args,**kwargs):
        original(*args,**kwargs)
        assert Athlete.query.count()==11
        raise ImportValidationError('SYNTHETIC_FAILURE','Rollback acceptance')
    monkeypatch.setattr(application,'confirm_fis_import',fail_after_writes)
    response=app.test_client().post(f"/api/import/sessions/{b['session']['id']}/import?eventId={owner.id}",json={'versionId':combined.json['currentVersionId']})
    assert response.status_code==409
    assert Athlete.query.count()==ImportRun.query.count()==0
    monkeypatch.setattr(application,'confirm_fis_import',original)
    run({'session':combined.json},owner);assert Athlete.query.count()==11


def test_mixed_empty_roomlist_does_not_clear_other_source_room_state(owner):
    run(upload(owner,'SB'),owner)
    person=Athlete.query.filter_by(fis_code=rows('SB')[0]['Fiscode']).one()
    person.room_type='Double shared';person.shared_with_name='Historical partner';db.session.commit()
    request=rows('SB')
    for row in request:row['Room_type']=''
    upload(owner,'SB',request);fs=upload(owner,'FS',room_data=rows('FS'))
    combined=compose(fs,owner);assert combined.status_code==200,combined.json
    assert sum(p['roomListHasNoData'] for p in combined.json['preview']['people'])==4
    assert not combined.json['preview']['roomListHasNoData']
    run({'session':combined.json},owner);db.session.refresh(person)
    assert person.room_type=='Double shared' and person.shared_with_name=='Historical partner'


@pytest.mark.parametrize('changed',[False,True])
def test_source_approval_is_reused_only_through_existing_person_context_evidence(owner,changed):
    data=rows('SB')
    for row in data:row['Room_type']='Single'
    a=upload(owner,'SB',data,room_data=data);sid=a['session']['id']
    while True:
        current=app.test_client().get(f'/api/import/sessions/{sid}?eventId={owner.id}').json
        task=next((a for a in current['approvals'] if a['decision']=='PENDING'),None)
        if not task:break
        details=task['quotaDetails'];keys=[p['personKey'] for p in details['singleRoomCandidates'][:details['excessCount']]]
        response=app.test_client().patch(f"/api/import/sessions/{sid}/approvals/{task['id']}?eventId={owner.id}",json={'decision':'APPROVED','approvalType':'NATION_APPROVED','approvalMethod':'EMAIL','approvalBy':'Synthetic evidence','approvalDate':'2026-11-02T12:00:00Z','approvedPersonKeys':keys})
        assert response.status_code==200,response.json
    evidence={a.id:a.to_dict() for a in ImportApproval.query.all()}
    assert evidence
    b=upload(owner,'FS')
    if changed:
        for row in data:row.pop(CODES['SB']);row['WSC_BA_M_6182']='YES'
        b=upload(owner,'SB',data,room_data=data)
    combined=compose(b,owner);assert combined.status_code==200,combined.json
    if changed:
        assert any(a['decision']=='PENDING' for a in combined.json['approvals'])
        assert review({'session':combined.json},owner).status_code==409
        assert all(db.session.get(ImportApproval,key).to_dict()==value for key,value in evidence.items())
        return
    assert not any(a['decision']=='PENDING' for a in combined.json['approvals'])
    run({'session':combined.json},owner)
    assert Athlete.query.count()==11
    assert all(db.session.get(ImportApproval,key).to_dict()==value for key,value in evidence.items())
    assert any(p.single_room_decision_id in evidence for p in Athlete.query.all())


def test_single_room_decision_saves_with_unrelated_import_error(owner):
    people = rows('SB')
    for person in people:
        person['Room_type'] = 'Single'
    unrelated = {**people[0], 'Firstname': 'Unrelated', 'Fiscode': '9000190',
                 'Competitorid/Staff ID': 'staff9000190', 'Room_type': 'No room', 'Arrival_date': 'invalid'}
    uploaded = upload(owner, 'SB', [*people, unrelated], room_data=people)
    path = f"/api/import/sessions/{uploaded['session']['id']}"
    client = app.test_client()
    before = client.get(path).json
    task = next(item for item in before['approvals'] if item['decision'] == 'PENDING')
    url = f"{path}/approvals/{task['id']}"
    fields = {'decision': 'APPROVED', 'approvalType': 'NATION_APPROVED', 'approvalMethod': 'EMAIL',
              'approvalBy': 'Fixture', 'approvalDate': '2026-11-02T12:00:00Z'}
    assert any(e['code'] == 'ENTRY_INVALID_ARRIVAL_DATE' for e in before['preview']['errors'])
    rejected = client.patch(url, json={**fields, 'approvedPersonKeys': [unrelated['Fiscode']]})
    assert rejected.status_code == 400
    assert rejected.json['error'] == 'INVALID_SINGLE_ROOM_SELECTION' and rejected.json['message']
    selected = task['quotaDetails']['singleRoomCandidates'][0]['personKey']
    saved = client.patch(url, json={**fields, 'approvedPersonKeys': [selected]})
    assert saved.status_code == 200, saved.json
    rechecked = client.post(f'{path}/recheck')
    assert rechecked.status_code == 200, rechecked.json
    for response in (saved, rechecked):
        assert any(e['code'] == 'ENTRY_INVALID_ARRIVAL_DATE' for e in response.json['preview']['errors'])
        decision = next(item for item in response.json['approvals'] if item['id'] == task['id'])
        assert decision['decision'] == 'APPROVED' and decision['approvedPersonKeys'] == [selected]
    from models import RoomBooking
    assert Athlete.query.count() == RoomBooking.query.count() == 0


def test_import_can_finish_with_a_pending_quota_and_open_room_partner(owner):
    data = rows('SB')
    for row in data:
        row['Room_type'] = 'Single'
    partner = {**data[0], 'Firstname': 'Unresolved', 'Fiscode': '9000190',
               'Competitorid/Staff ID': 'staff9000190', 'Room_type': 'Double shared'}
    solo = {**partner, 'Firstname': 'Manual', 'Fiscode': '9000191',
            'Competitorid/Staff ID': 'staff9000191', 'Room_type': 'Double alone'}
    payload = upload(owner, 'SB', [*data, partner, solo], room_data=[
        *data, {**partner, 'Shared with Name': 'Unknown Partner'}, solo])
    sid = payload['session']['id']
    client = app.test_client()
    path = f'/api/import/sessions/{sid}'
    current = client.get(path).json
    assert any(a['decision'] == 'PENDING' for a in current['approvals'])
    assert any(w['code'] == 'ROOM_PARTNER_NOT_FOUND' for w in current['preview']['warnings'])

    for person, fields in [
            (solo, {'operativeAccommodation': {'arrivalDate': '2027-03-05'}}),
            (partner, {'accommodationRequirement': 'UNRESOLVED'})]:
        response = client.patch(f"{path}/accommodation-requirements/{person['Fiscode']}", json={
            **fields, 'versionId': current['currentVersionId'], 'planDigest': current['preview']['changePlan']['digest']})
        assert response.status_code == 200, response.json
        current = response.json

    plan = current['preview']['changePlan']
    review_fields = {'planDigest': plan['digest'], 'snapshotScope': plan['snapshotScope']}
    assert client.post(f'{path}/approve', json=review_fields).status_code == 409
    released = client.post(f'{path}/approve', json={**review_fields, 'acceptOpenDecisions': True})
    assert released.status_code == 200, released.json
    result = client.post(f'{path}/import', json={'versionId': current['currentVersionId']})
    assert result.status_code == 200, result.json
    assert result.json['summary']['peopleCreated'] == len(data) + 2
    assert Athlete.query.filter_by(fis_code=partner['Fiscode']).one().accommodation_requirement == 'UNRESOLVED'
    manual = Athlete.query.filter_by(fis_code=solo['Fiscode']).one()
    assert manual.arrival_date.isoformat() == '2027-03-05'
    assert Athlete.query.filter_by(single_room_status='PENDING_APPROVAL').count()
    assert Athlete.query.filter_by(single_room_status='APPROVED_EXTRA').count() == 0
    assert ImportApproval.query.filter_by(decision='PENDING').count()
    from models import RoomBooking
    assert RoomBooking.query.count() == 0


def test_unimported_other_draft_cannot_supply_quota_and_unrelated_errors_do_not_block(owner):
    sb=rows('SB')
    for row in sb:row['Room_type']='Single'
    a=upload(owner,'SB',sb,room_data=sb)
    fs=rows('FS');shared=sb[2]
    for key in ('Firstname','Fiscode','Competitorid/Staff ID','Room_type'):fs[5][key]=shared[key]
    b=upload(owner,'FS',fs,room_data=fs)
    selected=select_submission(b,owner,a['session']['currentVersionId'])
    assert selected.status_code==200,selected.json
    assert {q['discipline'] for q in selected.json['preview']['quotaChecks']}=={'Snowboard Park & Pipe'}
    assert any(q['singleRoomsPending'] for q in selected.json['preview']['quotaChecks'])
    assert review({'session':selected.json},owner).status_code==409


def test_unrelated_invalid_other_draft_remains_open_after_individual_import(owner):
    a=upload(owner,'SB');bad=rows('FS');bad[0]['Arrival_date']='bad date'
    b=upload(owner,'FS',bad)
    selected=select_submission(b,owner,a['session']['currentVersionId'])
    assert selected.status_code==200,selected.json
    run({'session':selected.json},owner);assert Athlete.query.count()==4
    current=app.test_client().get(f"/api/import/sessions/{a['session']['id']}?eventId={owner.id}").json
    assert next(s for s in current['submissions'] if s['family']=='Freestyle')['status']=='DRAFT'


@pytest.mark.parametrize('conflict',[False,True])
def test_common_room_request_is_counted_once_or_conflicts(owner,conflict):
    sb=rows('SB');fs=shared_fs()
    upload(owner,'SB',sb,room_data=sb)
    room_rows=[dict(p) for p in fs]
    if conflict:room_rows[0]['Room_type']='Single'
    b=upload(owner,'FS',fs,room_data=room_rows)
    combined=compose(b,owner)
    if conflict:
        assert combined.status_code==409
        assert review(b,owner).status_code==409
        return
    assert combined.status_code==200,combined.json
    assert len(combined.json['preview']['people'])==10 and len(combined.json['preview']['rooms'])==10
    shared=next(r for r in combined.json['preview']['rooms'] if len(r['sourceRows'])==2)
    assert {r['version'] for r in shared['sourceRows']}=={1,2}
    run({'session':combined.json},owner);assert Athlete.query.count()==10


def test_unrelated_stale_tariff_command_in_other_draft_does_not_block(owner):
    run(upload(owner,'FS'),owner)
    draft=upload(owner,'FS');sid=draft['session']['id'];key=rows('FS')[0]['Fiscode']
    staged=app.test_client().patch(f'/api/import/sessions/{sid}/accommodation-rates/{key}?eventId={owner.id}',json={'accommodationRateCategory':'SPECIAL'})
    assert staged.status_code==200,staged.json
    person=Athlete.query.filter_by(fis_code=key).one();person.accommodation_rate_category='SPECIAL';person.accommodation_rate_source='MANUAL';db.session.commit()
    sb=upload(owner,'SB');run(sb,owner)
    assert Athlete.query.count()==11
    db.session.refresh(person);assert person.accommodation_rate_category=='SPECIAL'


def test_room_partner_aliases_use_existing_exact_parser_matches(owner):
    sb=rows('SB');fs=rows('FS')
    for i in (0,1):
        for key in ('Firstname','Fiscode','Competitorid/Staff ID'):fs[i][key]=sb[i][key]
        sb[i]['Shared_with_name']=f"Partial {sb[1-i]['Firstname']}"
        fs[i]['Shared_with_name']=f"{sb[1-i]['Firstname']} Partial"
    sb_rooms=[dict(p,**{'Shared with Name':p.get('Shared_with_name')}) for p in sb]
    fs_rooms=[dict(p,**{'Shared with Name':p.get('Shared_with_name')}) for p in fs]
    upload(owner,'SB',sb,room_data=sb_rooms);b=upload(owner,'FS',fs,room_data=fs_rooms)
    combined=compose(b,owner);assert combined.status_code==200,combined.json
    assert len(combined.json['preview']['people'])==9 and len(combined.json['preview']['rooms'])==8
    run({'session':combined.json},owner);assert Athlete.query.count()==9


def test_existing_mirrored_room_rows_keep_occupant_specific_dates(owner):
    sb=rows('SB')
    sb[1]['Arrival_date']='05.03.2027'
    for i in (0,1):sb[i]['Shared with Name']=f"Partial {sb[1-i]['Firstname']}"
    a=upload(owner,'SB',sb,room_data=sb)
    assert len(a['rooms'])==4
    run(a,owner);assert Athlete.query.count()==4


def test_legacy_imported_other_family_is_in_nation_total_without_reclassifying_history(owner):
    a=upload(owner,'SB');run(a,owner)
    session=db.session.get(ImportSession,int(a['session']['id']))
    old=json.loads(session.current_version.preview_json);old.pop('replacementScope')
    session.current_version.preview_json=json.dumps(old);db.session.commit()
    frozen=session.current_version.preview_json;before=snapshot(Athlete.query.all())
    b=upload(owner,'FS')
    assert len(b['session']['submissions'])==1
    assert b['session']['submissionTotal']=={'people':11,'athletes':7,'retainedPeople':4}
    run(b,owner)
    assert snapshot(Athlete.query.filter(Athlete.id.in_(before)).all())==before
    assert Athlete.query.count()==11
    assert db.session.get(type(session.current_version),int(a['session']['currentVersionId'])).preview_json==frozen


def test_changed_source_facts_invalidate_current_composed_review(owner):
    a=upload(owner,'SB');b=upload(owner,'FS');combined=compose(b,owner)
    assert review({'session':combined.json},owner).status_code==200
    from models import ImportSessionVersion
    source=db.session.get(ImportSessionVersion,int(a['session']['currentVersionId']))
    value=json.loads(source.preview_json);value['people'][0]['arrivalDate']='2027-03-05'
    source.preview_json=json.dumps(value);db.session.commit()  # Simulate out-of-band modification, not a supported write path.
    response=app.test_client().post(f"/api/import/sessions/{b['session']['id']}/import?eventId={owner.id}",json={'versionId':combined.json['currentVersionId']})
    assert response.status_code==409 and response.json['error']=='STALE_PREVIEW'
    assert Athlete.query.count()==0



def test_partial_reimport_preserves_forecasts_and_bookings_and_exposes_roster_changes(owner):
    initial=upload(owner,'SB');run(initial,owner);run(upload(owner,'FS'),owner)
    client=app.test_client()
    areas=client.get('/api/athletes/arrival-planning').json['rows']
    from models import AthleteArrivalForecast
    expected={}
    for row in areas:
        db.session.add(AthleteArrivalForecast(event_id=owner.id,nation_code=row['nationCode'],discipline=row['discipline'],gender=row['personalGender'],expected_total=1,roster_digest='historical',updated_by='tester',revision=1))
        expected[row['areaId']]=1
    db.session.commit()
    room=booking(Athlete.query.filter_by(function='Athlete').all()[:2])
    columns=lambda:({c.name:getattr(room,c.name) for c in room.__table__.columns},[(o.id,o.athlete_id) for o in room.occupants])
    before=columns()
    # Remove a non-booked FS athlete; SB import, room partners and bookings stay untouched.
    corrected=rows('FS')[1:]
    run(upload(owner,'FS',data=corrected),owner,True)
    current=client.get('/api/athletes/arrival-planning').json['rows']
    assert {r['areaId']:r['expectedTotal'] for r in current}==expected
    assert all(r['legacyForecastInactive'] and not r['usesVirtualPlanning'] for r in current)
    assert columns()==before


@pytest.mark.parametrize('limit',[1,3,4])
def test_nn_preview_uses_effective_partial_roster_and_preserves_foreign_forecast(owner,limit):
    from models import AthleteArrivalForecast
    housing_revision(owner,{'Snowboard Park & Pipe':limit,'Freeski Park & Pipe':limit})
    client=app.test_client()
    initial=upload(owner,'SB');run(initial,owner)
    sid=initial['session']['id']
    row=client.get(f'/api/import/sessions/{sid}').json['nnPlanning']['rows'][0]
    forecast=AthleteArrivalForecast(event_id=owner.id,nation_code=row['nationCode'],discipline=row['discipline'],gender=row['personalGender'],expected_total=1,roster_digest='historical',updated_by='tester',revision=1)
    db.session.add(forecast);db.session.commit();identity=forecast.id
    incoming=upload(owner,'FS')
    current=client.get(f'/api/import/sessions/{sid}').json
    areas=current['nnPlanning']['rows']
    assert sum(r['reportedCount'] for r in areas)==7  # 2 retained SB + 5 incoming FS.
    assert {r['discipline'] for r in areas}=={'Snowboard Park & Pipe','Freeski Park & Pipe'}
    assert next(r for r in areas if r['areaId']==row['areaId'])['expectedTotal']==1
    assert {r['discipline']:r['selectedCount'] for r in areas}=={'Snowboard Park & Pipe':min(2,limit),'Freeski Park & Pipe':min(5,limit)}
    run(incoming,owner)
    assert AthleteArrivalForecast.query.one().id==identity
    assert AthleteArrivalForecast.query.one().expected_total==1 and AthleteArrivalForecast.query.one().revision==1


def test_excel_analytics_combines_current_family_heads_only(owner):
    initial = upload(owner, 'SB')
    upload(owner, 'FS', session_id=initial['session']['id'])
    upload(owner, 'SB', data=rows('SB')[1:], session_id=initial['session']['id'])
    response = app.test_client().get('/api/analytics/import-demand')
    assert response.status_code == 200, response.json
    nation, = response.json
    assert nation['nation'] == 'ARG'
    assert not nation.get('conflict')
    expected = {row['Fiscode'] for row in rows('SB')[1:] + rows('FS')}
    assert {p['matchKey'] for p in nation['people']} == expected
    assert len(nation['people']) == len(expected)
    assert Athlete.query.count() == 0


def test_detail_reuses_same_read_context_without_changing_review(owner, monkeypatch):
    from imports.read_context import ImportReadContext

    first = upload(owner, 'SB')
    run(first, owner)
    retained = booking(Athlete.query.filter_by(function='Athlete').all()[:1])
    second = upload(owner, 'FS')
    composed = compose(second, owner)
    assert composed.status_code == 200, composed.json
    session_id = composed.json['id']
    session = db.session.get(ImportSession, int(session_id))
    saved = session.current_version.preview_json
    contexts = []
    initialize = ImportReadContext.__init__

    def count_context(context, event_id=None):
        contexts.append(event_id)
        initialize(context, event_id)

    monkeypatch.setattr(ImportReadContext, '__init__', count_context)
    response = app.test_client().get(f'/api/import/sessions/{session_id}')
    assert response.status_code == 200, response.json
    assert len(contexts) == 1
    for key in ('preview', 'submissionTotal', 'importControl', 'nationClarifications', 'nnPlanning'):
        assert response.json[key] == composed.json[key]
    assert session.current_version.preview_json == saved
    assert db.session.get(type(retained), retained.id) is not None


def test_compact_recheck_context_matches_workspace_and_rejects_stale_version(owner, monkeypatch):
    first = upload(owner, 'SB')
    upload(owner, 'FS')
    sid = first['session']['id']
    client = app.test_client()
    path = f'/api/import/sessions/{sid}'
    workspace = client.get(f'{path}?view=workspace').json

    def unexpected_workspace(*args, **kwargs):
        pytest.fail('Compact recheck context rebuilt the workspace')

    with monkeypatch.context() as patch:
        patch.setattr('app._current_session_payload', unexpected_workspace)
        context = client.get(f'{path}?view=recheck-context')
    assert context.status_code == 200
    assert context.json == {
        'status': workspace['status'], 'currentVersionId': workspace['currentVersionId'],
        'submissions': [{key: item[key] for key in ('family', 'versionId')} for item in workspace['submissions']],
        'preview': {'replacementScope': workspace['preview']['replacementScope']},
    }

    corrected = rows('FS')
    corrected[0]['Departure_date'] = '23.03.2027'
    newer = upload(owner, 'FS', corrected)
    response = client.post(f'{path}/recheck', json={'expectedVersionId': context.json['currentVersionId']})
    assert response.status_code == 409 and response.json['error'] == 'STALE_PREVIEW'
    current = client.get(f'{path}?view=recheck-context').json
    assert current['currentVersionId'] == newer['session']['currentVersionId']
    response = client.post(f'{path}/recheck', json={'expectedVersionId': current['currentVersionId'],
        'sourceVersionIds': [source['versionId'] for source in current['submissions']]})
    assert response.status_code == 200, response.json


def test_unchanged_joint_recheck_preserves_staged_tariff_and_stay_corrections(owner, monkeypatch):
    import excel_import

    sb, fs = rows('SB'), rows('FS')
    for row in sb + fs:
        row['Room_type'] = 'Double alone'
    upload(owner, 'SB', sb)
    second = upload(owner, 'FS', fs)
    current = compose(second, owner).json
    sid, key = current['id'], sb[0]['Fiscode']
    client = app.test_client()
    rate = client.patch(f'/api/import/sessions/{sid}/accommodation-rates/{key}', json={
        'accommodationRateCategory': 'SPECIAL', 'versionId': current['currentVersionId'],
        'planDigest': current['preview']['changePlan']['digest']})
    assert rate.status_code == 200, rate.json
    corrected = client.patch(f'/api/import/sessions/{sid}/accommodation-requirements/{key}', json={
        'operativeAccommodation': {'arrivalDate': '2027-03-05'}, 'versionId': rate.json['currentVersionId'],
        'planDigest': rate.json['preview']['changePlan']['digest']})
    assert corrected.status_code == 200, corrected.json
    before = corrected.json['preview']
    source_ids = before['submissionSources'].values()
    sources = {i: db.session.get(ImportSessionVersion, i).preview_json for i in source_ids}
    recalculate = excel_import.recalculate_fis_import_preview
    recalculations = []

    def count_recalculation(*args, **kwargs):
        recalculations.append(True)
        return recalculate(*args, **kwargs)

    with monkeypatch.context() as measured:
        measured.setattr(excel_import, 'recalculate_fis_import_preview', count_recalculation)
        repeated = client.post(f'/api/import/sessions/{sid}/recheck', json={
            'sourceVersionIds': [str(source_id) for source_id in source_ids],
            'expectedVersionId': corrected.json['currentVersionId'],
        })
    assert repeated.status_code == 200, repeated.json
    assert len(recalculations) == 1
    after = repeated.json['preview']
    for field in ('accommodationRateOverrides', 'operativeAccommodationOverrides'):
        assert key in before[field] and after[field] == before[field]
    person = next(p for p in after['people'] if p['matchKey'] == key)
    assert person['accommodationRateCategory'] == 'SPECIAL'
    assert person['arrivalDate'] == '2027-03-05'
    assert {i: db.session.get(ImportSessionVersion, i).preview_json for i in source_ids} == sources
    assert Athlete.query.count() == 0

    # A changed source digest must not silently replay the former draft command.
    fs[0]['Departure_date'] = '23.03.2027'
    changed = upload(owner, 'FS', fs)
    fresh = compose(changed, owner)
    assert fresh.status_code == 200, fresh.json
    for field in ('accommodationRateOverrides', 'operativeAccommodationOverrides'):
        assert key not in fresh.json['preview'].get(field, {})
    assert Athlete.query.count() == 0


@pytest.mark.parametrize('nation,field,new_value', [('SUI', 'Function', 'NSA Professional'), ('NZL', 'Arrival_date', '06.03.2027')])
def test_joint_conflict_reports_actual_source_values_without_unsafe_merge(owner, nation, field, new_value):
    sb, fs = rows('SB'), shared_fs()
    for row in sb + fs:
        row['Nationcode'] = nation
    if field == 'Function':
        sb[0]['Function'] = fs[0]['Function'] = 'NSA Coach'
        sb[0]['Fiscode'] = fs[0]['Fiscode'] = None
    fs[0][field] = new_value
    upload(owner, 'SB', sb)
    second = upload(owner, 'FS', fs)
    failed = compose(second, owner)
    assert failed.status_code == 409, failed.json
    assert failed.json['error'] == 'IMPORT_SHARED_PERSON_CONFLICT'
    details = failed.json['details']
    assert details['personName'] == 'SyntheticSB0 Partial'
    actual_field = {'Function': 'function', 'Arrival_date': 'arrivalDate'}[field]
    assert actual_field in details['fields']
    sources = {s['family']: s for s in details['sources']}
    assert set(sources) == {'Snowboard', 'Freestyle'}
    assert sources['Snowboard']['values'][actual_field] != sources['Freestyle']['values'][actual_field]
    assert details['nextAction'] and Athlete.query.count() == 0


@pytest.mark.parametrize("combined,snowboard_role", [
    (False, 'NSA Team Coach'), (True, 'NSA Team Coach'), (True, 'NSA Technician'),
])
def test_shared_official_function_and_stay_are_reviewed_separately(owner, combined, snowboard_role):
    from models import ImportSessionEvent

    sb, fs = rows('SB'), shared_fs()
    for row in sb + fs:
        row['Nationcode'] = 'NZL'
    sb[0].update(Function=snowboard_role, Arrival_date='02.03.2027', Fiscode=None)
    fs[0].update(Function='NSA Professional', Arrival_date='06.03.2027', Fiscode=None)
    workbooks = {}
    sb_upload = upload(owner, 'SB', sb, workbooks=workbooks)
    fs_upload = upload(owner, 'FS', fs, workbooks=workbooks)
    initial = compose(fs_upload, owner)
    assert initial.status_code == 200, initial.json
    sid = initial.json['id']
    src_ids = [sb_upload['session']['currentVersionId'], fs_upload['session']['currentVersionId']]
    originals = {int(i): db.session.get(ImportSessionVersion, int(i)).preview_json for i in src_ids}
    client = app.test_client()

    def official(payload):
        return next(row for row in payload['preview']['people'] if row.get('sharedOfficialReview'))

    def save(payload, field, origin, **kwargs):
        p = official(payload)
        return client.post(f'/api/import/sessions/{sid}/recheck', json={
            'sourceVersionIds': src_ids, 'versionId': payload['currentVersionId'],
            'planDigest': payload['preview']['changePlan']['digest'], 'reason': 'Reviewed fixture',
            'officialFieldReview': {'personKey': p['matchKey'], 'field': field, 'origin': origin,
                'fingerprint': p['sharedOfficialReview']['fields'][field]['fingerprint'], **kwargs},
        })

    assert not initial.json['preview']['isValid']
    assert review({'session': initial.json}, owner).status_code == 409
    invalid = save(initial.json, 'function', 'MANUAL', value='Athlete')
    assert invalid.status_code == 409 and invalid.json['error'] == 'OFFICIAL_FIELD_REVIEW_INVALID'
    if combined:
        p = official(initial.json)
        fields = p['sharedOfficialReview']['fields']
        commands = [dict(field=field, origin=origin, fingerprint=fields[field]['fingerprint'])
                    for field, origin in [('function', 'Snowboard'), ('stay', 'Freestyle')]]
        request = dict(sourceVersionIds=src_ids, versionId=initial.json['currentVersionId'],
                       planDigest=initial.json['preview']['changePlan']['digest'])
        url = f'/api/import/sessions/{sid}/recheck'
        invalid = client.post(url, json=dict(request, officialFieldReview=dict(personKey=p['matchKey'],
            fields=[commands[0], {**commands[1], 'fingerprint': 'stale'}])))
        assert invalid.status_code == 409
        assert ImportSessionEvent.query.filter_by(event_type='OFFICIAL_FIELD_REVIEW').count() == 0
        complete = client.post(url, json=dict(request, officialFieldReview=dict(personKey=p['matchKey'], fields=commands)))
    else:
        first = save(initial.json, 'function', 'Snowboard')
        assert first.status_code == 200, first.json
        assert official(first.json)['function'] == snowboard_role
        assert not first.json['preview']['isValid']
        assert official(first.json)['sharedOfficialReview']['fields']['stay']['decision'] is None
        assert save(initial.json, 'function', 'Freestyle').status_code == 409
        reopened = client.get(f'/api/import/sessions/{sid}').json
        assert official(reopened)['sharedOfficialReview']['fields']['function']['decision']['origin'] == 'Snowboard'
        complete = save(first.json, 'stay', 'Freestyle')
    assert complete.status_code == 200, complete.json
    assert not complete.json['preview']['errors'], complete.json['preview']['errors']
    p = official(complete.json)
    assert p['sharedOfficialReview']['fields']['stay']['decision']['value']['arrivalDate'] == '2027-03-06'
    assert p['function'] == snowboard_role
    assert {int(i): db.session.get(ImportSessionVersion, int(i)).preview_json for i in src_ids} == originals
    assert ImportSessionEvent.query.filter_by(event_type='OFFICIAL_FIELD_REVIEW').count() == 2
    imported = run({'session': complete.json}, owner)
    assert imported['summary']['peopleCreated'] == len(complete.json['preview']['people'])
    saved = Athlete.query.filter_by(competitor_id=p['competitorId']).one()
    assert saved.function == snowboard_role
    assert saved.arrival_date.isoformat() == '2027-03-06'
    assert len(saved.competitions) == 2
    repeated = compose(fs_upload, owner)
    assert repeated.status_code == 200 and not repeated.json['preview']['errors']
    assert ImportSessionEvent.query.filter_by(event_type='OFFICIAL_FIELD_REVIEW').count() == 2
    assert run({'session': repeated.json}, owner)['summary']['peopleCreated'] == 0
    fs[0]['Arrival_date'] = '07.03.2027'
    changed = compose(upload(owner, 'FS', fs), owner)
    assert changed.status_code == 200 and not changed.json['preview']['isValid']
    fields = official(changed.json)['sharedOfficialReview']['fields']
    assert fields['function']['decision']['value'] == snowboard_role
    assert fields['stay']['decision'] is None
    assert fields['stay']['previous']['value']['arrivalDate'] == '2027-03-06'
    assert review({'session': changed.json}, owner).status_code == 409
    assert saved.arrival_date.isoformat() == '2027-03-06'

    booking([saved])
    src_ids[:] = list(changed.json['preview']['submissionSources'].values())
    blocked = save(changed.json, 'stay', 'Snowboard')
    assert blocked.status_code == 409
    assert blocked.json['error'] in {'STALE_PREVIEW', 'OFFICIAL_FIELD_REVIEW_BLOCKED'}
    assert ImportSessionEvent.query.filter_by(event_type='OFFICIAL_FIELD_REVIEW').count() == 2
    assert saved.arrival_date.isoformat() == '2027-03-06'


def test_joint_official_role_and_arrival_outside_review_eligibility_explain_both_fields(owner):
    sb, fs = rows('SB'), shared_fs()
    for row in sb + fs:
        row['Nationcode'] = 'NZL'
    sb[0].update(Function='NSA Team Coach', Arrival_date='02.03.2027', Fiscode=None)
    fs[0].update(Function='NSA Medical', Arrival_date='06.03.2027', Fiscode=None)
    upload(owner, 'SB', sb)
    response = compose(upload(owner, 'FS', fs), owner)

    assert response.status_code == 409, response.json
    assert response.json['error'] == 'IMPORT_SHARED_PERSON_CONFLICT'
    details = response.json['details']
    assert {'function', 'arrivalDate'} <= set(details['fields'])
    sources = {source['family']: source['values'] for source in details['sources']}
    assert sources['Snowboard'] == {'function': 'NSA Team Coach', 'arrivalDate': 'Tue, 02 Mar 2027 00:00:00 GMT'}
    assert sources['Freestyle'] == {'function': 'NSA Medical', 'arrivalDate': 'Sat, 06 Mar 2027 00:00:00 GMT'}
    assert 'getrennt' in details['nextAction']
    assert Athlete.query.count() == 0



def test_joint_duplicate_withholds_only_that_identity_and_preserves_booking(owner):
    from models import RoomBooking

    fs = rows('FS')
    fs += [{**fs[0], 'Firstname': f'Official{i}', 'Fiscode': str(9100000+i),
            'Competitorid/Staff ID': f'official-{i}'} for i in range(88)]
    for row in fs:
        row.update(Function='NSA Coach', Room_type='No room')
    fs[0]['Room_type'] = 'Double shared'
    for row in fs[1:5]:
        row['Room_type'] = 'Double shared'
    sb = [{**{key: value for key, value in row.items() if key != CODES['FS']},
           CODES['SB']: 'YES', 'Room_type': 'No room'} for row in fs[1:5]]
    original = upload(owner, 'FS', fs[:1])
    run(original, owner)
    existing = Athlete.query.filter_by(fis_code=fs[0]['Fiscode']).one()
    protected_id = existing.id
    booking_id = booking([existing]).id
    conflict = {**fs[0], 'Firstname': 'Different source name'}
    upload(owner, 'FS', [*fs, conflict])
    incoming = upload(owner, 'SB', sb)
    joint = compose(incoming, owner)
    assert joint.status_code == 200, joint.json
    preview = joint.json['preview']
    assert not preview['errors'], preview['errors']
    assert len(preview['people']) == 94
    assert sum(person['accommodationRequirement'] == 'UNRESOLVED' for person in preview['people']) == 4
    assert len(preview['withheldPeople']) == 1
    assert preview['withheldPeople'][0]['person']['fisCode'] == fs[0]['Fiscode']
    assert preview['changePlan']['people']['withheld'] == preview['withheldPeople']
    assert preview['changePlan']['people']['remove'] == []
    assert run({'session': joint.json}, owner)['summary']['peopleCreated'] == 94
    assert Athlete.query.count() == 95
    assert db.session.get(Athlete, protected_id).firstname == fs[0]['Firstname']
    assert db.session.get(RoomBooking, booking_id) is not None
    repeated = compose(incoming, owner)
    assert repeated.status_code == 200, repeated.json
    assert run({'session': repeated.json}, owner)['summary']['peopleCreated'] == 0
    upload(owner, 'FS', fs)
    corrected = compose(incoming, owner)
    assert corrected.status_code == 200 and not corrected.json['preview'].get('withheldPeople'), corrected.json
    assert run({'session': corrected.json}, owner)['summary']['peopleCreated'] == 0
    assert Athlete.query.count() == 95
    assert db.session.get(RoomBooking, booking_id) is not None


def test_official_function_and_stay_saved_together_with_email_reason(owner):
    from models import AuditEvent

    source = {**rows('FS')[2], 'Function': 'NSA Coach'}
    single = upload(owner, 'FS', [source])
    run(single, owner)
    athlete = Athlete.query.one()
    athlete_id = athlete.id
    api = app.test_client()
    url = f'/api/athletes/{athlete_id}'
    change = {'officialFunction': 'NSA Team Coach', 'expectedOfficialFunction': 'NSA Coach',
              'arrivalDate': '2027-03-05', 'operativeReason': 'Nation hat per E-Mail bestätigt.'}
    invalid = api.patch(url, json={**change, 'departureDate': '2027-03-03'})
    assert invalid.status_code == 400
    assert db.session.get(Athlete, athlete_id).function == 'NSA Coach'
    saved = api.patch(url, json=change)
    assert saved.status_code == 200, saved.json
    assert saved.json['function'] == 'NSA Team Coach'
    assert saved.json['arrivalDate'] == '2027-03-05'
    audit = next(json.loads(record.changes_json) for record in AuditEvent.query.filter_by(entity_id=str(athlete_id))
                 if record.changes_json and 'operativeAccommodation' in json.loads(record.changes_json))
    assert audit['reason'] == change['operativeReason']
    assert audit['operativeAccommodation']['officialFunction']['source'] == 'MANUAL'
    repeated = upload(owner, 'FS', [source])
    assert run(repeated, owner)['summary']['peopleCreated'] == 0
    assert db.session.get(Athlete, athlete_id).function == 'NSA Team Coach'
    assert db.session.get(Athlete, athlete_id).arrival_date.isoformat() == '2027-03-05'


def test_partner_review_allows_import_and_identical_reimport(owner):
    sb, fs = rows('SB'), shared_fs()
    for data, wish in [(sb, 'Partner One'), (fs, 'Partner Two')]:
        data[0].update(Shared_with_name=wish, Arrival_date=None, Departure_date=None)
    workbooks = {}
    upload(owner, 'SB', sb, workbooks=workbooks)
    draft = upload(owner, 'FS', fs, workbooks=workbooks)
    combined = compose(draft, owner)
    assert combined.status_code == 200, combined.json
    preview = combined.json['preview']
    assert any(e.get('details', {}).get('conflictKind') == 'PARTNER_WISH' for e in preview['errors'])
    sid = combined.json['id']
    client = app.test_client()
    path = f'/api/import/sessions/{sid}'
    key = sb[0]['Fiscode']
    response = client.patch(f'{path}/accommodation-requirements/{key}', json={
        'operativeAccommodation': {'sharedWithName': ''},
        'versionId': combined.json['currentVersionId'], 'planDigest': preview['changePlan']['digest'],
    })
    assert response.status_code == 200, response.json
    checked = client.post(f'{path}/recheck', json={'sourceVersionIds': list(preview['submissionSources'].values())})
    assert checked.status_code == 200, checked.json
    assert not checked.json['preview']['errors'], checked.json['preview']['errors']
    assert any(w['code'] == 'ROOM_PARTNER_REVIEW_OPEN' for w in checked.json['preview']['warnings'])
    run({'session': checked.json}, owner)
    assert Athlete.query.count() == 10
    person = Athlete.query.filter_by(fis_code=key).one()
    assert person.shared_with_name is None and person.arrival_date is None
    booked = booking([person])
    booked_id = booked.id
    upload(owner, 'SB', workbooks=workbooks)
    draft = upload(owner, 'FS', workbooks=workbooks)
    combined = compose(draft, owner)
    assert combined.status_code == 200, combined.json
    assert not combined.json['preview']['errors'], combined.json['preview']['errors']
    run({'session': combined.json}, owner)
    assert person.shared_with_name is None
    assert db.session.get(type(booked), booked_id) is not None
    assert {occupant.athlete_id for occupant in booked.occupants} == {person.id}


def test_correct_missing_dates_and_partner_wish_before_import(owner):
    sb = rows('SB')
    sb[0].update(Arrival_date=None, Departure_date=None, Shared_with_name='Unclear')
    draft = upload(owner, 'SB', sb)
    sid = draft['session']['id']
    client = app.test_client()
    path = f'/api/import/sessions/{sid}'
    preview = client.get(path).json['preview']
    corrected = client.patch(f"{path}/accommodation-requirements/{sb[0]['Fiscode']}", json={
        'operativeAccommodation': {'arrivalDate': '2027-03-05', 'departureDate': '2027-03-10',
                                   'sharedWithName': f"Partial, {sb[1]['Firstname']}"},
        'versionId': draft['session']['currentVersionId'], 'planDigest': preview['changePlan']['digest'],
    })
    assert corrected.status_code == 200, corrected.json
    checked = client.post(f'{path}/recheck', json={})
    assert checked.status_code == 200, checked.json
    run({'session': checked.json}, owner)
    person = Athlete.query.filter_by(fis_code=sb[0]['Fiscode']).one()
    assert person.arrival_date.isoformat() == '2027-03-05'
    assert person.departure_date.isoformat() == '2027-03-10'
    assert person.shared_with_name == f"Partial, {sb[1]['Firstname']}"
    assert Athlete.query.count() == len(sb)


def test_forecast_replays_full_and_partial_imports_with_only_effective_source_versions(owner, monkeypatch):
    from types import SimpleNamespace
    import arrival_planning
    from models import Competition, ImportSessionEvent

    workflow = ImportSession(event_id=owner.id, nation='ARG', status='IMPORTED')
    db.session.add(workflow)
    db.session.flush()
    fs_id = Competition.query.filter_by(import_code=CODES['FS']).one().id

    def version(number, preview, *, imported=False):
        row = ImportSessionVersion(session_id=workflow.id, version=number, preview_json=json.dumps(preview), uploaded_by='test')
        db.session.add(row)
        db.session.flush()
        if imported:
            db.session.add(ImportSessionEvent(session_id=workflow.id, version_id=row.id,
                                              event_type='IMPORTED', title='Imported', username='test'))
        return row

    version(1, {'replacementScope': {'kind': 'FULL_NATION'},
                'people': [{'matchKey': 'full-fs', 'competitionIds': [fs_id]}]}, imported=True)
    old_source = version(2, {'people': [{'matchKey': 'old-sb'}]})
    scope = {'kind': 'SPORT_FAMILY', 'family': 'Snowboard'}
    version(3, {'replacementScope': scope, 'submissionSources': {'Snowboard': old_source.id}}, imported=True)
    current_source = version(4, {'people': [{'matchKey': 'current-sb'}]})
    version(5, {'replacementScope': scope, 'submissionSources': {'Snowboard': current_source.id}}, imported=True)
    version(6, {'replacementScope': scope, 'people': [{'matchKey': 'unimported-sb'}]})
    db.session.commit()

    decoded = []
    def track(raw):
        decoded.append(raw)
        return json.loads(raw)

    monkeypatch.setattr(arrival_planning, 'json', SimpleNamespace(loads=track))
    assert [row['matchKey'] for row in arrival_planning.imported_entry_rows('ARG')] == ['full-fs', 'current-sb']
    assert old_source.preview_json not in decoded
