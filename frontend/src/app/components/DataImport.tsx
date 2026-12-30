import {groupImportHistory, importHistoryDocument, importHistoryTitle, type ImportHistoryEvent} from '../services/importHistory';
import { concreteRoomDemand, excelDemandRecords } from '../services/planningCalculations';
import type {AccommodationRequirement, NNPlanningControls} from '../types';
import {OfficialLinkDialog,type OfficialLinkProposal} from './OfficialLinkDialog';
import {ImportClarifications} from './ImportClarifications';
import {importFindings,findingField,nextImportCorrectionPerson,personFamilies,sourceFamily} from '../services/importFindings';
import { usePermissions } from '../auth/AuthProvider';
import { NationClarificationDialog } from './NationClarificationDialog';
import {stayWindowText,stayWindowDetails} from '../services/stayWindow';
import {deferredImportPersonKeys,familyImportPlacement,quotaImportPlacement,groupImportItems,personImportPlacement,roomImportPlacement,singleRoomSummary,sportClarifications,importListFilters,personMatchesImportFilter,roomMatchesImportFilter,roomNeedsPartner,personMatchesQuotaFilter,type QuotaPeopleFilter,type ImportListFilter} from '../services/importHints';
import {ImportPersonDialog,type ImportPersonCorrection} from './ImportControl';
import type {ImportControl} from '../types';
import { useActiveEvent, useActiveEventBlocker } from '../events/ActiveEventProvider';
import { AccommodationRateProvenance } from './AthleteTariffSelection';
import { QuotaOverviewDialog, AthleteQuotaPreviewStatus } from './QuotaOverviewDialog';
import {stayWindowRowText,stayWindowNights} from '../services/stayWindow';
import { ImportChangePlan } from './ImportChangePlan';
import { importReviewRequest } from '../services/importReview';
import { FisDeviationBadge } from './AccommodationRequirementField';
import { requirementLabel } from '../services/accommodationRequirement';
import type { SingleRoomQuotaExemptReason } from '../types';
import { Fragment, type ReactNode, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useBlocker, useSearchParams } from 'react-router';
import { Snackbar, Tooltip, ToggleButton, ToggleButtonGroup } from '@mui/material';
import { AlertTriangle, CheckCircle, Crown, FileCheck2, Loader2, RefreshCcw, Upload, XCircle } from 'lucide-react';

import { api } from '../services/api';
import { currentPreviewDetail, fisUploadPairs, fisUploadSlot, nationReviewSelection, type FisUploadFile } from '../services/importPreview';
export { nationReviewSelection } from '../services/importPreview';
import { archiveImportSessionChecked, importConfirmationMessage, importErrorMessage } from '../services/importConfirmation';
import { competitionDisplayName, competitionSearchText, competitionSummary, competitionMembershipList, previewEventGroupLabel, sportAreaLabel, sportAreaValue } from '../services/competitionPresentation';
import type { FisImportIssue, FisImportPreview, ImportChange } from '../types';
import { closedImportStatuses, hasOpenSubmissions, importQueueSession, IMPORT_SESSION_STATUS, type ImportQueueSession, type ImportSession, type NationClarification } from '../data/importSessions';
import { ContentCard, EmptyState, EnterpriseDialog, InfoPanel, OpsButton, PageHeader, SplitPageLayout, SectionHeader, StatusChip } from '../design-system';
import { ImportQueue } from './ImportQueue';
import { buildOperationsTask, OperationsDecisionDialog, OperationsTaskRow, type OperationsTask } from './OperationsDecisionDialog';
import { ImportDecisionDialog } from './ImportDecisionDialog';
import { ActivitySummaryCard } from './activity';
import { SingleRoomStatusBadge, type SingleRoomStatus } from './SingleRoomStatusBadge';

const REQUIRED_FILE_HINTS = ['ENTRIES-LIST', 'ENTRIES-ROOM-LIST-DETAILED'];
type WorkflowStep = { id: string; label: string; complete: boolean; current: boolean };
type Detail = { title: string; focusSport?:boolean; subtitle?: string; issues?: FisImportIssue[]; rows?: ReactNode[][]; headers?: string[] };

const PEOPLE_HEADERS=['Name','Nation','Disziplin','Funktion','Unterkunftsbedarf','Aufenthalte','Unterkunftstarif','EZ-Status','Importstatus'];

type VisibleImportStatus = 'Neu' | 'Entfernt' | 'Aufenthalt geändert' | 'Zimmerpartner geändert' | 'Zimmer erstellt' | 'Zimmer entfernt' | 'Disposition prüfen' | 'Stammdaten prüfen';
const statusTone: Record<VisibleImportStatus, 'primary'|'info'|'warning'|'error'> = {
  Neu: 'primary', Entfernt: 'warning', 'Aufenthalt geändert': 'info', 'Zimmerpartner geändert': 'primary',
  'Zimmer erstellt': 'primary', 'Zimmer entfernt': 'warning',
  'Disposition prüfen': 'warning', 'Stammdaten prüfen': 'error',
};
const importStatuses = (statuses: VisibleImportStatus[]) => statuses.length ? <span className="flex flex-wrap gap-1">{[...new Set(statuses)].map(status => <StatusChip key={status} tone={statusTone[status]}>{status}</StatusChip>)}</span> : null;

function importScopeLabel(preview: FisImportPreview | null): string {
  const scope = preview?.replacementScope;
  return preview?.submissionSources ? 'Erfasster Nationsentwurf' : scope?.kind === 'SPORT_FAMILY' ? `Teilmeldung · ${scope.family === 'Snowboard' ? 'Snowboard (SB)' : 'Freestyle / Freeski (FS)'}`
    : scope?.kind === 'FULL_NATION' ? 'Sonderaktion · vollständiger Nationsersatz' : '';
}

type UploadHandler = (files: FileList | File[] | null, replaceIndex?: number) => void;

