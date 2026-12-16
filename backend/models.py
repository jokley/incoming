from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import MetaData, case, func, select
from sqlalchemy.ext.hybrid import hybrid_property
from datetime import datetime
import json
from accommodation_rates import rate_projection
from accommodation_requirements import requirement_projection
from competitions import quota_disciplines

NAMING_CONVENTION = {
    'ix': 'ix_%(table_name)s_%(column_0_name)s',
    'uq': 'uq_%(table_name)s_%(column_0_name)s',
    'ck': 'ck_%(table_name)s_%(constraint_name)s',
    'fk': 'fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s',
    'pk': 'pk_%(table_name)s',
}


# Constraint names are part of the migration API and must remain deterministic.
db = SQLAlchemy(metadata=MetaData(naming_convention=NAMING_CONVENTION))


class AuditEvent(db.Model):
    """Append-only, user-facing record of a completed business event."""
    __tablename__ = 'audit_event'

    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)
    username = db.Column(db.String(100), nullable=False, index=True)
    display_name = db.Column(db.String(200))
    email = db.Column(db.String(200))
    groups_json = db.Column(db.Text, nullable=False, default='[]')
    action = db.Column(db.String(20), nullable=False, index=True)
    entity_type = db.Column(db.String(100), nullable=False, index=True)
    entity_id = db.Column(db.String(100), index=True)
    request_id = db.Column(db.String(36), nullable=False, index=True)
    method = db.Column(db.String(10), nullable=False)
    path = db.Column(db.String(500), nullable=False)
    changes_json = db.Column(db.Text)
    activity = db.Column(db.String(200))
    category = db.Column(db.String(50))
    entity_label = db.Column(db.String(300))
    details_json = db.Column(db.Text)
    entity_refs_json = db.Column(db.Text, nullable=False, default='{}')

    def to_dict(self):
        return {
            'id': str(self.id),
            'createdAt': self.created_at.isoformat() + 'Z' if self.created_at else None,
            'username': self.username,
            'displayName': self.display_name,
            'email': self.email,
            'groups': json.loads(self.groups_json or '[]'),
            'action': self.action,
            'entityType': self.entity_type,
            'entityId': self.entity_id,
            'requestId': self.request_id,
            'method': self.method,
            'path': self.path,
            'changes': json.loads(self.changes_json) if self.changes_json else None,
            'activity': self.activity,
            'category': self.category,
            'entityLabel': self.entity_label,
            'details': json.loads(self.details_json or '[]'),
            'entityRefs': json.loads(self.entity_refs_json or '{}'),
        }

class ImportRun(db.Model):
    """Tracks the latest import timestamps for change detection"""
    __tablename__ = 'import_run'
    event_id = db.Column(db.Integer, db.ForeignKey('championship_event.id', ondelete='RESTRICT'), nullable=True, index=True)

    id = db.Column(db.Integer, primary_key=True)
    import_type = db.Column(db.String(50), nullable=False)  # athletes | roomlist
    started_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    finished_at = db.Column(db.DateTime)

    def to_dict(self):
        return {
            'id': str(self.id),
            'importType': self.import_type,
            'startedAt': self.started_at.isoformat() if self.started_at else None,
            'finishedAt': self.finished_at.isoformat() if self.finished_at else None,
        }


IMPORT_SESSION_STATUSES = (
    'DRAFT', 'TECHNICALLY_REVIEWED', 'PROFESSIONALLY_REVIEWED',
    'WAITING_FOR_NATION', 'NEW_LIST_RECEIVED', 'RECHECK_REQUIRED',
    'EXCEPTION_APPROVED', 'APPROVED', 'IMPORTED', 'ERROR',
    # Kept for records created by the first iteration of the Import Center.
    'PREVIEW_CREATED', 'READY_FOR_IMPORT', 'NATION_CLARIFICATION', 'REPLACED', 'ARCHIVED',
)

SINGLE_ROOM_STATUSES = ('NONE', 'IN_QUOTA', 'APPROVED_EXTRA', 'PENDING_APPROVAL')


class ImportSession(db.Model):
    """Long-lived workflow for one nation; uploads are immutable versions."""
    __tablename__ = 'import_session'
    event_id = db.Column(db.Integer, db.ForeignKey('championship_event.id', ondelete='RESTRICT'), nullable=False, index=True)

    id = db.Column(db.Integer, primary_key=True)
    nation = db.Column(db.String(10), nullable=False, index=True)
    __table_args__ = (db.UniqueConstraint('event_id', 'nation', name='uq_import_session_event_nation'),)
    discipline = db.Column(db.String(100))
    status = db.Column(db.String(30), nullable=False, default='DRAFT', index=True)
    # Break the session/version DDL cycle on PostgreSQL. SQLAlchemy keeps this
    current_version_id = db.Column(
        db.Integer,
        db.ForeignKey('import_session_version.id', use_alter=True),
    )
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    approved_at = db.Column(db.DateTime)
    approved_by = db.Column(db.String(100))
    imported_at = db.Column(db.DateTime)
    archived_at = db.Column(db.DateTime)
    replaced_by_id = db.Column(db.Integer, db.ForeignKey('import_session.id'))
    error_message = db.Column(db.Text)

    approvals = db.relationship('ImportApproval', backref='session', lazy=True,
                                cascade='all, delete-orphan')
    versions = db.relationship('ImportSessionVersion', back_populates='session', lazy=True,
                               foreign_keys='ImportSessionVersion.session_id',
                               cascade='all, delete-orphan', order_by='ImportSessionVersion.version')
    current_version = db.relationship('ImportSessionVersion', foreign_keys=[current_version_id],
                                      post_update=True)
    history = db.relationship('ImportSessionEvent', backref='session', lazy=True,
                              cascade='all, delete-orphan', order_by='ImportSessionEvent.created_at')

    def next_version_number(self):
        latest = (db.session.query(db.func.max(ImportSessionVersion.version))
                  .filter_by(session_id=self.id).scalar() or 0)
        return latest + 1

    @property
    def current_approvals(self):
        """Decision records belonging to the immutable current import version."""
        if not self.current_version_id:
            return []
        superseded_ids = {
            event.approval_id for event in self.history
            if event.event_type == 'QUOTA_DECISION_REVISED_FROM' and event.approval_id
        }
        return [item for item in self.approvals
                if item.version_id == self.current_version_id and item.id not in superseded_ids
                and item.approval_type != 'QUOTA_OFFICIALS_EXCEEDED'
                and not item.description.startswith('Officials überschritten')]

    def to_dict(self, include_preview=False, *, read_context=None, include_history=True):
        current = self.current_version
        preview = json.loads(current.preview_json) if current and current.preview_json else None
        latest_upload = current.created_at if current else self.created_at
        result = {
            'id': str(self.id), 'nation': self.nation, 'discipline': self.discipline,
            # Kept as a derived field for API compatibility; it is never stored on the session.
            'version': current.version if current else 0, 'status': self.status,
            'currentVersionId': str(current.id) if current else None,
            'currentVersion': current.to_dict(preview=preview) if current else None,
            'uploadedBy': current.uploaded_by if current else '',
            'uploadedAt': latest_upload.isoformat() + 'Z',
            'approvedAt': self.approved_at.isoformat() + 'Z' if self.approved_at else None,
            'approvedBy': self.approved_by, 'importedAt': self.imported_at.isoformat() + 'Z' if self.imported_at else None,
            'errorMessage': self.error_message,
            'errors': len((preview or {}).get('errors', [])),
            'warnings': len((preview or {}).get('warnings', [])),
            'approvals': [approval.to_dict() for approval in self.current_approvals],
            'versions': ([version.to_dict() for version in self.versions] if include_history else
                         [{'id': str(version.id), 'version': version.version} for version in self.versions]),
            'history': [event.to_dict() for event in self.history] if include_history else [],
        }
        heads = None
        if include_preview:
            result['preview'] = preview
            from imports.workflow import submission_heads, merge_submission_previews
            from imports.event_context import ImportValidationError
            heads=submission_heads(self)
            if heads:
                try:
                    from imports.read_context import ImportReadContext
                    from imports.identity import _find_existing_athlete
                    from competitions import competition_athlete_family
                    context=read_context or ImportReadContext(self.event_id)
                    combined=merge_submission_previews(list(heads.values()),read_context=context,copy_result=False)
                    people=combined['people']
                    matched={a.id for p in people if (a:=_find_existing_athlete(p,context.athlete_maps))}
                    retained=[a for a in context.athletes if a.nation_code==self.nation and a.id not in matched
                        and (not a.competitions or any(competition_athlete_family(c) not in heads for c in a.competitions))]
                    result['submissionTotal']={'people':len(people)+len(retained),
                        'athletes':sum((p.get('function') or '').lower()=='athlete' for p in people)+sum((a.function or '').lower()=='athlete' for a in retained),
                        **({'retainedPeople':len(retained)} if retained else {})}
                except ImportValidationError as exc:
                    result['submissionTotal']={'people':None,'conflict':str(exc)}
        from imports.workflow import submission_summary
        result['submissions'] = submission_summary(self, heads=heads)
        return result


