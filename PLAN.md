> Übernommen gemäß §0 aus dem Ursprungsdocument (`plan.md`, originally under
> `D:\audacity\LYNX\MCP`); Pflege ab jetzt hier. Tippfehler/Enkodierungsartefakte
> berichtigt, inhaltlich unverändert.

# Plan: LYNX Remote Control → MCP-Server (`lynx-mcp`)

Ziel: Ein MCP-Server (Model Context Protocol, stdio), der die lokale `lynx-control/1`-API
einer laufenden LYNX-SHARE-Instanz für Sprachmodelle/Agenten als Tools bereitstellt —
sicher, kontextsparsam und undo-freundlich.

Bezugsquellen (Stand 2026-11):

- Protokoll: <https://github.com/Ka1-S/LYNX-SHARE/blob/main/docs/REMOTE_CONTROL.md> (`lynx-control/1`)
- Referenz-Client (nur Python-Stdlib): `examples/remote_control.py` im Repo
- **Test-Installation des Programms: `D:\audacity\LYNX`** (`LYNX.exe`, Discovery:
  `%APPDATA%\LYNX\control\connection.json`) — nur Bezugsobjekt zum Testen, **nicht** der
  Ablageort dieses Projekts (siehe §0)
- Voraussetzungen am Server: Remote Control in LYNX aktiviert (*Settings → General → Remote
  control*, Default: **aus**; alternativ `LYNX_CONTROL_ENABLED=1` für einen Run)

---

## 0. Projektlage und Startpunkt

- Dieses Dokument (`plan.md`, abgelegt unter `D:\audacity\LYNX\MCP`) ist der **Startpunkt
  für ein eigenes Repo**. Die Doku wird in das neue Repo übernommen (dort z. B. als
  `docs/PLAN.md` oder `PLAN.md`) und von dort weiter gepflegt.
- Für `lynx-mcp` wird ein **eigener Ordner außerhalb des aktuellen Workingdirs**
  (`D:\audacity\LYNX`) angelegt — das Repo enthält nur Server-Code, Tests und Doku,
  **keine** Programmdateien von LYNX.
- `D:\audacity\LYNX` bleibt davon unberührt: Es ist die **Installationsort der
  LYNX.exe und dient als Testumgebung** (Smoke-Tests, Discovery-Datei, Demo.lynx).

---

## 1. Grundsatzentscheidungen

| Thema | Entscheidung | Begründung |
|---|---|---|
| Sprache/Laufzeit | Python ≥ 3.10, offizielles `mcp`-SDK (umgesetzt mit v2-API: `MCPServer` ab `mcp>=2.3`) | Der Referenz-Client ist Python/Stdlib; Handshake, Paging und Fence-Logik werden direkt übernommen |
| Transport | MCP über **stdio** | Kein zusätzlicher Netzwerk-Listener; der einzige TCP-Socket bleibt LYNX' Loopback-Listener |
| Token-Handling | Token wird **nur im Serverprozess** gelesen, taucht in keiner Tool-Ausgabe, keinem Log, keinem Schema auf | Vorgabe aus REMOTE_CONTROL.md: „Never put it in a command argument, log, model prompt or request" |
| Tool-Granularität | Typisierte Tools für die häufigsten Ops + **ein** generisches Patch-Tool | Typisierte Ops (`pattern.*`) erledigen natives Referenz-Remapping korrekt; `project.edit` bleibt als Fluchttür |
| Passthrough-Tool `lynx_op`? | **Nein** (initial) | Würde Frames/Größenlimits und Token-Leaks unnötig dem Modell überlassen; `api.describe` liefert die Ops-Liste stattdessen an `lynx_describe` |
| Voll-Snapshot `project.read` | Nur als **Zusammenfassungs-Tool** mit Paging, niemals alles ins Kontext | Bis 64 MiB Dokument; Kontext-Limit |
| Verbindung | Lazy: erster Tool-Aufruf liest Discovery, verbindet, validiert `pid`; reconnect bei Tod des LYNX-Prozesses | `pid`-Prüfung gegen Port-Wiederverwendung |
| Zielplattform / CI | **Windows; kein GitHub-Actions-Workflow** (am 2026-12-10 entfernt). Qualität bleibt lokal: `ruff check .`, `pyright`, `pytest -q` | LYNX läuft nur unter Windows (allenfalls noch macOS); eine Linux-Matrix prüft POSIX-Pfade, die niemand betreibt, und die Windows-Runner-Administratoren-ACLs (Datei-Eigentümer = `BUILTIN\Administrators`) erzeugen CI-Besonderheiten statt echter Befunde |

