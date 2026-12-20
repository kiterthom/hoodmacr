# DNS821 0.15.0

## 0.15.0 (20.12.2026) - Nachlieferung: DNS821 sagt, welche Daten fuer eine eindeutige Abbruchdispo fehlen
Ablauf wie bisher: H-Server plus Diskettendaten (proc/al bzw. Process.NNNN.Log/ALARM_1.Log) auswerten. Ist etwas nicht
eindeutig, steht vorne das Blatt **Nachlieferung**, daneben eine Textdatei `..._Nachlieferung.txt`, und im Browser ein
gelber Kasten: "Bitte Daten nachliefern: Anlage, von ... bis ..., welche Dateien, Grund". Ist alles eindeutig, steht im
Blatt Abgleich/Uebersicht "Nachlieferung: keine noetig" (kein eigenes Blatt).

Mit Diskettendaten wird angefordert:
* Lauf im H-Server, zu dem kein Prozesslog da ist (auch Engineering-Laeufe E_<Los>; nach dem letzten Lauf im Prozesslog
  heisst es "Daten vorher gezogen?").
* Fehlende Process-Nummer zwischen zwei gelieferten Laeufen (z. B. Process.7825.Log, HDXU1 16.12.2026).
* Lauf ohne Schritte (Datei abgeschnitten) oder ohne Ende, obwohl spaeter noch Laeufe kamen; Laeufe, die beim Kopieren
  noch liefen ("nach Laufende neu ziehen").
* Protokollluecke (Chemie-Schritt fehlt, Nasszeit normal): Trace/Badtemperatur, wenn kein Vollexport dabei ist.
* Keine Alarmliste der Anlage; Tage ohne H-Server-Datei.

Nur H-Server (ohne Diskette) wird das Prozesslog angefordert fuer: Prozessabbrueche (Abbruchdispo), Engineering-Laeufe,
Laeufe ohne Rezeptauswahl vom Host, Laeufe mit Nass-Start ohne Nass-Ende (nicht die, die beim Kopieren noch liefen).

Neu im H-Server-Teil: Engineering-Laeufe (Zeilen "E_6326463: ...") wurden bisher gar nicht gelesen. Jetzt sind sie Laeufe
mit "Engineering-Lauf" in der Spalte Rezeptauswahl. HDXU1 E_6326463 (10.12.2026): erst "Batch unprocessed", 40 min
spaeter doch nass gefahren (14:59-15:52) - H-Server und Prozesslog stimmen also ueberein. HDXU1 07.-16.12.: 391 statt 390 Laeufe.

AP01/AP02 laufen nicht ueber DNS821 (nur H-Server-Daten), dort wird nie etwas angefordert.

Geprueft: HDXU1 07.-16.12. mit Rohdaten (3 Anforderungen: Trace zu Lauf 7817, Process.7825, letzte zwei Laeufe neu
ziehen), alle 7 Anlagen nur H-Server 07.-16.12., HDXU5 01.-04.12. mit TEMP.zip (1 Lauf nach Kopierzeitpunkt).

## 0.14.0 (19.12.2026) - gleicher Auswertestand wie DNS821 in makro3 (makro3/dns/dns821.py)
* HDXU1-Rohdateien direkt lesbar: Process.NNNN.Log ohne Kopfzeile (Lauf beginnt bei "LotID 1"), ALARM_1.Log ohne
  Textspalte (Text aus dns821_alarme.csv). Vorher 0 Laeufe und Absturz.
* compund.csv und trace-chb1.csv (ohne Datum im Namen) gelten als Vollexport; geteilte ZIPs X.zip.001, .002 ...
  werden selbst zusammengesetzt.
* Neue Spalten: "Rezept ganz gefahren?" (Laeufe, Problemlots), "Schritt gelaufen?" (Schritte).
* Protokollluecke: fehlt ein Chemie-Schritt im Prozesslog, war der Lauf aber so lange nass wie ueblich und ohne Abbruch,
  heisst es "Protokollluecke?" statt "Chemie unvollstaendig" (HDXU1 Lauf 7817, 16.12.2026).
* Geprueft (makro3): HDXU1 gegen HDXU1_261215-261216.xlsx alle fertigen Laeufe gleich; HDXU5 10./11.12. Zelle fuer Zelle
  wie 0.13.7. Hier nachgeprueft: HDXU1-Rohdaten 06.-16.12. -> 400 Laeufe.


## 0.13.7 (08.12.2026)
* Alarmliste HDXU2 (Diskette 16-18-06-al.csv) brach ab: Zeilen mit Datum 1988/01/01 (Anlagenuhr nach Neustart nicht gestellt)
  werden jetzt uebersprungen. Geprueft mit sammlung-261107 hdxu2: 86 Laeufe, 68 mit HF-Konzentration
  (CHB1 5,80-6,08 %, CHB2 5,86-6,17 %), 14 Anlagenalarme wie mit 0.9.4.

## So geht es (kurz)
1. ZIP **entpacken** (Rechtsklick auf DNS821-0.15.0.zip > Alle extrahieren). Nicht im ZIP doppelklicken.
2. Im entpackten Ordner **DNS821.bat** doppelklicken. Ein schwarzes Fenster geht auf und der Browser zeigt
   die Bedienung (gleich aufgebaut wie makro3). Das schwarze Fenster offen lassen, solange man auswertet.
3. Links die **Anlage** anklicken (HDXU1 ... HDXN2 oder "alle"). Darunter steht, fuer welche Tage es
   H-Server-Logs gibt.
4. **Diskettendaten** (freiwillig): Ordner oder die beiden CSV-Dateien der Anlage eintragen. Pfad holen:
   im Explorer markieren, Umschalt + Rechtsklick > "Als Pfad kopieren", ins Feld einfuegen.
   Darunter steht, was erkannt wurde (Prozesslog, Alarme, Anlage). Leer = nur H-Server.
   HDXU5 (ab 0.13.0): am besten den ganzen Log-Ordner der Anlage mitnehmen (Process.NN.Log, Alarm.NN.Log,
   **event.NN.Log**, Operation.NN.Log, gern auch als ZIP). Das Ereignislog zeigt, was wirklich lief.
5. **Zeitraum**: im Kalender erst den Start-, dann den End-Tag anklicken (grau = H-Server-Logs vorhanden),
   oder Knoepfe heute / gestern / Wochenende / 7 Tage / 30 Tage / alles.