class ImportSessionVersion(db.Model):
    """Immutable result of one pair of files received for a session."""
    __tablename__ = 'import_session_version'
    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey('import_session.id'), nullable=False, index=True)
    version = db.Column(db.Integer, nullable=False)
    preview_token = db.Column(db.String(64))
    preview_json = db.Column(db.Text)
    entries_filename = db.Column(db.String(255))
    room_filename = db.Column(db.String(255))
    source_hash = db.Column(db.String(64), index=True)
    uploaded_by = db.Column(db.String(100), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    __table_args__ = (db.UniqueConstraint('session_id', 'version', name='uq_import_session_version'),)
    session = db.relationship('ImportSession', back_populates='versions', foreign_keys=[session_id])

    def to_dict(self, *, preview=None):
        if preview is None:
            preview = json.loads(self.preview_json) if self.preview_json else {}
        return {'id': str(self.id), 'version': self.version, 'uploadedBy': self.uploaded_by,
                'entriesFile': self.entries_filename, 'roomFile': self.room_filename,
                'sourceHash': self.source_hash,
                'uploadedAt': self.created_at.isoformat() + 'Z',
                'errors': len(preview.get('errors', [])), 'warnings': len(preview.get('warnings', []))}


class ImportSessionEvent(db.Model):
    """Append-only, user-visible workflow history."""
    __tablename__ = 'import_session_event'
    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey('import_session.id'), nullable=False, index=True)
    version_id = db.Column(db.Integer, db.ForeignKey('import_session_version.id'), index=True)
    approval_id = db.Column(db.Integer, db.ForeignKey('import_approval.id'), index=True)
    event_type = db.Column(db.String(50), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    username = db.Column(db.String(100), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self):
        from import_control import clarification_document
        document = clarification_document(self)
        description = document['comment'] if document else self.description
        if self.event_type=='OFFICIAL_SOURCE_LINK':
            try:
                linked=json.loads(self.description or '{}')
                if linked.get('format')=='incoming.official-source-link':
                    description=' / '.join(f"{i.get('firstname','')} {i.get('lastname','')} · {i['family']} · Staff-ID {i['staffId']} · Quellzeile {i.get('row','—')}" for i in linked['identities'])+' · Identität ausdrücklich bestätigt; Unterkunft und Genehmigungen separat.'
            except (TypeError,ValueError,KeyError):pass

        if self.event_type == 'OFFICIAL_FIELD_REVIEW':
            decision = json.loads(self.description)
            field = 'Funktion' if decision['field'] == 'function' else 'Aufenthalt'
            value = decision['value']
            if isinstance(value, dict):
                value = f"{value['arrivalDate']} – {value['departureDate']}"
            revisions = ', '.join(f"{source['family']} #{source['versionId']}" for source in decision['sources'])
            description = f"{decision['personKey']} · {field} · {value} · {decision['origin']} · {revisions}"
            if decision.get('reason'):
                description += f" · {decision['reason']}"

        if document:
            subject = document.get('subject') or {}
            names = ', '.join(subject.get('people') or [])
            stay = (subject.get('facts') or {}).get('stay')
            if stay:
                description = f"Aufenthalt {stay.get('arrivalDate') or '—'} – {stay.get('departureDate') or '—'}; Fenster {stay.get('allowedStart') or '—'} – {stay.get('allowedEnd') or '—'} · {description}"
            rooms = (subject.get('facts') or {}).get('rooms') or []
            if rooms:
                description = '; '.join(f"{r.get('roomType') or 'Zimmer'}: {r.get('person1Name') or '—'} / {r.get('person2Name') or r.get('sharedWithRawName') or 'Partner fehlt'}" for r in rooms) + ' · ' + description
            if names:
                description = names + ' · ' + description
        if document and document.get('contactMethod'):
            method = {'EMAIL':'E-Mail', 'PHONE':'Telefon', 'OTHER':'Sonstiges'}.get(document['contactMethod'], document['contactMethod'])
            description = f"{method} · {document['contactDate']} · {description}"
        return {'id': str(self.id), 'versionId': str(self.version_id) if self.version_id else None,
                'decisionId': str(self.approval_id) if self.approval_id else None,
                'type': self.event_type, 'title': self.title,
                'description': description, 'user': self.username,
                'timestamp': self.created_at.isoformat() + 'Z'}


class ImportApproval(db.Model):
    """Decision record prepared for quota and other exceptional approvals."""
    __tablename__ = 'import_approval'

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey('import_session.id'), nullable=False, index=True)
    version_id = db.Column(db.Integer, db.ForeignKey('import_session_version.id'), index=True)
    nation = db.Column(db.String(10), nullable=False)
    approval_type = db.Column(db.String(50), nullable=False)
    description = db.Column(db.Text, nullable=False)
    decision = db.Column(db.String(30), nullable=False)
    comment = db.Column(db.Text)
    approval_method = db.Column(db.String(20))
    approval_by = db.Column(db.String(200))
    approval_date = db.Column(db.DateTime)
    contact_subject = db.Column(db.String(300))
    cost_coverage = db.Column(db.String(300))
    deadline_at = db.Column(db.DateTime)
    approved_person_keys_json = db.Column(db.Text)
    quota_details_json = db.Column(db.Text)
    username = db.Column(db.String(100), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self):
        # API-only aliases preserve the frozen decision JSON.
        details = json.loads(self.quota_details_json or '{}')
        if 'singleRoomCandidates' in details or 'singleRoomsAllowed' in details:
            details.update(decisionKind='SINGLE_ROOM',
                ezRequested=details.get('singleRoomsRequested', details.get('importedSingleRooms')),
                ezEntitlement=details.get('singleRoomsAllowed'), ezExcess=details.get('excessCount'),
                officialsBasis=details.get('officialQuota'), officialsReported=details.get('importedOfficials'))
        return {'id': str(self.id), 'sessionId': str(self.session_id), 'nation': self.nation,
                'type': self.approval_type, 'description': self.description,
                'decision': self.decision, 'comment': self.comment, 'user': self.username,
                'approvalType': self.approval_type if self.decision == 'APPROVED' else None,
                'approvalMethod': self.approval_method, 'approvalBy': self.approval_by,
                'approvalDate': self.approval_date.isoformat() + 'Z' if self.approval_date else None,
                'contactSubject': self.contact_subject,
                'costCoverage': self.cost_coverage,
                'deadlineAt': self.deadline_at.isoformat() + 'Z' if self.deadline_at else None,
                'approvedPersonKeys': json.loads(self.approved_person_keys_json or '[]'),
                'quotaDetails': details,
                'timestamp': self.created_at.isoformat() + 'Z'}

