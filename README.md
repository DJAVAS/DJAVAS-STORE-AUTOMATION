# Vintage Store – Bots und Master-Sheet

Automatische Inventar- und Buchhaltungslösung für den Store (Laden + Shopify, Differenzbesteuerung §25a UStG).
Alles läuft auf dem Mac mini; die Daten liegen im Google Sheet „Master“.

- **Bot 1 – Erfassen** (`bot_neu.py`): neue Stücke und Ausgaben erfassen
- **Bot 2 – Verkauf** (`bot_verkauf.py`): Verkäufe, Gutscheine, Tausch, Retoure, Ausbuchen
- **Bot 3 – Info** (`bot_info.py`): Auskunft für das Team (nur lesen)
- **Sync** (`sync.py`): Shopify-Abgleich (nur aktiv, wenn Shopify in der `.env` eingetragen ist)

---

## 1. Schnellübersicht: Welche Aufgabe, welcher Bot?

| Aufgabe | Bot | Befehl / Eingabe |
|---|---|---|
| Neues Stück erfassen | Erfassen | `/neu` → Fotos senden |
| Stück aus der alten Tabelle übernehmen | Erfassen | `/neu` → kopierte Zeile einfügen |
| Sonstige Ausgabe buchen | Erfassen | `/ausgabe 24,90 Versandkartons Verpackung` |
| Vorhandenes Stück nach Shopify | Erfassen | `/online VS-0042` |
| Verkauf buchen | Verkauf | `VS-0042 35,00 TX48213` |
| Mehrere Artikel in einer Zahlung | Verkauf | eine Zeile pro Artikel |
| Gutschein ausstellen | Verkauf | `/gutschein 50 für Anna` |
| Mit Gutschein bezahlen | Verkauf | beim Verkauf Button „🎟 Gutschein anrechnen“ |
| Tausch | Verkauf | `/tausch` |
| Rückgabe | Verkauf | `/retoure VS-0042 35 passt nicht` |
| Verschenken / defekt / privat | Verkauf | `/ausbuchen VS-0042 Influencer Anna` |
| Etwas nachschauen | Info | `/suche`, `/artikel`, `/heute` … oder einfach fragen |

In jedem Bot zeigt `/start` die Übersicht mit Beispielen (im Erfassen-Bot startet das Erfassen mit `/neu`).

---

## 2. Bot 1 – Erfassen

**Neues Stück:** `/neu` → Fotos schicken (Teil, Etikett, Beleg-Screenshot, gern mehrere). Claude liest Beschreibung, Marke, Kategorie, Größe, Zustand, Preis und schreibt einen Verkaufstext. Du prüfst und korrigierst, danach fragt der Bot:

1. **Einkaufstyp**
2. **Einkaufspreis** (EK gesamt: Ware + Versand + Zoll + Gebühren; entfällt bei Commission und bei Tausch mit eindeutigem Wert)
3. **Rechnungs-/Bestellnummer** (kann übersprungen werden)
4. **In Shopify hochladen?** (legt einen Entwurf an)

Die Artikelnummer (`VS-0001`, `VS-0002` …) vergibt der Bot.

**Einkaufstypen**

| Typ | Bedeutung |
|---|---|
| Online | Buyee, Vinted, Fleek – alles was online eingekauft wurde |
| Cash | Wholesale / bar eingekauft |
| Commission30 | Kommissionsware, wir behalten 30 % vom Verkaufspreis. **Kein Einkaufspreis.** |
| Commission50 | Kommissionsware, wir behalten 50 % vom Verkaufspreis. **Kein Einkaufspreis.** |
| Tausch | Tauschstück. Es wird nach der **Tausch-Nr** gefragt (z. B. `TS-0003`), der Wert kommt aus dem Tausch. |