6. **Auswerten** klicken. Rechts im Protokoll steht, was passiert (dasselbe wie frueher im schwarzen Fenster).
   Am Ende steht die Datei mit "oeffnen". Wichtig: Blatt **Problemlots** und **Stoerungen**.
7. Fertig: Browser und schwarzes Fenster schliessen.

Ergebnis wie bisher im Ordner **Auswertung** (neben DNS821.bat, mit Diskette im Diskettenordner).
Unter "Einstellungen" laesst sich ein fester Ausgabeordner eintragen (wie bei makro3).

Alte Bedienung im schwarzen Fenster (Dateien hineinziehen, Anlage tippen): `DNS821.bat konsole`,
oder Ordner/CSV-Dateien direkt auf DNS821.bat ziehen. Ueber Nacht ohne Rueckfragen weiter mit
`DNS821.bat alle 01.06.2026 30.09.2026`.
Python und openpyxl: openpyxl liegt bei (Ordner vendor), es braucht kein Internet.


Wertet Stoerungen und Weiterfahrversuche der DNS FC-821 (HDXU1-5, HDXN1-2) aus.
Normalfall ab 0.8: nur aus dem H-Server (H:), ohne Diskette. Die Diskettendaten (proc-*.csv, al-*.csv)
sind die Ausweichloesung, wenn man auch den Flow-Schritt braucht.

## Starten (H-Server)
1. ZIP entpacken (Rechtsklick > Alle extrahieren).
2. DNS821.bat doppelklicken.
3. Anlage eingeben, z. B. hdxu1. Mehrere mit Komma (hdxu1, hdxn2) oder alle.
4. DNS821 zeigt, von wann bis wann auf H: Logs liegen, und fragt nach dem Zeitraum "von" und "bis"
   (einschliesslich, z. B. 15.06.2026 oder 150626; leer = alles).
5. Ergebnis: Ordner Auswertung neben DNS821.bat, Datei <ANLAGE>_<von>-<bis>_H-Server.xlsx.
   Vorhandene Dateien werden nie ueberschrieben.

Gelesen wird H:\frlx<anlage>z\usr3\log\<anlage> (.log und .lot), wie HoodMacr/LRLog.

Ueber Nacht ohne Rueckfragen (cmd im entpackten Ordner):

    DNS821.bat alle 01.06.2026 30.09.2026

## Was aus dem H-Server kommt
* Stoerungen: Alarme innerhalb 2 min = eine Stoerung, Ursache/Folge ("processing interrupt" = Folge),
  Pause und Weiterfahrt (Prozesszustand), Stillstand in min, Lose auf Hold, Beckenstatus aus .lot.
* Abgebrochener Lauf: der Lauf, bei dem der H-Server am Ende "process interrupt error reported" meldet,
  sonst die Becken-Haelfte (S-BATHID O1/C1 bzw. O2/C2) passend zu POS3/4 bzw. POS5/6.
* Weiterfahrversuche: jeder Abbruch des Laufs mit Uhrzeit, Ursache, Weiterfahrt und Stillstand.
  Ergebnis: Nasszeit ohne Stillstand gegen die uebliche Nasszeit des Rezepts. Deutlich kuerzer
  = Rezept vermutlich nicht zu Ende (nur gespuelt/getrocknet), deutlich laenger = Schritte wiederholt.
* Mitbetroffene Laeufe: "im Prozess angehalten" oder "Start zurueckgehalten", mit Wartezeit.
* Laeufe: Lose, Rezept, Los empfangen, Batch Start, Nass Start/Ende, Entladen, Haelfte,
  "Nass deutlich laenger" (auch ohne Alarm, z. B. HDXU4, deren Alarme nicht am H-Server ankommen).
* Blaetter: Uebersicht, Stoerungen, Laeufe, Alarme, Zustaende (Prozess- und SMS-Zustand).

Nicht im H-Server: in welchem Flow-Schritt abgebrochen und welcher Schritt wiederholt wurde.
Dafuer weiter die Diskette (Ausweichloesung unten).

Anlagen-Besonderheiten: HDXU3 meldet keinen Prozesszustand, Weiterfahrt = "Alarm aus" (ca.).
HDXU4 schickt (fast) keine Alarme, dort bleiben Pausen und ungewoehnlich lange Laeufe.

## Ausweichloesung Diskette
Statt der Anlage einen Ordner angeben (Pfad einfuegen oder Ordner ins Fenster ziehen), z. B. hdxu1 aus der
Sammlung. Liegen dort proc-*.csv/al-*.csv (auch in ZIPs), verknuepft DNS821 sie wie bisher mit dem H-Server
(Ergebnis <Ordner>\Auswertung\<ANLAGE>_<von>-<bis>.xlsx, mit Blatt Schritte). Liegen im Ordner nur
H-Server-Dateien, wertet es diese wie oben aus.
Aufruf ueber Nacht: DNS821.bat "C:\...\hdxu1" 01.06.2026 30.09.2026

## Neu in 0.5
* Mitbetroffene Laeufe: Bricht ein Lauf ab, haelt die Anlage auch die anderen geladenen Laeufe an (HDXU bis 3 Runs / 6 Lose).
  Laeufe: Spalte "Angehalten durch Abbruch" (im Prozess angehalten nach Schritt X oder Start zurueckgehalten, Wartezeit).
  Stoerungen: "Weiterfahrt Anlage (gesch.)" und "Mitbetroffene Laeufe".
* Ergebnis erkennt, wenn nach dem Abbruch nur noch gespuelt/getrocknet wurde (z. B. RinseDry_Std1).

## Neu in 0.6
* H-Server-Logs vom Netz: Liegen im Anlagenordner keine YYMMDD.log, liest DNS821 sie selbst von
  H:\frlx<anlage>z\usr3\log\<anlage> (z. B. H:\frlxhdxu1z\usr3\log\hdxu1), wie HoodMacr/LRLog.
  Der Anlagenordner muss dafuer wie die Anlage heissen (hdxu1, hdxn2 ...).
  Liegen .log-Dateien im Ordner (z. B. von der Diskette mitkopiert), werden diese genommen.
* Ist H: nicht erreichbar, laeuft die Auswertung ohne H-Server weiter (Meldung im Fenster).