class RoomType(db.Model):
    """Zimmertyp - definiert MaxPersonen pro Zimmertyp"""
    __tablename__ = 'room_type'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, unique=True)  # z.B. "DZ / DU"
    max_persons = db.Column(db.Integer, nullable=False)  # z.B. 2
    apartment_layout = db.Column(db.JSON)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def bedroom_capacity(self, index):
        bedrooms = (self.apartment_layout or {}).get('bedrooms', [])
        return bedrooms[index - 1] if type(index) is int and 1 <= index <= len(bedrooms) else None

    def to_dict(self):
        return {
            'id': str(self.id),
            'name': self.name,
            'maxPersons': self.max_persons,
            'apartmentLayout': self.apartment_layout
        }


class Hotel(db.Model):
    """Hotel mit Zimmerkontingenten für bestimmte Zeiträume"""
    __tablename__ = 'hotel'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    accommodation_type = db.Column(db.String(10), nullable=False, default='STANDARD', server_default='STANDARD')
    __table_args__ = (db.CheckConstraint("accommodation_type IN ('STANDARD', 'EXTERNAL')", name='hotel_accommodation_type'),)
    location = db.Column(db.String(100))  # Ort
    region = db.Column(db.String(100))  # Region
    contact_person = db.Column(db.String(150))
    email = db.Column(db.String(254))
    phone = db.Column(db.String(50))
    comment = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Relationships
    room_inventories = db.relationship('HotelRoomInventory', backref='hotel', lazy=True, cascade='all, delete-orphan')

    def to_dict(self):
        return {
            'id': str(self.id),
            'name': self.name,
            'accommodationType': self.accommodation_type,
            'location': self.location,
            'region': self.region,
            'contactPerson': self.contact_person,
            'email': self.email,
            'phone': self.phone,
            'comment': self.comment,
            'roomInventories': [inv.to_dict() for inv in self.room_inventories]
        }


class HotelRoomInventory(db.Model):
    """Verfügbare Zimmer pro Hotel, Zimmertyp und Zeitraum"""
    __tablename__ = 'hotel_room_inventory'
    event_id = db.Column(db.Integer, db.ForeignKey('championship_event.id', ondelete='RESTRICT'), nullable=False, index=True)

    id = db.Column(db.Integer, primary_key=True)
    hotel_id = db.Column(db.Integer, db.ForeignKey('hotel.id'), nullable=False)
    room_type_id = db.Column(db.Integer, db.ForeignKey('room_type.id'), nullable=False)
    available_from = db.Column(db.Date, nullable=False)
    available_until = db.Column(db.Date, nullable=False)
    room_count = db.Column(db.Integer, nullable=False)  # Anzahl Zimmer
    has_half_board = db.Column(db.Boolean, default=False)  # HP
    has_sr = db.Column(db.Boolean, default=False)  # SR
    comment = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Relationships
    room_type = db.relationship('RoomType', backref='hotel_inventories')

    def to_dict(self):
        from accommodation_scope import validate_serialized_ownership
        validate_serialized_ownership(self)
        return {
            'id': str(self.id),
            'hotelId': str(self.hotel_id),
            'roomType': self.room_type.to_dict(),
            'availableFrom': self.available_from.isoformat(),
            'availableUntil': self.available_until.isoformat(),
            'roomCount': self.room_count,
            'hasHalfBoard': self.has_half_board,
            'hasSR': self.has_sr,
            'comment': self.comment
        }


class AccommodationEvent(db.Model):
    """Events/Disziplinen mit Bedarf an Zimmern"""
    __tablename__ = 'event'
    championship_event_id = db.Column(db.Integer, db.ForeignKey('championship_event.id', ondelete='RESTRICT'), nullable=False, index=True)

    __table_args__ = (db.UniqueConstraint('id','championship_event_id',name='uq_accommodation_event_owner_identity'),)
    id = db.Column(db.Integer, primary_key=True)
    discipline = db.Column(db.String(100), nullable=False)  # Big Air, Moguls, etc.
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    person_demand = db.Column(db.Integer, nullable=False, default=0)
    single_room_percentage = db.Column(db.Integer, nullable=False, default=50)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Relationships
    room_demands = db.relationship('EventRoomDemand', backref='event', lazy=True, cascade='all, delete-orphan')

    def to_dict(self):
        from accommodation_scope import validate_serialized_ownership
        validate_serialized_ownership(self)
        return {
            'id': str(self.id),
            'discipline': self.discipline,
            'startDate': self.start_date.isoformat(),
            'endDate': self.end_date.isoformat(),
            'personDemand': self.person_demand,
            'singleRoomPercentage': self.single_room_percentage,
            'roomDemands': [demand.to_dict() for demand in self.room_demands]
        }


