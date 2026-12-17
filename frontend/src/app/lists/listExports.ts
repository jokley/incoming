import { listGenderOptions } from '../services/competitionPresentation.ts';
import { formatListDates, segmentListRows, type ContingentRow, type HotelContactRow, type ListKind, type ListRow } from './listEngine.ts';

export const personExportColumns: Array<[keyof ListRow, string]> = [
  ['hotel', 'Hotel'], ['room', 'Zimmer'], ['roomType', 'Zimmerart'], ['roomWish', 'Zimmerwunsch'], ['name', 'Name'],
  ['nation', 'Nation'], ['gender', 'Geschlecht'], ['sportArea', 'Sportbereich'], ['discipline', 'Disziplin / Event'], ['competitionNames', 'FIS-Originaldisziplinen'], ['role', 'Funktion'],
  ['stayWindow','Zusatznächte'], ['hotelStayNote','Hotelhinweis Zusatznächte'], ['eventPeriod','Eventzeitraum'], ['allowedStay','Zulässiger Aufenthalt'], ['assessedStay','Bewerteter Aufenthalt'], ['arrival', 'Anreise'], ['departure', 'Abreise'], ['firstMeal', 'First Meal'],
  ['lastMeal', 'Last Meal'], ['specialMeal', 'Special Meal'], ['lateCheckout', 'Late Checkout'],
  ['accommodationStatus', 'Unterkunftsstatus'], ['singleRoomSpecialStatus', 'EZ-Sonderstatus'], ['fisAccommodationDeviation', 'Abweichung FIS'], ['surcharge', 'Mehrpreis'],
  ['specialRateSurcharge', 'Sondertarif'], ['approvedExtraSingleSurcharge', 'Genehmigtes zusätzliches EZ'], ['roommate', 'Zimmerpartner'],
  ['athleteRemark', 'Bemerkung Athlet'], ['internalNote', 'Bemerkung Intern'],
  ['quotaEvaluation', 'Einzelnutzung (EZ-Wertung)'], ['roomNote', 'Apartmentausnahme'],
];

const download = (blob: Blob, filename: string) => {
  const anchor = document.createElement('a');
  anchor.href = URL.createObjectURL(blob);
  anchor.download = filename;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(anchor.href), 1000);
};
const xml = (text: string) => text.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
const columnName = (index: number) => {
  let name = '';
  for (let value = index + 1; value > 0; value = Math.floor((value - 1) / 26)) name = String.fromCharCode(65 + ((value - 1) % 26)) + name;
  return name;
};

const crcTable = Array.from({ length: 256 }, (_, index) => {
  let value = index;
  for (let bit = 0; bit < 8; bit += 1) value = (value & 1) ? 0xedb88320 ^ (value >>> 1) : value >>> 1;
  return value >>> 0;
});
const crc32 = (bytes: Uint8Array) => {
  let crc = 0xffffffff;
  bytes.forEach(byte => { crc = crcTable[(crc ^ byte) & 0xff] ^ (crc >>> 8); });
  return (crc ^ 0xffffffff) >>> 0;
};
const u16 = (value: number) => [value & 0xff, (value >>> 8) & 0xff];
const u32 = (value: number) => [...u16(value & 0xffff), ...u16(value >>> 16)];

/** Creates a standards-compliant, store-only ZIP container without adding a heavy export dependency. */
function zip(files: Array<[string, string]>) {
  const encoder = new TextEncoder();
  const local: Uint8Array[] = [];
  const central: number[] = [];
  let offset = 0;
  files.forEach(([name, contents]) => {
    const filename = encoder.encode(name);
    const data = encoder.encode(contents);
    const crc = crc32(data);
    const header = [0x50, 0x4b, 0x03, 0x04, ...u16(20), ...u16(0x0800), ...u16(0), ...u16(0), ...u16(0), ...u32(crc), ...u32(data.length), ...u32(data.length), ...u16(filename.length), ...u16(0)];
    local.push(new Uint8Array(header), filename, data);
    central.push(0x50, 0x4b, 0x01, 0x02, ...u16(20), ...u16(20), ...u16(0x0800), ...u16(0), ...u16(0), ...u16(0), ...u32(crc), ...u32(data.length), ...u32(data.length), ...u16(filename.length), ...u16(0), ...u16(0), ...u16(0), ...u16(0), ...u32(0), ...u32(offset), ...filename);
    offset += header.length + filename.length + data.length;
  });
  const end = [0x50, 0x4b, 0x05, 0x06, ...u16(0), ...u16(0), ...u16(files.length), ...u16(files.length), ...u32(central.length), ...u32(offset), ...u16(0)];
  const result = new Uint8Array(offset + central.length + end.length);
  let position = 0;
  for (const chunk of local) { result.set(chunk, position); position += chunk.length; }
  result.set(central, position);
  result.set(end, position + central.length);
  return result;
}