**Stück aus der alten Tabelle:** `/neu`, dann die kopierte Zeile einfügen (Tabs oder Zeilenumbrüche, gern mit Fotos):
`Beschreibung · Marke · Kauftyp · Rechnung · Bemerkung · alte Nr · EK · EK2 · EK3 · … · Soll-VK · Soll-Gewinn · … · Status`
- Nur Zeilen mit Status `INSTOCK` werden übernommen.
- Alte Nummer nur im Format `AXXXX` (z. B. `A1260`). Sie steht in „Alte Artikelnummer“ und in der Bemerkung („Alte Inventarnummer: A1260“).
- EK = Summe der Kostenspalten. Das Kaufdatum bleibt bei Altbestand leer (zählt nicht im Wareneinkauf der EÜR).
- Mit Fotos kann Claude den Namen verbessern und einen Verkaufstext in die Bemerkung schreiben.

**Weitere Befehle**

| Befehl | Funktion |
|---|---|
| `/neu` | Neues Stück erfassen |
| `/ausgabe [Betrag Beschreibung Kategorie]` | Sonstige Ausgabe buchen (Foto vom Beleg oder Text). Kategorien: Verpackung, Porto/Versand, Miete, Software/Abos, Werbung, Büromaterial, Reinigung, Sonstiges |
| `/online VS-0042` | Vorhandenes Stück nachträglich als Entwurf nach Shopify |
| `/abbrechen` | Laufenden Vorgang abbrechen |
| `/start` | Übersicht |

Fehlt Shopify noch in der `.env`, wird beim Hochladen nur „Online: Ja“ vermerkt – es gibt keinen Fehler.

---

## 3. Bot 2 – Verkauf

### Verkauf buchen
```
VS-0042 35,00 TX48213
```
`ARTIKELNUMMER PREIS TRANSAKTIONSNUMMER`. Ohne Transaktionsnummer ein `-` schreiben.

1. Der Bot zeigt eine Zusammenfassung (Marge bzw. Provision, Hinweise, doppelte Transaktionsnummer).
2. **Kanal wählen:** 💶 Cash (keine Gebühr) · 💳 SumUp · 🛍 Shopify. Oder gleich dazuschreiben: `VS-0042 35,00 TX48213 SumUp`.
3. Optional **🎟 Gutschein anrechnen**.
4. **✅ Speichern.** Shopify-Produkte werden archiviert.

**Mehrere Artikel in einer Zahlung** – eine Zeile pro Artikel, die Transaktionsnummer darf ab der zweiten Zeile fehlen:
```
VS-0042 35,00 TX48213
VS-0043 20,00
```

**Gebühren** stehen einmal im Tab „Einstellungen“ (B4:B7) und gelten für alle Verkäufe: Shopify %/Fixbetrag, SumUp %/Fixbetrag. Bei Cash fallen keine Gebühren an. Gebühren werden nur auf den **echt bezahlten Teil** gerechnet (ohne Gutschein/Tausch-Anrechnung). Ändert man die Sätze, rechnen alle bisherigen Verkäufe neu.

### Gutscheine
| Befehl | Funktion |
|---|---|
| `/gutschein 50` | Gutschein über 50 € ausstellen → Zahlungsart wählen → Code `GS-0001` (Code auf den Gutschein schreiben) |
| `/gutschein 50 für Anna` | wie oben, mit Notiz |
| `/gutscheine` | Offene Gutscheine mit Restwert |

Einlösen: beim Verkauf auf „🎟 Gutschein anrechnen“ tippen und `GS-0003 25` schreiben (ohne Betrag: so viel wie möglich). Teilbeträge gehen, mehrere Gutscheine nacheinander auch. Den Rest zahlt der Kunde per Cash/SumUp/Shopify. Ist alles per Gutschein bezahlt, steht als Kanal „Gutschein“.

### Tausch
`/tausch`

1. Stücke, die der Kunde bekommt, mit Tauschwert, eine Zeile je Stück: `VS-0042 80`
2. Wert dessen, was der Kunde gibt, je Stück: `30 20` (oder `-` für nichts)
3. Der Bot rechnet die Differenz: **Zuzahlung** des Kunden (Kanal wählen) oder **Auszahlung** von uns an den Kunden.
4. Bestätigen. Die weggegebenen Stücke gelten als Verkauf (Kanal „Tausch“ bzw. der Zuzahlungs-Kanal), es entsteht eine Tausch-Nr `TS-0001`.
5. **Danach** die erhaltenen Tauschstücke im Erfassen-Bot anlegen: `/neu` → Einkaufstyp **Tausch** → Tausch-Nr. Der Wert wird als Einkaufspreis übernommen.