class EventRoomDemand(db.Model):
    """Bedarf an Zimmern pro Event und Zimmertyp"""
    __tablename__ = 'event_room_demand'

    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey('event.id'), nullable=False)
    room_type_id = db.Column(db.Integer, db.ForeignKey('room_type.id'), nullable=False)
    room_count = db.Column(db.Integer, nullable=False)  # Benötigte Zimmer
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Relationships
    room_type = db.relationship('RoomType', backref='event_demands')

    def to_dict(self):
        from accommodation_scope import validate_serialized_ownership
        validate_serialized_ownership(self)
        return {
            'id': str(self.id),
            'eventId': str(self.event_id),
            'roomType': self.room_type.to_dict(),
            'roomCount': self.room_count
        }


class AthleteCompetition(db.Model):
    """Membership only: accommodation facts intentionally remain on Athlete."""
    __tablename__ = 'athlete_competition'
    athlete_id = db.Column(db.Integer, db.ForeignKey('athlete.id', ondelete='CASCADE'), primary_key=True)
    competition_id = db.Column(db.Integer, db.ForeignKey('competition.id', ondelete='CASCADE'), primary_key=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class Competition(db.Model):
    """Centrally defined competition represented by one official import column."""
    __tablename__ = 'competition'
    id = db.Column(db.Integer, primary_key=True)
    import_code = db.Column(db.String(50), nullable=False, unique=True, index=True)
    code = db.Column(db.String(30), nullable=False, unique=True)
    name = db.Column(db.String(120), nullable=False)
    display_name = db.Column(db.String(120), nullable=False)
    sport = db.Column(db.String(80), nullable=False, index=True)
    gender = db.Column(db.String(10), nullable=False)
    team_competition = db.Column(db.Boolean, nullable=False, default=False)
    quota_discipline = db.Column(db.String(120), nullable=False, index=True)
    active = db.Column(db.Boolean, nullable=False, default=True)
    athletes = db.relationship('Athlete', secondary='athlete_competition', back_populates='competitions')
    event_mappings = db.relationship('EventCompetition', back_populates='competition', cascade='all, delete-orphan')

    @property
    def top_level_discipline(self):
        """Higher-level athlete admission discipline, derived from the mapping."""
        from competitions import competition_athlete_family
        return competition_athlete_family(self)

    def to_dict(self):
        return {
            'id': str(self.id), 'importCode': self.import_code, 'code': self.code,
            'name': self.name, 'displayName': self.display_name,
            'sport': self.sport, 'gender': self.gender,
            'quotaDiscipline': self.quota_discipline,
            'teamCompetition': self.team_competition, 'active': self.active,
        }


class Event(db.Model):
    """Existing championship owner with draft/fixed event quota policy."""
    __tablename__ = 'championship_event'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(160), nullable=False, unique=True)
    year = db.Column(db.Integer)
    active = db.Column(db.Boolean, nullable=False, default=True)
    fis_event_id = db.Column(db.String(50))
    sector_code = db.Column(db.String(50))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    is_world_championship = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    quota_rules_json = db.Column(db.Text)
    quota_rules_revision = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    quota_rules_fixed_at = db.Column(db.DateTime)
    quota_rules_fixed_by = db.Column(db.String(100))
    world_champion_list_json = db.Column(db.Text)
    competition_mappings = db.relationship('EventCompetition', back_populates='event', cascade='all, delete-orphan')

    def to_dict(self, include_mappings=False):
        from quota_rules import rule_projection
        result = {'id': str(self.id), 'name': self.name, 'year': self.year,
                  'active': self.active, 'fisEventId': self.fis_event_id,
                  'sectorCode': self.sector_code, 'isWorldChampionship': self.is_world_championship,
                  'quotaRules': rule_projection(self)}
        if include_mappings:
            periods = {period.id:period for period in AccommodationEvent.query.filter_by(championship_event_id=self.id).order_by(AccommodationEvent.start_date,AccommodationEvent.id)}
            result['planningPeriods'] = [dict(id=str(period.id),discipline=period.discipline,startDate=period.start_date.isoformat(),endDate=period.end_date.isoformat()) for period in periods.values()]
            result['competitionMappings'] = [mapping.to_dict(periods) for mapping in self.competition_mappings]
        return result


class EventQuotaRevision(db.Model):
    __tablename__ = 'event_quota_revision'
    event_id = db.Column(db.Integer, db.ForeignKey('championship_event.id'), primary_key=True)
    revision = db.Column(db.Integer, primary_key=True)
    config_json = db.Column(db.Text, nullable=False)
    is_world_championship = db.Column(db.Boolean, nullable=False)
    digest = db.Column(db.String(64), nullable=False)
    activated_at = db.Column(db.DateTime, nullable=False)
    activated_by = db.Column(db.String(100))
    reason = db.Column(db.Text, nullable=False)

    def to_dict(self):
        return dict(eventId=str(self.event_id),revision=self.revision,config=json.loads(self.config_json),
            isWorldChampionship=self.is_world_championship,digest=self.digest,
            activatedAt=self.activated_at.isoformat()+'Z',activatedBy=self.activated_by,reason=self.reason)


class WorldChampionRecognition(db.Model):
    __tablename__ = 'world_champion_recognition'
    event_id = db.Column(db.Integer, db.ForeignKey('championship_event.id'), primary_key=True)
    title_id = db.Column(db.Integer, db.ForeignKey('world_champion.id'), primary_key=True)
    active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    created_by = db.Column(db.String(100))


class UserReference(db.Model):
    """Directory hints only; no login credentials or functional role assignments."""
    __tablename__ = 'user_reference'
    username = db.Column(db.String(100), primary_key=True)
    display_name = db.Column(db.String(200))
    groups_json = db.Column(db.Text)  # Last authenticated observation, never authorization.
    last_seen_at = db.Column(db.DateTime)


class EventAccess(db.Model):
    """Explicit grants for the identity supplied by the existing authentication layer."""
    __tablename__ = 'event_access'
    username = db.Column(db.String(100), primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey('championship_event.id', ondelete='CASCADE'), primary_key=True)
    can_write = db.Column(db.Boolean, nullable=False, default=False)
    event = db.relationship('Event')


