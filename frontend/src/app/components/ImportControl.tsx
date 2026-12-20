import type { OperativeStaySegment, SharedOfficialDecision } from '../types';
import {FisAccommodationRequests, fisAccommodationRequirement} from './FisAccommodationRequests';
import {AccommodationRequirementField, FisDeviationBadge} from './AccommodationRequirementField';
import type {AccommodationRateCategory, AccommodationRequirement, OperativeAccommodationChanges, OperativeAccommodationField, FisAccommodationRequest} from '../types';
import { isOperativeRoomType, operativeRoomTypeOptions, requirementLabel } from '../services/accommodationRequirement';
import {MenuItem,TextField,Tooltip} from '@mui/material';
import type {NNPlanningControls} from '../types';
import {stayWindowText,stayWindowDetails} from '../services/stayWindow';
import {Fragment,useEffect,useRef,useState,type ReactNode} from 'react';
import {groupImportItems,quotaImportPlacement,sportClarifications} from '../services/importHints';
import type {QuotaPeopleFilter} from '../services/importHints';
import type {FisImportPreview,FisImportPreviewPerson,ImportControl} from '../types';
import type {ImportSession} from '../data/importSessions';
import {ContentCard,EnterpriseDialog,EnterpriseDialogActions,OpsButton,SectionHeader} from '../design-system';
import {competitionSummary,disciplineDisplayName,sportAreaLabel} from '../services/competitionPresentation';
import {stayWindowNights} from '../services/stayWindow';
import {importFindings,findingField, findingSummary,sourceComparison,type ImportFinding} from '../services/importFindings';
import {AccommodationRateField} from './AccommodationRate';

export const visibleControlIssues=(control:ImportControl)=>control.issues.filter(issue=>issue.code!=='MULTIPLE_MEMBERSHIPS');
const value=(text?:string|null)=>text||'Nicht angegeben';
const entitlement=(status?:string|null)=>({IN_QUOTA:'Regulär abgedeckt',APPROVED_EXTRA:'Zusätzliches EZ genehmigt',APPROVAL_REQUIRED:'EZ-Genehmigung offen',QUOTA_EXEMPT:'EZ-Quoten-Ausnahme'}[status??''] ?? 'Keine EZ-Bewertung hinterlegt');
function Fact({label,children}:{label:string;children:ReactNode}) {return <div className="min-w-0"><dt className="text-xs text-[var(--ops-text-muted)]">{label}</dt><dd className="break-words text-sm">{children}</dd></div>;}
type PersonCorrectionFields = {
  requirement: AccommodationRequirement | null;
  rate: AccommodationRateCategory;
  operative: OperativeAccommodationChanges;
  confirmOperativeFields: OperativeAccommodationField[];
  official: SharedOfficialDecision[];
  staySections: OperativeStaySegment[];
};
export type ImportPersonCorrection = Partial<PersonCorrectionFields>;
type CorrectionField = OperativeAccommodationField | 'accommodationRequirement' | 'accommodationRateCategory' | 'function' | 'stay';

export function PersonControlDetails({person, preview, control, findings, requirement, tariff, dates, roomType, suggestions, sectionFields, sourceDetails}: {
  person: FisImportPreviewPerson; preview: FisImportPreview; control?: ImportControl;
  findings?: ImportFinding[]; requirement?: ReactNode; tariff?: ReactNode; dates?: ReactNode; roomType?: ReactNode; suggestions?: ReactNode; sectionFields?: ReactNode; sourceDetails?: ReactNode;
}) {
  const row = control?.people.find(item => item.personKey === person.matchKey);
  const rooms = preview.rooms.filter(room => room.person1Key === person.matchKey || room.person2Key === person.matchKey);
  const partners = [...new Set(rooms.map(room => {
    const partner = room.person1Key === person.matchKey ? room.person2Name : room.person1Name;
    return partner || room.sharedWithRawName;
  }).filter(Boolean))];
  const issues = (findings ?? importFindings(preview, control))
    .filter(issue => issue.kind !== 'info' && issue.personKeys.includes(person.matchKey));
  const requirementIssues = issues.filter(issue => findingField(issue) === 'Unterkunftsbedarf');
  const partnerIssues = issues.filter(issue => findingField(issue) === 'Zimmerpartner');
  const typeIssues = issues.filter(issue => findingField(issue) === 'Zimmertyp');
  const stayIssues = issues.filter(issue => issue.category === 'stay' || findingField(issue) === 'Aufenthalt');
  const otherIssues = issues.filter(issue => !requirementIssues.includes(issue) && !stayIssues.includes(issue) && !partnerIssues.includes(issue) && !typeIssues.includes(issue));
  const messages = (items: ImportFinding[]) => [...new Set(items.map(item => item.code === 'IMPORT_SHARED_STAY_SECTIONS'
    ? 'Die Meldungen enthalten getrennte Aufenthalte. Diese können hier noch nicht gemeinsam korrigiert werden.'
    : item.code === 'ACCOMMODATION_REQUIREMENT_BOOKINGS'
      ? 'FIS meldet kein Zimmer. Die bestehende Buchung bleibt erhalten.'
      : item.category === 'technical' ? findingSummary(item) : item.message))].map(message => <p key={message} className={items.some(item => item.kind === 'error')
      ? 'text-sm text-[var(--ops-warning)]' : 'text-sm text-[var(--ops-text-muted)]'}>{message}</p>);
  const source = person.entryAccommodationSource ?? person.operativeAccommodationSource;
  return <div className="ops-import-ui space-y-4 [overflow-wrap:anywhere]">
    <p className="text-sm text-[var(--ops-text-muted)]">{[person.nationCode, person.function,
      competitionSummary(row?.competitions) || disciplineDisplayName(person.discipline ?? '')].filter(Boolean).join(' · ')}</p>
    {suggestions}
    <section aria-label="Aufenthalt und Unterkunft" className="space-y-3 border-t border-[var(--ops-divider)] pt-3">
      {dates && <h3 className="text-sm font-bold">Operative Entscheidung</h3>}
      {!sectionFields && (dates ?? <dl className="grid gap-2 sm:grid-cols-2">
        <Fact label="Anreise">{value(person.arrivalDate)}</Fact>
        <Fact label="Abreise">{value(person.departureDate)}</Fact>
      </dl>)}
      {!dates && !sectionFields && messages(stayIssues)}
      {!sectionFields && stayIssues.length === 0 && stayWindowText(row?.stayWindow) && <p className="text-sm" title={stayWindowDetails(row?.stayWindow)}>{stayWindowText(row?.stayWindow)} {stayWindowNights(row?.stayWindow)}</p>}
      {requirement ?? <dl><Fact label="Unterkunftsbedarf">{requirementLabel(person.accommodationRequirement)} <FisDeviationBadge person={person} field="requirement"/></Fact></dl>}
      {suggestions && requirementIssues.length
        ? <p className="text-sm text-[var(--ops-warning)]">Unterkunftsbedarf klären.</p>
        : messages(requirementIssues)}
      {sectionFields ?? <div className="grid items-start gap-3 sm:grid-cols-2">
        {roomType ?? <dl><Fact label="Zimmertyp">{value(person.roomType)}{messages(typeIssues)}</Fact></dl>}
        {requirement ? messages(partnerIssues) : <dl className="min-w-0">
          <Fact label="Zimmerpartnerwunsch">{partners.join(', ') || value(person.sharedWithName)}{messages(partnerIssues)}</Fact>
        </dl>}
      </div>}
      {suggestions && otherIssues.length
        ? <p className="text-sm text-[var(--ops-warning)]">Weitere Prüfpunkte stehen in den Details.</p>
        : messages(otherIssues)}
    </section>
    {tariff ?? <dl><Fact label="Unterkunftstarif">{person.accommodationRateCategory === 'SPECIAL' ? 'Sondertarif' : 'Regulärer Tarif'} <FisDeviationBadge person={person} field="rate"/></Fact></dl>}
    <details className="text-sm text-[var(--ops-text-muted)]">
      <summary className="cursor-pointer font-bold">FIS-Quellen & Verlauf</summary>
      {sourceDetails}
      <p className="mt-2">Entries List · {person.sourceRows?.map(item => `Version ${item.version} · Zeile ${item.row ?? '–'}`).join(', ') || `Zeile ${person.rowNumber}`}</p>
      <p>{value(source ? source.roomType : person.roomType)} · {value(source ? source.arrivalDate : person.arrivalDate)} – {value(source ? source.departureDate : person.departureDate)}</p>
      {rooms.map((room, index) => <p key={index}>Room List · {room.sourceRows?.map(item => `Version ${item.version} · Zeile ${item.row ?? '–'}`).join(', ') || `Zeile ${room.rowNumber}`} · {room.roomType} · {value(room.checkInDate)} – {value(room.checkOutDate)} · {value(room.sharedWithRawName)}</p>)}
      {sectionFields && person.operativeStaySegments?.filter(section => section.family).map(section => <p key={section.family}>{section.family} · Revision {section.sourceVersionId} · Entries List Zeile {section.entryRow} · Room List Zeile {section.roomRow}</p>)}
      {issues.map(issue=><p key={issue.id}>{issue.message} · {issue.code}</p>)}
      {issues.flatMap(issue => sourceComparison(issue, preview)).map((entry, index) =>
        <p key={index}>{entry.family} · Zeile {entry.row ?? '–'} · {entry.requirement} · {entry.arrival} – {entry.departure}</p>)}
      <p>EZ-Status · {entitlement(person.singleRoomEntitlement)}{person.singleRoomQuotaExemptReason === 'WORLD_CHAMPION' && ' · Weltmeister-EZ-Ausnahme'}</p>
    </details>
  </div>;
}

