# Ausschreibungsradar

Findet öffentliche Ausschreibungen aus Deutschland, Österreich, der Schweiz und den
Niederlanden zu **Security Awareness, Phishing-Simulation, Schulungen und
E-Mail-Sicherheit** und legt sie in einen Posteingang, den du abarbeiten kannst. Dazu
kommt der Blick auf den Markt: wer gewinnt, welche Verträge bald enden und wann neu
ausgeschrieben wird.

Es hängt an keinem CRM und an keinen fremden Notizen. Alles lebt in diesem Ordner, ohne
Konto, ohne Schlüssel und ohne Abhängigkeiten außer Python.

![Auswertung im dunklen Modus: Kernaussagen, medianer Auftragswert, Veröffentlichungen im Jahresverlauf und auslaufende Verträge](docs/bilder/auswertung.png)

| Posteingang: was zu deinen Suchbegriffen passt | Vertragsenden: wen du anrufen kannst, bevor neu ausgeschrieben wird |
|---|---|
| ![Posteingang mit Zählern, Filtern und der Liste laufender Ausschreibungen](docs/bilder/posteingang.png) | ![Kalender der Vertragsenden und die Liste der auslaufenden Verträge](docs/bilder/vertragsenden.png) |

> **Zur Sprache.** Die Oberfläche, die Suchprofile und alles, was du am Bildschirm liest,
> sind auf Deutsch. Der Quelltext, seine Kommentare und die Namen der Befehle sind
> spanisch geblieben: Dieses Projekt ist die deutsche Fassung von `licitaciones-radar`,
> und so lassen sich Verbesserungen zwischen beiden übernehmen. Zahlen in den
> Kommentaren, die von PLACSP oder Katalonien sprechen, wurden an den spanischen Daten
> gemessen.

---

## Loslegen