export function DataImport() {
  const [officialProposal,setOfficialProposal]=useState<OfficialLinkProposal|null>(null);
  const reportImportError=(e:unknown,fallback:string)=>{
    const issue=e as {error?:string;details?:OfficialLinkProposal};
    if(issue?.error==='OFFICIAL_IDENTITY_REVIEW_REQUIRED'&&issue.details?.token){setOfficialProposal(issue.details);setError(null);return;}
    setError(importErrorMessage(e,fallback));
  };
  const permissions = usePermissions();
  const importAllowed = permissions.canManageImports;
  const [searchParams, setSearchParams] = useSearchParams();
  const [selected, setSelected] = useState<ImportSession | null>(null);
  const [closingSession,setClosingSession]=useState<ImportQueueSession|null>(null);
  const [closeError,setCloseError]=useState<string|null>(null);
  const [sessions, setSessions] = useState<ImportQueueSession[]>([]);
  const [files, setFiles] = useState<File[]>([]);
  const [fileAssignments, setFileAssignments] = useState<FisUploadFile[]>([]);
  const [uploadedFiles, setUploadedFiles] = useState<{sessionId:string;files:File[];assignments:FisUploadFile[]}|null>(null);
  const [fullReplacement,setFullReplacement]=useState(false);
  const [preview, setPreview] = useState<FisImportPreview | null>(null);

  const [loading, setLoading] = useState(false), [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null), [success, setSuccess] = useState<string | null>(null);
  const [personKey,setPersonKey]=useState<string|null>(null);
  const [personNotice,setPersonNotice]=useState<string|null>(null);
  const [personFilter,setPersonFilter]=useState<ImportListFilter>('all');
  const [displayFamily,setDisplayFamily]=useState<'all'|'Freestyle'|'Snowboard'>('all');
  const [grouped,setGrouped]=useState(true);
  const [personSearch,setPersonSearch]=useState('');
  const [quotaPeopleFilter,setQuotaPeopleFilter]=useState<QuotaPeopleFilter|null>(null);
  const personDialogAfterReview = useRef<{sessionId: string; versionId: string | null; personKey: string}>();
  useEffect(() => {
    const continuation = personDialogAfterReview.current;
    personDialogAfterReview.current = undefined;
    setGrouped(true);
    setPersonKey(continuation && continuation.sessionId === selected?.id
      && continuation.versionId === selected?.currentVersionId ? continuation.personKey : null);
    setPersonFilter('all');
    setPersonSearch('');
    setQuotaPeopleFilter(null);
  }, [selected?.id, selected?.currentVersionId]);
  useEffect(()=>setDisplayFamily('all'),[selected?.id]);
  const requestedArea = searchParams.get('area');
  const workspace = requestedArea === 'Aufgaben' || requestedArea === 'Übersicht' || requestedArea === 'Import'
    ? requestedArea : selected && closedImportStatuses.has(selected.status) ? 'Übersicht' : 'Import';
  const setWorkspace = (area: 'Aufgaben' | 'Import' | 'Übersicht') => {
    const next = new URLSearchParams(searchParams);
    if (selected) next.set('sessionId', selected.id);
    next.set('area', area);
    setSearchParams(next, {replace:true});
  };
  const workspaceScroll = useRef<HTMLDivElement>(null);
  const [questionAnchor, setQuestionAnchor] = useState<string | null>(null);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [taskSaveError, setTaskSaveError] = useState<{id: string; message: string} | null>(null);
  const [activeTask, setActiveTask] = useState<OperationsTask | null>(null);
  const [shownDecisionId, setShownDecisionId] = useState<string | null>(searchParams.get('decisionId'));
  const [question,setQuestion]=useState<{action:'OPEN'|'REPLY'|'RESOLVE';item?:NationClarification;initialPersonKeys?:string[]}|null>(null);
  const [questionBusy,setQuestionBusy]=useState(false);
  useEffect(()=>{setQuestion(null);},[selected?.id,selected?.currentVersionId]);
  const openQuestion=(action:'OPEN'|'REPLY'|'RESOLVE',item?:NationClarification)=>setQuestion({action,item});
  const [savingTask, setSavingTask] = useState(false);
  const [takeover, setTakeover] = useState<(Awaited<ReturnType<typeof api.getImportTakeover>> & {sessionId: string}) | null>(null);
  const { eventId } = useActiveEvent();
  useActiveEventBlocker(Boolean(selected || preview || files.length || loading || confirming || savingTask), 'Bitte den laufenden Import-Review zuerst abschließen oder verlassen.');

  const updateQueue = (updated: ImportSession) => {
    const summary = importQueueSession(updated);
    setSessions(rows => {
      const current = rows.find(row => row.id === summary.id);
      const next = {...summary,
        importedAt: summary.importedAt ?? current?.importedAt,
        unresolvedAccommodationCount: summary.unresolvedAccommodationCount ?? current?.unresolvedAccommodationCount,
        matchesDecision: current?.matchesDecision};
      const updatedRows = rows.map(row => row.id === next.id ? next
        : row.nation === next.nation && summary.unresolvedAccommodationCount !== undefined
          ? {...row, unresolvedAccommodationCount: summary.unresolvedAccommodationCount} : row);
      return current ? updatedRows : [next, ...updatedRows];
    });
  };
  useEffect(() => { setSessions([]); }, [eventId]);
  const loadedSessionId = useRef<string | null>(null);
  const requested = searchParams.get('sessionId');
  const requestedDecision = searchParams.get('decisionId');
  const requestedNation = searchParams.get('nation');
  const requestedPerson = searchParams.get('personKey');
  const openedPersonLink = useRef<string | null>(null);
  useEffect(() => { setShownDecisionId(requestedDecision); }, [requestedDecision]);
  useEffect(() => {
    if (!eventId || (requested && requested === loadedSessionId.current)) return;
    let current = true;
    void api.getImportQueue(requested ? null : requestedDecision).then(async loaded => {
      if (!current) return;
      setSessions(loaded);
      const match = requested ? loaded.find(session => session.id === requested)
        : requestedDecision ? loaded.find(session => session.matchesDecision)
        : requestedNation ? loaded.find(session => session.nation === requestedNation && !['CANCELLED','REPLACED'].includes(session.status))
        : undefined;
      if (match && match.id !== loadedSessionId.current) await selectSession(match);
    }).catch(e => {
      if (current) setError(e instanceof Error ? e.message : 'Sessions konnten nicht geladen werden');
    });
    return () => { current = false; };
  }, [eventId, requested, requestedDecision, requestedNation]);

  useEffect(() => {
    if (workspaceScroll.current) workspaceScroll.current.scrollTop = 0;
  }, [workspace, selected?.id]);
  useEffect(() => {
    if (workspace !== 'Übersicht' || !questionAnchor) return;
    const target = document.getElementById(questionAnchor);
    if (target instanceof HTMLDetailsElement) target.open = true;
    target?.scrollIntoView({block:'center'});
    target?.focus({preventScroll:true});
    setQuestionAnchor(null);
  }, [workspace, questionAnchor]);
  const showQuestion = (id = 'nation-clarifications') => {
    switchArea('Übersicht');
    setQuestionAnchor(id);
  };
  const editorOpen = Boolean(personKey || activeTask || question || officialProposal || closingSession || shownDecisionId);
  const navigationBusy = loading || confirming || savingTask || questionBusy;
  const acceptedAreaChange = useRef(false);
  const routeBlocker = useBlocker(({currentLocation,nextLocation}) => {
    if (acceptedAreaChange.current) return false;
    return (currentLocation.pathname !== nextLocation.pathname || currentLocation.search !== nextLocation.search)
      && Boolean(navigationBusy || editorOpen || files.length);
  });
  const switchArea = (area: 'Aufgaben' | 'Import' | 'Übersicht') => {
    if (area === workspace) return;
    acceptedAreaChange.current = true;
    setWorkspace(area);
    acceptedAreaChange.current = false;
  };
  useEffect(() => {
    if (routeBlocker.state !== 'blocked') return;
    if (navigationBusy || editorOpen) {
      routeBlocker.reset();
    } else if (window.confirm('Ausgewählte Dateien verwerfen und die Importansicht verlassen?')) {
      routeBlocker.proceed();
    } else {
      routeBlocker.reset();
    }
  }, [routeBlocker, navigationBusy, editorOpen]);
  const chooseSession = (session: ImportQueueSession, area?: 'Aufgaben') => {
    if (navigationBusy || editorOpen) return;
    if (session.id === selected?.id) {
      if (area) switchArea(area);
      return;
    }
    if (files.length && !window.confirm('Ausgewählte Dateien verwerfen und Nation wechseln?')) return;
    void selectSession(session, true, area);
  };

  const selectSession = async (session: Pick<ImportQueueSession, 'id'>, remember = false, area?: 'Aufgaben') => {
    setLoading(true);
    try {
      const full = await api.getImportSession(session.id, 'workspace');
      if (full.preview?.eventId && String(full.preview.eventId) !== eventId) throw new Error('Importsession gehört zu einem anderen Event.');
      loadedSessionId.current = full.id;
      if (remember) {
        acceptedAreaChange.current = true;
        setSearchParams({sessionId:full.id, ...(area ? {area} : {})}, {replace:true});
        acceptedAreaChange.current = false;
      }
      setDetail(null);
      setSelected(full); setPreview(closedImportStatuses.has(full.status)?null:full.preview ?? null);
      setFiles([]); setSuccess(null); setError(null);
      updateQueue(full);
    } catch (e) { if (!(e instanceof DOMException && e.name === 'AbortError')) reportImportError(e,'Importsession konnte nicht geladen werden.'); }
    finally { setLoading(false); }
  };

  const handleFiles = async (incoming: FileList | File[] | null, replaceIndex?: number) => {
    if (!incoming || !importAllowed || navigationBusy || editorOpen) return;
    const accepted = Array.from(incoming);
    if (accepted.length > 4 || accepted.some(f => !/\.xlsx?$/i.test(f.name))) {
      setError('Bitte höchstens vier Excel-Dateien (.xlsx, .xls) auswählen.'); return;
    }
    setLoading(true); setError(null); setSuccess(null); setFullReplacement(false);
    try {
      const inspected = accepted.length ? (await api.inspectFisFiles(accepted)).files : [];
      const saved = uploadedFiles && uploadedFiles.sessionId === selected?.id
        && (!inspected.length || uploadedFiles.assignments[0]?.nation === inspected[0].nation) ? uploadedFiles : null;
      const previous = files.length ? fileAssignments : saved?.assignments ?? [];
      const previousFiles = files.length ? files : saved?.files ?? [];
      if (replaceIndex !== undefined && inspected.length && (!previous[replaceIndex] || fisUploadSlot(inspected[0]) !== fisUploadSlot(previous[replaceIndex])))
        throw new Error('Die Ersatzdatei muss zum gewählten Sportbereich und Dateityp gehören.');
      const incomingSlots = new Set(inspected.map(fisUploadSlot));
      const retained = previous.filter(item => item.index !== replaceIndex && !incomingSlots.has(fisUploadSlot(item)));
      const next = [...retained.map(item => previousFiles[item.index]), ...accepted];
      const assignments = [...retained, ...inspected].map((item, index) => ({...item, index}));
      if (new Set(assignments.map(item => item.nation)).size > 1) throw new Error('Bitte nur Dateien derselben Nation auswählen.');
      setFiles(next); setFileAssignments(assignments); setPreview(null);
    } catch (e) { reportImportError(e, 'Dateizuordnung fehlgeschlagen.'); }
    finally {
      setLoading(false);
      const input=document.getElementById('fis-files-input') as HTMLInputElement|null;
      if(input)input.value='';
    }
  };
  const cancel = () => { setUploadedFiles(null); setFiles([]); setPreview(selected?.preview ?? null); setError(null); setSuccess(null); const input = document.getElementById('fis-files-input') as HTMLInputElement | null; if (input) input.value = ''; };
  const runPreview = async (confirmation?: {token:string;candidateKeys:string[];confirmed:true}) => { if (files.length < 2 || !eventId || navigationBusy) return; setLoading(true); setError(null); setSuccess(null); setPreview(null); try { fisUploadPairs(files, fileAssignments); const result = await api.previewFisImport(files, true, undefined, eventId, fullReplacement?'FULL_NATION':'AUTO',confirmation); setPreview(result); if(result.knownFiles)setSuccess(result.message ?? 'Bekannte Dateien erneut geprüft.'); if (result.session) { const uploaded = {...result.session, preview: result.session.preview ?? result}; loadedSessionId.current = uploaded.id; setSelected(uploaded); setUploadedFiles({sessionId:uploaded.id,files,assignments:fileAssignments}); setFiles([]); updateQueue(uploaded);
      if(result.reusedKnownFiles){
        setPreview(uploaded.preview ? {...uploaded.preview,planStale:uploaded.preview.planStale||result.knownFilesRequiresReview} : null);
        return;
      }
      const selection = !fullReplacement && (uploaded.submissions?.length??0)>1 ? nationReviewSelection(uploaded) : undefined;
      const draft = selection ? await api.recheckImportSession(uploaded.id, selection) : await api.getImportSession(uploaded.id, 'workspace');
      setSelected(draft); setPreview(draft.preview ?? null); updateQueue(draft); } } catch (e) { reportImportError(e,'Preview fehlgeschlagen'); } finally { setLoading(false); } };
  const closeSession = async () => {
    if(!closingSession)return;setConfirming(true);setCloseError(null);
    let archived: ImportSession;
    try {archived=await archiveImportSessionChecked(closingSession,api);}
    catch(e){setCloseError(e instanceof Error?e.message:'Importsession konnte nicht geschlossen werden.');setConfirming(false);return;}
    updateQueue(archived);
    if(selected?.id===archived.id){setSelected(null);setPreview(null);setFiles([]);setDetail(null);setActiveTask(null);setQuestion(null);setError(null);setSuccess(null);}
    setClosingSession(null);
    setConfirming(false);
  };
  const abortSession = async () => { if (!selected) return; setConfirming(true); setError(null); try { const restored=await api.cancelImportSession(selected.id,selected.currentVersionId); const keep=restored.status!=='CANCELLED'||Boolean(restored.submissions?.length);setSelected(keep?restored:null); setPreview(null);
      if(keep)setPreview(restored.preview??null);updateQueue(restored); setFiles([]); setSuccess('Aktuelle Prüfversion abgebrochen. Frühere Imports, Personen und Genehmigungen bleiben erhalten.'); } catch(e) { setError(e instanceof Error ? e.message : 'Importsession konnte nicht abgebrochen werden'); } finally { setConfirming(false); } };
  const openTakeover = async () => {
    if (!selected || confirming) return;
    setConfirming(true);
    setError(null);
    try {
      const prepared = await api.getImportTakeover(selected.id);
      if (prepared.versionId !== selected.currentVersionId || prepared.reviewedDigest !== preview?.changePlan?.digest) {
        setPreview(current => current ? {...current, planStale: true} : current);
        throw new Error('Der Prüfstand wurde geändert. Bitte erneut prüfen.');
      }
      setTakeover({...prepared, sessionId: selected.id});
    } catch (error) {
      reportImportError(error, 'Übernahme konnte nicht vorbereitet werden');
    } finally {
      setConfirming(false);
    }
  };

  const confirmTakeover = async () => {
    if (!takeover || selected?.id !== takeover.sessionId || confirming) return;
    setConfirming(true);
    setError(null);
    setSuccess(null);
    try {
      const approved = await api.approveImportSession(takeover.sessionId, {
        ...importReviewRequest(takeover.plan, takeover.plan.requiresDestructiveConfirmation),
        planDigest: takeover.reviewedDigest, takeoverDigest: takeover.plan.digest,
        expectedVersionId: takeover.versionId, acceptOpenDecisions: true,
      });
      setSelected(approved);
      setPreview(approved.preview ?? null);
      updateQueue(approved);
      const result = await api.importSession(takeover.sessionId, takeover.versionId, approved.preview?.changePlan?.digest ?? takeover.plan.digest);
      setTakeover(null);
      setSuccess(importConfirmationMessage(result));
      const imported = {...approved, status: 'IMPORTED' as const};
      setSelected(imported);
      updateQueue(imported);
      try {
        const updated = await api.getImportSession(takeover.sessionId, 'workspace');
        setSelected(updated);
        setPreview(updated.preview ?? null);
        updateQueue(updated);
      } catch {
        setError('Der Import ist abgeschlossen. Die aktualisierte Ansicht konnte nicht geladen werden.');
      }
    } catch (error) {
      setTakeover(null);
      if (error && typeof error === 'object' && 'error' in error
          && ['STALE_PREVIEW', 'QUOTA_RULES_CHANGED'].includes(String(error.error))) {
        setPreview(current => current ? {...current, planStale: true} : current);
      }
      reportImportError(error, 'Import fehlgeschlagen');
    } finally {
      setConfirming(false);
    }
  };
  const recheck = async (person?: FisImportPreviewPersonWithKey) => {
    if(!selected)return;
    setConfirming(true);setError(null);
    try {
      // Another browser may have uploaded a correction since this view was opened.
      const current = await api.getImportRecheckContext(selected.id);
      const selection = { ...nationReviewSelection(current, true), expectedVersionId: current.currentVersionId };
      const updated=await api.recheckImportSession(selected.id,selection);
      if (person) {
        const people = updated.preview?.people ?? [];
        const sameSource = people.filter(row => row.sourceRows?.some(source => person.sourceRows?.some(
          previous => source.versionId === previous.versionId && source.row === previous.row)));
        const currentPerson = people.find(row => row.matchKey === person.matchKey);
        const matchKey = currentPerson?.matchKey ?? (sameSource.length === 1 ? sameSource[0].matchKey : undefined);
        if (matchKey) personDialogAfterReview.current = {sessionId: updated.id, versionId: updated.currentVersionId ?? null, personKey: matchKey};
        else setPersonKey(null);
      }
      setSelected(updated);setPreview(updated.preview??null);updateQueue(updated);
    } catch(e) {
      reportImportError(e,'Erneute Prüfung fehlgeschlagen');
      if (person) throw new Error(importErrorMessage(e, 'Erneute Prüfung fehlgeschlagen'));
    }
    finally{setConfirming(false);}
  };


  const saveTask = async (payload: {decision:'APPROVED'|'NEW_LIST_ANNOUNCED'; comment:string; approvalType?:'NATION_APPROVED'|'ORGANIZER_APPROVED'; approvalMethod:'EMAIL'|'PHONE'; approvalBy:string; approvalDate:string; contactSubject?:string; costCoverage?:string; deadlineAt?:string; approvedPersonKeys?:string[];tariffEffect?:'NONE'|'SPECIAL_SELECTED';approvedExtent?:import('../types').QuotaExtent}) => {
    if (!selected || !activeTask || !importAllowed || savingTask) return;
    setSavingTask(true); setTaskSaveError(null);
    try {
      const updated = await api.decideImportTask(selected.id, activeTask.approval.id, payload);
      setSelected(updated); setPreview(updated.preview ?? null);
      const nextApproval = updated.approvals.find(approval => approval.decision === 'PENDING');
      setActiveTask(nextApproval ? buildOperationsTask(updated, nextApproval) : null);
      setSuccess(nextApproval ? 'Nächster Schritt geöffnet.' : 'Entscheidung gespeichert.');
      updateQueue(updated);
    }
    catch (e) { setTaskSaveError({id: activeTask.approval.id, message: importErrorMessage(e, 'Entscheidung konnte nicht gespeichert werden.')}); }
    finally { setSavingTask(false); }
  };

  const personCorrectionRequest = <Validate extends boolean>(key: string, correction: ImportPersonCorrection, reason: string, validateOnly: Validate) => {
    if (!selected?.currentVersionId || !preview?.changePlan?.digest) throw new Error('Bitte die Vorschau erneut öffnen.');
    return api.stageOperativeAccommodation(selected.id, key, {
      accommodationRequirement: correction.requirement, accommodationRateCategory: correction.rate,
      operativeAccommodation: correction.operative, officialFields: correction.official, staySections: correction.staySections,
      confirmOperativeFields: correction.confirmOperativeFields,
      releaseBookingIds: correction.releaseBookingIds,
    }, {versionId: selected.currentVersionId, planDigest: preview.changePlan.digest, reason}, validateOnly);
  };
  const savePersonCorrection = async (key: string, correction: ImportPersonCorrection, reason: string, advance: boolean) => {
    if (!selected?.currentVersionId || !preview?.changePlan?.digest || savingTask) return false;
    setSavingTask(true);
    try {
      const updated = await personCorrectionRequest(key, correction, reason, false);
      if (!updated.preview) throw new Error('Die aktualisierte Vorschau fehlt. Bitte Entwurf neu öffnen.');
      setError(null);
      const person = preview.people.find(item => item.matchKey === key);
      const remaining = importFindings(updated.preview, updated.importControl)
        .filter(issue => issue.kind !== 'info' && issue.personKeys.includes(key));
      const next = advance && !remaining.length ? nextImportCorrectionPerson(updated.preview, updated.importControl, key) : undefined;
      const versionChanged = selected.currentVersionId !== updated.currentVersionId;
      if (versionChanged) personDialogAfterReview.current = {sessionId: updated.id, versionId: updated.currentVersionId ?? null, personKey: next ?? key};
      setPersonNotice(`${person?.firstname ?? ''} ${person?.lastname ?? ''}: Gespeichert. ${remaining.length
        ? `Noch offen: ${[...new Set(remaining.map(findingField))].join(', ')}.`
        : 'Für diese Person sind keine Konflikte mehr offen.'}`.trim());
      setSelected(updated);
      setPreview(updated.preview);
      updateQueue(updated);
      if (next && !versionChanged) showPerson(next);
      return true;
    } finally {
      setSavingTask(false);
    }
  };
  const setPreviewExemption = async (personKey: string, reason: string, refreshDialog = false) => {
    if (!selected) return;
    setSavingTask(true); setError(null);
    try {
      const updated = await api.stageSingleRoomQuotaExemption(selected.id, personKey, (reason || null) as SingleRoomQuotaExemptReason);
      setSelected(updated); setPreview(updated.preview ?? null);
      if (refreshDialog && activeTask) {
        const pending = updated.approvals.find(approval => approval.decision === 'PENDING'
          && approval.quotaDetails?.singleRoomCandidates
          && approval.quotaDetails?.discipline === activeTask?.approval.quotaDetails?.discipline
          && approval.quotaDetails?.gender === activeTask?.approval.quotaDetails?.gender);
        setActiveTask(pending ? buildOperationsTask(updated, pending) : null);
        if (!pending) setSuccess('Quote nach Sonderstatus erfüllt. Keine Genehmigung mehr erforderlich.');
      }
      updateQueue(updated);
    }
    catch (error) { setError(error instanceof Error ? error.message : 'EZ-Sonderstatus konnte nicht gespeichert werden.'); }
    finally { setSavingTask(false); }
  };
  const changes = preview?.dispositionAnalysis.changes ?? [];
  const statusesFor = (previewArea:ImportChange['preview'],entityId:string,rowNumber?:number,operation?:'create'|'update'):VisibleImportStatus[] => {
    const statuses:VisibleImportStatus[]=[];
    // Row numbers and business identifiers can overlap between the two Excel
    // files.  Never let a person change leak into a room (or vice versa).
    const matching=changes.filter(change=>change.preview===previewArea&&(change.entityId===entityId || (rowNumber && change.entityId===String(rowNumber))));
    if(operation==='create' || matching.some(change=>change.type==='NEW_PERSON')) statuses.push('Neu');
    if(matching.some(change=>change.type==='STAY_CHANGED')) statuses.push('Aufenthalt geändert');
    if(matching.some(change=>change.type==='ROOMMATE_CHANGED')) statuses.push('Zimmerpartner geändert');
    if(matching.some(change=>change.type==='ROOM_CREATED')) statuses.push('Zimmer erstellt');
    if(matching.some(change=>change.type==='ROOM_REMOVED')) statuses.push('Zimmer entfernt');
    if(matching.some(change=>['SINGLE_ROOM_CHANGED','ROOMTYPE_CHANGED'].includes(change.type))) statuses.push('Disposition prüfen');
    if(matching.some(change=>['VALIDATION_ERROR','FUNCTION_CHANGED','COUNTRY_CHANGED'].includes(change.type))) statuses.push('Stammdaten prüfen');
    return statuses;
  };
  const submissions=selected?.submissions??[];
  const nationDraftNeedsPreparation=Boolean(preview&&submissions.length&&preview.replacementScope?.kind!=='FULL_NATION'
    && (Object.keys(preview.submissionSources??{}).length!==submissions.length
      || submissions.some(source=>String(preview.submissionSources?.[source.family])!==source.versionId)));
  const reviewScope=preview?.replacementScope;
  const reviewFamilies=reviewScope?.families??(reviewScope?.family?[reviewScope.family]:[]);
  const reviewScopeLabel=reviewScope?.kind==='FULL_NATION'||(preview?.submissionSources&&!nationDraftNeedsPreparation)
    ? 'Gesamte Nation' : reviewFamilies.length ? `Teilmeldung · ${reviewFamilies.map(sportAreaLabel).join(' / ')}` : 'Noch nicht festgelegt';
  const control=selected?.importControl;
  const findings=useMemo(()=>preview?importFindings(preview,control):[],[preview,control]);
  const sharedAccommodationBlocked=findings.some(issue=>issue.kind==='error'
    && ['IMPORT_SHARED_ACCOMMODATION_CONFLICT','IMPORT_SHARED_STAY_SECTIONS'].includes(issue.code));
  const controlPeople=useMemo(()=>new Map(control?.people.map(person=>[person.personKey,person])),[control]);
  const peopleByKey=useMemo(()=>new Map(preview?.people.map(person=>[person.matchKey,person])),[preview]);
  const singleRoomKeys=useMemo(()=>new Set(preview?.rooms.filter(room=>room.roomType.toLowerCase()==='single')
    .flatMap(room=>[room.person1Key,room.person2Key])),[preview]);
  const peopleInView=useMemo(()=>new Set(preview?.people.filter(person=>{
    if (displayFamily==='all') return true;
    const families=personFamilies(person,preview);
    const memberships=person.athleteQuotaFamilies?.filter(Boolean)??[];
    if(memberships.length) return memberships.includes(displayFamily);
    return families.includes(displayFamily)
      || (!families.length && preview.replacementScope?.kind==='SPORT_FAMILY' && preview.replacementScope.family===displayFamily);
  })),[preview,displayFamily]);
  const roomsInView=useMemo(()=>new Set(preview?.rooms.filter(room=>{
    if(displayFamily==='all')return true;
    const families=room.sourceRows?.map(row=>sportAreaValue(sourceFamily(preview,row.versionId,selected??undefined))).filter(Boolean);
    if(families?.length)return families.includes(displayFamily);
    if(preview.replacementScope?.kind==='SPORT_FAMILY'&&preview.replacementScope.family===displayFamily)return true;
    return [room.person1Key,room.person2Key].some(key=>{
      const person=key?peopleByKey.get(key):undefined;
      return person&&peopleInView.has(person);
    });
  })),[preview,selected,displayFamily,peopleByKey,peopleInView]);
  const scopedFindings=useMemo(()=>{
    if(displayFamily==='all'||!preview)return findings;
    return findings.filter(finding=>{
      const version=finding.details?.sourceVersionId;
      const family=typeof version==='string'||typeof version==='number'
        ? sportAreaValue(sourceFamily(preview,version,selected??undefined)) : null;
      if(family)return family===displayFamily;
      return finding.personKeys.some(key=>{
        const person=peopleByKey.get(key);
        return person&&peopleInView.has(person);
      });
    });
  },[preview,selected,displayFamily,findings,peopleByKey,peopleInView]);
  const viewControl=useMemo(()=>{
    if(!control||displayFamily==='all')return control;
    return {...control,
      people:control.people.filter(row=>{
        const person=peopleByKey.get(row.personKey);
        return person&&peopleInView.has(person);
      }),
      issues:control.issues.filter(issue=>scopedFindings.some(finding=>finding.code===issue.code&&finding.row===(issue.row??undefined)
        && (!issue.personKeys.length||issue.personKeys.some(key=>finding.personKeys.includes(key))))),
      competitions:control.competitions.filter(competition=>sportAreaValue(competition.family)===displayFamily),
    };
  },[control,displayFamily,peopleByKey,peopleInView,scopedFindings]);
  const viewPreview=useMemo(()=>{
    if(!preview||displayFamily==='all')return preview;
    const groupNames=new Set(control?.quotaGroups?.filter(group=>sportAreaValue(group.family)===displayFamily).map(group=>group.name));
    return {...preview,people:[...peopleInView],rooms:[...roomsInView],
      errors:scopedFindings.filter(finding=>finding.kind==='error').map(finding=>({
        code:finding.code,message:finding.message,details:{...finding.details,row:finding.row},
      })),
      quotaChecks:preview.quotaChecks?.filter(row=>groupNames.has(row.discipline)),
      athleteQuotaChecks:preview.athleteQuotaChecks?.filter(row=>sportAreaValue(row.topLevelDiscipline)===displayFamily),
    };
  },[preview,displayFamily,control,peopleInView,roomsInView,scopedFindings]);
  const accommodationCounts={REQUIRED:0,NO_ROOM:0,NO_DISPO:0,UNRESOLVED:0};
  for (const person of peopleInView) accommodationCounts[person.accommodationRequirement??'REQUIRED']++;
  const importOpenAccommodationCount = preview?.people.filter(person => person.accommodationRequirement === 'UNRESOLVED').length ?? 0;
  const unresolvedPeople = useMemo(() => [...peopleInView].filter(person => person.accommodationRequirement === 'UNRESOLVED'), [peopleInView]);
  const roomDemandLabel=usePreviewRoomDemand(preview,selected?.nnPlanning);

  const canEditPreview=importAllowed&&!savingTask&&!loading&&!confirming&&Boolean(selected)&&!['APPROVED','IMPORTED','ARCHIVED','REPLACED','CANCELLED'].includes(selected.status);
  const showPerson=(key:string)=>{setDetail(null);setPersonKey(key);};
  const showPeople=(keys:string[])=>{setPersonKey(null);setQuotaPeopleFilter({role:'people',personKeys:keys});setPersonFilter('all');setPersonSearch('');setDetail({title:'Personen der Importvorschau',headers:PEOPLE_HEADERS});};
  const askAbout=(keys:string[])=>{setDetail(null);setPersonKey(null);setQuestion({action:'OPEN',initialPersonKeys:keys});};
  const deferredKeys=preview?deferredImportPersonKeys(preview,selected?.nnPlanning):new Set<string>();
  const deferredRows=new Set<ReactNode[]>();
  const noDispoKeys = new Set(preview?.people.filter(person => person.accommodationRequirement === 'NO_DISPO').map(person => person.matchKey));
  const deferredHint='Weiterhin vollständig FIS-gemeldet. Außerhalb der Planungsempfehlung bleibt eine Disposition bei Unterkunftsbedarf möglich. Bestehende Buchungen und Wünsche bleiben unverändert.';
  const planningLabel=(key?:string|null)=>key&&deferredKeys.has(key)?<span title={deferredHint} className="mt-1 block text-xs font-normal text-[var(--ops-text-muted)]">{noDispoKeys.has(key) ? 'Nicht disponieren' : 'Außerhalb der Planungsempfehlung'}</span>:null;
  const blockedFields = useMemo(() => {
    const fields = new Map<string, Set<string>>();
    for (const finding of findings) {
      if (finding.kind !== 'error') continue;
      for (const key of finding.personKeys) {
        if (!fields.has(key)) fields.set(key, new Set());
        fields.get(key)?.add(findingField(finding));
      }
    }
    return fields;
  }, [findings]);
  const peopleRows = preview?.people.map(p => {
    const status: SingleRoomStatus = p.singleRoomEntitlement === 'APPROVED_EXTRA'
      ? 'APPROVED_EXTRA'
      : p.singleRoomEntitlement === 'IN_QUOTA' ? 'IN_QUOTA'
        : p.singleRoomEntitlement === 'APPROVAL_REQUIRED' ? 'PENDING_APPROVAL' : 'NONE';
    const single = singleRoomKeys.has(p.matchKey);
    const entitlement = <span className="inline-flex flex-wrap gap-1">{single && status !== 'IN_QUOTA' && <StatusChip tone="info">Einzelzimmer</StatusChip>}{status !== 'NONE' && <SingleRoomStatusBadge status={status}/>}</span>;
    const name=`${p.firstname} ${p.lastname}`;
    const personKey=String((p as FisImportPreviewPersonWithKey).matchKey??'');
    const exemption=p.function?.toLowerCase() === 'athlete' ? <button type="button" aria-label={`Weltmeisterstatus ${name}`} aria-pressed={p.singleRoomQuotaExemptReason === 'WORLD_CHAMPION'} disabled={!canEditPreview || p.singleRoomQuotaExemptReason === 'OTHER'} onClick={() => void setPreviewExemption(personKey,p.singleRoomQuotaExemptReason === 'WORLD_CHAMPION' ? '' : 'WORLD_CHAMPION',true)} className="inline-flex items-center gap-1 rounded-md border px-2 py-1"><Crown className={`h-4 w-4 ${p.singleRoomQuotaExemptReason === 'WORLD_CHAMPION' ? 'text-amber-500 fill-amber-200' : ''}`}/>{p.singleRoomQuotaExemptReason === 'WORLD_CHAMPION' ? 'Weltmeister' : '—'}</button> : p.singleRoomQuotaExemptReason === 'OTHER' ? 'Historische EZ-Ausnahme' : '—';
    const row:ReactNode[]=[<div><button type="button" className={`text-left font-bold hover:underline ${noDispoKeys.has(personKey)?'text-[var(--ops-text-muted)]':'text-[var(--ops-primary)]'}`} aria-label={`Importdetails ${name}`} onClick={()=>setPersonKey(personKey)}>{name} <span className="text-xs font-normal">Bearbeiten →</span></button>{planningLabel(personKey)}<p title={stayWindowDetails(controlPeople.get(personKey)?.stayWindow)} className="ops-table-wrap text-xs text-[var(--ops-warning)]">{stayWindowRowText(controlPeople.get(personKey)?.stayWindow)}<span className="block text-[var(--ops-text-muted)]">{stayWindowNights(controlPeople.get(personKey)?.stayWindow)}</span></p>{blockedFields.has(personKey) && <span className="block text-xs text-[var(--ops-error)]">Prüfen: {[...(blockedFields.get(personKey) ?? [])].join(', ')}</span>}</div>, p.nationCode, <div>{previewEventGroupLabel(p.quotaDisciplines)}<span title={competitionMembershipList(controlPeople.get(personKey)?.competitions) || undefined} className="ops-table-wrap block text-xs text-[var(--ops-text-muted)]">{competitionSummary(controlPeople.get(personKey)?.competitions)}</span></div>, p.function || '—', <span className="inline-flex items-center gap-1.5">{requirementLabel(p.accommodationRequirement)}<FisDeviationBadge person={p} field="requirement"/></span>, p.operativeStaySegments?.length ?? preview?.staySectionProposals?.[personKey]?.length ?? (p.accommodationRequirement === 'REQUIRED' && p.arrivalDate && p.departureDate ? 1 : 0), <div><span className="inline-flex items-center gap-1.5">{p.accommodationRateCategory==='SPECIAL'?'Sondertarif':'Regulärer Tarif'}<FisDeviationBadge person={p} field="rate"/></span><AccommodationRateProvenance person={p}/></div>, <div key="ez" className="space-y-1">{exemption}{entitlement}</div>, importStatuses(statusesFor('persons',personKey,p.rowNumber,p.operation))];
    if(noDispoKeys.has(personKey))deferredRows.add(row);
    return row;
  }) ?? [];
  preview?.dispositionAnalysis.categories.removedAthletes.records.forEach(record => {
    peopleRows.push([String(record.athlete??'—'),String(record.nation??'—'),competitionDisplayName(String(record.discipline ?? '')) || '—','—','—','—','—',importStatuses(['Entfernt'])]);
  });
  const visiblePeopleIndices=peopleRows.map((_,index)=>index).filter(index=>{
    const p=preview?.people[index];
    if(!p)return displayFamily==='all'&&!quotaPeopleFilter&&personFilter==='all'&&!personSearch;
    if(!peopleInView.has(p))return false;
    return (`${p.firstname} ${p.lastname} ${p.function || ''} ${competitionSearchText(controlPeople.get(p.matchKey)?.competitions)}`.toLocaleLowerCase('de').includes(personSearch.toLocaleLowerCase('de')))
      && personMatchesImportFilter(p,personFilter,viewPreview!,viewControl,scopedFindings)&&personMatchesQuotaFilter(p,quotaPeopleFilter);
  });
  const filteredPeopleRows=visiblePeopleIndices.map(index=>peopleRows[index]);
  useEffect(() => {
    if (!requestedPerson) {
      openedPersonLink.current = null;
      return;
    }
    const identity = `${requested ?? requestedNation}/${requestedPerson}`;
    if (openedPersonLink.current !== identity && selected
        && (requested ? selected.id===requested : selected.nation===requestedNation)
        && peopleByKey.has(requestedPerson) && !navigationBusy && !editorOpen) {
      openedPersonLink.current = identity;
      setPersonKey(requestedPerson);
    }
  }, [requested, requestedNation, requestedPerson, selected, peopleByKey, navigationBusy, editorOpen]);
  const activePerson=personKey ? peopleByKey.get(personKey) : undefined;
  const currentSources = selected?.submissions ?? [];
  const personNeedsJointReview = Boolean(activePerson && currentSources.length > 1 && currentSources.some(
    source => String(preview?.submissionSources?.[source.family]) !== source.versionId));
  const personReviewNeeded = personNeedsJointReview
    ? 'Für Entscheidungen aus beiden Meldungen bitte gemeinsam prüfen.'
    : preview?.planStale ? 'Die Vorschau ist veraltet. Bitte erneut prüfen.'
    : preview && !preview.changePlan?.digest ? 'Für diesen Prüfstand fehlt die Änderungsvorschau.' : undefined;

  const roomRows = preview?.rooms.map(r => {
    const statuses=statusesFor('rooms',r.sourceRowKey,r.rowNumber);
    const markers = [r.person1Key,r.person2Key].map(key => peopleByKey.get(key??undefined)).filter(Boolean).map(p => p?.accommodationRequirement==='UNRESOLVED' ? 'Unterkunftsbedarf offen' : p?.accommodationRequirement==='NO_DISPO' ? 'Nicht einplanen' : p?.accommodationRequirement==='NO_ROOM' ? 'No room · kein Unterkunftsbedarf' : p?.singleRoomQuotaExemptReason === 'WORLD_CHAMPION' ? '👑 Weltmeister' : p?.singleRoomEntitlement === 'APPROVED_EXTRA' ? 'Mehrpreis genehmigt' : p?.singleRoomEntitlement === 'APPROVAL_REQUIRED' ? '+EZ offen' : '').filter(Boolean);
    const row:ReactNode[]=[<div key="person"><span className={r.person1Key&&deferredKeys.has(r.person1Key)?'text-[var(--ops-text-muted)]':undefined}>{r.person1Name}{planningLabel(r.person1Key)}</span>{roomNeedsPartner(r,selected?.importControl)&&<p className="ops-table-wrap text-xs text-[var(--ops-warning)]" title={`Room List · Zeile ${r.rowNumber}`}>Zimmerpartner ungeklärt · Zeile {r.rowNumber}</p>}{selected?.importControl?.issues.filter(i=>i.kind==='clarification'&&i.source==='Room List'&&i.row===r.rowNumber&&!/PARTNER/.test(i.code)).map((issue,index)=><p key={index} className="ops-table-wrap text-xs text-[var(--ops-warning)]">{issue.message} · Zeile {r.rowNumber}</p>)}</div>, <span className={r.person2Key&&deferredKeys.has(r.person2Key)?'text-[var(--ops-text-muted)]':undefined}>{r.person2Name || (roomNeedsPartner(r,selected?.importControl)?'Zimmerpartner fehlt':'—')}{planningLabel(r.person2Key)}</span>, <span key="room-markers">{r.roomType}{markers.map((label,i) => <span key={i} className="ml-2 text-xs">{label}</span>)}</span>, [r.checkInDate, r.checkOutDate].filter(Boolean).join(' → ') || '—', importStatuses(statuses)];
    const keys=[r.person1Key,r.person2Key].filter((key):key is string=>Boolean(key));
    if(keys.length&&keys.every(key=>deferredKeys.has(key))&&(!r.sharedWithRawName||Boolean(r.person2Key))&&!roomNeedsPartner(r,selected?.importControl))deferredRows.add(row);
    return row;
  }) ?? [];
  const removedAssignments=new Set<string>();
  preview?.dispositionAnalysis.categories.dispositionAffected.records.forEach(record => {
    const assignmentId=String(record.assignmentId??'');
    if(!assignmentId||removedAssignments.has(assignmentId)||!changes.some(change=>change.preview==='rooms'&&change.type==='ROOM_REMOVED'&&change.entityId===assignmentId)) return;
    removedAssignments.add(assignmentId);
    roomRows.push([String(record.athlete??'—'),Array.isArray(record.roommates)?record.roommates.join(', '):'—',String(record.roomType??'—'),'—',importStatuses(['Zimmer entfernt'])]);
  });

  const visibleRoomIndices=roomRows.map((_,index)=>index).filter(index=>{const room=preview?.rooms[index];return room?roomsInView.has(room)&&roomMatchesImportFilter(room,personFilter,viewPreview!,viewControl)&&`${room.person1Name} ${room.person2Name??''}`.toLocaleLowerCase('de').includes(personSearch.toLocaleLowerCase('de')):displayFamily==='all'&&personFilter==='all'&&!personSearch;});
  const filteredRoomRows=visibleRoomIndices.map(index=>roomRows[index]);
  const groupedRows=grouped&&preview&&detail?.title==='Personen der Importvorschau'
    ?groupImportItems(visiblePeopleIndices,index=>personImportPlacement(preview.people[index])).map(section=>({...section,items:section.items.map(index=>peopleRows[index])}))
    :grouped&&preview&&detail?.title==='Zimmer der Importvorschau'
      ?groupImportItems(visibleRoomIndices,index=>roomImportPlacement(preview.rooms[index],preview,selected?.importControl)).map(section=>({...section,items:section.items.map(index=>roomRows[index])})):undefined;

  const sportFilter = <ToggleButtonGroup size="small" exclusive value={displayFamily} aria-label="Sportfamilie anzeigen"
    onChange={(_,value:typeof displayFamily|null)=>{if(value!==null)setDisplayFamily(value);}}>
    <ToggleButton value="all">Gesamt</ToggleButton>
    <ToggleButton value="Freestyle">Freestyle / Freeski</ToggleButton>
    <ToggleButton value="Snowboard">Snowboard</ToggleButton>
  </ToggleButtonGroup>;
  const previewPanel = selected ? preview && !closedImportStatuses.has(selected.status) && workspace !== 'Aufgaben' && <PreviewCard section={workspace==='Import'?'import':'quotas'} roomDemandLabel={roomDemandLabel} displayFamily={displayFamily} displayControl={sportFilter} scopeLabel={reviewScopeLabel} viewFindings={scopedFindings} operational={selected.nnPlanning?{planning:selected.nnPlanning,busy:false,error:null}:undefined} grouped={grouped} onGrouped={setGrouped} onPeople={filter=>{setQuotaPeopleFilter(filter);setPersonFilter('all');setPersonSearch('');setDetail({title:'Personen der Importvorschau',headers:PEOPLE_HEADERS});}} control={viewControl} onFilter={(area,filter)=>{setQuotaPeopleFilter(null);setPersonFilter(filter);setPersonSearch('');setDetail({title:area==='people'?'Personen der Importvorschau':'Zimmer der Importvorschau',headers:area==='people'?PEOPLE_HEADERS:['Person 1','Person 2','Zimmer','Aufenthalt','Importstatus']});}} preview={viewPreview} peopleRows={filteredPeopleRows} roomRows={filteredRoomRows} onOpen={d=>{if(['Personen der Importvorschau','Zimmer der Importvorschau'].includes(d.title)){setQuotaPeopleFilter(null);setPersonFilter('all');setPersonSearch('');}setDetail(d);}}/> : null;

  return <div className="ops-import-ui min-h-full xl:h-full xl:min-h-0 bg-[var(--ops-background)] text-[var(--ops-text)]">
    <input id="fis-files-input" type="file" accept=".xlsx,.xls" multiple disabled={!importAllowed||loading||confirming||savingTask} className="hidden" onChange={e=>handleFiles(e.target.files)}/>
    <SplitPageLayout className="flex min-h-full flex-col gap-3 space-y-0 xl:h-full xl:min-h-0">
      <PageHeader title={<span className="flex items-center justify-between gap-2">
        Import Center
        {selected && <a className="text-xs font-semibold text-[var(--ops-primary)] underline xl:hidden" href="#nation-workspace">Zu {selected.nation}</a>}
      </span>} className="px-4 py-2 [&_h1]:text-lg" />
    {files.length===2&&<details className="mx-5 mb-3 text-sm"><summary className="cursor-pointer">Sonderaktion: vollständige Nation ersetzen</summary><label className="mt-2 flex gap-2"><input type="checkbox" checked={fullReplacement} onChange={e=>setFullReplacement(e.target.checked)} disabled={loading||confirming}/>Diese Dateien bilden die vollständige Nation. Fehlende Personen können nach Prüfung und Bestätigung entfernt werden.</label></details>}
      <div className="flex flex-col gap-3 xl:min-h-0 xl:flex-1 xl:flex-row">
        <ImportQueue sessions={sessions} selectedId={selected?.id ?? null} onSelect={chooseSession} onClose={importAllowed?session=>{setCloseError(null);setClosingSession(session);}:undefined} busy={navigationBusy||editorOpen} />
        <ContentCard surface="raised" className="min-w-0 shrink-0 overflow-hidden xl:min-h-0 xl:flex-1">
          <div ref={workspaceScroll} id="nation-workspace" tabIndex={-1} className="xl:h-full xl:overflow-y-auto">
            {!selected ? <NewSessionWorkspace assignments={fileAssignments} canWrite={importAllowed} files={files} preview={preview} loading={loading} error={error} success={success} onFiles={handleFiles} onPreview={() => runPreview()} onCancel={cancel} /> : <>
            <div className="sticky top-0 z-10 border-b border-[var(--ops-divider)] bg-[var(--ops-surface-raised)] px-4 pt-3">
              <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                <h2 className="text-lg font-extrabold">{selected.nation} <span className="ml-1 text-xs font-medium text-[var(--ops-text-muted)]">Prüfstand {selected.version} · {importScopeLabel(preview) || 'Nationsentwurf'}</span></h2>
                <span className="text-sm text-[var(--ops-text-muted)]">{IMPORT_SESSION_STATUS[selected.status]}</span>
              </div>
              <nav aria-label="Arbeitsbereiche" className="mt-2 flex gap-4">
                {(['Aufgaben', 'Import', 'Übersicht'] as const).map(area =>
                  <button key={area} type="button" aria-pressed={workspace===area} disabled={navigationBusy||editorOpen}
                    onClick={()=>switchArea(area)}
                    className={`border-b-2 px-1 py-2 text-sm font-semibold ${workspace===area?'border-[var(--ops-primary)] text-[var(--ops-primary)]':'border-transparent text-[var(--ops-text-muted)] hover:text-[var(--ops-text)]'}`}>
                    {area}
                  </button>)}
              </nav>
            </div>
            <div className="space-y-3 px-4 py-3">
              {error && <InfoPanel tone="error" title="Aktion fehlgeschlagen"><span className="whitespace-pre-line">{error}</span></InfoPanel>}
              {success && <p role="status" className="text-sm">{success}</p>}
              {preview?.quotaRulesChanged&&<InfoPanel tone="warning" title="Quotenregeln wurden geändert">Vor der Freigabe erneut prüfen. Die ursprüngliche Review-Version bleibt erhalten.</InfoPanel>}
              {preview?.planStale&&<p role="alert" className="text-sm font-semibold text-[var(--ops-warning)]">Prüfstand veraltet. Erneut prüfen und anschließend neu freigeben.</p>}
              {preview?.errors.length && workspace!=='Aufgaben' ? <p className="text-sm text-[var(--ops-error)]">
                {preview.errors.length} {preview.errors.length === 1 ? 'offener Befund' : 'offene Befunde'} <button type="button" disabled={navigationBusy||editorOpen} className="ml-2 font-semibold underline" onClick={()=>switchArea('Aufgaben')}>Aufgaben öffnen</button>
              </p> : null}
              {closedImportStatuses.has(selected.status) && <InfoPanel tone="info" title="Importsession geschlossen">Historische Entscheidungen bleiben erhalten. Für eine neue Prüfung Dateien erneut hochladen.</InfoPanel>}
              <section aria-label="Import" hidden={workspace!=='Import'} className="space-y-3">
              {closedImportStatuses.has(selected.status)?<NewSessionWorkspace assignments={fileAssignments} canWrite={importAllowed} files={files} preview={preview} loading={loading} error={error} success={success} onFiles={handleFiles} onPreview={() => runPreview()} onCancel={cancel}/>:<>
              {Boolean(selected.submissions?.length)&&<section aria-label="Erfasste Meldungen" className="text-sm">
                <div className="flex flex-wrap gap-x-5 gap-y-1">{selected.submissions?.map(part=><span key={part.versionId}>{sportAreaLabel(part.family)} · {part.people} Personen · {IMPORT_SESSION_STATUS[part.status]}</span>)}</div>
                {selected.submissionTotal?.conflict&&<p className="mt-1 text-[var(--ops-warning)]">{selected.submissionTotal.conflict}</p>}
              </section>}
              {preview?.isValid && preview.changePlan && !preview.planStale && selected.status !== 'IMPORTED' &&
                <p className="text-sm"><strong>{preview.people.length} Personen importierbar</strong>
                  {importOpenAccommodationCount > 0 && ` · ${importOpenAccommodationCount} mit Unterkunft zur späteren Klärung`}
                </p>}
              {Boolean(preview?.withheldPeople?.length) && <details className="text-sm">
                <summary>{new Set(preview?.withheldPeople?.map(row => row.groupKey)).size} aus Sicherheitsgründen zurückgestellt</summary>
                {preview?.withheldPeople?.map((row, index) => <p key={index}>
                  {row.person ? `${row.person.firstname} ${row.person.lastname} · ` : ''}
                  {row.family} · Zeile {row.row}{row.previousRow != null ? ` / ${row.previousRow}` : ''} · {row.reason}
                </p>)}
              </details>}
              <Workflow session={selected} actionStep={primaryActionStep(selected, files, preview)} upload={files.length ? <UploadWorkspace assignments={fileAssignments} busy={navigationBusy} files={files} preview={preview} onFiles={handleFiles} onCancel={cancel}/> : <details className="text-sm"><summary className="cursor-pointer font-semibold">FIS-Dateien hinzufügen</summary><div className="mt-2">{uploadedFiles?.sessionId===selected.id?<UploadWorkspace assignments={uploadedFiles.assignments} busy={navigationBusy||!importAllowed} files={uploadedFiles.files} preview={preview} onFiles={handleFiles} onCancel={cancel}/>:<UploadCard files={files} onChange={handleFiles}/>}</div></details>} action={<SessionPrimaryAction canWrite={importAllowed} session={selected} preview={preview} files={files} loading={loading} confirming={confirming} onPreview={() => runPreview()} onRecheck={() => recheck()} onOpenTask={setActiveTask} onImport={() => void openTakeover()} onOpenQuestions={()=>showQuestion()}/>} secondaryAction={!['IMPORTED','ARCHIVED','REPLACED','CANCELLED'].includes(selected.status)&&<details className="w-full text-sm"><summary className="cursor-pointer">Weitere Aktionen</summary><div className="mt-2 flex flex-wrap gap-2">
                <OpsButton onClick={abortSession} disabled={!importAllowed||confirming||loading} className="border-transparent bg-transparent px-2 text-[var(--ops-text-muted)] shadow-none hover:border-[var(--ops-border)] hover:bg-[var(--ops-surface)]"><XCircle className="mr-2 inline h-4 w-4"/>Aktuelle Prüfung abbrechen</OpsButton>
              </div></details>} />
              {preview?.cancelledPeople?.length? <details className="rounded-xl border border-[var(--ops-border)] p-3 text-sm"><summary>{preview.cancelledPeople.length} stornierte Meldung(en) · im betroffenen Sportbereich inaktiv</summary><p className="mt-2 text-xs">Bestehende Personen und Competition-Zuordnungen werden ausschließlich über den geprüften Änderungsplan entfernt. Andere Sportbereiche bleiben geschützt.</p><ul className="mt-2 space-y-1">{preview.cancelledPeople.map((p,index)=><li key={index}>{p.firstname} {p.lastname} · {p.sourceFamily?sportAreaLabel(p.sourceFamily):'Nationsmeldung'} · Present = CANCELLED · Entry-Zeile {p.rowNumber}</li>)}</ul></details>:null}
              <details key={preview?.changePlan?.digest ?? 'no-plan'} open={Boolean(preview?.planStale)}
                className="border-t border-[var(--ops-divider)] pt-2">
                <summary className="cursor-pointer text-sm font-semibold">Änderungsplan ansehen</summary>
              <ImportChangePlan plan={preview?.changePlan} stale={preview?.planStale} busy={navigationBusy || editorOpen}
                onRecheck={canEditPreview && !files.length && !preview?.planStale && !preview?.quotaRulesChanged
                  ? () => void recheck() : undefined}/>
              </details>

              {workspace==='Import' && previewPanel}
              </>}
              </section>
              <section aria-label="Aufgaben" hidden={workspace!=='Aufgaben'} className="space-y-3">
              {preview && sportFilter}
              {selected.status==='IMPORTED'&&<Link className="text-sm font-semibold text-[var(--ops-primary)] underline"
                to={`/athletes?nation=${encodeURIComponent(selected.nation)}`}>Operative Personen bearbeiten</Link>}
              {Boolean(selected.unresolvedAccommodationPeople?.length) && <section aria-label="Offene Unterkunft im Bestand" className="border-t border-[var(--ops-divider)] pt-2">
                <h3 className="text-sm font-bold"><Link className="ops-import-link"
                  to={`/athletes?nation=${encodeURIComponent(selected.nation)}&status=accommodation-clarification`}>
                  Unterkunft im Bestand klären
                </Link></h3>
                <ul className="mt-1 space-y-1">
                  {selected.unresolvedAccommodationPeople?.map(person => <li key={person.id}>
                    <Link className="ops-import-link text-sm" to={`/athletes?nation=${encodeURIComponent(selected.nation)}&athleteId=${encodeURIComponent(person.id)}`}>{person.name} · Athletendetail</Link>
                  </li>)}
                </ul>
              </section>}
              {unresolvedPeople.length > 0 && (selected.status !== 'IMPORTED' || hasOpenSubmissions(selected)) &&
                <div className="border-l-2 border-[var(--ops-info)] pl-3 text-sm">
                  <button type="button" className="ops-import-link text-left" onClick={()=>showPeople(unresolvedPeople.map(person=>person.matchKey))}>
                    {unresolvedPeople.length} {unresolvedPeople.length === 1 ? 'Person' : 'Personen'} · Unterkunft im Entwurf offen
                  </button>
                  <p className="text-xs text-[var(--ops-text-muted)]">Disposition erst nach der Klärung möglich.</p>
                </div>}
              {sharedAccommodationBlocked&&<p role="alert" className="border-l-2 border-[var(--ops-error)] pl-3 text-sm font-semibold">
                Gemeinsame Unterkunft ungeklärt · Import gesperrt. Betroffene Personen unten bearbeiten.
              </p>}
              {displayFamily!=='all'&&findings.some(issue=>issue.kind==='error'&&!scopedFindings.includes(issue))&&
                <p className="text-sm text-[var(--ops-warning)]">Gesamte Nation: Weitere Importfehler im Prüfstand. In „Gesamt“ anzeigen.</p>}
              {preview&&<ImportClarifications visiblePeople={peopleInView} familyScoped={displayFamily!=='all'} preview={preview} session={selected} findings={scopedFindings} canWrite={canEditPreview&&!questionBusy} onPerson={showPerson} onPeople={showPeople} onQuestion={askAbout} onDecision={id=>{const a=selected.approvals.find(a=>a.id===id);if(a)setActiveTask(buildOperationsTask(selected,a));}} onExistingQuestion={id=>showQuestion(`clarification-${id}`)}/>}
                {!preview && <p className="text-sm text-[var(--ops-text-muted)]">Für diese Version liegt keine aktive Importprüfung vor.</p>}
              </section>
              <section aria-label="Übersicht" hidden={workspace!=='Übersicht'} className="space-y-3">
                {preview?.people.some(person => person.sharedOfficialReview?.fields.function
                  && !person.sharedOfficialReview.fields.function.decision) &&
                  <p className="text-sm text-[var(--ops-warning)]">Official-Funktion offen. Quotenanzeige ist vorläufig, der Import bleibt gesperrt.</p>}
                {workspace==='Übersicht' && previewPanel}
                {selected.status==='ARCHIVED'&&selected.nnPlanning&&<div className="flex flex-wrap gap-2">
                  <OpsButton onClick={()=>setDetail({title:'Athleten-/Disziplinquote'})}>Athletenquote und Wettbewerbsstarts</OpsButton>
                  <OpsButton onClick={()=>setDetail({title:'Officials & EZ-Quote'})}>Officials-Limit und EZ-Planungsbedarf</OpsButton>
                </div>}
              <CompletedDecisions grouped={grouped} session={selected} onOpen={task=>closedImportStatuses.has(selected.status)?setShownDecisionId(task.approval.id):setActiveTask(task)}/>
              {selected.nationClarifications&&<section id="nation-clarifications" tabIndex={-1} aria-label="Abklärung mit Nation" className="space-y-2 border-t border-[var(--ops-divider)] pt-3">
                <div className="flex flex-wrap items-center justify-between gap-2"><SectionHeader title="Abklärung mit Nation"/><OpsButton disabled={!importAllowed||loading||confirming||savingTask||questionBusy||['APPROVED','IMPORTED','REPLACED','ARCHIVED','CANCELLED'].includes(selected.status)} onClick={()=>openQuestion('OPEN')}>Abklärung dokumentieren</OpsButton></div>
                {(grouped?groupImportItems(selected.nationClarifications.items.filter(i=>i.state==='OPEN'),item=>familyImportPlacement(item.subject.coverage?.families)):[{area:'',items:selected.nationClarifications.items.filter(i=>i.state==='OPEN')}]).map(section=><Fragment key={section.area}>{grouped&&<h4 className="pt-2 text-sm font-bold">{section.area}</h4>}{section.items.map(item=><details id={`clarification-${item.id}`} tabIndex={-1} key={item.id} className="space-y-1 border-b border-[var(--ops-divider)] py-2 text-sm">
                  <summary className="cursor-pointer font-semibold">{item.subject.label}{item.subject.people.length>0?` · ${item.subject.people.length} Personen`:''}</summary><details><summary>Betroffene Personen und Details</summary><p>{item.subject.people.join(' · ')}</p></details>{item.subject.facts?.stay&&<p className="text-xs">Aufenthalt: {item.subject.facts.stay.arrivalDate??'—'} – {item.subject.facts.stay.departureDate??'—'} · Fenster: {item.subject.facts.stay.allowedStart??'—'} – {item.subject.facts.stay.allowedEnd??'—'}</p>}<StatusChip tone={item.relevant===false?'neutral':'warning'}>{['APPROVED','IMPORTED','REPLACED','ARCHIVED','CANCELLED'].includes(selected.status)?'Historisch offen':item.relevant===false?'Andere Teilmeldung · offen':item.covered===false?'Aktuelle Quellen nicht gültig geprüft':item.changed?'Fakten geändert · erneut klären':item.replies.length?'Rückmeldung dokumentiert · Erledigung offen':'Warten auf Rückmeldung'}</StatusChip>{item.required&&<span className="ml-2 text-xs font-bold">{item.relevant===false?'Vor Freigabe der betroffenen Teilmeldung klären':'Vor Freigabe klären'}</span>}
                  <p className="text-xs">{Object.entries(item.subject.coverage?.sourceVersionIds??{}).map(([family,id])=>`${family==='Snowboard'||family==='Freestyle'?sportAreaLabel(family):'Nationsmeldung'} · Version ${selected.versions.find(v=>v.id===String(id))?.version??id}`).join(' / ')}</p><p className="text-xs">{{EMAIL:'E-Mail',PHONE:'Telefon',OTHER:'Sonstiges'}[item.contactMethod??'']??item.contactMethod} · {item.contactDate} · {item.user} · Version {selected.versions.find(v=>v.id===item.versionId)?.version??item.versionId}</p><p>{item.comment}</p>{item.totalParts? <p className="text-xs">{item.correctedParts} von {item.totalParts} Hinweisen nachweislich korrigiert{item.subject.automatic===false?' · Manuelle Erledigung erforderlich':''}</p>:item.subject.targetType&&<p className="text-xs">Manuelle Erledigung erforderlich</p>}
                  {item.replies.map((reply,index)=><p key={index} className="text-xs">{reply.comment} · {reply.user} · {new Date(reply.timestamp).toLocaleString('de-AT')}</p>)}
                  <div className="flex flex-wrap gap-2"><OpsButton disabled={!importAllowed||loading||confirming||savingTask||questionBusy||['APPROVED','IMPORTED','REPLACED','ARCHIVED','CANCELLED'].includes(selected.status)} onClick={()=>openQuestion('REPLY',item)}>Rückmeldung dokumentieren</OpsButton><OpsButton disabled={!importAllowed||loading||confirming||savingTask||questionBusy||item.covered===false||['APPROVED','IMPORTED','REPLACED','ARCHIVED','CANCELLED'].includes(selected.status)} onClick={()=>openQuestion('RESOLVE',item)}>Rückfrage erledigen</OpsButton></div>
                </details>)}</Fragment>)}
                {selected.nationClarifications.items.length>0&&!selected.nationClarifications.items.some(i=>i.state==='OPEN')&&<p className="text-sm">Keine offenen Rückfragen · Ergebnisse in der Historie.</p>}
              </section>}

              <SessionHistory key={selected.id} session={selected} onShowDecision={setShownDecisionId}/>
              <details className="border-t border-[var(--ops-divider)]"><summary>Aktivität · Änderungsverlauf</summary><ActivitySummaryCard entityType="import" entityId={selected.id} createdAt={selected.uploadedAt} updatedAt={selected.currentVersion?.uploadedAt}/></details>
              </section>
            </div>
            </>}
          </div>
        </ContentCard>
      </div>
    </SplitPageLayout>
    <DetailDialog quotaPreview={preview} displayFamily={displayFamily} accommodationCounts={accommodationCounts} roomDemandLabel={roomDemandLabel} error={error} deferredRows={deferredRows} hasDeferredPeople={deferredKeys.size>0} nn={selected?.nnPlanning?{planning:selected.nnPlanning,busy:false,error:null}:undefined} grouped={grouped} groupedRows={groupedRows} detail={activePerson ? null : currentPreviewDetail(detail, {people:filteredPeopleRows, rooms:filteredRoomRows, quota:quotaRows(viewPreview),athleteQuota:athleteQuotaRows(viewPreview)})} preview={viewPreview??(selected?.status==='ARCHIVED'?selected.preview??null:null)} control={viewControl} personFilter={personFilter} onFilter={setPersonFilter} search={personSearch} onSearch={setPersonSearch} quotaPeopleFilter={quotaPeopleFilter} onQuotaPeople={filter=>{setQuotaPeopleFilter(filter);setPersonFilter('all');setPersonSearch('');setDetail({title:'Personen der Importvorschau',headers:PEOPLE_HEADERS});}} onClose={() => setDetail(null)} />
    {activePerson&&preview&&<ImportPersonDialog key={`${selected?.currentVersionId}:${activePerson.matchKey}`} person={activePerson}
      findings={findings} preview={preview} session={selected} busy={savingTask || confirming}
      canWrite={canEditPreview && Boolean(preview.changePlan?.digest) && !preview.planStale}
      reviewNeeded={personReviewNeeded}
      onRecheck={personReviewNeeded && importAllowed && selected && !closedImportStatuses.has(selected.status)
        ? () => recheck(activePerson) : undefined}
      onSave={(correction,reason,advance)=>savePersonCorrection(activePerson.matchKey,correction,reason,advance)}
      onValidate={(correction,reason)=>personCorrectionRequest(activePerson.matchKey,correction,reason,true)}
      onClose={()=>setPersonKey(null)} />}
    <Snackbar open={Boolean(personNotice)} autoHideDuration={5000} message={personNotice}
      anchorOrigin={{vertical:'top',horizontal:'center'}}
      onClose={(_,reason)=>{if(reason!=='clickaway')setPersonNotice(null);}} />
    {takeover && selected?.id === takeover.sessionId && <EnterpriseDialog open title="Import bestätigen" size="medium"
      busy={confirming} onClose={() => setTakeover(null)} actions={<>
        <OpsButton disabled={confirming} onClick={() => setTakeover(null)}>Abbrechen</OpsButton>
        <OpsButton disabled={confirming} onClick={() => void confirmTakeover()}>Übernahme bestätigen</OpsButton>
      </>}>
      <ImportTakeoverSummary plan={takeover.plan}
        hasOpenDecisions={selected.approvals.some(item => item.decision !== 'APPROVED')
          || Boolean(selected.nationClarifications?.items.some(item => item.state === 'OPEN'))
          || Boolean(preview?.people.some(person => person.accommodationRequirement === 'UNRESOLVED'))
          || Boolean(preview?.warnings.some(issue => ['ROOM_PARTNER_NOT_FOUND', 'ROOM_PARTNER_REVIEW_OPEN', 'IMPORT_ACCOMMODATION_RETAINED'].includes(issue.code)))} />
    </EnterpriseDialog>}
    {closingSession&&<EnterpriseDialog open title="Importsession schließen?" size="medium" onClose={()=>{if(!confirming)setClosingSession(null);}} actions={<><OpsButton disabled={confirming} onClick={()=>setClosingSession(null)}>Abbrechen</OpsButton><OpsButton disabled={confirming} onClick={()=>void closeSession()}>Importsession schließen</OpsButton></>}>
      <p className="text-sm">Der aktuelle Importworkflow und alle offenen Prüfungen dieser Nation werden beendet. Die Nationsmeldung verschwindet aus der aktiven Importwarteschlange. Bereits importierte Personen, Zimmer und Genehmigungen bleiben unverändert.</p>
      <p className="mt-3 font-bold">{closingSession.nation}</p>{closeError&&<p role="alert" className="mt-3 text-[var(--ops-error)]">{closeError}</p>}
    </EnterpriseDialog>}
    {question&&selected&&<NationClarificationDialog session={selected} action={question.action} item={question.item} initialPersonKeys={question.initialPersonKeys}
      onClose={()=>setQuestion(null)} onBusy={setQuestionBusy} onSave={async data=>{
        const saved=await api.documentImportClarification(selected.id,data);
        setSelected(saved);setPreview(saved.preview??null);updateQueue(saved);
      }}/>}
    {officialProposal&&permissions.canManageImports&&<OfficialLinkDialog key={officialProposal.token} jointUpload={files.length>2} proposal={officialProposal} onClose={()=>setOfficialProposal(null)} onConfirm={async keys=>{
      if (files.length === 4) {
        setOfficialProposal(null);
        await runPreview({token:officialProposal.token,candidateKeys:keys,confirmed:true});
        return;
      }
      await api.documentImportClarification(officialProposal.sessionId,{officialLinkAction:'CONFIRM',token:officialProposal.token,candidateKeys:keys,confirmed:true});
      const sessionId=officialProposal.sessionId;setOfficialProposal(null);
      if(files.length>=2)await runPreview();else await selectSession({id: sessionId});
    }}/>}
    <OperationsDecisionDialog canWrite={importAllowed && (selected?.status !== 'IMPORTED' || activeTask?.approval.decision === 'APPROVED')} saveError={taskSaveError?.id === activeTask?.approval.id ? taskSaveError?.message : undefined} task={activeTask} saving={savingTask} onClose={() => {setActiveTask(null);setTaskSaveError(null);}} onSave={saveTask}/>
    <ImportDecisionDialog decisionId={shownDecisionId} onClose={() => setShownDecisionId(null)} onOpenSession={async sessionId => { const session = sessions.find(item => item.id === sessionId); if (!session || navigationBusy) return; if (files.length && !window.confirm('Ausgewählte Dateien verwerfen und Nation wechseln?')) return; setShownDecisionId(null); if (session.id !== selected?.id) await selectSession(session, true); }} />

  </div>;
}