## Neu in 0.7
* Zeitraum frei waehlbar (Start und Stopp), keine 31-Tage-Grenze mehr. Vom H-Server (H:) werden genau die Tage
  des Zeitraums gelesen (plus ein Tag davor/danach fuer Laeufe ueber Mitternacht). Bei mehreren Monaten dauert
  das Lesen vom Netz etwas, die Auswertung selbst ist schnell (HDXU1, 1 Monat: unter 1 Minute).
* Wie weit zurueck Schritte und Weiterfahrversuche gehen, bestimmt der Export des Prozesslogs von der Anlage
  (HDXU1-Export vom 06.10. reicht bis 08.09.; HDXN-Exporte sind auf 3000 Laeufe begrenzt). Liegt "von" davor,
  meldet DNS821 das; fuer die Zeit davor gibt es dann nur Alarme und H-Server-Daten.
  Mehrere proc-/al-Exporte im selben Ordner werden zusammengefuehrt (doppelte Laeufe nur einmal).
* Nur noch eine Ergebnisdatei pro Auswertung (die Datei _mit-H-Server entfaellt).
* Excel-Grenze: Hat ein Blatt mehr als 1 Mio. Zeilen, wird es als CSV daneben geschrieben
  (<Datei>_Schritte.csv, Semikolon, oeffnet in Excel/Access). Zum Vergleich: HDXU1 hat ca. 38.000
  Schritt-Zeilen pro Monat, 4 Monate passen also gut in Excel. Access ist dafuer nicht noetig.

## Neu in 0.8
* Auswertung nur aus dem H-Server (Anlage statt Ordner eingeben), mehrere Anlagen oder alle auf einmal.
* Aus .lot: Becken-Haelfte jedes Laufs (S-BATHID) und Beckenstatus bei der Stoerung.
* Stillstaende ohne Alarm am H-Server (ab 10 min) werden als Stoerung gezeigt.

## Neu in 0.8.1
* Fehler behoben: Wurde der H-Server-Pfad (z. B. H:\frlxhdxu1z\usr3\log\hdxu1) als Ordner eingegeben, wollte
  DNS821 das Ergebnis auf H: schreiben (Access is denied). Der H:-Pfad gilt jetzt wie der Anlagenname,
  das Ergebnis kommt in den Ordner Auswertung neben DNS821.bat. Auf H: wird nie geschrieben.
* Allgemein: Darf im angegebenen Ordner nicht geschrieben werden, kommt das Ergebnis ebenfalls neben DNS821.bat.

## Neu in 0.8.2
* Stillstand auch aus dem SMS-Zustand (z. B. ZM11 bis PROC), wenn die Anlage keine Pause meldet (HDXU5,
  vermutlich auch HDXU4). Damit gibt es dort Stillstandszeiten, Weiterfahrt und mitbetroffene Laeufe.
  Wartungs-Stillstaende ohne Alarm (ZM06, ZM15 ...) erscheinen als eigene Stoerung.
* Blatt Zustaende: SMS-Zustaende der Kammern (z. B. HDXU1-C2) sind gekennzeichnet.

## Neu in 0.8.3
* Alarmzuordnung aus "Alarmzuordnung-fuer-DNS-Abbruchforms.xls" (574 Alarme, liegt als dns821_alarme.csv bei;
  muss neben dns821.py liegen). Neue Spalten: FabView-Code und Kategorie wie im Abbruchformular
  (Be-/Entladung, ONB1-2 / LPD, Chemie CHB1-2, Spiking, Handling, Versorgung Chemie/FAC, Anderes).
* Stoerungen: Alarme mit FabView-Code 5 (z. B. cover interlock defeated, SMIF-Meldungen) zaehlen als
  "Hinweis", wenn es in derselben Stoerung einen anderen Ursache-Alarm gibt.
* Die Kategorie kommt aus dem Alarmtext, gilt also auch fuer HDXU4/5 (dort andere Alarmnummern).

## Neu in 0.9: Problemlots
* Mit Prozesslog (proc-*.csv): neues Blatt "Problemlots" direkt nach Abgleich. Ein Lauf ist Problemlot, wenn
  - er abgebrochen wurde (Process Interruption),
  - ihm ein Alarm zugeordnet ist ("nur Be-/Entladung" = nur SMIF-/Lademeldungen, zum Wegfiltern),
  - ein Flow-Schritt doppelt ist (Weiterfahrversuch),
  - ein Schritt fehlt oder anders ist als normal fuer das Rezept,
  - anders getrocknet wurde (nicht Standerd-DRY / Standard-DRY / LPD DRY, z. B. RinseDry_Std1 oder gar nicht).
  "Normal" = haeufigste Schrittfolge desselben Rezepts im selben Prozesslog (ONB1/ONB2 gleich behandelt).
  Laeufe, die beim Export noch liefen (kein Ende, nicht entladen), werden bei Schritten/Trocknung nicht bewertet.
* Nur H-Server: Spalte "Problemlot" im Blatt Laeufe (Abbruch, Alarm, Nasszeit deutlich kuerzer/laenger),
  Anzahl in der Uebersicht. Schrittzahl und Trocknung gibt es nur mit Prozesslog.

## Neu in 0.9.1
* RinseDry_Std1 (oder aehnlich) als Trocknung wird ausdruecklich als "Prozess nach Chemie/Spuelung abgebrochen,
  nur gespuelt/getrocknet" beschrieben. "Keine Trocknung" ist als sehr seltener Pruef-Fall markiert.

## Neu in 0.9.2 (12.10.2026)
* HDXU3 mit den vollstaendigen Daten vom 12.10. geprueft (H-Server 06.-12.10. und Diskette 07.09.-12.10.):
  224 Laeufe, alle 6 Alarme gefunden, Uhr der Anlage 260 s hinter dem H-Server.
* Neue Blaetter "Bad JJMMTT": je Tag der Badstatus aus der .lot (alle 2 min) als Tabelle mit zwei Diagrammen,
  "Temperaturen" (LPD, ONB1, CHB1, ONB2, CHB2) und "Lebensdauer" (Age CHB1/CHB2), wie im alten Makro bei HDXU1.
  Gibt es mit und ohne Diskette, sobald .lot-Dateien da sind (auch HDXU1).
* HDXU3: Laeufe ohne Barcode (Monitor-Laeufe MT..., Dummy-Lose) bekommen "Los empfangen" aus der .lot-Zeile
  "Lots fuer neuen Run", gekennzeichnet mit "(ohne Barcode)". Abgleich zeigt die Anzahl.
