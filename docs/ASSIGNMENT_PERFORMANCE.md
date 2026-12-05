# Assignment-Performance: Diagnose und Zielarchitektur

## Status und Abgrenzung

Dieses Dokument hält Diagnose, Messwerte und die daraus abgeleiteten isolierten
Performance-Sprints fest. Sprint 2 ergänzt einen kompatiblen Planning-Read, ohne
Businesslogik, Bedienung oder bestehende Standardresponses zu verändern. Die
Aussagen trennen bewusst zwischen:

- **statisch nachgewiesen**: direkt aus Kontrollfluss und Datenstrukturen ableitbar,
- **gemessen**: mit der reproduzierbaren Simulation von 1.500 Personen erhoben,
- **Hypothese**: muss mit demselben PostgreSQL-Snapshot, Produktions-Build und Browser
  bestätigt werden.

## Sprint 1: temporäre Messinstrumentierung

Die Diagnoseinstrumentierung ist standardmäßig aktiv und lässt sich ohne Codeänderung
vollständig abschalten:

- Backend: `ASSIGNMENT_PERFORMANCE_ENABLED=false`
- Frontend beim Build: `VITE_ASSIGNMENT_PERFORMANCE=false`

Sie verändert weder Response-Body noch fachlichen Requestablauf. Assignment- und
Quotenrequests liefern `Server-Timing`, `X-Assignment-Query-Count`,
`X-Response-Size` und `X-Assignment-Measurement`; die Header werden auch bei einem
separat gehosteten Frontend über CORS exponiert. Das Serverlog enthält je Request
Methode, Pfad, Gesamt-/DB-/Phasenzeit, Queryanzahl und Responsegröße.

Der Browser misst für Planning, Quoten und Assignment-Mutationen getrennt Zeit bis
zu den Response-Headern, Lesen des Bodys, `JSON.parse`, gesamte Clientzeit und
Payloadbytes. React-Profilergrenzen erfassen Queue, Hotelübersicht, Hoteldetail und
Quotenbereich jeweils mit Commitanzahl, tatsächlicher Renderdauer und Zeit vom
Renderstart bis zum Commit-Zeitpunkt. Nach zwei Animationsframes werden DOM-Knoten,
optionaler Chromium-Heap und Long Tasks zusammen mit den Serverwerten als
`[Assignment Performance]` ausgegeben. Der vollständige Rohwert wird zusätzlich als
Browser-Event `assignment:performance` veröffentlicht.

`performance.memory` und die Long-Tasks-API sind optionale Browser-APIs. Fehlen sie,
bleiben die Heapwerte leer beziehungsweise die Long-Task-Werte bei null; die übrigen
Messungen laufen weiter. Parallel laufende Planning- und Quotenrequests erhalten
jeweils einen eigenen Messbericht. React-Commits innerhalb überlappender
Requestfenster erscheinen bewusst in beiden Berichten, weil beide Requests zu diesem
sichtbaren Commit beitragen können.

Der vorliegende Lauf liefert eine belastbare Größenordnung, aber noch keine p95-
Verteilung. Die Instrumentierung stellt getrennte Request- und Subtree-Messfenster
bereit, aggregiert bewusst keine Durchläufe und ersetzt für Folgemessungen weder
einen identischen PostgreSQL-Snapshot noch ein kontrolliertes Browserprofil.

## Messergebnis: 1.500 Personen

| Request / Phase | Messwert |
| --- | ---: |
| Planning View – Client gesamt | ca. 21 s |
| Planning View – Server gesamt | ca. 17 s |
| Planning View – Datenbank | ca. 194 ms |
| Planning View – Serialisierung | ca. 2,9 s |
| Planning View – Payload | 148 MB |
| Planning View – `JSON.parse` | 624 ms |
| Planning View – Netzwerk/Body Read | 3,9 s |
| Official Quotas – Server vor/nach Optimierung | 19,3 s / 181 ms |
| Official Quotas – Datenbank vor/nach Optimierung | 17,6 s / 61 ms |
| Official Quotas – SQL-Queries vor/nach Optimierung | 1.889 / 3 |

Die React-Commit-Zeiten von Queue und Hotelübersicht waren im selben Lauf
unkritisch. Damit sind die folgenden Aussagen Architekturentscheidungen auf Basis
dieser Messung und nicht mehr nur statische Hypothesen. Für belastbare p95-Werte und
die Skalierung bis 5.000 Personen bleibt die dokumentierte Messmatrix erforderlich;
die Größenordnung und die Trennung der Engpässe sind bei 1.500 Personen jedoch
bereits eindeutig.

## Official-Quotas-Optimierung

Dieser isolierte Sprint ändert ausschließlich den internen Datenzugriff von
`GET /api/fis/official-quotas`. API-Pfad, Filterparameter, Response-Struktur,
Sortierung und Quotenregeln bleiben unverändert.

### Vorher/Nachher

| Messwert | Vorher, Simulation 1.500 | Nachher |
| --- | ---: | ---: |
| SQL-Queries | 1.889 | höchstens 3 |
| Serverzeit | 19,3 s | 181 ms |
| Datenbankzeit | 17,6 s | 61 ms |
| Payloadgröße | Referenz | unverändert |
| Response | Referenz | per Regressionstest fachlich identisch abgesichert |