class WorldChampion(db.Model):
    """A title reference explicitly applicable to one target championship."""
    __tablename__ = 'world_champion'
    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey('championship_event.id'), nullable=False, index=True)
    fis_code = db.Column(db.String(50), nullable=False, index=True)
    name = db.Column(db.String(200), nullable=False)
    nation = db.Column(db.String(10), nullable=False)
    gender = db.Column(db.String(10), nullable=False)
    discipline = db.Column(db.String(100), nullable=False)
    event_group = db.Column(db.String(100), nullable=False)
    championship = db.Column(db.String(160), nullable=False)
    championship_year = db.Column(db.Integer, nullable=False)
    title_type = db.Column(db.String(20), nullable=False)
    entitlement_enabled = db.Column(db.Boolean, nullable=False, default=False)
    source = db.Column(db.Text, nullable=False)
    active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    __table_args__ = (
        db.CheckConstraint("title_type IN ('INDIVIDUAL', 'TEAM')", name='world_champion_title_type'),
        db.CheckConstraint("title_type != 'TEAM' OR entitlement_enabled = false", name='world_champion_team_disabled'),
        db.UniqueConstraint('event_id', 'fis_code', 'championship', 'championship_year', 'discipline', 'title_type', name='uq_world_champion_title'),
    )

    def to_dict(self):
        fields = {'eventId': 'event_id', 'fisCode': 'fis_code', 'name': 'name', 'nation': 'nation',
                  'gender': 'gender', 'discipline': 'discipline', 'eventGroup': 'event_group',
                  'championship': 'championship', 'championshipYear': 'championship_year',
                  'titleType': 'title_type', 'entitlementEnabled': 'entitlement_enabled',
                  'source': 'source', 'active': 'active'}
        result = {key: getattr(self, value) for key, value in fields.items()}
        result.update(id=str(self.id), eventId=str(self.event_id),
                      createdAt=self.created_at.isoformat() + 'Z', updatedAt=self.updated_at.isoformat() + 'Z')
        return result


class EventCompetition(db.Model):
    """Event-dependent external FIS identity of a stable Competition."""
    __tablename__ = 'event_competition'
    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey('championship_event.id', ondelete='CASCADE'), nullable=False, index=True)
    competition_id = db.Column(db.Integer, db.ForeignKey('competition.id', ondelete='CASCADE'), nullable=False, index=True)
    fis_codex = db.Column(db.String(30), nullable=False)
    import_code = db.Column(db.String(50), nullable=False)
    official_name = db.Column(db.String(120), nullable=False)
    active = db.Column(db.Boolean, nullable=False, default=True)
    accommodation_event_id = db.Column(db.Integer, nullable=True, index=True)
    __table_args__ = (
        db.ForeignKeyConstraint(['accommodation_event_id','event_id'],['event.id','event.championship_event_id'],name='fk_event_competition_accommodation_period',ondelete='RESTRICT'),
        db.UniqueConstraint('event_id', 'competition_id', name='uq_event_competition_competition'),
        db.UniqueConstraint('event_id', 'import_code', name='uq_event_competition_import_code'),
    )
    event = db.relationship('Event', back_populates='competition_mappings')
    competition = db.relationship('Competition', back_populates='event_mappings')

    def to_dict(self, planning_periods=None):
        competition = self.competition
        period = None
        if planning_periods is not None:
            period = planning_periods.get(self.accommodation_event_id)
        elif self.accommodation_event_id is not None:
            period = AccommodationEvent.query.filter_by(id=self.accommodation_event_id,championship_event_id=self.event_id).first()
        return {'accommodationEventId':str(self.accommodation_event_id) if self.accommodation_event_id is not None else None,
                'accommodationEvent':dict(id=str(period.id),discipline=period.discipline,startDate=period.start_date.isoformat(),endDate=period.end_date.isoformat()) if period else None,
                'id': str(self.id), 'eventId': str(self.event_id),
                'competitionId': str(self.competition_id), 'fisCodex': self.fis_codex,
                'importCode': self.import_code, 'officialName': self.official_name,
                'active': self.active, 'displayName': competition.display_name,
                'sport': competition.sport, 'gender': competition.gender,
                'quotaDiscipline': competition.quota_discipline,
                'teamCompetition': competition.team_competition}


class AthleteArrivalForecast(db.Model):
    """Operational totals only; never FIS people, room demand or reservations."""
    __tablename__ = 'athlete_arrival_forecast'
    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey('championship_event.id', ondelete='RESTRICT'), nullable=False, index=True)
    nation_code = db.Column(db.String(10), nullable=False)
    discipline = db.Column(db.String(100), nullable=False)
    gender = db.Column(db.String(1), nullable=False)
    expected_total = db.Column(db.Integer)
    check_in_date = db.Column(db.Date)
    check_out_date = db.Column(db.Date)
    note = db.Column(db.Text)
    revision = db.Column(db.Integer, nullable=False, default=1, server_default='1')
    roster_digest = db.Column(db.String(64), nullable=False)
    updated_by = db.Column(db.String(100), nullable=False)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (
        db.UniqueConstraint('event_id','nation_code','discipline','gender',name='uq_arrival_forecast_area'),
        db.CheckConstraint('expected_total IS NULL OR expected_total >= 0',name='arrival_forecast_total'),
        db.CheckConstraint("gender IN ('M','W')",name='arrival_forecast_gender'),
        db.CheckConstraint('(check_in_date IS NULL AND check_out_date IS NULL) OR (check_in_date IS NOT NULL AND check_out_date IS NOT NULL AND check_in_date < check_out_date)',name='arrival_forecast_dates'),
    )


