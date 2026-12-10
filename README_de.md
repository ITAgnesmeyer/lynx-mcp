# lynx-mcp

MCP-Server (Model Context Protocol, **stdio**), der die lokale `lynx-control/1`-API
einer laufenden [LYNX-SHARE](https://github.com/Ka1-S/LYNX-SHARE)-Instanz für
Sprachmodelle/Agenten als Tools bereitstellt — sicher, kontextsparsam und
undo-freundlich.

Der Server bindet **kein eigenes Netzwerk-Listener**: Er spawned keinen Port und
verbindet sich nur als TCP-Client nach `127.0.0.1` zu dem von LYNX geöffneten
Loopback-Port. Das Zugangs-Token bleibt im Serverprozess und taucht in keiner
Tool-Ausgabe, keinem Log und keinem Schema auf. Die Discovery-Datei wird nur als
private, symlink-freie reguläre Datei akzeptiert (Owner-only-DACL wie im
Referenzclient). Details in [PLAN.md](PLAN.md).

## Voraussetzungen

- Python ≥ 3.10 bzw. [`uv`](https://docs.astral.sh/uv/)
- Laufende LYNX-Instanz mit aktivierter Remote Control
  (*Settings → General → Remote control*, Default: **aus**; alternativ
  `LYNX_CONTROL_ENABLED=1` für einen Run)
- Discovery-Datei `%APPDATA%\LYNX\control\connection.json`
  (überschreibbar via `--discovery` / Env `LYNX_CONTROL_DISCOVERY`)

## Start über uv/uvx (beabsichtigt)

Der Paketname (`lynx-mcp`) entspricht dem Console-Script, damit die üblichen
uv-Startwege funktionieren:

```console
uv run --directory D:\github\LYNX-MCP lynx-mcp   # aus dem Checkout: aktueller Quellcode
uv run lynx-mcp --help                           # innerhalb des Repos
uv tool install D:\github\LYNX-MCP && lynx-mcp   # dauerhaft installiert
uvx --from D:\github\LYNX-MCP lynx-mcp           # Wheel-Cache: nur so frisch wie die
                                                 # Version -- Hinweis siehe unten
```

Nach einem Publish auf PyPI genügt `uvx lynx-mcp`. **Hinweis zu `uvx --from <Ordner>`:**
uv cached das gebaute Wheel über Name + Version. Aus einem Checkout, dessen
`pyproject.toml`-Version nicht hochgezogen wurde, kann dabei ein alter Stand
ausgeliefert werden -- also bei jedem Release die Version mitheben oder den
Checkout per `uv run --directory` starten (so tut es das Konfigurationsbeispiel unten).

### MCP-Client-Konfiguration (Beispiel)

```json
{
  "mcpServers": {
    "lynx": {
      "command": "uv",
      "args": ["run", "--directory", "<PFAD ZU DIESEM REPO>", "lynx-mcp"],
      "env": {
        "LYNX_CONTROL_DISCOVERY": "%APPDATA%\\LYNX\\control\\connection.json",
        "LYNX_MCP_OUT_DIR": "%LOCALAPPDATA%\\lynx-mcp\\out"
      }
    }
  }
}
```

(`--from` entfällt, sobald das Paket über PyPI installierbar ist; alle
Env-Variablen sind optional — Defaults siehe Abschnitt Test-Host.
`LYNX_MCP_ALLOW_HOST: "1"` steht bewusst **nicht** in den Defaults — es erlaubt
dem Server, LYNX über `lynx_host` zu starten/beenden.)

### Skill für Agenten (optional)

Unter [`skills/lynx-remote-control/SKILL.md`](skills/lynx-remote-control/SKILL.md)
liegt das Workflow-Skill (OpenCode/Claude-Code-Format) für Clients, die Skills
unterstützen — durchgehend englisch, damit jede KI danach handeln kann: die
Choreographie aller 37 Tools in Tabellen, ein Fehler-Vokabular, zehn
durchgespielte Rezepte und ein Abschnitt zur Fehlersuche. MCP-Clients ohne
Skill-Support brauchen es nicht — die Regeln stecken auch in den
Tool-Beschreibungen.

## Entwicklung / klassische Installation

```console
pip install -e .
python -m lynx_mcp --help
python -m lynx_mcp probe     # Verbindungstest gegen eine laufende Instanz
python -m lynx_mcp serve     # MCP-Server über stdio (Default)
```

## Test-Host (LYNX starten/beenden)

Zum Entwickeln und für Smoke-Tests kannst du LYNX mit aktivierter Remote Control
über die Environment-Variable `LYNX_CONTROL_ENABLED=1` starten:

```console
uv run python -m lynx_mcp.testhost start        # detachter Run, Remote Control an,
                                                # wartet auf die Discovery-Datei
uv run python -m lynx_mcp.testhost start --demo # + Entwickler-Automatisierungsmodus
uv run python -m lynx_mcp.testhost status        # Instanz-, exe- und Discovery-Lage
uv run python -m lynx_mcp.testhost stop          # nur die von testhost gestartete Instanz
```

- **Keine festen Pfade:** `LYNX.exe` wird über Env `LYNX_EXE` (oder `--exe`)
  gesetzt; ohne Angabe sucht testhost nur die üblichen Installationsorte
  (`%LOCALAPPDATA%\Programs\LYNX`, `%ProgramFiles%\LYNX`). Bei **portabler**
  Installation (kein Standardort) genügt `setx LYNX_EXE "D:\pfad\zu\LYNX.exe"`.
  Eine Projektdatei lässt sich optional mit `--project` übergeben (`--projekt` weiterhin).
- `--demo` startet `LYNX.exe --demo` (Entwickler-Automatisierungsmodus, LYNX-Doku
  `DEMO_MODE.md`): Die API bekommt 29 Extra-Ops — `file.save`, `ui.open`,
  `file.export`, `mixer.route`, die ganze `ui.*`-Maschine; abgebildet sind
  `lynx_save`, `lynx_project_open`, `lynx_mixer_route`, `lynx_ui_action` (die
  458 KeyMap-Aktionen, Katalog in `skills/lynx-remote-control/ACTIONS.md`)
  und der Live-Export. Ohne `--demo` antworten diese Tools mit `demo_mode`.
  `status` zeigt, ob die Instanz mit `--demo` läuft.
- Snapshots (`lynx_snapshot`) und Export-Arbeitsdateien landen im Quellen-Checkout
  unter `out/`, sonst unter `%LOCALAPPDATA%\lynx-mcp\out` — mit Env
  `LYNX_MCP_OUT_DIR` frei wählbar; als Werkzeug des Agenten wichtiger: beide
  Tools nehmen ein explizites `out_dir` (absolut), damit Pfad-Richtlinien am
  Parameter greifen und nicht an einer versteckten Voreinstellung.
- `stop` beendet ausschließlich Instanzen, die testhost selbst gestartet hat
  (PID-State-Datei + Bildnamen-Prüfung gegen PID-Wiederverwendung).
- Verwaiste Discovery-Dateien (LYNX ohne Bereinigung beendet) erkennen
  `start`/`status`/`probe` an der toten Listener-PID.
- **Host-Kontrolle als Tool:** Mit `LYNX_MCP_ALLOW_HOST=1` im Server-Env führt
  `lynx_host(action="start"|"stop"|"status")` die drei Kommandos dieses CLI im
  eigenen Prozess aus — start startet nie ein zweites LYNX (lebende
  Fremd-Instanzen antworten `foreign_running`), stop beendet nur die von
  testhost selbst gestartete Instanz. Ohne das Env antwortet das Tool
  `host_disabled`, und das CLI bleibt der einzige Weg.

## CLI

```
lynx-mcp [--discovery PFAD] {serve, probe}

  serve   MCP-Server über stdio starten (Default)
  probe   Discovery + Verbindung einmalig testen (kein MCP-Server)
```

Der Test-Host hat eine eigene CLI: `python -m lynx_mcp.testhost {start,stop,status}`.

## Tools (vollständige Remote-Control-Fläche)

Alle 29 Ops des Builds `0.1.31.1` sind in 29 MCP-Tools abgebildet (live
verifiziert, zuletzt auf Build `0.1.34`); zwei weitere arbeiten lokal an
Dateien statt am Protokoll: `lynx_export` (Headless-Export über LYNX.exe, aus
der API sauber ableitbar) und `lynx_project_create` (neue native `.lynx`-
Projekte, s. unten). Vier weitere nutzen LYNX' `--demo`-Automatisierungsmodus
(29 Extra-Ops, 58 gesamt), und eins führt den Test-Host selbst aus (Opt-in über
Env `LYNX_MCP_ALLOW_HOST=1`):

| Bereich | Tools |
| --- | --- |
| Observieren | `lynx_describe` · `lynx_status` · `lynx_session` · `lynx_changes` · `lynx_device_state` |
| Lesen | `lynx_read` (scope `summary`/`pattern_notes`/`playlist`/`session`) · `lynx_snapshot` (JSON auf Disk, `out_dir`-Parameter) · `lynx_catalog` (instruments/effects) · `lynx_plugin_inspect` · `lynx_position` (Edit-Cursor in Ticks + Taktposition) |
| Dokument | `lynx_patch` (JSON Patch, 1–128 Ops = 1 Undo) |
| Typisierte Writes | `lynx_tempo_set` · `lynx_pattern_create` / `_clone` / `_set` · `lynx_notes_replace` · `lynx_channel_create` / `_set` · `lynx_mixer_set` · `lynx_instrument_replace` · `lynx_effect_load` / `_remove` · `lynx_plugin_parameters` · `lynx_playlist_edit` · `lynx_playlist_split` · `lynx_track_names` · `lynx_playlist_group` · `lynx_markers` (list/add/move/remove, Ticks oder Sekunden) |
| Transport/Historie | `lynx_transport` (play/stop) · `lynx_history` (undo/redo) |
| Export | `lynx_export` (Audio-Render: wav/flac/ogg/mp3/aif/m4a; `start_ticks`/`end_ticks` als Bereich, `out_dir`/`filename` als Ziel) |
| Projektdateien | `lynx_project_create` (neue native `.lynx`: leer oder ein Audio-Track pro `wav`/`aif`/`flac`; ohne Verbindung) |
| Demo-Modus (`--demo`) | `lynx_save` (speichern/Storage ohne Strg+S) · `lynx_project_open` (Projekt öffnen, gesichert) · `lynx_mixer_route` (Route/Sidechain zwischen Mixer-Strips) · `lynx_ui_action` (eine der 458 KeyMap-Aktionen ausführen, Katalog in ACTIONS.md) |
| Host-Steuerung (`LYNX_MCP_ALLOW_HOST=1`) | `lynx_host` (start/stop/status der Testhost-Instanz: `project` zum Start geöffnet, `demo`-Schalter, nie ein zweites LYNX, stop nur die eigene Instanz) |

Das Fence-Tripel (`expectedProjectId`/`expectedEpoch`/`expectedRevision`) setzt der
Server **selbst** aus dem zuletzt beobachteten Read — Write-Tools brauchen es nie
als Argument, und kein Write geht ohne vorherigen Read raus (Guard-Fehler
`stale_fence`).

### Audio-Export (`lynx_export`)

Die Remote-Control-API selbst hat keinen Export-Ops — aber LYNX.exe bringt
einen fensterlosen Export-Modus mit (`LYNX.exe --export <in> <out>`).
`lynx_export` verkettet beides sicher (mit `--demo`-Instanz und ohne
Bereich/`sample_rate` rendert es stattdessen **live** in der laufenden App
durch `file.export` — gleiche Formate, kein zweiter Prozess; LYNX' 5-Sekunden-
Antwort-Watchdog wird über das Ziehen der Ausgabedatei überbrückt):

1. **Vollread** der laufenden Session (`project.read`, verlangt gestopptes
   Playback) → natives Projekt-JSON (`.lynx`) im Arbeitsordner,
2. **neuer LYNX-Prozess** rendert daraus WAV (24 bit), FLAC, OGG, MP3
   (320 kbit/s), AIFF oder M4A/AAC — die laufende Instanz wird dabei nicht
   angefasst (der Export-Zweig verlässt LYNX' `initialise`, bevor der
   Remote-Control-Listener startet),
3. **Report-Parsing**: `result`/`peak`/`song_seconds` aus der von LYNX
   geschriebenen `.txt` landen strukturiert in der Antwort.

Voraussetzung ist der Pfad zu `LYNX.exe` (Env `LYNX_EXE`, sonst
Installationssuche — wie beim Test-Host). Ein stiller Render gilt als Fehler
(`silent: true` mit Grund) — die Datei existiert dann trotzdem. Ein Timeout
bricht den Exportprozess ab und meldet `uncertain` (Datei teilgeschrieben),
also nicht blind wiederholen.

**Zielort als Parameter:** `lynx_export` und `lynx_snapshot` nehmen ein
explizites `out_dir` (absolut, `~` erlaubt) und `lynx_export` zusätzlich
einen `filename` (reiner Name ohne Pfad/Endung) — ohne Angabe gilt der
Standardordner (Env `LYNX_MCP_OUT_DIR` > `out/` im Repo >
`%LOCALAPPDATA%\lynx-mcp\out`). Festgeschriebene Pfade sind bewusst keine
Einbahnstraße: Agenten-Richtlinien, die Schreibpfade erlauben oder
verbieten, greifen am Parameter — nicht an einer versteckten Voreinstellung.
Arbeitsdateien (Snapshot-`.lynx`, Render-Report) bleiben dabei immer im
Arbeitsordner, im Zielordner steht nur der fertigen Ton.

**Bereichs-Export:** LYNX' Selection (Loop-Region) ist im headless Export
nicht erreichbar — `lynx_export` schneidet den Wunschbereich deshalb im
Snapshot zu: `start_ticks`/`end_ticks` (PPQ 960, 1 Takt 4/4 = 3840) kürzen
Playlist-Clips, Arrangements und Automations-Punkte des geschriebenen
`.lynx`, die laufende Instanz und ihre Selection bleiben unberührt
(`end_ticks` offen = bis Song-Ende; leerer Bereich → `empty_range` ohne
Exportprozess).

**Herkommen von Audio geht umgekehrt nicht über die API**: Neue Sample-/
Asset-Pfade sind in `project.edit` allowlist-seitig gesperrt („cannot
introduce new sample/zone paths") — Imports bleiben der UI vorbehalten;
danach platziert der Agent Audio-Clips frei über `lynx_playlist_edit`.

**Spur-Namen:** eine Playlist-Zeile hat ein eigenes patchbares Namensfeld
(`playlistTracks [index, name, muted]`); ist das leer, zeigt sie den Namen des
Mixer-Tracks, an den sie gekoppelt ist. `lynx_track_names` setzt **beides** und
nimmt die Recherche dahinter ab: ohne Argumente bekommt jede Zeile den
Dateinamen (ohne Endung) ihres ersten Audio-Clips oder den Namen des Patterns
ihres ersten Pattern-Clips; `names=[...]` setzt Namen direkt pro Zeile,
`dry_run=true` zeigt nur den Plan. Read-before-write, Zeile→Mixer-Zuordnung und
der atomare `project.edit` (ein Undo-Schritt) passieren im Tool selbst.

**Gruppieren:** `lynx_playlist_group(tracks=[1,2,3], name="Drums")` baut das
Gruppen-Bus-Layout von LYNX selbst in einem Aufruf — eine neue Kopfzeile,
verknüpft mit dem ersten freien Mixer-Insert (nach der Ordner benannt, das ist
der Bus), darunter die gewählten Zeilen; Clips und Namen wandern mit, die
Kinder werden post-fader über den Bus geroutet (`toMaster=false`, erster Send
`[bus, 1.0]`). `ungroup=<Kopfzeile>` macht es rückgängig: die Kopfzeile
verschwindet, die Kinder gehen wieder direkt auf den Master. Beides ist je ein
`project.edit` = ein Undo, und alle Schutzbehauptungen (unbekannte Zeile,
schon in einem Ordner, halbiierter Ordner, fremdes Routing, kein freies
Insert, laufender Transport) antworten **vor** dem Write.

### Neue Projekte (`lynx_project_create`)

Ebenso fehlt `project.new` im Protokoll — aber LYNX öffnet handgeschriebene
native Projektdateien (`lynx-json/1`, das Format, das `lynx_snapshot`/
`lynx_export` zeigen) und repariert handgeschriebene Audio-Clips beim Laden.
Genau das schreibt `lynx_project_create`: ein leeres Projekt oder **ein
Audio-Track pro Datei** aus `audio_files` — ein `audioClip`-Channel plus ein
Playlist-Clip bei Tick 0, dessen Länge aus dem Dateiheader bei Projekt-Tempo
kommt (PPQ 960; Header-Parser für WAV/AIFF/FLAC, kein Decoder). Die Samples
bleiben liegen, wo sie sind, und werden **im Stream referenziert, nie
kopiert**. `filename` ist ein nackter Name (max. 96 Zeichen), `out_dir`
(absolut, `~` erlaubt) defaultet in den Arbeitsordner; eine bestehende Datei
antwortet `exists`, außer `overwrite=true`. Öffnen heißt LYNX (neu) mit der
Datei starten — der Server startet LYNX nur mit Env `LYNX_MCP_ALLOW_HOST=1`
selbst (`lynx_host`), sonst kennt die Testhost-CLI dafür `start --project`.

## Status

Frühes Projekt nach den Meilensteinen in [PLAN.md](PLAN.md) (M0–M7): alle
Meilensteine sind fertig — M0–M5 und M7 sind live gegen eine laufende Instanz
verifiziert (der Write-Ritt ist über `tests/live_ride.py` wiederholbar), M6
(Härtung/Doku) bis auf die optionale Upstream-PR abgeschlossen. Offene Punkte
siehe PLAN.md §5.

## Lizenz

MIT ([LICENSE](LICENSE)). Die Lizenzen der eingebundenen Drittkomponenten —
inklusive Hinweis auf LYNX SHARE (AGPL-3.0, nicht enthalten, nur API-Fernnutzung) —
stehen in [THIRD_PARTY.md](THIRD_PARTY.md).