Die neue Queryanzahl ist strukturell unabhängig von der Personenzahl: eine Query
lädt den gefilterten Roster, eine Query alle zugehörigen Booking-Memberships samt
persistiertem `counts_as_single` und eine Query alle Approval-Daten samt
Session-Schlüssel. Bei einem leeren Roster entfällt die Membership-Query.

Der Nachher-Lauf mit derselben Simulation bestätigt, dass Official Quotas mit
181 Millisekunden Server- und 61 Millisekunden Datenbankzeit abgeschlossen ist.

### Technische Entscheidung

Die bisherige Schleife führte pro Official eine Membership-Abfrage aus und für
Personen mit Einzelzimmeranspruch ein zweites Mal. Zusätzlich löste der Zugriff auf
`membership.room_booking` Lazy Loads aus. Die Implementierung lädt nun alle
Membership-/Booking-Paare in einem geordneten Set und baut daraus eine
`athlete_id → counts_as_single`-Map. Bei inkonsistenten Legacy-Daten mit mehreren
Memberships gewinnt weiterhin die erste Membership; die Ordnung wird jetzt explizit
über deren Primärschlüssel stabilisiert.

Approvals werden ebenfalls in einer einzigen Join-Abfrage mit Nation und Disziplin
der Session geladen. Die bestehende Python-Quotenberechnung, Gender-Normalisierung,
Entitlement-Auswertung und Statusbildung bleiben unangetastet. Es wurde kein Index
ergänzt: Nach der Reduktion auf höchstens drei Queries gibt es ohne realen
`EXPLAIN (ANALYZE, BUFFERS)`-Nachweis keinen Grund für zusätzliche Write-Kosten.

## Sprint 2: erster vertikaler Planning-Schnitt

### Tatsächlicher Bedarf des initialen Responses

Die Codepfade der Assignment-Seite verwenden beim initialen Rendern Timeline,
Einheiten, Hotels, Slots und bestehende Buchungen. `validationByUnit` wird dagegen
ausschließlich benötigt, wenn eine Einheit gezogen oder per Schnellaktion einem
Hotel beziehungsweise Zimmertyp zugewiesen wird. Trotzdem enthielt der initiale
Response bisher für jede Einheit und jede Einzelpersonen-Variante die Validierung
gegen jeden Slot. Dieser später benötigte Teil erklärt die multiplikative
Berechnung und den überwiegenden Anteil der 148 MB.

### Architekturentscheidung

Der bestehende Planning-Endpunkt erhält den optionalen Parameter
`includeValidations=false`. Nur die Assignment-Seite nutzt diese schlanke Variante;
ohne Parameter liefert der Endpunkt aus Kompatibilitätsgründen weiterhin den
vollständigen bisherigen Response. Ein ergänzender Read liefert die Validierungen
für genau einen bestehenden Validation-Key on demand.

Der Client startet diesen Read beim Drag-Start und dedupliziert parallele Requests
für denselben Key. Schnellzuweisung und Drop warten bei Bedarf auf denselben Request.
Die Ergebnisse gelten nur für den aktuellen Planning-Snapshot und werden bei jedem
Full Refresh verworfen. Bedienung, Drop-Prüfung, Fehlermeldungen und serverseitige
Businessregeln bleiben damit erhalten; lediglich der Zeitpunkt der bereits
existierenden Berechnung verschiebt sich vom Seitenaufruf zur tatsächlichen Nutzung.

Dies ist der kleinste vertikale Schnitt mit hohem Nutzen: Die vorhandene
Planning-Projektion, Slotdarstellung, Mutationen und Full-Refresh-Semantik bleiben
bestehen. Die Validierungslogik wurde lediglich in eine gemeinsam verwendete
Funktion extrahiert, sodass Full Response und On-demand-Response nachweislich
dieselben Ergebnisse liefern.

### Alternativen

| Alternative | Gewinn | Aufwand/Risiko | Entscheidung |
| --- | --- | --- | --- |
| Nur Response komprimieren | reduziert Transfer, nicht 17 s Serverarbeit | niedrig, aber symptomatisch | verworfen |
| Alle Hotel-Details lazy laden | weitere Payloadreduktion möglich | deutlich größerer UI-/State-Schnitt | zurückgestellt |
| Planning-Endpunkt standardmäßig ändern | gleicher technischer Gewinn | bricht unbekannte Bestandsclients | verworfen |
| Validierungen cachen/vorberechnen | wiederholte Reads eventuell schneller | Invalidierung und Speicherkomplexität | verworfen |
| Delta-Responses oder Revisionen | später sinnvoll | außerhalb dieses Sprints | zurückgestellt |
| Queue-Pagination/Virtualisierung | kein gemessener Backendgewinn | unnötige UX-Komplexität | verworfen |

### Vorher/Nachher-Messung

| Messwert | Vorher, 1.500 Personen | Nachher |
| --- | ---: | ---: |
| Client gesamt | ca. 21 s | mit identischem Snapshot zu messen |
| Server gesamt | ca. 17 s | mit identischem Snapshot zu messen |
| Datenbank | ca. 194 ms | mit identischem Snapshot zu messen |
| Serialisierung | ca. 2,9 s | mit identischem Snapshot zu messen |
| Payload | ca. 148 MB | mit identischem Snapshot zu messen |
| SQL-Queries | 3 | mit identischem Snapshot zu messen |

