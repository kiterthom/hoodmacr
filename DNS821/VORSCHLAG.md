# DNS FC-821 (HDXU/HDXN): Prozesslog und Alarme zusammenführen – Bestandsaufnahme und Vorschlag

Stand 06.10.2026 · Quelle: `sammlung.zip` im Ordner HoodLog-Python · Prototyp `dns821.py`

## 1. Kurzfassung

* Die beiden Ebenen lassen sich **sicher verknüpfen**. Drei Schlüssel dafür sind in den Daten vorhanden:
  1. Die H-Server-Alarmnummer (ALID) ist der Anlagen-Alarmcode als 4 ASCII-Zeichen:
     `alid=1177695287` = `F247` (ST2 SMIF Lock time-out), `1110782032` = `B50P` (POS5 processing interrupt).
  2. Die Anlage schreibt beim Alarm-EIN **Los 1, Los 2 und Rezept** in ihre Alarmhistorie, wenn ein Lauf betroffen ist.
  3. Die Uhr der Anlage weicht vom H-Server konstant ab und lässt sich aus 1. automatisch bestimmen:
     HDXU1 +83 s (82–87), HDXN1 −127 s, HDXN2 −173 s.
* Die alte Access-Lösung hat genau das nicht genutzt: Sie rechnete `Lot Loading + aufsummierte Schrittzeiten` und
  suchte Alarme in einem Fenster von ±7 Minuten bis zu einem halben Tag. Das ist bei parallelen Läufen unscharf.
* Prototyp an **HDXU1** (H-Server-Logs 29.09.–06.10., Anlagen-CSV 08.09.–06.10.): alle 5 Läufe mit
  „Process Interruption“ bekommen ihren Alarm und das unterbrochene Becken. Beispiel unten.
* Vorschlag: als neue Anlagen-Familie in **LRLog** (HoodLog bleibt im Codefreeze), zweistufig wie bei TIN7.

## 2. Was in der Sammlung liegt

| Datei | Ebene | Inhalt |
|---|---|---|
| `YYMMDD.log` | H-Server | Ablauf je Los: Pod, „Received lot number“, Spec/Rezept, Logout-Daten (`S-RECIPE`, `S-TIME1/2`, `S-AGE1`, `S-BATHID`), „Lot … unloaded into pod“, Anlagenzustand (EXECUTING/PAUSE), `TOOL ALARM` |
| `YYMMDD.al` | H-Server | nur die Alarme, die die Anlage an den H-Server meldet (= die `TOOL ALARM`-Zeilen aus dem .log), `alcd=80` gesetzt / `00` gelöscht. **Das ist vermutlich das „ALL“.** HDXU1: 12 Zeilen in einer Woche |
| `YYMMDD.lot` | H-Server | Badstatus alle 2 min (LPD, ONB1/2, CHB1/2: Temperatur, Resistivity, Lebensdauer) – das, was das Makro „Monster Hood“ ausliest |
| `proc-*.csv` | Anlage | Export der `Process.NNNN.Log`: je Lauf Lose, Wafer, Lot Loading/Unloading, Wet Process Start/End, Flow Recipe, je Flow-Schritt Becken, Unit-Rezept, Soll-/Ist-Zeit, je Unit-Schritt Inhalt, Temperatur (Start/Max/Min/Mittel/Streuung), Resistivity, Konzentration, Lebensdauer und die Flags **Process Interruption, Temperature/Chemical/Resistivity Alarm** |
| `al-*.csv` | Anlage | komplette Alarmhistorie der Anlage: Datum, Zeit, Text, Code, ON/OFF, Level, Los 1, Los 2, Rezept. HDXU1: 497 Zeilen ab 11.03.2026 |
| `FC821L22conv.exe` | – | „Screen FC-821L22 Log File Loader“, Advanced Dynamic Solutions GmbH, 2002, VB6. Liest **nur** die proc-CSV in die Tabellen `FlowRecipes` → `FlowSteps` → `UnitSteps` (Felder wie oben) |
| `DNS2000 HDXU-leer.mdb` | – | Access-DB mit diesen drei Tabellen, Formular `frmImportAlarms` (al-CSV über Excel in Tabelle `Alarme`), Knopf „Compute Cumulated FlowStepTime“, Abfragen `FlowsAndAlarms`, `…_15_Days`, `…_90_Days`, `Mit Process Interrupiton 1`, `Abbruchsreport`. Zuordnung: `LotLoading + FlowStepProcessTimeCumulated` liegt im Fenster um `AlarmDate`, nur Unit-Schritte mit `ProcessInterrupt=1` |