* 5 fehlende Alarmcodes in dns821_alarme.csv ergaenzt: MZ4G, B61H, B40Z, B455, B655. Die FabView-Stufe ist
  die Stufe, die die Anlage selbst meldet (bitte bestaetigen).
* Version steht im Fenster und im Blatt Abgleich.

## Neu in 0.9.3 (21.10.2026): Vollexport der Anlage
Liegt im Ordner (lose oder in ZIPs) der Vollexport der Anlage, also neben proc-*.csv und al-*.csv auch
trace-*, temp-trace-*, compound-* (event-*, oper-* sind darin enthalten), liest DNS821 ihn mit.
Geprueft an HDXU1 (Sammlung 20.10.2026). Das Fenster zeigt "Vollexport der Anlage: N Dateien".
Neue Blaetter:
* Badbelegung: welches Los wann in welchem Becken war (CHB1, CHB2, ONB1, ONB2, LPD), mit Rezept.
* Badwechsel: CHB-Badwechsel mit Uhrzeit, Badalter vorher (min) und Laeufen seit dem letzten Wechsel.
* Temp ausserhalb: Zeiten, in denen die Ist-Temperatur ausserhalb der Grenzen der Anlage lag, mit Los im Bad.
  Geprueft werden nur Becken, die meist innerhalb liegen (andere werden nur zeitweise beheizt, steht im Blatt).
* Temp <Becken>: Ist, Soll, Ober- und Untergrenze als Diagramm (alle 30 s).
* HF-Konz: HF-Konzentration der CHB-Becken (Spalte aus dem Trace, Bedeutung bitte bestaetigen).
* Ereignisse: Programmstarts, Bedienereingriffe (Alarm reset, Pause aufheben) und Alarme der Anlage.
  Orange = nicht vom HOST ausgeloest (von Hand an der Anlage).
Im Blatt Laeufe drei neue Spalten: "Start durch (Anlage)" (HOST oder von Hand), "Bedienung im Lauf (Anlage)",
"Becken (Trace)". Im Blatt Abgleich stehen die Zahlen des Vollexports.
Noch nicht genutzt: Recipe/ und Current/ (Rezept- und Parameterdateien), host-comm (nur Daten von 2020).
Ohne Vollexport laeuft alles wie in 0.9.2.

## Neu in 0.9.4 (10.11.2026)
* Die Dateien der Anlage duerfen beliebig heissen (z. B. 16-18-06-proc.csv, 16-18-06-al.csv). DNS821 erkennt sie am Inhalt.
* H-Server-Dateien (.log/.lot/.al) duerfen in einem Unterordner liegen (z. B. hdxu2\h-server).
* openpyxl liegt bei (Ordner vendor), keine Installation und kein Internet noetig.
* "So geht es (kurz)" oben in dieser Datei.
* Geprueft an HDXU2 (Sammlung 07.11.2026, 15.-20.06.2026), Beispiel im Ordner Beispiel. HDXU1 und HDXU3 unveraendert.

## Neu in 0.9.5 (10.11.2026)
* Die CSV-Dateien der Anlage koennen direkt ins Fenster (oder auf DNS821.bat) gezogen werden, auch beide zusammen.
  Bisher ging nur der Ordner. Wird nur eine der beiden Dateien gezogen, nimmt DNS821 die andere aus demselben Ordner dazu.
* Nach dem Tippen einer Anlage (hdxu2) fragt DNS821 nach Diskettendaten. So bekommt man H-Server von H: und Diskette zusammen.
* Die Anlage wird aus dem Ordnernamen im Pfad erkannt (...\hdxu2\...), sonst fragt DNS821.

## Neu in 0.10.0 (14.11.2026): Bedienung wie makro3
* DNS821.bat oeffnet die Bedienung im Browser, im selben Aufbau und Aussehen wie makro3: links Anlage,
  Logverzeichnis, Diskettendaten, Zeitraum mit Kalender, Auswerten; rechts Ergebnis und Protokoll;
  oben Ausgabeordner und Einstellungen. Thomas 14.11.: makro3 ist der Standard fuer alle Auswerteprogramme.
* Einstellungen (in %APPDATA%\DNS821\einstellungen.json): Ausgabeordner, Wurzel der H-Server-Logs (statt H:\),
  Anlagen-Knoepfe, fertige Datei automatisch oeffnen. Die zuletzt gewaehlte Anlage ist beim Start schon markiert.
* Die Auswertung selbst ist unveraendert: geprueft an HDXU2 (Sammlung 07.11.2026, 16.-18.06.2026), mit und
  ohne Diskette, Ergebnis Zelle fuer Zelle gleich wie 0.9.5 (nur die Versionsnummer im Blatt Abgleich anders).
* Die alte Bedienung im schwarzen Fenster gibt es weiter (`DNS821.bat konsole`, Dateien auf DNS821.bat ziehen,
  Aufruf mit Anlage und Zeitraum fuer ueber Nacht).
* Neue Dateien: dns821_web.py (Oberflaeche) und Ordner static (Seite im Browser). Nur lokal (127.0.0.1), kein Internet.

## Neu in 0.10.1 (21.11.2026): .gz-Logs werden selbst gelesen
* Auf H: liegen aeltere Tage nur noch gepackt (YYMMDD.log.gz, YYMMDD.lot.gz; bei HDXU2 alles vor dem 19.02.2026,
  Logs ab 25.11.2013). Bisher sah DNS821 diese Tage nicht ("H-Server-Logs vom 19.02.2026 ...") und man musste
  von Hand entpacken. Ab 0.10.1 liest DNS821 .log.gz und .lot.gz direkt, ohne etwas zu entpacken oder zu schreiben.
* Gilt ueberall, wo H-Server-Dateien gelesen werden: Auswertung nur aus dem H-Server, mit Diskettendaten,
  Kalender in der Oberflaeche (graue Tage), Blaetter "Bad JJMMTT", Ordner mit kopierten .gz-Dateien.
* Gibt es fuer einen Tag beides (YYMMDD.log und YYMMDD.log.gz), gilt die unkomprimierte Datei.
* Nicht geaendert: Auswertung, Spalten, Blaetter. Geprueft an HDXU2, 08.-20.08.2021 (nur .gz vorhanden):
  534 Laeufe, 42 Stoerungen, 1 Prozessabbruch. Ergebnis aus reinen .gz-Dateien und aus von Hand entpackten
  Dateien ist Zelle fuer Zelle gleich. Direkt von H: gelesen weicht "Nass ueblich min" um ca. 1 min ab, weil dort
  ein Tag davor und danach mitgelesen wird (Mitternachtslaeufe); das ist wie in 0.10.0.