function NewSessionWorkspace({assignments,canWrite,files,preview,loading,error,success,onFiles,onPreview,onCancel}:{assignments:FisUploadFile[];canWrite:boolean;files:File[];preview:FisImportPreview|null;loading:boolean;error:string|null;success:string|null;onFiles:UploadHandler;onPreview:()=>void;onCancel:()=>void}) { return <>
  <div className="sticky top-0 z-10 border-b border-[var(--ops-divider)] bg-[var(--ops-surface-raised)] p-5"><SectionHeader title="Importprüfung"/><h2 className="mt-2 text-2xl font-extrabold">Nationsmeldung prüfen</h2></div>
  <div className="space-y-4 p-5"><Workflow session={null} actionStep="validation" upload={<UploadWorkspace assignments={assignments} busy={loading||!canWrite} files={files} preview={preview} onFiles={onFiles} onCancel={onCancel}/>} action={<OpsButton onClick={onPreview} disabled={!canWrite||files.length<2||loading}>{loading?<Loader2 className="mr-2 inline h-4 w-4 animate-spin"/>:<FileCheck2 className="mr-2 inline h-4 w-4"/>}Dateien prüfen</OpsButton>}/>{error&&<InfoPanel tone="error" title="Aktion fehlgeschlagen"><span className="whitespace-pre-line">{error}</span></InfoPanel>}{success&&<InfoPanel tone="success" title="Import abgeschlossen">{success}</InfoPanel>}</div>
</>; }