export const hotelExportColumns: Array<[keyof HotelContactRow, string]> = [['hotel','Hotel'],['region','Region'],['location','Ort'],['contactPerson','Ansprechpartner'],['phone','Telefon'],['email','E-Mail'],['hasHalfBoard','HP'],['hasSR','SR'],['contingents','Kontingente'],['inventoryPeriods','Kontingentintervalle'],['totalRooms','Vereinbarte Zimmer (Kontingentsumme)'],['totalBeds','Vereinbarte Betten (Kontingentsumme)'],['assignedBookings','Buchungen (gesamt)'],['assignedPersons','Personen (eindeutig im Hotel)'],['peakRooms','Spitze belegte Zimmer'],['peakPersons','Spitze Personen'],['peakBlockedBeds','Spitze zusätzlich blockierte Betten'],['comment','Kommentar'],['peakBedrooms','Spitze belegte Apartment-Schlafräume'],['apartmentExceptionDays','Tage mit Apartmentausnahmen']];

export const contingentExportColumns: Array<[keyof ContingentRow, string]> = [
    ['hotel','Hotel'],['roomType','Zimmerart'],['region','Region'],['availableFrom','Von'],['availableUntil','Bis'],
    ['totalRooms','Vereinbarte Zimmer'],['totalBeds','Vereinbarte Betten'],['hasHalfBoard','HP'],['hasSR','SR'],
    ['contactPerson','Ansprechpartner'],['phone','Telefon'],['email','E-Mail'],['comment','Kontingent-Kommentar'],
  ];

export const defaultPersonExportKeys: Array<keyof ListRow> = [
  'hotel', 'room', 'roomType', 'name', 'nation', 'gender', 'sportArea', 'discipline', 'role', 'arrival',
  'departure', 'roommate', 'hotelStayNote', 'accommodationStatus',
];

function exportWorkbook<Row extends object>(
  rows: Row[], columns: Array<[keyof Row, string]>, sheetName: string, filename: string,
  display: (row: Row, key: keyof Row) => string,
) {
  if (!columns.length) return;
  const cells = (values: string[], rowNumber: number) => values.map((value, index) => `<c r="${columnName(index)}${rowNumber}" t="inlineStr"><is><t xml:space="preserve">${xml(value)}</t></is></c>`).join('');
  const header = cells(columns.map(([, label]) => label), 1);
  const body = rows.map((row, index) =>
    `<row r="${index + 2}">${cells(columns.map(([key]) => display(row, key)), index + 2)}</row>`).join('');
  const worksheet = `<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1">${header}</row>${body}</sheetData></worksheet>`;
  const files: Array<[string, string]> = [
    ['[Content_Types].xml', '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>'],
    ['_rels/.rels', '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>'],
    ['xl/workbook.xml', `<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="${sheetName}" sheetId="1" r:id="rId1"/></sheets></workbook>`],
    ['xl/_rels/workbook.xml.rels', '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'],
    ['xl/worksheets/sheet1.xml', worksheet],
  ];
  download(new Blob([zip(files)], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }), filename);
}

export function exportExcel(rows: ListRow[], kind: ListKind, selected?: readonly string[]) {
  const columns = personExportColumns.filter(([key]) => selected ? selected.includes(key) : key !== 'roomWish');
  exportWorkbook(segmentListRows(rows), columns, 'Aufenthalte', `listen-${kind}.xlsx`, (row, key) => {
    if (key === 'gender') return listGenderOptions.find(option => option.value === row.gender && row.gender !== '–')?.label ?? '–';
    if (key === 'discipline') return row.compactDiscipline || row.discipline;
    if (key === 'quotaEvaluation') return row.quotaEvaluation === '—' ? '—' : row.quotaEvaluation === 'EZ' ? 'Ja' : 'Nein';
    if (key === 'arrival' || key === 'departure' || key === 'eventPeriod' || key === 'allowedStay' || key === 'assessedStay') {
      return formatListDates(String(row[key] ?? ''));
    }
    return String(row[key] ?? '');
  });
}

export function exportHotelOverviewExcel(rows: HotelContactRow[], selected?: readonly string[]) {
  const columns = hotelExportColumns.filter(([key]) => selected ? selected.includes(key) :
    (key !== 'peakBedrooms' && key !== 'apartmentExceptionDays') || rows.some(row => row.peakBedrooms || row.apartmentExceptionDays));
  exportWorkbook(rows, columns, 'Hotelübersicht', 'hoteluebersicht.xlsx', (row, key) =>
    key === 'inventoryPeriods' ? formatListDates(row.inventoryPeriods) : displayValue(row[key]));
}

export function exportContingentsExcel(rows: ContingentRow[], selected?: readonly string[]) {
  const columns = contingentExportColumns.filter(([key]) => !selected || selected.includes(key));
  exportWorkbook(rows, columns, 'Kontingente', 'kontingente.xlsx', (row, key) =>
    key === 'availableFrom' || key === 'availableUntil' ? formatListDates(row[key]) : displayValue(row[key]));
}

const displayValue = (value: unknown) =>
  typeof value === 'boolean' ? value ? 'Ja' : 'Nein' : String(value ?? '—');