So gleichen sich Einnahme und Wareneinkauf in der EÜR aus. Tausch zusammen mit Gutschein in einem Vorgang geht nicht.

### Retoure
```
/retoure VS-0042
/retoure VS-0042 35 passt nicht      (Erstattungsbetrag und Grund)
```
Erstattung als **💶 Geld** oder **🎟 Gutschein** wählen. Der Artikel ist wieder „Auf Lager“, der Verkauf bleibt im Tab „Stornos“ festgehalten. In Shopify archivierte Produkte müssen dort wieder aktiviert werden. Ein beim Verkauf eingelöster Gutschein wird nicht wiederbelebt (stattdessen „Gutschein“ als Erstattung wählen).

### Ausbuchen ohne Verkauf
```
/ausbuchen VS-0042 Influencer Anna
```
Wählen: **🎁 Verschenkt (Werbung)** · **🗑 Defekt / verloren** · **🏠 Privat entnommen**. Das Stück ist nicht mehr im Bestand und wird in Shopify archiviert. Bei Geschenken den Empfänger in den Grund schreiben.

---

## 4. Bot 3 – Info (nur lesen)

Alle in `ALLOWED_USER_IDS` sehen alles (inkl. Einkaufspreise, Marge, Gewinn), ohne Zugriff aufs Sheet zu brauchen.

| Befehl | Funktion |
|---|---|
| `/suche Levi's 501` | Suche nach Marke, Beschreibung, Kategorie, Größe |
| `/artikel VS-0042` | Alle Details (auch `/artikel A1260`) |
| `/bestand` | Stückzahl, Warenwert, Kategorien, Marken |
| `/neuzugang` | Zuletzt erfasste Stücke |
| `/shop` | Was ist in Shopify, was fehlt |
| `/ladenhueter [Tage]` | Lange auf Lager (Standard 90) |
| `/heute` `/gestern` `/woche` `/monat` `/jahr` | Umsatz, Gebühren, Gewinn je Zeitraum |
| `/verkauft VS-0042` | Wann, wofür, welcher Kanal |
| `/gutscheine` · `/gutschein GS-0003` | Offene Gutscheine · Restwert und Einlösungen |
| `/tausch [TS-0003]` | Offene Tauschstücke |
| `/todo` | Was noch zu tun ist (Fotos, Größen, Preise, Shopify, Tauschstücke …) |
| `/tagesabschluss` | Kassen-Abgleich: Cash, SumUp, Gutscheine, Retouren |

**Freie Fragen:** einfach schreiben („Haben wir Lederjacken in M?“, „Was haben wir im November verkauft?“). Claude antwortet aus der Tabelle. Eine reine Artikelnummer (`VS-0042`) zeigt direkt die Details. Braucht `ANTHROPIC_API_KEY`. Bei sehr großen Beständen sieht Claude nur Bestand und die Verkäufe der letzten 120 Tage als Einzelzeilen; die Monatssummen sind vollständig.

---

## 5. Das Google Sheet

### Tabs
| Tab | Inhalt | Wer schreibt? |
|---|---|---|
| **Artikel** | Master: ein Stück pro Zeile | Bots (+ Hand bei Korrekturen) |
| **Gutscheine** | Code, Datum, Betrag, Zahlungsart, Notiz, Eingelöst, Restwert, Status | Verkaufs-Bot |
| **Einlösungen** | Jede Gutschein-Einlösung | Verkaufs-Bot |
| **Tausch** | Tausch-Nr, abgegebene Stücke, Werte, Zu-/Auszahlung, offene Tauschwerte | Verkaufs-Bot / Erfassen-Bot |
| **Stornos** | Retouren mit ursprünglichem Verkauf und Erstattung | Verkaufs-Bot |
| **Sonstige Ausgaben** | Datum, Beschreibung, Kategorie, Betrag, Belegnummer | Erfassen-Bot (`/ausgabe`) |
| **Einstellungen** | USt-Satz, Gebührensätze, Gutschein-Regel | **du** |
| **Einnahmen** | Alle Verkäufe (Formel) | automatisch |
| **Wareneinkauf** | Alle Einkäufe mit Kaufdatum (Formel) | automatisch |
| **EÜR** | Monatsübersicht, 10 Jahre untereinander (Startjahr in B1) | automatisch |
| **Bestand** | Kennzahlen zum Lager | automatisch |
| **Shopify-Export** | CSV-Fallback für den manuellen Shopify-Import | automatisch |