## 2. Architektur

```
┌─────────────┐  MCP/stdio   ┌──────────────────────┐  TCP 127.0.0.1  ┌───────────┐
│ MCP-Client  │ ◄──────────► │  lynx-mcp (Python)   │ ◄─────────────► │  LYNX.exe │
│ (Agent/App) │              │                      │  lynx-control/1 │  Listener │
└─────────────┘              │  ├ discovery.py      │  JSON lines     └───────────┘
                             │  ├ client.py  (Handshake, Ops, Paging)│
                             │  ├ fence.py   (projectId/epoch/revision,│
                             │  │             snapshotId/documentHash cache)
                             │  ├ summarize.py (Projekt-JSON → Kurzstruktur)
                             │  └ server.py  (Tool-Definitionen, @mcp.tool)
                             └──────────────────────┘
```

Module:

1. **`client.py`** — aus `examples/remote_control.py` extrahiert/übernommen:
   Discovery-Datei validieren (reguläre Datei, kein Reparse-Point, Owner-only DACL,
   `protocol=="lynx-control/1"`), HMAC-Handshake (`hello`/`challenge`/`auth`/`ready`,
   Server-Nachweis **vor** Client-Nachweis prüfen, konstante Zeit), 1-MiB-/Depth-64-Limits,
   eine Anfrage pro Verbindung (close-after-result), **keine automatischen Write-Retries**.