Die Nachher-Werte werden nicht aus einem kleinen Testdatensatz hochgerechnet. Die
bestehende Instrumentierung erfasst den schlanken Planning-Request und jeden
On-demand-Validation-Request getrennt. Der verbindliche Nachher-Lauf erfolgt mit
demselben 1.500-Personen-Snapshot; die Regressionstests sichern bereits ab, dass
Slim Response und Full Response bis auf `validationByUnit` identisch sind und dass
gezielte Validierungen exakt den bisherigen Matrixeinträgen entsprechen.

## Aktualisierte Architekturentscheidung

### Kurzantwort

Der größte strukturelle Engpass ist bestätigt: der Vertrag von
`GET /api/assignments/planning-view`: Der Server berechnet für **jede Einheit** und
noch einmal für **jede Person als Teilvariante** die Zulässigkeit gegen **jeden
physischen Zimmerslot**, serialisiert die vollständige Matrix und der Client ersetzt
nach fast jeder Mutation den gesamten Planning-Snapshot. Damit wachsen Berechnung,
Payload und Netzwerk gemeinsam statt unabhängig voneinander. Von rund 17 Sekunden
Serverzeit entfallen nur etwa 194 Millisekunden auf SQL und 2,9 Sekunden auf
Serialisierung. Der dominante Rest liegt damit in der übrigen serverseitigen
Projektion und Validierungsarbeit; die 148-MB-Response belastet zusätzlich Transfer
und Parsing.

Die Quotenansicht war ein separater Datenbankengpass und ist nach der Reduktion von
1.889 auf drei Queries mit 181 Millisekunden Serverzeit abgeschlossen. Ihre Lösung
wird deshalb nicht mit dem Planning-Schnitt vermischt.

Die ursprüngliche Frontend-Priorität wird dagegen widerlegt: React-Commit-Zeiten,
Queue und Hotelübersicht sind bei 1.500 Personen nicht relevant. Virtualisierung,
zusätzliche Memoisierung und Komponentenrefactorings würden derzeit nicht den
gemessenen kritischen Pfad verbessern.

## 1. Verarbeitete Datenmengen und Komplexität

### Reproduzierbare Simulation

Die Simulation erzeugt deterministisch 1.500 Personen. Davon wünschen 20 Prozent
ein Einzelzimmer. Für die automatische Belegung entstehen nominell etwa 900
Buchungseinheiten (300 Singles plus ungefähr 600 Paare), sofern genügend Inventar
existiert. Die Planning-Projektion gruppiert Personen jedoch anhand des importierten
Partnernamens. Die simulierten Personen besitzen keinen solchen Partnernamen; daher
kann die Planning-View in diesem Datensatz bis zu **1.500 projizierte Einheiten**
erzeugen, auch wenn zwei Personen in derselben Buchung liegen. Dieser Unterschied
muss im Messlauf explizit gezählt werden.

Seien:

- `P` = Personen,
- `U` = projizierte Einheiten,
- `O` = Summe der Personen über alle Einheiten (typisch ungefähr `P`),
- `S` = Summe aller physischen Zimmerslots (`room_count` über Inventare),
- `B` = Buchungen.

Die Response enthält ungefähr:

- `U` vollständige Einheiten und `P` Personenobjekte,
- `S` Slotobjekte, `B` Buchungen und nochmals die zugewiesenen Personenobjekte,
- `(U + O) × S` Validierungsergebnisse, weil pro Einheit und pro einzelner
  Teilvariante alle Slots bewertet werden.

Bei `U = O = 1.500` sind das `3.000 × S` Validierungszeilen. Schon bei 500 Slots
entstehen 1,5 Millionen, bei 1.000 Slots 3 Millionen Ergebnisse. Die Anzahl Hotels
(etwa 100) ist dafür nur ein indirekter Indikator; entscheidend ist die Summe der
Zimmer, nicht die Hotelanzahl. Die tatsächlichen Werte müssen aus dem Response bzw.
per SQL erhoben werden und dürfen nicht aus der Simulationserfolgsmeldung geschätzt
werden.

### Wiederholte Arbeit

- Initial werden Planning-View und die vollständige Athletenliste parallel geladen;
  ein separater Effekt lädt zusätzlich die Quotenansicht.
- Zuweisen, vollständiges Ausbuchen, Teil-Ausbuchen und Änderung des EZ-Status führen
  nach der Mutation jeweils wieder eine vollständige Planning-View und die
  Quotenansicht aus.
- Die Planning-View enthält Personendetails sowohl in Einheiten als auch in
  Buchungs-Occupants. `getAthletes()` liefert dieselben Personen beim Initialladen
  ein weiteres Mal.
- Filterung der Queue ist clientseitig linear in `U`; synchronisierte Hotelfilterung
  traversiert zusätzlich Hotels, Slots, Buchungen und Occupants.
- Quoten-Derivate traversieren die Planning-Hotels mehrfach. `useMemo` verhindert
  dies bei unveränderter Planning-Referenz, aber jeder Full Refresh erzeugt
  erwartungsgemäß neue Referenzen und berechnet alles erneut.