* Die .al-Dateien (YYMMDD.al und YYMMDD.al.gz, Zeilen "HH:MM:SS: HDXU2,alid,alcd,Text") werden jetzt mitgelesen.
  Alarme, die in der .log fehlen, kommen aus der .al dazu. Ein Alarm gilt als doppelt, wenn die .log denselben Code
  und Zustand (gesetzt/aus) auf 5 Sekunden genau hat. Geprueft an allen 7 Anlagen (je 300 Tage): .al und .log sind
  praktisch deckungsgleich, die .al bringt nur in seltenen Faellen einen Alarm zusaetzlich. Ohne .al aendert sich nichts.
* Geprueft an allen 7 Anlagen (HDXU1-5, HDXN1-2): 01.-15.11.2026 Zelle fuer Zelle gleich wie 0.10.0, und gepackte
  Zeitraeume (03.2024) laufen bei allen Anlagen durch.
* Nur noch fuer lange Zeitraeume: gepackte Tage lesen sich langsamer als ungepackte. Mehrere Jahre auf einmal
  dauern entsprechend laenger, besser monatsweise auswerten.
* Geaendert nur in dns821.py (neue Hilfsfunktionen _hs_liste, _hs_open, _al_nachtrag; Version 0.10.1). Rest wie 0.10.0.

## Neu in 0.10.2 (21.11.2026): beschaedigte .gz bremsen die Auswertung nicht mehr aus
* Ist eine .gz-Datei auf H: beschaedigt oder nur halb kopiert, brach 0.10.1 die ganze Auswertung mit einem Fehler ab.
  Jetzt liest DNS821 die Datei bis zur letzten vollstaendigen Zeile (oder laesst den Tag weg, wenn nichts lesbar ist)
  und rechnet weiter. Im Protokoll steht dann z. B.
  "WARNUNG: 210808.log.gz ist beschaedigt (...), gelesen bis Zeile 1234, Rest des Tages fehlt".
  Fuer diesen Tag sind die Ergebnisse dann unvollstaendig.
* Bei intakten Dateien ist das Ergebnis Zelle fuer Zelle gleich wie 0.10.1.
* LIESMICH: Schritt 1 nennt jetzt das richtige ZIP.
* Geaendert nur in dns821.py (_hs_open, Version 0.10.2). Rest wie 0.10.1.

## Neu in 0.11.0 (22.11.2026): Problemlots heraussortieren, Wartezeiten
Gilt fuer die Auswertung mit Diskettendaten (proc-*.csv), nur dort gibt es die Flow-Schritte.

**Problemlots** (Wunsch Thomas 22.11.: abgebrochen mit zuordenbarem Alarm, Schrittzahl passt nicht zum Rezept,
andere Trocknung als normal):
* Blatt **Problemlots** hat vorne die Spalte **Einstufung** zum Filtern, z. B. "Abbruch mit Alarm + Schritte",
  "Abbruch ohne Alarm", "Alarm ohne Abbruch", "Schritte", "Trocknung", "nur Be-/Entladealarm".
  Dazu **Schritte normal / Schritte gefahren** (normal = haeufigste Schrittfolge des Rezepts im Zeitraum) und
  **Letzter Schritt (Trocknung)**.
* Blatt **Laeufe**: neue Spalte **Problemlot** (dieselbe Einstufung), Problemlots sind orange. Mit dem Filter in der
  Kopfzeile lassen sich alle Problemlots (oder nur "Abbruch mit Alarm") heraussortieren.
* **Trockenschritt je Anlage**: Die Trocknung heisst nicht ueberall gleich. Gefunden (Aug.-Okt. 2026):
  HDXN1/2 "Standard-DRY", HDXU1/3 und teils HDXN1 "Standerd-DRY", HDXU5 "LPD DRY". Die Namen stehen in
  **dns821_trocknung.csv** (neben dns821.py, mit Excel oeffnen). Spalte Anlage = HDXU1 ... oder "alle".
  Gross/Klein, Leerzeichen, - und _ sind egal. Fehlt ein Name, steht im Blatt Abgleich unter
  "Trockenschritt" mit "(nicht in dns821_trocknung.csv)", wie oft welcher letzte Schritt vorkam.
* Laeufe, die beim Export noch liefen (kein Wet End, nicht entladen), zaehlen nicht mehr als Problemlot
  ("keine Schritte im Prozesslog").

**Wartezeiten** (wie die Transportzeiten in LRLog, aber die DNS schreibt keine Roboterfahrten):
* Neues Blatt **Wartezeiten**, je Lauf: Nasszeit, Summe der gefahrenen Schritte, **Transport+Warten** = Nasszeit
  minus Schritte, ueblich (Median gleiches Rezept, ohne Abbruch, mind. 5 Laeufe), ueber ueblich.
* HDXN1/2 haben echte Schrittzeiten: zusaetzlich **Warten vor Trockner** (letzter Nassschritt bis LPD) und die
  **groesste Luecke** mit den beiden Schritten. HDXU1/3 (Zeiten geschaetzt) und HDXU5 (keine Schrittzeiten):
  nur die Summe je Lauf. HDXU4: kein Prozesslog und kein Beckenstatus in der .lot, dort bleibt "Nass deutlich laenger" (H-Server).
* Orange / "Warten laenger als ueblich": mehr als 15 min ueber ueblich (WARTE_WARN_MIN in dns821.py).
  Grund: Warten auf den Trockner ist normal und schwankt stark (HDXN1: ab 5 min waeren 27 % der Laeufe markiert,
  ab 15 min 6 %). Bei Abbruch steckt der Stillstand mit drin, das steht dann dabei.
* Typisch (Testdaten Aug.-Okt.): Transport+Warten je Lauf HDXU1 ca. 5 min, HDXN1 ca. 5-10 min,
  HDXU5 ca. 14 min. HDXN: Becken zu Becken ca. 7 s, ONB zu CHB ca. 20 s.
* Blatt Laeufe: "Soll Schritte min" nimmt ohne Sollzeit im Log (HDXU5) die gefahrene Zeit statt 0.