## 3. Unterschiede zwischen den Anlagen

| Anlage | H-Server-Log | Prozess-CSV | Alarm-CSV | Hinweise |
|---|---|---|---|---|
| HDXU1 | Standard (FabView, TOOL ALARM) | Format A: Schritte **ohne Uhrzeit**, nur Dauer · 1070 Läufe 08.09.–06.10. | ON/OFF mit Los/Rezept | Referenz für den Prototyp |
| HDXU2 | – | – | – | **nicht in der Sammlung** |
| HDXU3 | **andere H-Server-Software**: `Tool event: CEID=…`, Lose als `GARVXU3 <Los>`, Meldung `TRUNCATED S6F11 … DELETED n STEP RECORDS` | Format A · 860 Läufe 07.09.–06.10. | **im ZIP defekt** (`1zumpacken-xu3.zip`: die ersten 1,7 MB sind Nullen; nur `proc-xu3-261006.csv` lesbar, `al-xu3-*.csv` und `proc-xu3-260203.csv` nicht) | CHB2 ≈ 120 °C im .lot (Schwefelsäure) |
| HDXU4 | ältere Software: `UOB Signal`, `Smif event POD_…`, an den H-Server kommt fast kein Alarm (nur `alid=41 'Reserved'`) | – | – | ohne Anlagen-CSV keine Alarmzuordnung möglich |
| HDXU5 | – (nicht in der Sammlung) | **Format C (alt)**: Trenner `>`, `LotID,los1,los2` in einer Zeile, Datum `Oct.06.26`, `Lot Unloaing`, `STEP1`, `LPD DRY STEP`, kein Chemical Alarm · 472 Läufe 22.09.–06.10. | **ohne ON/OFF und ohne Los**, Code als Hex (`0173`), dafür Einheit (`ONB1`, `ST5/6`) | Zuordnung nur über die Zeit |
| HDXN1, HDXN2 | wie HDXU1 | **Format B**: zusätzlich `Flow Step Start/End Time` (echte Uhrzeit), DIWFlow, DSonic, N2Conc, LifeUpAlarm · je genau 3000 Läufe (ab 15.08. bzw. 22.08.) | ON/OFF mit Los/Rezept | 3000 = vermutlich Grenze des Exports |

**Positionen (Thomas, 06.10.):** POS1 = CTC (Übergabe), POS2 = LPD (Trockner, kann auch HCl/HF), POS3 = ONB1, POS4 = CHB1,
POS5 = ONB2, POS6 = CHB2 – bei allen Anlagen gleich. Wer ONB1 fährt, geht danach nur in CHB1, wer ONB2 fährt, nur in CHB2
(kein Muss, die Rezepte steuern es). Die Daten bestätigen POS3 = ONB1 und POS5 = ONB2. CSB5 ist die Chemieversorgung von POS5.
**HDXU2** hat kein nutzbares Diskettenlaufwerk; sie ist baugleich mit HDXU1, alles von HDXU1 gilt dort ebenso.

## 4. Wie der Prototyp zusammenführt

1. Prozess-CSV lesen (Formate A, B, C) → Läufe mit Flow-Schritten und Unit-Schritten.
   Bei Format A werden Schrittzeiten ab `Wet Process Start` aufsummiert und als „geschätzt“ markiert.
   Gegen HDXN1 geprüft (dort gibt es echte Zeiten): Median 2 min daneben, 90 % unter 13 min, weil Wartezeiten
   zwischen den Becken fehlen. Deshalb hat der Schritt mit dem Unterbrechungs-Flag Vorrang vor der Zeit.
2. Alarm-CSV lesen, EIN/AUS zu Intervallen paaren (Dauer).
3. H-Server-.log lesen: `TOOL ALARM` (ALID → Code), Los empfangen, Los entladen, PAUSE/EXECUTING.
4. Uhrzeitversatz = Median aus H-Server-Alarm minus gleichem Code in der Anlagenhistorie.
5. Alarm → Lauf: (a) Los steht im Alarm → sicher; (b) sonst Zeit, wenn nur ein Lauf nass ist;
   (c) mehrere parallel → der mit Unterbrechung; sonst offen („2 Läufe parallel“).