class Athlete(db.Model):
    """Athleten und Staff"""
    __tablename__ = 'athlete'
    event_id = db.Column(db.Integer, db.ForeignKey('championship_event.id', ondelete='RESTRICT'), nullable=False, index=True)
    __table_args__ = (
        db.CheckConstraint(
            "single_room_status IN ('NONE', 'IN_QUOTA', 'APPROVED_EXTRA', 'PENDING_APPROVAL')",
            name='single_room_status',
        ),
        db.CheckConstraint(
            "single_room_quota_exempt_reason IS NULL OR "
            "single_room_quota_exempt_reason IN ('WORLD_CHAMPION', 'OTHER')",
            name='single_room_quota_exempt_reason',
        ),
        db.CheckConstraint("accommodation_requirement_import_value IS NULL OR accommodation_requirement_import_value IN ('REQUIRED', 'NO_ROOM', 'NO_DISPO')", name='accommodation_requirement_import_value'),
        db.CheckConstraint("accommodation_requirement IN ('REQUIRED', 'NO_ROOM', 'NO_DISPO', 'UNRESOLVED')", name='accommodation_requirement'),
        db.CheckConstraint("accommodation_requirement_source IN ('DEFAULT', 'IMPORT', 'MANUAL')", name='accommodation_requirement_source'),
        db.CheckConstraint("accommodation_rate_category IN ('STANDARD', 'SPECIAL')", name='accommodation_rate_category'),
        db.CheckConstraint("accommodation_rate_source IN ('DEFAULT', 'MANUAL', 'APPROVAL')", name='accommodation_rate_source'),
    )

    id = db.Column(db.Integer, primary_key=True)
    # Ownership marker for independently managed, disposable data sets.
    created_by = db.Column(db.String(50), nullable=True, index=True)
    accommodation_requirement_import_value = db.Column(db.String(10))
    accommodation_requirement = db.Column(db.String(10), nullable=False, default='REQUIRED', server_default='REQUIRED')
    accommodation_requirement_source = db.Column(db.String(10), nullable=False, default='DEFAULT', server_default='DEFAULT')
    accommodation_rate_category = db.Column(db.String(10), nullable=False, default='STANDARD', server_default='STANDARD')
    accommodation_rate_source = db.Column(db.String(10), nullable=False, default='DEFAULT', server_default='DEFAULT')
    accommodation_rate_approval_id = db.Column(db.Integer, db.ForeignKey('import_approval.id', name='fk_athlete_rate_approval'), nullable=True, index=True)
    function = db.Column(db.String(50))  # Athlete, NSA Coach, etc.
    competitor_id = db.Column(db.String(50))
    accred_id = db.Column(db.String(50))
    fis_code = db.Column(db.String(50))
    lastname = db.Column(db.String(100), nullable=False)
    firstname = db.Column(db.String(100), nullable=False)
    nation_code = db.Column(db.String(10), nullable=False)
    discipline = db.Column(db.String(100))  # Big Air, Moguls, Slopestyle, etc.
    gender = db.Column(db.String(10))
    for_gender = db.Column(db.String(10))  # Competition gender
    phone = db.Column(db.String(50))
    # FIS master data and operational accommodation notes are deliberately
    # separate: imports own ``additional_items``; users own ``internal_note``.
    email = db.Column(db.String(100))
    present = db.Column(db.Boolean, default=False)

    # Event participation
    wc_sbx_w = db.Column(db.Boolean, default=False)
    wc_sbx_m = db.Column(db.Boolean, default=False)

    # Travel
    operative_stay_segments = db.Column(db.JSON(none_as_null=True))
    arrival_date = db.Column(db.Date)
    arrival_time = db.Column(db.String(20))
    arrival_by = db.Column(db.String(50))
    arrival_airport = db.Column(db.String(50))
    arrival_airport_name = db.Column(db.String(100))
    arrival_flight_no = db.Column(db.String(50))
    arrival_need_transportation = db.Column(db.Boolean, default=False)

    departure_date = db.Column(db.Date)
    departure_time = db.Column(db.String(20))
    departure_by = db.Column(db.String(50))
    departure_airport = db.Column(db.String(50))
    departure_airport_name = db.Column(db.String(100))
    departure_flight_no = db.Column(db.String(50))
    departure_need_transportation = db.Column(db.Boolean, default=False)

    # Accommodation
    room_type = db.Column(db.String(50))  # Single, Double shared, etc.
    # Legacy compatibility field. New code uses the status and decision below.
    single_room_entitlement = db.Column(db.String(30))  # IN_QUOTA | APPROVED_EXTRA
    # Fachliche Quelle für den Anspruch, unabhängig von einer Zimmerzuweisung.
    single_room_status = db.Column(db.String(30), nullable=False, default='NONE')
    # Administrative, person-level exemption from normal single-room quota.
    single_room_quota_exempt_reason = db.Column(db.String(30), nullable=True)
    single_room_exemption_source = db.Column(db.String(30), nullable=True)
    single_room_decision_id = db.Column(db.Integer, db.ForeignKey('import_approval.id'), nullable=True)
    single_room_decision = db.relationship('ImportApproval', foreign_keys=[single_room_decision_id])
    shared_with_name = db.Column(db.String(200))
    late_checkout = db.Column(db.Boolean, default=False)

    # Meals
    first_meal = db.Column(db.String(50))
    last_meal = db.Column(db.String(50))
    special_meal = db.Column(db.String(200))

    # Additional
    additional_items = db.Column(db.String(200))
    internal_note = db.Column(db.Text)
    stance = db.Column(db.String(10))  # R/L for snowboard
    tv_picture_status = db.Column(db.String(100))
    tv_picture_date = db.Column(db.Date)
    entry_date = db.Column(db.DateTime)
    last_update = db.Column(db.DateTime)
    entries_sent_date = db.Column(db.DateTime)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Import / change tracking
    athletes_last_seen_at = db.Column(db.DateTime)
    roomlist_last_seen_at = db.Column(db.DateTime)

    roomlist_changed_at = db.Column(db.DateTime)
    roomlist_change_summary = db.Column(db.String(500))
    # Machine-readable reasons are deliberately stored separately from the
    # translated summary so disposition filters never depend on UI copy.
    import_change_types_json = db.Column(db.Text)
    import_change_details_json = db.Column(db.Text)
    roomlist_change_acknowledged_at = db.Column(db.DateTime)
    roomlist_change_acknowledged_summary = db.Column(db.String(500))

    competitions = db.relationship(
        'Competition', secondary='athlete_competition', lazy='selectin',
        back_populates='athletes', order_by='Competition.name',
    )

    def to_dict(self):
        from quota_history import approved_quota_disciplines, approved_quota_contexts
        return {
            'id': str(self.id),
            **rate_projection(self),
            **requirement_projection(self),
            'importAccommodationRequirement': self.accommodation_requirement_import_value,
            'function': self.function,
            'competitorId': self.competitor_id,
            'accredId': self.accred_id,
            'fisCode': self.fis_code,
            'lastname': self.lastname,
            'firstname': self.firstname,
            'nationCode': self.nation_code,
            'discipline': self.discipline,  # legacy compatibility only
            'competitions': [competition.to_dict() for competition in self.competitions],
            'quotaDisciplines': quota_disciplines(self.competitions),
            'approvedQuotaDisciplines': approved_quota_disciplines(self),
            'approvedQuotaContexts': approved_quota_contexts(self),
            'disciplines': [competition.name for competition in self.competitions],
            'gender': self.gender,
            'forGender': self.for_gender,
            'phone': self.phone,
            'email': self.email,
            'present': self.present,
            'singleRoomEntitlement': self.single_room_entitlement,
            'single_room_status': self.single_room_status or 'NONE',
            'singleRoomQuotaExemptReason': self.single_room_quota_exempt_reason,
            'singleRoomExemptionSource': self.single_room_exemption_source,
            'single_room_decision_id': self.single_room_decision_id,
            'operativeStaySegments': self.operative_stay_segments or [],
            'arrivalDate': self.arrival_date.isoformat() if self.arrival_date else None,
            'arrivalTime': self.arrival_time,
            'arrivalBy': self.arrival_by,
            'arrivalAirport': self.arrival_airport,
            'arrivalAirportName': self.arrival_airport_name,
            'arrivalFlightno': self.arrival_flight_no,
            'arrivalNeedTransportation': self.arrival_need_transportation,
            'departureDate': self.departure_date.isoformat() if self.departure_date else None,
            'departureTime': self.departure_time,
            'departureBy': self.departure_by,
            'departureAirport': self.departure_airport,
            'departureAirportName': self.departure_airport_name,
            'departureFlightno': self.departure_flight_no,
            'departureNeedTransportation': self.departure_need_transportation,
            'roomType': self.room_type,
            'sharedWithName': self.shared_with_name,
            'lateCheckout': self.late_checkout,
            'firstMeal': self.first_meal,
            'lastMeal': self.last_meal,
            'specialMeal': self.special_meal,
            'additionalItems': self.additional_items,
            'internalNote': self.internal_note,
            'tvPictureStatus': self.tv_picture_status,
            'tvPictureDate': self.tv_picture_date.isoformat() if self.tv_picture_date else None,
            'entryDate': self.entry_date.isoformat() if self.entry_date else None,
            'lastUpdate': self.last_update.isoformat() if self.last_update else None,
            'entriesSentDate': self.entries_sent_date.isoformat() if self.entries_sent_date else None,
            'stance': self.stance,
            'athletesLastSeenAt': self.athletes_last_seen_at.isoformat() if self.athletes_last_seen_at else None,
            'roomlistLastSeenAt': self.roomlist_last_seen_at.isoformat() if self.roomlist_last_seen_at else None,
            'roomlistChangedAt': self.roomlist_changed_at.isoformat() if self.roomlist_changed_at else None,
            'roomlistChangeSummary': self.roomlist_change_summary,
            'importChangeTypes': json.loads(self.import_change_types_json) if self.import_change_types_json else [],
            'importChangeDetails': json.loads(self.import_change_details_json) if self.import_change_details_json else [],
            'roomlistChangeAcknowledgedAt': self.roomlist_change_acknowledged_at.isoformat() if self.roomlist_change_acknowledged_at else None,
            'roomlistChangeAcknowledgedSummary': self.roomlist_change_acknowledged_summary,
        }