## Neu in 0.12.0 (24.11.2026): Be- und Entladezeiten an den Ports
Wunsch Thomas 23.11.: Be-/Entladeprobleme sind haeufig. Dauert es immer laenger, kuendigt sich ein Defekt an.
Gilt fuer die H-Server-Auswertung und fuer die Auswertung mit Diskette (wenn H-Server-Logs dabei sind).

* Der H-Server schreibt jeden Port-Vorgang mit Port-Nummer und Sekunde. Gemessen wird:
  * **Laden**: "Loading lot from port N" bis "Lot successfully loaded from port N" (Port 1/2)
  * **Entladen**: "Unload of lot ... initiated" bis "SMIF unloading completed" (Port 3/4)
  * **Pod verriegeln** ("Pod placed - Locking pod" bis "Pod locked") und **Pod entriegeln**
  * HDXU4/5 zusaetzlich **SMIF laden / SMIF entladen** (Smif event LOAD/UNLOAD_STARTED bis _COMPLETED).
    Dort steckt im Laden/Entladen des H-Servers das Warten auf die Interlock-Lampe der Anlage
    (bis ca. 2 min), deshalb heisst es dort "inkl. Warten auf Anlage" und wird nicht markiert.
  * HDXU3 (andere H-Server-Software): nur Anforderung bis fertig (mit Wartezeit), wird nicht markiert.
* Blatt **Be-Entladen**: jeder Vorgang mit Port, Los, Sekunden, ueblich (Median je Vorgang und Port im Zeitraum)
  und ueber ueblich. Orange = mehr als 10 s laenger als ueblich (Pod ver-/entriegeln: 5 s), LPT_WARN_S in dns821.py.
* Blatt **Be-Entladen Trend**: je Tag der Median je Vorgang und Port, Anzahl "laenger als ueblich" und
  Be-/Entladealarme (SMIF usw.), dazu je Vorgang ein Liniendiagramm. Fuer einen Trend am besten einige Wochen auswerten.
* Uebersicht/Abgleich: je Vorgang und Port Anzahl, ueblich und wie oft laenger.
* Ueblich in den Daten 15.-24.11.2026 (Sekunden):
  | Anlage | Laden P1/P2 | Entladen P3/P4 | Pod verriegeln | laenger als ueblich |
  |---|---|---|---|---|
  | HDXU1 | 69 / 70 | 58 / 58 | 8-10 | 178 von 3273 (5 %) |
  | HDXU2 | 63 / 71 | 57 / 58 | 8-10 | 165 von 2964 (6 %) |
  | HDXU4 | SMIF 56 / 55 | SMIF 56 / 55 | 4 | 2 |
  | HDXU5 | SMIF 56 / 55 | SMIF 56 / 55 | 4 | 0 |
  | HDXN1 | 59 / 64 | 59 / 59 | 6 | 4 |
  | HDXN2 | 59 / 61 | 56 / 57 | 6 | 40 |
  HDXU1/2 streuen deutlich mehr als die anderen (HDXU1 Laden Port 1 bis 254 s, an jedem Tag 1-9 Mal ueber 80 s).

## Neu in 0.13.1 (01.12.2026): beide 0.13.0 zusammengefuehrt
Am 01.12. entstanden zwei Fassungen 0.13.0. 0.13.1 enthaelt beide: Lose ohne Chemie (Ereignislog, Datum 1969)
und alte H-Server-Logs/Port-Stoerungen (Be-/Entladen).

## Neu in 0.13.0 (01.12.2026): Lose ohne Chemie erkennen (HDXU5 28.11., kein HCl)
Anlass: HDXU5 am 28.11.2026, ONB1 "chemical level lower error" mitten im HCl-Schritt. Lose 6325312/6325310
bekamen HCl nur angefangen (4 Versuche je ca. 2-3 min, dann nur gespuelt), 6331833/6309537 bekamen SC1 nur
angefangen und **gar kein HCl**. 0.12.1 hat das nicht sauber gezeigt.

* **Datum 1969**: Die Anlage schreibt 31.12.1969 16:00, wenn ein Wert nie gesetzt wurde (z. B. Wet Process End,
  wenn der Kollege die Automatik verlaesst). 0.12.1 las das als **2069** und haengte deshalb alle spaeteren
  Alarme (bis 30.11.) an den Lauf. Jetzt: Wet End leer, Spalte **Wet End Anlage** = "fehlt (1969)",
  Problemlot-Grund **Lauf unvollstaendig** ("Lauf nicht beendet" in der Einstufung).
* **Chemie unvollstaendig** (neue Spalte in Problemlots und Laeufe, steht in der Einstufung vorn, im Blatt
  Abgleich mit Losnummern): Fuer jedes Rezept wird aus normalen Laeufen bestimmt, welche Chemie dazugehoert
  (HCl, SC1, HF, SPM, O3 - aus Unit-Rezept und "Process Contents"). Fehlt sie oder ist jeder Versuch
  abgebrochen, steht z. B. "HCl fehlt" oder "HCl abgebrochen (07 ONB1 HCL-180R, 4 Versuche: 09:04-09:07, ...)".
* **Ereignislog der Anlage** (event.NN.Log, Operation.NN.Log, auch im ZIP): wird jetzt mitgelesen. Daraus:
  * echte Start-/Endzeiten der Schritte (statt geschaetzt), auch je Weiterfahrversuch;
  * das **echte Unit-Rezept**: das Prozesslog ueberschreibt den Namen beim Rezeptwechsel (HCL-180R wurde dort
    zu "suisen"). Blatt Schritte zeigt dann "HCL-180R (Prozesslog: suisen)";
  * Alarme werden dem Lauf zugeordnet, der zur Alarmzeit **im Becken** war ("Ereignislog (Lauf in ONB1)") -
    vorher blieb z. B. der ONB1-Alarm 10:59 ohne Lauf, weil zwei Laeufe gleichzeitig nass waren;
  * Spalte **Ablauf (Ereignislog)**: Prozessauswahl neu gestartet, Unit-Rezept gewechselt, Auto -> Manual,
    kein "Unload Completed" (von Hand entnommen);
  * neues Blatt **Ablauf Problemlots**: Schritt fuer Schritt, was die Anlage mit dem Problemlos gemacht hat.
* Weiterfahrversuche: wird der Schritt am Ende durch ein Rezept ohne die Chemie ersetzt (suisen = nur spuelen),
  steht im Ergebnis "... nicht fertig - zuletzt nur suisen gefahren (ohne HCl)" statt "weitergefahren".