function UploadWorkspace({files,assignments,busy,preview,onFiles,onCancel}:{files:File[];assignments:FisUploadFile[];busy:boolean;preview:FisImportPreview|null;onFiles:UploadHandler;onCancel:()=>void}) { return <fieldset disabled={busy} className="grid min-w-0 items-start gap-3 lg:grid-cols-2"><UploadCard files={files} onChange={onFiles}/><SelectedFiles files={files} assignments={assignments} onFiles={onFiles} onCancel={onCancel}/></fieldset>; }

function SelectedFiles({files,assignments,onFiles,onCancel}:{files:File[];assignments:FisUploadFile[];onFiles:UploadHandler;onCancel:()=>void}) {
  const current = files.length ? assignments : [];
  return <ContentCard surface="elevated" className="p-2"><SectionHeader title={current.length ? 'Dateizuordnung · '+current[0].nation : 'Dateizuordnung'}/>
    <div className="mt-2 space-y-3">{(['Snowboard','Freestyle'] as const).map(family => <div key={family}>
      <h3 className="text-sm font-bold">{family === 'Snowboard' ? 'Snowboard (SB)' : 'Freestyle / Freeski (FS)'}</h3>
      {(['entries','roomlist'] as const).map(kind => {
        const item = current.find(source => source.family === family && source.fileType === kind);
        const label = kind === 'entries' ? 'Entry List' : 'Room List';
        return <div key={kind} className="mt-1 rounded-lg bg-[var(--ops-surface)] px-3 py-2 text-sm">
          <div className="flex items-center justify-between gap-2"><strong>{label}</strong>{item && <span className="flex shrink-0 gap-2">
            <label className="cursor-pointer text-[var(--ops-primary)]">Austauschen<input type="file" accept=".xlsx,.xls" className="sr-only" aria-label={family+' '+label+' austauschen'} onChange={e=>{onFiles(e.target.files,item.index);e.target.value='';}}/></label>
            <button type="button" aria-label={family+' '+label+' entfernen'} onClick={()=>onFiles([],item.index)}><XCircle className="h-4 w-4"/></button>
          </span>}</div>
          <p className="break-all text-xs text-[var(--ops-text-muted)]">{item ? item.filename : 'Nicht ausgewählt'}</p>
          {item?.metadataFromFilename && <p className="mt-1 text-xs text-[var(--ops-text-muted)]">Fehlende Metadaten aus dem FIS-Dateinamen ergänzt.</p>}
        </div>;
      })}
    </div>)}</div>
    <div className="mt-2"><OpsButton onClick={onCancel} disabled={!files.length}><RefreshCcw className="mr-2 inline h-4 w-4"/>Auswahl zurücksetzen</OpsButton></div>
  </ContentCard>;
}