**Als Mac-App.** Lade `Ausschreibungsradar.X.Y.Z.zip` vom
[neuesten Release](https://github.com/danielsanmartin-lang/ausschreibungsradar/releases/latest),
entpacke es und zieh `Ausschreibungsradar.app` in den Ordner „Programme“. Danach genügt
ein Doppelklick, und neue Versionen installiert die App selbst.

> **Beim ersten Öffnen** blockiert macOS die App, weil sie nicht mit einem
> Apple-Zertifikat signiert ist. Das passiert nur einmal:
>
> - **macOS 15 oder neuer:** Öffne die App, schließe die Meldung und geh zu
>   Systemeinstellungen → Datenschutz & Sicherheit. Dort steht, dass
>   „Ausschreibungsradar“ blockiert wurde: Klick auf **Dennoch öffnen**.
> - **macOS 13 oder 14:** Rechtsklick auf die App → **Öffnen**, dann bestätigen.

**Aus dem Quelltext.** Ein Doppelklick auf `start.command` ruft Neues ab und öffnet den
Posteingang im Browser. Oder im Terminal:

```bash
python3 radar.py serve
```

Die Mac-App baust du daraus so:

```bash
python3 herramientas/construir_app.py
```

Voraussetzung ist **Python 3.9 oder neuer** (python.org oder `brew install python3`).
macOS bringt es nicht mehr von Haus aus mit.

### Das erste Mal

Eine neue Installation baut die Daten in zwei Schritten auf:

| # | Schritt | Was er bringt | Download |
|---|---|---|---|
| 1 | **Was gerade läuft** | der laufende und der vorige Monat | rund 300 MB, ein bis zwei Minuten Verarbeitung |
| 2 | **Zwei Jahre Historie** | rund 500.000 Bekanntmachungen für Vertragsenden, Auftragnehmer und Auswertung | rund 3,3 GB, 15 bis 25 Minuten Verarbeitung |

Nach Schritt 1 kannst du arbeiten, Schritt 2 läuft im Hintergrund weiter. Bricht er ab,
setzt der nächste Start dort wieder an. Solange er fehlt, sind „Vertragsenden“ und
„Auswertung“ fast leer: Sie leben von der Historie. Rechne für Datenbank und Cache mit rund
6 GB Platz (hochgerechnet aus zwei Monaten).

Danach sucht die App bei jedem Öffnen und, solange sie läuft, alle zwei Stunden nach
Neuem.

### Wo deine Daten liegen

| Was | Aus diesem Ordner gestartet | Als Mac-App |
|---|---|---|
| Datenbank und Cache | `data/` | `~/Library/Application Support/Ausschreibungsradar/data/` |
| Deine Suchbegriffe | `config/suchprofile.json` | `~/Library/Application Support/Ausschreibungsradar/config/suchprofile.json` |

Beides wird nie versioniert und von keinem Update überschrieben. Bringt eine Version neue
Suchbegriffe des Teams mit, kommen sie zu deinen dazu; deine bleiben. Eine Datenbank der
Version 1.0.0 öffnet diese Version direkt; Bearbeitungsstände und Notizen bleiben
erhalten.

Eine App, die auf diesem Mac schon einmal **aus diesem Ordner** gestartet wurde, merkt
ihn sich: Auch wenn du sie danach nach „Programme“ ziehst, nutzt sie weiter diesen Ordner
und seine Datenbank. So vergisst sie ihn wieder:

```bash
defaults delete app.zepo.ausschreibungsradar carpetaProyecto
```

### Updates

Die App aktualisiert sich selbst. Bei jedem Öffnen fragt sie GitHub nach dem neuesten
veröffentlichten Release. Ist es neuer, lädt sie es, prüft es, startet neu und zeigt, was
sich geändert hat. Datenbank, Bearbeitungsstände, Notizen und deine eigenen Suchbegriffe
bleiben erhalten.

- **App in „Programme“:** Sie lädt die App, die am Release hängt, vergleicht sie mit dem
  SHA-256 von GitHub und tauscht sich beim Neustart aus. Darf dein Benutzer dort nicht
  schreiben, sagt sie es und versucht es am nächsten Tag wieder.
- **Dieser Ordner:** Sie ersetzt den Programmcode und hebt den alten auf, bis die neue
  Version sauber gestartet ist.
- **Ohne Internet** läuft die vorhandene Version einfach weiter.

**Von 1.0.0 aus** muss die Mac-App einmal von Hand ersetzt werden, denn 1.0.0 kann sich
noch nicht selbst austauschen.

---

## Die Quellen

| Quelle | Rolle |
|---|---|
| **Bekanntmachungsservice** (`oeffentlichevergabe.de`, Beschaffungsamt des BMI) | die Hauptquelle; frei, ohne Schlüssel, Lizenz CC0 |
| **TED: Österreich, Schweiz, Niederlande** (EU-Amtsblatt, Search API v3) | die Quelle für die drei Nachbarländer; frei, ohne Schlüssel |
| **TenderNed** (Niederlande) | nationale Ausschreibungen und Marktkonsultationen, die nicht in TED stehen; frei, Lizenz CC0 |
| **USP** (Unternehmensserviceportal, Österreich) | die amtliche Suche mit den kleineren Vergaben, die nicht in TED stehen; frei |
| **TED: Deutschland** | vorhanden, aber ab Werk aus: Es bringt für Deutschland kaum Neues |

Oberhalb der EU-Schwellenwerte ist die Veröffentlichung im Bekanntmachungsservice seit dem
25.10.2023 Pflicht (§ 10a VgV). Darunter liefern viele Plattformen der Länder und
Kommunen zu.

Der Konnektor lädt jeden Zeitraum in **zwei Formaten** und führt sie zusammen. Der
OCDS-Export ist bequem, lässt aber weg, was im eForms-XML steht: die Angebotsfrist, das
Geschäftszeichen, die meisten Zuschlagswerte, die Zahl der Angebote, die
Zuschlagskriterien, Verlängerungen und die Kontakte der Vergabestelle.

Der Dienst stellt nur **abgeschlossene Tage** bereit: Was heute veröffentlicht wird,
siehst du morgen.

Das deutsche TED einmal mit abfragen:

```bash
python3 radar.py ingest --fuente ted --reiniciar-cursor --dias 365
```

### Österreich, Schweiz und Niederlande

Der erste Abruf holt zwei Jahre (rund 14.000 Bekanntmachungen, etwa fünf Minuten), danach
kommt nur noch Neues dazu. Vier Dinge sind anders als bei den deutschen Daten:

- **Geladen wird nur, was passen kann:** die IT-Bereiche nach CPV und alles, was einen
  deiner Suchbegriffe enthält. Wenn du die Suchbegriffe änderst, fragt der nächste Abruf
  die zwei Jahre deshalb neu ab.
- **Deine Suchbegriffe gelten auch auf Niederländisch, Französisch und Italienisch.** Zu den
  gängigen Fachwörtern kennt die App die Entsprechungen (`radar/idiomas.py`), etwa
  `informatiebeveiliging` zu `informationssicherheit`. An den deutschen Treffern ändert das
  nichts.
- **Schweizer Beträge stehen in Euro**, umgerechnet zu einem festen Kurs, damit sie sich
  vergleichen lassen. Der veröffentlichte Betrag in Franken steht in der Detailansicht
  daneben.
- **TenderNed und USP ergänzen TED.** Dort wird nur nach deinen Suchbegriffen gefragt, nicht
  nach der ganzen IT. Was auch in TED steht, wird mit der TED-Bekanntmachung zu einem Vorgang
  verbunden und erscheint nur einmal. Das USP bekommt höchstens eine Suche pro Sekunde.

---

## Was die App zeigt

- **Heute:** vorgemerkte Anrufe, Änderungen an Beobachtetem, ablaufende Fristen sowie
  baldige und überfällige Neuausschreibungen. Hat die Vergabestelle danach etwas
  veröffentlicht, ist es dort verlinkt. Dazu, was du noch nicht geprüft hast: Treffer, deren
  Frist in 14 Tagen endet, und die fünf, die am besten passen. Leere Abschnitte stehen
  zugeklappt am Ende, und „Verwerfen“ lässt sich rückgängig machen.
- **Posteingang:** was zu deinen Suchprofilen passt, eine Karte je Vorgang. Jede Karte
  sagt, warum sie da ist und aus welchem Land sie kommt; „Land“ zeigt nur eines davon.
  „Beobachten“, „Abgegeben“ und „Verwerfen“ gelten für den ganzen Vorgang, also auch für
  spätere Korrekturen und den Zuschlag. Was wahrscheinlich nur zufällig passt, etwa die
  Schulung zu einem neuen Krankenhaussystem, steht zugeklappt am Ende unter „Fragliche
  Passung“. Es zählt überall mit, und im Excel hat es ein eigenes Blatt. Die Zahl in der
  Seitenleiste nennt, was noch läuft und ungeprüft ist.
- **Überblick:** was seit dem letzten Abruf, der letzten Woche oder dem letzten Monat neu
  ist. Unten links öffnet ein Klick auf „letzter Abruf“ jederzeit, was der jüngste Abruf
  gebracht hat, auch wenn ihn die App nebenbei selbst gemacht hat. Dort steht auch die
  neueste Bekanntmachung je Quelle: So siehst du, warum ein Abruf nichts Neues bringt.
- **Weitere Ausschreibungen:** alles, was nicht zu deinen Profilen passt, nach Themen
  geordnet (Cybersicherheit, Cloud, KI, Software, Hardware, Netzwerk …).
- **Dynamische Systeme:** Dynamische Beschaffungssysteme für Cybersicherheit, in die du
  dich noch aufnehmen lassen kannst.
- **Beobachtet:** deine Auswahl, mit Hinweisen zu Fristen, Unterlagen und Zuschlägen.
- **Vertragsenden:** vergebene Verträge, die bald enden, für den Anruf vor der neuen
  Ausschreibung. Ist das Enddatum errechnet, steht „geschätzt“ oder „ungefähr“ dabei.
- **Auftragnehmer** und **Vergabestellen:** Ranglisten mit einem Profil je Unternehmen und
  Stelle, Favoriten und Partnern. `GmbH`, `GmbH & Co. KG`, `ARGE` und andere
  Schreibweisen einer Firma zählen zusammen. Tritt sie auch unter einem anderen Namen auf,
  steht „auch bekannt als“ dabei, und die Suche findet sie unter jedem ihrer Namen.
- **Auswertung:** Auftragswerte, Preisabschläge, Zahl der Angebote, Fristen und Laufzeiten,
  für alle Länder oder eines davon, dazu der Vergleich der Länder und eine Karte der
  deutschen Bundesländer. Jede Zahl lässt sich anklicken und zeigt ihre
  Vorgänge.

Die Listen gibt es als Excel, den Posteingang auch als CSV, Auswertung und Profile als
PDF.

Beim Abruf werden alle Quellen gleichzeitig geladen. Jede hat ihre eigene Zeile mit Stand und
geschätzter Restzeit, bei größeren Downloads auch mit der Geschwindigkeit. Darunter steht,
wie lange der ganze Abruf noch dauert, einschließlich der Auswertung danach. Am längsten
braucht meist das USP, weil die App dort zwischen zwei Anfragen absichtlich wartet.

---

## Die Suche schärfen

Unter „Suchbegriffe“ stehen die Wörter, die deine Suche definieren. „Vorschau“ sagt vor
dem Speichern, wie viele Treffer dazukommen und wegfallen. Neu geladen wird dabei nichts.

- **Eindeutige Begriffe** reichen allein: `phishing`, `dmarc`, `awareness-plattform`.
- **Mehrdeutige Begriffe** zählen nur mit **erforderlichem Kontext**: `schulung` allein ist
  nichts, `schulung` und `it-sicherheit` zusammen sind ein Treffer.
- **CPV-Codes** geben Punkte, nehmen aber nie allein auf.
- **Ausschlüsse** stechen alles andere. Halte sie kurz: Sammelausschreibungen bündeln oft
  IT-Sicherheit, Brandschutz und Erste Hilfe, und `brandschutz` würde sie verstecken.

Im Deutschen kommt es dabei auf drei Dinge an:

1. **Ein Begriff greift nur am Wortanfang.** `sicherheit` findet dank Bindestrich
   `IT-Sicherheit`, aber nicht `Informationssicherheit`. Solche Komposita einzeln
   eintragen.
2. **Begriffe aus mehreren Wörtern doppelt eintragen**, mit Leerzeichen und mit
   Bindestrich: `social engineering` findet `Social-Engineering` nicht.
3. **Umlaute und ß sind egal:** `Maßnahmen` = `Massnahmen`, `Prüfung` = `Prufung`. Nur die
   Schreibweise mit e (`Pruefung`) zählt als eigenes Wort.

---

## Was nicht abgedeckt ist

- **Vergabeunterlagen werden nicht durchsucht**, nur Titel, Auftragsgegenstand und
  Losbeschreibungen.
- **Unterhalb der EU-Schwellenwerte** kann etwas fehlen; Direktaufträge werden oft gar
  nicht veröffentlicht.
- **Kleinere Aufträge aus den Nachbarländern sind nur zum Teil dabei.** Für die Niederlande
  und Österreich kommen sie aus TenderNed und dem USP, aber nur, wenn sie zu deinen
  Suchbegriffen passen. Für die Schweiz fehlt, was nur auf simap.ch steht.
- **Viele Bekanntmachungen nennen keinen Auftragswert.** Wer nach Auftragswert filtert,
  sieht sie nicht.
- **Der Zuschlag kommt als eigene Bekanntmachung.** Wie lange eine Vergabestelle vom
  Fristende bis zum Zuschlag braucht, lässt sich deshalb nur selten messen.
- **Einige Schwellen stammen aus Spanien.** Wie ähnlich zwei Titel sein müssen, damit eine
  Markterkundung mit ihrer Ausschreibung verknüpft wird, wurde dort gemessen und für
  deutsche Daten noch nicht nachgemessen. Solche Verknüpfungen stehen als „wahrscheinlich“
  oder „möglich“ da.

---

## Befehle

```bash
python3 radar.py ingest                             # Neues seit dem letzten Abruf
python3 radar.py ingest --primera-carga             # beide Schritte der Erstbefüllung
python3 radar.py ingest --primera-carga --etapas 2  # nur die Historie
python3 radar.py ingest --backfill 2025             # ein bestimmtes Jahr
python3 radar.py serve                              # App unter http://127.0.0.1:8812
python3 radar.py match                              # Suchprofile neu auswerten
python3 radar.py export ausschreibungen.csv         # Posteingang als CSV
python3 radar.py vencimientos                       # Verträge, die bald enden
python3 radar.py adjudicatarios                     # Rangliste der Auftragnehmer
python3 radar.py estado                             # Zahlen und Zustand der Quellen
python3 radar.py doctor                             # Selbstdiagnose
python3 radar.py programar                          # automatischer Abruf jeden Morgen
python3 radar.py actualizar                         # neueste Version holen
```

`python3 radar.py --help` nennt auch die übrigen.

## Wenn etwas schiefgeht

| Was du siehst | Was hilft |
|---|---|
| Der Posteingang ist leer | Die Erstbefüllung fehlt: `python3 radar.py ingest --primera-carga --etapas 1` |
| „Vertragsenden“ und „Auswertung“ sind fast leer | Schritt 2 fehlt noch: `python3 radar.py ingest --primera-carga --etapas 2` |
| Eine Quelle meldet einen Fehler | `python3 radar.py doctor` prüft Zertifikate, Netz, Datenbank und Cache und nennt die Abhilfe |
| Ein Download bricht ab | Nichts tun: Er wird wiederholt und setzt dort an, wo er stand |
| Die App startet nicht | Meist fehlt Python. `start.command` sagt im Terminal, was los ist |

---

## Wie es gebaut ist

Reine Standardbibliothek, dazu HTML, CSS und JavaScript ohne Framework und ohne Build.

```
radar.py                           Kommandozeile
radar/sources/oeffentlichevergabe.py   Konnektor: Tage und Monate, Cache, OCDS
radar/sources/eforms.py            was nur im eForms-XML steht
radar/sources/ted.py               EU-Amtsblatt: Deutschland und die Nachbarländer
radar/sources/tenderned.py         TenderNed: nationale Vergaben der Niederlande
radar/sources/usp.py               Unternehmensserviceportal: Vergaben aus Österreich
radar/sources/por_terminos.py      was beide gemeinsam haben
radar/paises.py                    die Länder und der Kurs des Franken
radar/idiomas.py                   Suchbegriffe auf Niederländisch, Französisch, Italienisch
radar/model.py                     eine Bekanntmachung, quellenübergreifend
radar/matching.py                  Suchprofile und die Begründung je Treffer
radar/categorias.py                Themen unter „Weitere Ausschreibungen“
radar/enlaces.py                   Markterkundung ↔ Ausschreibung
radar/db.py                        SQLite mit Volltextsuche und Versionen
radar/consultas/                   Abfragen der einzelnen Ansichten
web/                               Oberfläche
macos/                             das Fenster der Mac-App (Swift)
tests/                             Tests ohne Netz
```

Die Tests laufen mit:

```bash
python3 -m unittest discover -s tests -t .
```

Die Beispiele unter `tests/fixtures/` sind echte Downloads des Bekanntmachungsservice
(CC0), aus TED, aus TenderNed (CC0) und aus dem USP.

### Eine neue Version veröffentlichen

Ein Push aktualisiert niemanden: Es zählt das **neueste Release auf GitHub**. Sobald es
veröffentlicht ist, installiert es sich bei allen beim nächsten Öffnen.

1. `__version__` in `radar/__init__.py` erhöhen.
2. App bauen, Binary ablegen und ZIP packen:

   ```bash
   python3 herramientas/construir_app.py --forzar --prefabricar --zip
   ```

3. Committen, nach `main` bringen und das Release mit **derselben Nummer** und dem ZIP
   anlegen. Ohne ZIP können sich die Apps in „Programme“ nicht aktualisieren:

   ```bash
   gh release create v2.21.0 "Ausschreibungsradar 2.21.0.zip" --title "v2.21.0 – …" --notes-file notizen.md
   ```

Die Release-Notes erscheinen nach dem Update in der App, also auf Deutsch und für die
Nutzer schreiben. **Keinen SHA-256 in die Notes setzen**, auch wenn `--zip` einen ausgibt:
Version 1.0.0 vergleicht ihn mit der falschen Datei und verweigert dann das Update. GitHub
veröffentlicht die Prüfsumme des Anhangs ohnehin.
