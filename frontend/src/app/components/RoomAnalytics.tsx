import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useNavigate, useSearchParams } from 'react-router';
import { Bar, BarChart, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { ArrowRight, Building2, ChartNoAxesCombined, Flag, Loader2 } from 'lucide-react';
import { clsx } from 'clsx';
import { api } from '../services/api';
import { useVisibleRead } from '../services/useVisibleRead';
import type { Athlete, Event, Hotel, HotelRoomInventory, RoomBooking } from '../types';
import { ContentCard, DataPanel, EmptyState, ErrorState, MetricCard, PageHeader, SplitPageLayout, SplitPaneLayout, SectionHeader, StatusChip } from '../design-system';
import { buildCapacityTimeline, buildHotelRiskRows, calculateRoomPlan, eventRoomPlan, bookedNationDemand, concreteRoomDemand, excelDemandRecords, importedDemandRecords, type CapacityDay, type DemandSource } from '../services/planningCalculations';

type ViewKey = 'capacity' | 'hotels' | 'nations';
type NationSource = Exclude<DemandSource, 'event'>;
type AnalyticsData = { hotels: Hotel[]; events: Event[]; athletes: Athlete[]; bookings: RoomBooking[] };
const sourceLabels = { event: 'Event', excel: 'Excel', import: 'Import', live: 'Live' } as const;
const isSource = (value: string | null): value is DemandSource => value !== null && Object.hasOwn(sourceLabels, value);
const isConcrete = (source: DemandSource) => source === 'excel' || source === 'import';
type Tone = 'neutral' | 'success' | 'warning' | 'error' | 'info' | 'primary';

const dayKey = (value?: string | null) => value?.slice(0, 10) || '';
const formatDay = (value: string) => new Date(`${value}T00:00:00Z`).toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit', timeZone: 'UTC' });
const formatFullDay = (value: string) => new Date(`${value}T00:00:00Z`).toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit', year: 'numeric', timeZone: 'UTC' });
const range = (from: string, until: string) => {
  const result: string[] = [];
  for (let date = new Date(`${from}T00:00:00Z`), end = new Date(`${until}T00:00:00Z`); date <= end; date.setUTCDate(date.getUTCDate() + 1)) result.push(date.toISOString().slice(0, 10));
  return result;
};
const inventoryBeds = (items: HotelRoomInventory[] = []) => items.reduce((sum, item) => sum + item.roomCount * item.roomType.maxPersons, 0);
const isAssigned = (athlete: Athlete) => Boolean(athlete.assignment?.hasAssignment || athlete.assignments?.some(item => item.hasAssignment));
const eventForAthlete = (athlete: Athlete, events: Event[]) => events.find(event => athlete.disciplines?.includes(event.discipline) || athlete.discipline === event.discipline);
const NAV: Array<{ key: ViewKey; label: string; question: string; icon: typeof Building2 }> = [
  { key: 'capacity', label: 'Bedarf & Kontingente', question: 'Wann reicht das Kontingent nicht?', icon: ChartNoAxesCombined },
  { key: 'hotels', label: 'Hotelrisiken', question: 'Welche Hotels werden wann kritisch?', icon: Building2 },
  { key: 'nations', label: 'Nationen & Bedarf', question: 'Wer verursacht welchen Bedarf?', icon: Flag },
];

function ClickMetric({ onClick, ...props }: Parameters<typeof MetricCard>[0] & { onClick: () => void }) {
  return <button type="button" onClick={onClick} className="min-w-0 text-left transition-transform hover:-translate-y-0.5 focus-visible:rounded-xl focus-visible:outline-none focus-visible:shadow-[var(--ops-focus-ring)]"><MetricCard {...props} /></button>;
}

function Kpis({ children }: { children: ReactNode }) { return <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{children}</div>; }
function ViewShell({ title, subtitle, children }: { title: string; subtitle?: string; children: ReactNode }) {
  return <div className="min-w-0 space-y-4"><SectionHeader title={title} subtitle={subtitle}/>{children}</div>;
}
function ChartHeading({ title, subtitle, description }: { title: string; subtitle: string; description: string }) {
  return <div><span className="block text-sm font-extrabold normal-case tracking-normal text-[var(--ops-text)]">{title}</span><span className="mt-0.5 block text-xs font-medium normal-case tracking-normal text-[var(--ops-text-muted)]">{subtitle}</span><span className="mt-1 block text-[11px] font-normal normal-case tracking-normal text-[var(--ops-text-subtle)]">{description}</span></div>;
}
function ActionCell() { return <ArrowRight size={16} className="text-[var(--ops-primary)]" />; }
function NationTooltip({ active, payload }: { active?: boolean; payload?: Array<{ payload: { nation: string; count: number; ez: number; dz: number; share: number; bedNights: number; averageStay: number } }> }) {
  const row = payload?.[0]?.payload;
  if (!active || !row) return null;
  const values = [['Personen', row.count], ['Zimmer', row.ez + row.dz], ['EZ', row.ez], ['DZ', row.dz], ['Anteil', `${row.share.toLocaleString('de-DE', { maximumFractionDigits: 1 })} %`], ['Bettennächte', row.bedNights], ['Aufenthalt Ø', `${row.averageStay.toLocaleString('de-DE', { maximumFractionDigits: 1 })} Nächte`]];
  return <div className="rounded-lg border border-[var(--ops-border-strong)] bg-[var(--ops-surface-elevated)] p-3 text-xs shadow-xl"><b className="mb-2 block border-b border-[var(--ops-divider)] pb-2 text-sm">Nation {row.nation}</b>{values.map(([label, value]) => <div key={label} className="flex min-w-52 justify-between gap-6 py-0.5"><span className="text-[var(--ops-text-muted)]">{label}</span><strong className="font-mono">{value}</strong></div>)}</div>;
}
const CapacityTooltipRow = ({ label, value, color }: { label: string; value: number | string; color?: string }) => <div className="flex min-w-48 items-center justify-between gap-6 py-0.5"><span className="flex items-center gap-2 text-[var(--ops-text-muted)]">{color && <i className="h-2 w-2 rounded-sm" style={{ background: color }}/>} {label}</span><strong className="font-mono">{value}</strong></div>;

function CapacityTooltip({ active, payload, metric, source, knownOnly }: { active?: boolean; payload?: Array<{ payload: CapacityDay }>; metric: 'beds' | 'rooms'; source: DemandSource; knownOnly: boolean }) {
  const day = payload?.[0]?.payload;
  if (!active || !day) return null;
  const config = {
    rooms: ['roomSupply', 'assignedRooms', 'freeRooms', source === 'event' ? 'plannedRooms' : 'demandRooms', source === 'event' ? 'eventRoomReserve' : 'liveRoomReserve'],
    beds: ['bedSupply', 'assignedBeds', 'freeBeds', source === 'event' ? 'plannedBeds' : 'demandBeds', source === 'event' ? 'eventBedReserve' : 'liveBedReserve'],
  }[metric] as Array<keyof CapacityDay>;
  const [supply, assigned, free, demand, reserve] = config.map(key => Number(day[key]));
  if (metric === 'rooms') return <div className="pointer-events-auto rounded-lg border border-[var(--ops-border-strong)] bg-[var(--ops-surface-elevated)] p-3 text-xs shadow-xl">
    <div className="mb-1.5 border-b border-[var(--ops-divider)] pb-1.5 text-sm font-extrabold">{day.label}</div>
    <CapacityTooltipRow label="Kontingent" value={day.roomSupply} />
    <CapacityTooltipRow label="EZ disponiert" value={day.assignedEz} color="var(--ops-primary-emphasis)"/><CapacityTooltipRow label="DZ disponiert" value={day.assignedDz} color="var(--ops-primary)"/>
    <CapacityTooltipRow label="EZ frei" value={day.freeEz} color="var(--ops-success)"/><CapacityTooltipRow label="DZ frei" value={day.freeDz} color="var(--ops-tone-success-text)"/>
    <CapacityTooltipRow label={`EZ-Bedarf (${sourceLabels[source]})`} value={source === 'event' ? day.plannedEz : day.demandEz} color="var(--ops-warning)"/>
    <CapacityTooltipRow label={`DZ-Bedarf (${sourceLabels[source]})`} value={source === 'event' ? day.plannedDz : day.demandDz}/>
    <CapacityTooltipRow label={`${knownOnly ? 'Bekannter Zimmerbedarf' : 'Gesamtbedarf'} (${sourceLabels[source]})`} value={source === 'event' ? day.plannedRooms : day.demandRooms} color="var(--ops-error)"/>
    <CapacityTooltipRow label={knownOnly ? "Reserve zum bekannten Bedarf" : "Reserve gesamt"} value={`${reserve > 0 ? '+' : ''}${reserve}`} color={reserve < 0 ? 'var(--ops-error)' : 'var(--ops-success)'}/>
  </div>;
  return <div className="pointer-events-auto rounded-lg border border-[var(--ops-border-strong)] bg-[var(--ops-surface-elevated)] p-3 text-xs shadow-xl">
    <div className="mb-1.5 border-b border-[var(--ops-divider)] pb-1.5 text-sm font-extrabold">{day.label}</div>
    <CapacityTooltipRow label="Kontingent" value={supply} /><CapacityTooltipRow label="Disponiert" value={assigned} color="var(--ops-primary)"/><CapacityTooltipRow label="Frei" value={free} color="var(--ops-success)"/><CapacityTooltipRow label={`Bedarf (${sourceLabels[source]})`} value={demand} color="var(--ops-warning)"/><CapacityTooltipRow label="Reserve" value={`${reserve > 0 ? '+' : ''}${reserve}`} color={reserve < 0 ? 'var(--ops-error)' : 'var(--ops-success)'}/>
  </div>;
}
const tableClass = 'w-full min-w-[42rem] text-sm';
const rowClass = 'cursor-pointer border-t border-[var(--ops-divider)] hover:bg-[var(--ops-surface-elevated)]';
const headClass = 'text-left text-[11px] uppercase tracking-wider text-[var(--ops-text-subtle)]';

type CapacityMetricConfig = {
  supply: keyof CapacityDay; demand: keyof CapacityDay; assigned: keyof CapacityDay;
  free: keyof CapacityDay; plan: keyof CapacityDay; reserve: keyof CapacityDay;
};

function CapacityChartTable({ timeline, config, metric, source, knownOnly, onDayClick }: {
  timeline: CapacityDay[]; config: CapacityMetricConfig;
  metric: 'beds' | 'rooms'; source: DemandSource; knownOnly: boolean; onDayClick: (day: CapacityDay) => void;
}) {
  const [activeIndex, setActiveIndex] = useState<number | null>(null);
  const [hidden, setHidden] = useState<Set<string>>(() => new Set());
  const [hoveredSeries, setHoveredSeries] = useState<string | null>(null);
  const clickTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const columnWidth = 76;
  const labelWidth = 112;
  // The chart and its value grid deliberately share this single band scale.
  // Every consumer below uses these positions; the table has no second layout.
  const xScale = (index: number) => labelWidth + index * columnWidth;
  const barCenters = timeline.map((_, index) => xScale(index) + columnWidth / 2);
  const contentWidth = xScale(timeline.length);
  const rows = metric === 'rooms' ? [
    { label: 'Kontingent', key: 'roomSupply' as keyof CapacityDay },
    { label: 'EZ-Kontingent', key: 'ezSupply' as const },
    { label: 'DZ-Kontingent', key: 'dzSupply' as const },
    { label: 'EZ disponiert', key: 'assignedEz' as keyof CapacityDay },
    { label: 'DZ disponiert', key: 'assignedDz' as keyof CapacityDay },
    { label: 'EZ frei', key: 'freeEz' as keyof CapacityDay },
    { label: 'DZ frei', key: 'freeDz' as keyof CapacityDay },
    { label: `EZ-Bedarf (${sourceLabels[source]})`, key: (source === 'event' ? 'plannedEz' : 'demandEz') as keyof CapacityDay },
    { label: `DZ-Bedarf (${sourceLabels[source]})`, key: (source === 'event' ? 'plannedDz' : 'demandDz') as keyof CapacityDay },
    { label: knownOnly ? 'Bekannter Zimmerbedarf' : `Zimmerbedarf ${sourceLabels[source]}`, key: (source === 'event' ? 'plannedRooms' : 'demandRooms') as keyof CapacityDay },
    { label: knownOnly ? 'Reserve zum bekannten Bedarf' : 'Reserve gesamt', key: config.reserve },
    { label: 'Reserve EZ', key: (source === 'event' ? 'eventEzReserve' : 'liveEzReserve') as keyof CapacityDay },
    { label: 'Reserve DZ', key: (source === 'event' ? 'eventDzReserve' : 'liveDzReserve') as keyof CapacityDay },
  ] : [
    { label: 'Kontingent', key: config.supply },
    { label: 'Disponiert', key: config.assigned },
    { label: 'Frei', key: config.free },
    { label: `Bedarf (${sourceLabels[source]})`, key: source === 'event' ? config.plan : config.demand },
    { label: 'Reserve', key: config.reserve },
  ];
  const legend = metric === 'rooms' ? [
    { key: 'supply', label: 'Kontingent', meaning: 'Gesamte verfügbare Kapazität', color: 'var(--ops-text-muted)', line: true },
    { key: 'assignedEz', label: 'EZ disponiert', meaning: 'Fest zugewiesene Einzelzimmer', color: 'var(--ops-primary-emphasis)', line: false },
    { key: 'assignedDz', label: 'DZ disponiert', meaning: 'Fest zugewiesene Doppelzimmer', color: 'var(--ops-primary)', line: false },
    { key: 'freeEz', label: 'EZ frei', meaning: 'Noch verfügbare Einzelzimmer', color: 'var(--ops-success)', line: false },
    { key: 'freeDz', label: 'DZ frei', meaning: 'Noch verfügbare Doppelzimmer', color: 'var(--ops-tone-success-text)', line: false },
    { key: 'demandEz', label: 'EZ-Bedarf', meaning: 'Benötigte Einzelzimmer', color: 'var(--ops-warning)', line: true },
    { key: 'demandTotal', label: knownOnly ? 'Bekannter Zimmerbedarf' : 'Gesamtbedarf', meaning: knownOnly ? 'Zimmerbedarf aus eindeutig einordenbaren Angaben' : 'Benötigte Zimmer insgesamt', color: 'var(--ops-error)', line: true },
  ] : [
    { key: 'supply', label: 'Kontingent', meaning: 'Gesamte verfügbare Kapazität', color: 'var(--ops-text-muted)', line: false },
    { key: 'assigned', label: 'Disponiert', meaning: 'Bereits belegte Kapazität', color: 'var(--ops-primary)', line: false },
    { key: 'free', label: 'Frei', meaning: 'Noch verfügbare Kapazität', color: 'var(--ops-success)', line: false },
    { key: 'demand', label: 'Bedarf', meaning: 'Aktuell benötigte Kapazität', color: 'var(--ops-error)', line: true },
  ];
  const opacity = (key: string, normal = 1) => hoveredSeries && hoveredSeries !== key ? .2 : normal;
  const toggle = (key: string) => setHidden(current => { const next = new Set(current); next.has(key) ? next.delete(key) : next.add(key); return next; });
  const isolate = (key: string) => { if (clickTimer.current) clearTimeout(clickTimer.current); setHidden(new Set(legend.filter(item => item.key !== key).map(item => item.key))); };
  return <div className="min-w-0 overflow-hidden" aria-label="Kontingentverlauf mit Tageswerten">
    <div className="flex flex-wrap items-center gap-x-5 gap-y-2 border-b border-[var(--ops-divider)] px-3 py-2" aria-label="Diagrammlegende">{legend.map(item => <button type="button" key={item.key} aria-pressed={!hidden.has(item.key)} onMouseEnter={() => setHoveredSeries(item.key)} onMouseLeave={() => setHoveredSeries(null)} onFocus={() => setHoveredSeries(item.key)} onBlur={() => setHoveredSeries(null)} onClick={() => { if (clickTimer.current) clearTimeout(clickTimer.current); clickTimer.current = setTimeout(() => toggle(item.key), 220); }} onDoubleClick={() => isolate(item.key)} className={clsx('flex items-start gap-2 text-left text-xs transition-opacity focus-visible:outline-none focus-visible:shadow-[var(--ops-focus-ring)]', hidden.has(item.key) && 'opacity-35 line-through')}><span className={clsx('mt-1 shrink-0', item.line ? 'h-[3px] w-5 rounded-full' : 'h-3 w-3 rounded-sm')} style={{ background: item.color }}/><span><b className="block">{item.label}</b><small className="block text-[10px] font-normal text-[var(--ops-text-muted)]">{item.meaning}</small></span></button>)}</div>
    <div className="max-w-full overflow-x-auto" onMouseLeave={() => setActiveIndex(null)}>
      <div className="relative" style={{ width: contentWidth }}>
        <div className="h-[340px]">
          <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={timeline} barCategoryGap="24%" margin={{ top: 20, right: 0, bottom: 0, left: labelWidth - 50 }} onMouseMove={state => setActiveIndex(typeof state.activeTooltipIndex === 'number' ? state.activeTooltipIndex : null)} onClick={state => { if (typeof state.activeTooltipIndex === 'number') onDayClick(timeline[state.activeTooltipIndex]); }}>
            <CartesianGrid stroke="var(--ops-divider)" vertical={false}/><XAxis dataKey="label" hide/><YAxis stroke="var(--ops-text-muted)" width={50} label={{ value: metric === 'rooms' ? 'Zimmer' : 'Betten', angle: -90, position: 'insideLeft', fill: 'var(--ops-text-muted)', fontSize: 11 }}/>
            {metric === 'rooms' ? <>
              {!hidden.has('assignedEz') && <Bar dataKey="assignedEz" name="EZ disponiert" stackId="capacity" fill="var(--ops-primary-emphasis)" opacity={opacity('assignedEz')}/>}
              {!hidden.has('assignedDz') && <Bar dataKey="assignedDz" name="DZ disponiert" stackId="capacity" fill="var(--ops-primary)" opacity={opacity('assignedDz')}/>}
              {!hidden.has('freeEz') && <Bar dataKey="freeEz" name="EZ frei" stackId="capacity" fill="var(--ops-success)" opacity={opacity('freeEz', .88)}/>}
              {!hidden.has('freeDz') && <Bar dataKey="freeDz" name="DZ frei" stackId="capacity" fill="var(--ops-tone-success-text)" radius={[4,4,0,0]} opacity={opacity('freeDz', .88)}/>}
            </> : <>
              {!hidden.has('assigned') && <Bar dataKey={config.assigned} name="Disponiert" stackId="capacity" fill="var(--ops-primary)" opacity={opacity('assigned')}/>}
              {!hidden.has('free') && <Bar dataKey={config.free} name="Frei" stackId="capacity" fill="var(--ops-success)" radius={[4,4,0,0]} opacity={opacity('free', .78)}/>}
            </>}
            {!hidden.has('supply') && <Line type="step" dataKey={config.supply} name="Kontingent" stroke="var(--ops-text-muted)" strokeWidth={1.25} strokeDasharray="3 3" dot={false} opacity={opacity('supply', .72)}/>}
            {metric === 'rooms' ? <>
              {!hidden.has('demandEz') && <Line type="monotone" dataKey={source === 'event' ? 'plannedEz' : 'demandEz'} name="EZ-Bedarf" stroke="var(--ops-warning)" strokeWidth={4} dot={{ r: 4, fill: 'var(--ops-warning)', stroke: 'var(--ops-surface)', strokeWidth: 2 }} activeDot={{ r: 7 }} opacity={opacity('demandEz')}/>}
              {!hidden.has('demandTotal') && <Line type="monotone" dataKey={source === 'event' ? 'plannedRooms' : 'demandRooms'} name={knownOnly ? "Bekannter Zimmerbedarf" : "Gesamtbedarf (EZ + DZ)"} stroke="var(--ops-error)" strokeWidth={4} dot={{ r: 4, fill: 'var(--ops-error)', stroke: 'var(--ops-surface)', strokeWidth: 2 }} activeDot={{ r: 7 }} opacity={opacity('demandTotal')}/>}
            </> : !hidden.has('demand') && <Line type="monotone" dataKey={source === 'event' ? config.plan : config.demand} name="Bedarf" stroke="var(--ops-error)" strokeWidth={4} dot={{ r: 4, fill: 'var(--ops-error)', stroke: 'var(--ops-surface)', strokeWidth: 2 }} activeDot={{ r: 7, strokeWidth: 2 }} opacity={opacity('demand')}/>}
          </ComposedChart>
          </ResponsiveContainer>
        </div>
        {activeIndex !== null && <div className="pointer-events-none absolute top-5 z-20 -translate-x-1/2" style={{ left: barCenters[activeIndex] }}><CapacityTooltip active payload={[{ payload: timeline[activeIndex] }]} metric={metric} source={source} knownOnly={knownOnly}/></div>}
        <div className="grid border-y border-[var(--ops-divider)] text-xs" style={{ gridTemplateColumns: `${labelWidth}px repeat(${timeline.length}, ${columnWidth}px)` }} aria-label="X-Achse: Tage">
          <div className="sticky left-0 z-10 bg-[var(--ops-surface-raised)] px-3 py-2 font-semibold text-[var(--ops-text-muted)]">Tag</div>
          {timeline.map((day, index) => <button type="button" key={day.date} onMouseEnter={() => setActiveIndex(index)} onFocus={() => setActiveIndex(index)} onBlur={() => setActiveIndex(null)} onClick={() => onDayClick(day)} className={clsx('py-2 text-center font-bold transition-colors', activeIndex === index && 'bg-[var(--ops-tone-primary-surface)] text-[var(--ops-text)]')}>{day.label}</button>)}
        </div>
        <table className="table-fixed border-collapse text-xs" style={{ width: contentWidth }} aria-label="Tageswerte">
        <colgroup><col style={{ width: labelWidth }}/>{timeline.map(day => <col key={day.date} style={{ width: columnWidth }}/>)}</colgroup>
        <tbody>{rows.map(row => <tr key={row.label} className="border-b border-[var(--ops-divider)]"><th className="sticky left-0 z-10 bg-[var(--ops-surface-raised)] px-3 py-2 text-left font-semibold">{row.label}</th>{timeline.map((day, index) => { const value = Number(day[row.key]); const reserve = row.key === config.reserve || ['eventEzReserve', 'eventDzReserve', 'liveEzReserve', 'liveDzReserve'].includes(row.key); return <td key={day.date} onMouseEnter={() => setActiveIndex(index)} onClick={() => onDayClick(day)} className={clsx('cursor-pointer py-2 text-center font-mono tabular-nums transition-colors', activeIndex === index && 'bg-[var(--ops-tone-primary-surface)]', reserve && (value < 0 ? 'font-bold text-[var(--ops-error)]' : knownOnly ? 'font-bold text-[var(--ops-warning)]' : 'font-bold text-[var(--ops-success)]'))}>{reserve && value > 0 ? '+' : ''}{value}</td>; })}</tr>)}</tbody>
      </table>
      </div>
    </div>
    {!timeline.length && <EmptyState title="Keine Zeiträume vorhanden" />}
  </div>;
}

const readExcelDemand = () => api.getImportDemand();
const readArrivalPlanning = () => api.getArrivalPlanning();
const readAnalyticsHotels = () => api.getHotels();
const readAnalyticsEvents = () => api.getEvents();
const readAnalyticsAthletes = () => api.getAthletes('planning');
const readAnalyticsBookings = () => api.getRoomAssignments();
const liveInterval = 30_000;
// Hotel inventory and event periods can change too, but are slower-moving than bookings.
const planningInterval = 120_000;

function useDemandSources(source: DemandSource) {
  const excel = useVisibleRead(readExcelDemand, source === 'excel', liveInterval);
  const imported = useVisibleRead(readArrivalPlanning, source === 'import', liveInterval);
  return { excel: excel.data, imported: imported.data, forecastError: excel.error || imported.error };
}

function CapacityView({ data }: { data: AnalyticsData }) {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [metric, setMetric] = useState<'beds' | 'rooms'>('rooms');
  const hasNations = data.athletes.length > 0;
  const requestedSource = params.get('source');
  const [source, setSource] = useState<DemandSource>(() => isSource(requestedSource) ? requestedSource : hasNations ? 'live' : 'event');
  useEffect(() => { if (isSource(requestedSource)) setSource(requestedSource); }, [requestedSource]);
  const { excel, imported, forecastError } = useDemandSources(source);
  const detailed = isConcrete(source);
  const concrete = useMemo(() => {
    if (source === 'excel' && excel) return concreteRoomDemand(excel.flatMap(nation =>
      excelDemandRecords(nation.people, nation.rooms, nation.excludedIds, nation.nation + ':')));
    if (source === 'import' && imported) return concreteRoomDemand(importedDemandRecords(
      data.athletes, imported.rows.flatMap(row => row.replacedPersonIds)));
    return undefined;
  }, [excel, imported, source, data.athletes]);
  const provisional = Boolean(concrete?.provisional || (source === 'excel'
    ? excel?.some(nation => nation.provisional) : imported?.rows.some(row => row.conflict)));
  const timeline = useMemo(() => detailed && !concrete ? [] : buildCapacityTimeline(data, concrete, source), [data, detailed, concrete, source]);
  const metricConfig = ({
    beds: { label: 'Betten', supply: 'bedSupply', demand: 'demandBeds', assigned: 'assignedBeds', free: 'freeBeds', plan: 'plannedBeds', reserve: source === 'event' ? 'eventBedReserve' : 'liveBedReserve', group: 'beds' as const },
    rooms: { label: 'Zimmer', supply: 'roomSupply', demand: 'demandRooms', assigned: 'assignedRooms', free: 'freeRooms', plan: 'plannedRooms', reserve: source === 'event' ? 'eventRoomReserve' : 'liveRoomReserve', group: 'rooms' as const },
  } satisfies Record<'beds' | 'rooms', CapacityMetricConfig & { label: string; group: 'beds' | 'rooms' }>)[metric];
  const demandKey = source === 'event' ? metricConfig.plan : metricConfig.demand;
  const peak = timeline.reduce((best, day) => Number(day[demandKey]) > Number(best?.[demandKey] || -1) ? day : best, timeline[0]);
  const value = (key: keyof CapacityDay) => Number(peak?.[key] || 0);
  const roomRisk = (day: CapacityDay) => source === 'event'
    ? Math.min(day.eventRoomReserve, day.eventEzReserve, day.eventDzReserve)
    : Math.min(day.liveRoomReserve, day.liveEzReserve, day.liveDzReserve);
  const reserveFor = (day: CapacityDay) => metric === 'rooms' && roomRisk(day) < 0
    ? roomRisk(day) : Number(day[metricConfig.reserve]);
  const riskDays = timeline.filter(day => reserveFor(day) < 0 ||
    roomRisk(day) < 0 || (source === 'event' ? day.eventBedReserve : day.liveBedReserve) < 0);
  const firstRisk = riskDays[0];
  const minimum = timeline.reduce((lowest, day) => reserveFor(day) < (lowest ? reserveFor(lowest) : Number.POSITIVE_INFINITY) ? day : lowest, timeline[0]);
  const minimumReserve = minimum ? reserveFor(minimum) : 0;
  const incomplete = provisional || (source === 'excel');
  const unknown = concrete?.unknownRooms ?? 0;
  const knownOnly = unknown > 0 || Boolean(concrete?.unknownDates);
  return <div className="min-w-0 space-y-4">
    <Kpis><ClickMetric onClick={() => navigate(source === 'excel' ? '/import' : source === 'event' ? '/events' : '/athletes')} label={metric === 'rooms' && knownOnly ? 'Bekannter Zimmerpeak' : 'Bedarfspeak'} value={timeline.length ? value(demandKey) : '—'} helper={peak?.label || '—'} trend={`${sourceLabels[source]} · ${metricConfig.label}`} tone="primary"/><ClickMetric onClick={() => firstRisk && navigate(`/hotels?date=${firstRisk.date}`)} label="Erster Risikotag" value={firstRisk ? firstRisk.label : '—'} helper={firstRisk ? 'Reserve wird negativ' : incomplete ? 'Prognose unvollständig' : 'Keine Unterdeckung'} trend={firstRisk || incomplete ? 'prüfen' : 'gedeckt'} tone={firstRisk ? 'error' : incomplete ? 'warning' : 'success'}/><ClickMetric onClick={() => minimum && navigate(`/hotels?date=${minimum.date}`)} label="Kleinste Reserve" value={minimum ? `${minimumReserve > 0 ? '+' : ''}${minimumReserve}` : '—'} helper={minimum?.label || '—'} trend={minimumReserve < 0 ? 'Unterdeckung' : incomplete ? 'vorläufig' : 'gedeckt'} tone={minimumReserve < 0 ? 'error' : incomplete ? 'warning' : 'success'}/><ClickMetric onClick={() => firstRisk && navigate(`/analytics?view=capacity&date=${firstRisk.date}`)} label="Tage mit Unterdeckung" value={riskDays.length} helper={`von ${timeline.length} betrachteten Tagen`} trend={riskDays.length ? 'Zeitraum analysieren' : incomplete ? 'vorläufig' : 'keine'} tone={riskDays.length || incomplete ? 'warning' : 'success'}/></Kpis>
    <DataPanel title={<ChartHeading title="Kontingentverlauf" subtitle="Entwicklung von Bedarf, Kontingent und verfügbarer Reserve." description="Balken zeigen Belegung und freie Kapazität; Linien zeigen Kontingent und Bedarf je Tag."/>} actions={<div className="flex flex-wrap items-end gap-3"><div><div className="mb-1 pl-1 text-[10px] font-bold uppercase tracking-wider text-[var(--ops-text-subtle)]">Darstellung</div><div className="flex rounded-lg bg-[var(--ops-surface-elevated)] p-1">{(['rooms','beds'] as const).map(key => <button type="button" key={key} aria-pressed={metric === key} onClick={() => setMetric(key)} className={clsx('rounded-md px-3 py-1.5 text-xs font-bold', metric === key ? 'bg-[var(--ops-primary)] text-white' : 'text-[var(--ops-text-muted)]')}>{key === 'rooms' ? 'Zimmer · EZ & DZ' : 'Betten'}</button>)}</div></div><div><div className="mb-1 pl-1 text-[10px] font-bold uppercase tracking-wider text-[var(--ops-text-subtle)]">Bedarfsquelle</div><div className="flex rounded-lg bg-[var(--ops-surface-elevated)] p-1">{(Object.keys(sourceLabels) as DemandSource[]).map(key => <button type="button" key={key} aria-pressed={source === key} onClick={() => setSource(key)} className={clsx('rounded-md px-3 py-1.5 text-xs font-bold', source === key ? 'bg-[var(--ops-primary)] text-white' : 'text-[var(--ops-text-muted)]')}>{sourceLabels[key]}</button>)}</div></div></div>}>
      {source === 'live' && <p className="mb-2 px-3 text-xs text-[var(--ops-text-muted)]">Live zeigt den Bedarf aus tatsächlich disponierten Zimmern.</p>}
      {detailed && !concrete && <p role="status" className="px-3 text-sm">{forecastError ? 'Bedarfsdaten konnten nicht geladen werden.' : 'Bedarfsdaten werden geladen …'}</p>}
      {source === 'excel' && excel && <p className="mb-2 px-3 text-xs text-[var(--ops-text-muted)]">Vorläufige Excel-Prognose · {excel.length} Nationen mit aktuellen Quellen{excel.some(nation => nation.conflict) ? ` · Quellenkonflikt: ${excel.filter(nation => nation.conflict).map(nation => nation.nation).join(', ')}` : ''}. Fehlende Uploads sind keine Nullmeldungen.</p>}
      {detailed && provisional && <p className="mb-2 px-3 text-xs text-[var(--ops-warning)]">Vorläufig · offene Angaben{unknown > 0 ? ` · bis zu ${unknown} Personen pro Nacht ohne eindeutige Zimmerart` : ''}{concrete?.unknownDates ? ` · ${concrete.unknownDates} Personen ohne belastbare Aufenthaltsdaten` : ''}.</p>}
      {(!detailed || concrete) && <CapacityChartTable key={source} timeline={timeline} config={metricConfig} metric={metric} source={source} knownOnly={knownOnly} onDayClick={day => navigate(`/hotels?date=${day.date}`)}/>}
    </DataPanel>
  </div>;
}
function HotelsView({ data }: { data: AnalyticsData }) {
  const navigate = useNavigate();
  const dates = [...data.hotels.flatMap(hotel => (hotel.roomInventories || []).flatMap(item => [dayKey(item.availableFrom), dayKey(item.availableUntil)])), ...data.bookings.flatMap(booking => [dayKey(booking.checkInDate), dayKey(booking.checkOutDate)])].filter(Boolean).sort();
  const days = dates.length ? range(dates[0], dates.at(-1)!) : [];
  const rows = buildHotelRiskRows(data.hotels, data.bookings).map(({ hotel, daily, worst, firstCritical, criticalDays }) => {
    const reservePercent = worst?.rooms ? Math.round(worst.reserve / worst.rooms * 100) : worst?.occupied ? -100 : 100;
    const cause = worst?.reserve < 0 ? 'Zimmerunterdeckung' : worst?.singleReserve < 0 ? 'EZ-Mix' : reservePercent <= 10 ? 'Reserve ≤ 10 %' : 'Stabil';
    return { id: hotel.id, name: hotel.name, daily, worst, firstCritical, criticalDays, reservePercent, cause };
  }).sort((a, b) => (a.firstCritical?.date || '9999').localeCompare(b.firstCritical?.date || '9999') || a.reservePercent - b.reservePercent);
  const critical = rows.filter(row => row.firstCritical);
  const worst = [...rows].sort((a, b) => a.reservePercent - b.reservePercent)[0];
  const criticalTone = (reserve: number, rooms: number) => reserve < 0 ? 'bg-[var(--ops-error)]' : rooms > 0 && reserve / rooms <= .1 ? 'bg-[var(--ops-warning)]' : 'bg-[var(--ops-tone-success-surface)]';
  return <ViewShell title="Hotelrisiken" subtitle="Reserve und Handlungsbedarf je Hotel und Tag verstehen.">
    {rows.some(row=>row.daily.some(day=>day.apartmentExceptions)) &&
      <p className="text-sm text-[var(--ops-warning)]">Apartmentausnahmen bei {rows.filter(row=>row.daily.some(day=>day.apartmentExceptions)).length} Hotels im betrachteten Zeitraum.</p>}
    <Kpis>
      <ClickMetric onClick={() => worst && navigate(`/hotels?hotelId=${worst.id}&date=${worst.worst?.date || ''}`)} label="Kleinste Reserve" value={worst?.worst ? `${worst.worst.reserve > 0 ? '+' : ''}${worst.worst.reserve}` : '—'} helper={worst?.name || 'Kein Hotel'} trend={worst?.worst ? formatDay(worst.worst.date) : 'kein Zeitraum'} tone={worst && worst.reservePercent <= 10 ? 'error' : 'success'}/>
      <ClickMetric onClick={() => critical[0] && navigate(`/hotels?hotelId=${critical[0].id}&date=${critical[0].firstCritical?.date}`)} label="Erster Risikotag" value={critical[0]?.firstCritical ? formatDay(critical[0].firstCritical!.date) : '—'} helper={critical[0]?.name || 'Kein Risiko'} trend={critical.length ? `${critical.length} Hotels betroffen` : 'stabil'} tone={critical.length ? 'warning' : 'success'}/>
      <ClickMetric onClick={() => navigate('/hotels')} label="Kritische Hoteltage" value={critical.reduce((sum, row) => sum + row.criticalDays, 0)} helper="Reserve maximal 10 %" trend="über den Zeitraum" tone={critical.length ? 'warning' : 'success'}/>
    </Kpis>
    <DataPanel title={<ChartHeading title="Risiko über den Zeitraum" subtitle="Tägliche Zimmerreserve je Hotel." description="Die Farbe zeigt, ob Kapazität stabil, knapp oder unterdeckt ist."/>} actions={<StatusChip tone={critical.length ? 'warning' : 'success'}>{critical.length ? `${critical.length} Hotels kritisch` : 'Alle Hotels stabil'}</StatusChip>}>
      {!rows.length || !days.length ? <EmptyState title="Keine Hotelzeiträume vorhanden"/> : <div className="overflow-x-auto p-3">
        <div className="min-w-max">
          <div className="grid items-end gap-1 text-[10px] text-[var(--ops-text-subtle)]" style={{ gridTemplateColumns: `11rem repeat(${days.length}, 1.5rem)` }}><span>Hotel</span>{days.map((day, index) => <span key={day} className="-rotate-45 origin-bottom-left pb-1">{index % 2 === 0 ? formatDay(day) : ''}</span>)}</div>
          {rows.map(row => <button type="button" key={row.id} onClick={() => navigate(`/hotels?hotelId=${row.id}&date=${row.firstCritical?.date || row.worst?.date || ''}`)} className="grid items-center gap-1 border-t border-[var(--ops-divider)] py-1 text-left hover:bg-[var(--ops-surface-elevated)]" style={{ gridTemplateColumns: `11rem repeat(${days.length}, 1.5rem)` }}><span className="truncate pr-3 text-xs font-bold" title={row.name}>{row.name}</span>{days.map(day => { const value = row.daily.find(item => item.date === day); return <span key={day} title={`${row.name} · ${formatFullDay(day)} · ${value ? `Reserve: ${value.reserve} Zimmer · ${value.occupiedBedrooms} Apartment-Schlafräume · ${value.apartmentExceptions} Apartmentausnahmen · Auslastung: ${value.rooms ? Math.round(value.occupied / value.rooms * 100) : value.occupied ? 100 : 0} % · Status: ${value.reserve < 0 ? 'kritisch' : value.rooms && value.reserve / value.rooms <= .1 ? 'Warnung' : 'stabil'} · Grund: ${value.reserve < 0 ? 'Zimmerunterdeckung' : value.rooms && value.reserve / value.rooms <= .1 ? 'Reserve maximal 10 %' : 'ausreichende Reserve'}` : 'kein Kontingent'}`} className={clsx('h-5 rounded-sm border border-[var(--ops-surface)]', value ? criticalTone(value.reserve, value.rooms) : 'bg-[var(--ops-surface-overlay)]')}/>; })}</button>)}
        </div>
        <div className="mt-3 grid gap-2 text-[11px] text-[var(--ops-text-muted)] sm:grid-cols-3"><span><i className="mr-1 inline-block h-2.5 w-2.5 rounded-sm bg-[var(--ops-tone-success-surface)]"/><b>Stabil</b> · mehr als 10 % Reserve</span><span><i className="mr-1 inline-block h-2.5 w-2.5 rounded-sm bg-[var(--ops-warning)]"/><b>Warnung</b> · maximal 10 % Reserve</span><span><i className="mr-1 inline-block h-2.5 w-2.5 rounded-sm bg-[var(--ops-error)]"/><b>Kritisch</b> · belegte Zimmer über Kontingent</span></div>
      </div>}
    </DataPanel>
    <DataPanel title="Frühester Handlungsbedarf" actions={<span className="text-xs text-[var(--ops-text-muted)]">Verdichtete Analyse · Bearbeitung in Hotels</span>}>
      {!critical.length ? <EmptyState title="Keine kritischen Hotelzeiträume"/> : <div className="divide-y divide-[var(--ops-divider)]">{critical.slice(0, 8).map((row, index) => <button type="button" key={row.id} onClick={() => navigate(`/hotels?hotelId=${row.id}&date=${row.firstCritical!.date}`)} className="grid w-full grid-cols-[2rem_minmax(9rem,1fr)_7rem_7rem_8rem_auto] items-center gap-3 p-3 text-left text-xs hover:bg-[var(--ops-surface-elevated)]"><b className="font-mono text-[var(--ops-text-subtle)]">{index + 1}</b><b>{row.name}</b><span>{formatDay(row.firstCritical!.date)}</span><span>{row.criticalDays} krit. Tage</span><StatusChip tone={row.worst?.reserve && row.worst.reserve < 0 ? 'error' : 'warning'}>{row.cause}</StatusChip><ArrowRight size={16} className="text-[var(--ops-primary)]"/></button>)}</div>}
    </DataPanel>
  </ViewShell>;
}

function NationsView({ data, source, setSource }: {
  data: AnalyticsData; source: NationSource; setSource: (source: NationSource) => void;
}) {
  const navigate = useNavigate();
  const { excel, imported, forecastError } = useDemandSources(source);
  const projections = useMemo(() => {
    if (source === 'live') return bookedNationDemand(data.bookings).map(row => ({ ...row, status: undefined, importStatus: undefined }));
    if (source === 'excel') return excel?.map(nation => {
      const records = excelDemandRecords(nation.people, nation.rooms, nation.excludedIds);
      const demand = concreteRoomDemand(records);
      const count = new Set(records.map(person => person.key)).size;
      return { nation: nation.nation, count, datedCount: Math.max(0, count - demand.unknownDates),
        days: demand.days, provisional: nation.provisional || demand.provisional, status: nation.roomStatus, importStatus: nation.importStatus };
    });
    if (!imported) return undefined;
    const nations = new Set(data.athletes.map(person => person.nationCode).filter(Boolean));
    const excluded = imported.rows.flatMap(row => row.replacedPersonIds);
    return [...nations].flatMap(nation => {
      const records = importedDemandRecords(data.athletes.filter(person => person.nationCode === nation), excluded);
      const count = new Set(records.map(person => person.key)).size;
      const demand = concreteRoomDemand(records);
      return [{ ...demand, nation, count, datedCount: Math.max(0, count - demand.unknownDates), status: count === 0 ? 'zero' as const : undefined, importStatus: undefined }];
    });
  }, [source, excel, imported, data.athletes, data.bookings]);
  const dates = (projections ?? []).flatMap(row => row.days.map(day => day.date)).sort();
  const days = dates.length ? range(dates[0], dates.at(-1)!) : [];
  const total = (projections ?? []).reduce((sum, row) => sum + row.count, 0);
  const rows = (projections ?? []).map(row => {
    const nightly = new Map(row.days.map(day => [day.date, day.beds]));
    const presence = days.map(date => nightly.get(date) ?? 0);
    const bedNights = presence.reduce((sum, count) => sum + count, 0);
    const roomPeak = row.days.reduce((best, day) => day.ez + day.dz > best.ez + best.dz ? day : best, { ez: 0, dz: 0 });
    return { ...row, ez: roomPeak.ez, dz: roomPeak.dz, share: total ? row.count / total * 100 : 0,
      presence, bedNights, averageStay: row.datedCount ? bedNights / row.datedCount : 0, peak: Math.max(...presence, 0) };
  }).sort((a, b) => b.bedNights - a.bedNights || b.count - a.count);
  const top = rows.filter(row => row.importStatus !== 'NO_PREVIEW' && (source !== 'import' || row.count > 0)).slice(0, 12);
  const maxNights = Math.max(...top.map(row => row.bedNights), 1);
  const maxPresence = Math.max(...top.flatMap(row => row.presence), 1);
  const biggestPeak = [...rows].sort((a, b) => b.peak - a.peak)[0];
  const highestEz = [...rows].filter(row => row.ez + row.dz > 0).sort((a, b) => b.ez / (b.ez + b.dz) - a.ez / (a.ez + a.dz))[0];
  return <ViewShell title="Nationen & Bedarfsstruktur" subtitle="Delegationsgröße, Aufenthaltsdauer und Zimmermix vergleichen.">
    <div role="group" aria-label="Bedarfsquelle" className="flex w-fit rounded-lg bg-[var(--ops-surface-elevated)] p-1">
      {(['excel', 'import', 'live'] as const).map(key => <button type="button" key={key} aria-pressed={source === key}
        onClick={() => setSource(key)} className={clsx('rounded-md px-3 py-1.5 text-xs font-bold', source === key ? 'bg-[var(--ops-primary)] text-white' : 'text-[var(--ops-text-muted)]')}>{sourceLabels[key]}</button>)}
    </div>
    {!projections && <p role="status">{forecastError ? 'Bedarfsdaten konnten nicht geladen werden.' : 'Bedarfsdaten werden geladen …'}</p>}
    {source === 'excel' && projections && <p className="text-xs text-[var(--ops-text-muted)]">Vorläufige Excel-Prognose. Fehlende Uploads sind keine Nullmeldungen.</p>}

    <Kpis>
      <ClickMetric onClick={() => biggestPeak && navigate(`/lists?entity=persons&group=nation&nation=${biggestPeak.nation}`)} label="Höchster Delegationspeak" value={biggestPeak?.days.length ? biggestPeak.peak : '—'} helper={biggestPeak?.nation || '—'} trend="gleichzeitig anwesend" tone="primary"/>
      <ClickMetric onClick={() => rows[0] && navigate(`/lists?entity=persons&group=nation&nation=${rows[0].nation}`)} label="Meiste Bettennächte" value={rows[0]?.days.length ? rows[0].bedNights : rows[0]?.status === 'zero' ? 0 : '—'} helper={rows[0]?.nation || '—'} trend={`${rows[0]?.share.toLocaleString('de-DE', { maximumFractionDigits: 1 }) || 0} % der Personen`} tone="info"/>
      <ClickMetric onClick={() => highestEz && navigate(`/lists?entity=persons&group=nation&nation=${highestEz.nation}`)} label="Höchster EZ-Anteil" value={highestEz ? `${Math.round(highestEz.ez / (highestEz.ez + highestEz.dz) * 100)} %` : '—'} helper={highestEz?.nation || '—'} trend="Bedarfsstruktur" tone="warning"/>
    </Kpis>
    <DataPanel title={<ChartHeading title="Bedarf nach Nation" subtitle="Bettennächte und Aufenthaltsdauer der Top-Nationen." description="Längere Balken bedeuten mehr belegte Betten über den gesamten Aufenthalt."/>} actions={<span className="text-xs text-[var(--ops-text-muted)]">Top 12 · sortiert nach Bettennächten</span>}>
      {!top.length ? <EmptyState title="Noch keine Nationenanmeldungen"/> : <div className="space-y-2 p-4">{top.map((row, index) => <button type="button" key={row.nation} onClick={() => navigate(`/lists?entity=persons&group=nation&nation=${row.nation}`)} className="grid w-full grid-cols-[2rem_4rem_minmax(12rem,1fr)_5rem_6rem] items-center gap-3 rounded-lg p-1.5 text-left text-xs hover:bg-[var(--ops-surface-elevated)]"><span className="font-mono text-[var(--ops-text-subtle)]">{index + 1}</span><b>{row.nation}</b><span className="relative h-5 overflow-hidden rounded bg-[var(--ops-surface-overlay)]"><i className="absolute inset-y-0 left-0 bg-[var(--ops-primary)]" style={{ width: `${row.bedNights / maxNights * 100}%` }}/><span className="relative z-10 px-2 font-mono font-bold text-white mix-blend-difference">{row.days.length || row.status === 'zero' ? `${row.bedNights} Bettennächte` : '—'}</span></span><span>{row.status === 'zero' ? '0 Zimmer gemeldet' : row.status === 'missing' ? 'Room List fehlt' : row.status === 'conflict' ? 'Room List prüfen' : `${row.count} Pers.`}{row.provisional && row.status !== 'zero' && <small className="block">vorläufig</small>}</span><span>{row.datedCount ? `${row.averageStay.toLocaleString('de-DE', { maximumFractionDigits: 1 })} Nächte Ø` : '—'}</span></button>)}</div>}
    </DataPanel>
    <DataPanel title="Alle Nationen" actions={<StatusChip tone="info">{sourceLabels[source]} · {rows.length} Nationen</StatusChip>}>
      {rows.length > 0 ? <div className="overflow-x-auto"><table className={tableClass} aria-label="Vollständige Nationenübersicht">
        <thead><tr>{['Nation','Personen','Bettennächte','EZ am Peak','DZ am Peak','Meldestand'].map(label => <th key={label} className="px-3 py-2 text-left">{label}</th>)}</tr></thead>
        <tbody>{rows.map(row => {
          const zero = row.status === 'zero';
          const dated = row.days.length > 0 || zero;
          const status = [row.importStatus === 'ERROR' ? 'Fehlerhaft'
            : row.importStatus === 'NO_PREVIEW' ? 'Keine Vorschau'
            : row.importStatus === 'WAITING_FOR_NATION' || row.importStatus === 'NATION_CLARIFICATION' ? 'Klärung offen'
            : row.importStatus === 'APPROVED' ? 'Freigegeben, noch nicht importiert'
            : row.importStatus && row.importStatus !== 'IMPORTED' ? 'Noch nicht bestätigt' : '',
            zero ? (source === 'excel' ? '0 Zimmer gemeldet' : 'Kein operativer Bedarf')
              : row.status === 'missing' ? 'Room List fehlt' : row.status === 'conflict' ? 'Room List prüfen' : '',
            row.provisional && !zero ? 'Vorläufig' : ''].filter(Boolean).join(' · ');
          return <tr key={row.nation} className="border-t border-[var(--ops-divider)]">
            <th scope="row" className="px-3 py-2 text-left">{row.nation}</th>
            <td className="px-3 py-2">{row.count || (zero ? 0 : '—')}</td>
            <td className="px-3 py-2">{dated ? row.bedNights : '—'}</td>
            <td className="px-3 py-2">{dated ? row.ez.toLocaleString('de-DE', { maximumFractionDigits: 2 }) : '—'}</td>
            <td className="px-3 py-2">{dated ? row.dz.toLocaleString('de-DE', { maximumFractionDigits: 2 }) : '—'}</td>
            <td className="px-3 py-2">{status || (row.importStatus === 'IMPORTED' ? 'Importiert' : '—')}</td>
          </tr>;
        })}</tbody>
      </table></div> : projections && <EmptyState title="Keine Nationen für diese Quelle" />}
    </DataPanel>
    <DataPanel title={<ChartHeading title="Aufenthaltsprofil der Top-Nationen" subtitle="Gleichzeitig anwesende Personen je Tag." description="Dunklere Felder bedeuten eine höhere Anwesenheit im Vergleich zum größten Tageswert."/>} actions={<span className="text-xs text-[var(--ops-text-muted)]">Gleichzeitig anwesende Personen</span>}>
      {!top.length || !days.length ? <EmptyState title="Keine Aufenthaltszeiträume vorhanden"/> : <div className="overflow-x-auto p-3"><div className="min-w-max"><div className="grid items-end gap-1 text-[10px] text-[var(--ops-text-subtle)]" style={{ gridTemplateColumns: `6rem repeat(${days.length}, 1.5rem)` }}><span>Nation</span>{days.map((day, index) => <span key={day} className="-rotate-45 origin-bottom-left pb-1">{index % 2 === 0 ? formatDay(day) : ''}</span>)}</div>{top.filter(row => row.days.length || row.status === 'zero').map(row => <button type="button" key={row.nation} onClick={() => navigate(`/lists?entity=persons&group=nation&nation=${row.nation}`)} className="grid items-center gap-1 border-t border-[var(--ops-divider)] py-1 hover:bg-[var(--ops-surface-elevated)]" style={{ gridTemplateColumns: `6rem repeat(${days.length}, 1.5rem)` }}><b className="text-left text-xs">{row.nation}</b>{row.presence.map((count, index) => <span key={days[index]} title={`Nation ${row.nation} · ${formatFullDay(days[index])} · ${count} Personen · Anteil am Tagesmaximum: ${Math.round(count / maxPresence * 100)} %`} className="flex h-5 items-center justify-center rounded-sm text-[9px] font-bold" style={{ background: count ? `color-mix(in srgb, var(--ops-primary) ${Math.max(18, count / maxPresence * 100)}%, var(--ops-surface))` : 'var(--ops-surface-overlay)', color: count / maxPresence > .55 ? 'white' : 'var(--ops-text-muted)' }}>{count || ''}</span>)}</button>)}</div></div>}
    </DataPanel>
    <DataPanel title={<ChartHeading title="Zimmer- und Rollenstruktur" subtitle="EZ und DZ in der Nacht mit dem höchsten bekannten Zimmerbedarf." description={source === 'live' ? 'Länderübergreifend geteilte Zimmer werden anteilig gezählt.' : 'Ungeklärte Zimmerarten bleiben vorläufig.'}/>}><div className="grid gap-2 border-b border-[var(--ops-divider)] px-4 py-3 text-xs sm:grid-cols-2"><span><i className="mr-2 inline-block h-3 w-3 rounded-sm bg-[var(--ops-warning)]"/><b>EZ</b> · benötigte Einzelzimmer</span><span><i className="mr-2 inline-block h-3 w-3 rounded-sm bg-[var(--ops-primary)]"/><b>DZ</b> · benötigte Doppelzimmer</span></div><div className="h-80 p-3"><ResponsiveContainer width="100%" height="100%"><BarChart data={top.filter(row => row.days.length || row.status === 'zero')} layout="vertical" margin={{ left: 20, right: 20 }}><CartesianGrid stroke="var(--ops-divider)" horizontal={false}/><XAxis type="number" stroke="var(--ops-text-muted)" label={{ value: 'Zimmer', position: 'insideBottomRight', offset: -4, fill: 'var(--ops-text-muted)', fontSize: 11 }}/><YAxis type="category" dataKey="nation" width={55} tick={{ fill: 'var(--ops-text-muted)', fontSize: 11 }}/><Tooltip cursor={{ fill: 'var(--ops-surface-overlay)' }} content={<NationTooltip/>}/><Bar dataKey="ez" name="EZ" stackId="rooms" fill="var(--ops-warning)"/><Bar dataKey="dz" name="DZ" stackId="rooms" fill="var(--ops-primary)" radius={[0,4,4,0]}/></BarChart></ResponsiveContainer></div></DataPanel>
  </ViewShell>;
}

function Navigation({ active, onSelect }: { active: ViewKey; onSelect: (key: ViewKey) => void }) {
  return <ContentCard surface="raised" className="overflow-hidden xl:w-[21rem] xl:shrink-0"><div className="border-b border-[var(--ops-divider)] p-4"><SectionHeader title="Analysen" subtitle="Fragestellung auswählen und Zusammenhänge verstehen" /></div><div className="grid gap-2 p-3 sm:grid-cols-3 xl:grid-cols-1" role="tablist">{NAV.map(item => { const Icon = item.icon; return <button key={item.key} type="button" role="tab" aria-selected={active === item.key} onClick={() => onSelect(item.key)} className={clsx('group flex items-center gap-3 rounded-xl border p-3 text-left transition-colors', active === item.key ? 'border-[var(--ops-primary)] bg-[var(--ops-surface-overlay)] shadow-[0_0_0_1px_var(--ops-primary)]' : 'border-[var(--ops-border)] bg-[var(--ops-surface)] hover:bg-[var(--ops-surface-elevated)]')}><span className="rounded-lg bg-[var(--ops-surface-elevated)] p-2 text-[var(--ops-primary)]"><Icon size={19}/></span><span className="min-w-0 flex-1"><b className="block text-sm">{item.label}</b><small className="block leading-5 text-[var(--ops-text-muted)]">{item.question}</small></span><ArrowRight size={16} className="shrink-0 text-[var(--ops-primary)]"/></button>; })}</div></ContentCard>;
}

export function RoomAnalytics() {
  const [params, setParams] = useSearchParams();
  const requested = params.get('view');
  const active: ViewKey = requested === 'hotels' || requested === 'nations' ? requested : 'capacity';
  const requestedSource = params.get('source');
  const initialNationSource = requestedSource === 'excel' || requestedSource === 'live' ? requestedSource : 'import';
  const [nationSource, setNationSource] = useState<NationSource>(initialNationSource);
  const capacity = active === 'capacity';
  const hotelsActive = active !== 'nations';
  const athletesActive = capacity || active === 'nations' && nationSource === 'import';
  const bookingsActive = hotelsActive || nationSource === 'live';
  const hotels = useVisibleRead(readAnalyticsHotels, hotelsActive, planningInterval);
  const events = useVisibleRead(readAnalyticsEvents, capacity, planningInterval);
  const athletes = useVisibleRead(readAnalyticsAthletes, athletesActive, liveInterval);
  const bookings = useVisibleRead(readAnalyticsBookings, bookingsActive, liveInterval);
  const data = useMemo<AnalyticsData>(() => ({
    hotels: hotels.data ?? [], events: events.data ?? [], athletes: athletes.data ?? [], bookings: bookings.data ?? [],
  }), [hotels.data, events.data, athletes.data, bookings.data]);
  const loading = hotelsActive && !hotels.data || capacity && !events.data
    || athletesActive && !athletes.data || bookingsActive && !bookings.data;
  const error = hotels.error || events.error || athletes.error || bookings.error;
  const updatedAt = Math.max(hotelsActive ? hotels.updatedAt ?? 0 : 0, capacity ? events.updatedAt ?? 0 : 0,
    athletesActive ? athletes.updatedAt ?? 0 : 0, bookingsActive ? bookings.updatedAt ?? 0 : 0);
  const updated = updatedAt ? new Intl.DateTimeFormat('de-DE', { hour: '2-digit', minute: '2-digit' }).format(updatedAt) : null;
  const phase = data.bookings.length ? 'Phase 3 · Betrieb' : data.athletes.length ? 'Phase 2 · Durchführung' : 'Phase 1 · Planung';
  const select = (view: ViewKey) => {
    if (view === 'nations' && active !== view) setNationSource(initialNationSource);
    setParams(current => { const next = new URLSearchParams(current); next.set('view', view); return next; });
  };
  return <SplitPageLayout>
    <PageHeader eyebrow="Unterkunftsplanung · Verstehen" title="Analytics" subtitle="Ursachen, Entwicklungen und Kapazitätsrisiken erkennen." meta={<>
      {capacity && !loading && <StatusChip tone={data.bookings.length ? 'primary' : data.athletes.length ? 'info' : 'neutral'}>{phase}</StatusChip>}
      <StatusChip tone="success">Live</StatusChip>
      {updated && <StatusChip tone="neutral">Aktualisiert {updated} Uhr</StatusChip>}
    </>}/>
    {error && <ErrorState title="Daten nicht verfügbar" description="Analytics-Daten konnten nicht geladen werden."/>}
    <SplitPaneLayout sidebar={<Navigation active={active} onSelect={select}/>}>
      <div role="tabpanel">{loading ? !error && <div className="flex h-64 items-center justify-center"><Loader2 className="h-8 w-8 animate-spin text-blue-600"/></div>
        : active === 'capacity' ? <CapacityView data={data}/>
          : active === 'hotels' ? <HotelsView data={data}/>
            : <NationsView data={data} source={nationSource} setSource={setNationSource}/>}</div>
    </SplitPaneLayout>
  </SplitPageLayout>;
}