function visibleWorkflow(session: ImportSession | null): WorkflowStep[] {
  if (!session) return [{ id: 'validation', label: 'Technische Validierung', complete: false, current: true }, { id: 'decision', label: 'Entscheidung (falls erforderlich)', complete: false, current: false }, { id: 'approval', label: 'Freigeben', complete: false, current: false }, { id: 'import', label: 'Importieren', complete: false, current: false }];
  const status = session.status;
  const imported = status === 'IMPORTED';
  const validationComplete = status !== 'DRAFT';
  const pendingDecisions = session.approvals.some(item => item.decision === 'PENDING');
  const approved = ['APPROVED', 'IMPORTED'].includes(status);
  const clarification = ['WAITING_FOR_NATION', 'NATION_CLARIFICATION', 'RECHECK_REQUIRED'].includes(status)||Boolean(session.nationClarifications?.items.some(i=>i.required&&i.state==='OPEN'&&i.relevant!==false));
  return [
    { id: 'validation', label: 'Technische Validierung', complete: validationComplete, current: !validationComplete },
    { id: 'decision', label: 'Entscheidung (falls erforderlich)', complete: validationComplete && !pendingDecisions && !clarification, current: validationComplete && (pendingDecisions || clarification) },
    { id: 'approval', label: 'Freigeben', complete: approved, current: !approved && !pendingDecisions && !clarification && validationComplete },
    { id: 'import', label: 'Importieren', complete: imported, current: status === 'APPROVED' },
  ];
}