class FisRoomAssignment(db.Model):
    __tablename__ = 'fis_room_assignment'

    id = db.Column(db.Integer, primary_key=True)
    import_run_id = db.Column(db.Integer, db.ForeignKey('import_run.id'), nullable=True)
    source_row_key = db.Column(db.String(200), nullable=False, unique=True)
    room_type = db.Column(db.String(50), nullable=False)
    person1_id = db.Column(db.Integer, db.ForeignKey('athlete.id'), nullable=False)
    person2_id = db.Column(db.Integer, db.ForeignKey('athlete.id'), nullable=True)
    shared_with_raw_name = db.Column(db.String(200))
    shared_with_nation_code = db.Column(db.String(10))
    hotel_id = db.Column(db.Integer, db.ForeignKey('hotel.id'), nullable=True)
    room_number = db.Column(db.String(20))
    check_in_date = db.Column(db.Date)
    check_out_date = db.Column(db.Date)
    nightly_snapshot = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    import_run = db.relationship('ImportRun', backref='fis_room_assignments')
    person1 = db.relationship('Athlete', foreign_keys=[person1_id], backref='fis_room_assignments_as_person1')
    person2 = db.relationship('Athlete', foreign_keys=[person2_id], backref='fis_room_assignments_as_person2')
    hotel = db.relationship('Hotel', backref='fis_room_assignments')

    def to_dict(self):
        from accommodation_scope import validate_serialized_ownership
        validate_serialized_ownership(self)
        return {
            'id': str(self.id),
            'importRunId': str(self.import_run_id) if self.import_run_id else None,
            'sourceRowKey': self.source_row_key,
            'roomType': self.room_type,
            'person1': self.person1.to_dict() if self.person1 else None,
            'person2': self.person2.to_dict() if self.person2 else None,
            'sharedWithRawName': self.shared_with_raw_name,
            'sharedWithNationCode': self.shared_with_nation_code,
            'hotelId': str(self.hotel_id) if self.hotel_id else None,
            'roomNumber': self.room_number,
            'checkInDate': self.check_in_date.isoformat() if self.check_in_date else None,
            'checkOutDate': self.check_out_date.isoformat() if self.check_out_date else None,
            'nightlySnapshot': self.nightly_snapshot,
        }