2. **`fence.py`** — Session-Gedächtnis: letzte beobachtete `(projectId, controlEpoch,
   revision)` und aktive Snapshots. Schreib-Tools verweigern ohne frischen Read-Zustand
   mit klarer Anweisung („erst lynx_read/lynx_status aufrufen"). `changed`-Fehler markieren
   den Cache als stale.
3. **`summarize.py`** — `project.read`-JSON → Kurzdarstellung: Tempo/Meter, Channel-Namen
   + IDs, Pattern-Liste (Name, Länge, Notencount), Arrangements, Mixer-Tracks, Automationen —
   mit Stable-IDs/Referenzpfaden für Folgereads (`/patterns/3/notes/…`), plus Byte-Hash.
4. **`server.py`** — MCP-Werkzeugfläche (Abschnitt 3), Fehler-Mapping auf lesbare Texte.

## 3. Tool-Oberfläche (v1, as-built M1–M5 + Export + Projektdateien + Demo-Modus)

Alle 29 Ops des verifizierten Builds sind abgedeckt; Fence-Felder werden
**serverseitig** aus dem letzten Read gesetzt (kein Modell-Argument).
Zwei Tools arbeiten lokal an Dateien statt am Protokoll: `lynx_export` — die
sicher verkettete Headless-Schiene `project.read` → natives `.lynx` →
`LYNX.exe --export` (der Export-Zweig verlässt LYNX' `initialise`, bevor der
RC-Listener startet) — und `lynx_project_create`, das neue `.lynx`-Dateien
schreibt, weil das Protokoll weder `project.new` noch Asset-Import kennt.
Mit LYNX im `--demo`-Modus (Entwickler-Automatisierung, Doku `DEMO_MODE.md`)
kommen 29 Extra-Ops hinzu (58 gesamt) — abgedeckt als `lynx_save`,
`lynx_project_open`, `lynx_mixer_route`, `lynx_ui_action` (Katalog der 458
KeyMap-Aktionen in `skills/lynx-remote-control/ACTIONS.md`) und der Live-Zweig
von `lynx_export`; ohne `--demo` antworten diese Tools mit `demo_mode`. Mit Env
`LYNX_MCP_ALLOW_HOST=1` schließlich startet/beendet der Server den Test-Host
selbst als Tool (`lynx_host`) — der bewusste Bruch der Regel, dass der Server
nie an den LYNX-Prozess fasst, und auch dann nur an die eigene Instanz.

| Tool | Wrapper um | Bemerkung |
|---|---|---|
| `lynx_describe` | `api.describe` | Autorität für Ops/Limits dieser Instanz |
| `lynx_status` | `status` | Identität, `revision`, Tempo, Meter, Transport, Counts |
| `lynx_session` | `session.inspect` | Bounded Übersicht inkl. Channels/Mixer/Clips, `canUndo`/`canRedo` |
| `lynx_changes` | `changes` | max 128; `gap` → Vollread-Hinweis, Fence stale |
| `lynx_device_state` | `device.state` | `deviceStateHash` only |
| `lynx_read` | `project.read`/`pattern.notes`/`playlist.inspect`/`session.inspect` | `scope: summary\|pattern_notes\|playlist\|session`; Paging über `offset`/`limit` |
| `lynx_snapshot` | `project.read` | kompletter Snapshot auf Disk (Standard: Env `LYNX_MCP_OUT_DIR`, sonst `out/` bzw. `%LOCALAPPDATA%\lynx-mcp\out`; `out_dir`-Parameter hat Vorrang), Pfad + `documentHash` |
| `lynx_catalog` | `instrument.catalog` / `effect.catalog` | Paginiert über `offset`; IDs sind opaque Strings |
| `lynx_plugin_inspect` | `plugin.inspect` | mit/ohne `target`; Parameterwerte normalisiert 0..1 |
| `lynx_patch` | `project.edit` | JSON Patch 1–128 = 1 Undo; braucht frischen Snapshot |
| `lynx_tempo_set` | `tempo.set` | `bpm`; selber Wert = No-op ohne Revision |
| `lynx_pattern_create/clone/set` | `pattern.*` | `_set` ohne Felder = No-op ohne Revision |
| `lynx_notes_replace` | `pattern.replace_notes` | leerender Vor-Read Pflicht (expression-Felder!) |
| `lynx_channel_create` | `channel.create` | `instrumentId` (Pflicht), `name?`, `mixerIndex?` |
| `lynx_channel_set` | `channel.set` | `index` + mindestens eins: `name/volume/pan/muted` |
| `lynx_mixer_set` | `mixer.set` | `index` + mindestens eins: `volume/pan/muted/solo` |
| `lynx_instrument_replace` | `instrument.replace` | `channelIndex` + `instrumentId` |
| `lynx_effect_load/remove` | `effect.load/remove` | `mixerIndex` + `effectId` bzw. `effectIndex` |
| `lynx_plugin_parameters` | `plugin.parameters_set` | `target` (aus inspect) + 1–64 `{index,value,expectedValue?}` |
| `lynx_playlist_edit` | `playlist.edit` | 1–128 Edits: `add/update/duplicate/remove` |
| `lynx_position` | `status` | Edit-Cursor in Ticks + Bar (Bar 1.1 = Tick 0); füllt den Fence |
| `lynx_playlist_split` | `status` + `playlist.inspect` + `project.read` + `playlist.edit` | Schnitt durch alle Clips, die die Position schneiden (`tick`: aus=Cursor, int=Ticks, float=Takt): Links/Rechts-Hälften mit allen kopierbaren Feldern, Sample-Offset rückt mit, Audio-Cuts setzen die Fades an der Schnittkante auf 0 (wie `splitClip`); Clips, die nur die Kante berühren, bleiben (dann `changed:false`); Guards vor dem Write: Transport läuft (`busy`), Crossfades/Envelopes/Grooves im geschnittenen Clip (nicht kopierbar via `playlist.edit` → GUI), >64 Clips; 1 Undo |
| `lynx_track_names` | `project.read` + `project.edit` | Komposition:Playlist-Zeilen heißen wie die Clip-Dateien (ohne Endung) bzw. Patterns, oder explizit via `names[]`; schreibt immer beide Namensfelder — Zeile (`playlistTracks`) und verknüpfter Mixer-Track (Letzteres ist nur der Fallback, wenn das Zeilenfeld leer ist); Read-before-write inklusive, 1 Undo; `dry_run` zeigt den Plan |
| `lynx_playlist_group` | `project.read` + `project.edit` | Gruppe/Ordner in einem Call: Kopfzeile auf das erste freie Insert (Bus, heißt wie der Ordner), Kinder mit `toMaster:false` + `sends[[bus,1.0]]` post-fader, Clips und Namen wandern mit; `ungroup=Kopfzeile` zurück auf Master; alle Guard-Fragen (schon gruppiert, Ordner-Halbierung, `playlistTrackNest`, fremdes Routing, kein freies Insert, Transport läuft) vor dem Write; 1 Undo |
| `lynx_transport` | `transport.play/stop` | stop geht auch bei stale Fence |
| `lynx_history` | `history.undo/redo` | `expectedDeviceStateHash?` als Guard |
| `lynx_export` | `project.read` + `LYNX.exe --export` / `file.export` (live) | wav/flac/ogg/mp3/aif/m4a; Env `LYNX_EXE`; stummer Render = Fehler mit Grund; Timeout ⇒ `uncertain`; `start_ticks`/`end_ticks` schneiden den Bereich im Snapshot (Selection headless); `out_dir`/`filename` als Parameter statt festgeschriebener Pfade; mit `--demo` ohne Bereich/SR rendert `file.export` in der laufenden Instanz (Antwort `path: "live"`, `peakDb`; LYNX' 5-s-Watchdog wird über das Datei-Wachstum abgewartet) |
| `lynx_project_create` | — (Datei-Arbeit, lynx-json/1) | kein Op; neues nativer `.lynx`: leer oder ein `audioClip`-Channel + Audio-Playlist-Track pro Datei (Länge aus WAV/AIFF/FLAC-Header bei Projekt-Tempo, PPQ 960); Samples werden per Absolutpfad gestreamt, **nicht kopiert**; LYNX öffnet handgeschriebene Projekte und repariert die Clips beim Laden (`audioclips::repairChannels`); `exists`-Schutz außer `overwrite`; Öffnen per Testhost `start --project` |
| `lynx_save` | `file.save` (Demo) | Speichern ohne Dialog: ohne `path` die eigene Datei (Untitled braucht `path`), mit `path` Save-as (absolut, `.lynx`; bestehende andere Datei braucht `overwrite`); `new_version` = Speichere neue Version, schließt `path` aus; nur Persistenz — Revision/Undo bleiben unberührt |
| `lynx_project_open` | `ui.open` (Demo) | Projekt/Import öffnen (`.lynx/.flp/.als/.flm/.dawproject/.band/.blx`); verweigert bei ungespeicherten Änderungen (`unsaved_changes`, außer `discard_unsaved`); Fence wird nach dem Laden neu eingelesen; langer Load nach Watchdog-Timeout wird gepollt, nie wiederholt gesendet |
| `lynx_mixer_route` | `mixer.route` (Demo) | Routing zwischen Mixer-Indices (0 = Master) in 1 Undo: `kind` route/routeOnly/sidechain/sidechainOnly, `level` 0..1.25 linear; Bereichs-Check gegen `session.inspect`, Sidechain-Ziel ≠ Master vor dem Call |
| `lynx_ui_action` | `ui.action` (Demo) | Führt eine der 458 KeyMap-Aktionen als ihren Shortcut aus; Katalog (id/Beschreibung/Context/Keys) in `skills/lynx-remote-control/ACTIONS.md`, aus `KeyMap.cpp` extrahiert; `file.exit` refusiert (Prozesshoheit liegt bei `lynx_host`), jeder Lauf setzt den Fence stale |
| `lynx_host` | kein Op — testhost-Funktionen im Serverprozess | Start/Stopp/Lage der Test-Instanz; nur mit Env `LYNX_MCP_ALLOW_HOST=1` (sonst `host_disabled`); start startet nie ein zweites LYNX (`foreign_running`-Prüfung über die Discovery-PID), stop beendet nur die eigene Instanz (PID-State + Bildname); `project` (absolut, `.lynx`) und `demo=true` wie beim CLI |

Live-verifizierte Protokoll-Details (Probing Nov 2026, Build 0.1.31.1; Ritt
Dez 2026, Build 0.1.33):
Read-Ops **lehnen** `expected*`-Felder ab (›Unknown field‹); Write-Ops prüfen das
Fence **vor** den Argumenten; `channel.create` rejects unbekannte Felder hart,
`mixer.set`/`channel.set` ignorieren unbekannte Controls still; Effekte/Mixer
zahlen 0-basiert (Master = 0); native Instrumente sind für
`plugin.parameters_set` gesperrt (›This instrument is native‹);
`pattern.replace_notes` verlangt `slide`/`porta` als Bool und `colour`/`group`
vorzeichenlos (›must be true or false‹ / ›outside its allowed range‹);
No-op-undos bewegen die Revision nicht; Transport play/stop erzeugt keinen
History-Schritt.

Reserviert für v2: `ui.*`/`session.*` (nur im `--demo`-Run sichtbar; über `describe`
automatisch als Capability erkannt), `device_state_hash`-Guards in `lynx_patch`.

Jedes Tool-Schema enthält die harten Regeln als Beschreibung:
*Schreiboperationen erfordern gestopptes Playback; niemals `uncertain`-Fehler automatisch
wiederholen; nach strukturellem Change immer neu lesen; Patch ändert keine Assets/Pfade/
Plugin-States (Allowlist).*

## 4. Sicherheit & Fehlerbehandlung

- **Credentials**: Discovery-Pfad konfigurierbar (`--discovery` / Env `LYNX_CONTROL_DISCOVERY`),
  Dateiberechtigungen wie der Referenz-Client prüfen (regular file, kein Reparse/Symlink,
  owner-only). Ausgabe-Pfade des Servers (Logs) enthalten nie Token/proofs.
- **Kein Retry von Writes**: Nur Reads dürfen nach Verbindungsabbruch wiederholt werden
  (idempotent über dieselbe Snapshot-Seite). Write-Antwort verloren → Ergebnis als
  `uncertain` durchreichen, Projekt-Zustand erst per Read klären.
- **Stale-Fence-Politik**: Server erzwingt Read-before-Write pro Session; Modell kann
  veraltete Triple gar nicht erst mitschicken (Option wird ignoriert und serverseitig gesetzt).
- **Ressourcen-Limits**: Paging-Kap pro Aufruf (z. B. ≤ 16 Seiten à 32 KiB), Tool-Antworten
  auf ~200 KiB gekürzt mit `truncated`-Flag und Cursor.
- **Betrieb**: Server startet ohne LYNX und meldet „not running / remote control off" als
  freundlichen Status statt Crash (`lynx_status` → klare Meldung).

## 5. Meilensteine

| # | Deliverable | Akzeptanz | Status |
|---|---|---|---|
| M0 | Repo-Skelett im neuen Repo-Ordner außerhalb von `D:\audacity\LYNX` (§0): `lynx_mcp/`, `pyproject.toml`, `README.md`, `PLAN.md` (diese Doku) | `pip install -e .`, `python -m lynx_mcp --help` | ✅ |
| M1 | `client.py` + CLI-Rauchtest gegen laufende Instanz | `status`/`describe` liefern korrekte JSON über Discovery+Handshake; Token-Handling wie Vorlage; Negativtest: manipuliertes Discovery-File wird abgelehnt | ✅ live verifiziert (`probe`), Protokolltests |
| M2 | `fence.py` + Read-Pipeline (`summary`, Paging, `snapshot` auf Disk) | Vollständiger Read eines mittelgroßen Projekts (Demo.lynx) ohne Kontext-Überschwemmung; `documentHash`-Verifikation | ✅ Paging/Hash-Verify live, Tests grün |
| M3 | MCP-Server, read-only Tools (`describe/status/changes/read/catalog/device_state` + `session.inspect`, `plugin.inspect`) | In OpenCode/Claude-Desktop einbindbar; Agent kann „Wie ist das Projekt gebaut?" beantworten | ✅ live Roundtrip aller Read-Tools |
| M4 | Schreib-Tools: `transport`, `pattern.*`, `notes_replace`, `tempo/mixer/channel/instrument/effect/plugin/playlist`, `history` | Agent legt Pattern an, ersetzt Notes, spielt; jeder Schritt = 1 Undo; Undo-Ritt funktioniert | ✅ live verifiziert (Dez 2026, Ritt via `tests/live_ride.py`) |
| M5 | `lynx_patch` (JSON Patch) + Edge-Cases | Tempo+Umbenennung in **einem** Undo-Schritt; dangling refs/`changed`/`busy`/`uncertain` sauber gemappt; Write-once-Verhalten nachgewiesen | ✅ live: Patch = genau 1 Revision/1 Undo; No-op-undos ohne Revisionsschritt |
| M6 | Härtung & Doku | Tool-Beschreibungen mit Protocol-Regeln; Logs anonymisiert; Config-Doku; Optional: Upstream-PR als `examples/mcp_server.py` | ✅ Beschreibung/Doku/Härtung (inkl. private-DACL-Prüfung) fertig; nur optionale Upstream-PR steht aus |
| M7 | `lynx_project_create` — neue native `.lynx`-Dateien (lynx-json/1), leer oder mit Audio-Tracks aus WAV/AIFF/FLAC | geschriebene Datei öffnet in LYNX mit einem Track pro Datei (Channels, Mixer-Inserts, Clip-Längen); ohne Verbindung lauffähig | ✅ live verifiziert (Dez 2026: 11-Stem-Projekt, `lynx_session` zeigt Channels/Clips; Tests grün) |
| M8 | Kompositions-Tools: `lynx_track_names`, `lynx_playlist_group`, `lynx_position`, `lynx_playlist_split` — Mehrschritt-Choreographien als je **ein** MCP-Call mit internem Read-before-write | Namen/Gruppe/Split landen in genau **einem** Undo; Split entspricht `Song::splitClip` (Offsets, Fade-Reset an der Schnittkante); Guards (`busy`, Crossfade/Envelope/Groove, Kantenberührung) antworten vor dem Write | ✅ live verifiziert (Dez 2026: Split aller 11 Clips → 22, Session-Neustart inklusive; Version 0.2.0) |
| M9 | Demo-Modus-Tools: `lynx_save`, `lynx_project_open`, `lynx_mixer_route` + Live-Zweig in `lynx_export` (`file.export`), Testhost `--demo` | Save/Open/Route und Live-Render als einzelne Calls gegen die laufende Instanz; ohne `--demo` sauber `demo_mode`; Guards (`unsaved_changes`, `exists`, Bereich/Kind) vor dem Call; 5-s-Watchdog überbracht statt wiederholt | ✅ live verifiziert (Dez 2026, Build 0.1.34: Save/Open/Routing/Sidechain-Undo, Live-WAV 159 MB im 9-Sekunden-Fenster; Version 0.3.0/0.3.1) |
| M10 | `lynx_ui_action` + Aktions-Katalog: die 458 KeyMap-Aktionen aus `KeyMap.cpp` (inkl. loop-generierter) als `ACTIONS.md` im Skill — id/Beschreibung/Panel-Context/Default-Keys, mit Intent-Schnellwahltabelle | Die KI wählt eine Aktion aus dem Katalog statt zu raten; `No action ran` als Zustands-Diagnose dokumentiert; `file.exit` refusiert (Prozesshoheit bleibt bei `lynx_host`); jeder erfolgreiche Lauf setzt den Fence stale | ✅ live verifiziert (Dez 2026, Build 0.1.34: zoom-Aktionen laufen, Revision bleibt 4, Fence `ui-action`; Katalog-Vollständigkeit gegen Quelle geprüft; Version 0.4.0) |

Geschätzter Aufwand: M0–M2 ≈ 0,5 Tage, M3 ≈ 0,5 Tage, M4–M5 ≈ 1–1,5 Tage (Testarbeit mit
laufendem LYNX), M6 ≈ 0,5 Tage, M7 ≈ 0,5 Tage (Format-Analyse + Header-Parser).

## 6. Projektlayout

Repo-Wurzel ist ein eigenes Repo außerhalb von `D:\audacity\LYNX` (heute:
`D:\github\LYNX-MCP`, GitHub `ITAgnesmeyer/lynx-mcp`):

```
<repo-root>\                    (eigenes Repo, außerhalb von D:\audacity\LYNX)
  PLAN.md                 (Startpunkt: diese Datei, hierher übernommen — siehe §0)
  pyproject.toml          (Console-Script: lynx-mcp)
  README.md               (Setup: Remote Control aktivieren, MCP-Config-Snippet)
  lynx_mcp/
    __main__.py           (CLI: serve | probe)
    client.py             (lynx-control/1: discovery, handshake, ops, paging)
    fence.py              (revision/snapshot-Fence-Cache)
    summarize.py          (Projekt-JSON → Kurzstruktur)
    server.py             (MCP-Tools, v1-Menge aus §3)
    testhost.py           (Test-Host: LYNX.exe via LYNX_CONTROL_ENABLED=1
                           starten/beenden, PID-State + Discovery-Wait)
  out/                    (Arbeitsdateien von lynx_snapshot/lynx_export: Snapshots,
                           beschnittene .lynx, Render-Reports; Standardort, Env
                           `LYNX_MCP_OUT_DIR` oder %LOCALAPPDATA% bei uvx-Läufen;
                           Zielort je Aufruf: out_dir-Parameter)
  tests/                  (Mock-Listener: Handshake + canned Ops gegen client.py;
                           live_ride.py = manueller Live-Write-Ritt, kein pytest)
  skills/lynx-remote-control/SKILL.md
                          (optionales Workflow-Skill für Skill-fähige Clients,
                           englisch und aus den Tool-Texten zusammengesetzt:
                           Tool-Tabelle, Fehler-Vokabular, Rezepte, Fehlersuche;
                           Regeln leben zusätzlich in den Tool-Beschreibungen)
```

MCP-Client-Konfiguration (Beispiel, OpenCode/`config.json`-Syntax):

```json
{ "mcpServers": { "lynx": { "command": "python",
    "args": ["-m", "lynx_mcp"],
    "env": { "LYNX_CONTROL_DISCOVERY": "%APPDATA%\\LYNX\\control\\connection.json" } } } }
```

## 7. Risiken & offene Punkte

| Risiko | Maßnahme |
|---|---|
| Repo-Doku (`main`) ist neuer als installierte Version 0.1.31.x | `api.describe` als Source of Truth; Features capability-gated |
| `uvx` bedient aus seinem Wheel-Cache ein altes `lynx-mcp`, weil der Checkout unverändert `version` trägt (Cache-Key = Name+Version) | Bei jedem Werkzeug-Zuwachs `pyproject.toml`-Version hochziehen (0.2.0 seit position/split); im Notfall `uv cache clean lynx-mcp` + Reconnect |
| `changes`-Gap → Modell handelt auf veralteter Struktur | Server erzwingt Re-Read nach `gap:true` (Tool-Fehler mit Anweisung) |
| Zu große Notelists im Kontext | `pattern.notes` paginiert; Warnung bei > 2 000 Notes pro Aufruf |
| Agent toggled Remote Control nicht selbst an | Klare Fehlermeldung + Hinweis auf Setting; `probe`-CLI-Command zum Testen |
| Virenscanner/Firewall-Warnung beim Loopback-Verbinden | Nur `127.0.0.1`, dokumentiert; kein eigener Listen-Port des Servers |

## 8. Nicht-Ziele (v1)

- Kein eigenes HTTP-/WebSocket-Listening des MCP-Servers (nur LYNX' Loopback)
- Kein Skripten von außen (pocketpy ist nicht Teil der Remote-API)
- Kein Asset-Import, kein Render/Speichern per API (Protokoll kann das nicht)
- Keine UI-Automatisierung (`ui.*`) außer im dokumentierten Demo-Modus