Tabs aus Formeln (Einnahmen, Wareneinkauf, EÜR, Bestand, Shopify-Export) nicht von Hand ändern – sie werden von `update_sheet.py` neu aufgebaut.

### Einstellungen (Tab „Einstellungen“)
| Zelle | Bedeutung |
|---|---|
| B1 | USt-Satz (Standard 19 %) |
| B2 | „Ja“: Marge enthält die Steuer (Steuer = Marge × Satz / (1+Satz)); „Nein“: Steuer = Marge × Satz |
| B4 / B5 | Shopify-Gebühr in % vom Verkaufspreis / Fixbetrag je Verkauf |
| B6 / B7 | SumUp-Gebühr in % / Fixbetrag je Verkauf |
| B8 | Gutscheinverkäufe zählen als Einnahme bei **Einlösung** (Standard) oder **Ausgabe** |

> Die Standardwerte der Gebühren sind nur Platzhalter – bitte mit euren Tarifen abgleichen.

### Wichtige Spalten im Tab „Artikel“
Artikelnummer · Alte Artikelnummer · Status · Kaufdatum · Beschreibung · Brand · Kategorie · Größe · Zustand · **Einkaufstyp** · Rechnungs-/Bestellnr · **Einkaufspreis** (EK gesamt) · Soll-Verkaufspreis · Soll-Gewinn · Bemerkung (Verkaufstext) · Verkaufsdatum · Verkaufspreis · Verkaufskanal · Verkauf-Transaktionsnr · Gebühren Shopify/SumUp (Formeln) · Verkaufsversand · Marge · USt Differenzbesteuerung · Ist-Gewinn · Belegnummer · Online · Shopify-Spalten · Gutschein-Code/-Betrag · Tausch-Nr/-Anrechnung · Ausgebucht am · Ausbuch-Grund.

- **Status:** Auf Lager · Reserviert · Verkauft · Verschenkt (Werbung) · Defekt/Verlust · Privatentnahme
- **Verkaufskanal:** Cash · SumUp · Shopify · Gutschein · Tausch
- **Spalten nie umbenennen, löschen oder verschieben.** Die Bots finden Spalten über die Überschrift, die Formeltabs über feste Buchstaben. Neue Spalten werden nur hinten angehängt (macht `update_sheet.py`).

### So rechnet das Sheet
- **Marge** = Verkaufspreis − Einkaufspreis. Bei **Commission30/50** = Provision (30 % bzw. 50 % vom Verkaufspreis); der Rest wird an den Einlieferer ausgezahlt (EÜR-Spalte „Auszahlung Kommission“).
- **USt (Differenzbesteuerung §25a)** = Satz auf die Marge je Stück, nie negativ.
- **Ist-Gewinn** = Marge − USt − Gebühren − Verkaufsversand.
- **Gebühren** = Gebührensatz × echt bezahlter Teil (Verkaufspreis − Gutschein − Tausch-Anrechnung), je nach Kanal.
- **EÜR-Spalten:** Einnahmen · Wareneinkauf · Auszahlung Kommission · Erstattungen (Retoure) · Gebühren Shopify · Gebühren SumUp · Versand Verkauf · USt · Sonstige Ausgaben · Ausgaben gesamt · Gewinn.
- **Retoure:** Der Verkauf bleibt im Ursprungsmonat Einnahme, die Erstattung zählt im Monat der Rückgabe, die USt wird im Rückgabemonat wieder abgezogen.
- **Privatentnahme** zählt als Einnahme in Höhe des Einkaufspreises. Verschenkte/defekte Stücke erzeugen keine Einnahme (der Einkauf steht schon im Wareneinkauf).