6. Lauf → H-Server: Los empfangen/entladen und Pausendauer im Laufzeitraum.

Ausgabe je Anlage (xlsx): **Abgleich** (Zahlen und Versatz), **Laeufe** (eine Zeile je Lauf, orange bei Flag oder Alarm),
**Alarme** (jeder Alarm mit Lauf, Schritt und Art der Zuordnung), **Schritte** (alle Unit-Schritte mit Temperaturen und Flags).

## 5. Ergebnis HDXU1

**29.09.–06.10.** (Zeitraum der H-Server-Logs): 301 Läufe, 6 Anlagenalarme, 6 von 6 H-Server-Alarmen in der Anlagenhistorie gefunden.

* **05.10. 00:51, Lose 6274047 / 6274041, HXUD600:** Schritt 07 ONB2 „Step 2“ unterbrochen.
  01:39 `B50P` POS5 processing interrupt error (Los steht im Alarm) und `X50V` CSB5 chemical flow rate error,
  beide aus um 07:18. H-Server: Anlage **340 min in PAUSE**, Lose um 07:45 entladen. Das alte Makro sah nur einen langen Lauf.
* **30.09. 22:57, Los 6237201, HFLAST460SR:** `F246`/`F247` ST2 SMIF error / Lock time-out (Ladeport), Lauf bis 02:00.
* `ZZ03` Disagreement of machine and scheduling (30.09. 23:26) bleibt offen: zwei Läufe gleichzeitig nass, kein Los im Alarm.

**08.09.–06.10.** (ganze Prozess-CSV): 1070 Läufe, davon 5 mit Process Interruption, **alle 5 mit zugeordnetem Alarm**.
64 Anlagenalarme: 10 über das Los, 5 über Zeit + Unterbrechung, 3 offen (parallel), 46 ohne Lauf
(meist Wartung: Chemical section maintenance cover open, CSB5 maintenance door open, Robot section cover interlock defeated).

Zum Vergleich die anderen Anlagen (gleiches Programm, ohne Anpassung): HDXN2 3 Läufe mit Temperature Alarm
(`B505` POS5 Temp. lower error), HDXN1 1 Lauf mit Unterbrechung (POS3), HDXU5 10 Läufe mit Alarm über die Zeit, HDXU3 2 Läufe
mit Unterbrechung, aber ohne Alarm-CSV keine Ursache.

## 5a. Störereignisse und Weiterfahrversuche (v0.2, nach Thomas' Rückmeldung 06.10.)

* **Störereignis:** Alarme, die innerhalb von 2 min nacheinander kommen, sind ein Ereignis. Rolle je Alarm:
  „processing interrupt“ = **Folge** (Anlage hat angehalten), alles andere = **Ursache** (z. B. CSB5 chemical flow rate error).
* **Weiterfahrversuche stehen im Prozesslog:** Nach dem Weiterfahren schreibt die Anlage denselben Flow-Schritt noch einmal
  (z. B. zweimal `[Flow Recipe Step,07]`). Der 1. Versuch hat `Process Interruption,1` und die Zeit bis zum Abbruch,
  der 2. Versuch die volle Zeit oder wieder einen Abbruch. Gezählt: HDXU1 5 Läufe, HDXU3 2, HDXN1 1, HDXU5 1 (ohne Flag).
* **H-Server:** Pause ab / Weiterfahrt (EXECUTING), welche Lose auf Hold gesetzt wurden – auch die Lose des zweiten Laufs,
  der gerade in der Anlage war („mitbetroffen“, z. B. 05.10. Lose 6221690/6228133: 394 min nass statt 41).
* Neues Blatt **Stoerungen** (eine Zeile je Ereignis): Beginn, Alarm aus, Pause/Weiterfahrt, Stillstand, Ursache, Folge, Becken,
  Lauf, unterbrochener Schritt, Abbruch Nr, Versuche, Wiederholung ab (geschätzt), Ergebnis, Lose auf Hold, mitbetroffene Läufe.
  Im Blatt Schritte gibt es die Spalte „Versuch“, im Blatt Laeufe „Weiterfahrversuche“ und „Ergebnis“.