export function ImportPersonDialog({person, preview, session, findings, onClose, canWrite, busy, onSave, reviewNeeded, onRecheck, saveNotice}: {
  person: FisImportPreviewPerson; preview: FisImportPreview; session: ImportSession | null; findings: ImportFinding[];
  onClose: () => void; canWrite: boolean; busy: boolean;
  reviewNeeded?: string; onRecheck?: () => Promise<void>;
  saveNotice?: string;
  onSave: (correction: ImportPersonCorrection, reason: string, advance: boolean) => Promise<boolean>;
}) {
  const [correction, setCorrection] = useState<ImportPersonCorrection>({});
  const [reason, setReason] = useState('');
  const [error, setError] = useState('');
  const [errorField, setErrorField] = useState<CorrectionField>();
  const [saved, setSaved] = useState(false);
  const [selectedSuggestion, setSelectedSuggestion] = useState<number>();
  const [suggestionNotice, setSuggestionNotice] = useState('');
  const blockers = findings.filter(issue => issue.kind === 'error' && issue.personKeys.includes(person.matchKey));
  const blocked = blockers.length > 0;
  const stayBlocked = blockers.some(issue => issue.category === 'stay' || findingField(issue) === 'Aufenthalt');
  const needIssue = blockers.some(issue => issue.code === 'ACCOMMODATION_REQUIREMENT_SOURCE_CONFLICT');
  const bookedNeedConflict = blockers.some(issue => issue.code === 'ACCOMMODATION_REQUIREMENT_BOOKINGS');
  const sharedNeedIssue = blockers.some(issue => issue.code === 'IMPORT_SHARED_ACCOMMODATION_CONFLICT'
      && findingField(issue) === 'Unterkunftsbedarf');
  const stagedOpen = !person.existingAthleteId && person.accommodationRequirement === 'UNRESOLVED'
    && findings.some(issue => issue.code === 'ACCOMMODATION_DEFERRED' && issue.personKeys.includes(person.matchKey));
  const hasSharedDeferralConflict = Boolean(person.confirmedOfficialLinkId && preview.submissionSources
    && blockers.some(issue => ['IMPORT_SHARED_ACCOMMODATION_CONFLICT', 'IMPORT_SHARED_STAY_SECTIONS'].includes(issue.code)));
  const conflictingStay = blockers.some(({code, details}) =>
    ['IMPORT_SHARED_ACCOMMODATION_CONFLICT', 'IMPORT_SHARED_STAY_SECTIONS'].includes(code)
    && Array.isArray(details?.requirements) && details.requirements.includes('REQUIRED') && details.requirements.includes('NO_ROOM')
    && Array.isArray(details?.fields) && details.fields.some(field => field === 'arrivalDate' || field === 'departureDate'));
  const unresolvedPartner = findings.some(issue => issue.code === 'ROOM_PARTNER_NOT_FOUND'
      && issue.personKeys.includes(person.matchKey));
  const canDefer = !conflictingStay && !person.existingAthleteId && Boolean(person.fisCode || person.competitorId)
    && (unresolvedPartner || hasSharedDeferralConflict || blockers.some(issue => ['ACCOMMODATION_REQUIREMENT_SOURCE_CONFLICT',
      'ACCOMMODATION_REQUIREMENT_SEPARATE_STAYS', 'ACCOMMODATION_REQUIREMENT_PARTNER_STAY'].includes(issue.code)));
  const partnerConflict = blockers.some(issue => findingField(issue) === 'Zimmerpartner');
  const canDecideRequirement = person.accommodationRequirement !== 'UNRESOLVED'
    || person.unresolvedSourceAccommodation === true;
  const operative = correction.operative ?? {};
  const confirmedFields = correction.confirmOperativeFields ?? [];
  const dateValue = (field: 'arrivalDate' | 'departureDate') => operative[field] ?? person[field] ?? '';
  const arrival = dateValue('arrivalDate');
  const departure = dateValue('departureDate');
  const invalidDates = Boolean((operative.arrivalDate !== undefined && !operative.arrivalDate)
    || (operative.departureDate !== undefined && !operative.departureDate)
    || ((operative.arrivalDate !== undefined || operative.departureDate !== undefined)
      && arrival && departure && departure <= arrival));
  const proposals = preview.staySectionProposals?.[person.matchKey];
  const initialSections = person.operativeStaySegments?.length ? person.operativeStaySegments : proposals;
  const sectionDraft = correction.staySections ?? initialSections;
  const invalidSections = sectionDraft?.some((row, index) => !row.checkInDate || !row.checkOutDate
    || row.checkInDate >= row.checkOutDate || !row.roomType
    || Boolean(row.sharedWithName?.trim() && row.roomType !== 'Double shared')
    || sectionDraft.slice(0, index).some(other => row.checkInDate < other.checkOutDate && other.checkInDate < row.checkOutDate));
  const requirement = correction.requirement
    ? {...person, accommodationRequirement: correction.requirement} : person;
  const canEditSections = Boolean(proposals && !person.existingAthleteId && (requirement.accommodationRequirement ?? 'REQUIRED') === 'REQUIRED');
  const hasChanges = Object.keys(correction).length > 0;
  const pendingCorrection = confirmedFields.length ? {...correction, operative: {...operative,
    ...Object.fromEntries(confirmedFields.map(field => [field, operative[field] ?? person[field] ?? '']))}} : correction;
  const pending = canEditSections && proposals && !person.operativeStaySegments?.length
    ? {...pendingCorrection, staySections: correction.staySections ?? proposals} : hasChanges ? pendingCorrection : null;
  const invalidOfficialStay = correction.official?.some(item =>
    item.field === 'stay' && item.origin === 'MANUAL' && (typeof item.value !== 'object'
      || !item.value?.arrivalDate || !item.value.departureDate || item.value.arrivalDate >= item.value.departureDate));
  const canSave = canWrite && !busy && pending !== null && !invalidDates && !invalidOfficialStay
    && (!pending.staySections || !invalidSections);
  const choose = <Field extends keyof PersonCorrectionFields>(
    next: {field: Field; value: PersonCorrectionFields[Field] | undefined} | null,
  ) => {
    if (!next || next.field === 'rate' || (next.field === 'requirement' && (!next.value || next.value === 'UNRESOLVED'))) {
      setSelectedSuggestion(undefined);
      setSuggestionNotice('');
    }
    setCorrection(current => {
      if (!next) return {};
      const updated = {...current};
      if (next.value === undefined) delete updated[next.field];
      else updated[next.field] = next.value;
      if (next.field === 'requirement' && (next.value === 'NO_ROOM' || next.value === 'NO_DISPO' || next.value === 'UNRESOLVED')) {
        delete updated.rate;
        delete updated.staySections;
        const dates = updated.confirmOperativeFields?.filter(field => field === 'arrivalDate' || field === 'departureDate');
        if (dates?.length) updated.confirmOperativeFields = dates;
        else delete updated.confirmOperativeFields;
        if (updated.operative) {
          const {arrivalDate, departureDate} = updated.operative;
          if (arrivalDate !== undefined || departureDate !== undefined) updated.operative = {arrivalDate, departureDate};
          else delete updated.operative;
        }
      }
      return updated;
    });
    if (!next) setReason('');
    setError('');
    setErrorField(undefined);
    setSaved(false);
  };
  const save = async (advance: boolean) => {
    if (!canSave || !pending) return;
    setError('');
    try {
      if (await onSave(pending, reason.trim(), advance)) {
        setCorrection({});
        setReason('');
        setSaved(true);
      }
    } catch (failure) {
      if (failure instanceof Error && 'field' in failure)
        setErrorField(failure.field as CorrectionField);
      setError(failure instanceof Error && !/^[A-Z_]+$/.test(failure.message) ? failure.message : 'Die Änderung konnte nicht gespeichert werden.');
    }
  };
  const editOperative = (field: OperativeAccommodationField, value: string) => {
    const changes = {...operative};
    if (value === (person[field] ?? '')) delete changes[field];
    else changes[field] = value;
    choose({field: 'operative', value: Object.keys(changes).length ? changes : undefined});
  };
  const paired = Boolean(person.sharedWithName || preview.rooms.some(room =>
    (room.person1Key === person.matchKey || room.person2Key === person.matchKey)
      && (room.person2Key || room.sharedWithRawName)));
  const selectSuggestion = (request: FisAccommodationRequest, index: number) => {
    const requested = fisAccommodationRequirement(request);
    const current = person.accommodationRequirement ?? 'REQUIRED';
    const canSetNeed = canDecideRequirement;
    const needsDecision = requested && (requested !== current || needIssue || sharedNeedIssue);
    const changes: OperativeAccommodationChanges = {};
    let notice = '';
    if (needsDecision && canSetNeed) {
      choose({field: 'requirement', value: requested});
      notice = paired || request.partner ? 'Partnerwunsch bleibt offen.' : '';
    } else if (!needsDecision && !paired && !request.partner && current !== 'UNRESOLVED') {
      if (request.arrivalDate && request.departureDate && request.arrivalDate < request.departureDate) {
        if (request.arrivalDate !== person.arrivalDate) changes.arrivalDate = request.arrivalDate;
        if (request.departureDate !== person.departureDate) changes.departureDate = request.departureDate;
      }
      const type = request.roomType;
      if (current === 'REQUIRED' && requested === 'REQUIRED' && isOperativeRoomType(type) && type !== person.roomType)
        changes.roomType = type;
      choose({field: 'operative', value: Object.keys(changes).length ? changes : undefined});
    }
    if (!notice && !Object.keys(changes).length && !(needsDecision && canSetNeed)) {
      notice = canDefer ? 'Unterkunft offen übernehmen, wenn der Partner noch ungeklärt ist.'
        : stayBlocked ? 'Bitte zuerst den Aufenthalt klären.'
        : paired || request.partner ? 'Partnerwunsch an den Quellen prüfen.'
        : 'Diese Meldung ändert keine bearbeitbaren Angaben.';
    }
    if (needsDecision && canSetNeed || Object.keys(changes).length) setSelectedSuggestion(index);
    setSuggestionNotice(notice);
  };
  const deferredByReview = person.accommodationRequirement === 'UNRESOLVED' && !stagedOpen
    && (person.unresolvedSourceAccommodation || findings.some(issue =>
      issue.code === 'IMPORT_SHARED_ACCOMMODATION_UNRESOLVED' && issue.personKeys.includes(person.matchKey)));
  const officialReview = person.sharedOfficialReview;
  const sections = initialSections;
  const allowOperative = !sections && canWrite && !busy && (!deferredByReview || correction.requirement === 'REQUIRED');
  const fieldMessage = (field: OperativeAccommodationField) => {
    if (errorField === field) return error;
    if (field === 'arrivalDate' && invalidDates && !arrival) return 'Bitte eine Anreise eingeben.';
    if (field === 'departureDate' && invalidDates && arrival)
      return 'Bitte eine Abreise nach der Anreise eingeben.';
    const hit = blockers.find(issue => Array.isArray(issue.details?.fields) ? issue.details.fields.includes(field)
      : field === 'roomType' ? findingField(issue) === 'Zimmertyp' : field === 'departureDate' && issue.category === 'stay');
    if (hit?.code === 'IMPORT_SHARED_STAY_SECTIONS' || hit?.code === 'ACCOMMODATION_REQUIREMENT_SEPARATE_STAYS')
      return 'FIS meldet getrennte Aufenthalte.';
    return hit && (field === 'roomType' ? 'Zimmertyp prüfen.' : 'Gemeldeten Aufenthalt prüfen.');
  };
  const editedField = '[&_.MuiOutlinedInput-root:not(.Mui-error)_.MuiOutlinedInput-notchedOutline]:border-[var(--ops-primary)]';
  const dateField = (field: 'arrivalDate' | 'departureDate', label: string) => {
    const affected = blockers.some(issue => Array.isArray(issue.details?.fields) ? issue.details.fields.includes(field)
      : field === 'departureDate' && issue.category === 'stay');
    const marked = operative[field] === undefined && !confirmedFields.includes(field)
      && (affected || person.operativeAccommodationDeviations?.[field]?.reviewRequired === true);
    const invalid = marked || errorField === field || Boolean(invalidDates && (field === 'arrivalDate' ? !arrival : arrival));
    const message = fieldMessage(field);
    return <div className="flex items-center gap-1.5">
      <TextField className={operative[field] !== undefined ? editedField : undefined} fullWidth type="date" size="small" label={label} value={dateValue(field)}
        disabled={!allowOperative} error={invalid} helperText={message}
        FormHelperTextProps={{sx: {color: message && !invalid ? 'warning.main' : undefined}}}
        slotProps={{inputLabel: {shrink: true}}} onChange={event => editOperative(field, event.target.value)}/>
      <FisDeviationBadge person={person} field={field}/>
    </div>;
  };
  const roomTypeValue = operative.roomType ?? person.roomType ?? '';
  const reviewHistory = (session?.history ?? []).filter(event => {
    if (!event.description || !['OPERATIVE_ACCOMMODATION_MANUAL', 'OFFICIAL_FIELD_REVIEW',
      'ACCOMMODATION_REQUIREMENT_MANUAL'].includes(event.type)) return false;
    try {
      return JSON.parse(event.description)?.personKey === person.matchKey;
    } catch {
      return false;
    }
  });
  const rateProtected = person.accommodationRateSource === 'APPROVAL'
    || person.accommodationRateApprovalId != null || Boolean(person.accommodationRateApprovalIds?.length)
    || ['NO_DISPO', 'NO_ROOM', 'UNRESOLVED'].includes(requirement.accommodationRequirement ?? '');
  return <EnterpriseDialog open title={`${person.firstname} ${person.lastname}`} size="medium" busy={busy} onClose={onClose}
    actions={<EnterpriseDialogActions cancelLabel="Schließen" submitLabel="Speichern & weiter"
      busy={busy} submitDisabled={!canSave} onCancel={onClose} onSubmit={() => void save(true)}
      secondary={hasChanges && <OpsButton disabled={busy} onClick={() => choose(null)}>Änderung verwerfen</OpsButton>}/>}>
    {reviewNeeded && <div className="mb-3 flex flex-wrap items-center gap-2 text-sm" role="status">
      <span>{reviewNeeded}</span>
      {onRecheck && <OpsButton disabled={busy} onClick={() => void onRecheck().catch(failure => {
        setError(failure instanceof Error ? failure.message : 'Die gemeinsame Prüfung konnte nicht geöffnet werden.');
      })}>Gemeinsam prüfen</OpsButton>}
    </div>}
    {(['arrivalDate', 'departureDate', 'roomType', 'sharedWithName'] as const).filter(field =>
      person.operativeAccommodationDeviations?.[field]?.reviewRequired && person[field] != null).map(field =>
      <label key={field} className="mb-2 flex items-center gap-2 text-sm">
        <input type="checkbox" disabled={!allowOperative
          || (['arrivalDate','departureDate'].includes(field) && Boolean(person.sharedOfficialReview?.fields.stay))}
          checked={confirmedFields.includes(field)} onChange={event => {
            const fields = event.target.checked ? [...confirmedFields, field] : confirmedFields.filter(item => item !== field);
            choose({field: 'confirmOperativeFields', value: fields.length ? fields : undefined});
          }}/>
        {{arrivalDate:'Anreise',departureDate:'Abreise',roomType:'Zimmertyp',sharedWithName:'Zimmerpartnerwunsch'}[field]} {String(operative[field] ?? person[field])} gegenüber den aktuellen Quellen ausdrücklich bestätigen
      </label>)}
    {officialReview && (['function', 'stay'] as const).map(field => {
      const review = officialReview.fields[field];
      if (!review) return null;
      const draft = correction.official ?? [];
      const decision = draft.find(item => item.field === field) ?? review.decision;
      const disabled = !canWrite || busy || review.blocked;
      const select = (origin: string, value?: SharedOfficialDecision['value']) =>
        choose({field: 'official', value: [...draft.filter(item => item.field !== field),
          {field, origin, value, fingerprint: review.fingerprint}]});
      const manual = typeof decision?.value === 'object' ? decision.value : undefined;
      return <fieldset key={field} className="mb-3 space-y-2">
        <TextField className={draft.some(item => item.field === field) ? editedField : undefined}
          select fullWidth size="small" label={field === 'function' ? 'Funktion' : 'Aufenthalt'}
          value={decision?.origin === 'MANUAL' && field === 'function' ? String(decision.value) : decision?.origin ?? ''}
          disabled={disabled} error={errorField === field || !decision && blocked}
          helperText={errorField === field ? error : review.blocked ? 'Geschützte Angaben zuerst klären.'
            : !decision && blocked ? (field === 'function' ? 'Operative Funktion wählen.' : 'Aufenthalt festlegen.') : undefined}
          onChange={event => {
            const origin = event.target.value;
            select(officialReview.sources.some(source => source.family === origin) ? origin : 'MANUAL',
              field === 'function' ? origin : {arrivalDate: '', departureDate: ''});
          }}>
          {officialReview.sources.map(source => <MenuItem key={source.family} value={source.family}
            disabled={field === 'stay' && (!source.arrivalDate || !source.departureDate || source.arrivalDate >= source.departureDate)}>
            {source.family} · {field === 'function' ? source.function : `${source.arrivalDate} – ${source.departureDate}`}
          </MenuItem>)}
          {field === 'function' ? officialReview.roles.map(role => <MenuItem key={role} value={role}>{role}</MenuItem>)
            : <MenuItem value="MANUAL">Eigenen Zeitraum eingeben</MenuItem>}
        </TextField>
        {field === 'stay' && decision?.origin === 'MANUAL' && <div className="grid gap-2 sm:grid-cols-2">
          {(['arrivalDate', 'departureDate'] as const).map(key => <TextField key={key} type="date" size="small"
            label={key === 'arrivalDate' ? 'Anreise' : 'Abreise'} disabled={disabled}
            slotProps={{inputLabel: {shrink: true}}} value={manual?.[key] ?? ''}
            error={Boolean(invalidOfficialStay && (key === 'departureDate' || !manual?.arrivalDate))}
            helperText={invalidOfficialStay && key === 'departureDate' ? 'Abreise muss nach der Anreise liegen.' : undefined}
            onChange={event => select('MANUAL', {arrivalDate: manual?.arrivalDate ?? '', departureDate: manual?.departureDate ?? '', [key]: event.target.value})}/>)}
        </div>}
      </fieldset>;
    })}
    <PersonControlDetails person={person} preview={preview} control={session?.importControl} findings={findings}
      sectionFields={sectionDraft && <section aria-label="Aufenthalte" className="space-y-3">
        {sectionDraft.map((row, index) => {
          const overlap = Boolean(row.checkInDate && row.checkOutDate && sectionDraft.some(other =>
            other !== row && row.checkInDate < other.checkOutDate && other.checkInDate < row.checkOutDate));
          const dateErrors = {
            checkInDate: !row.checkInDate ? 'Anreise fehlt.' : overlap ? 'Aufenthalte überschneiden sich.' : undefined,
            checkOutDate: !row.checkOutDate || row.checkOutDate <= row.checkInDate ? 'Abreise muss nach der Anreise liegen.' : undefined,
          };
          const invalidPartner = Boolean(row.sharedWithName?.trim() && row.roomType !== 'Double shared');
          const change = (patch: Partial<OperativeStaySegment>) => choose({field: 'staySections',
            value: sectionDraft.map((item, i) => i === index ? {...item, ...patch} : item)});
          const disabled = !canWrite || busy || !canEditSections;
          return <fieldset key={row.id ?? row.family ?? index} className="space-y-2 border-t pt-2">
            <legend className="text-sm font-semibold">Aufenthalt {index + 1}{row.family ? ` · ${row.family}` : ''}</legend>
            <div className="grid gap-3 sm:grid-cols-2">
              {(['checkInDate', 'checkOutDate'] as const).map((field, i) => <TextField key={field} type="date" size="small"
                label={i ? 'Abreise' : 'Anreise'} value={row[field]} disabled={disabled}
                error={Boolean(dateErrors[field])} helperText={dateErrors[field]}
                slotProps={{inputLabel: {shrink: true}}} onChange={event => change({[field]: event.target.value})}/>)}
              <TextField select size="small" label="Zimmertyp" value={row.roomType} disabled={disabled}
                onChange={event => change({roomType: event.target.value})}>
                {operativeRoomTypeOptions.map(option => <MenuItem key={option.value} value={option.value}>{option.label}</MenuItem>)}
              </TextField>
              <TextField size="small" label="Zimmerpartnerwunsch" value={row.sharedWithName ?? ''} disabled={disabled}
                error={invalidPartner} helperText={invalidPartner ? 'Partnerwunsch nur im gemeinsamen Doppelzimmer.' : undefined}
                slotProps={{inputLabel: {shrink: true}, htmlInput: {maxLength: 200}}} onChange={event => change({sharedWithName: event.target.value})}/>
            </div>
            {!disabled && sectionDraft.length > 1 && <OpsButton onClick={() => choose({field: 'staySections',
              value: sectionDraft.filter((_, i) => i !== index)})}>Aufenthalt entfernen</OpsButton>}
          </fieldset>;
        })}
        {canEditSections && canWrite && sectionDraft.length < 30 && <OpsButton disabled={busy} onClick={() => choose({field: 'staySections',
          value: [...sectionDraft, {checkInDate: '', checkOutDate: '', roomType: 'Double shared'}]})}>Aufenthalt hinzufügen</OpsButton>}
      </section>}
      sourceDetails={<><FisAccommodationRequests requests={person.reportedAccommodationRequests} operative={person}
          confirmationRequired={needIssue || sharedNeedIssue} actionLabel="Vorschlag ins Formular übernehmen"
          selected={selectedSuggestion} onSelect={canWrite && !officialReview && !sections && (canDecideRequirement || !paired && !stayBlocked) ? selectSuggestion : undefined} disabled={() => busy}/>
        {reviewHistory.map(event => <details key={event.id} className="mt-1">
          <summary>{event.title} · {event.user} · {new Date(event.timestamp).toLocaleString('de-AT')}</summary>
          <pre className="whitespace-pre-wrap">{event.description}</pre>
        </details>)}
      </>}
      suggestions={suggestionNotice && <>{suggestionNotice && <p role="status" className="text-sm text-[var(--ops-warning)]">{suggestionNotice}</p>}
      </>}
      dates={officialReview?.fields.stay ? <></> : <div className="grid gap-2 sm:grid-cols-2">{dateField('arrivalDate', 'Anreise')}{dateField('departureDate', 'Abreise')}</div>}
      roomType={<div className="flex items-center gap-1.5">
        <TextField className={operative.roomType !== undefined ? editedField : undefined} id="import-operative-room-type" select fullWidth size="small" label="Zimmertyp" value={roomTypeValue}
          slotProps={{inputLabel: {shrink: true}, select: {notched: true, SelectDisplayProps: {'aria-label': 'Zimmertyp'}}}}
          disabled={!allowOperative || requirement.accommodationRequirement !== 'REQUIRED'}
          error={errorField === 'roomType' || Boolean(!operative.roomType && fieldMessage('roomType'))} helperText={fieldMessage('roomType')}
          onChange={event => editOperative('roomType', event.target.value)}>
          {roomTypeValue && !isOperativeRoomType(roomTypeValue) && <MenuItem value={roomTypeValue} disabled>{roomTypeValue}</MenuItem>}
          {operativeRoomTypeOptions.map(({value, label}) => <MenuItem key={value} value={value}>{label}</MenuItem>)}
        </TextField>
        <FisDeviationBadge person={person} field="roomType"/>
      </div>}
      requirement={<>
        {!sections && requirement.accommodationRequirement !== 'NO_ROOM' && <div className="space-y-2">
          <TextField className={operative.sharedWithName !== undefined ? editedField : undefined} fullWidth size="small" label="Zimmerpartnerwunsch" slotProps={{inputLabel: {shrink: true}, htmlInput: {maxLength: 200, list: 'import-room-partner-options'}}}
            value={operative.sharedWithName ?? person.sharedWithName ?? ''}
            disabled={!allowOperative} error={errorField === 'sharedWithName' || (partnerConflict && operative.sharedWithName === undefined)}
            helperText={errorField === 'sharedWithName' ? error : partnerConflict && operative.sharedWithName === undefined ? 'Partnerwunsch prüfen oder offenlassen.' : undefined}
            onChange={event => editOperative('sharedWithName', event.target.value)}/>
          <datalist id="import-room-partner-options">
            {preview.people.filter(candidate => candidate.matchKey !== person.matchKey).map(candidate =>
              <option key={candidate.matchKey} value={`${candidate.lastname}, ${candidate.firstname}`}/>)}
          </datalist>
          <OpsButton disabled={!allowOperative}
            onClick={() => choose({field: 'operative', value: {...operative, sharedWithName: ''}})}>
            Partnerfrage offenlassen
          </OpsButton>
        </div>}
        <div className="flex items-center gap-1.5"><div className={`min-w-0 flex-1 ${correction.requirement !== undefined ? editedField : ''}`}><AccommodationRequirementField person={requirement} hiddenProvenance allowNoDispo
          error={errorField === 'accommodationRequirement' || (needIssue || bookedNeedConflict || sharedNeedIssue) && correction.requirement === undefined}
          disabled={!canWrite || !canDecideRequirement || busy}
          unresolvedOnlyNoDispo={person.accommodationRequirement === 'UNRESOLVED' && !person.unresolvedSourceAccommodation} onChange={value => choose({field: 'requirement', value: value === (person.accommodationRequirement ?? 'REQUIRED') ? undefined : value})}/></div>
          {correction.requirement === undefined && <FisDeviationBadge person={person} field="requirement"/>}</div>
        {person.accommodationRequirementSource === 'MANUAL' && <OpsButton disabled={!canWrite || busy || person.accommodationRequirement === 'UNRESOLVED'}
          onClick={() => choose({field: 'requirement', value: null})}>Zurück zur FIS-Meldung</OpsButton>}
        {bookedNeedConflict && <OpsButton disabled={!canWrite || busy}
          onClick={() => choose({field: 'requirement', value: 'REQUIRED'})}>Unterkunft und Buchung beibehalten</OpsButton>}
        {person.accommodationRequirementSource !== 'MANUAL' && needIssue && !stayBlocked && !busy && person.accommodationRequirement !== 'UNRESOLVED' && <OpsButton disabled={!canWrite}
          onClick={() => choose({field: 'requirement', value: person.accommodationRequirement || 'REQUIRED'})}>Angezeigten Bedarf bestätigen</OpsButton>}

        {correction.requirement === 'REQUIRED' && person.unresolvedSourceAccommodation && paired &&
          !suggestionNotice && <p className="text-sm text-[var(--ops-warning)]">Partnerwunsch bleibt offen.</p>}
        {deferredByReview && <p className="text-sm text-[var(--ops-warning)]">
          {person.reportedAccommodationRequests?.map(request => `${request.family} · ${requirementLabel(fisAccommodationRequirement(request) ?? undefined)}`).join(' / ')}
        </p>}
        {person.unresolvedSourceAccommodation && correction.requirement === undefined && <OpsButton disabled={!canWrite || busy}
          onClick={() => choose({field: 'requirement', value: 'UNRESOLVED'})}>Unterkunft offenlassen</OpsButton>}
        {stagedOpen && <OpsButton disabled={!canWrite} onClick={() => choose({field: 'requirement', value: null})}>
          Offene Übernahme zurücknehmen
        </OpsButton>}
        {canDefer && !person.unresolvedSourceAccommodation && <OpsButton disabled={!canWrite || busy}
          onClick={() => choose({field: 'requirement', value: 'UNRESOLVED'})}>{stagedOpen && hasSharedDeferralConflict ? 'Gemeinsame offene Übernahme bestätigen' : partnerConflict && !sections ? 'Unterkunft ohne Partnerentscheidung offen übernehmen' : 'Unterkunft offen übernehmen'}</OpsButton>}
        {correction.requirement === 'UNRESOLVED' && <p className="text-sm text-[var(--ops-warning)]">Zimmerzuweisung erst nach der Klärung möglich.</p>}
        {correction.requirement === null && <p className="text-sm">Beim Speichern wird der Quellwert erneut geprüft.</p>}
        {error && errorField === 'accommodationRequirement' && <p role="alert" className="text-sm text-[var(--ops-error)]">{error}</p>}
      </>}
      tariff={<div className={correction.rate ? editedField : undefined}>
        <AccommodationRateField compact decision={person} error={errorField === 'accommodationRateCategory' ? error : undefined} value={correction.rate ?? person.accommodationRateCategory}
          disabled={!canWrite || rateProtected || busy}
          onChange={value => choose({field: 'rate', value: value === (person.accommodationRateCategory ?? 'STANDARD') ? undefined : value})}/>
      </div>}/>
    {hasChanges && <TextField sx={{mt: 2}} fullWidth size="small" label="Bemerkung (optional)" value={reason}
      disabled={busy} slotProps={{htmlInput: {maxLength: 500}}} onChange={event => setReason(event.target.value)}/>}
    {error && !errorField && <p role="alert" className="text-sm text-[var(--ops-error)]">{error}</p>}
    {saveNotice && <p role="status" className="mt-2 text-sm">{saveNotice}</p>}
    {saved && !saveNotice && <p role="status" className={`mt-2 text-sm ${blocked ? 'text-[var(--ops-warning)]' : 'text-[var(--ops-success)]'}`}>
      {blocked ? `Gespeichert. Noch offen: ${[...new Set(blockers.map(findingField))].join(', ')}.` : 'Gespeichert und erneut geprüft. Für diese Person sind keine Konflikte mehr offen.'}
      {!blocked && preview.errors.length > 0 && ' In der Meldung sind noch Fehler offen.'}
    </p>}
  </EnterpriseDialog>;
}
export function CompetitionDistribution({grouped=false,control,preview,nation,onPeople,focusSport}:{nn?:NNPlanningControls;grouped?:boolean;control?:ImportControl;preview?:FisImportPreview;nation?:string;onPeople?:(filter:QuotaPeopleFilter)=>void;focusSport?:boolean}) {
 const tableRef=useRef<HTMLDivElement>(null);
 useEffect(()=>{if(focusSport)tableRef.current?.querySelector('[data-sport-review="true"]')?.scrollIntoView({block:'center'});},[focusSport,control,nation]);
 if(!control||!preview)return null;
 const athletes=preview.people.filter(p=>p.function?.toLowerCase()==='athlete'&&(!nation||p.nationCode===nation));
 const keys=new Set(athletes.map(p=>p.matchKey));
 const people=control.people.filter(p=>keys.has(p.personKey));
 const participating=control.competitions.filter(c=>people.some(p=>p.competitions.some(m=>m.id===c.id)));
 // Pair display rows only; rule values and assessments remain server-owned.
 const competitions=control.competitions.filter(c=>participating.some(p=>p.group===c.group&&disciplineDisplayName(p.name)===disciplineDisplayName(c.name)));
 if(!competitions.length)return null;
 const reviewIds=new Set(sportClarifications(control,nation).map(row=>row.id));
 const groups=[...new Set(competitions.map(c=>c.group))];
 const counts=(ids:Set<string>)=>{
  const members=people.filter(p=>p.competitions.some(c=>ids.has(c.id)));
  const personKeys=new Set(members.map(p=>p.personKey));
  const list=athletes.filter(p=>personKeys.has(p.matchKey));
  return [list.filter(p=>p.gender==='M').length,list.filter(p=>p.gender==='F'||p.gender==='W').length,list.length];
 };
 const entries=(ids:Set<string>)=>[0,1].map(i=>{
  const competition=competitions.find(c=>ids.has(c.id)&&(i===0?c.gender==='M':['F','W'].includes(c.gender??'')));
  const entry=competition?.sportEntries?.find(row=>row.nation===nation);
  return {competition,reported:entry?.reported??counts(ids)[i],entry};
 });
 const cells=(ids:Set<string>)=>{
  const genders=entries(ids);
  const team=competitions.filter(c=>ids.has(c.id)).flatMap(c=>c.sportEntries??[]).find(row=>row.nation===nation&&row.status==='TEAM_RULE');
  const assessed=genders.filter(row=>row.reported>0);
  const review=assessed.some(({entry})=>entry?.status==='REVIEW_REQUIRED'||(entry?.unverifiedAdditional??0)>0||(entry?.sharedPoolUnverifiedAdditional??0)>0);
  const missing=!assessed.length||assessed.some(({entry})=>!entry?.status||entry.status==='INCOMPLETE'||entry.regularMax==null||(entry.aboveRegular>0&&!entry.unverifiedAdditional&&!entry.champions.length));
  const champion=assessed.some(row=>row.entry?.status==='TITLE_COVERED');
  const hint=[...(team?[team]:[]),...genders.flatMap(row=>row.entry?[row.entry]:[])].map(entry=>`${entry.reason??'Gespeicherte Sportbewertung.'} Endgültige FIS-Zuteilung nicht bestätigt.${entry.sharedPoolReported!==null?` Gemeinsamer Slopestyle-/Big-Air-Pool: ${entry.sharedPoolReported} eindeutige Personen dieses Geschlechts / ${entry.sharedPoolRegularMax??'—'} regulär.`:''}${entry.champions.length?` Titelquelle: ${entry.champions.map(c=>c.source).join(', ')}`:''}`).join(' ')||'Keine eindeutige gespeicherte Wettbewerbsbewertung.';
  const action=(label:string,personKeys:string[],description:string)=>onPeople&&nation&&personKeys.length?<button type="button" className="text-left underline decoration-dotted underline-offset-2" style={{fontSize:'inherit',fontWeight:'inherit'}} aria-label={description} onClick={()=>onPeople({nation,role:'athletes',personKeys})}>{label}</button>:label;
  const explanations=genders.filter(({entry,reported})=>reported>0&&entry&&entry.status!=='INCOMPLETE'&&(entry.unverifiedAdditional>0||(entry.sharedPoolUnverifiedAdditional??0)>0||(entry.aboveRegular>0&&entry.champions.length>0)||entry.status==='REVIEW_REQUIRED'));
  const chip=<span data-tone={team||missing?'neutral':review?'warning':'success'} className={`min-w-0 whitespace-normal text-xs [overflow-wrap:anywhere] ${review?'text-[var(--ops-warning)]':'text-[var(--ops-text-muted)]'}`}>
   {team?'Teamwettbewerb – gesonderte Regel':<>
    {missing&&<span className="block">Bewertung unvollständig</span>}
    {!missing&&!review&&!champion&&'Innerhalb der Grenze'}
    {explanations.map(({entry,competition},i)=>{
     const title=entry.unverifiedAdditional>0?entry.championStarters:entry.aboveRegular;
     const gender=competition?.gender==='M'?'Männer':'Frauen';
     return <span key={i} className="block">{gender}: {title>0&&entry.champions.length>0&&<>{action(`${entry.regularMax} regulär + ${title} WM`,entry.champions.map(c=>c.personKey),`${competition?.name}: verifiziertes Weltmeisterrecht – Personen anzeigen`)}{entry.unverifiedAdditional>0?' · ':''}</>}
      {entry.unverifiedAdditional>0&&action(`${entry.unverifiedAdditional} zusätzliche ${entry.unverifiedAdditional===1?'Meldung':'Meldungen'} klären`,entry.personKeys,`${competition?.name}: zusätzliche Meldungen klären – Personen anzeigen`)}
      {(entry.sharedPoolUnverifiedAdditional??0)>0&&<span className="block">{action(entry.unverifiedAdditional>0?'Gemeinsamen Pool ebenfalls klären':`Gemeinsamer Pool: ${entry.sharedPoolUnverifiedAdditional} zusätzliche ${entry.sharedPoolUnverifiedAdditional===1?'Person':'Personen'} klären`,entry.poolPersonKeys??entry.personKeys,`${competition?.name}: gemeinsamen Pool klären – Personen anzeigen`)}</span>}
      {entry.status==='REVIEW_REQUIRED'&&!entry.unverifiedAdditional&&!entry.sharedPoolUnverifiedAdditional&&'Zusätzliche Meldungen klären'}
     </span>;
    })}
   </>}
  </span>;
  return <>
   {genders.map(({competition,reported,entry},i)=>{
    const aboveRegular=entry&&entry.regularMax!=null&&entry.status!=='INCOMPLETE'&&entry.status!=='TEAM_RULE'&&(entry.aboveRegular??0)>0;
    return <td key={i} className="whitespace-nowrap px-1 py-1 text-right tabular-nums sm:px-2">
    {onPeople&&nation&&entry?<button type="button" className="ops-import-link" style={{fontSize:'inherit'}} aria-label={`${competition?.name}: ${reported} Athleten anzeigen`} onClick={()=>onPeople({nation,role:'athletes',personKeys:entry.personKeys,competition:competition?.name})}>{reported}</button>:reported} / {aboveRegular?<Tooltip title={`${reported} gemeldet, ${entry.regularMax} regulär erlaubt. ${entry.status==='TITLE_COVERED'?'Verifiziertes Weltmeisterrecht berücksichtigt.':'Sportliche Übermeldung prüfen.'}`}><span tabIndex={0} className="font-semibold text-[var(--ops-warning)]">{entry.regularMax}</span></Tooltip>:entry?.regularMax??'—'}

   </td>;})}
   <td className="ops-table-wrap px-1 py-1 sm:px-2 [&_svg]:hidden sm:[&_svg]:block" title={hint}>{chip}</td>
  </>;
 };

 return <div ref={tableRef} className="min-w-0 overflow-x-auto" role="region" tabIndex={0} aria-label="Wettbewerbsteilnehmer – Tabelle horizontal scrollbar">
  <table className="w-full table-fixed text-[11px] sm:table-auto sm:text-sm"><caption className="pb-2 text-left text-xs text-[var(--ops-text-muted)]">Sportliche Meldungen · FIS-Zuteilung nicht bestätigt</caption>
   <colgroup><col className="w-[24%] sm:w-auto"/><col className="w-[18%] sm:w-auto"/><col className="w-[18%] sm:w-auto"/><col className="w-[40%] sm:w-auto"/></colgroup>
   <thead><tr><th scope="col" rowSpan={2} className="ops-table-wrap px-1 py-2 text-left sm:px-2">Wettbewerb</th><th scope="colgroup" colSpan={2} className="ops-table-wrap px-1 py-1 text-center font-normal sm:px-2">Gemeldete Starts / regulär</th><th scope="col" rowSpan={2} className="ops-table-wrap px-1 py-2 text-left sm:px-2">Bewertung</th></tr><tr>{['Männer','Frauen'].map(label=><th scope="col" key={label} className="px-1 pb-2 text-right sm:px-2">{label}</th>)}</tr></thead>
   <tbody>{(grouped?groupImportItems(groups,group=>({area:quotaImportPlacement(group??'',control).area})):[{area:'',items:groups}]).map(section=><Fragment key={section.area}>{grouped&&<tr><th scope="rowgroup" colSpan={4} className="bg-[var(--ops-surface-elevated)] px-1 py-2 text-left sm:px-2">{section.area}</th></tr>}{section.items.map(group=>{
    const list=competitions.filter(c=>c.group===group);
    const names=[...new Set(list.map(c=>disciplineDisplayName(c.name)))];
    return <Fragment key={group??'unknown'}>
     <tr className="border-t border-[var(--ops-divider)]"><th scope="rowgroup" colSpan={4} className="ops-table-wrap px-1 py-2 text-left sm:px-2">{group||'Nicht zugeordnet'}</th></tr>
     {names.map(name=><tr key={name} data-sport-review={list.some(c=>disciplineDisplayName(c.name)===name&&reviewIds.has(c.id))} className={list.some(c=>disciplineDisplayName(c.name)===name&&reviewIds.has(c.id))?'border-l-2 border-l-[var(--ops-warning)]':undefined}><th scope="row" className="ops-table-wrap py-1 pl-1 pr-1 text-left font-normal sm:pl-5 sm:pr-2">{name}</th>{cells(new Set(list.filter(c=>disciplineDisplayName(c.name)===name).map(c=>c.id)))}</tr>)}
    </Fragment>;
   })}</Fragment>)}</tbody>
  </table>
  <p className="mt-2 text-xs text-[var(--ops-text-muted)]">Keine FIS-Startfreigabe. Wettbewerbe nicht addieren.</p>
 </div>;
}
