import type { AccommodationCoverage } from '../types';
import { matchesCompetitionSelection } from '../services/athleteCompetitionFilters';
import { SelectFilter } from './operations-list/OperationsListChrome';
import {PersonDispositionContext,PersonStatusIcons,PersonWorkSummary,PersonStatusDetails} from './assignment/PersonDispositionStatus';
import {EzQuotaControl} from './assignment/EzQuotaControl';
import {ezQuotaReason} from '../services/ezQuotaPresentation';
import {personTaskCategories,personTaskPeople,summarizeFilteredPeople,queueRoomRequest,type PersonTaskCategory,stableRoomSlots} from '../services/assignmentPresentation';
import { matchesQueuePersonType, type QueuePersonType } from '../services/queuePersonType';
import { QuotaPersonGroups } from './assignment/QuotaPersonGroups';
import { ExternalStayDialog, type ExternalStayTarget } from './assignment/ExternalStayDialog';
import { periodLabel } from '../services/dispositionItems';
import { assignmentCapacityPeak, bookingFreeCapacity } from '../services/assignmentRoomUsage';
import {hotelFitLabel,queueDemandSummary,matchesHotelFit,compareHotelFit,type HotelFit} from '../services/assignmentSuitability';
import { DispositionDragContext } from './assignment/DispositionDragContext';
import { DispositionQueueCard } from './assignment/DispositionQueueCard';
import { SplitAssignmentDialog } from './assignment/SplitAssignmentDialog';
import { dispositionItems, itemContainsPeople, periodLabel as intervalLabel, type DispositionItem } from '../services/dispositionItems';
import { PersonAccommodationPanel } from './assignment/PersonAccommodationPanel';
import { unitCoverageComplete } from '../services/segmentWorkflow';
import { AssignmentComment } from './assignment/AssignmentComment';
import { contingentComments, contingentPeriodLabel, visibleAssignmentComment } from '../services/assignmentComments';
import type { SingleRoomQuotaExemptReason, SingleRoomStatus } from '../types';
import { Profiler, type ReactNode, useContext, useEffect, useId, useMemo, useRef, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router';
import { Dialog, DialogContent } from '@mui/material';
import {
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  Bell,
  Bed,
  Building2,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  Eye,
  Flag,
  RefreshCw,
  Search,
  Trash2,
  Users,
  X,
} from 'lucide-react';

import { ImportConflictNotice } from './ImportConflictNotice';
import { AssignmentStatusChip, PendingChanges, type AssignmentChangeSubject } from './assignment/AssignmentInfo';
import { OccupantCard } from './assignment/OccupantCard';
import { SingleRoomAssignmentBadges } from './SingleRoomStatusBadge';
import { FisRulesPanel } from './FisRulesPanel';
import { ImportDecisionDialog } from './ImportDecisionDialog';
import { ActivitySummaryCard } from './activity';
import { compareOperationalHotels, matchesOperationalHotelFilter, OperationalHotelFilters, type OperationalHotelFilter, type OperationalHotelState } from './OperationalHotelFilters';
import { DialogFooter, DialogHeader, OpsButton, WorkspaceFrame } from '../design-system';
import type { OperationsLocationState } from '../operationsContext';
import { usePermissions } from '../auth/AuthProvider';
import { api } from '../services/api';
import { assignmentPerformanceEnabled, markAssignmentDrop, recordAssignmentRender } from '../services/assignmentPerformance';
import { dispositionCompetitionSearchText, competitionDisplayName, disciplineDisplayName, listDisciplines, listGender, listGenderOptions, listSportAreas, type CompetitionMembership } from '../services/competitionPresentation';
import type { OfficialQuotaUsage, OfficialQuotaOverview, UnallocatedSingleRoom } from '../services/fisRules';
import { exceedsOfficialsLimit, evaluateAllQuotaGroups, evaluateCurrentQuotaUsage, evaluateQuotaUsageRow, matchesQuotaAllowanceContext, quotaAssignmentsFromPlanning, quotaRequiresAction, quotaUsageKey, quotaStatusLabel, uniqueQuotaContext, type PersonQuotaEvaluation } from '../services/quotaEvaluation';
import type {
  AssignmentGridBooking,
  AssignmentGridHotel,
  AssignmentPlanningView,
  AssignmentSlot,
  AssignmentValidationResult,
  Athlete,
  RoomBookingUnit,
} from '../types';

type AppView = 'dispatch' | 'quotas' | 'fis-rules';
type QueueStatus = 'pending' | 'assigned' | 'all';
const emptyHotelFits: Record<string, HotelFit> = {};
const emptyQueueTargets: Record<string, AssignmentValidationResult[]> = {};
type FilterMode = 'synchronized' | 'queue';
type RoomCategoryFilter = '' | 'ez' | 'dz';
type AssignmentFilterCriteria = {
  search: string;
  nation: string[];
  competition: string[];
  gender: string[];
  sportArea: string[];
  hotel: string[];
  roomCategory: RoomCategoryFilter;
  importReview: boolean;
};
type SelectedState =
  | { type: 'unit'; id: string }
  | { type: 'booking'; id: string }
  | null;

type DragState = {
  unitId: string;
  athleteIds: string[];
  label: string;
};

type PendingAssignmentAction = {
  kind: 'assign' | 'unassign' | 'single';
  unitId?: string;
  athleteIds?: string[];
  hotelId?: string;
  bookingId?: string;
};

const REGION_COLORS: Record<string, string> = {
  Bludenz: 'var(--ops-primary)',
  Montafon: 'var(--ops-success)',
  Feldkirch: 'var(--ops-secondary)',
};

function AssignmentPerformanceBoundary({ id, children }: { id: string; children: ReactNode }) {
  return assignmentPerformanceEnabled
    ? <Profiler id={id} onRender={recordAssignmentRender}>{children}</Profiler>
    : children;
}

export function Assignments() {
  const [apartmentOverride, setApartmentOverride] = useState<{
    unitId: string; athleteIds: string[]; slot: AssignmentSlot; warning: string; reason: string; rules: string[];
  } | null>(null);
  const [singleUseRelease, setSingleUseRelease] = useState<{joining: boolean; confirm: () => void} | null>(null);
  const permissions = usePermissions();
  const location = useLocation();
  const navigate = useNavigate();
  const routeState = location.state as ({ athleteId?: string; assignmentId?: string; view?: AppView; quotaKey?: string } & OperationsLocationState) | null;
  const routeQuery = new URLSearchParams(location.search);
  const requestedAthleteId = routeQuery.get('athleteId') || routeState?.athleteId || routeState?.operationsContext?.personId; const requestedAssignmentId=routeQuery.get('assignmentId')||routeState?.assignmentId||routeState?.operationsContext?.assignmentId;
  const requestedRoomTypeId = routeQuery.get('roomTypeId');
  const [planning, setPlanning] = useState<AssignmentPlanningView | null>(null);
  const [validationByUnit, setValidationByUnit] = useState<Record<string, AssignmentValidationResult[]>>({});
  const validationCacheRef = useRef<Record<string, AssignmentValidationResult[]>>({});
  const validationRequestsRef = useRef(new Map<string, Promise<AssignmentValidationResult[]>>());
  const validationGenerationRef = useRef(0);
  const planningQueue = useRef(Promise.resolve());
  const [bookingSync, setBookingSync] = useState<'pending' | 'stale' | null>(null);
  const bookingSyncPending = useRef(0);
  const bookingSyncFailed = useRef(false);
  const [quotaOverview, setQuotaOverview] = useState<OfficialQuotaOverview>({rows:[],unallocatedSingleRooms:[]});
  const {rows:quotaUsage,unallocatedSingleRooms}=quotaOverview;
  const [personStatusError,setPersonStatusError]=useState<string|null>(null);
  const quotaRequest=useRef(0);
  const [personCategory,setPersonCategory]=useState<PersonTaskCategory|null>(null);
  const [statusPersonId,setStatusPersonId]=useState<string|null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [pendingAction, setPendingAction] = useState<PendingAssignmentAction | null>(null);
  const [quotaRefreshing, setQuotaRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [decisionId, setDecisionId] = useState<string | null>(null);

  const [view, setView] = useState<AppView>(routeState?.view || (routeState?.operationsContext?.quotaKey ? 'quotas' : 'dispatch'));
  const [externalItem,setExternalItem]=useState<ExternalStayTarget|null>(null);
  const [splitBookingId,setSplitBookingId]=useState<string|null>(null);
  const [notice,setNotice]=useState('');
  const [reveal,setReveal]=useState<{ids:string[];interval?:import('../types').AccommodationInterval}|null>(null);
  const [highlightedItems,setHighlightedItems]=useState<string[]>([]);
  const [selected, setSelected] = useState<SelectedState>(null);
  const [activeHotelId, setActiveHotelId] = useState<string | null>(routeQuery.get('hotelId'));
  const [showAlert, setShowAlert] = useState(true);
  const [selectedQuotaKey, setSelectedQuotaKey] = useState<string | null>(routeState?.quotaKey || routeState?.operationsContext?.quotaKey || null);

  const [queueSearch, setQueueSearch] = useState('');
  const [filterMode, setFilterMode] = useState<FilterMode>('queue');
  const [hotelSearch, setHotelSearch] = useState('');
  const [filterNation, setFilterNation] = useState('');
  const [filterDiscipline, setFilterDiscipline] = useState('');
  const [filterCompetition, setFilterCompetition] = useState<string[]>([]);
  const [dispatchNations, setDispatchNations] = useState<string[]>([]);
  const [dispatchGenders, setDispatchGenders] = useState<string[]>([]);
  const [dispatchSports, setDispatchSports] = useState<string[]>([]);
  const [dispatchHotels, setDispatchHotels] = useState<string[]>([]);
  const [filterGender, setFilterGender] = useState('');
  const quotaNation = view === 'quotas' ? filterNation : dispatchNations.length === 1 ? dispatchNations[0] : '';
  const quotaGender = view === 'quotas' ? filterGender : '';
  const quotaDiscipline = view === 'quotas' ? filterDiscipline : '';
  const [filterPersonType, setFilterPersonType] = useState<QueuePersonType>('');
  const requestedWorkflow = routeQuery.get('workflow') || (routeQuery.get('status') === 'open' ? 'open' : '');
  const [filterStatus, setFilterStatus] = useState<QueueStatus>(requestedWorkflow === 'review' ? 'all' : 'pending');
  const [filterRoomCategory, setFilterRoomCategory] = useState<RoomCategoryFilter>('');
  const [filterImportReview, setFilterImportReview] = useState(requestedWorkflow === 'review');
  const [regionFilter, setRegionFilter] = useState('');
  const [hotelFitFilter,setHotelFitFilter]=useState('all');

  const [hotelOperationalFilter, setHotelOperationalFilter] = useState<OperationalHotelFilter>('all');

  const [dragging, setDragging] = useState<DragState | null>(null);
  const [dragOverHotelId, setDragOverHotelId] = useState<string | null>(null);
  const [dragOverRoomTypeKey, setDragOverRoomTypeKey] = useState<string | null>(null);
  const [dragOverBookingId, setDragOverBookingId] = useState<string | null>(null);

  const invalidateValidations = () => {
    validationGenerationRef.current += 1;
    validationCacheRef.current = {};
    validationRequestsRef.current.clear();
    setValidationByUnit({});
  };

  const replacePlanning = (planningData: AssignmentPlanningView) => {
    invalidateValidations();
    setPlanning(planningData);
  };

  const ensureAssignmentValidations = (unitId: string, athleteIds?: string[], override?:import('../types').AccommodationInterval) => {
    const validationKey = getValidationKey(unitId, athleteIds);
    const item=unitById.get(unitId);
    const interval=override ?? (item ? {checkInDate:item.checkInDate ?? null,checkOutDate:item.checkOutDate ?? null} : undefined);
    const ids=athleteIds?.length ? athleteIds : item?.occupants.map(p=>p.athleteId);
    const cacheKey=`${validationKey}:${interval?.checkInDate ?? ''}:${interval?.checkOutDate ?? ''}`;
    if (Object.prototype.hasOwnProperty.call(validationCacheRef.current, cacheKey)) {
      return Promise.resolve(validationCacheRef.current[cacheKey]);
    }
    const pendingRequest = validationRequestsRef.current.get(cacheKey);
    if (pendingRequest) return pendingRequest;

    const generation = validationGenerationRef.current;
    if(!interval?.checkInDate || !interval.checkOutDate || !ids?.length) return Promise.reject(new Error('Offenen Zeitraum prüfen.'));
    const request = api.getAssignmentAvailability([{key:validationKey,athleteIds:ids,checkInDate:interval.checkInDate,checkOutDate:interval.checkOutDate}]).then((projection) => {
      const result={validations:projection.targets[validationKey] ?? []};
      if (generation === validationGenerationRef.current) {
        validationCacheRef.current[cacheKey] = result.validations;
        setValidationByUnit((current) => ({
          ...current,
          [validationKey]: result.validations,
        }));
      }
      return result.validations;
    }).finally(() => {
      if (validationRequestsRef.current.get(cacheKey) === request) {
        validationRequestsRef.current.delete(cacheKey);
      }
    });
    validationRequestsRef.current.set(cacheKey, request);
    return request;
  };

  useEffect(() => {
    void loadInitialData();
  }, []);

  const planningLoaded = planning !== null;
  useEffect(() => {
    if (!planningLoaded) return;
    // Give the first useful planning render a paint before starting the background read.
    let second = 0;
    const first = requestAnimationFrame(() => { second = requestAnimationFrame(() => void loadQuotaUsage()); });
    return () => { cancelAnimationFrame(first); cancelAnimationFrame(second); };
  }, [planningLoaded, quotaNation, quotaDiscipline, quotaGender, filterPersonType]);
  useEffect(()=>()=>{quotaRequest.current+=1;},[]);

  useEffect(() => {
    if (!requestedRoomTypeId || !planning || !activeHotelId) return;
    const frame = window.requestAnimationFrame(() => Array.from(document.querySelectorAll<HTMLElement>('[data-room-type-group]')).find(row => row.dataset.roomTypeGroup === requestedRoomTypeId)?.scrollIntoView({ behavior: 'smooth', block: 'center' }));
    return () => window.cancelAnimationFrame(frame);
  }, [activeHotelId, planning, requestedRoomTypeId]);

  const loadInitialData = async () => {
    try {
      setLoading(true);
      const planningData = await api.getAssignmentPlanningView();
      replacePlanning(planningData);
      if (requestedAssignmentId) {
        const booking = planningData.hotels.flatMap(hotel => hotel.slots.flatMap(slot => slot.bookings)).find(candidate => candidate.bookingId === requestedAssignmentId);
        const unit = [...planningData.units.unassigned, ...planningData.units.assigned].find(candidate => candidate.unitId === requestedAssignmentId);
        if (booking) { setSelected({type:'booking',id:booking.bookingId}); setActiveHotelId(booking.hotelId); } else if(unit) setSelected({type:'unit',id:unit.unitId});
      } else if (requestedAthleteId) {
        const booking = planningData.hotels
          .flatMap((hotel) => hotel.slots.flatMap((slot) => slot.bookings))
          .find((candidate) => candidate.occupants.some((occupant) => occupant.athleteId === requestedAthleteId));
        const unit = [...planningData.units.unassigned, ...planningData.units.assigned]
          .find((candidate) => candidate.occupants.some((occupant) => occupant.athleteId === requestedAthleteId));

        if (booking) {
          setSelected({ type: 'booking', id: booking.bookingId });
          setActiveHotelId(booking.hotelId);
        } else if (unit) {
          setSelected({ type: 'unit', id: unit.unitId });
        }
      }
      setError(null);
    } catch (err) {
      console.error(err);
      setError('Fehler beim Laden der Dispositionsansicht');
    } finally {
      setLoading(false);
    }
  };

  const refreshPlanningData = async ({ silent = true }: { silent?: boolean } = {}) => {
    try {
      if (!silent) {
        setLoading(true);
      }
      await enqueuePlanning(async () => {
        replacePlanning(await api.getAssignmentPlanningView());
        bookingSyncFailed.current = false;
        if (!bookingSyncPending.current) setBookingSync(null);
      });
      setError(null);
    } catch (err) {
      console.error(err);
      setError('Fehler beim Aktualisieren der Dispositionsansicht');
    } finally {
      if (!silent) {
        setLoading(false);
      }
    }
  };

  // Reads are applied in order. A late full refresh cannot overwrite a newer booking read.
  const enqueuePlanning = (read: () => Promise<void>) => {
    const next = planningQueue.current.then(read);
    planningQueue.current = next.catch(() => {});
    return next;
  };

  const announceOperationalChange = () => {
    window.dispatchEvent(new CustomEvent('operations:state-changed', { detail: { source: 'disposition' } }));
    void latestQuotaRead.current();
  };

  const refreshConfirmedBooking = async (athleteIds: string[], hotelIds: string[]) => {
    invalidateValidations();
    quotaRequest.current += 1;
    setQuotaRefreshing(true);
    bookingSyncPending.current += 1;
    setBookingSync('pending');
    try {
      await enqueuePlanning(async () => {
        const scope = new Set(athleteIds);
        for (const unit of [...(planning?.units.assigned ?? []), ...(planning?.units.unassigned ?? [])]) {
          if (unit.occupants.some(person => scope.has(person.athleteId))) {
            for (const person of unit.occupants) scope.add(person.athleteId);
          }
        }
        const snapshot = await api.getAssignmentBookingState([...scope], [...new Set(hotelIds)]);
        for (const unit of [...snapshot.units.unassigned, ...snapshot.units.assigned]) {
          for (const person of unit.occupants) scope.add(person.athleteId);
        }
        setPlanning(current => {
          if (!current) return current;
          const hotels = new Map(snapshot.hotels.map(hotel => [hotel.hotelId, hotel]));
          const previous = new Map([...current.units.assigned, ...current.units.unassigned]
            .flatMap(unit => unit.occupants.map(person => [person.athleteId, person] as const)));
          const mergeUnits = (units: RoomBookingUnit[], changed: RoomBookingUnit[]) => [
            ...units.filter(unit => !unit.occupants.some(person => scope.has(person.athleteId))),
            ...changed.map(unit => ({...unit, occupants: unit.occupants.map(person => ({
              ...person, provisionalAccommodation: previous.get(person.athleteId)?.provisionalAccommodation,
              provisionalWorldChampion: previous.get(person.athleteId)?.provisionalWorldChampion,
            }))})),
          ];
          return {...current, hotels: current.hotels.map(hotel => hotels.get(hotel.hotelId) ?? hotel),
            units: {assigned: mergeUnits(current.units.assigned, snapshot.units.assigned),
              unassigned: mergeUnits(current.units.unassigned, snapshot.units.unassigned)}};
        });
        invalidateValidations();
      });
    } catch (error) {
      console.error(error);
      bookingSyncFailed.current = true;
    } finally {
      bookingSyncPending.current -= 1;
      if (!bookingSyncPending.current) {
        setBookingSync(bookingSyncFailed.current ? 'stale' : null);
        announceOperationalChange();
      }
    }
  };

  const refreshBooking = (booking: import('../types').RoomBooking) =>
    refreshConfirmedBooking(booking.occupants.map(occupant => occupant.athlete.id), [booking.hotel.id]);

  const loadQuotaUsage = async () => {
    const requestId=++quotaRequest.current;
    try {
      setQuotaRefreshing(true);
      const overview = await api.getOfficialQuotaOverview({
        includePeople:true,
        personType:filterPersonType==='athletes'?'ATHLETE':filterPersonType==='officials'?'OFFICIAL':undefined,
        nationCode: quotaNation || undefined,
        discipline: quotaDiscipline || undefined,
        gender: quotaGender || undefined,
      });
      if(requestId!==quotaRequest.current)return;
      if(!overview.personSummary || !overview.personStatuses || !overview.personFilters
        || overview.personSummary.peopleTotal!==new Set(overview.personStatuses.map(p=>p.personId)).size
        || personTaskCategories.some(category=>personTaskPeople(overview.personStatuses!,category.key).length!==overview.personSummary![category.key]))
        throw new Error('Die Personenbewertung ist unvollständig oder widersprüchlich.');
      setQuotaOverview(overview);setPersonStatusError(null);
    } catch (err) {
      if(requestId===quotaRequest.current)setPersonStatusError('Personenstatus konnte nicht neu bewertet werden.');
      console.error(err);
    } finally {
      if(requestId===quotaRequest.current)setQuotaRefreshing(false);
    }
  };

  const latestQuotaRead = useRef(loadQuotaUsage);
  useEffect(() => { latestQuotaRead.current = loadQuotaUsage; });

  // Keep collection identities stable while unrelated UI state (saving, dialogs,
  // drag targets) changes. The profiler showed these short-lived arrays invalidated
  // every downstream memo on each parent render even though planning was unchanged.
  // Coverage changes only the Assignments work queues, not backend/global counts.
  const allUnitsCombined = useMemo(() => [...(planning?.units.unassigned ?? []), ...(planning?.units.assigned ?? [])]
    .map(unit=>({...unit,isFullyAssigned:unitCoverageComplete(unit)})), [planning]);
  const allUnits = useMemo(()=>allUnitsCombined.filter(unit=>!unit.isFullyAssigned),[allUnitsCombined]);
  const assignedUnits = useMemo(()=>allUnitsCombined.filter(unit=>unit.isFullyAssigned),[allUnitsCombined]);
  const allHotels = useMemo(() => planning?.hotels ?? [], [planning]);
  const quotaProjection = useMemo(() => {
    if (!quotaUsage.length) return {rows: quotaUsage, people: new Map<string, PersonQuotaEvaluation>()};
    const assignments = quotaAssignmentsFromPlanning(allHotels);
    const groups = evaluateAllQuotaGroups(quotaUsage, assignments);
    return {rows: evaluateCurrentQuotaUsage(quotaUsage, assignments, groups),
      people: new Map(groups.flatMap(group => group.people.map(person => [person.personId, person] as const)))};
  }, [allHotels, quotaUsage]);
  const {rows: currentQuotaUsage, people: singleRoomEvaluations} = quotaProjection;
  const openItems=useMemo(()=>dispositionItems(allUnitsCombined,allHotels,true),[allUnitsCombined,allHotels]);
  const unitById = useMemo(() => {
    const map = new Map<string, RoomBookingUnit>();
    for (const unit of [...allUnitsCombined,...openItems]) map.set(unit.unitId, unit);
    return map;
  }, [allUnitsCombined,openItems]);

  const slotById = useMemo(() => {
    const map = new Map<string, AssignmentSlot>();
    for (const hotel of allHotels) {
      for (const slot of hotel.slots) map.set(slot.slotId, slot);
    }
    return map;
  }, [allHotels]);

  const bookingContextById = useMemo(() => {
    const map = new Map<string, { booking: AssignmentGridBooking; slot: AssignmentSlot; hotel: AssignmentGridHotel }>();
    for (const hotel of allHotels) {
      for (const slot of hotel.slots) {
        for (const booking of slot.bookings) {
          map.set(booking.bookingId, { booking, slot, hotel });
        }
      }
    }
    return map;
  }, [allHotels]);

  const splitBookings = useMemo(() => {
    const conflicting = new Set(allUnitsCombined.flatMap(unit => unit.occupants)
      .flatMap(person => person.accommodationCoverage?.coverageStatus === 'CONFLICT'
        ? person.accommodationCoverage.segments.map(segment => segment.bookingId) : []));
    const byPerson = new Map<string, Array<{bookingId: string; label: string}>>();
    for (const {booking, hotel} of bookingContextById.values()) {
      if (!booking.checkInDate || !booking.checkOutDate || conflicting.has(booking.bookingId)
          || Date.parse(booking.checkOutDate) - Date.parse(booking.checkInDate) <= 86400000) continue;
      const option = {bookingId: booking.bookingId,
        label: `${periodLabel({checkInDate: booking.checkInDate, checkOutDate: booking.checkOutDate})} · ${hotel.hotelName} · ${booking.occupants.map(p => p.name).join(' + ')}`};
      for (const {athleteId} of booking.occupants) {
        const entries = byPerson.get(athleteId) ?? [];
        entries.push(option);
        byPerson.set(athleteId, entries);
      }
    }
    return byPerson;
  }, [allUnitsCombined, bookingContextById]);

  const nationOptions = useMemo(
    () => Array.from(new Set([...allUnitsCombined.map((unit) => unit.nationCode),...(planning?.athletePlanning?.groups??[]).map(group=>group.nationCode)].filter(Boolean))).sort(),
    [allUnitsCombined,planning?.athletePlanning]
  );

  const disciplineOptions = useMemo(() => {
    const values = new Set<string>();
    for (const unit of allUnitsCombined) {
      for (const occupant of unit.occupants) {
        const disciplines = occupant.quotaDisciplines || [];
        disciplines.forEach((discipline) => values.add(discipline));
      }
    }
    planning?.athletePlanning?.groups.forEach(group=>{if(group.discipline)values.add(group.discipline);});
    return Array.from(values).sort((a, b) => disciplineDisplayName(a).localeCompare(disciplineDisplayName(b)));
  }, [allUnitsCombined,planning?.athletePlanning]);

  const genderOptions = useMemo(() => {
    const values = new Set<string>();
    for (const unit of allUnitsCombined) {
      for (const occupant of unit.occupants) {
        const gender = normalizeGender(occupant.gender);
        if (gender) values.add(gender);
      }
    }
    planning?.athletePlanning?.groups.forEach(group=>{if(group.personalGender)values.add(group.personalGender);});
    return Array.from(values).sort();
  }, [allUnitsCombined,planning?.athletePlanning]);

  const importReviewCount = useMemo(
    () => allUnitsCombined.filter((unit) => unit.occupants.some((occupant) => occupant.hasPendingReview)).length,
    [allUnitsCombined]
  );

  useEffect(() => {
    if (importReviewCount === 0 && filterImportReview) setFilterImportReview(false);
  }, [filterImportReview, importReviewCount]);

  // Operational criteria share one predicate. Person type is a separate UI
  // projection and is never passed to quota requests or quota calculations.
  const assignmentFilters = useMemo<AssignmentFilterCriteria>(() => ({
    search: queueSearch,
    nation: dispatchNations,
    competition: filterCompetition,
    gender: dispatchGenders,
    sportArea: dispatchSports,
    hotel: dispatchHotels,
    roomCategory: filterRoomCategory,
    importReview: filterImportReview,
  }), [dispatchNations, dispatchGenders, dispatchSports, dispatchHotels, filterCompetition, filterImportReview, filterRoomCategory, queueSearch]);

  const filteredOpenItems = useMemo(() => openItems.flatMap(unit => {
    if (assignmentFilters.roomCategory && getUnitRoomCategory(unit) !== assignmentFilters.roomCategory) return [];
    const occupants = unit.occupants.filter(person => matchesQueuePersonType(person, filterPersonType)
      && (!assignmentFilters.importReview || person.hasPendingReview)
      && matchesPersonSelection(person, person.gender, assignmentFilters));
    if (!occupants.length) return [];
    if (occupants.length === unit.occupants.length) return [unit];
    return [{...unit, occupants, occupantCount: occupants.length,
      previous: [...new Set(occupants.flatMap(person => person.accommodationCoverage?.segments.map(segment =>
        `${periodLabel(segment)} · ${segment.hotelName ?? '—'}`) ?? []))]}];
  }), [openItems, assignmentFilters, filterPersonType]);
  const queueUnits = useMemo(() => filteredOpenItems.filter(unit =>
    filterStatus === 'all' || (filterStatus === 'assigned') === unit.isFullyAssigned), [filteredOpenItems, filterStatus]);
  const synchronized = filterMode === 'synchronized';
  const hotelScope = synchronized ? undefined : activeHotelId ?? undefined;
  const availabilityItems = synchronized ? filteredOpenItems : queueUnits;
  const availabilityInput = useMemo(() => {
    if (!planning || (!synchronized && !hotelScope)) return null;
    return {
      needs: availabilityItems
        .filter(u => u.canAssign && u.checkInDate && u.checkOutDate)
        .map(u => ({key: u.unitId, athleteIds: u.occupants.map(p => p.athleteId),
          checkInDate: u.checkInDate!, checkOutDate: u.checkOutDate!})),
      populationIds: synchronized ? [...new Set(allUnitsCombined.flatMap(unit => unit.occupants)
        .filter(person => matchesQueuePersonType(person, filterPersonType) && matchesPersonSelection(person, person.gender, assignmentFilters))
        .map(person => person.athleteId))] : [],
      hotelScope,
    };
  }, [planning, synchronized, hotelScope, availabilityItems, allUnitsCombined, filterPersonType, assignmentFilters]);
  const [availability, setAvailability] = useState<{
    input: typeof availabilityInput; generation: number;
    hotels: Record<string, HotelFit>; targets: Record<string, AssignmentValidationResult[]>; failed?: boolean;
  }>();
  const currentAvailability = availability?.input === availabilityInput && availability.generation === validationGenerationRef.current
    ? availability : undefined;
  const hotelFits = currentAvailability?.hotels ?? emptyHotelFits;
  const queueTargets = currentAvailability?.targets ?? emptyQueueTargets;
  useEffect(() => {
    if (!availabilityInput) return;
    let current = true;
    const generation = validationGenerationRef.current;
    const {needs, hotelScope, populationIds} = availabilityInput;
    const timer = window.setTimeout(() => {
      void api.getAssignmentAvailability(needs, populationIds, hotelScope).then(result => {
        if (!current || generation !== validationGenerationRef.current) return;
        setAvailability({input: availabilityInput, generation, ...result});
        if (hotelScope) return;
        const reusableTargets: Record<string, AssignmentValidationResult[]> = {};
        for (const need of needs) {
          const keys = need.athleteIds.map(id => getValidationKey(need.key, [id]));
          if (unitById.get(need.key)?.occupants.length === need.athleteIds.length) keys.push(need.key);
          for (const key of keys) {
            if (!result.targets[key]) continue;
            reusableTargets[key] = result.targets[key];
            validationCacheRef.current[`${key}:${need.checkInDate}:${need.checkOutDate}`] = result.targets[key];
          }
        }
        setValidationByUnit(previous => ({...previous, ...reusableTargets}));
      }).catch(() => {
        if (!current || generation !== validationGenerationRef.current) return;
        setAvailability({input: availabilityInput, generation, hotels: {}, targets: {}, failed: true});
        setError('Hotel-Eignung konnte nicht geprüft werden.');
      });
    }, 180);
    return () => {current = false; window.clearTimeout(timer);};
  }, [availabilityInput, unitById]);
  const synchronizedHotels = useMemo(() => allHotels.filter(h => h.accommodationType !== 'EXTERNAL'), [allHotels]);

  const filteredHotels = useMemo(() => {
    const query = hotelSearch.trim().toLowerCase();
    return synchronizedHotels.filter((hotel) => {
      const fit=hotelFits[hotel.hotelId];
      if(filterMode==='synchronized' && !matchesHotelFit(fit,hotelFitFilter))return false;
      const matchesRegion = !regionFilter || hotel.region === regionFilter;
      const haystack = `${hotel.hotelName} ${hotel.location || ''}`.toLowerCase();
      const matchesSearch = !query || haystack.includes(query);
      return matchesRegion && matchesSearch && matchesOperationalHotelFilter(assignmentHotelOperationalState(hotel), hotelOperationalFilter);
    }).sort((a,b)=>(filterMode==='synchronized' ? compareHotelFit(hotelFits[a.hotelId],hotelFits[b.hotelId]) : 0) || compareOperationalHotels(assignmentHotelOperationalState(a),assignmentHotelOperationalState(b)));
  }, [hotelOperationalFilter, hotelSearch, regionFilter, synchronizedHotels,filterMode,hotelFitFilter,hotelFits]);

  const activeHotel = filteredHotels.find((hotel) => hotel.hotelId === activeHotelId) ?? null;

  const scopeParts = [...dispatchNations, ...filterCompetition, ...dispatchGenders, ...dispatchSports.map(value => listSportAreas.find(option => option.value === value)?.label), ...dispatchHotels, filterPersonType === 'athletes' ? 'Athleten' : filterPersonType && 'Officials',
    queueSearch.trim(), quotaDiscipline];
  const statusScope = scopeParts.some(Boolean) ? `Gefilterte Personen · ${scopeParts.filter(Boolean).join(' · ')}` : 'Eventgesamt · Personen';
  const filters=quotaOverview.personFilters;
  const personStatusReady=Boolean(quotaOverview.personSummary&&quotaOverview.personStatuses&&!quotaRefreshing&&!saving&&!bookingSync&&!personStatusError
    &&filters?.nationCode===(quotaNation||null)&&filters.discipline===(quotaDiscipline||null)&&filters.gender===(quotaGender||null)
    &&filters.sportFamily===null&&filters.personType===(filterPersonType==='athletes'?'ATHLETE':filterPersonType==='officials'?'OFFICIAL':null));
  const personStatusMap=useMemo(()=>new Map((quotaOverview.personStatuses??[]).map(person=>[person.personId,person])),[quotaOverview.personStatuses]);
  const filteredPeople = useMemo(() => [...personStatusMap.values()].filter(person =>
    matchesPersonSelection(person, person.personalGender, assignmentFilters)), [personStatusMap, assignmentFilters]);
  const hasLocalPersonFilter = Boolean(dispatchNations.length || filterCompetition.length || dispatchGenders.length || dispatchSports.length || dispatchHotels.length || queueSearch.trim());
  const summary = useMemo(() => hasLocalPersonFilter ? summarizeFilteredPeople(filteredPeople) : quotaOverview.personSummary,
    [hasLocalPersonFilter, filteredPeople, quotaOverview.personSummary]);
  const queueProgress = {
    done: personStatusReady ? summary!.fullyAssigned : 0,
    total: personStatusReady ? summary!.accommodationPeopleRequired : 0,
    percent: personStatusReady && summary!.accommodationPeopleRequired
      ? Math.round(100 * summary!.fullyAssigned / summary!.accommodationPeopleRequired) : 0,
  };
  const personStatusContext=useMemo(()=>({people:personStatusMap,ready:personStatusReady,onOpen:setStatusPersonId}),[personStatusMap,personStatusReady]);
  const selectedStatusPerson=statusPersonId?personStatusMap.get(statusPersonId):undefined;
  const taskPeople=personCategory&&personStatusReady?personTaskPeople(filteredPeople,personCategory):[];
  const openPersonDetails=(id:string,bookingId?:string)=>{
    setStatusPersonId(null);setPersonCategory(null);
    const segment=personStatusMap.get(id)?.accommodation.segments.find(segment=>!bookingId||segment.bookingId===bookingId);
    const hotel=allHotels.find(h=>h.slots.some(slot=>slot.bookings.some(b=>b.bookingId===segment?.bookingId)));
    const unit=allUnitsCombined.find(u=>u.occupants.some(p=>p.athleteId===id));
    if(hotel&&segment){setActiveHotelId(hotel.hotelId);setSelected({type:'booking',id:segment.bookingId});}
    else if(unit)setSelected({type:'unit',id:unit.unitId});
    else navigate(`/athletes?athleteId=${encodeURIComponent(id)}`);
  };

  const actionableQuotaCases = useMemo(
    () => currentQuotaUsage.filter(quotaRequiresAction).length,
    [currentQuotaUsage]
  );
  const pendingQuotaDecisions = useMemo(
    () => currentQuotaUsage.filter((row) => row.quotaStatus === 'DECISION_REQUIRED' || row.openApprovals > 0),
    [currentQuotaUsage]
  );

  const shareRequests = useMemo(() => {
    return queueUnits
      .filter((unit) => unit.occupants.length >= 2)
      .slice(0, 8)
      .map((unit) => ({
        unit,
        compatible: sameGender(unit) && sameNation(unit),
        mixed: !sameGender(unit) || !sameNation(unit),
      }));
  }, [queueUnits]);

  const shareRequestUnitIds = useMemo(
    () => new Set(shareRequests.map(({ unit }) => unit.unitId)),
    [shareRequests]
  );

  const regularQueueUnits = useMemo(
    () => queueUnits.filter((unit) => !shareRequestUnitIds.has(unit.unitId)),
    [queueUnits, shareRequestUnitIds]
  );

  const selectedUnit = selected?.type === 'unit' ? unitById.get(selected.id) ?? null : null;
  const selectedBookingContext = selected?.type === 'booking' ? bookingContextById.get(selected.id) ?? null : null;
  const selectedAssignedUnit = selectedBookingContext ? findAssignedUnitForBooking(selectedBookingContext.booking.bookingId, assignedUnits) : null;

  const showDisposition=(ids:string[],interval?:import('../types').AccommodationInterval)=>{
    setSelected(null);setView('dispatch');setQueueSearch('');setFilterNation('');setFilterDiscipline('');setFilterCompetition([]);setDispatchNations([]);setDispatchGenders([]);setDispatchSports([]);setDispatchHotels([]);setFilterGender('');setFilterPersonType('');
    setFilterStatus('pending');setFilterRoomCategory('');setFilterImportReview(false);setReveal({ids,interval});
  };
  useEffect(()=>{
    if(!reveal)return;
    const matches=openItems.filter(item=>itemContainsPeople(item,reveal.ids,reveal.interval));
    setHighlightedItems(matches.map(item=>item.unitId));
  },[openItems,reveal]);
  const splitComplete=async(result:import('../types').AccommodationSplitResult)=>{
    await refreshConfirmedBooking(result.people.map(person => person.personId), [result.booking.hotel.id]);
    const chosen=result.people.filter(p=>p.selected);
    const interval=chosen[0]?.accommodationCoverage.openIntervals.find(p=>p.checkInDate!<=result.splitDate && result.splitDate<p.checkOutDate!);
    setNotice(`Zuweisung geteilt. ${chosen.map(p=>p.name).join(' + ')} · ${interval ? intervalLabel(interval) : ''} · Offen`);
    showDisposition(chosen.map(p=>p.personId),interval);
  };

  const handleAssignToHotel = async (unitId: string, hotelId: string, athleteIds?: string[]) => {
    if (!permissions.canManageAssignments) {
      setError('Nur für Benutzer mit Bearbeitungsrechten verfügbar.');
      return;
    }
    let validations: AssignmentValidationResult[];
    const targetGeneration=validationGenerationRef.current;
    try {
      validations = await ensureAssignmentValidations(unitId, athleteIds,undefined);
    } catch (err) {
      setError(extractErrorMessage(err, 'Zimmerprüfung konnte nicht geladen werden.'));
      return;
    }
    if(targetGeneration!==validationGenerationRef.current) return;
    const validSlot = findFirstValidSlot(validations, allHotels, hotelId);
    const bookings = allHotels.find(hotel => hotel.hotelId === hotelId)?.slots.flatMap(slot => slot.bookings) ?? [];
    const joins = bookings.filter(booking => validations.some(v => v.slotId === `booking:${booking.bookingId}` && v.status === 'valid'));
    const unit=unitById.get(unitId);
    const selectedPeople = unit?.occupants.filter(person => !athleteIds?.length || athleteIds.includes(person.athleteId));
    const segmented = selectedPeople?.some(person => person.operativeStaySegments?.length);
    const sharedRequest = selectedPeople?.every(person => queueRoomRequest(person, unit) === 'DZ');
    // Fill a unique shared-room target instead of creating another booking.
    // Otherwise keep the existing free-room / join fallback; explicit drops remain unrestricted by wishes.
    const join = segmented ? undefined : !validSlot
      ? (joins[0] ?? bookings.find(booking => validations.some(v => v.slotId === `booking:${booking.bookingId}` && v.status === 'warning')))
      : sharedRequest && joins.length === 1 ? joins[0] : undefined;
    if(join){await handleAssignToExistingBooking(unitId,join,athleteIds);return;}
    if (!validSlot) {
      setError(validations.find(v=>v.slotId.startsWith(`${hotelId}:`))?.messages[0] ?? 'Für dieses Hotel gibt es kein gültiges Zimmer für die ausgewählte Einheit.');
      return;
    }
    await assignUnitToSlot(unitId, validSlot, athleteIds);
  };

  const assignUnitToSlot = async (unitId: string, slot: AssignmentSlot, athleteIds?: string[], reason?: string, rules?: string[]) => {
    if (!permissions.canManageAssignments) {
      setError('Nur für Benutzer mit Bearbeitungsrechten verfügbar.');
      return;
    }
    const unit = unitById.get(unitId);
    if (!unit) return;
    const normalizedAthleteIds = athleteIds?.length ? athleteIds : unit.occupants.map(person=>person.athleteId);
    const target=unitById.get(unitId) as DispositionItem|undefined;
    if(!target?.canAssign || !target.checkInDate || !target.checkOutDate) {setError('Offenen Zeitraum prüfen.');return;}
    try {
      setPendingAction({ kind: 'assign', unitId, athleteIds: normalizedAthleteIds, hotelId: slot.hotelId });
      setSaving(true);
      setError(null);
      const result = await api.addAccommodationSegments({
        hotelId:slot.hotelId,roomTypeId:slot.roomTypeId,inventoryId:slot.inventoryId ?? undefined,roomNumber:slot.roomNumber || undefined,
        bedroomIndex:slot.bedroomIndex ?? undefined, confirmApartmentException:reason ? true : undefined,
        apartmentExceptionReason:reason, acceptedApartmentRules:rules,
        checkInDate:target.checkInDate!,checkOutDate:target.checkOutDate!,athleteIds:normalizedAthleteIds,
      });
      setDragging(null);
      setDragOverHotelId(null);
      setDragOverRoomTypeKey(null);
      setDragOverBookingId(null);
      await refreshConfirmedBooking(normalizedAthleteIds, [result.booking.hotel.id]);
    } catch (err) {
      setError(extractErrorMessage(err, 'Zuweisung fehlgeschlagen'));
    } finally {
      setPendingAction(null);
      setSaving(false);
    }
  };

  const handleUnassignBooking = async (bookingId: string) => {
    if (!permissions.canManageAssignments) {
      setError('Nur für Benutzer mit Bearbeitungsrechten verfügbar.');
      return;
    }
    try {
      setPendingAction({ kind: 'unassign', bookingId });
      setSaving(true);
      setError(null);
      const result = await api.unassignRoomBookingUnit(bookingId);
      setSelected(null);
      await refreshConfirmedBooking(result.athleteIds, [result.hotelId]);
    } catch (err) {
      setError(extractErrorMessage(err, 'Ausbuchen fehlgeschlagen'));
    } finally {
      setPendingAction(null);
      setSaving(false);
    }
  };

  const handleUnassignOccupant = async (bookingId: string, athleteId: string) => {
    if (!permissions.canManageAssignments) {
      setError('Nur für Benutzer mit Bearbeitungsrechten verfügbar.');
      return;
    }
    try {
      setPendingAction({ kind: 'unassign', bookingId, athleteIds: [athleteId] });
      setSaving(true);
      setError(null);
      const result = await api.unassignRoomBookingOccupant(bookingId, athleteId);
      await refreshConfirmedBooking(result.athleteIds, [result.hotelId]);
    } catch (err) {
      setError(extractErrorMessage(err, 'Teil-Ausbuchung fehlgeschlagen'));
    } finally {
      setPendingAction(null);
      setSaving(false);
    }
  };

  const handleMarkBookingAsSingle = async (bookingId: string, countsAsSingle: boolean, confirmed = false) => {
    if (!permissions.canManageAssignments) {
      setError('Nur für Benutzer mit Bearbeitungsrechten verfügbar.');
      return;
    }
    if (!countsAsSingle && !confirmed && bookingContextById.get(bookingId)?.booking.capacity === 2) {
      setSingleUseRelease({joining: false, confirm: () => void handleMarkBookingAsSingle(bookingId, false, true)});
      return;
    }
    try {
      setPendingAction({ kind: 'single', bookingId });
      setSaving(true);
      setError(null);
      const result = await api.updateAssignedUnit(bookingId, { countsAsSingle });
      await refreshConfirmedBooking(result.occupants.map(occ => occ.athlete.id), [result.hotel.id]);
    } catch (err) {
      setError(extractErrorMessage(err, 'Quotenbewertung konnte nicht geändert werden'));
    } finally {
      setPendingAction(null);
      setSaving(false);
    }
  };

  const handleAssignToExistingBooking = async (
    unitId: string,
    booking: AssignmentGridBooking,
    athleteIds?: string[],
    confirmed = false,
  ) => {
    if (!permissions.canManageAssignments) {
      setError('Nur für Benutzer mit Bearbeitungsrechten verfügbar.');
      return;
    }
    const unit = unitById.get(unitId);
    if (!unit) return;
    const incomingAthleteIds = athleteIds?.length ? athleteIds : unit.occupants.map((occupant) => occupant.athleteId);
    const target=unitById.get(unitId) as DispositionItem|undefined;
    if(!target?.canAssign || !target.checkInDate || !target.checkOutDate) {
      setError('Offenen Zeitraum prüfen.');return;
    }

    if (booking.countsAsSingle && !confirmed) {
      if (booking.capacity !== 2 || booking.occupants.length !== 1 || incomingAthleteIds.length !== 1) return;
      setSingleUseRelease({joining: true, confirm: () =>
        void handleAssignToExistingBooking(unitId, booking, incomingAthleteIds, true)});
      return;
    }

    try {
      setPendingAction({ kind: 'assign', unitId, athleteIds: incomingAthleteIds, hotelId: booking.hotelId, bookingId: booking.bookingId });
      setSaving(true);
      setError(null);
      const result = await api.addAccommodationSegments({athleteIds:incomingAthleteIds,
        hotelId:booking.hotelId,roomTypeId:booking.roomTypeId,roomNumber:booking.roomNumber ?? undefined,
        checkInDate:target.checkInDate,checkOutDate:target.checkOutDate,joinBookingId:booking.bookingId,
        ...(confirmed ? {confirmReleaseSingleUse: true} : {}),
      });
      setDragging(null);
      setDragOverHotelId(null);
      setDragOverRoomTypeKey(null);
      setDragOverBookingId(null);
      await refreshConfirmedBooking([...incomingAthleteIds, ...result.booking.occupants.map(occ => occ.athlete.id)], [result.booking.hotel.id]);
    } catch (err) {
      setError(extractErrorMessage(err, 'Person konnte nicht zum Zimmer hinzugefügt werden'));
    } finally {
      setPendingAction(null);
      setSaving(false);
    }
  };

  const handleRefresh = async () => {
    await Promise.all([
      refreshPlanningData({ silent: false }),
      loadQuotaUsage(),
    ]);
  };

  const handleAcknowledgeImportChanges = async (unit: { occupants: AssignmentChangeSubject[] }) => {
    try {
      setSaving(true);
      await Promise.all(unit.occupants.filter((occ) => occ.hasPendingReview).map((occ) => api.acknowledgeAthleteRoomlistChange(occ.athleteId)));
      const ids = unit.occupants.map(person => person.athleteId);
      await refreshConfirmedBooking(ids, allUnitsCombined.flatMap(item => item.occupants)
        .filter(person => ids.includes(person.athleteId))
        .flatMap(person => person.accommodationCoverage?.segments.map(segment => segment.hotelId) ?? []));
    } catch (err) {
      setError(extractErrorMessage(err, 'Prüfung konnte nicht gespeichert werden'));
    } finally {
      setSaving(false);
    }
  };

  const focusedNeed=dragging ?? (selected?.type==='unit' && (unitById.get(selected.id) as DispositionItem|undefined)?.canAssign ? {unitId:selected.id,athleteIds:unitById.get(selected.id)!.occupants.map(p=>p.athleteId),label:''} : null);
  useEffect(()=>{if(focusedNeed)void ensureAssignmentValidations(focusedNeed.unitId,focusedNeed.athleteIds).catch(()=>{});},[selected,dragging,planning]);

  if (loading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <RefreshCw className="h-8 w-8 animate-spin text-blue-600" />
      </div>
    );
  }

  return (
    <>
    <PersonDispositionContext.Provider value={personStatusContext}><DispositionDragContext.Provider value={{
      onBedroomAssigned:refreshBooking,
      onAssignSlot:slot=>{
        if(!permissions.canManageAssignments || !focusedNeed)return;
        const validations=validationByUnit[getValidationKey(focusedNeed.unitId,focusedNeed.athleteIds)];
        const validation = validations?.find(v => v.slotId === slot.slotId);
        if (!validation || validation.status === 'blocked') return;
        if (slot.bedroomIndex && validation.status === 'warning') {
          setApartmentOverride({ ...focusedNeed, slot, warning: validation.messages.join(' '), rules: validation.apartmentRules ?? [], reason: '' });
          return;
        }
        void assignUnitToSlot(focusedNeed.unitId,slot,focusedNeed.athleteIds);
      },
      queueTargets,hotelId:activeHotelId ?? undefined,hotelBookingIds:allHotels.find(hotel=>hotel.hotelId===activeHotelId)?.slots.flatMap(slot=>slot.bookings.map(booking=>booking.bookingId)),fits:filterMode==='synchronized' ? hotelFits : undefined,
      validations:validationByUnit[focusedNeed ? getValidationKey(focusedNeed.unitId,focusedNeed.athleteIds) : ''],
      interval:focusedNeed ? (unitById.get(focusedNeed.unitId) as DispositionItem|undefined)?.openPeriod : undefined,
      occupantCount:focusedNeed?.athleteIds.length}}><div className="relative" aria-busy={saving}>
      {Boolean(planning?.openAccommodation?.length) && <details className="mb-2 px-3 py-1 text-sm">
        <summary className="cursor-pointer font-semibold text-[var(--ops-warning)]">Unterkunft klären ({planning?.openAccommodation?.length})</summary>
        <ul className="mt-1 space-y-1">{planning?.openAccommodation?.map(person => <li key={person.personId}>
          <Link className="underline" to={`/athletes?athleteId=${person.personId}`}>{person.name} · {person.nationCode}</Link>
        </li>)}</ul>
      </details>}
      {saving && (
        <div className="pointer-events-none absolute inset-x-0 top-0 z-50" role="status" aria-live="polite">
          <div className="h-1 overflow-hidden bg-blue-950"><div className="h-full w-1/2 animate-pulse bg-blue-400" /></div>
          <div className="absolute right-4 top-3 flex items-center gap-2 rounded-lg bg-[var(--ops-surface)] px-3 py-2 text-xs font-semibold text-blue-100 shadow-xl">
            <RefreshCw className="h-4 w-4 animate-spin" /> Zuweisung wird verarbeitet …
          </div>
        </div>
      )}
    <div className="relative flex h-[calc(100vh-106px)] w-full items-center justify-center overflow-hidden px-1 py-2">
      <WorkspaceFrame>
        <div className="p-3 pb-0"><ImportConflictNotice/></div>
        <TopBar
          view={view}
          onViewChange={setView}
          progress={queueProgress}
          progressReady={personStatusReady&&!summary?.virtualGroups&&!summary?.planningConflicts} progressScope={statusScope}
          actionableQuotaCases={actionableQuotaCases}
          contextlessSingleRoomCases={unallocatedSingleRooms.length}
          officialsOverContexts={currentQuotaUsage.filter(exceedsOfficialsLimit).length}
          saving={saving}
          onRefresh={handleRefresh}
          quotaScope={[filters?.nationCode || 'Eventgesamt', filters?.discipline, filters?.gender].filter(Boolean).join(' · ')}
          quotaRows={currentQuotaUsage}
          quotaRefreshing={quotaRefreshing}
        />

        {view==='dispatch'&&<PersonWorkSummary summary={summary} ready={personStatusReady} loading={quotaRefreshing||saving} error={personStatusError} scope={statusScope} onCategory={category=>{setStatusPersonId(null);setPersonCategory(category);}} onRetry={()=>void loadQuotaUsage()}/>}

        {bookingSync && <div role="status" className="mx-3 my-2 flex gap-2 text-sm">
          {bookingSync === 'pending' ? 'Buchung gespeichert. Ansicht wird aktualisiert …' : <>
            Buchung gespeichert. Die Zimmeransicht konnte nicht aktualisiert werden.
            <button type="button" className="underline" onClick={() => void handleRefresh()}>Ansicht aktualisieren</button>
          </>}
        </div>}
        {(quotaRefreshing || personStatusError) && view !== 'fis-rules' && <div role="status" className="mx-3 my-2 text-xs">
          {quotaRefreshing ? 'Quoten und Personenstatus werden aktualisiert …' :
            <>Quoten und Personenstatus sind möglicherweise veraltet. <button type="button" className="underline" onClick={() => void loadQuotaUsage()}>Erneut laden</button></>}
        </div>}

        {notice && <div role="status" className="mx-3 my-2 flex justify-between gap-2 rounded-lg border border-[var(--ops-primary)] px-3 py-2 text-xs"><span>{notice}</span><button onClick={()=>setNotice('')}>Schließen</button></div>}

        {showAlert && pendingQuotaDecisions.length > 0 && (
          <AlertBanner row={pendingQuotaDecisions[0]} onClose={() => setShowAlert(false)} onGoQuotas={() => setView('quotas')} />
        )}

        <div className={`grid min-h-0 flex-1 border-t border-[var(--ops-divider)] ${view === 'dispatch' ? 'grid-cols-[352px_minmax(0,1fr)]' : 'grid-cols-1'}`}>
          {view === 'dispatch' && <aside className="relative z-[1] min-h-0 border-r border-[var(--ops-assignment-sidebar-border)] bg-[var(--ops-assignment-sidebar)] shadow-[var(--ops-assignment-sidebar-shadow)]">
            <AssignmentPerformanceBoundary id="Queue">
            <QueueSidebar
              units={queueUnits}
              onExternal={setExternalItem}
              onSplit={setSplitBookingId}
              splitOptionsFor={unit => [...new Map(unit.occupants.flatMap(person =>
                (splitBookings.get(person.athleteId) ?? []).map(option => [option.bookingId, option] as const))).values()]}
              filterMode={filterMode}
              onFilterMode={setFilterMode}
              regularUnits={regularQueueUnits}
              demandUnits={filteredOpenItems}
              shareRequests={shareRequests}
              filterNation={dispatchNations}
              onFilterNation={setDispatchNations}
              filterSportArea={dispatchSports}
              onFilterSportArea={setDispatchSports}
              filterHotel={dispatchHotels}
              onFilterHotel={setDispatchHotels}
              hotelOptions={[...new Set(allHotels.map(hotel => hotel.hotelName))].sort((a,b) => a.localeCompare(b,'de'))}
              filterCompetition={filterCompetition}
              onFilterCompetition={setFilterCompetition}
              filterPersonType={filterPersonType}
              onFilterPersonType={setFilterPersonType}
              filterGender={dispatchGenders}
              onFilterGender={setDispatchGenders}
              filterStatus={filterStatus}
              onFilterStatus={setFilterStatus}
              filterRoomCategory={filterRoomCategory}
              onFilterRoomCategory={setFilterRoomCategory}
              filterImportReview={filterImportReview}
              onFilterImportReview={setFilterImportReview}
              importReviewCount={importReviewCount}
              search={queueSearch}
              onSearch={setQueueSearch}
              nationOptions={nationOptions}
              draggingUnitId={focusedNeed?.unitId || null}
              draggingAthleteIds={dragging?.athleteIds || []}
              canEditAssignments={permissions.canManageAssignments}
              onDragStart={(unitId, athleteIds, label) => {
                if (!permissions.canManageAssignments) return;
                const unit=unitById.get(unitId);
                if(!(unit as DispositionItem|undefined)?.canAssign)return;
                void ensureAssignmentValidations(unitId,athleteIds).catch(error=>setError(extractErrorMessage(error,'Zimmerprüfung fehlgeschlagen.')));
                setDragging({ unitId, athleteIds, label });
              }}
              onDragEnd={() => {
                setDragging(null);
                setDragOverHotelId(null);
                setDragOverRoomTypeKey(null);
                setDragOverBookingId(null);
              }}
              onSelectUnit={(unitId) => {const unit=unitById.get(unitId);setSelected(unit?.isFullyAssigned && unit.assignedBookingId && bookingContextById.has(unit.assignedBookingId) ? {type:'booking',id:unit.assignedBookingId} : {type:'unit',id:unitId});}}
              onQuickAssignPair={(unitId,ids)=>{
                if(activeHotel) void handleAssignToHotel(unitId,activeHotel.hotelId,ids);
              }}
              hotelName={activeHotel?.hotelName}
              highlightedItems={highlightedItems}
              selectedUnitId={selected?.type === 'unit' ? selected.id : null}
              pendingAction={pendingAction}
            />
            </AssignmentPerformanceBoundary>
          </aside>}

          <main className="flex min-h-0 flex-col overflow-hidden bg-[var(--ops-assignment-canvas)]">
            {view === 'dispatch' && (
                <><div className="flex flex-wrap items-center gap-2 px-3 text-xs">{filterMode==='synchronized' && <label>Hotels: <select aria-label="Hotels" value={hotelFitFilter} onChange={e=>setHotelFitFilter(e.target.value)} className="rounded border px-2 py-1"><option value="all">Alle</option><option value="fit">Nur vollständig passend</option><option value="partial">Auch teilweise passend</option><option value="used">Bereits genutzt</option></select></label>}{synchronized && hotelFitFilter === 'fit' && <span role="status">{!currentAvailability ? 'Hotel-Eignung wird geprüft …' : currentAvailability.failed ? 'Hotel-Eignung nicht verfügbar.' :
                    !availabilityInput?.needs.length ? 'Kein disponierbarer offener Bedarf in dieser Auswahl.' :
                    !Object.values(hotelFits).some(fit => fit.state === 'FIT_ALL') ? 'Kein Hotel nimmt nachweislich den gesamten Bedarf auf.' : null}</span>}</div><DispatchWorkspace
                  hotels={filteredHotels}
                  singleRoomEvaluations={singleRoomEvaluations}
                  activeHotel={activeHotel}
                  allHotels={allHotels}
                  validationByUnit={validationByUnit}
                  draggingUnitId={focusedNeed?.unitId || null}
                  draggingValidationKey={focusedNeed ? getValidationKey(focusedNeed.unitId, focusedNeed.athleteIds) : null}
                  dragOverHotelId={dragOverHotelId}
                  dragOverRoomTypeKey={dragOverRoomTypeKey}
                  onSelectHotel={setActiveHotelId}
                  onDragOverHotel={(hotelId) => setDragOverHotelId(hotelId)}
                  onDragLeaveHotel={() => setDragOverHotelId(null)}
                  onDropHotel={(hotelId) => permissions.canManageAssignments && focusedNeed && void handleAssignToHotel(focusedNeed!.unitId, hotelId, focusedNeed!.athleteIds)}
                  onDragOverRoomType={(roomTypeKey) => setDragOverRoomTypeKey(roomTypeKey)}
                  onDragLeaveRoomType={() => setDragOverRoomTypeKey(null)}
                  dragOverBookingId={dragOverBookingId}
                  onDragOverBooking={(bookingId) => setDragOverBookingId(bookingId)}
                  onDragLeaveBooking={() => setDragOverBookingId(null)}
                  onDropBooking={(booking) => permissions.canManageAssignments && focusedNeed && void handleAssignToExistingBooking(focusedNeed!.unitId, booking, focusedNeed!.athleteIds)}
                  hotelSearch={hotelSearch}
                  onHotelSearch={setHotelSearch}
                  regionFilter={regionFilter}
                  onRegionFilter={setRegionFilter}
                  hotelOperationalFilter={hotelOperationalFilter}
                  onHotelOperationalFilter={setHotelOperationalFilter}
                  onClearActiveHotel={() => setActiveHotelId(null)}
                  selectedBookingId={selected?.type === 'booking' ? selected.id : null}
                  onSelectBooking={(bookingId) => setSelected({ type: 'booking', id: bookingId })}
                  pendingAction={pendingAction}
                /></>
            )}

            {view === 'quotas' && (
              <AssignmentPerformanceBoundary id="Quotas">
              <QuotasPanel
                unallocated={unallocatedSingleRooms}
                rows={currentQuotaUsage}
                assignedUnits={assignedUnits}
                allUnits={allUnitsCombined}
                onSelect={setSelectedQuotaKey}
                filterNation={filterNation}
                onFilterNation={setFilterNation}
                filterDiscipline={filterDiscipline}
                onFilterDiscipline={setFilterDiscipline}
                filterGender={filterGender}
                onFilterGender={setFilterGender}
                nationOptions={nationOptions}
                disciplineOptions={disciplineOptions}
                genderOptions={genderOptions}
                refreshing={quotaRefreshing}
              />
              </AssignmentPerformanceBoundary>
            )}
            {view === 'fis-rules' && <FisRulesPanel />}
          </main>

        </div>

        {singleUseRelease && <AssignmentDialog title="EZ-Nutzung aufheben" onClose={() => setSingleUseRelease(null)}
          footer={<>
            <OpsButton onClick={() => setSingleUseRelease(null)}>Abbrechen</OpsButton>
            <OpsButton disabled={saving} onClick={() => {
              const {confirm} = singleUseRelease;
              setSingleUseRelease(null);
              confirm();
            }}>{singleUseRelease.joining ? 'Aufheben und zuweisen' : 'EZ-Nutzung aufheben'}</OpsButton>
          </>}>
          <p className="p-4 text-sm">{singleUseRelease.joining
            ? 'Dieses Zimmer wird aktuell als Einzelzimmer genutzt. Möchtest du die EZ-Nutzung aufheben und die zweite Person gemeinsam unterbringen?'
            : 'Die tatsächliche EZ-Nutzung endet. Der zweite Schlafplatz wird wieder für eine Zuweisung verfügbar.'}</p>
        </AssignmentDialog>}

        {apartmentOverride && <AssignmentDialog title="Apartmentausnahme bestätigen" subtitle={apartmentOverride.warning}
          onClose={() => setApartmentOverride(null)}>
          <div className="space-y-3 p-4">
            <p className="text-sm">{apartmentOverride.slot.hotelName} · {apartmentOverride.slot.roomLabel} · Schlafraum {apartmentOverride.slot.bedroomIndex}</p>
            <label className="block text-sm">Begründung
              <textarea className="block w-full rounded border p-2" maxLength={1000} value={apartmentOverride.reason}
                onChange={event => setApartmentOverride({...apartmentOverride, reason: event.target.value})}/>
            </label>
            <button type="button" className="rounded border px-3 py-1 text-sm" disabled={!apartmentOverride.reason.trim() || saving}
              onClick={() => {
                const {unitId, slot, athleteIds, reason, rules} = apartmentOverride;
                setApartmentOverride(null);
                void assignUnitToSlot(unitId, slot, athleteIds, reason.trim(), rules);
              }}>Ausnahme verbindlich zuweisen</button>
          </div>
        </AssignmentDialog>}

        {(personCategory||statusPersonId)&&<AssignmentDialog title={statusPersonId?selectedStatusPerson?.name??'Personenstatus':personTaskCategories.find(c=>c.key===personCategory)?.label??'Personen'} subtitle={statusScope} onClose={()=>{setStatusPersonId(null);setPersonCategory(null);}}>
          {!personStatusReady?<div role="status" className="p-4 text-sm">{personStatusError??'Personenstatus wird neu bewertet …'}</div>:statusPersonId?selectedStatusPerson?<>
            {personCategory&&<button type="button" className="m-3 text-sm text-[var(--ops-primary)]" onClick={()=>setStatusPersonId(null)}>← Zur Personenliste</button>}
            <PersonStatusDetails person={selectedStatusPerson} onDetails={()=>openPersonDetails(selectedStatusPerson.personId)} onBooking={id=>openPersonDetails(selectedStatusPerson.personId,id)} onDecision={id=>{setStatusPersonId(null);setPersonCategory(null);setDecisionId(id);}}/>
          </>:<p className="p-4">Person ist im aktuellen Bezugsbereich nicht mehr enthalten.</p>:<div className="p-4"><p className="mb-3 text-xs text-[var(--ops-text-muted)]">{taskPeople.length} eindeutige Personen · Kategorien können sich überschneiden. Zimmer-, Status- und Hotelfilter ändern diese Liste nicht.</p><ul className="space-y-2" aria-label="Betroffene Personen">{taskPeople.map(person=><li key={person.personId} className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--ops-border)] p-2 text-sm"><button type="button" className="text-left font-semibold text-[var(--ops-primary)]" onClick={()=>setStatusPersonId(person.personId)}>{person.name} · {person.nationCode}</button><PersonStatusIcons personId={person.personId}/>{!person.matchesContextFilters&&<span className="w-full text-xs text-[var(--ops-warning)]">Kontextloser EZ-Fall außerhalb des Kontextfilters</span>}</li>)}</ul>{!taskPeople.length&&<p>Keine betroffenen Personen.</p>}</div>}
        </AssignmentDialog>}

        {selected && (
          <AssignmentDialog title="Zimmer / Zuweisung" subtitle="Bewohner, Importinformationen und Disposition im Überblick" onClose={() => setSelected(null)}>
          <PersonAccommodationPanel
            people={selectedUnit?.occupants ?? allUnitsCombined.flatMap(unit=>unit.occupants).filter(person=>selectedBookingContext?.booking.occupants.some(occupant=>occupant.athleteId===person.athleteId))}
            onExternal={people=>{const interval=people[0]?.accommodationCoverage?.overallInterval;if(interval)setExternalItem({occupants:people,openPeriod:interval,replaceStandard:true});}}
            canEdit={permissions.canManageAssignments} onShowDisposition={(id,interval)=>showDisposition([id],interval)}
            onSplit={setSplitBookingId} canSplit={id=>!allUnitsCombined.flatMap(u=>u.occupants).some(p=>p.accommodationCoverage?.coverageStatus==='CONFLICT' && p.accommodationCoverage.segments.some(s=>s.bookingId===id))} onChanged={async (personId, scope) => {
              const unit=allUnitsCombined.find(item=>item.occupants.some(person=>person.athleteId===personId));
              const hotels = unit?.occupants.find(person => person.athleteId === personId)?.accommodationCoverage
                ?.segments.map(segment => segment.hotelId) ?? [];
              await refreshConfirmedBooking(scope?.athleteIds ?? [personId], scope ? [scope.hotelId] : hotels);
              if(unit) setSelected({type:'unit',id:unit.unitId});
            }}/>
          <DetailPanel
              singleRoomEvaluations={singleRoomEvaluations}
              selectedUnit={selectedUnit}
              selectedBookingContext={selectedBookingContext}
              onBedroomAssigned={refreshBooking}
              quotaReason={selectedBookingContext ? ezQuotaReason(Boolean(selectedBookingContext.booking.countsAsSingle),selectedBookingContext.booking.capacity ?? selectedBookingContext.slot.capacity,
                allUnitsCombined.flatMap(unit=>unit.occupants).filter(person=>selectedBookingContext.booking.occupants.some(p=>p.athleteId===person.athleteId))) : undefined}
              selectedAssignedUnit={selectedAssignedUnit}
              hotels={allHotels}
              onUnassignBooking={handleUnassignBooking}
              onUnassignOccupant={handleUnassignOccupant}
              onMarkBookingAsSingle={handleMarkBookingAsSingle}
              pendingAction={pendingAction}
            onAcknowledgeImportChanges={handleAcknowledgeImportChanges}
            onShowDecision={setDecisionId}
          />
          </AssignmentDialog>
        )}

        {externalItem && <ExternalStayDialog item={externalItem} hotels={allHotels} onClose={()=>setExternalItem(null)} onComplete={async (result, ids) => {
          await refreshConfirmedBooking([...ids, ...(result.affectedAthleteIds ?? [])],
            [result.booking.hotel.id, ...(result.affectedHotelIds ?? [])]);
          setNotice('Externe Unterkunft gespeichert.');
          showDisposition(ids);
        }}/>}
        {splitBookingId && (()=>{
          const booking=bookingContextById.get(splitBookingId)?.booking;
          const hotel=booking && allHotels.find(h=>h.hotelId===booking.hotelId);
          const slot=booking && hotel?.slots.find(s=>s.roomTypeId===booking.roomTypeId);
          const external=allHotels.flatMap(h=>h.externalBookings ?? []).find(b=>b.id===splitBookingId);
          if(external)return <SplitAssignmentDialog booking={external} onClose={()=>setSplitBookingId(null)} onSplit={splitComplete}/>;
          if(!booking || !hotel || !slot)return null;
          return <SplitAssignmentDialog booking={{id:booking.bookingId,hotel:{id:hotel.hotelId,name:hotel.hotelName},roomType:{id:slot.roomTypeId,name:slot.roomTypeName,maxPersons:slot.capacity},roomNumber:booking.roomNumber,checkInDate:booking.checkInDate,checkOutDate:booking.checkOutDate,
            occupants:booking.occupants.map(p=>({id:p.athleteId,roomBookingId:booking.bookingId,athlete:{...p,id:p.athleteId}}))} }
            onClose={()=>setSplitBookingId(null)} onSplit={splitComplete}/>;
        })()}

        {selectedQuotaKey && (
          <AssignmentDialog title="Quotendetails" subtitle="Quoten- und Regelstatus" onClose={() => setSelectedQuotaKey(null)}>
            <QuotaDetail
              quotaKey={selectedQuotaKey}
              rows={currentQuotaUsage}
              assignedUnits={assignedUnits}
              allUnits={allUnitsCombined}
              hotels={planning?.hotels ?? []}
              onShowDecision={(id) => {
                setSelectedQuotaKey(null);
                setDecisionId(id);
              }}
            />
          </AssignmentDialog>
        )}

        {error && <OperationsNotice message={error} onClose={() => setError(null)} />}
    </WorkspaceFrame>
    </div>
    </div></DispositionDragContext.Provider></PersonDispositionContext.Provider>
    <ImportDecisionDialog decisionId={decisionId} onClose={() => setDecisionId(null)} onOpenSession={sessionId => void navigate(`/import?sessionId=${sessionId}`)} />
    </>
  );
}

function TopBar({
  view,
  onViewChange,
  progress, progressReady=true, progressScope='Personen',
  actionableQuotaCases,
  contextlessSingleRoomCases,
  officialsOverContexts,
  saving,
  onRefresh,
  quotaRows,
  quotaScope,
  quotaRefreshing,
}: {
  view: AppView;
  onViewChange: (view: AppView) => void;
  progress: { done: number; total: number; percent: number };
  progressReady?:boolean; progressScope?:string;
  actionableQuotaCases: number;
  contextlessSingleRoomCases: number;
  officialsOverContexts: number;
  saving: boolean;
  onRefresh: () => void;
  quotaRows: OfficialQuotaUsage[];
  quotaScope: string;
  quotaRefreshing: boolean;
}) {
  return (
    <div className="flex h-14 items-center justify-between border-b border-[var(--ops-divider)] bg-[var(--ops-surface)] px-4">
      <div className="flex items-center gap-6">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-blue-600/20 text-xs font-bold text-[var(--ops-assignment-text-accent-strong)]">
            FIS
          </div>
          <div>
            <div className="text-sm font-bold text-[var(--ops-assignment-text-bright)]">NWSC 2027</div>
            <div className="text-[10px] uppercase tracking-[0.22em] text-[var(--ops-assignment-text-muted)]">Zimmer-Disposition</div>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {[
            { id: 'dispatch', label: 'Disposition' },
            { id: 'quotas', label: 'Quoten' },
            { id: 'fis-rules', label: 'FIS Rules' },
          ].map((item) => (
            <button
              key={item.id}
              onClick={() => onViewChange(item.id as AppView)}
              className={`rounded-xl border px-3 py-1.5 text-sm font-semibold transition-all ${
                view === item.id
                  ? 'border-blue-500/50 bg-blue-500/15 text-[var(--ops-assignment-text-accent)]'
                  : 'border-transparent text-[var(--ops-assignment-text-faint)] hover:bg-[var(--ops-surface-raised)] hover:text-[var(--ops-assignment-text-body)]'
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      <div className="flex items-center gap-4 text-xs">
        <LiveQuotaStrip rows={quotaRows} onOpen={() => onViewChange('quotas')} refreshing={quotaRefreshing} />
        <div className="flex items-center gap-2">
          <div className="w-20">
            {progressReady&&<CapacityBar pct={progress.percent} />}
          </div>
          <span className="font-mono text-[var(--ops-assignment-text-muted)]" title={`${progressScope}: ${progressReady?`${progress.done} von ${progress.total} vollständig untergebracht`:'Bewertung ausstehend'}`}>
            <strong className="text-[var(--ops-assignment-text-body)]">{!progressReady?'Status offen':progress.total ? `${progress.percent}%` : 'Kein Unterkunftsbedarf'}</strong>
          </span>
        </div>

        {officialsOverContexts > 0 && (
          <div className="rounded-full border border-amber-700/60 bg-amber-500/10 px-2.5 py-1 font-semibold text-[var(--ops-assignment-text-warning)]">
            {quotaScope} · Officials-Limit überschritten ({officialsOverContexts})
          </div>
        )}
        {(actionableQuotaCases > 0 || contextlessSingleRoomCases > 0) && (
          <div className="rounded-full border border-amber-700/60 bg-amber-500/10 px-2.5 py-1 font-semibold text-[var(--ops-assignment-text-warning)]">
            {quotaScope} · {actionableQuotaCases > 0 && `${actionableQuotaCases} Kontexte mit offener EZ-Entscheidung`}
            {actionableQuotaCases > 0 && contextlessSingleRoomCases > 0 && ' · '}
            {contextlessSingleRoomCases > 0 && `${contextlessSingleRoomCases} Personen ohne EZ-Quotenkontext`}
          </div>
        )}

        <button
          onClick={onRefresh}
          aria-label="Aktualisieren"
          className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--ops-assignment-text-faint)] transition-colors hover:bg-[var(--ops-surface-raised)] hover:text-[var(--ops-assignment-text-body)]"
        >
          <RefreshCw className={`h-4 w-4 ${saving ? 'animate-spin' : ''}`} />
        </button>
        <button className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--ops-assignment-text-faint)] transition-colors hover:bg-[var(--ops-surface-raised)] hover:text-[var(--ops-assignment-text-body)]">
          <Bell className="h-4 w-4" />
        </button>
      </div>
    </div>
  );
}

function LiveQuotaStrip({ rows, onOpen, refreshing }: { rows: OfficialQuotaUsage[]; onOpen: () => void; refreshing: boolean }) {
  if (!rows.length) return <span className="hidden text-[var(--ops-assignment-text-faint)] xl:inline">Keine Quoten verfügbar</span>;
  const row = uniqueQuotaContext(buildQuotaCards(rows));
  if (!row) return null;

  return (
    <button onClick={onOpen} aria-busy={refreshing} aria-label={`Quoten: gemeldete Officials ${row.registeredOfficials ?? row.assignedOfficials} von ${row.officialQuota}, quotenrelevant im EZ belegte Personen ${row.singleRoomsUsed} von ${row.singleRoomsAllowed}`} className="relative hidden items-stretch overflow-hidden rounded-xl border border-[var(--ops-border-strong)] bg-[var(--ops-assignment-card)] text-left shadow-[var(--ops-assignment-kpi-shadow)] transition-all hover:border-[var(--ops-primary)] hover:bg-[var(--ops-assignment-card-hover)] hover:shadow-[var(--ops-assignment-kpi-hover-shadow)] xl:flex">
      {refreshing && <span className="absolute inset-x-0 bottom-0 flex items-center justify-center gap-1 bg-[var(--ops-surface)]/95 py-0.5 text-[9px] text-[var(--ops-assignment-text-accent)]" role="status" aria-live="polite"><RefreshCw className="h-2.5 w-2.5 animate-spin" /> wird aktualisiert</span>}
      <span className="min-w-[100px] border-r border-[var(--ops-divider)] px-3 py-1.5">
        <span title={`Gemeldet: ${row.registeredOfficials ?? row.assignedOfficials}; zugewiesen: ${row.assignedOfficials}; reguläres Limit: ${row.officialQuota}`} className="block text-[9px] font-bold uppercase tracking-wider text-[var(--ops-text-muted)]">Officials gemeldet / Limit</span>
        <span className={`flex items-center gap-1.5 font-mono font-bold ${(row.registeredOfficials ?? row.assignedOfficials) > row.officialQuota ? 'text-[var(--ops-assignment-text-warning)]' : 'text-[var(--ops-text)]'}`}>
          {row.registeredOfficials ?? row.assignedOfficials} / {row.officialQuota}
          {(row.registeredOfficials ?? row.assignedOfficials) <= row.officialQuota && <Check className="h-3.5 w-3.5 text-emerald-400" />}
        </span>
      </span>
      <span className="min-w-[112px] px-3 py-1.5">
        <span className="block text-[9px] font-bold uppercase tracking-wider text-[var(--ops-text-muted)]">Quotenrelevante EZ / Limit</span>
        <span className={`flex items-center gap-1.5 font-mono font-bold ${evaluateQuotaUsageRow(row).hasViolation ? 'text-[var(--ops-assignment-text-warning)]' : 'text-[var(--ops-text)]'}`}>
          {row.singleRoomsUsed} / {row.singleRoomsAllowed}
          {!evaluateQuotaUsageRow(row).hasViolation && <Check className="h-3.5 w-3.5 text-emerald-400" />}
        </span>
      </span>
    </button>
  );
}

function AssignmentDialog({ children, title, subtitle, footer, onClose }: { children: ReactNode; title: string; subtitle?: string; footer?: ReactNode; onClose: () => void }) {
  const titleId = useId();
  return <Dialog open aria-labelledby={titleId} onClose={onClose} fullWidth maxWidth="md">
    <div className="flex max-h-[calc(100vh-64px)] flex-col bg-[var(--ops-surface)] text-[var(--ops-text)]">
      <div id={titleId}><DialogHeader title={title} /></div>
      {subtitle && <p className="px-4 pb-2 text-sm text-[var(--ops-text-muted)]">{subtitle}</p>}
      <DialogContent dividers className="min-h-0 p-0">{children}</DialogContent>
      <DialogFooter>{footer ?? <OpsButton onClick={onClose}>Schließen</OpsButton>}</DialogFooter>
    </div>
  </Dialog>;
}

function OperationsNotice({ message, onClose }: { message: string; onClose: () => void }) {
  const isMissingContingent = /no kontingent available|keinen gültigen (slot|freien slot)/i.test(message);
  return (
    <div className="absolute inset-x-4 bottom-4 z-40 mx-auto max-w-2xl rounded-[var(--ops-radius-xl)] border border-[var(--ops-tone-info-border)] bg-[var(--ops-surface-raised)] p-4 shadow-[var(--ops-shadow-lg)]" role="status">
      <div className="flex items-start gap-3">
        <div className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[var(--ops-tone-info-surface)] text-[var(--ops-info)]"><Building2 className="h-4 w-4" /></div>
        <div className="min-w-0 flex-1">
          <div className="text-sm font-bold text-[var(--ops-text)]">{isMissingContingent ? 'Zimmerkontingent prüfen' : 'Hinweis zur Disposition'}</div>
          <p className="mt-1 text-sm leading-5 text-[var(--ops-text-subtle)]">
            {isMissingContingent ? 'Für den gewählten Zeitraum ist kein passendes Zimmerkontingent vorhanden.' : message}
          </p>
        </div>
        <button onClick={onClose} aria-label="Meldung schließen" className="rounded-lg p-1.5 text-[var(--ops-text-muted)] hover:bg-[var(--ops-surface-overlay)] hover:text-[var(--ops-text)]"><X className="h-4 w-4" /></button>
      </div>
    </div>
  );
}

function AlertBanner({
  row,
  onClose,
  onGoQuotas,
}: {
  row: OfficialQuotaUsage;
  onClose: () => void;
  onGoQuotas: () => void;
}) {
  const officialText = (row.registeredOfficials ?? row.assignedOfficials) > row.officialQuota
    ? `Officials-Limit überschritten: ${row.nationCode} (${row.registeredOfficials ?? row.assignedOfficials}/${row.officialQuota} gemeldet)`
    : '';
  const quotaEvaluation = evaluateQuotaUsageRow(row);
  const singleText = quotaEvaluation.hasViolation
    ? `EZ-Entscheidung offen (${row.singleRoomsPending ?? quotaEvaluation.overflow} Personen)`
    : '';
  const message = [officialText, singleText].filter(Boolean).join(' und ');

  return (
    <div className="flex items-center gap-3 border-b border-[var(--ops-tone-warning-border)] bg-[var(--ops-tone-warning-surface)] px-4 py-2.5 text-sm text-[var(--ops-tone-warning-text)]">
      <AlertTriangle className="h-4 w-4 flex-shrink-0" />
      <div className="min-w-0 flex-1 truncate">
        {message || 'Quoten-Warnung'}
      </div>
      <button onClick={onGoQuotas} className="font-semibold text-[var(--ops-tone-warning-text)] hover:text-[var(--ops-warning)]">
        Zu den Quoten →
      </button>
      <button onClick={onClose} className="text-[var(--ops-warning)] hover:text-[var(--ops-tone-warning-text)]">
        <X className="h-4 w-4" />
      </button>
    </div>
  );
}

function QueueSidebar({
  units,
  filterMode,
  onFilterMode,
  regularUnits,
  demandUnits,
  shareRequests,
  filterNation,
  onFilterNation,
  filterSportArea, onFilterSportArea, filterHotel, onFilterHotel, hotelOptions,
  filterCompetition,
  onFilterCompetition,
  filterPersonType,
  onFilterPersonType,
  filterGender,
  onFilterGender,
  filterStatus,
  onFilterStatus,
  filterRoomCategory,
  onFilterRoomCategory,
  filterImportReview,
  onFilterImportReview,
  importReviewCount,
  search,
  onSearch,
  nationOptions,
  draggingUnitId,
  draggingAthleteIds,
  canEditAssignments,
  onDragStart,
  onDragEnd,
  onSelectUnit,
  onQuickAssignPair,
  selectedUnitId,
  pendingAction,
  hotelName,highlightedItems,onSplit,splitOptionsFor,onExternal,
}: {
  hotelName?:string;highlightedItems:string[];
  onSplit:(bookingId:string)=>void;
  onExternal:(unit:DispositionItem)=>void;
  splitOptionsFor:(unit:DispositionItem)=>{bookingId:string;label:string}[];
  units: DispositionItem[];
  filterMode: FilterMode;
  onFilterMode: (value: FilterMode) => void;
  regularUnits: DispositionItem[];
  demandUnits: DispositionItem[];
  shareRequests: Array<{ unit: DispositionItem; compatible: boolean; mixed: boolean }>;
  filterNation: string[];
  onFilterNation: (value: string[]) => void;
  filterCompetition: string[];
  onFilterCompetition: (value: string[]) => void;
  filterSportArea: string[];
  onFilterSportArea: (value: string[]) => void;
  filterHotel: string[];
  onFilterHotel: (value: string[]) => void;
  hotelOptions: string[];
  filterPersonType: QueuePersonType;
  onFilterPersonType: (value: QueuePersonType) => void;
  filterGender: string[];
  onFilterGender: (value: string[]) => void;
  filterStatus: QueueStatus;
  onFilterStatus: (value: QueueStatus) => void;
  filterRoomCategory: RoomCategoryFilter;
  onFilterRoomCategory: (value: RoomCategoryFilter) => void;
  filterImportReview: boolean;
  onFilterImportReview: (value: boolean) => void;
  importReviewCount: number;
  search: string;
  onSearch: (value: string) => void;
  nationOptions: string[];
  draggingUnitId: string | null;
  draggingAthleteIds: string[];
  canEditAssignments: boolean;
  onDragStart: (unitId: string, athleteIds: string[], label: string) => void;
  onDragEnd: () => void;
  onSelectUnit: (unitId: string) => void;
  onQuickAssignPair: (unitId: string, athleteIds: string[]) => void;
  selectedUnitId: string | null;
  pendingAction: PendingAssignmentAction | null;
}) {
  const pageSize = 50;
  const scrollArea = useRef<HTMLDivElement>(null);
  const more = useRef<HTMLButtonElement>(null);
  const filterKey = JSON.stringify([search, filterNation, filterCompetition, filterGender, filterSportArea, filterHotel,
    filterPersonType, filterStatus, filterRoomCategory, filterImportReview]);
  const [renderedCards, setRenderedCards] = useState({key: filterKey, count: pageSize});
  const cards = useMemo(() => [...shareRequests.map(({unit}) => unit), ...regularUnits],
    [shareRequests, regularUnits]);
  const lastHighlighted = cards.reduce((last, unit, index) =>
    highlightedItems.includes(unit.unitId) ? index : last, -1);
  const visibleCount = Math.max(renderedCards.key === filterKey ? renderedCards.count : pageSize, lastHighlighted + 1);
  useEffect(() => {
    if (!highlightedItems[0]) return;
    const frame = requestAnimationFrame(() => document.getElementById(encodeURIComponent(highlightedItems[0]))
      ?.scrollIntoView({behavior: 'smooth', block: 'center'}));
    return () => cancelAnimationFrame(frame);
  }, [highlightedItems]);
  const showMore = () => setRenderedCards({key: filterKey, count: visibleCount + pageSize});
  useEffect(() => {
    if (!more.current || !scrollArea.current || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) {
        setRenderedCards({key: filterKey, count: visibleCount + pageSize});
      }
    }, {root: scrollArea.current, rootMargin: '200px 0px'});
    observer.observe(more.current);
    return () => observer.disconnect();
  }, [filterKey, visibleCount, cards.length]);

  return (
    <div className="flex h-full flex-col overflow-hidden">
      <div className="border-b border-[var(--ops-border)] px-3 py-2.5">
        <fieldset className="mb-3 rounded-lg border border-[var(--ops-border)] bg-[var(--ops-surface-elevated)] px-3 py-2">
          <legend className="px-1 text-[10px] font-bold uppercase tracking-wider text-[var(--ops-assignment-text-muted)]">Filtermodus</legend>
          <div className="mt-0.5 flex gap-4 text-xs font-semibold text-[var(--ops-assignment-text-strong)]">
            <label className="flex cursor-pointer items-center gap-1.5"><input type="radio" name="assignment-filter-mode" checked={filterMode === 'queue'} onChange={() => onFilterMode('queue')} />Nur Warteschlange</label>
            <label className="flex cursor-pointer items-center gap-1.5"><input type="radio" name="assignment-filter-mode" checked={filterMode === 'synchronized'} onChange={() => onFilterMode('synchronized')} />Synchron</label>
          </div>
        </fieldset>
        <div className="mb-2 flex items-center justify-between">
          <div>
            <div className="text-sm font-bold uppercase tracking-wide text-[var(--ops-assignment-text-strong)]">Dispo-Warteschlange</div>
            <div className="text-xs text-[var(--ops-assignment-text-muted)]">{units.length} {filterStatus==='pending'?'namentliche Aufgaben':'Einträge'}</div>
          </div>
        </div>

        {filterMode==='synchronized' && <QueueDemandSummary units={demandUnits} context={[...filterNation,...filterCompetition,...filterGender,...filterSportArea.map(value=>listSportAreas.find(option=>option.value===value)?.label ?? value),...filterHotel,filterPersonType==='athletes' ? 'Athleten' : filterPersonType==='officials' ? 'Officials' : '',search].filter(Boolean).join(' · ')}/>}
        <SearchInput value={search} onChange={onSearch} placeholder="Athleten suchen..." />

        <div className="mt-3 flex flex-wrap gap-1.5">
          <SelectFilter label="Nation" value={filterNation} onChange={onFilterNation} values={nationOptions}/>
          <SelectFilter label="Disziplin" value={filterCompetition} onChange={onFilterCompetition} values={listDisciplines}/>
          <SelectFilter label="Geschlecht" value={filterGender} onChange={onFilterGender} values={listGenderOptions}/>
          <SelectFilter label="Sportbereich" resetLabel="Alle Sportbereiche" value={filterSportArea} onChange={onFilterSportArea} values={listSportAreas}/>
          <SelectFilter label="Hotel" value={filterHotel} onChange={onFilterHotel} values={hotelOptions}/>
        </div>

        <div className="mt-3">
          <FilterButtonGroup label="Status" value={filterStatus} options={[{id:'all',label:'Alle'},{id:'pending',label:'Offen'},{id:'assigned',label:'Zugewiesen'}]} onChange={value=>onFilterStatus(value as QueueStatus)}/>
          <FilterButtonGroup label="Personentyp" value={filterPersonType || 'all'}
            options={[{id:'all',label:'Alle'},{id:'athletes',label:'Athleten'},{id:'officials',label:'Officials'}]}
            onChange={value=>onFilterPersonType(value==='all' ? '' : value as QueuePersonType)}/>
        </div>
        <div className="mt-3 grid grid-cols-2 gap-3">
          <FilterButtonGroup
            label="Zimmerwunsch"
            value={filterRoomCategory || 'all'}
            options={[{ id: 'all', label: 'Alle' }, { id: 'ez', label: 'EZ' }, { id: 'dz', label: 'DZ' }]}
            onChange={(value) => onFilterRoomCategory(value === 'all' ? '' : value as RoomCategoryFilter)}
          />
        </div>

        {importReviewCount > 0 && (
          <button
            onClick={() => onFilterImportReview(!filterImportReview)}
            aria-pressed={filterImportReview}
            className={`assignment-review-warning mt-3 flex w-full items-center gap-2 rounded-lg border px-3 py-2 text-left text-xs font-semibold transition-colors ${filterImportReview ? 'border-amber-500/60 bg-amber-500/15 text-amber-100' : 'border-amber-500/30 bg-[var(--ops-surface-elevated)] text-amber-200 hover:border-amber-500/50'}`}
          >
            <AlertTriangle className="h-3.5 w-3.5" />
            {importReviewCount} {importReviewCount === 1 ? 'Disposition' : 'Dispositionen'} prüfen
          </button>
        )}
      </div>

      <div ref={scrollArea} className="min-h-0 flex-1 overflow-y-auto">
        <div className="px-3 py-3">
          <div className="space-y-2">
            {cards.slice(0, visibleCount).map(unit => (
              <DispositionQueueCard
                key={unit.unitId}
                unit={unit}
                onSplit={onSplit}
                splitOptions={splitOptionsFor(unit)}
                onExternal={()=>onExternal(unit)}
                selected={selectedUnitId === unit.unitId}
                canEditAssignments={canEditAssignments}
                onSelect={() => onSelectUnit(unit.unitId)}
                onDragStart={onDragStart}
                onDragEnd={onDragEnd}
                onQuickAssign={onQuickAssignPair}
                hotelName={hotelName}
                highlighted={highlightedItems.includes(unit.unitId)}
                pending={pendingAction?.unitId === unit.unitId}
              />
            ))}
            {visibleCount < cards.length && <button type="button" ref={more}
              className="w-full rounded-md border border-[var(--ops-border)] px-3 py-2 text-sm"
              onClick={showMore}>Weitere Aufgaben anzeigen</button>}
            {!regularUnits.length && !shareRequests.length && (
              <div className="rounded-2xl border border-dashed border-[var(--ops-border-strong)] bg-[var(--ops-surface-elevated)] px-4 py-10 text-center text-sm text-[var(--ops-assignment-text-body)]">
                Keine Einheiten mit den aktuellen Filtern.
              </div>
            )}
          </div>
        </div>
      </div>

    </div>
  );
}

function DispatchWorkspace({
  hotels,
  singleRoomEvaluations,
  activeHotel,
  allHotels,
  validationByUnit,
  draggingUnitId,
  draggingValidationKey,
  dragOverHotelId,
  dragOverRoomTypeKey,
  dragOverBookingId,
  onSelectHotel,
  onDragOverHotel,
  onDragLeaveHotel,
  onDropHotel,
  onDragOverRoomType,
  onDragLeaveRoomType,
  onDragOverBooking,
  onDragLeaveBooking,
  onDropBooking,
  hotelSearch,
  onHotelSearch,
  regionFilter,
  onRegionFilter,
  hotelOperationalFilter,
  onHotelOperationalFilter,
  onClearActiveHotel,
  selectedBookingId,
  onSelectBooking,
  pendingAction,
}: {
  hotels: AssignmentGridHotel[];
  singleRoomEvaluations: Map<string, PersonQuotaEvaluation>;
  activeHotel: AssignmentGridHotel | null;
  allHotels: AssignmentGridHotel[];
  validationByUnit: Record<string, AssignmentValidationResult[]>;
  draggingUnitId: string | null;
  draggingValidationKey: string | null;
  dragOverHotelId: string | null;
  dragOverRoomTypeKey: string | null;
  dragOverBookingId: string | null;
  onSelectHotel: (hotelId: string) => void;
  onDragOverHotel: (hotelId: string) => void;
  onDragLeaveHotel: () => void;
  onDropHotel: (hotelId: string) => void;
  onDragOverRoomType: (roomTypeKey: string) => void;
  onDragLeaveRoomType: () => void;
  onDragOverBooking: (bookingId: string) => void;
  onDragLeaveBooking: () => void;
  onDropBooking: (booking: AssignmentGridBooking) => void;
  hotelSearch: string;
  onHotelSearch: (value: string) => void;
  regionFilter: string;
  onRegionFilter: (value: string) => void;
  hotelOperationalFilter: OperationalHotelFilter;
  onHotelOperationalFilter: (value: OperationalHotelFilter) => void;
  onClearActiveHotel: () => void;
  selectedBookingId: string | null;
  onSelectBooking: (bookingId: string) => void;
  pendingAction: PendingAssignmentAction | null;
}) {
  return (
    <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)]">
      <div className="grid h-full min-h-0 grid-cols-[minmax(0,1fr)]">
        <HotelGridOrDetail
          hotels={hotels}
          singleRoomEvaluations={singleRoomEvaluations}
          activeHotel={activeHotel}
          allHotels={allHotels}
          validationByUnit={validationByUnit}
          draggingUnitId={draggingUnitId}
          draggingValidationKey={draggingValidationKey}
          dragOverHotelId={dragOverHotelId}
          dragOverRoomTypeKey={dragOverRoomTypeKey}
          dragOverBookingId={dragOverBookingId}
          onSelectHotel={onSelectHotel}
          onDragOverHotel={onDragOverHotel}
          onDragLeaveHotel={onDragLeaveHotel}
          onDropHotel={onDropHotel}
          onDragOverRoomType={onDragOverRoomType}
          onDragLeaveRoomType={onDragLeaveRoomType}
          onDragOverBooking={onDragOverBooking}
          onDragLeaveBooking={onDragLeaveBooking}
          onDropBooking={onDropBooking}
          hotelSearch={hotelSearch}
          onHotelSearch={onHotelSearch}
          regionFilter={regionFilter}
          onRegionFilter={onRegionFilter}
          hotelOperationalFilter={hotelOperationalFilter}
          onHotelOperationalFilter={onHotelOperationalFilter}
          onClearActiveHotel={onClearActiveHotel}
          selectedBookingId={selectedBookingId}
          onSelectBooking={onSelectBooking}
          pendingAction={pendingAction}
        />
      </div>
    </div>
  );
}

function HotelGridOrDetail({
  hotels,
  singleRoomEvaluations,
  activeHotel,
  allHotels,
  validationByUnit,
  draggingUnitId,
  draggingValidationKey,
  dragOverHotelId,
  dragOverRoomTypeKey,
  dragOverBookingId,
  onSelectHotel,
  onDragOverHotel,
  onDragLeaveHotel,
  onDropHotel,
  onDragOverRoomType,
  onDragLeaveRoomType,
  onDragOverBooking,
  onDragLeaveBooking,
  onDropBooking,
  hotelSearch,
  onHotelSearch,
  regionFilter,
  onRegionFilter,
  hotelOperationalFilter,
  onHotelOperationalFilter,
  onClearActiveHotel,
  selectedBookingId,
  onSelectBooking,
  pendingAction,
}: {
  hotels: AssignmentGridHotel[];
  singleRoomEvaluations: Map<string, PersonQuotaEvaluation>;
  activeHotel: AssignmentGridHotel | null;
  allHotels: AssignmentGridHotel[];
  validationByUnit: Record<string, AssignmentValidationResult[]>;
  draggingUnitId: string | null;
  draggingValidationKey: string | null;
  dragOverHotelId: string | null;
  dragOverRoomTypeKey: string | null;
  dragOverBookingId: string | null;
  onSelectHotel: (hotelId: string) => void;
  onDragOverHotel: (hotelId: string) => void;
  onDragLeaveHotel: () => void;
  onDropHotel: (hotelId: string) => void;
  onDragOverRoomType: (roomTypeKey: string) => void;
  onDragLeaveRoomType: () => void;
  onDragOverBooking: (bookingId: string) => void;
  onDragLeaveBooking: () => void;
  onDropBooking: (booking: AssignmentGridBooking) => void;
  hotelSearch: string;
  onHotelSearch: (value: string) => void;
  regionFilter: string;
  onRegionFilter: (value: string) => void;
  hotelOperationalFilter: OperationalHotelFilter;
  onHotelOperationalFilter: (value: OperationalHotelFilter) => void;
  onClearActiveHotel: () => void;
  selectedBookingId: string | null;
  onSelectBooking: (bookingId: string) => void;
  pendingAction: PendingAssignmentAction | null;
}) {
  return (
    <div className="grid h-full min-h-0 grid-rows-[minmax(0,1fr)]">
      {!activeHotel && <div>
        <AssignmentPerformanceBoundary id="HotelOverview">
        <HotelGridView
          hotels={hotels}
          regionOptions={[...new Set(allHotels.map(hotel => hotel.region).filter((value): value is string => Boolean(value)))].sort((a, b) => a.localeCompare(b, 'de'))}
          hotelSearch={hotelSearch}
          onHotelSearch={onHotelSearch}
          regionFilter={regionFilter}
          onRegionFilter={onRegionFilter}
          hotelOperationalFilter={hotelOperationalFilter}
          onHotelOperationalFilter={onHotelOperationalFilter}
          activeHotelId={activeHotel?.hotelId ?? null}
          draggingUnitId={draggingUnitId}
          draggingValidationKey={draggingValidationKey}
          dragOverHotelId={dragOverHotelId}
          validationByUnit={validationByUnit}
          onSelectHotel={onSelectHotel}
          onDragOverHotel={onDragOverHotel}
          onDragLeaveHotel={onDragLeaveHotel}
          onDropHotel={onDropHotel}
          pendingHotelId={pendingAction?.hotelId ?? null}
        />
        </AssignmentPerformanceBoundary>
      </div>}
      {activeHotel && (
        <div className="min-h-0">
          <AssignmentPerformanceBoundary id="HotelDetail">
          <HotelDetailView
            hotel={activeHotel}
            singleRoomEvaluations={singleRoomEvaluations}
            draggingUnitId={draggingUnitId}
            dragOverRoomTypeKey={dragOverRoomTypeKey}
            dragOverBookingId={dragOverBookingId}
            onDragOverRoomType={onDragOverRoomType}
            onDragLeaveRoomType={onDragLeaveRoomType}
            onDragOverBooking={onDragOverBooking}
            onDragLeaveBooking={onDragLeaveBooking}
            onDropBooking={onDropBooking}
            onBack={onClearActiveHotel}
            selectedBookingId={selectedBookingId}
            onSelectBooking={onSelectBooking}
            pendingAction={pendingAction}
          />
          </AssignmentPerformanceBoundary>
        </div>
      )}
    </div>
  );
}

function HotelGridView({
  hotels,
  regionOptions,
  hotelSearch,
  onHotelSearch,
  regionFilter,
  onRegionFilter,
  hotelOperationalFilter,
  onHotelOperationalFilter,
  activeHotelId,
  draggingUnitId,
  draggingValidationKey,
  dragOverHotelId,
  validationByUnit,
  onSelectHotel,
  onDragOverHotel,
  onDragLeaveHotel,
  onDropHotel,
  pendingHotelId,
}: {
  hotels: AssignmentGridHotel[];
  regionOptions: string[];
  hotelSearch: string;
  onHotelSearch: (value: string) => void;
  regionFilter: string;
  onRegionFilter: (value: string) => void;
  hotelOperationalFilter: OperationalHotelFilter;
  onHotelOperationalFilter: (value: OperationalHotelFilter) => void;
  activeHotelId: string | null;
  draggingUnitId: string | null;
  draggingValidationKey: string | null;
  dragOverHotelId: string | null;
  validationByUnit: Record<string, AssignmentValidationResult[]>;
  onSelectHotel: (hotelId: string) => void;
  onDragOverHotel: (hotelId: string) => void;
  onDragLeaveHotel: () => void;
  onDropHotel: (hotelId: string) => void;
  pendingHotelId: string | null;
}) {
  const {usedBeds, totalBeds, date: peakDay} = useMemo(() => assignmentCapacityPeak(hotels.flatMap(hotel => hotel.slots)), [hotels]);

  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-wrap items-center gap-3 border-b border-[var(--ops-divider)] px-4 py-3">
        <OperationalHotelFilters value={hotelOperationalFilter} onChange={onHotelOperationalFilter}/>
        <SearchInput value={hotelSearch} onChange={onHotelSearch} placeholder="Hotels oder Orte suchen..." dark />
        <div className="flex items-center gap-1">
          {['', ...regionOptions].map((region) => (
            <button
              key={region || 'all'}
              onClick={() => onRegionFilter(region)}
              className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition-all ${
                regionFilter === region
                  ? region
                    ? 'border border-blue-700/40 bg-blue-500/15 text-[var(--ops-assignment-text-accent-strong)]'
                  : 'bg-[var(--ops-surface-elevated)] text-[var(--ops-assignment-text-strong)]'
                  : 'text-[var(--ops-assignment-text-muted)] hover:bg-[var(--ops-surface-overlay)] hover:text-[var(--ops-assignment-text-bright)]'
              }`}
            >
              {region || 'Alle Regionen'}
            </button>
          ))}
        </div>
        <div className="ml-auto flex items-center gap-3 text-xs">
          <span className="font-mono text-[var(--ops-assignment-text-body)]">
            <strong className="text-[var(--ops-assignment-text-bright)]">{usedBeds}</strong> / {totalBeds} Betten {peakDay && `· ${formatShortDate(peakDay)}`}
          </span>
          <div className="w-24">
            <CapacityBar pct={totalBeds > 0 ? Math.round((usedBeds / totalBeds) * 100) : 0} />
          </div>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto p-3">
        {hotels.length ? <div className="grid grid-cols-2 gap-2.5 xl:grid-cols-3">
          {hotels.map((hotel) => (
            <HotelCard
              key={hotel.hotelId}
              hotel={hotel}
              active={activeHotelId === hotel.hotelId}
              dragOver={dragOverHotelId === hotel.hotelId}
              dragging={!!draggingUnitId}
              canDrop={draggingValidationKey ? hotelHasValidDrop(validationByUnit[draggingValidationKey] || [], hotel) : false}
              onSelect={() => onSelectHotel(hotel.hotelId)}
              onDragOver={() => onDragOverHotel(hotel.hotelId)}
              onDragLeave={onDragLeaveHotel}
              onDrop={() => onDropHotel(hotel.hotelId)}
              pending={pendingHotelId === hotel.hotelId}
            />
          ))}
        </div> : <EmptyCenter text="Keine Hotels für die aktuelle Auswahl gefunden."/>}
      </div>
    </div>
  );
}

function HotelCard({
  hotel,
  active,
  dragOver,
  dragging,
  canDrop,
  onSelect,
  onDragOver,
  onDragLeave,
  onDrop,
  pending,
}: {
  hotel: AssignmentGridHotel;
  active: boolean;
  dragOver: boolean;
  dragging: boolean;
  canDrop: boolean;
  onSelect: () => void;
  onDragOver: () => void;
  onDragLeave: () => void;
  onDrop: () => void;
  pending: boolean;
}) {
  const {fits,validations}=useContext(DispositionDragContext);
  const fit=fits?.[hotel.hotelId];
  const totals = useMemo(() => summarizeHotel(hotel), [hotel]);
  const regionColor = REGION_COLORS[hotel.region || ''] || 'var(--ops-primary)';
  const contingentRange = contingentPeriodLabel(hotel.slots);

  return (
    <div
      onClick={onSelect}
      onDrop={(event) => {
        if(!canDrop)return;
        event.preventDefault();
        markAssignmentDrop();
        onDrop();
      }}
      onDragOver={(event) => {
        if(!canDrop)return;
        event.preventDefault();
        onDragOver();
      }}
      onDragLeave={onDragLeave}
      title={dragging && !canDrop ? (validations?.find(v=>v.slotId.startsWith(`${hotel.hotelId}:`))?.messages[0] ?? 'Verfügbarkeit wird geprüft …') : undefined}
      aria-busy={pending}
      className={`${dragging && !canDrop ? 'opacity-60' : ''} group relative flex h-full min-h-[220px] cursor-pointer flex-col overflow-hidden rounded-2xl border transition-all ${
        dragOver
          ? canDrop
            ? 'scale-[1.02] border-blue-400/60 bg-blue-500/15'
            : 'border-red-400/50 bg-red-500/10'
          : active
            ? 'border-blue-400/60 bg-[var(--ops-surface-overlay)]'
            : 'border-[var(--ops-border)] bg-[var(--ops-assignment-card)] shadow-[var(--ops-assignment-card-shadow)] hover:border-[var(--ops-border-strong)] hover:bg-[var(--ops-assignment-card-hover)] hover:shadow-[var(--ops-assignment-card-hover-shadow)]'
      }`}
    >
      {pending && <div className="absolute inset-0 z-10 flex items-center justify-center bg-[var(--ops-surface)]/55" role="status" aria-live="polite"><span className="flex items-center gap-2 rounded-lg bg-[var(--ops-surface)] px-3 py-2 text-xs font-semibold text-blue-100"><RefreshCw className="h-4 w-4 animate-spin" /> Loading</span></div>}
      <div className="h-[3px] w-full" style={{ backgroundColor: regionColor }} />
      <div className="flex flex-1 flex-col gap-2 p-3">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="truncate text-[15px] font-extrabold text-[var(--ops-text)]">{hotel.hotelName}</div>
            <div className="mt-0.5 flex items-center gap-1.5 text-[11px]">
              <span className="text-[var(--ops-text-muted)]">{hotel.location || '—'}</span>
            </div>
            <div className="mt-1 text-xs font-bold text-[var(--ops-primary)]">{contingentRange}</div>
            {fit && <div className="mt-1 text-[11px] text-[var(--ops-text-muted)]" role="status" title={fit.conservative ? 'Nachgewiesene Mindestkapazität; keine Berechnung der maximal möglichen Belegung.' : undefined}>{hotelFitLabel(fit)}{fit.alreadyUsed && <div>Bereits für diese Auswahl genutzt</div>}</div>}
          </div>
          <div className="rounded-md border border-[var(--ops-border-strong)] bg-[var(--ops-surface-overlay)] px-2 py-0.5 text-[10px] font-bold text-[var(--ops-assignment-text-strong)]">
            {totals.totalRooms} Zimmer
          </div>
        </div>

        <div className="rounded-lg border border-[var(--ops-assignment-card-header-border)] bg-[var(--ops-assignment-card-header)] px-2.5 py-2">
          <div className="mb-1.5 flex items-center justify-between text-[11px]">
            <span className="font-semibold text-[var(--ops-text-subtle)]"><strong className="text-sm font-extrabold text-[var(--ops-text)]">{totals.usedBeds}</strong> belegt · <strong className="text-sm font-extrabold text-[var(--ops-success)]">{Math.max(0, totals.totalBeds - totals.operationalUsed)}</strong> frei</span>
            <span className={`font-mono text-xs font-bold ${totals.percent >= 75 ? 'text-[var(--ops-assignment-text-warning)]' : totals.percent > 0 ? 'text-[var(--ops-assignment-text-accent)]' : 'text-[var(--ops-assignment-text-faint)]'}`}>
              {totals.percent}%
            </span>
          </div>
          <CapacityBar pct={totals.percent} className="h-1.5" />
          <div className="mt-1.5 flex items-center justify-between text-[9px] text-[var(--ops-assignment-text-muted)]">
            <span>{totals.usedRooms} Zimmer belegt {totals.date && `· ${formatShortDate(totals.date)}`}</span>
            <span>{totals.remainingRooms} frei</span>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-x-3 gap-y-1.5">
          {totals.roomTypes.map((row) => (
            <div key={row.roomTypeId}>
              <div className="mb-1 flex items-center justify-between gap-2 text-[9px]">
                <span className="truncate text-[10px] font-bold text-[var(--ops-text-subtle)]">{row.roomTypeName}</span>
                <span className="whitespace-nowrap font-mono text-[10px] font-bold text-[var(--ops-text)]">{row.usedBeds} / {row.totalBeds} belegt {row.date && `· ${formatShortDate(row.date)}`}</span>
              </div>
              <CapacityBar pct={row.totalBeds > 0 ? Math.round((row.usedBeds / row.totalBeds) * 100) : 0} className="h-1" />
              <div className="mt-1 text-right text-[9px] font-bold text-[var(--ops-success)]">{Math.max(0, row.totalBeds - row.operationalUsed)} frei</div>
            </div>
          ))}
        </div>
      </div>

      <div className="flex items-center justify-between border-t border-[var(--ops-divider)]/60 px-3 py-2">
        <span className="text-[10px] text-[var(--ops-assignment-text-muted)]">{totals.roomTypes.length} Zimmertypen</span>
        <div className={`flex items-center gap-1 text-[11px] font-bold ${dragOver && canDrop ? 'text-[var(--ops-assignment-text-accent)]' : active ? 'text-[var(--ops-assignment-text-accent)]' : 'text-[var(--ops-assignment-text-muted)] group-hover:text-[var(--ops-assignment-text-accent)]'}`}>
          {dragging && dragOver ? (canDrop ? 'Loslassen zum Zuweisen' : 'Blockiert') : 'Öffnen →'}
        </div>
      </div>
    </div>
  );
}

function HotelDetailView({
  hotel,
  singleRoomEvaluations,
  draggingUnitId,
  dragOverRoomTypeKey,
  dragOverBookingId,
  onDragOverRoomType,
  onDragLeaveRoomType,
  onDragOverBooking,
  onDragLeaveBooking,
  onDropBooking,
  onBack,
  selectedBookingId,
  onSelectBooking,
  pendingAction,
}: {
  hotel: AssignmentGridHotel;
  singleRoomEvaluations: Map<string, PersonQuotaEvaluation>;
  draggingUnitId: string | null;
  dragOverRoomTypeKey: string | null;
  dragOverBookingId: string | null;
  onDragOverRoomType: (roomTypeKey: string) => void;
  onDragLeaveRoomType: () => void;
  onDragOverBooking: (bookingId: string) => void;
  onDragLeaveBooking: () => void;
  onDropBooking: (booking: AssignmentGridBooking) => void;
  onBack: () => void;
  selectedBookingId: string | null;
  onSelectBooking: (bookingId: string) => void;
  pendingAction: PendingAssignmentAction | null;
}) {
  const {validations,interval,occupantCount,onAssignSlot,onBedroomAssigned}=useContext(DispositionDragContext);
  const permissions = usePermissions();
  const grouped = useMemo(() => {
    const map = new Map<string, AssignmentSlot[]>();
    for (const slot of hotel.slots) {
      const key = slot.inventoryId ?? `legacy-${slot.roomTypeId}`;
      if (!map.has(key)) map.set(key, []);
      map.get(key)!.push(slot);
    }
    return Array.from(map.entries()).map(([key, slots]) => ({
      key, inventoryId: slots[0].inventoryId,
      roomTypeId: slots[0].roomTypeId,
      roomTypeName: slots[0].roomTypeName,
      slots:stableRoomSlots(slots),
    }));
  }, [hotel.slots]);

  const [openRoomTypes, setOpenRoomTypes] = useState<Record<string, boolean>>({});

  // Missing entries already render expanded; only user toggles need stored state.

  const {fits}=useContext(DispositionDragContext);
  const fit=fits?.[hotel.hotelId];
  const totals = useMemo(() => summarizeHotel(hotel), [hotel]);
  const contingentRange = contingentPeriodLabel(hotel.slots);

  return (
    <div className="flex h-full flex-col">
      <div className="border-b border-[var(--ops-divider)] bg-[var(--ops-surface-elevated)] px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-3">
            <button
              onClick={onBack}
              className="rounded-lg px-2 py-1.5 text-xs font-semibold text-[var(--ops-assignment-text-body)] transition-colors hover:bg-[var(--ops-surface-overlay)] hover:text-[var(--ops-assignment-text-bright)]"
            >
              <ChevronLeft className="mr-1 inline h-3.5 w-3.5" />
            Alle Hotels
          </button>
          <div className="flex-1">
            <h2 className="truncate text-lg font-extrabold text-[var(--ops-text)]">{hotel.hotelName}</h2>
            <div className="flex items-center gap-2 text-[11px] text-[var(--ops-assignment-text-muted)]">
              <span>{hotel.location || '—'}</span>
              <span>·</span>
              <span style={{ color: REGION_COLORS[hotel.region || ''] || 'var(--ops-primary)' }}>{hotel.region}</span>
            </div>
            <div className="mt-1 text-xs font-bold text-[var(--ops-primary)]">{contingentRange}</div>
            {fit && <div className="mt-1 text-[11px] text-[var(--ops-text-muted)]" role="status" title={fit.conservative ? 'Nachgewiesene Mindestkapazität; keine Berechnung der maximal möglichen Belegung.' : undefined}>{hotelFitLabel(fit)}{fit.alreadyUsed && <div>Bereits für diese Auswahl genutzt</div>}</div>}
          </div>
          {visibleAssignmentComment(hotel.comment) && <div className="w-full min-w-0 sm:w-52"><AssignmentComment label="Hotelkommentar" comment={hotel.comment}/></div>}
          <div className="flex items-center gap-4">
            <div className="text-right">
              <div className="font-mono text-base font-bold text-[var(--ops-assignment-text-strong)]">
                {totals.usedBeds}
                <span className="text-sm text-[var(--ops-assignment-text-faint)]">/{totals.totalBeds}</span>
              </div>
              <div className="text-[10px] uppercase tracking-wide text-[var(--ops-assignment-text-muted)]">belegte Betten {totals.date && `· ${formatShortDate(totals.date)}`}</div>
            </div>
            <div className="w-24">
              <CapacityBar pct={totals.percent} />
            </div>
          </div>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto bg-[var(--ops-surface-raised)] p-3">
        <div className="space-y-2.5">
          {grouped.map((group) => {
            const summary = summarizeRoomType(group.slots);
            const isOpen = openRoomTypes[group.key] ?? true;

            return (
              <div data-room-type-group={group.roomTypeId} key={group.key} className="scroll-mt-4 overflow-hidden rounded-2xl border border-[var(--ops-border)]">
                <button
                  aria-expanded={isOpen}
                  onClick={() => setOpenRoomTypes((current) => ({ ...current, [group.key]: !isOpen }))}
                  className="flex w-full items-center gap-3 bg-[var(--ops-surface-overlay)] px-3 py-2.5 text-left hover:bg-[var(--ops-surface-overlay)]"
                >
                  <ChevronDown className={`h-4 w-4 text-[var(--ops-assignment-text-faint)] transition-transform ${isOpen ? '' : '-rotate-90'}`} />
                  <div className="flex-1">
                    <div className="flex items-center gap-2">
                      <span className="text-[15px] font-extrabold text-[var(--ops-assignment-text-bright)]">{group.roomTypeName}</span>
                      <span className="rounded-md bg-[var(--ops-surface-overlay)] px-2 py-0.5 text-[10px] font-bold text-[var(--ops-assignment-text-strong)]">
                        {summary.capacityPerRoom}p max
                      </span>
                    </div>
                    <div className="mt-0.5 text-xs font-mono text-[var(--ops-assignment-text-muted)]">
                      {summary.usedRooms}/{summary.totalRooms} Zimmer · {summary.usedBeds}/{summary.totalBeds} Betten
                    </div>
                    <div className="mt-0.5 text-[11px] text-[var(--ops-assignment-text-muted)]">{group.inventoryId === null ? 'Bestehende Buchungen ohne eindeutige Kontingentdeckung' : contingentPeriodLabel(group.slots)}</div>
                  </div>
                  <div className="w-32">
                    <CapacityBar pct={summary.percent} />
                  </div>
                </button>

                {isOpen && contingentComments(hotel,group.roomTypeId,group.inventoryId).length>0 && <div className="grid gap-3 border-t border-[var(--ops-divider)] px-3 py-2 sm:grid-cols-2">{contingentComments(hotel,group.roomTypeId,group.inventoryId).map(item=><AssignmentComment key={item.id} label={`Kontingentkommentar · ${formatShortDate(item.availableFrom)} – ${formatShortDate(item.availableUntil)}`} comment={item.comment}/>)}</div>}
                {isOpen && (
                  <div className="grid auto-rows-fr grid-cols-1 gap-2 bg-[var(--ops-surface-elevated)] p-2 2xl:grid-cols-2">
                    {group.slots.map((slot,index)=>{
                      const slotValidation=validations?.find(v=>v.slotId===slot.slotId);
                      const canDrop=!!draggingUnitId && slotValidation?.status!=='blocked' && !!slotValidation;
                      const roomTargetKey=slot.slotId;
                      const inPeriod = (booking: AssignmentGridBooking) => !interval
                        || Boolean(booking.checkInDate && booking.checkOutDate
                          && booking.checkInDate < interval.checkOutDate && interval.checkInDate < booking.checkOutDate);
                      const unresolved = slot.bookings.some(booking=>!booking.bedroomIndex && inPeriod(booking));
                      const renderBooking = (booking: AssignmentGridBooking, nested = false) => {
                      const entry={slot,booking};
                        const canAddPartner =
                          !!draggingUnitId && validations?.some(v=>v.slotId===`booking:${entry.booking.bookingId}` && v.status!=='blocked') &&
                          (entry.booking.capacity || 0) >= entry.booking.occupants.length + (occupantCount ?? 1) &&
                          entry.booking.occupants.length >= 1;
                        const isBookingDropTarget = dragOverBookingId === entry.booking.bookingId;
                        return (
                      <button
                        key={entry.booking.bookingId}
                        title={draggingUnitId && !canAddPartner ? validations?.find(v=>v.slotId===`booking:${entry.booking.bookingId}`)?.messages[0] ?? 'Zimmer im benötigten Zeitraum nicht verfügbar.' : undefined}
                        onClick={() => canAddPartner ? onDropBooking(entry.booking) : onSelectBooking(entry.booking.bookingId)}
                        onDrop={(event) => {
                          if (!canAddPartner) return;
                          event.preventDefault();
                          event.stopPropagation();
                          markAssignmentDrop();
                          onDropBooking(entry.booking);
                        }}
                        onDragOver={(event) => {
                          if (!canAddPartner) return;
                          event.preventDefault();
                          event.stopPropagation();
                          onDragOverBooking(entry.booking.bookingId);
                        }}
                        onDragLeave={onDragLeaveBooking}
                        aria-busy={pendingAction?.bookingId === entry.booking.bookingId}
                        disabled={pendingAction?.bookingId === entry.booking.bookingId}
                        className={`${draggingUnitId && !canAddPartner ? 'opacity-60' : ''} relative flex h-full w-full items-start justify-between rounded-xl border px-3 py-2 text-left transition-all ${
                          selectedBookingId === entry.booking.bookingId
                            ? 'border-blue-400/60 bg-[var(--ops-surface-overlay)]'
                            : isBookingDropTarget && canAddPartner
                              ? 'border-violet-400/70 bg-violet-500/15'
                              : 'border-[var(--ops-border)] bg-[var(--ops-surface-overlay)] hover:border-[var(--ops-border-strong)]'
                        }`}
                      >
                        {pendingAction?.bookingId === entry.booking.bookingId && <span className="absolute inset-0 z-10 flex items-center justify-center gap-2 rounded-xl bg-[var(--ops-surface)]/75 text-xs font-semibold text-blue-100" role="status" aria-live="polite"><RefreshCw className="h-4 w-4 animate-spin" /> Loading</span>}
                        <div className="flex min-w-0 flex-1 items-start gap-3">
                          {!nested && <span className="mt-0.5 flex h-6 min-w-8 flex-shrink-0 items-center justify-center rounded-md bg-[var(--ops-surface-overlay)] px-1.5 text-[9px] font-medium text-[var(--ops-text-muted)]">
                            {entry.slot.roomLabel || entry.slot.roomNumber || `#${index + 1}`}
                          </span>}
                          <div className="min-w-0 flex-1">
                            <div className="truncate text-[10px] font-medium text-[var(--ops-text-muted)]">
                              {!nested && `${entry.slot.roomLabel || entry.slot.roomNumber || group.roomTypeName} · ${entry.booking.bedroomIndex ? `Schlafraum ${entry.booking.bedroomIndex} · ` : slot.apartmentLayout ? 'Schlafraum ungeklärt · ' : ''}`} {intervalLabel({checkInDate:entry.booking.checkInDate ?? null,checkOutDate:entry.booking.checkOutDate ?? null})}
                            </div>
                            <div className="mt-1 flex items-center gap-2 text-[10px]">
                              <><span className={`rounded-md px-1.5 py-0.5 font-bold ${bookingFreeCapacity(entry.booking)>0 ? 'border border-[var(--ops-tone-success-border)] bg-[var(--ops-tone-success-surface)] text-[var(--ops-tone-success-text)]' : 'bg-[var(--ops-tone-neutral-surface)] text-[var(--ops-tone-neutral-text)]'}`}>
                                {entry.booking.occupants.length} / {entry.booking.capacity || 0} belegt{entry.booking.countsAsSingle ? nested ? ' · Einzelbelegung (EZ-Nutzung)' : ' · EZ-Nutzung' : ''}
                              </span>{bookingFreeCapacity(entry.booking)>0 && <span className="font-bold text-[var(--ops-success)]">{bookingFreeCapacity(entry.booking)} frei</span>}</>
                              {entry.booking.countsAsSingle && <span className="text-[var(--ops-text-muted)]">0 frei</span>}
                              {canAddPartner && (
                                <span className={`${isBookingDropTarget ? 'text-[var(--ops-assignment-text-accent)]' : 'text-[var(--ops-assignment-text-muted)]'}`}>
                                  {entry.booking.countsAsSingle ? 'EZ-Nutzung aufheben und Partner hinzufügen' : 'Partner hinzufügen'}
                                </span>
                              )}
                            </div>
                            {entry.booking.apartmentException && <p className="text-xs text-[var(--ops-warning)]">Apartmentausnahme · {entry.booking.apartmentException.rules.join(', ')} · {entry.booking.apartmentException.reason}</p>}
                            <div className="mt-1.5 grid gap-1">
                              {entry.booking.occupants.map(occupant => <OccupantCard
                                key={occupant.athleteId}
                                statusActions={false}
                                person={{...occupant,arrivalDate:entry.booking.checkInDate,departureDate:entry.booking.checkOutDate}}
                                status={occupant.hasPendingReview ? 'review' : 'assigned'}
                                fallbackArrival={entry.booking.checkInDate}
                                fallbackDeparture={entry.booking.checkOutDate}
                                footer={<><SingleRoomAssignmentBadges status={occupant.single_room_status} countsAsSingle={entry.booking.countsAsSingle} exemptReason={occupant.singleRoomQuotaExemptReason} activeSurcharge={entry.booking.countsAsSingle && Boolean(singleRoomEvaluations.get(occupant.athleteId)?.additionalCost)} allocationStatus={singleRoomEvaluations.get(occupant.athleteId)?.allocationStatus} approvalApplicable={occupant.approvedQuotaContexts !== undefined ? occupant.approvedQuotaContexts.length > 0 : undefined} />{occupant.accommodationRequirement === 'NO_DISPO' && <span className="text-xs text-[var(--ops-warning)]">Nicht einplanen · Buchung bleibt erhalten</span>}{occupant.hasPendingReview && <PendingChanges changes={occupant.importChangeDetails} compact />}</>}
                              />)}
                            </div>
                          </div>
                        </div>
                      </button>
                        );
                      };
                      return <div key={slot.slotId} data-room-slot={slot.slotId} data-room-number={slot.roomNumber || slot.slotId} className="flex min-h-40 min-w-0 flex-col gap-2">
                    {slot.apartmentLayout && <section className="space-y-1 rounded border border-[var(--ops-border)] p-2" aria-label={`Apartment ${slot.slotIndex}`}>
                      <strong className="text-sm">Apartment {slot.slotIndex} · {slot.apartmentLayout.showers} DU · {slot.capacity} Personen regulär</strong>
                      {slot.apartmentLayout.bedrooms.map((capacity, index) => {
                        const bedroomIndex = index + 1;
                        const id = `${slot.slotId}:bedroom:${bedroomIndex}`;
                        const validation = validations?.find(row => row.slotId === id);
                        const bedroomBookings = slot.bookings.filter(booking => booking.bedroomIndex === bedroomIndex);
                        const activeBookings = bedroomBookings.filter(inPeriod);
                        const occupancy = Math.max(0, ...activeBookings.map(booking => booking.occupants.length));
                        const singleUse = activeBookings.some(booking => booking.countsAsSingle);
                        const joinBooking = activeBookings.find(booking => validations?.some(
                          row => row.slotId === `booking:${booking.bookingId}` && row.status !== 'blocked'
                        ));
                        const assignable = Boolean(draggingUnitId && (joinBooking || (validation && validation.status !== 'blocked')));
                        const over = dragOverRoomTypeKey === id;
                        const target = {...slot, slotId: id, bedroomIndex};
                        const assign = () => {
                          if (!assignable) return;
                          if (joinBooking) onDropBooking(joinBooking);
                          else onAssignSlot?.(target);
                        };
                        const status = unresolved ? 'Blockiert · Klärung offen' : singleUse ? 'Einzelbelegung'
                          : occupancy === capacity ? 'Voll' : occupancy ? 'Teilweise belegt · eine Person' : 'Frei';
                        const reason = activeBookings.map(booking => validations?.find(
                          row => row.slotId === `booking:${booking.bookingId}`
                        )?.messages[0]).find(Boolean) ?? validation?.messages[0];
                        return <div key={id} data-apartment-bedroom={bedroomIndex}
                          className={`min-w-0 space-y-1 rounded-xl border p-2 transition-colors ${assignable
                            ? 'border-[var(--ops-tone-success-border)] bg-[var(--ops-tone-success-surface)]'
                            : 'border-[var(--ops-border-strong)] bg-[var(--ops-surface-overlay)]'}
                            ${assignable && over ? 'ring-2 ring-[var(--ops-assignment-text-accent)]' : ''}`}
                          onDragOver={event => { if (assignable) { event.preventDefault(); onDragOverRoomType(id); } }}
                          onDragLeave={onDragLeaveRoomType}
                          onDrop={event => { if (assignable) { event.preventDefault(); markAssignmentDrop(); assign(); } }}>
                          <div title={draggingUnitId && !assignable ? reason : undefined}>
                            <button type="button" data-bedroom-index={bedroomIndex} disabled={!assignable}
                              className="block w-full rounded-lg p-1 text-left text-xs text-[var(--ops-assignment-text-body)] enabled:cursor-pointer enabled:hover:bg-[var(--ops-surface-overlay)]"
                              onClick={assign}>
                              <strong className="text-sm">Schlafraum {bedroomIndex}</strong>
                              <span className="block">{capacity === 1 ? 'EZ' : 'DZ'} · {occupancy}/{capacity} · {status}</span>
                              {assignable && <span className="block font-semibold text-[var(--ops-assignment-text-accent)]">
                                {over ? 'Loslassen zum Zuweisen' : joinBooking ? (joinBooking.countsAsSingle ? 'EZ-Nutzung aufheben und Partner hinzufügen' : 'Partner hinzufügen') : 'Hier ablegen oder zum Zuweisen klicken'}
                              </span>}
                              {draggingUnitId && !assignable && <span className="block text-[var(--ops-warning)]">
                                {reason ?? 'Verfügbarkeit wird geprüft …'}
                              </span>}
                              {assignable && !joinBooking && validation?.status === 'warning' &&
                                <span className="block text-[var(--ops-warning)]">{validation.messages.join(' ')}</span>}
                            </button>
                          </div>
                          {bedroomBookings.map(booking=>renderBooking(booking,true))}
                        </div>;
                      })}
                      {slot.bookings.filter(booking=>!booking.bedroomIndex).map(booking=>
                        <div key={booking.bookingId} className="rounded border border-[var(--ops-warning)] p-2">
                          {renderBooking(booking)}
                          {permissions.canManageAssignments && onBedroomAssigned &&
                            <LegacyBedroomAssignment booking={booking} slot={slot} onAssigned={onBedroomAssigned}/>}
                        </div>)}
                    </section>}
                    {!slot.apartmentLayout && slot.bookings.map(booking=>renderBooking(booking))}

                    {!slot.apartmentLayout && (slot.bookings.length===0 || canDrop) ? (
                      <div
                        role="button" tabIndex={0}
                        aria-disabled={!canDrop} title={!canDrop ? (slotValidation?.messages[0] ?? 'Unterkunftsbedarf auswählen / Prüfung läuft.') : undefined}
                        onClick={()=>{if(canDrop)onAssignSlot?.(slot);}}
                        onKeyDown={event=>{if(canDrop && (event.key==='Enter' || event.key===' ')) {event.preventDefault();onAssignSlot?.(slot);}}}
                        onDrop={(event) => {
                          if(!canDrop)return;
                          event.preventDefault();
                          markAssignmentDrop();
                          onAssignSlot?.(slot);
                        }}
                        onDragOver={(event) => {
                          if(!canDrop)return;
                          event.preventDefault();
                          onDragOverRoomType(roomTargetKey);
                        }}
                        onDragLeave={onDragLeaveRoomType}
                        className={`${draggingUnitId && !canDrop ? 'opacity-50 cursor-not-allowed' : ''} flex min-h-20 flex-1 flex-col items-center justify-center rounded-xl border-2 border-dashed px-4 py-3 text-center transition-all ${
                          dragOverRoomTypeKey === roomTargetKey
                            ? canDrop
                              ? 'border-blue-500/60 bg-blue-500/15 text-blue-100'
                              : 'border-red-500/60 bg-red-500/10 text-red-200'
                            : 'border-[var(--ops-border-strong)] bg-[var(--ops-surface-overlay)] text-[var(--ops-assignment-text-body)]'
                        }`}
                      >
                        <div className="text-[11px] font-semibold">{slot.roomLabel || slot.roomNumber || `Zimmer ${slot.slotIndex}`}</div>
                        <div className="text-sm font-extrabold">
                          {draggingUnitId && !canDrop ? (slotValidation?.messages[0] ?? 'Verfügbarkeit wird geprüft …') : dragOverRoomTypeKey === roomTargetKey
                            ? 'Loslassen, um neue Zuweisung anzulegen'
                            : draggingUnitId ? 'Für ausgewählten Zeitraum zuweisen' : 'Physisch frei'}
                        </div>
                        {draggingUnitId && canDrop && slotValidation?.status === 'warning' && (
                          <p className="text-xs text-[var(--ops-warning)]">{slotValidation.messages[0]}</p>
                        )}
                        {dragOverRoomTypeKey !== roomTargetKey && (
                          <div className="mt-1 text-xs font-medium text-[var(--ops-assignment-text-muted)]">{draggingUnitId ? 'Hier ablegen oder zum Zuweisen klicken' : 'Offenen Aufenthalt hierher ziehen oder links zuweisen.'}</div>
                        )}
                      </div>
                    ) : null}
                      </div>;
                    })}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

function AthletesPanel({
  athletes,
  selectedAthleteId,
  onSelectAthlete,
}: {
  athletes: Athlete[];
  selectedAthleteId: string | null;
  onSelectAthlete: (athleteId: string) => void;
}) {
  const [search, setSearch] = useState('');
  const filtered = useMemo(() => {
    const query = search.trim().toLowerCase();
    return athletes.filter((athlete) => {
      const haystack = `${athlete.firstname} ${athlete.lastname} ${athlete.nationCode} ${athlete.discipline || ''}`.toLowerCase();
      return !query || haystack.includes(query);
    });
  }, [athletes, search]);

  return (
    <div className="flex h-full flex-col">
      <div className="border-b border-[var(--ops-border)] bg-[var(--ops-surface-raised)] px-4 py-3">
        <SearchInput value={search} onChange={setSearch} placeholder="Athleten suchen..." dark />
      </div>
      <div className="flex-1 overflow-auto">
        <table className="min-w-full text-sm">
          <thead className="sticky top-0 bg-[var(--ops-surface)]">
            <tr>
              {['Name', 'Nation', 'Disz.', 'Gender', 'Anr.', 'Abr.', 'Status'].map((heading) => (
                <th key={heading} className="px-3 py-2.5 text-left text-[9px] font-bold uppercase tracking-widest text-slate-600">
                  {heading}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--ops-divider)]">
            {filtered.map((athlete) => (
              <tr
                key={athlete.id}
                onClick={() => onSelectAthlete(athlete.id)}
                className={`cursor-pointer transition-colors ${selectedAthleteId === athlete.id ? 'bg-[var(--ops-tone-primary-surface)]' : 'hover:bg-[var(--ops-surface-raised)]'}`}
              >
                <td className="px-3 py-2.5 text-xs font-semibold text-[var(--ops-assignment-text-body)]">{athlete.firstname} {athlete.lastname}</td>
                <td className="px-3 py-2.5 text-xs text-[var(--ops-assignment-text-muted)]">{athlete.nationCode}</td>
                <td className="px-3 py-2.5 text-xs text-[var(--ops-assignment-text-muted)]">{competitionDisplayName(athlete.discipline) || '—'}</td>
                <td className="px-3 py-2.5 text-xs text-[var(--ops-assignment-text-muted)]">{listGender(athlete.gender)}</td>
                <td className="px-3 py-2.5 text-xs text-[var(--ops-assignment-text-muted)]">{athlete.arrivalDate || '—'}</td>
                <td className="px-3 py-2.5 text-xs text-[var(--ops-assignment-text-muted)]">{athlete.departureDate || '—'}</td>
                <td className="px-3 py-2.5 text-xs">
                  {athlete.assignment?.hasAssignment ? (
                    <span className="rounded-lg border border-emerald-800/50 bg-emerald-950/50 px-2 py-0.5 font-semibold text-emerald-400">Erledigt</span>
                  ) : (
                    <span className="rounded-lg border border-amber-800/40 bg-amber-950/40 px-2 py-0.5 font-semibold text-amber-400">Offen</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

type QuotaCard = {
  key: string;
  nationCode: string;
  discipline: string;
  gender: string;
  athletes: number;
  officialQuota: number;
  assignedOfficials: number;
  registeredOfficials: number;
  singleRoomOfficialBasis: number;
  singleRoomsRequested:number;
  officialsDeviation:number;
  singleRoomsPending: number;
  singleRoomAllocations: NonNullable<OfficialQuotaUsage['singleRoomAllocations']>;
  singleRoomsAllowed: number;
  singleRoomsUsed: number;
  quotaExemptSingleRooms: number;
  approvedExtraSingleRooms: number;
  requiredSingleRooms: number;
  implementedSingleRooms: number;
  remainingSingleRooms: number;
  openApprovals: number;
  approvedExceptions: number;
  quotaStatus: OfficialQuotaUsage['quotaStatus'];
  peopleTotal: number;
  peopleAssigned: number;
  accommodationPeopleRequired: number;
  accommodationPeopleFullyAssigned: number;
};

function buildQuotaCards(rows: OfficialQuotaUsage[]): QuotaCard[] {
  const cards = new Map<string, QuotaCard>();
  for (const row of rows) {
    const key = `${row.nationCode}::${row.discipline || '—'}::${row.gender}`;
    const current = cards.get(key) ?? {
      key,
      nationCode: row.nationCode,
      discipline: row.discipline || '—',
      gender: row.gender,
      athletes: 0,
      officialQuota: 0,
      assignedOfficials: 0,
      registeredOfficials: 0,
      singleRoomOfficialBasis: 0,
      singleRoomsRequested:0,
      officialsDeviation:0,
      singleRoomsPending: 0,
      singleRoomAllocations: [],
      singleRoomsAllowed: 0,
      singleRoomsUsed: 0,
      quotaExemptSingleRooms: 0,
      approvedExtraSingleRooms: 0,
      requiredSingleRooms: 0,
      implementedSingleRooms: 0,
      remainingSingleRooms: 0,
      openApprovals: 0,
      approvedExceptions: 0,
      quotaStatus: 'FULFILLED',
      peopleTotal: 0,
      peopleAssigned: 0,
      accommodationPeopleRequired:0,
      accommodationPeopleFullyAssigned:0,
    };
    current.athletes += row.expectedAthletes??row.athletesEntered;
    current.singleRoomsRequested += row.singleRoomsRequested??row.singleRoomsUsed;
    current.officialsDeviation += row.officialsDeviation??0;
    current.officialQuota += row.officialQuota;
    current.assignedOfficials += row.assignedOfficials;
    current.registeredOfficials += row.registeredOfficials ?? row.assignedOfficials;
    current.singleRoomOfficialBasis += row.singleRoomOfficialBasis ?? row.officialQuota;
    current.singleRoomsPending += row.singleRoomsPending ?? evaluateQuotaUsageRow(row).overflow;
    current.singleRoomAllocations.push(...(row.singleRoomAllocations || []));
    current.singleRoomsAllowed += row.singleRoomsAllowed;
    current.singleRoomsUsed += row.singleRoomsUsed;
    current.quotaExemptSingleRooms += row.quotaExemptSingleRooms || 0;
    current.approvedExtraSingleRooms += row.approvedExtraSingleRooms || 0;
    current.requiredSingleRooms += row.requiredSingleRooms || 0;
    current.implementedSingleRooms += row.implementedSingleRooms || 0;
    current.remainingSingleRooms += row.remainingSingleRooms || 0;
    current.openApprovals += row.openApprovals || 0;
    current.approvedExceptions += row.approvedExceptions || 0;
    current.peopleTotal += row.peopleTotal || 0;
    current.peopleAssigned += row.peopleAssigned || 0;
    current.accommodationPeopleRequired += row.accommodationPeopleRequired ?? row.peopleTotal ?? 0;
    current.accommodationPeopleFullyAssigned += row.accommodationPeopleFullyAssigned ?? row.peopleAssigned ?? 0;
    if (row.quotaStatus === 'DECISION_REQUIRED' || (row.quotaStatus === 'EXCEPTION_APPROVED' && current.quotaStatus === 'FULFILLED')) current.quotaStatus = row.quotaStatus;
    cards.set(key, current);
  }

  return [...cards.values()].sort((a, b) => a.nationCode.localeCompare(b.nationCode)
    || a.discipline.localeCompare(b.discipline) || a.gender.localeCompare(b.gender));
}

function quotaGenderLabel(gender: string) {
  if (gender === 'W' || gender === 'F') return 'Damen';
  if (gender === 'M') return 'Herren';
  return gender || '—';
}

function getQuotaState(card: QuotaCard) {
  const label = quotaStatusLabel(card);
  const warning = quotaRequiresAction(card) || card.singleRoomsPending > 0 || card.registeredOfficials > card.officialQuota;
  return { label, tone: warning ? 'warning' as const : 'success' as const, icon: warning ? AlertTriangle : CheckCircle2 };
}

function officialBasisTooltip(card: QuotaCard) {
  return `${card.registeredOfficials} Officials gemeldet; ${card.assignedOfficials} zugewiesen; maximal ${card.officialQuota} regulär zulässig. Aktuelle EZ-Berechnungsbasis: ${card.singleRoomOfficialBasis} (je Kontext: gemeldete anrechenbare Officials, begrenzt auf die operative Obergrenze).`;
}

export function QuotasPanel({
  unallocated=[], rows, allUnits, assignedUnits, onSelect,
  filterNation, onFilterNation, filterDiscipline, onFilterDiscipline,
  filterGender, onFilterGender, nationOptions, disciplineOptions, genderOptions, refreshing,
}: {
  rows: OfficialQuotaUsage[];
  unallocated?: UnallocatedSingleRoom[];
  allUnits: RoomBookingUnit[];
  assignedUnits: RoomBookingUnit[];
  onSelect: (key: string) => void;
  filterNation: string;
  onFilterNation: (value: string) => void;
  filterDiscipline: string;
  onFilterDiscipline: (value: string) => void;
  filterGender: string;
  onFilterGender: (value: string) => void;
  nationOptions: string[];
  disciplineOptions: string[];
  genderOptions: string[];
  refreshing: boolean;
}) {
  const cards = buildQuotaCards(rows);
  const issues = cards.filter(quotaRequiresAction).length;
  const officialsOver = cards.filter(exceedsOfficialsLimit).length;
  return (
    <div className="h-full overflow-auto bg-[var(--ops-background)] p-5 lg:p-6" aria-busy={refreshing}>
      <div className="mb-6 flex flex-col gap-4 border-b border-[var(--ops-divider)] pb-5 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <div className="mb-2 flex items-center gap-2 text-[10px] font-bold uppercase tracking-[0.2em] text-[var(--ops-primary)]"><Flag className="h-3.5 w-3.5" /> Live-Regelzentrale</div>
          <h2 className="text-xl font-bold text-[var(--ops-text)]">Quoten nach Nation, Disziplin &amp; Gender</h2>
          <p className="mt-1 flex items-center gap-2 text-sm text-[var(--ops-text-muted)]">Regelverstöße, Freigaben und Dispositionsstand auf einen Blick. {refreshing && <span className="flex items-center gap-1 text-[var(--ops-assignment-text-accent)]" role="status" aria-live="polite"><RefreshCw className="h-3.5 w-3.5 animate-spin" /> wird aktualisiert</span>}</p>
        </div>
        <div className="flex gap-2">
          <SummaryPill label="Kombinationen" value={cards.length} />
          <SummaryPill label="Officials-Limit überschritten" value={officialsOver} warning={officialsOver > 0} />
          <SummaryPill label="Kontexte mit offener EZ-Entscheidung" value={issues} warning={issues > 0} />
        </div>
      </div>
      <div className="mb-5 rounded-xl border border-[var(--ops-border)] bg-[var(--ops-surface-raised)] p-4">
        <div className="mb-3 text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--ops-text-muted)]">Quotengruppen filtern</div>
        <div className="grid gap-2 sm:grid-cols-3">
          <DarkSelect value={filterNation} onChange={onFilterNation} options={nationOptions} placeholder="Alle Nationen" />
          <DarkSelect value={filterDiscipline} onChange={onFilterDiscipline} options={disciplineOptions} placeholder="Alle Disziplinen" labelMap={Object.fromEntries(disciplineOptions.map(value => [value, disciplineDisplayName(value)]))} />
          <DarkSelect value={filterGender} onChange={onFilterGender} options={genderOptions} placeholder="Alle Gender" labelMap={{ M: 'Herren', F: 'Damen' }} />
        </div>
      </div>
      {unallocated.length>0&&<section aria-label="EZ ohne Quotenkontext" className="mb-5 rounded-xl border border-[var(--ops-warning)] bg-[var(--ops-surface-raised)] p-4 text-sm">
        <h3 className="font-bold text-[var(--ops-warning)]">{unallocated.length} offene EZ-Klärungsfälle ohne Quotenkontext</h3>
        <p className="mt-1 text-xs text-[var(--ops-text-muted)]">Personenbezogen; unabhängig von Event-Group- und Genderfiltern. Der Nationenfilter gilt weiterhin.</p>
        <ul className="mt-2 space-y-2">{unallocated.map(person=><li key={person.personId}><strong>{person.name}</strong> · {person.nationCode} · Person {person.personId}<span className="block text-[var(--ops-text-muted)]">{person.reason}</span></li>)}</ul>
      </section>}
      <div className="grid gap-4 xl:grid-cols-2 2xl:grid-cols-3">
        {cards.map((card) => {
          const state = getQuotaState(card);
          const StateIcon = state.icon;
          const officialsOver = card.registeredOfficials > card.officialQuota;
          const singlesOver = evaluateQuotaUsageRow(card).hasViolation;
          const dispatchPct = card.accommodationPeopleRequired > 0 ? Math.round(card.accommodationPeopleFullyAssigned / card.accommodationPeopleRequired * 100) : 0;

          return (
            <button key={card.key} onClick={() => onSelect(card.key)} className="group overflow-hidden rounded-[var(--ops-radius-xl)] border border-[var(--ops-border)] bg-[var(--ops-surface-raised)] text-left shadow-[var(--ops-shadow-xs)] transition-all hover:-translate-y-0.5 hover:border-[var(--ops-border-strong)] hover:shadow-[var(--ops-shadow-sm)] focus-visible:shadow-[var(--ops-focus-ring)]">
              <div className={`h-1 ${state.tone === 'success' ? 'bg-[var(--ops-success)]' : state.tone === 'warning' ? 'bg-[var(--ops-warning)]' : 'bg-[var(--ops-error)]'}`} />
              <div className="p-5">
                <div className="mb-5 flex items-start justify-between gap-4">
                  <div className="flex items-center gap-3">
                    <div className="flex h-11 min-w-11 items-center justify-center rounded-xl border border-[var(--ops-border)] bg-[var(--ops-surface-elevated)] font-mono text-sm font-extrabold text-[var(--ops-assignment-text-bright)]">{card.nationCode}</div>
                    <div><div className="font-bold text-[var(--ops-assignment-text-bright)]">{card.nationCode} · {competitionDisplayName(card.discipline)} · {quotaGenderLabel(card.gender)}</div><div className="mt-1 text-xs text-[var(--ops-text-muted)]">Quotengruppe</div></div>
                  </div>
                  <StatusPill tone={state.tone} icon={<StateIcon className="h-3.5 w-3.5" />} label={state.label} />
                </div>

                <div className="space-y-3">
                 <div><h4 className="mb-1 text-xs font-semibold">Officials</h4><div className="grid grid-cols-3 gap-2"><KpiBlock label="Limit" value={String(card.officialQuota)}/><KpiBlock label="Gemeldet" value={String(card.registeredOfficials)}/><KpiBlock label="Überschreitung" value={card.officialsDeviation?`+${card.officialsDeviation}`:'0'} warning={officialsOver}/></div></div>
                 <div><h4 className="mb-1 text-xs font-semibold">Tatsächliche EZ-Belegung · Personen</h4><div className="grid grid-cols-3 gap-2"><KpiBlock label="Erlaubt" value={String(card.singleRoomsAllowed)}/><KpiBlock label="Belegt" value={String(card.singleRoomsRequested)}/><KpiBlock label="Offene Entscheidungen" value={card.singleRoomsPending?`+${card.singleRoomsPending}`:'0'} warning={singlesOver}/></div></div>
                </div>
                <p className="mt-2 text-xs text-[var(--ops-text-muted)]">{card.athletes} für Unterkunft eingeplant · Genehmigungen und Ausnahmen in den Details</p>
                <div className="mt-4 flex items-center justify-between border-t border-[var(--ops-divider)] pt-4 text-xs"><span className="text-[var(--ops-text-muted)]">{card.accommodationPeopleRequired ? `${dispatchPct}% disponiert` : 'Kein Unterkunftsbedarf'}</span><span className="flex items-center gap-1 font-semibold text-[var(--ops-primary)]">Details öffnen <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-1" /></span></div>
              </div>
            </button>
          );
        })}

        {!cards.length && !unallocated.length && (
          <div className="col-span-full py-20 text-center text-sm text-[var(--ops-text-muted)]">Keine Quoten verfügbar</div>
        )}
      </div>
    </div>
  );
}

function SummaryPill({ label, value, warning = false }: { label: string; value: number; warning?: boolean }) {
  return <div className="rounded-xl border border-[var(--ops-border)] bg-[var(--ops-surface-raised)] px-3.5 py-2"><span className="text-[10px] uppercase tracking-wider text-[var(--ops-text-muted)]">{label}</span><span className={`ml-2 font-mono font-bold ${warning ? 'text-[var(--ops-warning)]' : 'text-[var(--ops-assignment-text-bright)]'}`}>{value}</span></div>;
}

function StatusPill({ tone, label, icon }: { tone: 'success' | 'warning' | 'error'; label: string; icon: ReactNode }) {
  const classes = tone === 'success' ? 'border-[var(--ops-tone-success-border)] bg-[var(--ops-tone-success-surface)] text-[var(--ops-success)]' : tone === 'warning' ? 'border-[var(--ops-tone-warning-border)] bg-[var(--ops-tone-warning-surface)] text-[var(--ops-warning)]' : 'border-[var(--ops-tone-error-border)] bg-[var(--ops-tone-error-surface)] text-[var(--ops-error)]';
  return <span className={`flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-1 text-[10px] font-bold ${classes}`}>{icon}{label}</span>;
}

function KpiBlock({ label, value, warning = false, title }: { label: string; value: string; warning?: boolean; title?: string }) {
  return <div title={title} className="rounded-xl border border-[var(--ops-divider)] bg-[var(--ops-surface-elevated)] p-3"><div className="text-[9px] font-bold uppercase tracking-wider text-[var(--ops-text-muted)]">{label}</div><div className={`mt-1.5 font-mono text-lg font-bold ${warning ? 'text-[var(--ops-warning)]' : 'text-[var(--ops-assignment-text-bright)]'}`}>{value}</div></div>;
}

function QuotaProgress({ label, current, max, warning = false }: { label: string; current: number; max: number; warning?: boolean }) {
  const pct = max > 0 ? Math.round(current / max * 100) : 0;
  return <div><div className="mb-1.5 flex justify-between text-[10px]"><span className="text-[var(--ops-text-muted)]">{label}</span><span className={`font-mono ${warning ? 'text-[var(--ops-warning)]' : 'text-[var(--ops-text-subtle)]'}`}>{current} / {max}</span></div><div className="h-1.5 overflow-hidden rounded-full bg-[var(--ops-surface-elevated)]"><div className={`h-full rounded-full ${warning ? 'bg-[var(--ops-warning)]' : 'bg-[var(--ops-primary-emphasis)]'}`} style={{ width: `${Math.min(pct, 100)}%` }} /></div></div>;
}

function ApprovalInfo({ label, value, warning = false }: { label: string; value: string; warning?: boolean }) {
  return <div><div className="mb-1 text-[9px] uppercase tracking-wider text-[var(--ops-text-muted)]">{label}</div><div className={`font-mono font-semibold ${warning ? 'text-[var(--ops-warning)]' : 'text-[var(--ops-text-subtle)]'}`}>{value}</div></div>;
}

type SingleRoomControlPerson = {
  athleteId: string;
  name: string;
  decisionId?: string | null;
  additionalCost: boolean;
  allocationStatus?: PersonQuotaEvaluation['allocationStatus'];
  countsAsSingle: boolean;
  status: SingleRoomStatus;
  approvalApplicable?: boolean;
  exemptReason?: SingleRoomQuotaExemptReason;
};

function buildSingleRoomControlPeople(card: QuotaCard, allUnits: RoomBookingUnit[], hotels: AssignmentGridHotel[], singleRoomEvaluations: Map<string, PersonQuotaEvaluation>): SingleRoomControlPerson[] {
  const singleRoomPersonIds = new Set(quotaAssignmentsFromPlanning(hotels).filter(person => person.countsAsSingle).map(person => person.personId));

  const people = new Map<string, SingleRoomControlPerson>();
  allUnits.forEach((unit) => unit.occupants.forEach((occupant) => {
    if (!matchesQuotaAllowanceContext(occupant, card)) return;

    if (!singleRoomEvaluations.has(occupant.athleteId) && occupant.single_room_status !== 'APPROVED_EXTRA') return;
    people.set(occupant.athleteId, {
      athleteId: occupant.athleteId,
      name: occupant.name,
      decisionId: occupant.single_room_decision_id,
      additionalCost: Boolean(singleRoomEvaluations.get(occupant.athleteId)?.additionalCost),
      allocationStatus: singleRoomEvaluations.get(occupant.athleteId)?.allocationStatus,
      countsAsSingle: singleRoomPersonIds.has(occupant.athleteId),
      status: occupant.single_room_status,
      approvalApplicable: occupant.approvedQuotaContexts !== undefined ? occupant.approvedQuotaContexts.length > 0 : undefined,
      exemptReason: occupant.singleRoomQuotaExemptReason,
    });
  }));
  return [...people.values()].sort((a, b) => a.name.localeCompare(b.name, 'de'));
}

function QuotaDetail({ quotaKey, rows, allUnits, assignedUnits, hotels, onShowDecision }: {
  quotaKey: string;
  rows: OfficialQuotaUsage[];
  allUnits: RoomBookingUnit[];
  assignedUnits: RoomBookingUnit[];
  hotels: AssignmentGridHotel[];
  onShowDecision: (decisionId: string) => void;
}) {
  const card = buildQuotaCards(rows).find((candidate) => candidate.key === quotaKey);
  if (!card) return <EmptyCenter text="Quote nicht mehr verfügbar." />;
  const state = getQuotaState(card);
  const StateIcon = state.icon;
  const officialsOver = card.registeredOfficials > card.officialQuota;
  const quotaEvaluation = evaluateQuotaUsageRow(card);
  const singlesOver = quotaEvaluation.hasViolation;
  const evaluatedGroup = evaluateAllQuotaGroups(rows, quotaAssignmentsFromPlanning(hotels))
    .find(group => group.key === quotaUsageKey(card.nationCode, card.discipline, card.gender));
  // Per-group applicability comes from the backend; status alone is not evidence.
  const singleRoomEvaluations = new Map(evaluatedGroup?.people.map(person => [person.personId, person] as const) || []);
  const controlPeople = buildSingleRoomControlPeople(card, allUnits, hotels, singleRoomEvaluations);
  const historicalPeople = controlPeople.filter(person => person.status === 'APPROVED_EXTRA' && !person.countsAsSingle);
  const additionalCostPeople = controlPeople.filter(person => person.additionalCost);
  const exemptPeople = controlPeople.filter(person => person.allocationStatus === 'EXEMPT');
  const withinQuotaPeople = controlPeople.filter(person => person.allocationStatus === 'COVERED');
  const pendingPeople = controlPeople.filter(person => person.allocationStatus === 'PENDING');
  const sharedDecisionId = additionalCostPeople.find(person => person.decisionId)?.decisionId
    ?? controlPeople.find(person => person.decisionId)?.decisionId;

  return <div className="flex h-full flex-col">
    <header className="border-b border-[var(--ops-divider)] bg-[var(--ops-surface)] px-6 py-5 pr-16">
      <div className="flex items-start justify-between gap-4">
        <div className="flex items-center gap-3"><div className="flex h-12 min-w-12 items-center justify-center rounded-xl border border-[var(--ops-border)] bg-[var(--ops-surface-elevated)] font-mono text-sm font-extrabold text-[var(--ops-assignment-text-bright)]">{card.nationCode}</div><div><div className="text-lg font-bold text-[var(--ops-assignment-text-bright)]">{card.nationCode} · {competitionDisplayName(card.discipline)} · {quotaGenderLabel(card.gender)}</div><div className="mt-1 text-xs text-[var(--ops-text-muted)]">Quoten- und Regelstatus</div></div></div>
        <StatusPill tone={state.tone} icon={<StateIcon className="h-3.5 w-3.5" />} label={state.label} />
      </div>
    </header>
    <div className="flex-1 space-y-4 overflow-auto p-6">
      <DetailSection icon={<Eye className="h-4 w-4" />} title="Übersicht">
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-6"><KpiBlock label="Athleten eingeplant" value={`${card.athletes}`} /><KpiBlock label="Officials gemeldet / Limit" value={`${card.registeredOfficials} / ${card.officialQuota}`} warning={officialsOver} title={officialBasisTooltip(card)} /><KpiBlock label="EZ belegt · quotenrelevant / Limit" value={`${card.singleRoomsRequested} · ${card.singleRoomsUsed} / ${card.singleRoomsAllowed}`} warning={singlesOver} /><KpiBlock label="EZ-Ausnahmen" value={`${card.quotaExemptSingleRooms ?? 0}`} /><KpiBlock label="Genehmigte EZ-Mehrpreise" value={`${additionalCostPeople.length}`} warning={additionalCostPeople.length > 0} /><KpiBlock label="Disposition" value={card.accommodationPeopleRequired ? `${card.accommodationPeopleFullyAssigned} / ${card.accommodationPeopleRequired}` : 'Kein Unterkunftsbedarf'} /></div>
      </DetailSection>
      <QuotaPersonGroups row={rows.find(row=>row.nationCode===card.nationCode && row.discipline===card.discipline && row.gender===card.gender)}/>
      <DetailSection icon={<Bed className="h-4 w-4" />} title="Einzelzimmerentscheidungen">
        {controlPeople.length ? <div className="space-y-3">
          <div className="grid gap-3 md:grid-cols-2">
            <SingleRoomDecisionGroup title="Mehrpreis genehmigt" people={additionalCostPeople} />
            <SingleRoomDecisionGroup title="Innerhalb der Quote" people={withinQuotaPeople} />
            <SingleRoomDecisionGroup title="Genehmigung erforderlich" people={pendingPeople} />
            <SingleRoomDecisionGroup title="Kostenfreie Ausnahme" people={exemptPeople} />
          </div>
          {historicalPeople.map(person => <div key={person.athleteId} className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--ops-divider)] pt-2 text-xs">
            <span>{person.name}</span><SingleRoomAssignmentBadges status={person.status} countsAsSingle={person.countsAsSingle} exemptReason={person.exemptReason} approvalApplicable={person.approvalApplicable} />
            {person.decisionId && <button onClick={() => onShowDecision(person.decisionId!)} className="font-semibold text-[var(--ops-primary)]">Entscheidung anzeigen</button>}
          </div>)}
          <div className="flex justify-end border-t border-[var(--ops-divider)] pt-3">
            <OpsButton disabled={!sharedDecisionId} title={!sharedDecisionId ? 'Für diese Quotengruppe ist keine Importentscheidung hinterlegt.' : undefined} onClick={() => sharedDecisionId && onShowDecision(sharedDecisionId)}>Entscheidung anzeigen</OpsButton>
          </div>
        </div> : <p className="text-sm text-[var(--ops-text-muted)]">Keine Personen mit Einzelzimmeranspruch in dieser Quotengruppe.</p>}
      </DetailSection>
    </div>
  </div>;
}

function SingleRoomDecisionGroup({ title, people }: { title: string; people: SingleRoomControlPerson[] }) {
  return <section className="overflow-hidden rounded-xl border border-[var(--ops-border)] bg-[var(--ops-surface-elevated)]">
    <header className="flex items-center justify-between gap-3 border-b border-[var(--ops-divider)] px-3 py-2.5">
      <div><h4 className="text-sm font-extrabold text-[var(--ops-assignment-text-bright)]">{title}</h4><p className="mt-0.5 text-xs text-[var(--ops-text-muted)]">{people.length} {people.length === 1 ? 'Person' : 'Personen'}</p></div>
    </header>
    {people.length ? <ul className="divide-y divide-[var(--ops-divider)]">{people.map(person => <li key={person.athleteId} className="flex items-center justify-between gap-2 px-3 py-2.5 text-sm font-semibold text-[var(--ops-assignment-text-bright)]"><span>{person.name}</span><SingleRoomAssignmentBadges status={person.status} countsAsSingle={person.countsAsSingle} exemptReason={person.exemptReason} activeSurcharge={person.additionalCost} allocationStatus={person.allocationStatus} approvalApplicable={person.approvalApplicable}/></li>)}</ul> : <p className="px-3 py-4 text-sm text-[var(--ops-text-muted)]">Keine Personen</p>}
  </section>;
}

function DetailSection({ icon, title, children }: { icon: ReactNode; title: string; children: ReactNode }) {
  return <section className="rounded-xl border border-[var(--ops-border)] bg-[var(--ops-surface)] p-3"><h3 className="mb-2 flex items-center gap-2 text-[11px] font-bold uppercase tracking-wider text-[var(--ops-primary)]">{icon}{title}</h3>{children}</section>;
}

function LegacyBedroomAssignment({booking, slot, onAssigned}: {
  booking: AssignmentGridBooking;
  slot: AssignmentSlot;
  onAssigned: (booking: import('../types').RoomBooking) => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [bedroom, setBedroom] = useState('');
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState('');
  const layout = slot.apartmentLayout;
  if (!layout || !slot.inventoryId || !slot.roomNumber) return null;
  const capacity = layout.bedrooms[Number(bedroom) - 1];
  const canShare = !booking.countsAsSingle || booking.occupants.length === 1;

  async function save() {
    if (!slot.inventoryId || !slot.roomNumber || !canShare || !capacity || capacity < booking.occupants.length) return;
    setSaving(true);
    setError('');
    try {
      const updated = await api.resolveLegacyBedroom(booking.bookingId, {
        inventoryId: slot.inventoryId, roomNumber: slot.roomNumber, bedroomIndex: Number(bedroom),
        expected: {
          checkInDate: booking.checkInDate ?? null, checkOutDate: booking.checkOutDate ?? null,
          roomNumber: booking.sourceRoomNumber === undefined ? booking.roomNumber ?? null : booking.sourceRoomNumber,
          countsAsSingle: Boolean(booking.countsAsSingle),
          athleteIds: booking.occupants.map(person=>person.athleteId).sort(),
        },
      });
      setSaved(true);
      try { await onAssigned(updated); }
      catch { setError('Schlafraum gespeichert. Bitte Ansicht neu laden.'); }
    } catch (error) {
      setError(extractErrorMessage(error, 'Der Schlafraum konnte nicht zugeordnet werden.'));
    } finally {
      setSaving(false);
    }
  }

  if (!open) return <OpsButton onClick={()=>setOpen(true)}>Schlafraum zuordnen</OpsButton>;
  return <div className="my-2 space-y-2 rounded border border-[var(--ops-border)] p-3 text-sm">
    <p className="font-semibold">{slot.hotelName} · Apartment {slot.slotIndex} · {intervalLabel({
      checkInDate:booking.checkInDate ?? null, checkOutDate:booking.checkOutDate ?? null,
    })}</p>
    <p>{booking.occupants.map(person=>person.name).join(' / ')} · {booking.countsAsSingle ? 'EZ-Nutzung' : 'Ohne EZ-Nutzung'}</p>
    <label className="block">Zielschlafraum
      <select className="ml-2 rounded border p-1" value={bedroom} onChange={event=>setBedroom(event.target.value)} disabled={saving || saved}>
        <option value="">Schlafraum wählen</option>
        {layout.bedrooms.map((beds,index)=><option value={index+1} key={index}>
          Schlafraum {index+1} · {beds} {beds===1 ? 'Schlafplatz' : 'Schlafplätze'}
        </option>)}
      </select>
    </label>
    {!canShare ? <p role="status">Mehrere Personen mit hinterlegter EZ-Nutzung. Bitte Belegung fachlich klären.</p>
      : (capacity && capacity < booking.occupants.length || Math.max(...layout.bedrooms) < booking.occupants.length)
        ? <p role="status">Dieser Schlafraum reicht für die Personen nicht aus. Die Bestandsbuchung muss separat geprüft werden.</p> : null}
    {error && <p role="alert" className="text-[var(--ops-error)]">{error}</p>}
    <OpsButton onClick={()=>void save()} disabled={saving || saved || !bedroom || !booking.occupants.length
      || !canShare || capacity < booking.occupants.length}>Zuordnung bestätigen</OpsButton>
    <OpsButton onClick={()=>setOpen(false)} disabled={saving}>Abbrechen</OpsButton>
  </div>;
}

function DetailPanel({
  singleRoomEvaluations,
  quotaReason,
  selectedUnit,
  selectedBookingContext,
  selectedAssignedUnit,
  hotels,
  onUnassignBooking,
  onUnassignOccupant,
  onMarkBookingAsSingle,
  onBedroomAssigned,
  pendingAction,
  onAcknowledgeImportChanges,
  onShowDecision,
}: {
  singleRoomEvaluations: Map<string, PersonQuotaEvaluation>;
  quotaReason?:string;
  selectedUnit: RoomBookingUnit | null;
  selectedBookingContext: { booking: AssignmentGridBooking; slot: AssignmentSlot; hotel: AssignmentGridHotel } | null;
  selectedAssignedUnit: RoomBookingUnit | null;
  hotels: AssignmentGridHotel[];
  onUnassignBooking: (bookingId: string) => void;
  onUnassignOccupant: (bookingId: string, athleteId: string) => void;
  onBedroomAssigned: (booking: import('../types').RoomBooking) => Promise<void>;
  onMarkBookingAsSingle: (bookingId: string, countsAsSingle: boolean) => void;
  pendingAction: PendingAssignmentAction | null;
  onAcknowledgeImportChanges: (unit: { occupants: AssignmentChangeSubject[] }) => void;
  onShowDecision: (decisionId: string) => void;
}) {
  const permissions=usePermissions();
  if (!selectedUnit && !selectedBookingContext) {
    return (
      <div className="flex h-full flex-col items-center justify-center px-6 text-center">
        <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-2xl border border-[var(--ops-border)] bg-[var(--ops-surface-elevated)] text-[var(--ops-assignment-text-faint)]">
          <Eye className="h-5 w-5" />
        </div>
        <div className="text-lg font-semibold text-[var(--ops-assignment-text-body)]">Nichts ausgewählt</div>
        <div className="mt-2 text-sm text-[var(--ops-assignment-text-faint)]">Wähle eine Buchung oder eine Einheit aus</div>
        <div className="mt-6 rounded-2xl border border-dashed border-[var(--ops-border)] px-6 py-4 text-sm text-[var(--ops-assignment-text-faint)]">
          Ziehe eine Einheit aus der Warteschlange auf freie Zimmerbereiche
        </div>
      </div>
    );
  }

  if (selectedBookingContext) {
    const { booking, hotel, slot } = selectedBookingContext;
    const pendingOccupants = booking.occupants.filter(occupant => occupant.hasPendingReview);
    return (
      <div className="space-y-3 p-4" aria-busy={pendingAction?.bookingId === booking.bookingId}>
        {pendingOccupants.length > 0 && <DetailSection icon={<AlertTriangle className="h-4 w-4" />} title="Disposition prüfen">
          <p className="text-xs font-semibold text-[var(--ops-tone-warning-text)]">Importdaten weichen von der aktuellen Zimmerzuweisung ab.</p>
          <button onClick={() => onAcknowledgeImportChanges(booking)} className="mt-3 w-full rounded-lg bg-amber-400 px-3 py-2 text-xs font-bold text-slate-950">Disposition bestätigen</button>
        </DetailSection>}
        <DetailSection icon={<Users className="h-4 w-4" />} title="Personen">
          <div className="space-y-2">
            {booking.occupants.map((occupant) => (
              <OccupantCard
                key={occupant.athleteId}
                person={occupant}
                status={occupant.hasPendingReview ? 'review' : 'assigned'}
                fallbackArrival={booking.checkInDate}
                fallbackDeparture={booking.checkOutDate}
                footer={<><div className="flex items-start justify-between gap-2">
                  <div><SingleRoomAssignmentBadges status={occupant.single_room_status} countsAsSingle={booking.countsAsSingle} exemptReason={occupant.singleRoomQuotaExemptReason} activeSurcharge={booking.countsAsSingle && Boolean(singleRoomEvaluations.get(occupant.athleteId)?.additionalCost)} allocationStatus={singleRoomEvaluations.get(occupant.athleteId)?.allocationStatus} approvalApplicable={occupant.approvedQuotaContexts !== undefined ? occupant.approvedQuotaContexts.length > 0 : undefined} /><SingleRoomDecisionCard nation={occupant.nationCode} status={occupant.single_room_status} decisionId={occupant.single_room_decision_id} onShowDecision={onShowDecision} /></div>
                  {booking.occupants.length > 1 && (
                    <button
                      disabled={pendingAction?.bookingId === booking.bookingId}
                      onClick={() => onUnassignOccupant(booking.bookingId, occupant.athleteId)}
                      className="rounded-lg border border-[var(--ops-tone-warning-border)] bg-[var(--ops-tone-warning-surface)] px-2 py-1 text-[10px] font-semibold text-[var(--ops-tone-warning-text)] hover:bg-[var(--ops-tone-warning-hover)] disabled:border-[var(--ops-tone-warning-disabled-border)] disabled:bg-[var(--ops-tone-warning-disabled-surface)] disabled:text-[var(--ops-tone-warning-disabled-text)]"
                    >
                      {pendingAction?.athleteIds?.includes(occupant.athleteId) ? <><RefreshCw className="mr-1 inline h-3 w-3 animate-spin" /> Loading</> : 'Nur diese Person'}
                    </button>
                  )}
                </div>{occupant.hasPendingReview && <PendingChanges changes={occupant.importChangeDetails} compact className="mt-1.5" />}</>}
              />
            ))}
          </div>
        </DetailSection>
        <DetailSection icon={<Building2 className="h-4 w-4" />} title="Hotel">
          <div className="rounded-xl border border-[var(--ops-border)] bg-[var(--ops-surface-elevated)] p-3">
            <div className="flex items-start justify-between gap-4">
              <div className="min-w-0">
                <div className="truncate text-sm font-bold text-[var(--ops-text)]">{hotel.hotelName}</div>
                <div className="mt-1 text-xs text-[var(--ops-text-muted)]">{hotel.location || '—'}</div>
              </div>
              <div className="shrink-0 text-right">
                <div className="text-xs font-bold text-[var(--ops-text)]">{slot.roomLabel || slot.roomNumber || `Zimmer ${String(slot.slotIndex).padStart(2, '0')}`}</div>
                <div className="mt-1 text-[10px] font-semibold text-[var(--ops-text-muted)]">{slot.roomTypeName} · {booking.occupants.length} / {booking.capacity || 0} belegt</div>
              </div>
            </div>
            <div className="mt-3 flex items-center justify-between gap-3 border-t border-[var(--ops-divider)] pt-2 text-[10px]">
              <span className="font-semibold text-[var(--ops-text-muted)]">Hotelkontingent</span>
              <span className="font-mono font-bold text-[var(--ops-text)]">{formatShortDate(slot.dateCoverage.availableFrom)} – {formatShortDate(slot.dateCoverage.availableUntil)}</span>
            </div>
            {(visibleAssignmentComment(hotel.comment) || contingentComments(hotel,slot.roomTypeId,slot.inventoryId).length>0) && <div className="mt-2 grid gap-2 border-t border-[var(--ops-divider)] pt-2"><AssignmentComment label="Hotelkommentar" comment={hotel.comment}/>{contingentComments(hotel,slot.roomTypeId,slot.inventoryId).map(item=><AssignmentComment key={item.id} label={`Kontingentkommentar · ${formatShortDate(item.availableFrom)} – ${formatShortDate(item.availableUntil)}`} comment={item.comment}/>)}</div>}
            <ContingentConflict arrival={booking.checkInDate} departure={booking.checkOutDate} availableFrom={slot.dateCoverage.availableFrom} availableUntil={slot.dateCoverage.availableUntil}/>
          </div>
        </DetailSection>
        <DetailSection icon={<Bed className="h-4 w-4" />} title="Quotenbewertung">
          {booking.bedroomIndex && <p className="mb-2 text-sm text-[var(--ops-text-muted)]">
            {booking.occupants.length === 1 ? 'Physische Einzelbelegung' : 'Physische Doppelbelegung'}.
            Die FIS-EZ-Berechtigung wird separat geprüft.
          </p>}
          {(booking.capacity === 2 && booking.occupants.length === 1) ?
            <EzQuotaControl checked={Boolean(booking.countsAsSingle)} disabled={!permissions.canManageAssignments || pendingAction?.bookingId===booking.bookingId}
              onChange={checked=>onMarkBookingAsSingle(booking.bookingId,checked)} reason={quotaReason}/>
            : <p className="text-sm">{booking.countsAsSingle ? 'Als EZ gewertet' : 'Keine EZ-Wertung'}{quotaReason && ` · ${quotaReason}`}</p>}
        </DetailSection>
        <DetailSection icon={<Trash2 className="h-4 w-4" />} title="Aktionen">
          {permissions.canManageAssignments && !booking.bedroomIndex && slot.apartmentLayout &&
            <LegacyBedroomAssignment key={booking.bookingId} booking={booking} slot={slot} onAssigned={onBedroomAssigned}/>}

          <button
            disabled={pendingAction?.bookingId === booking.bookingId}
            onClick={() => onUnassignBooking(booking.bookingId)}
            className="mt-3 flex w-full items-center justify-center gap-2 rounded-xl border border-red-800/50 bg-red-950/30 py-2.5 text-xs font-semibold text-red-400 transition-colors hover:bg-red-950/50"
          >
            {pendingAction?.kind === 'unassign' && pendingAction.bookingId === booking.bookingId ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Trash2 className="h-3.5 w-3.5" />}
            {pendingAction?.kind === 'unassign' && pendingAction.bookingId === booking.bookingId ? 'Ausbuchen läuft...' : 'Zimmerzuweisung für alle Personen entfernen'}
          </button>
        </DetailSection>
        <ActivitySummaryCard entityType="assignments" entityId={booking.bookingId} />
      </div>
    );
  }

  if (!selectedUnit) return null;

  const pendingChanges = Array.from(new Set(selectedUnit.occupants.filter((occ) => occ.hasPendingReview).flatMap((occ) => occ.importChangeTypes)));
  const assignedHotel = hotels.find(hotel => hotel.hotelId === (selectedAssignedUnit?.assignedHotelId || selectedUnit.assignedHotelId));
  const bookingId = selectedAssignedUnit?.assignedBookingId ?? selectedUnit.assignedBookingId;
  const assignedSlot = assignedHotel?.slots.find(slot => slot.bookings.some(booking => booking.bookingId === bookingId));
  const {availableFrom, availableUntil} = assignedSlot?.dateCoverage ?? {};


  return (
    <div className="flex h-full flex-col overflow-y-auto">
      {pendingChanges.length > 0 && (
        <div className="m-4 mb-0 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-amber-100">
          <div className="text-xs font-bold">Importänderungen</div>
          <button onClick={() => onAcknowledgeImportChanges(selectedUnit)} className="mt-3 w-full rounded-lg bg-amber-400 px-3 py-2 text-xs font-bold text-slate-950">Keine Änderung notwendig · geprüft speichern</button>
        </div>
      )}
      {selectedUnit.assignmentWarnings.length > 0 && <div className="mx-4 mt-4 space-y-2">{selectedUnit.assignmentWarnings.map(warning => <div key={`${warning.code}-${warning.message}`} className={`flex items-start gap-2 rounded-xl border p-3 text-xs font-bold ${warning.level === 'error' ? 'border-[var(--ops-tone-error-border)] bg-[var(--ops-tone-error-surface)] text-[var(--ops-error)]' : 'border-[var(--ops-tone-warning-border)] bg-[var(--ops-tone-warning-surface)] text-[var(--ops-tone-warning-text)]'}`}><AlertTriangle className="h-4 w-4 shrink-0"/>{warning.message}</div>)}</div>}
      <div className="border-b border-[var(--ops-divider)] px-4 py-4">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-400/15 text-sm font-bold text-[var(--ops-assignment-text-accent)]">
            {selectedUnit.nationCode}
          </div>
          <div>
            <div className="text-[10px] font-bold uppercase tracking-[0.18em] text-[var(--ops-assignment-text-faint)]">Einheitsdetail</div>
            <div className="mt-2 text-sm font-bold text-[var(--ops-assignment-text-strong)]">
              {selectedUnit.occupants.map((occ) => `${occ.firstname} ${occ.lastname}`).join(' / ')}
            </div>
            <div className="mt-1 text-[10px] font-mono text-[var(--ops-assignment-text-muted)]">
              {selectedUnit.roomTypeLabel} · {selectedUnit.checkInDate || '—'} → {selectedUnit.checkOutDate || '—'}
            </div>
          </div>
        </div>
      </div>

      <div className="border-b border-[var(--ops-divider)] px-4 py-4">
        <div className="rounded-xl border border-[var(--ops-tone-warning-border)] bg-[var(--ops-tone-warning-surface)]/40 p-3">
          <div className="grid grid-cols-2 gap-3 text-xs">
            <div><div className="text-[9px] font-bold uppercase tracking-wide text-[var(--ops-text-muted)]">Hotel</div><div className="mt-1 font-bold text-[var(--ops-text)]">{assignedHotel?.hotelName || 'Noch nicht zugewiesen'}</div></div>
            <div><div className="text-[9px] font-bold uppercase tracking-wide text-[var(--ops-text-muted)]">Hotelkontingent</div><div className="mt-1 font-mono font-bold text-[var(--ops-text)]">{availableFrom && availableUntil ? `${formatShortDate(availableFrom)} – ${formatShortDate(availableUntil)}` : 'Kein Kontingentbezug'}</div></div>
          </div>
          <ContingentConflict arrival={selectedUnit.checkInDate} departure={selectedUnit.checkOutDate} availableFrom={availableFrom} availableUntil={availableUntil}/>
        </div>
      </div>
      <div className="border-b border-[var(--ops-divider)] px-4 py-4">
        <div className="mb-3 text-[10px] font-bold uppercase tracking-widest text-[var(--ops-assignment-text-faint)]">Personen</div>
        <div className="space-y-2">
          {selectedUnit.occupants.map((occupant) => (
            <OccupantCard
              key={occupant.athleteId}
              person={occupant}
              status={occupant.hasPendingReview || occupant.accommodationCoverage?.coverageStatus==='CONFLICT' ? 'review' : occupant.accommodationCoverage ? occupant.accommodationCoverage.coverageStatus==='FULLY_ASSIGNED' ? 'assigned' : 'open' : occupant.isAssigned ? 'assigned' : 'open'}
              fallbackArrival={selectedUnit.checkInDate}
              fallbackDeparture={selectedUnit.checkOutDate}
              footer={<><SingleRoomDecisionCard nation={occupant.nationCode} status={occupant.single_room_status} decisionId={occupant.single_room_decision_id} onShowDecision={onShowDecision} />{occupant.hasPendingReview && <PendingChanges changes={occupant.importChangeDetails} compact className="mt-1.5" />}</>}
            />
          ))}
        </div>

      </div>

      <div className="px-4 py-4">
        <div className="mb-3 text-[10px] font-bold uppercase tracking-widest text-[var(--ops-assignment-text-faint)]">Zuweisung</div>
        {selectedAssignedUnit && selectedAssignedUnit.hasAnyAssigned ? (
          <div className="space-y-3">
            <div className="rounded-xl border border-emerald-700/40 bg-emerald-950/15 p-3">
              <div className="flex items-center gap-2.5">
                <CheckCircle2 className="h-5 w-5 text-emerald-400" />
                <div>
                  <div className="text-xs font-bold text-emerald-300">{selectedAssignedUnit.isFullyAssigned ? (selectedAssignedUnit.assignedRoomNumber || 'Aktive Zuweisung') : 'Teilweise zugewiesen'}</div>
                  <div className="mt-0.5 text-[10px] font-mono text-emerald-500">
                    {selectedAssignedUnit.isFullyAssigned ? 'Bereits zugewiesen' : 'Mindestens eine Person ist bereits eingeplant'}
                  </div>
                </div>
              </div>
            </div>
            <div className="rounded-xl border border-[var(--ops-border)] bg-[var(--ops-surface-raised)] p-3 text-xs text-[var(--ops-assignment-text-body)]">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <div className="text-[10px] uppercase tracking-wide text-[var(--ops-assignment-text-faint)]">Nation</div>
                  <div className="mt-1 font-semibold text-[var(--ops-assignment-text-strong)]">{selectedUnit.nationCode}</div>
                </div>
                <div>
                  <div className="text-[10px] uppercase tracking-wide text-[var(--ops-assignment-text-faint)]">Typ</div>
                  <div className="mt-1 font-semibold text-[var(--ops-assignment-text-strong)]">{selectedUnit.roomTypeLabel}</div>
                </div>
                <div>
                  <div className="text-[10px] uppercase tracking-wide text-[var(--ops-assignment-text-faint)]">Anreise</div>
                  <div className="mt-1 font-mono text-[var(--ops-assignment-text-body)]">{selectedUnit.checkInDate || '—'}</div>
                </div>
                <div>
                  <div className="text-[10px] uppercase tracking-wide text-[var(--ops-assignment-text-faint)]">Abreise</div>
                  <div className="mt-1 font-mono text-[var(--ops-assignment-text-body)]">{selectedUnit.checkOutDate || '—'}</div>
                </div>
              </div>
            </div>
            {selectedAssignedUnit.assignedBookingId && (
              <button
                onClick={() => onUnassignBooking(selectedAssignedUnit.assignedBookingId!)}
                className="flex w-full items-center justify-center gap-2 rounded-xl border border-red-800/50 bg-red-950/30 py-2.5 text-xs font-semibold text-red-400 transition-colors hover:bg-red-950/50"
              >
                <Trash2 className="h-3.5 w-3.5" />
                Zimmerzuweisung für alle Personen entfernen
              </button>
            )}
          </div>
        ) : (
          <div className="flex items-center gap-2 rounded-xl border border-amber-700/40 bg-amber-950/15 px-3 py-3 text-xs text-[var(--ops-assignment-text-warning)]">
            <AlertTriangle className="h-3.5 w-3.5" />
            {selectedUnit.isFullyAssigned ? 'Bereits vollständig zugewiesen – Aufenthaltssegmente oben.' : 'Zuweisung starten — auf einen Zimmerbereich ziehen'}
          </div>
        )}
      </div>
      <div className="px-4 pb-4"><ActivitySummaryCard entityType="assignments" entityId={selectedAssignedUnit?.assignedBookingId || selectedUnit.unitId} /></div>
    </div>
  );
}

function ContingentConflict({ arrival, departure, availableFrom, availableUntil }: { arrival?: string | null; departure?: string | null; availableFrom?: string | null; availableUntil?: string | null }) {
  const early = Boolean(arrival && availableFrom && arrival < availableFrom);
  const late = Boolean(departure && availableUntil && departure > availableUntil);
  if (!early && !late) return null;
  const message = early && late ? 'Aufenthalt außerhalb Hotelkontingent' : early ? 'Anreise vor Kontingentbeginn' : 'Abreise nach Kontingentende';
  return <div className="mt-2 flex items-center gap-1.5 rounded-md border border-[var(--ops-tone-error-border)] bg-[var(--ops-tone-error-surface)] px-2 py-1.5 text-[10px] font-extrabold text-[var(--ops-error)]"><AlertCircle className="h-3.5 w-3.5 shrink-0" />{message}</div>;
}

function SingleRoomDecisionCard({ nation, status, decisionId, onShowDecision }: { nation:string; status?: string | null; decisionId?: string | null; onShowDecision: (decisionId: string) => void }) {
  const navigate=useNavigate();
  const permissions=usePermissions();
  const [opening,setOpening]=useState(false);
  const [error,setError]=useState<string|null>(null);
  const openDecisionWorkflow=async()=>{
    setOpening(true);setError(null);
    try {
      if(decisionId){const decision=await api.getImportDecision(decisionId);void navigate(`/import?sessionId=${encodeURIComponent(decision.importSession.id)}`);}
      else {
        const sessions=await api.getImportSessions();
        const candidates=sessions.filter(item=>item.nation===nation && !['ARCHIVED','REPLACED','CANCELLED'].includes(item.status));
        if(candidates.length>1)throw new Error('Mehrere aktuelle Importsessions dieser Nation vorhanden. Bitte den passenden Stand in der Importprüfung auswählen.');
        const session=candidates[0];
        if(!session)throw new Error('Keine aktuelle Importsession dieser Nation vorhanden. Die EZ-Entscheidung benötigt einen gültigen Import- und Quotenkontext.');
        void navigate(`/import?sessionId=${encodeURIComponent(session.id)}`);
      }
    } catch(error){setError(error instanceof Error?error.message:'EZ-Entscheidung konnte nicht geöffnet werden.');}
    finally {setOpening(false);}
  };

  const importStatus = decisionId ? 'Entscheidung dokumentiert' : status === 'PENDING_APPROVAL' ? 'Klärungsbedarf aus Import' : 'Aus Import übernommen';
  return (
    <div className="mt-2 border-t border-[var(--ops-divider)] pt-2 text-xs text-[var(--ops-text-muted)]">
      <div><span className="font-bold text-[var(--ops-text)]">Importstatus:</span> {importStatus}</div>
      {decisionId && <button onClick={() => onShowDecision(decisionId)} className="mt-1.5 font-semibold text-[var(--ops-primary)] hover:underline">Entscheidung anzeigen</button>}
      {permissions.canManageImports && <button type="button" disabled={opening} title="Vorhandenen Genehmigungsworkflow öffnen. Für neue Fälle den importierten Stand erneut prüfen; Genehmigungen erst nach dokumentierter Bestätigung." onClick={()=>void openDecisionWorkflow()} className="mt-1.5 block font-semibold text-[var(--ops-primary)] hover:underline disabled:opacity-40">EZ-Entscheidung bearbeiten</button>}
      {error&&<p role="alert" className="mt-1 text-[var(--ops-error)]">{error}</p>}
    </div>
  );
}
function EmptyCenter({ text }: { text: string }) {
  return (
    <div className="flex h-full items-center justify-center text-sm text-[var(--ops-assignment-text-faint)]">
      {text}
    </div>
  );
}

function SearchInput({
  value,
  onChange,
  placeholder,
  dark,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  dark?: boolean;
}) {
  return (
    <div className="relative">
      <Search className="absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--ops-assignment-input-icon)]" />
      <input
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        className={`w-full rounded-xl border pl-9 pr-3 py-2 text-sm transition-all focus:outline-none ${
          dark
            ? 'border-[var(--ops-assignment-input-border)] bg-[var(--ops-assignment-input)] text-[var(--ops-assignment-input-text)] placeholder:text-[var(--ops-assignment-input-placeholder)] hover:bg-[var(--ops-assignment-input-hover)] hover:border-[var(--ops-assignment-input-hover-border)] focus:border-[var(--ops-assignment-input-focus)] focus:shadow-[var(--ops-assignment-input-focus-ring)]'
            : 'border-[var(--ops-assignment-input-alt-border)] bg-[var(--ops-assignment-input-alt)] text-[var(--ops-assignment-input-alt-text)] placeholder:text-[var(--ops-assignment-input-alt-placeholder)] hover:border-[var(--ops-primary)] hover:bg-[var(--ops-assignment-input-hover)] focus:border-[var(--ops-focus)] focus:shadow-[var(--ops-assignment-input-focus-ring)]'
        }`}
      />
    </div>
  );
}

function FilterButtonGroup({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: Array<{ id: string; label: string }>;
  onChange: (value: string) => void;
}) {
  return (
    <fieldset>
      <legend className="mb-1.5 text-[10px] font-bold uppercase tracking-[0.14em] text-[var(--ops-text-muted)]">{label}</legend>
      <div className="inline-flex w-full rounded-lg bg-[var(--ops-surface-elevated)] p-0.5">
        {options.map((option) => (
          <button
            key={option.id}
            type="button"
            onClick={() => onChange(option.id)}
            aria-pressed={value === option.id}
            className={`min-w-0 flex-1 rounded-md px-2 py-1 text-xs font-semibold transition-colors ${
              value === option.id
                ? 'bg-[var(--ops-primary-emphasis)] text-[var(--ops-on-accent)]'
                : 'text-[var(--ops-text-subtle)] hover:bg-[var(--ops-surface-overlay)] hover:text-[var(--ops-text)]'
            }`}
          >
            {option.label}
          </button>
        ))}
      </div>
    </fieldset>
  );
}

function DarkSelect({
  value,
  onChange,
  options,
  placeholder,
  labelMap,
  label,
}: {
  value: string;
  onChange: (value: string) => void;
  options: string[];
  placeholder: string;
  labelMap?: Record<string, string>;
  label?: string;
}) {
  return (
    <div className="relative">
      <select
        aria-label={label}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="w-full appearance-none rounded-xl border border-[var(--ops-assignment-input-border)] bg-[var(--ops-assignment-input)] px-3 py-2 text-sm text-[var(--ops-assignment-select-text)] transition-all hover:border-[var(--ops-assignment-input-hover-border)] hover:bg-[var(--ops-assignment-input-hover)] focus:border-[var(--ops-assignment-input-focus)] focus:outline-none focus:shadow-[var(--ops-assignment-input-focus-ring)]"
      >
        <option value="">{placeholder}</option>
        {options.map((option) => (
          <option key={option} value={option}>
            {labelMap?.[option] || option}
          </option>
        ))}
      </select>
      <ChevronDown className="pointer-events-none absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--ops-assignment-text-faint)]" />
    </div>
  );
}

function CapacityBar({
  pct,
  className = '',
  trackClassName = 'bg-[var(--ops-assignment-progress-track)]',
}: {
  pct: number;
  className?: string;
  trackClassName?: string;
}) {
  const color = pct >= 95 ? 'var(--ops-error)' : pct >= 75 ? 'var(--ops-warning)' : pct > 0 ? 'var(--ops-primary)' : 'var(--ops-border)';
  return (
    <div className={`h-2 overflow-hidden rounded-full ${trackClassName} ${className}`}>
      <div className="h-full rounded-full transition-all duration-500" style={{ width: `${Math.max(0, Math.min(pct, 100))}%`, backgroundColor: color }} />
    </div>
  );
}

function StatusTag({ tone, label }: { tone: 'green' | 'red'; label: string }) {
  return (
    <span className={`rounded-lg border px-2 py-0.5 text-[10px] font-semibold ${
      tone === 'green'
        ? 'border-emerald-800/50 bg-emerald-950/50 text-emerald-400'
        : 'border-red-800/50 bg-red-950/50 text-red-400'
    }`}>
      {label}
    </span>
  );
}

function QuotaMetric({
  label,
  current,
  max,
  tone = 'blue',
}: {
  label: string;
  current: number;
  max: number;
  tone?: 'blue' | 'red';
}) {
  const pct = max > 0 ? Math.min(100, Math.round((current / max) * 100)) : 0;
  return (
    <div>
      <div className="mb-2 text-[10px] uppercase tracking-wide text-[var(--ops-assignment-text-faint)]">{label}</div>
      <div className="mb-2 flex items-end gap-1">
        <span className={`font-mono text-2xl font-bold ${tone === 'red' ? 'text-red-400' : 'text-[var(--ops-assignment-text-body)]'}`}>{current}</span>
        <span className="pb-0.5 text-xs text-slate-600">/ {max}</span>
      </div>
      <CapacityBar pct={pct} />
    </div>
  );
}

function normalizeGender(value?: string | null) {
  if (!value) return '';
  const normalized = value.trim().toUpperCase();
  if (normalized.startsWith('M')) return 'M';
  if (normalized.startsWith('F') || normalized.startsWith('W')) return 'F';
  return normalized;
}

function sameGender(unit: RoomBookingUnit) {
  const genders = Array.from(new Set(unit.occupants.map((occ) => normalizeGender(occ.gender)).filter(Boolean)));
  return genders.length <= 1;
}

function sameNation(unit: RoomBookingUnit) {
  const nations = Array.from(new Set(unit.occupants.map((occ) => occ.nationCode).filter(Boolean)));
  return nations.length <= 1;
}

function getValidationKey(unitId: string, athleteIds?: string[]) {
  if (!athleteIds || athleteIds.length !== 1) return unitId;
  return `${unitId}:athlete:${athleteIds[0]}`;
}

function getUnitRoomCategory(unit: RoomBookingUnit): RoomCategoryFilter {
  if (unit.roomCategoryLabel === 'ez' || unit.roomCategoryLabel === 'dz') {
    return unit.roomCategoryLabel;
  }
  if (unit.roomTypeLabel === 'single') return 'ez';
  if (unit.roomTypeLabel === 'double') return 'dz';
  return '';
}

function matchesPersonSelection(person: {
  nationCode: string; name: string; competitions?: CompetitionMembership[];
  accommodationCoverage?: AccommodationCoverage; accommodation?: AccommodationCoverage;
}, gender: string | null | undefined, filters: AssignmentFilterCriteria) {
  if (filters.nation.length && !filters.nation.includes(person.nationCode)) return false;
  if (filters.gender.length && !filters.gender.includes(listGender(gender))) return false;
  if (filters.hotel.length && !(person.accommodationCoverage ?? person.accommodation)?.segments
    .some(segment => segment.hotelName && filters.hotel.includes(segment.hotelName))) return false;
  if (!matchesCompetitionSelection(person, filters.competition, filters.sportArea)) return false;
  const query = filters.search.trim().toLowerCase();
  return !query || `${person.name} ${person.nationCode} ${dispositionCompetitionSearchText(person.competitions)}`
    .toLowerCase().includes(query);
}

/**
 * The synchronized result is intentionally hotel-level: a matching occupancy
 * keeps the original hotel, including every room and booking, intact. The
 * right-hand side is an overview and must never turn into a filtered person or
 * slot list.
 */
function filterHotelsByMatchingUnits(hotels: AssignmentGridHotel[], units: RoomBookingUnit[]) {
  const athleteIds = new Set(units.flatMap((unit) => unit.occupants.map((occupant) => occupant.athleteId)));
  return hotels.filter((hotel) => hotel.slots.some((slot) =>
    slot.bookings.some((booking) => booking.occupants.some((occupant) => athleteIds.has(occupant.athleteId))),
  ));
}

function formatShortDate(value?: string | null) {
  if (!value) return '—';
  const [year, month, day] = value.split('-');
  return year && month && day ? `${day}.${month}.` : value;
}

function assignmentHotelOperationalState(hotel: AssignmentGridHotel):OperationalHotelState {
  const summary=summarizeHotel(hotel);
  const hasFree=(pattern:RegExp)=>summary.roomTypes.some(row=>pattern.test(row.roomTypeName)&&row.operationalUsed<row.totalBeds);
  return {name:hotel.hotelName,occupancy:summary.percent,totalCapacity:summary.totalBeds,freeCapacity:Math.max(0,summary.totalBeds-summary.operationalUsed),hasFreeSingle:hasFree(/(^|\W)EZ(\W|$)|einzel/i),hasFreeDouble:hasFree(/(^|\W)DZ(\W|$)|doppel/i)};
}

function summarizeHotel(hotel: AssignmentGridHotel) {
  const byType = new Map<string, AssignmentSlot[]>();
  for (const slot of hotel.slots) {
    const slots = byType.get(slot.roomTypeId) ?? [];
    slots.push(slot);
    byType.set(slot.roomTypeId, slots);
  }
  const summary = summarizeRoomType(hotel.slots);
  return {
    ...summary,
    roomTypes: [...byType.values()].map(slots => ({
      roomTypeId: slots[0].roomTypeId,
      roomTypeName: slots[0].roomTypeName,
      ...summarizeRoomType(slots),
    })),
  };
}

function summarizeRoomType(slots: AssignmentSlot[]) {
  const peak = assignmentCapacityPeak(slots);
  return {
    ...peak,
    remainingRooms: Math.max(0, peak.totalRooms - peak.usedRooms),
    percent: peak.totalBeds > 0 ? Math.min(100, Math.round((peak.usedBeds / peak.totalBeds) * 100)) : 0,
    capacityPerRoom: slots[0]?.capacity || 0,
  };
}

function hotelHasValidDrop(validations: AssignmentValidationResult[], hotel: AssignmentGridHotel) {
  return validations.some((validation) => validation.status !== 'blocked' && (!validation.bedroomIndex || validation.status === 'valid') && (validation.slotId.startsWith(`${hotel.hotelId}:`) || hotel.slots.some(slot=>slot.bookings.some(booking=>validation.slotId===`booking:${booking.bookingId}`))));
}

function findFirstValidSlot(validations: AssignmentValidationResult[], hotels: AssignmentGridHotel[], hotelId: string) {
  const hotel = hotels.find((item) => item.hotelId === hotelId);
  if (!hotel) return null;
  for (const slot of hotel.slots) {
    const result = validations.find((entry) => entry.slotId === slot.slotId);
    if (result && result.status !== 'blocked') return slot;
  }
  for (const slot of hotel.slots) {
    const bedroom = validations.find(entry => entry.status === 'valid' && entry.bedroomIndex
      && entry.slotId.startsWith(`${slot.slotId}:bedroom:`));
    if (bedroom) return {...slot,slotId:bedroom.slotId,bedroomIndex:bedroom.bedroomIndex};
  }
  return null;
}

function findAssignedUnitForBooking(bookingId: string, assignedUnits: RoomBookingUnit[]) {
  return assignedUnits.find((unit) => unit.assignedBookingId === bookingId) ?? null;
}



function extractErrorMessage(error: unknown, fallback: string) {
  if (error instanceof Error && error.message) return error.message;
  if (error && typeof error === 'object' && 'message' in error && typeof error.message === 'string') {
    return error.message;
  }
  return fallback;
}

function QueueDemandSummary({units,context}:{units:DispositionItem[];context:string}) {
  const summary=useMemo(() => queueDemandSummary(units), [units]);
  return <div className="mb-2 rounded border border-[var(--ops-divider)] px-2 py-1.5 text-[11px] text-[var(--ops-text-muted)]"><div className="font-semibold">{context || 'Aktuelle Auswahl'}</div><div>{summary.people} {summary.people===1 ? 'Person' : 'Personen'} offen · {summary.athletes} {summary.athletes===1 ? 'Athlet' : 'Athleten'} · {summary.officials} {summary.officials===1 ? 'Official' : 'Officials'}</div><div>EZ {summary.ez} · DZ {summary.dz}{summary.start && summary.end && <> · {periodLabel({checkInDate:summary.start,checkOutDate:summary.end})}</>}</div></div>;
}