* HDXU1-Beispiele: 05.10. HCL-Schritt in ONB2 nach 48 s abgebrochen, 340 min Stillstand, 2. Versuch vollständig, Rezept zu Ende.
  10./11.09. SC2-Schritt in ONB1 zweimal abgebrochen (19:07 und 07:27 am Folgetag), danach aufgegeben und die restlichen
  Schritte gefahren; der mitbetroffene Lauf war 807 min nass statt 43.

## 5b. Vergleich mit FC821L22conv.exe / Access-DB (v0.3)

* Die Exe liest **dieselbe proc-CSV** und keine weiteren Daten. Ihre Schlüsselwörter (aus der Exe gelesen):
  `Top -----<`, `[Flow Recipe Step`, `<Step`, `<Pre-Step`, `<Post-Step`, Lot-Kopf und je Unit-Schritt Process Time/Content,
  Temperature 1–5, Resistivity 1–5, Concentration 1 und 2 (je 5), Interrupt-/Alarm-Flags, Life Time/Count, Correction Time,
  Chamber Pressure, Lifter Speed 1/2, N2 Blow. Das sind die Tabellen FlowRecipes → FlowSteps → UnitSteps.
* Seit v0.3 hat das Blatt **Schritte** alle diese Werte (je Unit-Schritt Start/Max/Min/Mittel/Streuung) plus die HDXN-Zusatzwerte
  DIWFlow, DSonic, N2Conc, LifeUpAlarm und Flow Step Start/End Time, die die Exe nicht kennt. Damit ist die Auflösung mindestens
  die der Datenbank; eine gefüllte Datenbank wird nicht gebraucht.
* Die Exe kann nur Format A (HDXU1/3). HDXN (zusätzliche Zeilen) und HDXU5 (`>`-Trenner, `STEP1`) liest der Prototyp, die Exe vermutlich nicht.
* Was die DB darüber hinaus machte: kumulierte Schrittzeit ab Lot Loading und Alarmsuche im Zeitfenster – im Prototyp ersetzt
  durch Los im Alarm, Schritt mit Unterbrechungs-Flag, Versuchszählung und H-Server-Zeiten.

## 6. Vorschlag für den Ausbau

* **Ort:** neue Familie in LRLog (`dnsmodel.py`, `dnsreport.py`), Start wie gewohnt `python start.py cli HDXU1 260929 261006`.
  HoodLog bleibt unverändert (Codefreeze, Makro „Monster Hood“ läuft dort weiter).
* **Ebene 1 – H-Server** (immer vorhanden, Pfad `H:\frlxhdxu1z\usr3\log\hdxu1`): Laufliste je Los aus dem .log
  (empfangen, Rezept, Logout-Daten, entladen, Pausen), Badstatus aus dem .lot als Tagesblätter, H-Server-Alarme aus .al/.log.
* **Ebene 2 – Anlage** (nur wenn vorhanden): liegen `proc-*.csv` / `al-*.csv` im Logordner oder als ZIP daneben,
  kommen die Spalten „Anlage: Unterbrechung“, „Anlage: Alarme“ und die Blätter „Alarme“, „Schritte“ dazu – genau wie
  „Steuerung: Ursache“ bei TIN7. Ohne die Dateien bleibt die Auswertung wie Ebene 1.
* **Anlagen-Tabelle** `ANLAGEN` wie bei HDN9xx: Formatvariante (A/B/C, H-Server neu/alt), POS → Becken, Solltemperaturen.
  Der Uhrzeitversatz wird jedes Mal neu bestimmt.
* **Keine Access-DB mehr nötig.** Die DB und die Exe bleiben nur als Vorbild für die Felder.
* Reihenfolge: HDXU1 fertig machen → HDXN1/2 (Format B, beste Daten) → HDXU3 (anderes H-Server-Log) → HDXU5/HDXU4 (alt).

## 7. Offene Punkte

1. HDXU3-Daten liefert Thomas nach. HDXU4 ohne Anlagen-CSV, HDXU5 ohne H-Server-Logs. HDXU2 = wie HDXU1 (keine Daten möglich).
2. Meinst du mit „ALL“ die `.al`-Dateien vom H-Server? Dann sind sie im Prototyp drin; die Anlagen-Alarmhistorie (`al-*.csv`) ist viel vollständiger.
3. ~~POS-Nummern~~ geklärt (siehe Abschnitt 3), im Prototyp als Spalte „Einheit“ im Blatt Alarme.
4. HDXN-Exporte enden bei genau 3000 Läufen – lässt sich am Export ein Zeitraum wählen?