## 2. Backend-Diagnose nach dem Messlauf

### Planning View

Die Datenbank ist mit rund 194 Millisekunden weder Optimierungsziel noch Erklärung für
etwa 17 Sekunden Serverzeit. Auch die isolierte Optimierung der Serialisierung würde
höchstens den gemessenen 2,9-Sekunden-Anteil adressieren. Der dominante Anteil ist
die Materialisierung der Planning-Projektion einschließlich der vollständigen
Validierungsmatrix. Diese Diagnose passt zur statisch ermittelten Komplexität
`(U + O) × S` und wird durch die 148-MB-Response bestätigt.

Die Phasen sind nicht vollständig additiv als CPU-Profil zu interpretieren; aus den
vorliegenden Messgrenzen ergibt sich aber eine belastbare Obergrenze: Nach Abzug von
DB und Serialisierung verbleiben rund 13,9 Sekunden Serverzeit. Vor der Umsetzung
wird dieser Anteil im Planning-Contract-Sprint noch in Projektion und Validierung
getrennt, damit der Vorher-/Nachher-Nachweis eindeutig bleibt.

### Official Quotas

Official Quotas ist nach der set-basierten Umstellung abgeschlossen: drei Queries,
61 Millisekunden Datenbankzeit und 181 Millisekunden Serverzeit. Der Endpunkt bleibt
als erfolgreiche Referenz für isolierte, messwertgetriebene Änderungen dokumentiert.

### Datenbank und Indizes

Planning und Quoten dürfen nicht gemeinsam als „Datenbankproblem“ behandelt werden.
Für Planning wäre eine breite Indexkampagne wirkungslos. Für Quoten werden zuerst die
N+1-Roundtrips entfernt; erst anschließend entscheiden die verbleibenden Querypläne
über gezielte Indizes. Damit wird vermieden, 1.889 schlechte Einzelabfragen lediglich
schneller auszuführen.

## 3. Frontend-Diagnose nach dem Messlauf

Die getrennten Profilergrenzen zeigen keine relevanten Commit-Kosten für Queue und
Hotelübersicht. Der Browser wartet überwiegend auf Server, Transfer und Parsing;
React ist bei 1.500 Personen nicht der kritische Pfad. Die bestehende lokale
State-Struktur und die Anzahl der Setter rechtfertigen daher aktuell weder ein
Refactoring noch zusätzliche Memoisierung.

`JSON.parse` benötigt 624 Millisekunden und ist damit messbar, aber gegenüber
23,6 Sekunden Clientgesamtzeit sekundär. Ein Web Worker würde höchstens diesen
Teil verschieben und die 148-MB-Allokation nicht beseitigen. Die richtige
Frontendmaßnahme ist deshalb zunächst, einen wesentlich kleineren Read-Vertrag zu
konsumieren, nicht denselben Full Snapshot anders zu verarbeiten.

Virtualisierung bleibt eine mögliche spätere Skalierungsmaßnahme für 3.000–5.000
Personen. Sie wird erst priorisiert, wenn erneute Profiler-, DOM-, Heap- oder
Long-Task-Messungen einen Frontendengpass zeigen. Für den nächsten Sprint ist sie
aufgrund der Messwerte ausdrücklich zurückgestellt.

## 4. Verbindlicher Messplan vor Umsetzung

### Datensatz und Szenarien

Ein PostgreSQL-Snapshot wird einmal aufgebaut und für alle Läufe unverändert
verwendet. Zu protokollieren sind `P`, `U`, `O`, `S`, `B`, Hotels, Response-Bytes
und Browser-Hardware. Mindestens drei Größen (1.500, 3.000, 5.000 Personen) werden
getestet, damit lineares von multiplikativem Wachstum unterscheidbar wird.

Pro Größe werden mindestens diese Aktionen je zehnmal ausgeführt und **Einzelwerte
statt nur Mittelwerte** gespeichert:

1. kaltes und warmes Öffnen von Assignments,
2. Queue-Suche und jeder Filtertyp,
3. Hotel öffnen und zurück,
4. Drag über mehrere Hotels/Zimmer ohne Drop,
5. Zuweisen, Teil-Ausbuchen, vollständiges Ausbuchen, EZ-Umschalten.

Erfasst werden Median, p95 und Maximum für:

- TTFB, Download, JSON-Parse und Response-Bytes je Request,
- Serverphasen API/DB/Assignment/Rooms/Serialization und Queryanzahl,
- React-Commit-Dauer und Commits pro Interaktion,
- Long Tasks, maximale DOM-Node-Anzahl und Heap vor/nach Refresh,
- `EXPLAIN (ANALYZE, BUFFERS)` der tatsächlich teuersten SQL-Statements.

Für Folgeläufe bleiben die vorhandenen Profiler-Grenzen um Queue, Hotelgrid,
Hoteldetail und Quotenbereich aktiv; für eine tiefergehende Ursachenanalyse kann
ergänzend der React DevTools Profiler verwendet werden.

### Entscheidungsschwellen

- Dominiert `assignment`/`serialization` oder die Response-Größe: zuerst
  Planning-Vertrag und Validierungsarchitektur ändern.