* Ohne Ereignislog geht alles wie bisher; Datum 1969 und Chemie-Pruefung wirken auch dann.

## Neu in 0.12.1 (24.11.2026): Laden nur bei freier Anlage werten
Hinweis Thomas 24.11.: Ist die Anlage beschaeftigt, wartet auch das Laden. Das ist kein Verschleiss.

* Jeder Ladevorgang bekommt die neue Spalte **Anlage beschaeftigt** (Blatt Be-Entladen). Beschaeftigt heisst:
  * 2 oder mehr Laeufe sind gerade nass (Batch processing started bis completed), oder
  * ein Lauf wird kurz vor oder bis 4 min nach Ladebeginn fertig (LPT_BELEGT_S = 240 in dns821.py), oder
  * gleichzeitig laeuft ein Entladen.
* "ueblich" und die orange Markierung kommen nur noch aus Ladevorgaengen bei **freier Anlage**.
  Orange heisst jetzt: langsam, obwohl nichts im Weg war. Entladen und Pod werden wie bisher gewertet.
* Der Trend (Blatt Be-Entladen Trend) nimmt fuers Laden nur freie Vorgaenge ("Laden (Anlage frei)").
* Daten 15.-24.11.2026, laenger als ueblich insgesamt (vorher 0.12.0):
  | Anlage | gesamt | Laden P1 frei / laenger | Laden P2 frei / laenger |
  |---|---|---|---|
  | HDXU1 | 137 (178) | 292 / 16 | 202 / 9 |
  | HDXU2 | 142 (165) | 267 / 12 | 162 / 8 |
  | HDXN1 | 2 (4) | 92 / 0 | 62 / 0 |
  | HDXN2 | 40 (40) | 115 / 1 | 78 / 1 |
  HDXN ist fast immer beschaeftigt, deshalb wenige freie Ladevorgaenge. Es laedt aber stets in 59-60 s.

## Neu in 0.13.0b (01.12.2026): alte H-Server-Logs und Port-Stoerungen
Anlass: Lessons-Learned-Sammlung DNS_Belade (Thomas 01.12.): HDXN1 24.02.2017 (Unload nicht moeglich,
Pods von Hand entriegelt, Lose vertauscht), HDXN2 29.06.2018 (Logout-Probleme), Lot 2x gefahren (2013),
dazu H-Server-Rohlogs HDXN2 und HDXU2 vom 08.-20.08.2021.

* **Aeltere H-Server-Logs** (2021, heute noch HDXU3): dort gibt es kein "Loading lot from port". 0.13.0 nimmt
  dann "-SN: Beginning LPTaction load/unload" bis "Received event SMIF Loading/Unloading Complete" als
  **Laden/Entladen** und CEID 9001 -> 9011 als **Pod verriegeln**. Das Los kommt aus der .lot.
  "Anlage beschaeftigt" kommt dort aus den Laeufen (Nass Beginn bis Logout).
  Bei neuen Logs aendert sich nichts (geprueft mit HDXU2 15.-22.10.2026: Blatt Be-Entladen Zelle fuer Zelle gleich).
* **Neues Blatt Port-Stoerungen**: Meldungen der Automatisierung (Host) am Port, die keine Anlagen-Alarme sind
  und bisher nirgends auftauchten:
  * alt: "Unload nicht moeglich! Bitte Pod platzieren", "PodLock war noch nicht ok", "invalid tool port
    position/status", "Operator chose to retry", "Manually unlocking ...-SN" (Pod von Hand entriegelt)
  * neu: "-SN: ERROR: Accepting only empty pods", "-SN: SmartTag error"
  Meldungen mit weniger als 2 min Abstand = ein Stoerfall (Beginn, Ende, Ports, Los, Meldungen, wie oft retry).
  Orange = 5 oder mehr retry oder 1 min und laenger.
* Blatt Be-Entladen: neue Spalte **Port-Stoerung (Host) dabei** bei jedem orangen Vorgang. Trend: Spalte
  "Port-Stoerungen (Host)" je Tag.
* Ergebnis 08.-20.08.2021:
  | | HDXN2 | HDXU2 |
  |---|---|---|
  | Laden ueblich P1/P2 (frei) | 65 / 63 s | 67 / 72 s |
  | Entladen ueblich P3/P4 | 59 / 62 s | 62 / 68 s |
  | Pod verriegeln | 6 s | 9-10 s |
  | Entladen laenger als ueblich | 23, alle mit Port-Stoerung | 22, davon 18 mit Port-Stoerung |
  | Port-Stoerungen (Host) | 25 (+44x nur von Hand entriegelt) | 22 (+17x) |
  Die langen Entladungen (bis 13 min) sind fast alle "Unload nicht moeglich": es stand kein leerer Pod an S3/S4.
  Das ist Warten auf den Bediener, nicht Mechanik.

## Neu in 0.13.2 (01.12.2026): Los zweimal gefahren
Anlass: Lessons Learned "Lot 2x gefahren" (HM Wet Etch, 2013): Los nach 50 min am selben Logpunkt noch einmal gefahren.