class RoomAssignment(db.Model):
    """Zimmerzuteilungen - wer mit wem"""
    __tablename__ = 'room_assignment'

    id = db.Column(db.Integer, primary_key=True)
    athlete_id = db.Column(db.Integer, db.ForeignKey('athlete.id'), nullable=False)
    hotel_id = db.Column(db.Integer, db.ForeignKey('hotel.id'), nullable=False)
    room_type_id = db.Column(db.Integer, db.ForeignKey('room_type.id'), nullable=False)
    room_number = db.Column(db.String(20))
    check_in_date = db.Column(db.Date)
    check_out_date = db.Column(db.Date)
    shared_with_athlete_id = db.Column(db.Integer, db.ForeignKey('athlete.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Relationships
    athlete = db.relationship('Athlete', foreign_keys=[athlete_id], backref='room_assignments')
    shared_with = db.relationship('Athlete', foreign_keys=[shared_with_athlete_id])
    hotel = db.relationship('Hotel', backref='room_assignments')
    room_type = db.relationship('RoomType', backref='room_assignments')

    def to_dict(self):
        from accommodation_scope import validate_serialized_ownership
        validate_serialized_ownership(self)
        return {
            'id': str(self.id),
            'athlete': self.athlete.to_dict(),
            'hotel': {'id': str(self.hotel_id), 'name': self.hotel.name},
            'roomType': self.room_type.to_dict(),
            'roomNumber': self.room_number,
            'checkInDate': self.check_in_date.isoformat() if self.check_in_date else None,
            'checkOutDate': self.check_out_date.isoformat() if self.check_out_date else None,
            'sharedWith': self.shared_with.to_dict() if self.shared_with else None
        }


class RoomBooking(db.Model):
    __tablename__ = 'room_booking'
    event_id = db.Column(db.Integer, db.ForeignKey('championship_event.id', ondelete='RESTRICT'), nullable=False, index=True)

    id = db.Column(db.Integer, primary_key=True)
    # Bookings created by a simulation are removed by ownership, never by age
    # or by relationships to otherwise unmarked data.
    created_by = db.Column(db.String(50), nullable=True, index=True)
    hotel_id = db.Column(db.Integer, db.ForeignKey('hotel.id'), nullable=False)
    room_type_id = db.Column(db.Integer, db.ForeignKey('room_type.id'), nullable=True)
    room_number = db.Column(db.String(20))
    check_in_date = db.Column(db.Date)
    check_out_date = db.Column(db.Date)
    counts_as_single = db.Column(db.Boolean, default=False)
    bedroom_index = db.Column(db.Integer)
    apartment_exception = db.Column(db.JSON)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    hotel = db.relationship('Hotel', backref='room_bookings')
    room_type = db.relationship('RoomType', backref='room_bookings')
    occupants = db.relationship('RoomBookingOccupant', backref='room_booking', lazy=True, cascade='all, delete-orphan')

    @property
    def bedroom_capacity(self):
        return self.room_type.bedroom_capacity(self.bedroom_index) if self.room_type else None

    @property
    def is_double_room(self):
        if not self.room_type or self.hotel.accommodation_type == 'EXTERNAL':
            return False
        if self.room_type.apartment_layout:
            return self.bedroom_capacity == 2
        return self.room_type.max_persons == 2

    @hybrid_property
    def effective_counts_as_single(self):
        if self.bedroom_index is not None:
            return len(self.occupants) == 1 and (self.bedroom_capacity == 1 or bool(self.counts_as_single))
        return bool(self.counts_as_single)

    @effective_counts_as_single.expression
    def effective_counts_as_single(cls):
        members = RoomBookingOccupant.__table__.alias()
        count = (select(func.count()).select_from(members)
                 .where(members.c.room_booking_id == cls.id).correlate(cls).scalar_subquery())
        room_types = RoomType.__table__.alias()
        capacity = (select(room_types.c.apartment_layout['bedrooms'][cls.bedroom_index - 1].as_integer())
                    .where(room_types.c.id == cls.room_type_id).correlate(cls).scalar_subquery())
        return case((cls.bedroom_index.is_not(None),
                     (count == 1) & (func.coalesce(capacity == 1, False) | cls.counts_as_single.is_(True))),
                    else_=cls.counts_as_single)

    def to_dict(self, *, accommodation_decisions=None, occupant_athletes=None):
        from accommodation_scope import validate_serialized_ownership
        validate_serialized_ownership(self)
        return {
            'id': str(self.id),
            'hotel': {'id': str(self.hotel_id), 'name': self.hotel.name, 'accommodationType': self.hotel.accommodation_type},
            'roomType': self.room_type.to_dict() if self.room_type else None,
            'roomNumber': self.room_number,
            'bedroomIndex': self.bedroom_index,
            'apartmentException': self.apartment_exception,
            'checkInDate': self.check_in_date.isoformat() if self.check_in_date else None,
            'checkOutDate': self.check_out_date.isoformat() if self.check_out_date else None,
            'countsAsSingle': self.effective_counts_as_single,
            'occupants': [occupant.to_dict(accommodation_decisions=accommodation_decisions,
                                           occupant_athletes=occupant_athletes) for occupant in self.occupants]
        }


class RoomBookingOccupant(db.Model):
    __tablename__ = 'room_booking_occupant'
    __table_args__ = (
        db.UniqueConstraint('room_booking_id', 'athlete_id', name='uq_room_booking_athlete'),
    )

    id = db.Column(db.Integer, primary_key=True)
    room_booking_id = db.Column(db.Integer, db.ForeignKey('room_booking.id'), nullable=False)
    athlete_id = db.Column(db.Integer, db.ForeignKey('athlete.id'), nullable=False)
    role = db.Column(db.String(50), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    athlete = db.relationship('Athlete', backref='room_booking_memberships')

    def to_dict(self, *, accommodation_decisions=None, occupant_athletes=None):
        from accommodation_scope import validate_serialized_ownership
        from accommodation_coverage import operative_stay_segment
        validate_serialized_ownership(self)
        athlete = (dict(occupant_athletes[self.athlete_id]) if occupant_athletes is not None
                   else {**self.athlete.to_dict(), **((accommodation_decisions or {}).get(self.athlete_id, {}))})
        booking = self.room_booking
        if self.athlete.operative_stay_segments and booking.check_in_date and booking.check_out_date:
            segment = operative_stay_segment(self.athlete, booking.check_in_date, booking.check_out_date)
            if segment and segment.get('accommodationRateCategory'):
                athlete.update(accommodationRateCategory=segment['accommodationRateCategory'], accommodationRateSource='MANUAL')
        return {
            'id': str(self.id),
            'roomBookingId': str(self.room_booking_id),
            'athlete': athlete,
            'role': self.role
        }



# Compatibility ownership assignment and same-event membership validation.
from sqlalchemy import event as _sa_event
from event_ownership_runtime import apply_event_ownership
_sa_event.listen(db.session, 'before_flush', apply_event_ownership)


from sqlalchemy.orm import Session as _Session


@_sa_event.listens_for(_Session, 'before_flush')
def protect_fixed_event_rules(session, flush_context, instances):
    from sqlalchemy import inspect
    for obj in session.dirty:
        if not isinstance(obj, Event):
            continue
        state=inspect(obj)
        fixed=state.attrs.quota_rules_fixed_at.history
        was_fixed=bool(fixed.deleted and fixed.deleted[0]) or bool(obj.quota_rules_fixed_at and not fixed.has_changes())
        if was_fixed and any(state.attrs[field].history.has_changes() for field in
            ('quota_rules_json','quota_rules_revision','quota_rules_fixed_at','quota_rules_fixed_by','is_world_championship')):
            from quota_rules import rule_projection
            token=session.info.get('quota_revision_activation')
            snapshot=next((r for r in session.new if isinstance(r,EventQuotaRevision) and r.event_id==obj.id and r.revision==obj.quota_rules_revision),None)
            if (token != (obj.id,obj.quota_rules_revision) or snapshot is None or
                snapshot.digest != rule_projection(obj)['digest'] or
                not obj.quota_rules_fixed_at or obj.quota_rules_revision != session.info.get('quota_revision_previous',0)+1):
                raise ValueError('Fixed event quota rules cannot be changed')
    for obj in session.dirty.union(session.deleted):
        if isinstance(obj,EventQuotaRevision):
            raise ValueError('Historical quota revisions are append-only')