- Dominiert DB bei hoher Queryanzahl: Quoten-N+1 bzw. konkrete Querypläne beheben.
- Ist API schnell, aber Commit/Long Tasks hoch: Queue/Room-Liste virtualisieren.
- Ist nur der Refresh nach Mutationen langsam: Delta-/Revisionsvertrag priorisieren.
- Caching wird nur verfolgt, wenn wiederholte identische Reads einen relevanten
  Anteil haben und Invalidierung eindeutig definiert werden kann.

## 5. Neu priorisierte Maßnahmen

### Größter Architekturhebel: Planning-Read-Modell zerlegen

Der größte absolute Gewinn kommt nicht aus einer schnelleren SQL-Abfrage, einem
zusätzlichen Index oder React-Tuning, sondern aus dem Entfernen der vollständigen
`(U + O) × S`-Validierungsmatrix aus dem initialen Planning-Response.

Die Zielarchitektur besteht aus drei revisionierten, fachlich autoritativen Reads:

1. **Planning-Übersicht:** Einheiten, Hotel-/Kapazitätssummen und die Daten der
   initial sichtbaren Arbeitsfläche. Keine vollständige Slot-Validierungsmatrix.
2. **Hotel-Detail:** Slots und Buchungen genau des geöffneten Hotels. Dadurch werden
   nicht gleichzeitig alle Zimmer aller Hotels übertragen.
3. **On-demand-Validierung:** Zulässigkeit nur für die aktuell ausgewählte oder
   gezogene Einheit gegen das relevante Hotel beziehungsweise dessen Slots. Die
   Regeln bleiben ausschließlich auf dem Server.

Diese Zerlegung adressiert gleichzeitig den ungefähr 13,9 Sekunden großen
Berechnungsanteil, den 2,9-Sekunden-Serialisierungsanteil und einen Großteil der
148-MB-Payload. Deshalb ist sie der wirkungsvollste Architekturbaustein. Der erste
vertikale Schnitt muss eine deutliche, gemessene Größenreduktion gegenüber der
148-MB-Baseline zeigen; ein verbindliches Byte- und Zeitbudget wird erst anhand des
Prototyps mit identischem Datensatz festgelegt.

Eine Planning-Revision ist Bestandteil des Vertrags, nicht optionale Zusatztechnik.
Sie verhindert, dass parallel geladene Hotel-Details oder Validierungen nach einer
Zuweisung auf einem veralteten Stand angewendet werden.

### Erster Umsetzungsschritt: Quoten-N+1 eliminieren

Obwohl der Planning-Vertrag den größten Architekturgewinn verspricht, sollte die
Quotenabfrage als **erster kleiner Implementierungssprint** umgesetzt werden. Die
Ausgangsmessung war eindeutig (1.889 Queries, 17,6 Sekunden DB-Zeit), der fachliche Vertrag
kann unverändert bleiben und die Komplexität ist deutlich niedriger als bei der
Planning-Zerlegung.

Der Sprint soll Memberships, Buchungen und Approvals set-basiert laden beziehungsweise
aggregieren. Konkrete Indizes werden nur anhand von `EXPLAIN (ANALYZE, BUFFERS)` der
resultierenden wenigen Queries ergänzt. Akzeptanzkriterien sind identische
Quotenresultate, eine konstante beziehungsweise kleine Queryanzahl unabhängig von
der Personenzahl und ein Vorher-/Nachher-Lauf mit demselben Snapshot.

Diese Reihenfolge ist kein Widerspruch: **größter Architekturhebel** ist die
Planning-Zerlegung; **bestes erstes Kosten-Nutzen-Paket** ist die Quotenabfrage.

### Danach: Planning-Vertrag als vertikaler Schnitt

Der zweite Umsetzungssprint liefert zunächst nur Übersicht und Hotel-Detail mit
Revision. Der bestehende Full Read bleibt während der Migration als Vergleichs- und
Fallbackpfad verfügbar. Erst wenn Response-Größe, Serverphasen und fachliche
Gleichheit belegt sind, folgt die On-demand-Validierung. So wird nicht gleichzeitig
Backendvertrag, gesamter Clientzustand und Mutationsmodell umgestellt.

### Später: Delta-Response nach Mutationen

Mutation-Deltas bleiben architektonisch sinnvoll, sind aber nicht der erste Schritt.
Solange jeder Mutationsabschluss den 23,6-Sekunden-Full-Refresh auslöst, würden sie
einen hohen Nutzen haben; ein sicherer Delta-Vertrag benötigt jedoch dieselbe
Revisionierung und dieselben feingranularen Ressourcen wie das neue Read-Modell.
Deshalb folgt er **nach** der Planning-Zerlegung und verwendet deren Verträge, statt
eine parallele Übergangsarchitektur zu schaffen.

### Aufgrund der Messung zurückgestellt

- **Virtualisierung von Queue und Hotelübersicht:** Commit-Zeiten sind unkritisch.
  Erneut bewerten erst bei höheren Datenmengen, auffälligen Long Tasks oder stark
  wachsender DOM-/Heap-Nutzung.
- **Zusätzliche Memoisierung, `React.memo` und Callback-Refactorings:** kein
  gemessener React-Engpass; aktuell nur Komplexität ohne relevanten Gewinn.