* Der H-Server schreibt je Los den Logpunkt und die Opn ("logpt:5788 opn:6317" bzw. "Found lot on logpt 4226,
  opn 6301"). Wird ein Los am **selben Logpunkt/Opn** mit **demselben Rezept** innerhalb von **24 h** ein zweites
  Mal nass prozessiert, steht beim zweiten Lauf im Blatt Laeufe:
  * Spalte **Problemlot**: "Los zweimal gefahren"
  * neue Spalte **Zweimal gefahren**: welches Los, wann zuerst, Logpunkt/Opn, Rezept
  * Uebersicht: "davon Los zweimal gefahren".
* Ein anderer Logpunkt ist der normale naechste Arbeitsgang (in 13 Tagen HDXN2 2021 kamen 440 Lose mehrmals,
  alle an verschiedenen Logpunkten). Monitorlose laufen tageweise oder mit anderem Rezept wieder am selben
  Logpunkt und werden deshalb nicht gemeldet. Laeufe, die nie nass wurden (Start abgebrochen), zaehlen nicht.
* Fehlt bei beiden Laeufen der Logpunkt: gleiches Rezept innerhalb 24 h reicht.
* Grenze aendern: ZWEIMAL_STUNDEN = 24 oben in dns821.py.
* Ergebnis: HDXN2 und HDXU2 08.-20.08.2021 und HDXU2 15.-22.10.2026: kein Los zweimal gefahren. Gegen einen
  nachgestellten Fall wie 2013 (gleiches Los, Logpunkt 1667, 50 min spaeter) schlaegt es an.
* Nur in der H-Server-Auswertung (nicht bei Diskettendaten allein).

## Neu in 0.13.3 (01.12.2026): Logout fehlgeschlagen / PP-Select abgelehnt
Hinweis Thomas 01.12.: "pp command select failure" sollte doppeltes Fahren verhindern, hat aber nicht immer
funktioniert. Fehlten die Logout-Daten, war das Los beim Wiederkommen 6 h nicht fahrbar.

* Neues Blatt **Logout-Fehler** (nur wenn etwas vorkommt), Zeile in der Uebersicht, Spalte
  **Logout/PP-Select Fehler** und Problemlot-Grund im Blatt Laeufe:
  * .log: "Command runLogout failed" (Los wurde prozessiert, aber nicht ausgeloggt)
  * .lot: "error: ppselect command failure  comment: ..." (Host lehnt Rezeptauswahl ab, z. B. CVS-Version)
* Gefunden: HDXU2 21.10.2026 15:14 (6249713/6249712) und 16:43 (6265989/6265988). Beide Batches liefen
  OHNE Rezeptauswahl vom Host ("Batch processing started" ohne "Selecting recipe", vermutlich an der Anlage
  gestartet) und fehlen deshalb im Blatt Laeufe; danach "Loading 'DISPO' into the SmartTag".
  HDXN2 13.08.2021 15:28: PP-Select abgelehnt (Pilot, Rezept MTSC1RHCLNM passt nicht zur CVS-Version).

## Neu in 0.13.4 (01.12.2026): Laeufe ohne Rezeptauswahl vom Host
Thomas 01.12.: sichtbar machen (vermutlich Qualifikationen, Testlaeufe o. ae.).

* Batches, die der H-Server sieht ("Batch status=UNPROCESSED" / "Batch processing started"), zu denen er aber
  kein "Selecting recipe" geschickt hat, stehen jetzt als eigene Zeile im Blatt **Laeufe** (orange).
* Neue Spalte **Rezeptauswahl**: "Host" oder "ohne Host (an der Anlage gestartet?)", dazu das Rezept laut
  Los-Spec, das der Host fuer das Los vorgesehen hatte. Spalte Rezept bleibt leer (der Host kennt es nicht).
* Uebersicht: "davon ohne Rezeptauswahl vom Host".
* HDXU2 15.-22.10.2026: 2 solche Laeufe, beide am 21.10. (6249713/6249712 14:25-15:14, Spec HXUD390;
  6265989/6265988 15:47-16:43, Spec 5676ASLR), bei beiden scheiterte danach der Logout.
  Alle anderen 291 Laeufe unveraendert.
* Alte H-Server-Logs (2021, HDXU3) haben keine Batch-Zeilen, dort laesst sich das so nicht erkennen.

## Neu in 0.13.5 (08.12.2026): Diskettendaten HDXU5 werden erkannt, HF-Konzentration
- **Diskettendaten werden am Inhalt erkannt, nicht mehr am Namen.** Bisher wurden in einem ZIP nur Dateien
  gelesen, deren Name mit proc/al anfaengt. Das HDXU5-Beispiel (TEMP.zip mit xu5-261204.csv und
  xu5-261204-al.csv) wurde deshalb uebergangen und es kam nur eine H-Server-Auswertung heraus.
  Jetzt wird jede CSV/TXT im Ordner und im ZIP angeschaut. Die HDXU5-Alarmliste
  (Dec.04.26,09:16:37:1,...,1b05,...) wird ebenfalls erkannt.
- Im Feld **Diskettendaten** steht bei einem Ordner jetzt, was gefunden wurde,
  z. B. "Ordner hdxu5 (Prozesslog 1, Alarme 1)". Steht dort "keine Diskettendaten erkannt", bitte melden.
- **HDXU5-Alarme vom H-Server passen jetzt zur Alarmliste der Anlage.** HDXU5 schickt den Alarmcode als
  Zahl (alid=1823 = 071F "ONB1 processing interrupt error"). Damit klappt auch der Uhrzeitabgleich
  (HDXU5 1.-4.12.: H-Server 124 s hinter der Anlage, 54 Alarme abgeglichen; vorher 0).
- **HF-Konzentration** im Blatt Laeufe (Spalten am Ende): HF Becken, HF Unit-Rezept, HF-Konz. Start/Mittel/
  Min/Max in %, HF Badalter (min) und Laeufe seit Badwechsel. Quelle ist das Prozesslog der Anlage
  ("Concentration 1" beim HF-Schritt im CHB). Im Blatt Abgleich steht je CHB die Spannweite.
  HDXU1/3 und HDXN schreiben die Konzentration ins Prozesslog. **HDXU5 schreibt keine** (im CHB nur
  Temperatur und Badalter), dort bleiben die Konz.-Spalten leer, Badalter steht trotzdem da.
  Der H-Server hat keine HF-Konzentration. Ohne Diskette gibt es die Spalten also nicht mit Werten.
- HDXU4: Es gab noch kein Beispiel fuer Diskettendaten. Wenn sie weiter nicht erkannt werden, bitte ein
  Beispiel mitbringen.

## Neu in 0.13.6 (08.12.2026): HDXU4 geprueft, Konzentrationsalarme
- HDXU4-Diskette (Temp.zip mit proc-xu4-261208.csv und al-xu4-261208.csv, 21.11.-08.12., 456 Laeufe)
  wird richtig gelesen. Sie hat dasselbe Format wie HDXU5.
- **HDXU4 schreibt ebenfalls keine HF-Konzentration** ins Prozesslog (im CHB nur Temperatur, Badalter,
  Laeufe seit Badwechsel). Die Konz.-Spalten bleiben dort leer.
- Neu: Spalte **HF-Konz.-Alarme im Lauf** im Blatt Laeufe. Das sind die Alarme "CHBx concentration
  L/LL/H/HH error" im HF-Becken des Laufs zwischen Wet Start und Wet End. Im Blatt Abgleich steht, wie viele
  Konzentrationsalarme es im Zeitraum gab und wie viele davon waehrend eines HF-Laufs kamen.
  HDXU4 21.11.-08.12.: 9 Konzentrationsalarme, keiner waehrend eines HF-Laufs.