function Workflow({session,upload,action,actionStep,secondaryAction}:{session:ImportSession|null;upload:ReactNode;action:ReactNode;actionStep:WorkflowStep['id'];secondaryAction?:ReactNode}) {
  const steps = visibleWorkflow(session).map(step=>actionStep==='validation'?{...step,complete:false,current:step.id==='validation'}:step);
  const activeStep = steps.find(step => step.id === actionStep) ?? steps.find(step => step.current) ?? steps[0];
  return <section className="space-y-2 border-b border-[var(--ops-divider)] pb-3">
    <ol className="flex flex-wrap gap-x-4 gap-y-1 text-xs" aria-label="Importworkflow">
      {steps.map((step,index) => <li key={step.id} aria-current={step.id===activeStep.id?'step':undefined}
        className={`rounded px-2 py-1 ${step.id===activeStep.id?'bg-[var(--ops-tone-primary-surface)] font-bold text-[var(--ops-primary)]':'text-[var(--ops-text-muted)]'}`} >
        {step.complete && step.id!==activeStep.id ? '✓' : index+1} {step.label.replace(' (falls erforderlich)','')}
      </li>)}
    </ol>
    {action && <div className="ops-import-primary">{action}</div>}
    {upload}
    {secondaryAction && <div className="text-[var(--ops-text-muted)]" aria-label="Workflowverwaltung">{secondaryAction}</div>}
  </section>;
}

function primaryActionStep(session:ImportSession, files:File[], preview:FisImportPreview|null):WorkflowStep['id'] {
  if(files.length||(session.submissions?.length??0)>1&&nationReviewSelection({...session,preview:preview??undefined})||!preview||preview.planStale||preview.quotaRulesChanged||!preview.changePlan)return 'validation';
  return 'import';
}

function importPersonCount(plan: NonNullable<FisImportPreview['changePlan']>) {
  return plan.people.create.length + plan.people.update.length;
}

export function ImportTakeoverSummary({plan, hasOpenDecisions}: {
  plan: NonNullable<FisImportPreview['changePlan']>; hasOpenDecisions: boolean;
}) {
  return <div className="space-y-2 text-sm">
    <p>{plan.nation} · {plan.people.create.length} neu · {plan.people.update.length} aktualisiert · {plan.people.unchanged.length} unverändert</p>
    {plan.people.remove.length > 0 && <p>{plan.people.remove.length} Personen werden entfernt.</p>}
    {plan.memberships.remove.length > 0 && <><p><strong>{plan.memberships.remove.length} Competition-Zuordnungen werden entfernt.</strong></p>
      <details open={plan.memberships.remove.length <= 10}><summary>Betroffene Competition-Zuordnungen</summary><ul>
        {plan.memberships.remove.map((item, index) => <li key={index}>{item.name ?? item.personKey ?? item.personId} · {item.competitionName ?? `Competition ${item.competitionId}`}</li>)}
      </ul></details></>}
    {plan.operations.bookingIds.length > 0 && <p>{plan.operations.bookingIds.length} betroffene Buchungen.</p>}
    {plan.people.withheld?.length ? <><p><strong>{plan.people.withheld.length} Datensätze werden zurückgestellt.</strong></p>
      <ul>{plan.people.withheld.map((item, index) => <li key={index}>{item.name ?? [item.person?.firstname, item.person?.lastname].filter(Boolean).join(' ')} · {item.reason}</li>)}</ul></> : null}
    {hasOpenDecisions && <p>Offene Entscheidungen bleiben zur Bearbeitung sichtbar.</p>}
  </div>;
}

export function SessionPrimaryAction({canWrite=true,session,preview,files,loading,confirming,onPreview,onRecheck,onOpenTask,onImport,onOpenQuestions}:{
  canWrite?:boolean;session:ImportSession;preview:FisImportPreview|null;files:File[];loading:boolean;confirming:boolean;onPreview:()=>void;onRecheck:()=>void;onOpenTask:(task:OperationsTask)=>void;onImport:()=>void;onOpenQuestions?:()=>void;
}) {
  const pending = session.approvals.find(approval => approval.decision === 'PENDING');
  const disabled = !canWrite || loading || confirming;
  if (files.length) return <OpsButton onClick={onPreview} disabled={disabled || files.length < 2}>Dateien prüfen</OpsButton>;
  const needsJointReview = (session.submissions?.length ?? 0) > 1
    && nationReviewSelection({...session, preview:preview ?? undefined}, preview?.errors.some(issue => issue.code === 'IMPORT_SHARED_ACCOMMODATION_CONFLICT'));
  if (session.status === 'IMPORTED' && preview?.changePlan?.people.withheld?.some(item => item.groupKey))
    return <OpsButton onClick={onRecheck} disabled={disabled}>Zurückgestellte Personen prüfen</OpsButton>;
  if (session.status === 'IMPORTED' && !hasOpenSubmissions(session) && !pending && !preview?.planStale && !preview?.quotaRulesChanged) return null;
  if (needsJointReview) return <OpsButton onClick={onRecheck} disabled={disabled}>Gemeinsame Prüfung fortsetzen</OpsButton>;
  if (!preview?.changePlan || preview.planStale || preview.quotaRulesChanged) return <OpsButton onClick={onRecheck} disabled={disabled}>Prüfung fortsetzen</OpsButton>;
  if (session.status === 'IMPORTED') return <OpsButton onClick={onRecheck} disabled={disabled}>Erneut prüfen</OpsButton>;
  const openQuestion = session.nationClarifications?.items.some(i => i.required && i.state === 'OPEN' && i.relevant !== false);
  return <div className="flex flex-wrap items-center gap-2">
    <OpsButton className="border-[var(--ops-primary)] bg-[var(--ops-tone-primary-surface)]" onClick={onImport} disabled={disabled}>
      {preview.errors.length ? 'Übernahme prüfen' : `Importieren (${importPersonCount(preview.changePlan)} Personen)`}
    </OpsButton>
    {preview.errors.length > 0 && <span>Der Änderungsplan zeigt, welche Personen übernommen werden können.</span>}
    {pending && <OpsButton disabled={disabled} onClick={() => onOpenTask(buildOperationsTask(session, pending))}>Entscheidungen bearbeiten</OpsButton>}
    {openQuestion && <OpsButton disabled={disabled} onClick={onOpenQuestions
      ?? (() => document.getElementById('nation-clarifications')?.scrollIntoView({block:'center'}))}>Rückfrage klären</OpsButton>}
  </div>;
}

function CompletedDecisions({session,onOpen,grouped=false}:{grouped?:boolean;session:ImportSession;onOpen:(task:OperationsTask)=>void}) {
  const completed=session.approvals.filter(approval=>approval.decision==='APPROVED');
  if(!completed.length) return null;
  return <section className="border-t border-[var(--ops-divider)] pt-3"><h3 className="text-sm font-bold">Abgeschlossene Entscheidungen</h3><div className="mt-3 space-y-2">{(grouped?groupImportItems(completed,approval=>approval.quotaDetails?.family?familyImportPlacement([approval.quotaDetails.family]):approval.quotaDetails?.discipline?quotaImportPlacement(approval.quotaDetails.discipline,session.importControl):familyImportPlacement()):[{area:'',items:completed}]).map(section=><Fragment key={section.area}>{grouped&&<h4 className="pt-2 text-sm font-bold">{section.area}</h4>}{section.items.map(approval=><OperationsTaskRow key={approval.id} task={buildOperationsTask(session,approval)} onOpen={()=>onOpen(buildOperationsTask(session,approval))}/>)}</Fragment>)}</div></section>;
}
function SessionHistory({session,onShowDecision}:{session:ImportSession;onShowDecision:(id:string)=>void}) {
  const [open, setOpen] = useState(false);
  const [history, setHistory] = useState<ImportSession['history'] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!open) return;
    let active = true;
    setFailed(false);
    setHistory(null);
    api.getImportSessionHistory(session.id).then(result => {
      if (active) setHistory(result.history);
    }).catch(() => {
      if (active) setFailed(true);
    });
    return () => { active = false; };
  }, [open, session]);
  const [visible, setVisible] = useState(15);
  const people = useMemo(() => new Map(session.preview?.people.map(p=>[p.matchKey, `${p.firstname} ${p.lastname}`]) ?? []), [session.preview]);
  const groups = useMemo(() => groupImportHistory(history ?? []), [history]);
  const date = (timestamp: string) => new Date(timestamp).toLocaleString('de-DE', {dateStyle:'medium',timeStyle:'short',timeZone:'Europe/Berlin'});
  const evidence = (event: ImportHistoryEvent) => {
    const document = importHistoryDocument(event.description);
    const fields = document ? [...new Set([...Object.keys(document.old && typeof document.old==='object' ? document.old : {}), ...Object.keys(document.new && typeof document.new==='object' ? document.new : {})])] : [];
    return <div className="space-y-2 px-3 py-2 text-sm [overflow-wrap:anywhere]">
      <p className="text-xs text-[var(--ops-text-muted)]">{date(event.timestamp)} · {event.user} · {event.versionId ? `Prüfstand ${session.versions.find(v=>v.id===event.versionId)?.version ?? event.versionId}` : 'Ohne Prüfstand'}</p>
      {fields.length > 0 && <div className="overflow-x-auto" role="region" tabIndex={0} aria-label="Feldänderungen"><table className="w-full text-left text-sm"><thead><tr><th className="p-2">Feld</th><th className="p-2">Vorher</th><th className="p-2">Nachher</th></tr></thead><tbody>{fields.map(field=><tr key={field}><th scope="row" className="ops-table-wrap p-2">{detailLabels[field]??field}</th><td className="ops-table-wrap p-2">{(document!.old as Record<string,unknown>)?.[field] == null ? '—' : displayValue((document!.old as Record<string,unknown>)[field])}</td><td className="ops-table-wrap p-2">{(document!.new as Record<string,unknown>)?.[field] == null ? '—' : displayValue((document!.new as Record<string,unknown>)[field])}</td></tr>)}</tbody></table></div>}
      {document ? <dl className="space-y-1">{Object.entries(document).filter(([key])=>!['old','new'].includes(key) || !fields.length).map(([key,value])=><div key={key}><dt className="font-semibold">{detailLabels[key]??key}</dt><dd>{displayValue(value)}</dd></div>)}</dl> : event.description && <p className="whitespace-pre-wrap">{event.description}</p>}
      {event.decisionId && <OpsButton onClick={()=>onShowDecision(event.decisionId!)}>Entscheidung ansehen</OpsButton>}
      <details><summary>Technischer Nachweis</summary><p>Ereignis {event.id} · {event.type} · Versions-ID {event.versionId??'—'}</p>{event.description&&<pre className="whitespace-pre-wrap break-words text-xs">{event.description}</pre>}</details>
    </div>;
  };
  return <details className="border-t border-[var(--ops-divider)]" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Historie <span className="ml-auto text-xs font-normal text-[var(--ops-text-muted)]">{session.versions?.length ?? 0} technische Prüfstände</span></summary>
    {open && (failed ? <p role="alert">Historie konnte nicht geladen werden. Zum Wiederholen schließen und erneut öffnen.</p> : !history ? <p role="status">Historie wird geladen …</p> : groups.length ? <>
      <ol className="divide-y divide-[var(--ops-divider)]">{groups.slice(0,visible).map(events=><li key={events[0].id}><details>
        <summary><span><span className="block text-xs font-normal text-[var(--ops-text-muted)]">{date(events[0].timestamp)}</span>{events.length>1 ? `Meldung ${events.length}-mal erneut geprüft` : importHistoryTitle(events[0], people)}</span></summary>
        {events.length===1 ? evidence(events[0]) : <div className="ml-3 border-l border-[var(--ops-divider)] pl-2">{events.map(event=><details key={event.id}><summary>{date(event.timestamp)} · {event.user}</summary>{evidence(event)}</details>)}</div>}
      </details></li>)}</ol>
      {visible<groups.length&&<OpsButton onClick={()=>setVisible(count=>count+15)}>Weitere Ereignisse ({groups.length-visible})</OpsButton>}
    </> : <EmptyState title="Noch keine Historieneinträge"/>)}
  </details>;
}
function UploadCard({files,onChange}:{files:File[];onChange:UploadHandler}) { return <ContentCard surface="elevated" className="p-2"><div className="flex flex-wrap items-center justify-between gap-2"><SectionHeader title="Dateien hinzufügen oder aktualisieren"/></div><button type="button" onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();onChange(e.dataTransfer.files);}} onClick={()=>document.getElementById('fis-files-input')?.click()} className="mt-2 block w-full cursor-pointer rounded-xl border-2 border-dashed border-[var(--ops-border-strong)] bg-[var(--ops-surface)] p-3 text-center hover:bg-[var(--ops-tone-primary-surface)]"><Upload className="mx-auto h-7 w-7 text-[var(--ops-primary)]"/><p className="mt-1 font-bold">{files.length ? `${files.length} Datei(en) ausgewählt` : 'Dateien auswählen oder ablegen'}</p><p className="mt-0.5 text-xs text-[var(--ops-text-muted)]">Bis zu vier Dateien · ein oder beide Sportbereiche<br/>{REQUIRED_FILE_HINTS.join(' + ')}</p></button></ContentCard>; }