- **Server-side Filtering und Pagination:** nicht nötig, um die aktuell gemessenen
  148 MB zu lösen; diese stammen primär aus Slots und Validierungen. Als spätere
  Skalierungsgrenze für 3.000–5.000 Einheiten erneut messen.
- **Caching:** würde rund 17 Sekunden Berechnung nur verdecken und erfordert schwierige
  Invalidierung. Erst nach einem kleinen, revisionierten Read-Modell prüfen.
- **Hintergrundberechnung/Web Worker:** verschiebt die falsche Arbeit. `JSON.parse`
  kostet 624 Millisekunden, nicht 23,6 Sekunden; die Payload darf nicht dauerhaft
  148 MB groß bleiben.
- **Kompression als Hauptmaßnahme:** kann die 3,9 Sekunden Transfer reduzieren,
  beseitigt aber weder serverseitige Matrixberechnung noch Serialisierung und
  Browserobjekte.
- **Breite Indexkampagne:** Planning verbringt nur rund 194 Millisekunden in der DB.
  Indizes sind ausschließlich Teil der gezielten Quoten-Queryarbeit.

## 6. Gegenüber der ursprünglichen Diagnose

### Bestätigt

1. Die vollständige Unit-/Teilunit-×-Slot-Matrix ist die zentrale Skalierungsgrenze
   der Planning-View.
2. Der Full-Snapshot koppelt Berechnung, Serialisierung, Transfer und Parsing.
3. Die Quotenberechnung enthält ein relevantes N+1-Problem.
4. Blindes Caching, Client-Regelduplikation und klassische Pagination bleiben keine
   geeigneten Primärlösungen.

### Präzisiert

1. „Backend“ ist kein einheitlicher Flaschenhals: Planning ist überwiegend Python-
   Projektion/Validierung, Quoten sind überwiegend Datenbank-Roundtrips.
2. Serialisierung ist mit 2,9 Sekunden relevant, aber nicht isoliert zu optimieren.
   Sie ist eine Folge der Matrixgröße und verschwindet weitgehend mit dem kleineren
   Vertrag.
3. Netzwerk ist mit 3,9 Sekunden relevant, aber ebenfalls Symptom der 148-MB-
   Response. Kompression allein wäre daher nur Schadensbegrenzung.
4. `JSON.parse` ist mit 624 Millisekunden sichtbar, aber kein Primärengpass.

### Widerlegt

1. Queue und Hotelübersicht sind bei 1.500 Personen kein relevanter Renderengpass.
2. Virtualisierung ist für den nächsten Sprint nicht gerechtfertigt.
3. Zusätzliche `useMemo`-/`useCallback`-/`React.memo`-Arbeit hat derzeit keine
   messbare Priorität.

## 7. Verbindliche Sprintfolge

1. **Quoten-Query-Sprint (abgeschlossen):** N+1 set-basiert eliminiert; identische
   Fachresultate und höchstens drei Queries sind regressionsgesichert. Server- und
   DB-Nachher-Zeit sind mit 181 beziehungsweise 61 Millisekunden bestätigt.
2. **Validation-Schnitt (implementiert):** Initialrequest ohne Matrix und gezielte
   Validierungen on demand; Full Response bleibt als Kompatibilitäts-Referenz.
3. **Planning-Recheck:** schlanken Initialrequest und typische Validation-Reads mit
   1.500 Personen erneut messen. Nur ein danach belegter Restengpass rechtfertigt
   einen weiteren Hotel-Detail-/Read-Contract-Schnitt.
4. **Mutation-Sprint:** später atomare, revisionierte Deltas auf Basis derselben Ressourcen;
   Full Refresh als Konflikt-Fallback beibehalten.
5. **Skalierungs-Recheck:** 1.500/3.000/5.000 Personen erneut messen. Nur wenn DOM,
   Heap, Long Tasks oder Commits dann relevant werden, Virtualisierung beziehungsweise
   serverseitige Queue-Filterung einplanen.

Vor jedem Sprint bleibt die bestehende Funktionalität Referenz. Keine Information
wird entfernt; sie wird bei Bedarf über fachlich konsistente, revisionierte Reads
geladen. Diese Entscheidung optimiert zuerst die beiden gemessenen Engpässe und
stellt alle nicht belegten Frontendmaßnahmen bewusst zurück.

## Buchungssprint: bestätigte Änderungen gezielt synchronisieren

Der alte Ablauf wartete nach der Mutation auf Planning, Athletenliste und
Quoten. Der Buchungspfad nutzt jetzt einen Read für betroffene Dispositionseinheiten
und Hotels. Die Antwort der Mutation bestimmt den Bereich. Beim externen
Ersatz gehören das bisherige Hotel und die verbleibenden Bewohner dazu.
Die verfügbaren Zimmer und Aufenthaltsabdeckungen stammen aus derselben
Backendprojektion wie beim vollständigen Lesen. Die Partnersuche liest
weiterhin die benötigten Gruppierungsfelder eventweit. Vollständige Personendaten
und Zimmer werden nur für den gewählten Bereich projiziert.

