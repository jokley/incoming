import { listDisciplines, listGenderOptions, listSportAreas } from '../services/competitionPresentation';
import { useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router';
import { Check, Minus, NotebookPen } from 'lucide-react';
import { api } from '../services/api';
import { useVisibleRead } from '../services/useVisibleRead';
import type { Hotel, RoomBooking } from '../types';
import { ContentCard, EmptyState, ErrorState, LoadingState, PageHeader, SortableTableHead, SplitPageLayout, StatusChip, sortTableRows, type SortState } from '../design-system';
import { createContingentRows, createHotelContactRows, summarizeHotelContactRows, createListRows, filterContingentRows, filterListRows, groupListRows, formatListDates, type ContingentFilters, type ContingentRow, type HotelContactRow, type ListFilters, type ListKind, type ListRow } from '../lists/listEngine';
import { contingentExportColumns, defaultPersonExportKeys, exportContingentsExcel, exportExcel, exportHotelOverviewExcel, hotelExportColumns, personExportColumns } from '../lists/listExports';
import { assignmentWorkspaceHref } from '../services/auditActivity';
import { Tooltip, TooltipContent, TooltipTrigger } from './ui/tooltip';
import { OverviewToolbar, OverviewSummaryHeader, SelectFilter } from './operations-list/OperationsListChrome';

const initialFilters: ListFilters = { search: '', athleteRemark: '', internalNote: '', selection: '', discipline: '', nation: '', role: '', hotel: '', status: '', hint: '', movement: '', period: '', assignedOnly: false };
const initialContingentFilters: ContingentFilters = { search: '', hotel: '', roomType: '', region: '', halfBoard: false, skiRoom: false };
const formatDate = (date: string) => date ? formatListDates(date) : '—';
const roomCode = (value: string) => value.toUpperCase().match(/(?:^|\s|\/)(EZ|DZ|APP)(?=\s|\/|:|$)/)?.[1] || value;
const listColumns: Array<{ key: keyof ListRow & string; label: string }> = ([
  ['room','Zimmer'], ['roomType','Art'], ['roomWish','Zimmerwunsch'], ['name','Name'], ['nation','Nation'], ['gender','Geschlecht'], ['sportArea','Sportbereich'], ['discipline','Disziplin / Event'], ['role','Funktion'], ['stayWindow','Zusatznächte'], ['arrival','Anreise'], ['departure','Abreise'], ['firstMeal','First Meal'], ['lastMeal','Last Meal'], ['specialMeal','Special Meal'], ['lateCheckout','Late Checkout'], ['singleRoomSpecialStatus','EZ-Sonderstatus'], ['fisAccommodationDeviation','Abweichung FIS'], ['specialRateSurcharge','Sondertarif'], ['approvedExtraSingleSurcharge','Zusatz-EZ'], ['surcharge','Mehrpreis'], ['roommate','Zimmerpartner'], ['quotaEvaluation','Einzelnutzung (EZ-Wertung)'], ['athleteRemark','Bemerkung Athlet'], ['internalNote','Bemerkung Intern'],
] as const).map(([key, label]) => ({ key, label }));
const tableClass = 'w-max min-w-full table-auto border-separate border-spacing-0 text-left text-xs [&_:is(th,td)]:max-w-96';
const groupRowClass = 'h-9 border-y border-[var(--ops-border)] bg-[var(--ops-surface-raised)] text-[var(--ops-text)]';
const tableScrollClass = 'min-h-0 min-w-0 flex-1 overflow-auto overscroll-contain [scrollbar-gutter:stable_both-edges]';
const tableHeadClass = 'sticky top-0 z-30 bg-[var(--ops-surface)] shadow-[0_1px_0_var(--ops-border)]';
const dataRowClass = 'h-8 text-[11px] leading-4 hover:bg-[var(--ops-surface-raised)] [&>td]:border-b [&>td]:border-[var(--ops-divider)] [&>td]:overflow-hidden [&>td]:text-ellipsis [&>td]:whitespace-nowrap';
const options = <T,>(rows: T[], get: (row: T) => string) => [...new Set(rows.map(get).filter(value => value && value !== '—'))].sort((a, b) => a.localeCompare(b, 'de'));


type Group = ReturnType<typeof groupListRows>[number];
function GroupSummary({ group }: { group: Group }) {
  const roomRows = new Map<string, ListRow['segments'][number]>(); group.rows.forEach(row => row.segments.forEach(segment=>roomRows.set(`${segment.hotelId}/${segment.room}`,segment)));
  const ez = new Set(group.rows.flatMap(row=>row.segments.filter(segment=>segment.countsAsSingle).map(segment=>`${segment.hotelId}/${segment.room}`))).size;
  return <div className="flex items-center gap-3 text-[10px] font-medium tabular-nums text-[var(--ops-text-muted)]"><span>{new Set(group.rows.flatMap(row=>row.segments.map(segment=>segment.bookingId))).size} Buchungssegmente</span><span>{roomRows.size} Zimmer im Gesamtzeitraum</span><span>{ez} mit EZ-Nutzung</span></div>;
}

export function DataRows({ rows, showHotel, navigate }: { rows: ListRow[]; showHotel: boolean; navigate: ReturnType<typeof useNavigate> }) {
  const segmentValues=(row:ListRow,key:'roomType'|'arrival'|'departure'|'roommate'|'quotaEvaluation')=>(row.segments.length?row.segments:[row]).map((segment,index)=><div key={index} className="min-h-5" title={key==='roomType'?segment.roomType:undefined}>{key==='arrival'||key==='departure'?formatDate(segment[key]):key==='roomType'?roomCode(segment[key]):key==='quotaEvaluation'?(segment[key]==='—'?'—':segment[key]==='EZ'?'Ja':'Nein'):segment[key]}</div>);
  return <>{rows.map((row, index) => <tr key={`${row.id}/${row.segments.map(segment=>segment.bookingId).join('/')}`} className={`${index % 2 ? 'bg-[var(--ops-surface-elevated)]/45' : 'bg-[var(--ops-surface)]'} ${dataRowClass}`}>
    {showHotel && <td className="px-2 py-1">{(row.segments.length?row.segments:[row]).map(segment=><div key={segment.bookingId} className="min-h-5"><button className="font-semibold hover:text-[var(--ops-primary)] hover:underline" onClick={() => navigate(`/hotels?hotelId=${segment.hotelId}`)}>{segment.hotel}</button></div>)}</td>}
    <td className="px-2 py-1">{(row.segments.length?row.segments:[row]).map(segment=><div key={segment.bookingId} className="min-h-5"><button title={segment.roomNote} className="font-medium text-[var(--ops-text-muted)] hover:text-[var(--ops-primary)] hover:underline" onClick={() => navigate(assignmentWorkspaceHref({ bookingId: segment.bookingId, hotelId: segment.hotelId, personId: row.id }))}>{segment.room}</button></div>)}</td>
    <td className="px-2 py-1 text-[10px] font-semibold text-[var(--ops-text-subtle)]">{segmentValues(row,'roomType')}</td>
    <td className="px-2 py-1 text-[10px] font-semibold text-[var(--ops-text-subtle)]">{row.roomWish}</td>
    <td className="whitespace-nowrap px-2 py-1"><button className="text-xs font-bold hover:text-[var(--ops-primary)] hover:underline" onClick={() => navigate(`/athletes?athleteId=${row.id}`)}>{row.name}</button></td>
    <td className="px-2 py-1 font-bold">{row.nation}</td><td className="px-2">{row.gender}</td><td className="px-2">{row.sportArea}</td><td className="px-2 py-1"><span className="block">{row.eventGroups}</span><span title={row.competitionNames || undefined} className="block whitespace-normal text-[10px] text-[var(--ops-text-muted)]">{row.compactDiscipline || row.competitionLabel}</span></td><td className="px-2 py-1 font-semibold">{row.role}</td>
<td className="px-2 py-1"><span className="inline-block max-w-60 whitespace-normal rounded-md bg-[var(--ops-surface-overlay)] px-1.5 py-1 text-[10px] leading-4 text-[var(--ops-text)]" title={`Event: ${row.eventPeriod||'Unklar'} · Unterkunftsfenster: ${row.allowedStay||'Unklar'} · Aufenthalt: ${row.assessedStay||'Unklar'}${row.segments.length>1?` · Segmente: ${row.segments.map(s=>`${s.hotel} ${s.arrival}–${s.departure}: ${s.stayWindow||'keine Zusatznächte'}`).join(' · ')}`:''} · ${row.hotelStayNote||''}`}>{row.stayWindow||'—'}</span></td>
    <td className="px-2 py-1 tabular-nums text-[var(--ops-text-muted)]">{segmentValues(row,'arrival')}</td><td className="px-2 py-1 tabular-nums text-[var(--ops-text-muted)]">{segmentValues(row,'departure')}</td>
    {[row.firstMeal, row.lastMeal, row.specialMeal, row.lateCheckout, row.singleRoomSpecialStatus, row.fisAccommodationDeviation || '—', row.specialRateSurcharge, row.approvedExtraSingleSurcharge, row.surcharge].map((value, cell) => <td key={cell} className="px-2 py-1 text-[var(--ops-text-muted)]">{value}</td>)}
    <td className="px-2 py-1">{segmentValues(row,'roommate')}</td><td className="px-2 py-1">{segmentValues(row,'quotaEvaluation')}</td>
    {[['Bemerkung Athlet', row.athleteRemark], ['Bemerkung Intern', row.internalNote]].map(([label, note]) => <td key={label} className="px-2 py-0.5 text-center">{note !== '—' && <Tooltip><TooltipTrigger asChild><button type="button" aria-label={`${label} zu ${row.name}`} className="inline-flex rounded p-0.5 text-[var(--ops-text-muted)] hover:text-[var(--ops-primary)]"><NotebookPen size={12}/></button></TooltipTrigger><TooltipContent className="max-w-80 whitespace-pre-wrap text-xs">{note}</TooltipContent></Tooltip>}</td>)}

  </tr>)}</>;
}

function PersonsList({ rows: allRows, initialGroup, initialFilters: seededFilters, navigate }: { rows: ListRow[]; initialGroup: ListKind; initialFilters: Partial<ListFilters>; navigate: ReturnType<typeof useNavigate> }) {
  const [filters, setFilters] = useState<ListFilters>({ ...initialFilters, ...seededFilters });
  const [groupBy, setGroupBy] = useState<ListKind>(initialGroup);
  const [sort, setSort] = useState<SortState<keyof ListRow & string>>({ key: initialGroup === 'hotels' ? 'room' : 'name', direction: 'asc' });
  const rows = useMemo(() => filterListRows(allRows, groupBy, filters), [allRows, groupBy, filters]);
  const groups = useMemo(() => groupListRows(rows, groupBy).map(group => ({ ...group, rows: sortTableRows(group.rows, sort, (row, key) => row[key]) })), [rows, groupBy, sort]);
  const displayed = groups.flatMap(group => group.rows);
  const rooms = new Map(rows.flatMap(row=>row.segments.map(segment => [`${segment.hotelId}/${segment.room}`, segment] as const))).values();
  const roomRows = [...rooms]; const ez = new Set(rows.flatMap(row=>row.segments.filter(segment=>segment.countsAsSingle).map(segment=>`${segment.hotelId}/${segment.room}`))).size;
  const update = <K extends keyof ListFilters>(key: K, value: ListFilters[K]) => setFilters(current => ({ ...current, [key]: value }));
  const select = (label: string, key: 'nation' | 'discipline' | 'role' | 'hotel', values: string[]) =>
    <SelectFilter label={label} value={filters[key]} values={values} onChange={value => update(key, value)}/>;
  const toggleSort = (key: keyof ListRow & string) => setSort(current => ({ key, direction: current.key === key && current.direction === 'asc' ? 'desc' : 'asc' }));
  return <div className="flex min-h-0 flex-1 flex-col gap-3">
    <OverviewToolbar search={filters.search} onSearchChange={value => update('search', value)} searchPlaceholder="Person, Bewerb, Zimmer oder Bemerkung suchen" grouping={groupBy} onGroupingChange={value => { setGroupBy(value as ListKind); setSort({key:value === 'hotels' ? 'room' : 'name',direction:'asc'}); update('selection', ''); }} groupingOptions={[{value:'none',label:'Keine'},{value:'hotels',label:'Hotel'},{value:'nations',label:'Nation'},{value:'disciplines',label:'Disziplin'},{value:'roles',label:'Funktion'}]} onExport={columns => exportExcel(displayed, groupBy, columns)} exportColumns={personExportColumns} defaultExportKeys={defaultPersonExportKeys} exportDisabled={!rows.length} filters={<>
      {select('Nation', 'nation', options(allRows, row => row.nation))}{select('Disziplin', 'discipline', listDisciplines)}
      <SelectFilter label="Geschlecht" value={filters.gender ?? ''} values={listGenderOptions} onChange={value => update('gender', value)}/>
      <SelectFilter label="Sportbereich" resetLabel="Alle Sportbereiche" value={filters.sportArea ?? ''} values={listSportAreas} onChange={value => update('sportArea', value)}/>
      {select('Funktion', 'role', options(allRows, row => row.role))}{select('Hotel', 'hotel', [...new Set(allRows.flatMap(row => row.segments.map(segment=>segment.hotel)))].sort((a,b)=>a.localeCompare(b,'de')))}
      <SelectFilter label="Status" value={filters.status} values={[{value:'open',label:'Offen'}, {value:'review',label:'Disposition prüfen'}, {value:'conflict',label:'Stammdaten prüfen'}, {value:'current',label:'Aktuell'}]} onChange={value => update('status', value)}/>
      <SelectFilter label="Hinweise" value={filters.hint} values={[{value:'without-room',label:'Offener Unterkunftsbedarf'}, {value:'no-room',label:'Kein Zimmer benötigt'}, {value:'no-dispo',label:'Nicht disponieren (No Dispo)'}, {value:'single-room',label:'Einzelzimmer'}, {value:'room-change',label:'Zimmerwechsel'}, {value:'surcharge',label:'Mehrpreis'}, {value:'fis-deviation',label:'Abweichung FIS'}, {value:'import',label:'Importänderung'}, {value:'internal',label:'Bemerkung Intern'}, {value:'athlete',label:'Bemerkung Athlet'}]} onChange={value => update('hint', value)}/>
      <SelectFilter label="Bewegung" value={filters.movement} values={[{value:'arrival',label:'Anreise'}, {value:'departure',label:'Abreise'}]} onChange={value => update('movement', value)}/>
      {filters.movement.length > 0 && <SelectFilter label="Zeitraum" value={filters.period} values={[{value:'today',label:'Heute'}, {value:'tomorrow',label:'Morgen'}, {value:'week',label:'Diese Woche'}]} onChange={value => update('period', value)}/>}
      <label className="flex items-center gap-1.5 px-1 text-[11px] font-semibold"><input type="checkbox" checked={filters.assignedOnly} onChange={event => update('assignedOnly', event.target.checked)}/>Nur disponierte</label>
    </>}/>
    <OverviewSummaryHeader metrics={[{id:'persons',label:'Personen',value:new Set(rows.map(row=>row.id)).size,emphasis:true},{id:'segments',label:'Buchungssegmente',value:new Set(rows.flatMap(row=>row.segments.map(segment=>segment.bookingId))).size},{id:'rooms',label:'Zimmer im Gesamtzeitraum',value:roomRows.length},{id:'dz',label:'Zimmer ohne EZ-Wertung',value:Math.max(0,roomRows.length-ez)},{id:'ez',label:'Zimmer mit EZ-Wertung',value:ez},{id:'nations',label:'Nationen',value:new Set(rows.map(row=>row.nation).filter(value=>value!=='—')).size}]}/>
    <ContentCard className="flex min-h-0 flex-1 flex-col overflow-hidden"><TableTitle title="Personen" count={`${new Set(rows.map(row=>row.id)).size} gefilterte Personen`}/>{!groups.length ? <Empty/> : <div className={tableScrollClass}><table className={tableClass}><thead className={tableHeadClass}><tr className="h-8 text-[10px] uppercase tracking-wider text-[var(--ops-text-subtle)]">{groupBy !== 'hotels' && <SortableTableHead column="hotel" label="Hotel" sort={sort} onSort={toggleSort}/>}
      {listColumns.map(column => <SortableTableHead key={column.key} column={column.key} label={column.label} sort={sort} onSort={toggleSort}/>)}</tr></thead>{groups.map(group => <tbody key={group.label}>{groupBy !== 'none' && <tr className={groupRowClass}><td colSpan={listColumns.length + (groupBy !== 'hotels' ? 1 : 0)} className="border-y border-[var(--ops-border)] px-2.5"><div className="flex h-8 items-center justify-between gap-4"><b className="truncate text-[11px]">{group.label} <span className="ml-1 font-medium text-[var(--ops-text-muted)]">· {group.count} Personen</span></b><GroupSummary group={group}/></div></td></tr>}<DataRows rows={group.rows} showHotel={groupBy !== 'hotels'} navigate={navigate}/></tbody>)}</table></div>}</ContentCard>
  </div>;
}

function HotelsList({ hotels, bookings, navigate }: { hotels: Hotel[]; bookings: RoomBooking[]; navigate: ReturnType<typeof useNavigate> }) {
  const allRows = useMemo(() => createHotelContactRows(hotels, bookings), [hotels, bookings]);
  const [search,setSearch]=useState(''), [group,setGroup]=useState('none'), [region,setRegion]=useState<string[]>([]), [service,setService]=useState<string[]>([]), [hotel,setHotel]=useState<string[]>([]);
  const [sort,setSort]=useState<SortState<keyof HotelContactRow & string>>({key:'hotel',direction:'asc'});
  const rows=useMemo(()=>sortTableRows(allRows.filter(row => (!search || Object.values(row).some(value=>String(value).toLocaleLowerCase('de').includes(search.toLocaleLowerCase('de')))) && (!region.length || region.includes(row.region)) && (!hotel.length || hotel.includes(row.hotel)) && (!service.length || service.some(value => value === 'hp' ? row.hasHalfBoard : row.hasSR))),sort,(row,key)=>row[key]),[allRows,search,hotel,region,service,sort]);
  const groups=useMemo(()=>{const map=new Map<string,HotelContactRow[]>(); rows.forEach(row=>{const key=group==='region'?row.region:group==='service'?(row.hasHalfBoard?'HP':'Keine HP'):group==='hotel'?row.hotel:'Alle Hotels'; map.set(key,[...(map.get(key)||[]),row]);}); return [...map];},[rows,group]);
  const totals=summarizeHotelContactRows(rows);
  const toggle=(key:keyof HotelContactRow & string)=>setSort(current=>({key,direction:current.key===key&&current.direction==='asc'?'desc':'asc'}));
  return <div className="flex min-h-0 flex-1 flex-col gap-3"><OverviewToolbar search={search} onSearchChange={setSearch} searchPlaceholder="Hotel, Ort oder Kontakt suchen" grouping={group} onGroupingChange={setGroup} groupingOptions={[{value:'none',label:'Keine'},{value:'hotel',label:'Hotel'},{value:'region',label:'Region'},{value:'service',label:'Verpflegung'}]} onExport={columns => exportHotelOverviewExcel(rows, columns)} exportColumns={hotelExportColumns} exportDisabled={!rows.length} filters={<>
    <SelectFilter label="Hotel" value={hotel} values={options(allRows,row=>row.hotel)} onChange={setHotel}/>
    <SelectFilter label="Region" value={region} values={options(allRows,row=>row.region)} onChange={setRegion}/>
    <SelectFilter label="Ausstattung" value={service} values={[{value:'hp',label:'Halbpension'},{value:'sr',label:'Skiraum'}]} onChange={setService}/>
  </>}/><OverviewSummaryHeader metrics={[{id:'hotels',label:'Hotels',value:rows.length,emphasis:true},{id:'bookings',label:'Buchungen (gesamt)',value:totals.bookings},{id:'rooms',label:'Zimmer (Kontingentsumme)',value:totals.rooms},{id:'regions',label:'Regionen',value:new Set(rows.map(row=>row.region)).size}]}/><ContentCard className="flex min-h-0 flex-1 flex-col overflow-hidden"><TableTitle title="Hotels" count={`${rows.length} gefilterte Hotels · Gesamtzeitraum; Spitzenwerte je Hotel, nicht addierbar`}/>{!rows.length?<Empty/>:<div className={tableScrollClass}><table className={tableClass}><thead className={tableHeadClass}><tr className="h-8 text-[10px] uppercase tracking-wider text-[var(--ops-text-subtle)]">{([['hotel','Hotel'],['region','Region'],['location','Ort'],['contactPerson','Kontakt'],['phone','Telefon'],['email','E-Mail'],['inventoryPeriods','Kontingentintervalle'],['contingents','Kontingente'],['totalRooms','Vereinbarte Zimmer (Kontingentsumme)'],['totalBeds','Vereinbarte Betten (Kontingentsumme)'],['assignedBookings','Buchungen (gesamt)'],['assignedPersons','Personen (eindeutig im Hotel)'],['peakRooms','Spitze belegte Zimmer'],['peakPersons','Spitze Personen'],['peakBlockedBeds','Spitze zusätzlich blockierte Betten'],['hasHalfBoard','HP'],['hasSR','SR']] as const).map(([key,label])=><SortableTableHead key={key} column={key} label={label} sort={sort} onSort={toggle}/>)}</tr></thead>{groups.map(([label,entries])=><tbody key={label}>{group!=='none'&&<tr className={groupRowClass}><td colSpan={17} className="h-8 border-y border-[var(--ops-border)] px-2.5 text-[11px] font-bold">{label} <span className="ml-1 font-medium text-[var(--ops-text-muted)]">· {entries.length} Hotels</span></td></tr>}{entries.map((row,index)=><tr key={row.id} className={`${index%2?'bg-[var(--ops-surface-elevated)]/45':'bg-[var(--ops-surface)]'} ${dataRowClass}`}><td className="px-2 py-1.5"><button className="font-bold hover:text-[var(--ops-primary)] hover:underline" onClick={()=>navigate(`/hotels?hotelId=${row.id}`)}>{row.hotel}</button> <button type="button" className="ml-2 text-[var(--ops-primary)] hover:underline" onClick={() => navigate(`/lists?${new URLSearchParams({entity:'persons',group:'hotel',hotel:row.hotel})}`)}>Belegung</button></td><td className="px-2">{row.region}</td><td className="px-2">{row.location}</td><td className="px-2">{row.contactPerson}</td><td className="px-2">{row.phone}</td><td className="px-2">{row.email}</td><td className="px-2 whitespace-normal">{formatListDates(row.inventoryPeriods)}</td>{[row.contingents,row.totalRooms,row.totalBeds,row.assignedBookings,row.assignedPersons,row.peakRooms,row.peakPersons,row.peakBlockedBeds].map((value,i)=><td key={i} className="px-2 text-right tabular-nums">{value ?? '—'}</td>)}<td className="px-2 text-center">{row.hasHalfBoard?<Check size={14}/>:<Minus size={14}/>}</td><td className="px-2 text-center">{row.hasSR?<Check size={14}/>:<Minus size={14}/>}</td></tr>)}</tbody>)}</table></div>}</ContentCard></div>;
}

function ContingentsList({ hotels, navigate }: { hotels: Hotel[]; navigate: ReturnType<typeof useNavigate> }) {
 const allRows=useMemo(()=>createContingentRows(hotels),[hotels]); const [filters,setFilters]=useState(initialContingentFilters),[group,setGroup]=useState('none'),[sort,setSort]=useState<SortState<keyof ContingentRow & string>>({key:'hotel',direction:'asc'}); const update=<K extends keyof ContingentFilters>(key:K,value:ContingentFilters[K])=>setFilters(current=>({...current,[key]:value})); const rows=useMemo(()=>sortTableRows(filterContingentRows(allRows,filters),sort,(row,key)=>row[key]),[allRows,filters,sort]); const groups=useMemo(()=>{const map=new Map<string,ContingentRow[]>();rows.forEach(row=>{const key=group==='hotel'?row.hotel:group==='region'?row.region:group==='roomType'?row.roomType:'Alle Kontingente';map.set(key,[...(map.get(key)||[]),row]);});return [...map];},[rows,group]); const totals=rows.reduce((sum,row)=>({rooms:sum.rooms+row.totalRooms,beds:sum.beds+row.totalBeds}),{rooms:0,beds:0}); const toggle=(key:keyof ContingentRow&string)=>setSort(current=>({key,direction:current.key===key&&current.direction==='asc'?'desc':'asc'}));
 return <div className="flex min-h-0 flex-1 flex-col gap-3"><OverviewToolbar search={filters.search} onSearchChange={value=>update('search',value)} searchPlaceholder="Hotel, Zimmerart oder Region suchen" grouping={group} onGroupingChange={setGroup} groupingOptions={[{value:'none',label:'Keine'},{value:'hotel',label:'Hotel'},{value:'region',label:'Region'},{value:'roomType',label:'Zimmerart'}]} onExport={columns => exportContingentsExcel(rows, columns)} exportColumns={contingentExportColumns} exportDisabled={!rows.length} filters={<>{<SelectFilter label="Hotel" value={filters.hotel} values={options(allRows,row=>row.hotel)} onChange={value=>update('hotel',value)}/>} {<SelectFilter label="Zimmerart" value={filters.roomType} values={options(allRows,row=>row.roomType)} onChange={value=>update('roomType',value)}/>} {<SelectFilter label="Region" value={filters.region} values={options(allRows,row=>row.region)} onChange={value=>update('region',value)}/>}<label className="flex items-center gap-1 text-[11px]"><input type="checkbox" checked={filters.halfBoard} onChange={e=>update('halfBoard',e.target.checked)}/>HP</label><label className="flex items-center gap-1 text-[11px]"><input type="checkbox" checked={filters.skiRoom} onChange={e=>update('skiRoom',e.target.checked)}/>SR</label></>}/><OverviewSummaryHeader metrics={[{id:'contingents',label:'Kontingente',value:rows.length,emphasis:true},{id:'rooms',label:'Zimmer (Kontingentsumme)',value:totals.rooms},{id:'beds',label:'Betten (Kontingentsumme)',value:totals.beds}]}/><ContentCard className="flex min-h-0 flex-1 flex-col overflow-hidden"><TableTitle title="Kontingente" count={`${rows.length} gefilterte Kontingente · Vereinbarungen je Intervall; Zuweisungen siehe Hotelübersicht`}/>{!rows.length?<Empty/>:<div className={tableScrollClass}><table className={tableClass}><thead className={tableHeadClass}><tr className="h-8 text-[10px] uppercase tracking-wider text-[var(--ops-text-subtle)]">{([['hotel','Hotel'],['roomType','Zimmerart'],['region','Region'],['availableFrom','Von'],['availableUntil','Bis'],['totalRooms','Vereinbarte Zimmer'],['totalBeds','Vereinbarte Betten']] as const).map(([key,label])=><SortableTableHead key={key} column={key} label={label} sort={sort} onSort={toggle}/>)}</tr></thead>{groups.map(([label,entries])=><tbody key={label}>{group!=='none'&&<tr className={groupRowClass}><td colSpan={7} className="h-8 border-y border-[var(--ops-border)] px-2.5 text-[11px] font-bold">{label} <span className="ml-1 font-medium text-[var(--ops-text-muted)]">· {entries.length} Kontingente</span></td></tr>}{entries.map((row,index)=><tr key={row.id} className={`${index%2?'bg-[var(--ops-surface-elevated)]/45':'bg-[var(--ops-surface)]'} ${dataRowClass}`}><td className="px-2 py-1.5"><button className="font-bold hover:text-[var(--ops-primary)] hover:underline" onClick={()=>navigate(`/hotels?hotelId=${row.hotelId}`)}>{row.hotel}</button></td><td className="px-2 font-semibold">{row.roomType}</td><td className="px-2">{row.region}</td><td className="px-2">{formatDate(row.availableFrom)}</td><td className="px-2">{formatDate(row.availableUntil)}</td>{[row.totalRooms,row.totalBeds].map((value,i)=><td key={i} className="px-2 text-right tabular-nums">{value ?? '—'}</td>)}</tr>)}</tbody>)}</table></div>}</ContentCard></div>;
}

function TableTitle({title,count}:{title:string;count:string}) { return <div className="border-b border-[var(--ops-divider)] px-3 py-2"><h2 className="text-xs font-extrabold">{title}</h2><p className="text-[10px] text-[var(--ops-text-muted)]">{count} · read-only Live-Daten</p></div>; }
function Empty(){return <div className="p-5"><EmptyState title="Keine Einträge" description="Passen Sie Suche oder Filter an."/></div>;}

type Entity='persons'|'hotels'|'contingents';
const readListHotels = () => api.getHotels();
const readListBookings = () => api.getRoomAssignments();
const readListAthletes = () => api.getAthletes();
const readListQuotas = () => api.getOfficialQuotaUsage();

export function Lists() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const legacyKind = params.get('kind');
  const requested = legacyKind === 'hotelContacts' ? 'hotels' : legacyKind === 'contingents' ? 'contingents' : params.get('entity');
  const entity: Entity = requested === 'hotels' || requested === 'contingents' ? requested : 'persons';
  const persons = entity === 'persons';
  const hotels = useVisibleRead(readListHotels, true);
  const bookings = useVisibleRead(readListBookings, entity !== 'contingents');
  const athletes = useVisibleRead(readListAthletes, persons);
  const quotas = useVisibleRead(readListQuotas, persons);
  const error = hotels.error || bookings.error || athletes.error || quotas.error;
  const rows = useMemo(() => persons && athletes.data && bookings.data && hotels.data && quotas.data
    ? createListRows(athletes.data, bookings.data, hotels.data, quotas.data) : [],
  [persons, athletes.data, bookings.data, hotels.data, quotas.data]);
  const grouping = params.get('group') || params.get('groupBy');
  const group = grouping === 'nation' ? 'nations' : grouping === 'hotel' ? 'hotels' : 'none';
  const seeded: Partial<ListFilters> = {
    hotel: params.getAll('hotel'), nation: params.get('nation') || '', status: params.get('status') as ListFilters['status'] || '',
    hint: params.get('hint') as ListFilters['hint'] || '', movement: params.get('movement') as ListFilters['movement'] || '',
    period: params.get('period') as ListFilters['period'] || '', assignedOnly: params.get('assignedOnly') === 'true',
  };
  const ready = hotels.data && (entity === 'contingents' || bookings.data && (!persons || athletes.data && quotas.data));
  return <SplitPageLayout density="compact">
    <PageHeader className="px-4 py-2 [&_h1]:text-lg [&_p]:text-[11px]" eyebrow="Operations Center" title="Übersichten" subtitle="Suchen, filtern, gruppieren und exportieren – Bearbeitung erfolgt im zuständigen Fachmodul." meta={<StatusChip tone="neutral">Read-only</StatusChip>}/>
    <div className="flex gap-1 border-b border-[var(--ops-divider)]" role="tablist" aria-label="Entität wählen">
      {([['persons','Personen'],['hotels','Hotels'],['contingents','Kontingente']] as const).map(([id,label])=><button key={id} role="tab" aria-selected={entity===id} onClick={()=>setParams({entity:id})} className={`border-b-2 px-4 py-2 text-xs font-bold ${entity===id?'border-[var(--ops-primary)] text-[var(--ops-primary)]':'border-transparent text-[var(--ops-text-muted)] hover:text-[var(--ops-text)]'}`}>{label}</button>)}
    </div>
    {error && <ErrorState title="Listen konnten nicht geladen werden" description="Bitte laden Sie die Seite erneut."/>}
    {!ready && !error && <LoadingState label="Übersichten werden geladen…"/>}
    {ready && hotels.data && (persons
      ? <PersonsList key={`persons-${params.toString()}`} rows={rows} initialGroup={group} initialFilters={seeded} navigate={navigate}/>
      : entity === 'hotels'
        ? <HotelsList hotels={hotels.data} bookings={bookings.data ?? []} navigate={navigate}/>
        : <ContingentsList hotels={hotels.data} navigate={navigate}/>)}
  </SplitPageLayout>;
}