type FisImportPreviewPersonWithKey = FisImportPreview['people'][number] & { matchKey?: string };
function usePreviewRoomDemand(preview:FisImportPreview|null,planning?:NNPlanningControls['planning']) {
 const demandPeople=useMemo(()=>{
   if(!preview)return [];
   const imported=planning?.mode==='LIVE'?planning.operationalQuota?.people??[]:[];
   return preview.people.map(person=>{
     if(person.existingAthleteId!=null||!person.matchKey)return person;
     const ids=new Set(imported.filter(item=>item.matchKey===person.matchKey&&item.nationCode===person.nationCode
       && item.personId!=null).map(item=>Number(item.personId)));
     return ids.size===1?{...person,existingAthleteId:[...ids][0]}:person;
   });
 },[preview,planning]);
 const demand=useMemo(()=>{
   if(!preview)return null;
   const excluded=planning?.rows.flatMap(row=>row.replacedPersonIds)??[];
   return concreteRoomDemand(excelDemandRecords(demandPeople,preview.rooms,excluded));
 },[preview,planning,demandPeople]);
 const peak=demand?.days.reduce((best,day)=>day.rooms>best.rooms?day:best,demand.days[0]);
 const provisional=demand?.provisional||Boolean(preview?.errors.length||planning?.rows.some(row=>row.conflict)
   ||!planning);
 return <>Zimmerbedarf{provisional?' (vorläufig)':''}
    {peak?<> · {new Date(peak.date+'T00:00:00Z').toLocaleDateString('de-DE',{day:'2-digit',month:'2-digit',timeZone:'UTC'})}: {peak.rooms} {demand?.unknownRooms || demand?.unknownDates ? 'bekannt' : 'gesamt'} · {peak.dz} DZ · {peak.ez} EZ{demand?.unknownRooms?` · bis zu ${demand.unknownRooms} Personen ohne Zimmerart`:''}</>: !provisional ? ' · 0 gesamt · 0 DZ · 0 EZ' : ' · keine belastbaren Nachtwerte'}
    {demand?.unknownDates?` · ${demand.unknownDates} ohne Zeitraum`:''}</>;
}