Planning-Reads derselben Browserinstanz werden in Reihenfolge verarbeitet.
Der Server hält die gezielte Projektion über die bestehende
Unterkunftssperre konsistent. Die On-demand-Prüfung wird nach bestätigten
Änderungen invalidiert. Die Quoten- und Personenbewertung folgt im Hintergrund.
Bei einem Lesefehler weist die Oberfläche auf den veralteten Bereich und die
Wiederholungsmöglichkeit hin. Eine bereits bestätigte Mutation bleibt erfolgreich.

### Vergleich im isolierten PostgreSQL-Test

1.500 synthetische Personen, 20 Hotels, 1.145 Stellplätze, zehn Läufe je Aktion
nach einem Warm-up. Angaben in Millisekunden als Median / empirisches p95 / Maximum.
Bei zehn Läufen ist das p95 nach Nearest Rank identisch mit dem Maximum.
Der Referenzpfad ist Mutation plus Maximum der drei separat gemessenen alten
Reads. Der neue Pfad ist Mutation plus gezielter Read. Das sind API-Zeitmaße
ohne Browser-Rendering, HTTP-Netzlaufzeit oder konkurrierende Last.

| Aktion | Mutation | Alter API-Pfad | Neuer API-Pfad |
| --- | ---: | ---: | ---: |
| Einzelperson zuweisen | 39 / 49 / 49 | 348 / 846 / 846 | 88 / 234 / 234 |
| Paar zuweisen | 35 / 175 / 175 | 357 / 940 / 940 | 96 / 408 / 408 |
| Partner hinzufügen | 31 / 67 / 67 | 327 / 468 / 468 | 92 / 201 / 201 |
| EZ-Nutzung ändern | 12 / 14 / 14 | 332 / 473 / 473 | 72 / 214 / 214 |
| Ausbuchen | 11 / 30 / 30 | 336 / 510 / 510 | 79 / 358 / 358 |
| Extern buchen | 37 / 79 / 79 | 322 / 377 / 377 | 86 / 257 / 257 |

Für externe Aufenthalte wurde der Testdatensatz um ein externes Hotel
erweitert. Die Messung beginnt beim Speichern nach der verbindlichen
Vorschauentscheidung.

Beispiel Einzelzuweisung mit Antwortgrößen ohne Kompression.

| Read | Median / p95 / Max in ms | SQL-Anweisungen, Median | Bytes, Median |
| --- | ---: | ---: | ---: |
| Planning | 303 / 599 / 599 | 15,5 | 3.220.665 |
| Athleten | 138 / 406 / 406 | 8 | 3.876.072 |
| Quoten und Personenstatus | 153 / 806 / 806 | 16,5 | 1.367.561 |
| Gezielt | 48 / 190 / 190 | 9 | 5.148 |

Im Chromium-Vergleich mit modellierten API-Antworten und aus dem EZ-Test
übernommenen Antwortverzögerungen wurden je Stand zehn Betätigungen der
EZ-Umschaltung nach Warm-up gemessen. Die sichtbare Änderung erschien nach
660 / 765 / 765 ms auf `dev` und nach 245 / 350 / 350 ms im Sprint. Ab beobachteter
Mutationsantwort bis zur sichtbaren Änderung waren es 328 / 342 / 342 ms
gegenüber 71 / 163 / 163 ms. Diese Browserwerte enthalten UI-Interaktion und
Darstellung. Serverlaufzeiten stammen aus der separaten PostgreSQL-Messung.

Die dokumentierten 20 Sekunden waren unter diesen Testbedingungen nicht
reproduzierbar. Die kritische Abhängigkeit von den vollständigen Reads wurde
entfernt. Die Aussichten für SWR hängen an einer separaten Messung wiederholter,
identischer Hintergrund-Reads. Für die Sichtbarkeit bestätigter Buchungen hat das
Entkoppeln dieser Reads den direkt nachweisbaren Effekt.

## Initialer Ladesprint nach PR #479

Der Vergleich verwendet denselben isolierten PostgreSQL-Bestand mit 1.500
Personen, 20 Hotels, 1.200 Zimmern und 200 Zweierbuchungen. Die schlanke
Planning View enthält weiterhin die vollständigen Arbeitsdaten für Zimmer und
Personen. Die Buchungsantworten aus PR #479 verwenden weiterhin die gezielte
Projektion. Ein vollständiger Planning-Refresh nach einer Mutation bleibt aus.

- Die Planning-Projektion übergibt den bereits geladenen Roster und die
  Buchungsmitglieder an die Anreiseprognose. Der zweite Roster- und Membership-Read
  entfällt. Hotelbuchungen werden einmal indiziert.
- Die Warteschlange rendert zunächst 50 Einträge. Weitere Karten erscheinen beim
  Scrollen oder über „Weitere Aufgaben anzeigen“. Suche, Filter und Zähler
  bleiben auf dem vollständigen Bestand. Die Split-Aktionen verwenden einen
  gemeinsamen Buchungsindex.
- Quoten und Personenstatus starten nach dem ersten Planning-Paint. Die
  Oberfläche verwendet eine gemeinsame Quotenauswertung für Status und Badges.
