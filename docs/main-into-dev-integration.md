# Integration main nach dev: Prüfstand

## Git-Umfang

- Ausgangspunkt dev: `c0994778783b949f8f9a28c1d18814dfe040a963`.
- Übernommener main-Stand: `e003abba2b82ca7158a0b6a69a46810ca0f16ae1`.
- Lokaler Integrationsbranch: `integration/main-into-dev`.
- Normaler Merge: `a8e4b1d6984667860c981e28a87866600f87be46`.

Der konfliktfreie Merge verändert gegenüber dev ausschließlich `backend/app.py`,
`backend/imports/change_plan.py` und `backend/tests/test_cancelled_entries.py`:
die erwartete Korrektur aus PR #533. Importweiterentwicklung, Frontend und lokale
Entwicklungskonfiguration bleiben erhalten. main und dev wurden nicht verschoben.

## Testisolation und Ergebnisse

Die Regressionen liefen gegen einen zusätzlichen PostgreSQL-17-Container mit
eigener Datenbank und Rolle nach dem vorhandenen `incoming_devreg_<16 hex>`-Guard.
Das separate interne Docker-Netz hat keine Verbindung zum Netz der lokalen
Entwicklungsdatenkopie. Zugangsdaten und private Eingaben sind nicht versioniert.

Vorher-/Nachher-Prüfsummen für Personen, Buchungen und Belegungen sind identisch;
auch die Bestandszahlen bleiben identisch. Die Importsession-Prüfsumme änderte sich
währenddessen. Der separate lokale Backend-Log zeigt parallel erfolgreiche
HTTP-Recheck- und Korrekturanfragen für eine Importsession. Diese lokalen
Schreibanfragen sind nicht Bestandteil der Testläufe: Die Testcontainer besitzen
weder das lokale Backend-Netz noch dessen Env-Dateien oder Datenvolumes. Es wird
deshalb keine unveränderte Importsession-Prüfsumme behauptet. Keine Daten wurden
zurückgesetzt, um parallele lokale Arbeit nicht zu überschreiben.

Die bestehenden Suiten `test_cancelled_entries.py`, `test_safe_reimport.py`,
`test_partial_nation_snapshots.py` und `test_confirmed_official_links.py` ergeben
225 bestandene Tests und 11 übersprungene optionale Originaldatei-Tests.
Abgedeckt sind insbesondere Altbestandsreparatur nach zurückgehaltenem Storno,
Sportbereichsübergreifung, Buchungsschutz, gemeinsame Zimmer, Mehrfeldkorrekturen,
unabhängiger Teilimport und identischer Reimport.

Eine zusätzliche synthetische Mischfall-Sonde scheitert nach Korrektur eines
Testaufbaufehlers reproduzierbar am fachlichen Ergebnis. Die zusätzliche Sonde
für lokal bereitgestellte KOR-Originaldateien ist nicht als erfolgreich gewertet:
Der vereinfachte Fixture-Aufbau erreicht nicht den erwarteten vollständigen
Originaldatenumfang und liefert unbekannte Quotenfamilien. Daraus wird kein
weiterer Anwendungsfehler abgeleitet.

## Reproduzierter Fehler: bestätigtes Storno zusammen mit zurückgestellter Person

Reproduktion ausschließlich mit synthetischen Testpersonen:

1. Bestehende Meldung mit vier Personen importieren.
2. Person A und einen verbleibenden Mitbewohner gemeinsam buchen; Person B
   separat buchen.
3. Neue Meldung: A explizit `CANCELLED`, B mit widersprüchlichem `No Room` trotz
   bestehender Buchung und zusätzlich eine unabhängige neue Person C.
4. Vorhandenen Übernahme-/Freigabe-/Importpfad verwenden.

Beobachtung: C wird angelegt, B wird zurückgestellt und ihre Buchung bleibt
erhalten. Auch die gemeinsame Buchung und ihr verbleibender Mitbewohner bleiben
erhalten. A wird jedoch nicht entfernt: `peopleRemoved == 0`, erwartet ist eine
explizit zu bestätigende Entfernung von A.

Ursache: `imports/workflow.py:importable_preview()` erzeugt für B `withheldPeople`.
`imports/change_plan.py:build_plan()` setzt bei vorhandenen `withheldPeople` die
Menge `absent` vollständig leer. Die Hotfix-Menge `fully_cancelled` wird aus
`absent & strong_cancellations` gebildet und bleibt dadurch ebenfalls leer.
Der Schutz gegen aus bloßer Abwesenheit abgeleitete Löschungen unterdrückt damit
auch eine ausdrücklich vorhandene Stornierung einer unabhängigen Person.

## Freigegebener minimaler Fix

Nach ausdrücklicher Freigabe wurde ausschließlich die Kandidatenauswahl in
`build_plan()` angepasst. Bei `withheldPeople` bleiben bloß fehlende Personen
geschützt; nur bereits durch die bestehende Identitätslogik eindeutig erkannte
Stornos können in den vorhandenen Änderungsplan gelangen. Personen, die selbst
zurückgestellt sind, bleiben anhand ihrer bestehenden Personen-ID oder
Quell-/FIS-/Staff-/Namensschlüssel ausgeschlossen. Sportbereichsprüfung,
Aufenthaltsschutz, Buchungsfolgen und destruktive Bestätigung bleiben im
bestehenden Pfad. Keine neuen Modelle, Services oder Migrationen.

Persistente Regressionen in `test_cancelled_entries.py` prüfen den Mischfall mit
und ohne zusätzlich fehlende Person, gemeinsame und nicht betroffene Buchungen,
die unveränderte Bestätigungspflicht, identischen Reimport, selbst zurückgestellte
Stornopersonen, reine Namenszuordnung ohne starke Stornoidentität sowie den Erhalt
anderer Sportbereiche. Die fokussierte Prüfung einschließlich der ursprünglichen
Mischfall-Sonde ergibt 34 bestandene Tests.

Die vollständige Wiederholung ist erfolgreich abgeschlossen: 235 Tests bestanden,
11 optionale Originaldatei-Tests übersprungen, keine Fehler. Enthalten sind alle
bisherigen 225 bestandenen Regressionen, neun persistente Gegenproben und die
ursprüngliche unabhängige Mischfall-Sonde. Der Lauf benötigte rund 330 Sekunden.
Die Testcontainer verwenden ausschließlich ihre separate Testdatenbank; die
lokale Datenkopie und parallele manuelle Änderungen werden nicht zurückgesetzt
oder durch automatisierte Tests bearbeitet.

Der geprüfte Integrationsbranch kann als PR gegen dev bereitgestellt werden.
Es erfolgt kein automatischer Merge, Release oder Deployment; main und dev
werden nicht direkt verändert.

Private Detailprotokolle, Testsonden und JUnit-Ergebnisse liegen ausschließlich
unter `.local-dev/main-into-dev-integration/`.