export function PreviewCard({section,displayFamily='all',displayControl,scopeLabel,viewFindings,roomDemandLabel,operational,preview,peopleRows,roomRows,onOpen,control,onFilter,onPeople,grouped=false,onGrouped}:{section?:'import'|'quotas';displayFamily?:string;displayControl?:ReactNode;scopeLabel?:string;viewFindings?:ReturnType<typeof importFindings>;roomDemandLabel?:ReactNode;operational?:Pick<NNPlanningControls,'planning'|'busy'|'error'>;grouped?:boolean;onGrouped?:(value:boolean)=>void;preview:FisImportPreview|null;peopleRows:ReactNode[][];roomRows:ReactNode[][];onOpen:(detail:Detail)=>void;control?:ImportControl;onFilter?:(area:'people'|'rooms',filter:ImportListFilter)=>void;onPeople?:(filter:QuotaPeopleFilter)=>void}) {
 const tile='flex min-w-0 flex-col gap-1 text-sm';
 const openPeople=()=>onOpen({title:'Personen der Importvorschau',rows:peopleRows,headers:PEOPLE_HEADERS});
 const openRooms=()=>onOpen({title:'Zimmer der Importvorschau',rows:roomRows,headers:['Person 1','Person 2','Zimmer','Aufenthalt','Importstatus']});
 const findings=viewFindings??(preview?importFindings(preview,control):[]);
 const personFilters=(['error','clarification','noRoom','stay','stayUnclear','singleRoom','special'] as const).map(filter=>({filter,count:filter==='error'?(preview?.errors.filter(i=>!i.code.startsWith('ROOM_')).length??0):(preview?.people.filter(p=>personMatchesImportFilter(p,filter,preview,control,findings)).length??0)})).filter(h=>h.count);
 const planning=operational?.planning;
 const calculatedRoomDemandLabel=usePreviewRoomDemand(roomDemandLabel===undefined?preview:null,planning);
 const demandText=roomDemandLabel??calculatedRoomDemandLabel;
 const sportIssues=sportClarifications(control);
 const ez=preview?singleRoomSummary(preview):null;
 const operative=planning?.operationalQuota;
 const groupNames=new Set(control?.quotaGroups?.filter(group=>sportAreaValue(group.family)===displayFamily).map(group=>group.name));
 const operativeRows=displayFamily==='all'?operative?.rows:operative?.rows.filter(row=>groupNames.has(row.discipline));
 const operativeStatus=operational?.busy?'wird berechnet …':operational?.error||!operative?'Bewertung nicht verfügbar'
   : displayFamily!=='all'&&!operativeRows?.length?'Keine zugeordneten Kontexte'
   : (displayFamily==='all'&&operative.conflict)||operativeRows?.some(row=>row.officialsExceeded||row.singleRoomsPending>0||row.coverageChanged)
     ?'Klärungsbedarf':'aktuell bewertet';
 const officialsOver = preview?.quotaChecks?.filter(row => row.officialsExceeded).length ?? 0;
 const roomFilters=(['error','clarification','partner'] as const).map(filter=>({filter,count:filter==='error'?(preview?.errors.filter(i=>i.code.startsWith('ROOM_')).length??0):(preview?.rooms.filter(r=>roomMatchesImportFilter(r,filter,preview,control)).length??0)})).filter(h=>h.count);

 return <section aria-label={section==='quotas'?'Quoten':'Importvorschau'}><h3 className="text-sm font-bold">{section==='quotas'?'Quoten':'Importvorschau'}</h3>{!section&&importScopeLabel(preview)&&<p className="text-xs text-[var(--ops-text-muted)]">{importScopeLabel(preview)}</p>}{(displayControl||onGrouped)&&<div className="mt-3 flex flex-wrap items-center justify-between gap-3">{displayControl}{onGrouped&&<div className="flex flex-wrap items-center gap-2 text-sm sm:ml-auto"><span id="import-group-label">Gruppieren:</span><ToggleButtonGroup size="small" exclusive value={grouped} aria-labelledby="import-group-label" onChange={(_,value:boolean|null)=>{if(value!==null)onGrouped(value);}}><ToggleButton value={false}>Aus</ToggleButton><ToggleButton value={true}>Ein</ToggleButton></ToggleButtonGroup></div>}</div>}{scopeLabel&&<p className="mt-2 text-xs text-[var(--ops-text-muted)]">Prüf- und Importumfang · {scopeLabel}</p>}<div className={`mt-3 grid gap-3 sm:grid-cols-2 ${section?'':'2xl:grid-cols-4'}`}>
  {section!=='quotas' && <>
  <div className={tile}><button type="button" onClick={openPeople} className="ops-import-action"><strong>Personen</strong><p>{preview?.people.length??0} Personen{preview?.replacementScope?.kind==='SPORT_FAMILY'&&!preview?.submissionSources ? ' aus diesen Dateien' : ''}</p></button>{personFilters.map(h=><button type="button" key={h.filter} onClick={()=>onFilter?onFilter('people',h.filter):openPeople()} className="ops-import-link text-left text-sm">{h.count} {importListFilters[h.filter]}</button>)}{preview&&!personFilters.some(h=>h.filter==='error'||h.filter==='clarification'||h.filter==='stay'||h.filter==='stayUnclear')&&<span className="mt-auto pt-2 text-sm text-[var(--ops-success)]">OK</span>}</div>
  <div className={tile}><button type="button" onClick={openRooms} className="ops-import-action"><strong>Zimmerzuordnungen</strong><p>{preview?.rooms.length??0} Zimmerangaben</p></button>{roomFilters.map(h=><button type="button" key={h.filter} onClick={()=>onFilter?onFilter('rooms',h.filter):openRooms()} className="ops-import-link text-left text-sm">{h.count} {h.filter==='partner'?'Partner ungeklärt':importListFilters[h.filter]}</button>)}{preview&&<p className="mt-2 text-xs text-[var(--ops-text-muted)]">{demandText}{displayFamily!=='all'?' · Gesamt-Nation (Prüfentwurf)':''}</p>}{preview&&!roomFilters.length&&<span className="mt-auto pt-2 text-sm text-[var(--ops-success)]">OK</span>}</div>
  </>}
  {section!=='import' && <>
  <div className={tile}><button type="button" onClick={()=>onOpen({title:'Officials & EZ-Quote'})} className="ops-import-action"><strong className="block mb-1">Officials &amp; EZ</strong>{officialsOver>0&&<span className="block font-semibold text-[var(--ops-warning)]">Officials-Limit überschritten ({officialsOver} Kontexte)</span>}{displayFamily!=='all'?<span className="block">
    {preview?.quotaChecks?.length
      ? `${preview.quotaChecks.filter(row=>row.singleRoomsPending>0).length} EZ-Kontexte offen · Importprüfung`
      : 'Keine zugeordneten Officials-/EZ-Kontexte'}
    {operational&&<span className="block text-xs text-[var(--ops-text-muted)]">Operativ: {operativeStatus}{operative?.conflict?' · Auswahlkonflikt Gesamt-Nation':''}</span>}
  </span>:<>{operational&&<span className="block text-xs text-[var(--ops-text-muted)]">Operativ: {operativeStatus}</span>}<span className="block">{preview?.quotaOverview?.nations.reduce((sum,n)=>sum+n.ezDecisionsOpen,0)??0} EZ-Kontexte offen · Importprüfung</span><span className="block text-xs">{ez&&!ez.complete||preview?.quotaOverview?.nations.some(n=>n.coverageReviewRequired||n.incomplete)?'Abdeckung prüfen':ez?.counts.PENDING?'EZ-Entscheidung offen':ez?.available?'Keine offenen EZ-Entscheidungen':'EZ-Prüfung offen'}</span></>}</button>{displayFamily==='all'&&ez&&ez.counts.PENDING>0&&<button type="button" className="ops-import-link text-left text-sm" onClick={()=>onPeople?.({role:'people',personKeys:ez.personKeys.PENDING})}>{ez.counts.PENDING} EZ-Personen offen</button>}</div>
  <div className={tile}><button type="button" onClick={()=>onOpen({title:'Athleten-/Disziplinquote'})} className="ops-import-action"><strong className="block mb-1">Athletenquote &amp; Wettbewerbsstarts</strong>{preview?.athleteQuotaChecks?.map(q=><span className="block" key={`${q.nationCode}/${q.topLevelDiscipline}`}>{sportAreaLabel(q.topLevelDiscipline)}: {q.athleteQuotaUsed} / {q.athleteQuotaLimit} · Familienquote</span>)}<span>{preview?<AthleteQuotaPreviewStatus preview={preview}/>: 'Noch keine Vorschau'}</span></button>{sportIssues.length>0&&<button type="button" onClick={()=>onOpen({title:'Athleten-/Disziplinquote',focusSport:true})} title={sportIssues.map(row=>`${row.nation} · ${row.name}`).join('; ')} className="ops-import-link text-left text-sm">{sportIssues.length} {sportIssues.length===1?'Sportliche Prüfung offen':'Wettbewerbspositionen prüfen'}<span className="block text-xs font-normal">{sportIssues.map(row=>`${competitionDisplayName(row.name)} ${row.gender==='M'?'Männer':['F','W'].includes(row.gender??'')?'Frauen':row.gender??''}`).join(' · ')}</span></button>}</div>
  </>}
 </div></section>;
}
export function athleteQuotaRows(preview:FisImportPreview|null):ReactNode[][] {
  const extent=(v?:import('../types').QuotaExtent)=>v?`Gesamtgrenze: ${v.total} · Männer: ${v.M} · Frauen: ${v.F}`:'—';
  return preview?.athleteQuotaChecks?.map(q=>[sportAreaLabel(q.topLevelDiscipline),`${q.athleteQuotaUsed} / ${q.athleteQuotaLimit}`,`${q.athleteGenderUsed.M} / ${q.athleteGenderLimit}`,`${q.athleteGenderUsed.F} / ${q.athleteGenderLimit}`,extent(q.approvedExtent),extent(q.uncoveredExtent),q.decisionStatus==='PENDING'?'Offen':q.decisionStatus==='APPROVED'?'Ausnahme genehmigt':q.athleteQuotaStatus==='INCOMPLETE'?'Unvollständig':'Innerhalb der Quote']) ?? [];
}
const quotaHeaders = ['Event Group','Gender','Athleten','Officials Basis','Officials gemeldet','EZ Anspruch','EZ angefordert','Handlungsbedarf'];
function quotaRows(preview: FisImportPreview | null): ReactNode[][] {
  return preview?.quotaChecks?.map(q => [q.discipline,q.gender,q.athletes,q.officialQuota,<Tooltip title={`${q.officials} eindeutige Officials in diesem Kontext. Dieselbe Person kann in M und W berücksichtigt sein. M/W-Werte nicht als globale Personenzahl addieren.`}><span tabIndex={0} className="cursor-help border-b border-dotted border-[var(--ops-border)]">{q.officials}</span></Tooltip>,q.singleRoomsAllowed,q.singleRoomsRequested,q.singleRoomsPending > 0 ? <StatusChip tone="warning">+{q.singleRoomsPending} EZ offen</StatusChip> : <StatusChip tone="success">✓</StatusChip>]) ?? [];
}
const issueCopy:Record<string,{message:string;causes?:string[];action:string}>={
  ENTRY_MISSING_COLUMNS:{message:'Die ENTRIES-LIST hat eine fehlerhafte Excel-Struktur: Pflichtspalten fehlen.',action:'Bitte eine korrigierte Meldeliste beim Verband anfordern.'},
  ROOM_MISSING_COLUMNS:{message:'Die Zimmerliste hat eine fehlerhafte Excel-Struktur: Pflichtspalten fehlen.',action:'Bitte eine korrigierte Meldeliste beim Verband anfordern.'},
  ENTRY_DUPLICATE_PERSON:{message:'Eine Person ist mehrfach in der Meldeliste enthalten.',action:'Bitte die doppelte Person durch den Verband korrigieren lassen.'},
  ENTRY_INVALID_ARRIVAL_DATE:{message:'Das Anreisedatum ist ungültig.',action:'Bitte eine korrigierte Meldeliste beim Verband anfordern.'},
  ENTRY_INVALID_DEPARTURE_DATE:{message:'Das Abreisedatum ist ungültig.',action:'Bitte eine korrigierte Meldeliste beim Verband anfordern.'},
  ENTRY_INVALID_STAY_RANGE:{message:'Das Abreisedatum liegt vor dem Anreisedatum.',action:'Bitte die Aufenthaltsdaten durch den Verband korrigieren lassen.'},
  ROOM_PERSON_NOT_FOUND:{message:'Neue Person erkannt.',action:'Die Person wird beim Import neu angelegt.'},
  ROOM_PARTNER_NOT_FOUND:{message:'Zimmerpartner konnte nicht eindeutig zugeordnet werden.',action:'Bitte vollständigen Namen und Nation mit der Entries-Liste abgleichen. Die Zuordnung bleibt ungeklärt.'},
  ENTRY_SINGLE_ROOM_CONTEXT_UNRESOLVED:{message:'Einzelzimmer ohne gültigen Quota-Kontext muss geprüft werden.',action:'Bitte die exakten Competition-Zuordnungen klären oder einen ausdrücklich geprüften EZ-Sonderstatus dokumentieren.'},
  ENTRY_WSC_SOURCE_EVIDENCE_MISSING:{message:'Die gespeicherten WSC-Quellzuordnungen sind unvollständig.',action:'Bitte die Entries-/Room-Listen erneut zur Prüfung hochladen.'},
  ROOM_INVALID_ARRIVAL_DATE:{message:'Das Anreisedatum ist ungültig.',action:'Bitte eine korrigierte Meldeliste beim Verband anfordern.'}, ROOM_INVALID_DEPARTURE_DATE:{message:'Das Abreisedatum ist ungültig.',action:'Bitte eine korrigierte Meldeliste beim Verband anfordern.'},
  ROOM_INVALID_STAY_RANGE:{message:'Die Abreise liegt vor der Anreise.',action:'Bitte die Aufenthaltsdaten durch den Verband korrigieren lassen.'}, ROOM_DAY_VALUE_NOT_NUMERIC:{message:'Die Zimmerbelegung enthält einen ungültigen Wert.',action:'Keine Aktion erforderlich'}, ROOM_NO_DAY_OVERLAP:{message:'Der Aufenthalt liegt außerhalb des gemeldeten Zeitraums.',action:'Keine Aktion erforderlich'},
};
const detailLabels:Record<string,string>={old:'Vorher',new:'Nachher',personKey:'Personenkennung',reason:'Begründung',sourceRows:'Quellnachweise',versionId:'Quellversion-ID',row:'Zeile',summary:'Importergebnis',peopleCreated:'Personen angelegt',peopleUpdated:'Personen aktualisiert',planDigest:'Plan-Digest',removedPeople:'Entfernte Personen',approvalEvidence:'Genehmigungsnachweise',released:'Zur FIS-Meldung zurückgesetzt',accommodationRequirement:'Unterkunftsbedarf',accommodationRequirementSource:'Bedarfsquelle',firstname:'Vorname',lastname:'Nachname',nationCode:'Nation',discipline:'Disziplin',gender:'Gender',hotel:'Hotel',roomType:'Zimmertyp',sharedWithName:'Zimmerpartner',sharedWithNationcode:'Nation',arrivalDate:'Anreise',departureDate:'Abreise',value:'Wert'};
function displayValue(value:unknown):string { if(value===null||value===undefined||value==='')return 'Noch zu ermitteln'; if(Array.isArray(value))return value.map(displayValue).join(', '); if(typeof value==='object')return Object.entries(value as Record<string,unknown>).map(([key,item])=>`${detailLabels[key]??key}: ${displayValue(item)}`).join(' · '); return String(value); }
function RecordSection({title,children}:{title:string;children:ReactNode}) { return <section><h3 className="mb-2 text-xs font-extrabold uppercase tracking-wider text-[var(--ops-text-subtle)]">{title}</h3><div className="rounded-xl border border-[var(--ops-border)] bg-[var(--ops-surface-elevated)] p-4">{children}</div></section>; }
function IssueRecord({issue,isInformation,isDecision}:{issue:FisImportIssue;isInformation:boolean;isDecision:boolean}) { const copy=issueCopy[issue.code]; const detected=/discipline/i.test(issue.code); return <article className="space-y-4"><RecordSection title="1. Was ist passiert?"><p className="font-bold">{detected?'Disziplin automatisch erkannt':copy?.message??issue.message}</p>{detected&&<p className="mt-2 text-sm text-[var(--ops-text-muted)]">Erkannt: {displayValue(issue.details?.discipline??issue.details?.value)} · Quelle: Dateiname</p>}</RecordSection>{Object.keys(issue.details??{}).length>0&&<RecordSection title="2. Betroffene Daten"><div className="grid gap-3 sm:grid-cols-2">{Object.entries(issue.details??{}).map(([key,value])=><div key={key}><div className="text-xs font-bold text-[var(--ops-text-subtle)]">{detailLabels[key]??key}</div><div className="font-semibold">{displayValue(value)}</div></div>)}</div></RecordSection>}<RecordSection title="3. Auswirkung"><div className="flex gap-2 font-bold">{isInformation?<CheckCircle className="h-5 w-5 text-[var(--ops-success)]"/>:<AlertTriangle className="h-5 w-5 text-[var(--ops-warning)]"/>}{isInformation?'Information · keine zusätzliche Importsperre':isDecision?'Fachlich klären · keine zusätzliche Importsperre':'Import ist bis zur Korrektur blockiert'}</div></RecordSection><InfoPanel tone={isInformation?'success':'info'} title="Was ist jetzt zu tun?">{isInformation?'Hinweis anhand der Quelldaten nachvollziehen.':isDecision?'Sachverhalt bei Bedarf mit Nation oder FIS klären. Bestehende Genehmigungsfälle bleiben unverändert.':copy?.action??'Bitte die fehlerhaften Quelldaten korrigieren.'}</InfoPanel></article>; }
function DetailDialog({quotaPreview,displayFamily,accommodationCounts,roomDemandLabel,error,deferredRows,hasDeferredPeople,nn,grouped=false,groupedRows,detail,onClose,preview,control,personFilter,onFilter,search,onSearch,quotaPeopleFilter,onQuotaPeople}:{quotaPreview:FisImportPreview|null;displayFamily:string;accommodationCounts:Record<AccommodationRequirement,number>;roomDemandLabel:ReactNode;error?:string|null;deferredRows?:Set<ReactNode[]>;hasDeferredPeople?:boolean;nn?:NNPlanningControls;grouped?:boolean;groupedRows?:Array<{area:string;group?:string;items:ReactNode[][]}>;detail:Detail|null;onClose:()=>void;preview:FisImportPreview|null;control?:ImportControl;personFilter:ImportListFilter;onFilter:(kind:ImportListFilter)=>void;search:string;onSearch:(value:string)=>void;quotaPeopleFilter:QuotaPeopleFilter|null;onQuotaPeople:(filter:QuotaPeopleFilter|null)=>void}) {
  const [page,setPage]=useState(0);
  useEffect(()=>setPage(0),[detail?.title,displayFamily,personFilter,search,quotaPeopleFilter]);
  const pageSize=25;
  const paginate=detail?.title==='Personen der Importvorschau';
  const rowCount=detail?.rows?.length??0;
  const currentPage=Math.min(page,Math.max(0,Math.ceil(rowCount/pageSize)-1));
  let offset=0;
  const sections=(groupedRows??[{area:'',items:detail?.rows??[]}]).map(section=>{
    const start=offset;
    offset+=section.items.length;
    return paginate?{...section,items:section.items.slice(Math.max(0,currentPage*pageSize-start),
      Math.max(0,(currentPage+1)*pageSize-start))}:section;
  }).filter(section=>section.items.length);
  if(detail && ['Officials & EZ-Quote','Quota & EZ','Athleten-/Disziplinquote'].includes(detail.title))return <QuotaOverviewDialog displayFamily={displayFamily} nn={nn} grouped={grouped} preview={quotaPreview} control={control} kind={detail.title==='Athleten-/Disziplinquote'?'athlete':'officials'} onPeople={onQuotaPeople} focusSport={detail.focusSport} onClose={onClose}/>;
  const isQuota=detail?.title === 'Officials & EZ-Quote';
  const wide= isQuota || detail?.title === 'Personen der Importvorschau';
  const uncheckable=detail?.title==='Personen der Importvorschau'
    ? (control?.people??[]).filter(person=>person.stayWindow?.reason&&person.stayWindow.reason!=='NO_ROOM') : [];
  const unavailableLabel=uncheckable.every(person=>person.stayWindow?.reason==='EVENT_DATES_UNCLEAR')
    ? stayWindowText(uncheckable[0]?.stayWindow) : 'Event-/Aufenthaltsdaten unklar';
  return (
    <EnterpriseDialog open={Boolean(detail)} onClose={onClose} size={wide?'table':'large'} title={<>{detail?.title}<div className="text-sm font-normal text-[var(--ops-text-muted)]">{detail?.subtitle}</div></>}>
        <div className="ops-import-ui">{paginate&&<div className="mb-3 text-sm" aria-label="Unterkunftsbedarf der Anzeige">
          <p>{displayFamily!=='all'?`${sportAreaLabel(displayFamily)} · `:''}{Object.values(accommodationCounts).reduce((total,count)=>total+count,0)} Personen · {accommodationCounts.REQUIRED} Unterkunft benötigt · {accommodationCounts.NO_ROOM} No Room · {accommodationCounts.NO_DISPO} No Dispo · {accommodationCounts.UNRESOLVED} ungeklärt</p>
          <p className="text-xs text-[var(--ops-text-muted)]">{roomDemandLabel}{displayFamily!=='all'?' · Gesamt-Nation (Prüfentwurf)':''}</p>
        </div>}
        {detail?.title==='Personen der Importvorschau' && error && <div role="alert" className="mb-3">
          <InfoPanel tone="error" title="Aktion fehlgeschlagen"><span className="whitespace-pre-line">{error}</span></InfoPanel>
        </div>}
        {['Personen der Importvorschau','Zimmer der Importvorschau'].includes(detail?.title??'')&&preview&&<div className="space-y-3"><div className="flex flex-wrap gap-3"><label className="text-sm">Person suchen<input value={search} onChange={e=>onSearch(e.target.value)} className="ml-2 rounded border border-[var(--ops-border)] bg-[var(--ops-background)] p-2"/></label><label className="text-sm">Anzeigen<select value={personFilter} onChange={e=>onFilter(e.target.value as ImportListFilter)} className="ml-2 rounded border border-[var(--ops-border)] bg-[var(--ops-background)] p-2">{Object.entries(importListFilters).map(([key,label])=><option key={key} value={key}>{key==='all'&&detail?.title==='Personen der Importvorschau'?'Alle Personen':label}</option>)}</select></label></div></div>}
        {detail?.title==='Personen der Importvorschau'&&uncheckable.length>0&&<button type="button" className="my-2 text-left text-sm text-[var(--ops-warning)]" onClick={()=>{onQuotaPeople(null);onSearch('');onFilter('stayUnclear');}}>{uncheckable.length} Aufenthalte nicht prüfbar · {unavailableLabel}</button>}
        {personFilter==='error'&&preview&&detail?.title==='Zimmer der Importvorschau'&&<ul className="space-y-1 text-sm text-[var(--ops-error)]">{preview.errors.filter(i=>i.code.startsWith('ROOM_')).map((issue,index)=><li key={index}>{issue.message}</li>)}</ul>}
        {detail?.title==='Personen der Importvorschau'&&quotaPeopleFilter&&<div className="mb-2 flex flex-wrap items-center gap-2 text-sm" aria-label="Quoten-Personenfilter"><strong>{quotaPeopleFilter.role==='officials'?'Officials':quotaPeopleFilter.role==='athletes'?'Athleten':'Personen'}{quotaPeopleFilter.nation?` · ${quotaPeopleFilter.nation}`:''}{quotaPeopleFilter.group?` · ${quotaPeopleFilter.group}`:''}{quotaPeopleFilter.multipleGroups?' · Mehrere Event Groups':''}{quotaPeopleFilter.competition?` · ${quotaPeopleFilter.competition}`:''}{quotaPeopleFilter.family?` · ${quotaPeopleFilter.family}`:''}{quotaPeopleFilter.gender?` · ${quotaPeopleFilter.gender==='M'?'Männer':'Frauen'}`:''}</strong><button type="button" className="text-[var(--ops-primary)] underline" onClick={()=>onQuotaPeople(null)}>Filter aufheben</button></div>}
        <div className="space-y-6">{(['Personen der Importvorschau','Zimmer der Importvorschau'].includes(detail?.title??'')?[]:detail?.issues)?.map((issue,i)=><IssueRecord key={`${issue.code}-${i}`} issue={issue} isInformation={!preview?.errors.some(e=>e.code===issue.code)&&!control?.issues.some(i=>i.code===issue.code&&i.kind==='clarification')} isDecision={!preview?.errors.some(e=>e.code===issue.code)&&Boolean(control?.issues.some(i=>i.code===issue.code&&i.kind==='clarification'))}/>)}</div>
        {hasDeferredPeople&&['Personen der Importvorschau','Zimmer der Importvorschau'].includes(detail?.title??'')&&<p className="mt-2 text-xs text-[var(--ops-text-muted)]">„Nicht disponieren“ kennzeichnet den ausdrücklich ausgeschlossenen Unterkunftsbedarf. Die Planungsempfehlung wird separat angezeigt.</p>}
        {detail?.rows&&detail.rows.length>0&&<div tabIndex={0} role="region" aria-label={`${detail.title} – Tabelle horizontal scrollbar`} className="mt-3 overflow-x-auto"><table className={`w-full text-sm ${wide ? 'min-w-[1050px]' : ''}`}><thead><tr>{detail.headers?.map(h=><th key={h} className={`border-b border-[var(--ops-divider)] px-3 py-2 whitespace-nowrap text-xs uppercase text-[var(--ops-text-subtle)] ${isQuota && quotaHeaders.indexOf(h) >= 2 && quotaHeaders.indexOf(h) <= 6 ? 'text-right' : 'text-left'}`}>{h}</th>)}</tr></thead><tbody>{sections.map((section,index)=><Fragment key={index}>{groupedRows&&<tr><th scope="rowgroup" colSpan={detail.headers?.length} className="bg-[var(--ops-surface-elevated)] px-3 py-2 text-left">{section.area}<span className="ml-2 text-xs font-normal">{section.items.length} {detail.title==='Personen der Importvorschau'?'Personen':'Zimmerangaben'}</span></th></tr>}{section.items.map((r,i)=><tr key={i} data-provisional-planning={deferredRows?.has(r)?'deferred':undefined} className={`border-b border-[var(--ops-divider)] ${deferredRows?.has(r)?'bg-[var(--ops-surface-elevated)] text-[var(--ops-text-muted)]':''}`}>{r.map((c,j)=><td key={j} className={`px-3 py-2 ${isQuota && j >= 2 && j <= 6 ? 'text-right tabular-nums' : ''}`}>{c}</td>)}</tr>)}</Fragment>)}</tbody></table></div>}
        {paginate&&rowCount>pageSize&&<nav aria-label="Seiten der Personenliste" className="mt-3 flex items-center gap-3 text-sm">
          <OpsButton disabled={currentPage===0} onClick={()=>setPage(currentPage-1)}>Zurück</OpsButton>
          <span>{currentPage*pageSize+1}–{Math.min(rowCount,(currentPage+1)*pageSize)} von {rowCount}</span>
          <OpsButton disabled={(currentPage+1)*pageSize>=rowCount} onClick={()=>setPage(currentPage+1)}>Weiter</OpsButton>
        </nav>}
        {detail&&!detail.issues?.length&&!detail.rows?.length&&<EmptyState title="Keine betroffenen Datensätze" description="Für diese Session liegen keine Detailänderungen vor."/>}
    </div></EnterpriseDialog>
  );
}