> **Steuerberater fragen:** Gutscheine (Einnahme bei Ausgabe oder Einlösung, Einzweck/Mehrzweck), Kommissionsware, Tausch (Bewertung), Privatentnahme und Geschenke (über 50 € je Empfänger/Jahr meist nicht abziehbar). Die Logik ist vorbereitet, die steuerliche Bewertung ist nicht geprüft.

---

## 6. Betrieb auf dem Mac mini

### Ordner und Dateien
```
~/djavas-bots/
  .env                  Zugangsdaten (nur auf dem Mac mini, nie in Git/Chat!)
  service_account.json  Google-Zugang (nur auf dem Mac mini)
  bot_neu.py  bot_verkauf.py  bot_info.py  sync.py
  info_logic.py  sheets.py  schema.py  layout.py  shopify_api.py
  run_all.py            startet alle Bots + Sync und startet sie bei Absturz neu
  setup_sheet.py        Sheet NEU einrichten (nur für ein leeres Sheet)
  update_sheet.py       Sheet aktualisieren, ohne Daten anzufassen
  install_service.sh    Dauerbetrieb einrichten (launchd)
  logs/bots.log         Protokoll
```

### Die `.env`
| Variable | Bedeutung |
|---|---|
| `TELEGRAM_TOKEN_NEU` / `TELEGRAM_TOKEN_VERKAUF` / `TELEGRAM_TOKEN_INFO` | Tokens der drei Bots (@BotFather). Ohne `..._INFO` läuft der Info-Bot nicht. |
| `ALLOWED_USER_IDS` | Telegram-IDs des Teams, kommagetrennt (optional je Bot `ALLOWED_USER_IDS_VERKAUF`, `ALLOWED_USER_IDS_INFO`) |
| `ANTHROPIC_API_KEY` | Claude (Bildauswertung, freie Fragen) |
| `GOOGLE_SHEET_ID` | ID aus dem Sheet-Link `…/d/<ID>/edit` |
| `GOOGLE_CREDENTIALS_FILE` | `service_account.json` |
| `WORKSHEET_NAME` | `Artikel` |
| `ARTICLE_PREFIX` | `VS-` |
| `TIMEZONE` | `Europe/Berlin` |
| `SHOPIFY_SHOP`, `SHOPIFY_CLIENT_ID`, `SHOPIFY_CLIENT_SECRET` | Shopify – leer lassen = Shopify-Funktionen aus. Sobald `SHOPIFY_SHOP` gesetzt ist, läuft der Sync mit. |
| `SYNC_INTERVAL_SECONDS` | Takt des Shopify-Sync (Standard 300) |
| `CLAUDE_MODEL` | optional anderes Modell |

Tokens und Keys **nie** in Chats, E-Mails oder Git. Wurde einer versehentlich weitergegeben: bei @BotFather mit `/revoke` neu erzeugen.