- Ein geöffnetes Hotel erhält im normalen Modus nur seine eigenen Eignungshinweise.
  Der explizite Synchronmodus behält den Hotelvergleich. Beim Zuweisen bleibt
  die bestehende frische On-demand-Prüfung mit serverseitiger Validierung maßgeblich.

### Vorher und nachher

Chromium mit Produktionsbuild, echte API über lokalen HTTP-Proxy. Pro Stand
ein Warm-up, zehn warme Aufrufe und drei Aufrufe mit frischem Browser-Kontext.
Der Server und PostgreSQL blieben warm. Zeit in ms, jeweils Median / p95 /
Maximum nach Nearest Rank. Bedienbarkeit bedeutet, dass der Benutzer nach
dem sichtbaren Hotelraster tatsächlich die Warteschlangensuche bedienen konnte.
Der Hintergrund gilt als vollständig, sobald die Quotenanzeige den Request
verarbeitet hat.

| Phase | `dev` | Ladesprint |
| --- | ---: | ---: |
| Erste sichtbare Ansicht, warm | 3.087 / 3.586 / 3.586 | 1.051 / 1.204 / 1.204 |
| Bedienbarkeit, warm | 3.287 / 3.732 / 3.732 | 1.113 / 1.280 / 1.280 |
| Hintergrund vollständig, warm | 3.319 / 3.766 / 3.766 | 1.481 / 1.645 / 1.645 |
| Erste sichtbare Ansicht, kalt | 2.971 / 3.096 / 3.096 | 1.223 / 1.253 / 1.253 |
| Bedienbarkeit, kalt | 3.241 / 3.348 / 3.348 | 1.286 / 1.344 / 1.344 |
| Hintergrund vollständig, kalt | 3.270 / 3.377 / 3.377 | 1.687 / 1.705 / 1.705 |
| Hotel sichtbar nach Klick, zehn Wechsel | 81 / 123 / 123 | 94 / 161 / 161 |
| Eignungshinweise nach Hotelklick und gesetztem Suchfilter | 491 / 538 / 538 | 438 / 505 / 505 |

Warme Läufe, Werte aus den Client- und Server-Timing-Headern. Die Phasen
überlappen. Das Lesen des HTTP-Bodys am lokalen Proxy ist kein WAN-Benchmark.

| Phase | `dev` | Ladesprint |
| --- | ---: | ---: |
| Planning, Server gesamt | 909 / 1.380 / 1.380 | 418 / 498 / 498 |
| Planning, SQL-Zeit | 375 / 586 / 586 | 52 / 157 / 157 |
| Planning, Dispositionseinheiten | 515 / 815 / 815 | 302 / 374 / 374 |
| Planning, Zimmerprojektion | 31 / 186 / 186 | 20 / 146 / 146 |
| Planning, Serialisierung | 29 / 46 / 46 | 26 / 35 / 35 |
| Planning, Header | 934 / 1.393 / 1.393 | 441 / 510 / 510 |
| Planning, Body lesen | 32 / 54 / 54 | 21 / 60 / 60 |
| Planning, JSON-Parsing | 10 / 15 / 15 | 12 / 15 / 15 |
| Quoten, Server gesamt | 877 / 1.304 / 1.304 | 415 / 444 / 444 |
| Planning, SQL-Anweisungen | 17 | 12 |
| Quoten, SQL-Anweisungen | 18 | 18 |
| Planning, Bytes | 3.940.660 | 3.940.660 |
| Quoten, Bytes | 2.312.517 | 2.312.517 |
| Eignungshinweise nach Hotelklick, Bytes | 189.885 | 9.355 |
| DOM-Knoten nach Planning | 30.743 | 2.148 |

Die getrennte Entwicklungsbuild-Messung mit React Profiler zeigte für die
Warteschlange 1.074 → 121 ms mediane Renderzeit im Planning-Messfenster.
Die Hotelübersicht lag in beiden Fällen im zweistelligen Millisekundenbereich
(24 → 31 ms). Der Hauptgewinn beim Öffnen entsteht aus weniger Karten und
weniger Konkurrenz durch den Quotenread.

Die erste Anzeige verfehlt das Ein-Sekunden-Ziel im warmen Median knapp.
Die 3,94-MB-Planning-Antwort bleibt der nächste zu messende Kandidat für
langsamere Netzverbindungen. Separat geladene Hoteldetails brauchen einen
anderen Vertrag für aggregierte Kapazitäten und Buchungskontext. Bei unter
161 ms bis zur sichtbaren Detailansicht im Test wurde das zurückgestellt.
SWR bringt für den ersten Abruf keinen belegten Gewinn. Eine vollständige
Virtualisierung sollte erst erneut geprüft werden, wenn langes Scrollen
die DOM-Kosten nachweislich wieder zum Engpass macht.

Der Antwortvergleich über dieselbe Datenbank bestätigt identische Planning-,
Quoten- und Booking-State-JSON-Daten. Zehn alternierende HTTP-Aufrufe des
Booking-State-Reads ergaben 89 / 221 / 221 ms auf `dev` und 97 / 210 / 210 ms
im Ladesprint bei jeweils 12 SQL-Anweisungen und 46.237 Byte. Die
Mutationsendpunkte und der kritische Pfad nach der Buchung wurden durch diesen
Sprint fachlich unverändert gelassen.