### Dauerbetrieb (einmalig einrichten)
1. Projektordner in `~/djavas-bots` (nicht im Downloads-Ordner, den macOS für Hintergrunddienste sperren kann).
2. Python-Umgebung:
   ```
   cd ~/djavas-bots
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. Sheet einrichten: `python3 setup_sheet.py` (leeres Sheet) **oder** `python3 update_sheet.py` (vorhandenes).
4. Dienst installieren: `bash install_service.sh`
5. Ruhezustand aus, Neustart nach Stromausfall:
   `sudo pmset -a sleep 0 disksleep 0 autorestart 1 womp 1`
6. Systemeinstellungen → Benutzer:innen & Gruppen → „Automatisch anmelden“ (nur mit ausgeschaltetem FileVault).
7. Test: `/start` an die Bots, dann Mac neu starten – nach etwa einer Minute müssen sie wieder antworten.

### Alltag
| Aufgabe | Befehl |
|---|---|
| Log ansehen | `tail -f ~/djavas-bots/logs/bots.log` (Strg+C beendet nur die Anzeige) |
| Neu starten (z. B. nach Dateiänderung oder neuer `.env`) | `launchctl kickstart -k gui/$(id -u)/de.vintage.bots` |
| Dienst entfernen | `bash install_service.sh remove` |

**Wichtig:** Solange der Dienst läuft, die Bots **nicht** zusätzlich im Terminal/VS Code starten (sonst Telegram-Konflikte).

### Neue Programmversion einspielen
1. Dateien aus dem Zip in `~/djavas-bots` überschreiben (`.env` und `service_account.json` bleiben).
2. `source .venv/bin/activate` und `pip install -r requirements.txt`
3. `python3 update_sheet.py` – hängt fehlende Spalten hinten an, schreibt die Formeln neu, legt fehlende Tabs an, baut die Formeltabs neu auf. **Daten, „Sonstige Ausgaben“, die Werte in „Einstellungen“ und die Zusatz-Tabs bleiben unberührt.** Vorher am besten „Datei → Kopie erstellen“.
   - Bei „Google-Limit erreicht, warte …“ einfach warten (Google erlaubt ca. 60 Schreibzugriffe pro Minute); das Skript macht selbst weiter.
   - Von Hand eingetragene Gebühren in der Artikelzeile werden nicht überschrieben (Zelle leeren und das Skript nochmal starten, um die Formel zu übernehmen).
4. Dienst neu starten (siehe oben).

---

## 7. Shopify nachrüsten (später)
1. In `.env` die `SHOPIFY_*`-Werte eintragen (Namen: siehe `.env.example`).
2. Dienst neu starten.
3. Danach: Erfassen-Bot lädt Entwürfe hoch (mit Verkaufstext aus der Bemerkung), der Sync bucht bezahlte Shopify-Bestellungen als verkauft, archiviert verkaufte Stücke, gleicht Preise ab und trägt den Shopify-Status ein.
4. Vorhandene Stücke: `/online VS-0042`; bereits bestehende Shopify-Produkte werden über die SKU (Artikelnummer oder alte Nummer) verknüpft.

---

## 8. Fehlersuche

| Problem | Lösung |
|---|---|
| Bot antwortet nicht | `tail -f logs/bots.log` ansehen; Dienst neu starten; läuft ein zweiter Bot im Terminal? (Strg+C) |
| „Im Sheet fehlen Spalten/Tabs“ | `python3 update_sheet.py` ausführen |
| `ModuleNotFoundError` | `source .venv/bin/activate` und `pip install -r requirements.txt` |
| `FileNotFoundError: service_account.json` | Datei in den Projektordner legen |
| Formeln zeigen `#ERROR!` | Sheet-Sprache prüfen; `update_sheet.py` schreibt Formeln passend zur Sprache neu |
| Fehler 429 „Quota exceeded“ | Eine Minute warten, nochmal starten (das Skript wiederholt automatisch) |
| Sheet-Zugriff verweigert | Ist das Sheet mit der E-Mail aus `service_account.json` als **Bearbeiter** geteilt? |
| Verkauf fälschlich gebucht | Korrektur direkt im Sheet (Zeile: Status, Verkaufsdaten leeren) oder `/retoure` |
| Etwas anderes | Fehlertext **ohne Tokens** an Claude schicken |

---

## 9. Grenzen und offene Punkte
- Tausch zusammen mit Gutschein in einem Vorgang: nicht möglich.
- Shopify-Geschenkkarten und Shopify-Retouren sind nicht angebunden; Retouren wieder in Shopify aktivieren.
- Bei Mehrfach-Verkäufen fällt die Fixgebühr pro Artikelzeile an.
- Reservierungen haben den Status „Reserviert“, aber keinen Bot-Befehl.
- Geplant/offen: Foto- und Textsuche nach verlorenem Etikett, Etiketten nachdrucken.
- Alles wurde bisher mit nachgebauten Tabellen/Bots getestet. Vor dem Echtbetrieb ein paar Testfälle durchspielen (neues Stück, Verkauf, Gutschein, Tausch, Retoure, Ausbuchen).
