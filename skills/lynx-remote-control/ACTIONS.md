# LYNX action catalogue — `lynx_ui_action`

458 key-map actions of LYNX build 0.1.34, extracted from `src/core/KeyMap.cpp`
(Dec 2026). One action per call:

```
lynx_ui_action(id="<the id>")          # LYNX must run with --demo; otherwise error demo_mode
```

`ui.action` runs the action **exactly as its shortcut key does** — no mouse, no
menu, nothing typed. The reply is `{"ran": "<id>"}`; when LYNX answers
`No action ran for ...` the id is wrong **for the current state**: many actions
need their panel open (and sometimes focused) or a specific layout. Do not
guess variants — check this table and `lynx_describe()` first.

| Column | Meaning |
|---|---|
| **context** | `global` runs anywhere; `playlist`/`pianoRoll`/`mixer`/`channelRack`/`browser` need that panel in front (open it first with a `panel.*`/`view.*` action or `ui.show`). |
| **keys** | The default shortcut (informational; users may have rebound it — the id is what runs). |

## Rules before you pick

- **Prefer typed tools** whenever one covers the job (`lynx_tempo_set`,
  `lynx_notes_replace`, `lynx_mixer_set`, `lynx_patch`, `lynx_save`,
  `lynx_export` …): they check the fence and undo state first. `lynx_ui_action`
  is for what no tool covers — and every run marks the fence stale, so
  **read again** (`lynx_read`/`lynx_position`) before any write afterwards.
- Actions that open **dialogs** block the UI until a human clicks:
  never run `file.*` ids through this tool (`file.exit` is refused outright —
  host control owns the process); use `lynx_save`, `lynx_project_open` and
  `lynx_export` instead. Selection-based actions (`playlist.*`, `pianoRoll.*`,
  `rack.*`) act on the **current selection** — select through the tools or
  `ui.select_track` first, or the action does nothing/acts wrong.
- History: an action that edits the song is **one undo step** like a write —
  `edit.undo` undoes it (but prefer `lynx_history("undo")`).

## Intent quick-pick

| Goal | id | Note |
|---|---|---|
| Play / stop | `transport.playStop` | = `lynx_transport`, works without demo too |
| Play **from the start** | `transport.playFromStart` | stopped: plays from 1.1; playing: stops at start |
| Move to start (no play) | `transport.toStart` | the only remote "seek" there is |
| Next/previous marker jump | `transport.nextMarker` / `transport.previousMarker` | |
| Jump to time marker 1–9 | `playlist.jumpMarker1`..`9` | needs the "Number keys jump to markers" extra on |
| Metronome / recording | `transport.metronome` / `transport.record` | record arms and starts — ask before |
| Undo / redo | `edit.undo` / `edit.redo` | prefer `lynx_history` |
| Pattern ⇄ song mode | `transport.toggleMode` | |
| Select pattern 1–9 | `pattern.select1`..`9` | |
| Open Piano roll / Playlist / Mixer / rack / browser | `panel.pianoRoll`, `panel.playlist`, `panel.mixer`, `panel.channelRack`, `panel.browser` | context-settling before `*.select`/grid actions |
| Open the command palette | `view.commandPalette` | humans search; you have this table |
| Tracker (step) view | `view.tracker` | |
| Show/hide toolbar, maximise | `view.toolbar`, `panel.maximisePlaylist` | |
| Snap on/off | `snap.toggle` | |
| Duplicate / delete selection | `playlist.duplicate`, `rack.deleteSelected` … | selection-sensitive! |
| Split clips at the playhead | `playlist.splitAtPlayhead` | prefer `lynx_playlist_split` |
| Zoom song / selection | `playlist.zoomAll`, `playlist.zoomSelection`, `pianoRoll.zoomAll` | view-only, safe |
| Select next/previous track | `mixer.selectNext` / `mixer.selectPrevious` | prefer `ui.select_track` |
| Mute/solo channel 1–10 | `rack.mute1`..`10`, `rack.solo1`..`10` | rack focused; prefer `lynx_mixer_set` |
| Import MIDI into a pattern | `pianoRoll.importMidi` | opens a file dialog — ask a human |

## Catalogue

Grouped by namespace; run with `lynx_ui_action(id="…")`. The 22 `file.*` and 3
`help.*` ids are **listed but not recommended** through this tool (dialogs /
GUI-only); everything else runs headless as the key would.

### Index (458 ids)

**transport** (10) · **edit** (4) · **file** (22) · **pattern** (21) · **playlist** (135) · **pianoRoll** (110) · **rack** (49) · **mixer** (22) · **channel** (1) · **record** (9) · **automation** (3) · **audioEditor** (4) · **tools** (4) · **panel** (7) · **view** (25) · **browser** (24) · **layout** (2) · **options** (1) · **editing** (1) · **snap** (1) · **help** (3)

### `transport.*` — 10

Playback, count-in, markers, mode.

| id | what it does | context | keys |
|---|---|---|---|
| `transport.fill` | Fill on or off (notes with a Fill condition) | global | - |
| `transport.metronome` | Metronome on/off | global | Ctrl+M |
| `transport.nextMarker` | Jump to the next song marker (Quantize song jumps while playing) | global | Alt+Num* |
| `transport.pause` | Play / pause | global | Ctrl+Space |
| `transport.playFromStart` | Play, or stop at the start of the song or pattern | global | Shift+Space |
| `transport.playStop` | Play / stop (back to where playback started) | global | Space |
| `transport.previousMarker` | Jump to the previous song marker | global | Alt+Num/ |
| `transport.record` | Recording on/off | global | R |
| `transport.toStart` | Move the playback marker to the start of the song or pattern | global | - |
| `transport.toggleMode` | Pattern / song mode | global | L |

### `edit.*` — 4

Undo/redo and the shared clipboard core.

| id | what it does | context | keys |
|---|---|---|---|
| `edit.history` | Undo history | global | Ctrl+Alt+H |
| `edit.redo` | Redo | global | Ctrl+Y, Ctrl+Shift+Z |
| `edit.undo` | Undo | global | Ctrl+Z |
| `edit.undoBackwards` | Undo backwards | global | Ctrl+Alt+Z |

### `file.*` — 22

File menu — **not recommended through the tool** (dialogs, quit). Use lynx_save / lynx_project_open / lynx_export.

| id | what it does | context | keys |
|---|---|---|---|
| `file.exit` | Exit LYNX SHARE (asks to save the changes first) | global | Alt+F4 |
| `file.export` | Export audio | global | Ctrl+R |
| `file.exportMaster` | Export and master the project | global | Ctrl+Alt+M |
| `file.exportMidi` | Export a MIDI file | global | Ctrl+Shift+M |
| `file.exportMp3` | Export an MP3 file | global | Ctrl+Shift+R |
| `file.importAudio` | Import audio file... | global | - |
| `file.new` | New project | global | Ctrl+N |
| `file.open` | Open project | global | Ctrl+O |
| `file.openProjectFolder` | Open the project's folder in the file manager | global | - |
| `file.recent1` | Open recent project 1 | global | Alt+1 |
| `file.recent10` | Open recent project 10 | global | Alt+0 |
| `file.recent2` | Open recent project 2 | global | Alt+2 |
| `file.recent3` | Open recent project 3 | global | Alt+3 |
| `file.recent4` | Open recent project 4 | global | Alt+4 |
| `file.recent5` | Open recent project 5 | global | Alt+5 |
| `file.recent6` | Open recent project 6 | global | Alt+6 |
| `file.recent7` | Open recent project 7 | global | Alt+7 |
| `file.recent8` | Open recent project 8 | global | Alt+8 |
| `file.recent9` | Open recent project 9 | global | Alt+9 |
| `file.save` | Save project | global | Ctrl+S |
| `file.saveAs` | Save project as | global | Ctrl+Shift+S |
| `file.saveNewVersion` | Save new version (Song_2, Song_3...) | global | Ctrl+Alt+S |

### `pattern.*` — 21

Pattern list: select, insert, rename, move.

| id | what it does | context | keys |
|---|---|---|---|
| `pattern.clone` | Clone the current pattern | global | Ctrl+Shift+C |
| `pattern.delete` | Delete the current pattern | global | Ctrl+Shift+Delete |
| `pattern.firstEmpty` | First empty pattern (and name it) | global | Shift+F4 |
| `pattern.insert` | Insert an empty pattern before the current one | global | Ctrl+Shift+Insert |
| `pattern.moveDown` | Move the current pattern down | global | Ctrl+Shift+Down |
| `pattern.moveUp` | Move the current pattern up | global | Ctrl+Shift+Up |
| `pattern.next` | Next pattern | global | Num+ |
| `pattern.nextEmpty` | Next empty pattern (and name it) | global | F4 |
| `pattern.nextEmptyNoName` | Next empty pattern (no naming) | global | Ctrl+F4 |
| `pattern.openInBrowser` | Open the current pattern in the project browser | global | Ctrl+Shift+P |
| `pattern.previous` | Previous pattern | global | Num- |
| `pattern.rename` | Rename and color the pattern | global | F2 |
| `pattern.select1` | Select pattern 1 | global | Num1 |
| `pattern.select2` | Select pattern 2 | global | Num2 |
| `pattern.select3` | Select pattern 3 | global | Num3 |
| `pattern.select4` | Select pattern 4 | global | Num4 |
| `pattern.select5` | Select pattern 5 | global | Num5 |
| `pattern.select6` | Select pattern 6 | global | Num6 |
| `pattern.select7` | Select pattern 7 | global | Num7 |
| `pattern.select8` | Select pattern 8 | global | Num8 |
| `pattern.select9` | Select pattern 9 | global | Num9 |

### `playlist.*` — 135

Arrangement: editing, selection, time markers, zoom, tracks.

| id | what it does | context | keys |
|---|---|---|---|
| `playlist.addStretchMarker` | Add a stretch marker at the mouse | playlist | - |
| `playlist.arrowDown` | Down arrow: scroll down a track (FL) | playlist | Down |
| `playlist.arrowUp` | Up arrow: scroll up a track (FL) | playlist | Up |
| `playlist.autoCrossfades` | Automatic crossfades (current project) on/off | playlist | - |
| `playlist.automationFollowsClips` | Automation follows clips on/off | playlist | - |
| `playlist.automationLanes` | Automation lanes on/off | playlist | - |
| `playlist.blocksToClips` | Turn pattern blocks into clips | playlist | - |
| `playlist.centrePlayhead` | Centre the view on the playhead | playlist | Shift+0 |
| `playlist.changeIcon` | Change the selected tracks' icon | playlist | F3 |
| `playlist.clipLanes` | Automation clips as lanes under their tracks on/off | playlist | - |
| `playlist.clipsToLanes` | Move automation clips into their tracks' lanes | playlist | - |
| `playlist.cloneTracks` | Clone selected playlist track(s) | playlist | Ctrl+Shift+B |
| `playlist.collapseAllGroups` | Collapse all grouped tracks | playlist | - |
| `playlist.copy` | Copy the selected clips | playlist | Ctrl+C |
| `playlist.copyTime` | Copy time | playlist | - |
| `playlist.createVariants` | Create variants when stretching audio clips on/off | playlist | - |
| `playlist.cropClips` | Crop the selected clips to the time selection | playlist | - |
| `playlist.cut` | Cut the selected clips | playlist | Ctrl+X |
| `playlist.cutTime` | Cut time | playlist | - |
| `playlist.deselect` | Deselect (clips and time) | playlist | Ctrl+D |
| `playlist.duplicate` | Duplicate the selected clips (to the right) | playlist | Ctrl+B |
| `playlist.duplicateLinked` | Duplicate the selected clips as linked copies (track clips share their notes) | playlist | Ctrl+Alt+B |
| `playlist.duplicateTime` | Duplicate time | playlist | - |
| `playlist.expandAllGroups` | Expand all grouped tracks | playlist | - |
| `playlist.extendToNextTransient` | Extend the time selection to the next transient | playlist | - |
| `playlist.extendToPrevTransient` | Extend the time selection to the previous transient | playlist | - |
| `playlist.follow` | Follow the playhead (auto scrolling) on/off | playlist | - |
| `playlist.headerWidth` | Drag the track header column's right edge to widen it on/off | playlist | - |
| `playlist.hideUnusedTracks` | Hide unused tracks | playlist | - |
| `playlist.invertSelection` | Invert selection | playlist | Shift+I |
| `playlist.jumpMarker1` | Jump to time marker 1 | playlist | - |
| `playlist.jumpMarker2` | Jump to time marker 2 | playlist | - |
| `playlist.jumpMarker3` | Jump to time marker 3 | playlist | - |
| `playlist.jumpMarker4` | Jump to time marker 4 | playlist | - |
| `playlist.jumpMarker5` | Jump to time marker 5 | playlist | - |
| `playlist.jumpMarker6` | Jump to time marker 6 | playlist | - |
| `playlist.jumpMarker7` | Jump to time marker 7 | playlist | - |
| `playlist.jumpMarker8` | Jump to time marker 8 | playlist | - |
| `playlist.jumpMarker9` | Jump to time marker 9 | playlist | - |
| `playlist.laneRangeToClip` | Make an automation clip from the time selection of the selected track's lanes | playlist | - |
| `playlist.lanesToClips` | Turn automation lanes back into clips | playlist | - |
| `playlist.leftResizing` | Allow resizing clips from the left on/off | playlist | Ctrl+Alt+Home |
| `playlist.linkTracks` | Link Playlist tracks to mixer tracks: route track N to insert N (current project) on/off | playlist | - |
| `playlist.lockAllToContent` | Lock all playlist tracks to content | playlist | - |
| `playlist.loopDouble` | Double the time selection | playlist | - |
| `playlist.loopHalve` | Halve the time selection | playlist | - |
| `playlist.loopSwitch` | Loop the time selection on/off (the range stays) | playlist | - |
| `playlist.magicLasso` | Magic lasso (circle clips with the mouse to select them) on/off | playlist | - |
| `playlist.makeUnique` | Make the selected clips unique | playlist | Ctrl+Shift+V |
| `playlist.makeUniqueAsSample` | Make the selected audio clips unique as samples | playlist | - |
| `playlist.manualFades` | Create new clips with manual fades on/off | playlist | - |
| `playlist.markerAdd` | Time markers: Add one... | playlist | Alt+T |
| `playlist.markerAuto` | Time markers: Add auto | playlist | Ctrl+T |
| `playlist.markerLoop` | Time markers: Place loop | playlist | Shift+T |
| `playlist.markerSignature` | Time markers: Add time signature change... | playlist | Shift+Alt+T |
| `playlist.mergeAutomationClips` | Merge automation clips | playlist | Ctrl+Alt+G |
| `playlist.mergePatternClips` | Merge pattern clips | playlist | Ctrl+G |
| `playlist.mergeSimilarClips` | Merge similar pattern clips | playlist | Ctrl+Shift+G |
| `playlist.midiDrop` | MIDI files dropped on the Playlist become pattern clips on/off | playlist | - |
| `playlist.moveTrackDown` | Move the selected tracks down | playlist | Alt+Down |
| `playlist.moveTrackUp` | Move the selected tracks up | playlist | Alt+Up |
| `playlist.muteClips` | Mute the selected clips (all when none is selected) | playlist | Alt+M |
| `playlist.muteTracks` | Mute / unmute the selected playlist track(s) | playlist | - |
| `playlist.nextTransient` | Song position to the next transient of the selected audio clips | playlist | - |
| `playlist.nudgeLeft` | Nudge the selected clips left (fine step, no snap) | playlist | Alt+Left, Alt+Shift+Left |
| `playlist.nudgeRight` | Nudge the selected clips right (fine step, no snap) | playlist | Alt+Right, Alt+Shift+Right |
| `playlist.paste` | Paste clips | playlist | Ctrl+V |
| `playlist.pasteTime` | Paste time | playlist | - |
| `playlist.patternBlocks` | Pattern blocks (current project) on/off | playlist | - |
| `playlist.perfClipProgress` | Show the performance clips' progress | playlist | - |
| `playlist.perfTrackProgress` | Show the performance tracks' progress | playlist | - |
| `playlist.performanceMode` | Performance mode on/off (launch the clips before the Start marker) | playlist | Ctrl+P |
| `playlist.pickerPanel` | Picker panel on / off | playlist | Alt+P |
| `playlist.pitchClipsDown` | Pitch selected audio clips one semitone down | playlist | 7, Shift+7 |
| `playlist.pitchClipsDownIncremental` | Pitch selected audio clips down, one semitone more for each (incremental) | playlist | Ctrl+7, Ctrl+Shift+7, Ctrl+Alt+7 |
| `playlist.pitchClipsUp` | Pitch selected audio clips one semitone up | playlist | 8, Shift+8 |
| `playlist.pitchClipsUpIncremental` | Pitch selected audio clips up, one semitone more for each (incremental) | playlist | Ctrl+8, Ctrl+Shift+8, Ctrl+Alt+8 |
| `playlist.pointerClick` | Pointer click (a click on an empty spot selects and moves the song position) on/off | playlist | - |
| `playlist.prevTransient` | Song position to the previous transient of the selected audio clips | playlist | - |
| `playlist.previousView` | Previous view (before the zoom to the selection) | playlist | - |
| `playlist.purgeUnusedAudio` | Purge unused audio clips | playlist | - |
| `playlist.quantizeHalf` | Quantize the clips' starts 50% (halfway to the grid) | playlist | - |
| `playlist.quantizeStarts` | Quantize the clips' starts | playlist | Ctrl+Q |
| `playlist.resetEmptyTracks` | Reset empty playlist tracks | playlist | - |
| `playlist.restoreSelection` | Restore selection | playlist | - |
| `playlist.reverseClips` | Reverse selected audio clips | playlist | 9, Shift+9, Ctrl+9, Ctrl+Shift+9, Ctrl+Alt+9 |
| `playlist.ripple` | Ripple editing on/off | playlist | Shift+S |
| `playlist.rippleDelete` | Delete the selected clips and close the gaps | playlist | Shift+Delete |
| `playlist.selectAll` | Select all (clips and time) | playlist | Ctrl+A |
| `playlist.selectBySource` | Select by selected source | playlist | Shift+C |
| `playlist.selectTimeAround` | Select time around selection | playlist | Ctrl+Enter |
| `playlist.selectedClipsToLanes` | Move the selected automation clips into their tracks' lanes | playlist | - |
| `playlist.shiftDown` | Shift the selected clips down (one track) | playlist | Shift+Down |
| `playlist.shiftLeft` | Shift the selected clips left (one snap step) | playlist | Shift+Left |
| `playlist.shiftRight` | Shift the selected clips right (one snap step) | playlist | Shift+Right |
| `playlist.shiftUp` | Shift the selected clips up (one track) | playlist | Shift+Up |
| `playlist.showHiddenTracks` | Show hidden tracks on/off | playlist | - |
| `playlist.sliceAtMouse` | Slice the clip under the mouse (at the nearest grid line) | playlist | Insert |
| `playlist.sliceInsertSpace` | Slice & insert space | playlist | Ctrl+Alt+Insert |
| `playlist.snapFadeHandles` | Snap fade handles on/off | playlist | - |
| `playlist.snapToggle` | Snap on/off (the main snap) | playlist | Backspace |
| `playlist.soloTrack` | Solo / unsolo the selected playlist track | playlist | - |
| `playlist.splitAtPlayhead` | Cut clips at the song position (the selected ones, else every clip there) | playlist | - |
| `playlist.stretchLonger` | Stretch the selected audio clips one grid step longer | playlist | - |
| `playlist.stretchLongerFine` | Stretch the selected audio clips a tenth of a grid step longer | playlist | - |
| `playlist.stretchMode` | Stretch audio when resizing audio clips on/off | playlist | Shift+M |
| `playlist.stretchShorter` | Stretch the selected audio clips one grid step shorter | playlist | - |
| `playlist.stretchShorterFine` | Stretch the selected audio clips a tenth of a grid step shorter | playlist | - |
| `playlist.swipeSelectionToComp` | Send the time selection of the take lane to its comp | playlist | - |
| `playlist.timeNext` | Select next time | playlist | Ctrl+Right |
| `playlist.timePrevious` | Select previous time | playlist | Ctrl+Left |
| `playlist.toStart` | Move the playback marker to start | playlist | Home |
| `playlist.tool.brush` | Tool: Paint | playlist | B |
| `playlist.tool.eraser` | Tool: Delete | playlist | D |
| `playlist.tool.knife` | Tool: Slice | playlist | C |
| `playlist.tool.lasso` | Tool: Select | playlist | E |
| `playlist.tool.listen` | Tool: Playback | playlist | Y |
| `playlist.tool.mute` | Tool: Mute | playlist | T |
| `playlist.tool.pencil` | Tool: Draw | playlist | P |
| `playlist.tool.slip` | Tool: Slip | playlist | S |
| `playlist.tool.zoom` | Tool: Zoom | playlist | Z |
| `playlist.trackInserts` | Show insert effects on linked tracks on/off | playlist | - |
| `playlist.trimSpace` | Trim selection (keep only the time selection) | playlist | - |
| `playlist.unlockAllFromContent` | Unlock all playlist tracks from content | playlist | - |
| `playlist.unmuteClips` | Unmute the selected clips (all when none is selected) | playlist | Shift+Alt+M |
| `playlist.wheelNudging` | Nudge clips with Shift+mouse wheel on/off | playlist | - |
| `playlist.wheelZones` | Wheel: scroll over the track headers, zoom over the arrangement on/off | playlist | - |
| `playlist.zoom1` | Zoom: one bar | playlist | Shift+1, 1 |
| `playlist.zoom2` | Zoom: four bars | playlist | Shift+2, 2 |
| `playlist.zoom3` | Zoom: sixteen bars | playlist | Shift+3, 3 |
| `playlist.zoomAll` | Zoom to show everything | playlist | Shift+4, 4 |
| `playlist.zoomIn` | Zoom in | playlist | PageUp |
| `playlist.zoomOut` | Zoom out | playlist | PageDown |
| `playlist.zoomPerformance` | Zoom on the performance clips | playlist | Shift+6 |
| `playlist.zoomSelection` | Zoom to the selection | playlist | Shift+5, 5 |

### `pianoRoll.*` — 110

Note editing: grids, quantize, generators, MIDI I/O.

| id | what it does | context | keys |
|---|---|---|---|
| `pianoRoll.arpeggiate` | Arpeggiate... | pianoRoll | Alt+A |
| `pianoRoll.arrowDown` | Down arrow: scroll down (FL), or transpose the selected notes down | pianoRoll | Down |
| `pianoRoll.arrowLeft` | Left arrow: scroll left (FL), or shift the selected notes left | pianoRoll | Left |
| `pianoRoll.arrowRight` | Right arrow: scroll right (FL), or shift the selected notes right | pianoRoll | Right |
| `pianoRoll.arrowUp` | Up arrow: scroll up (FL), or transpose the selected notes up | pianoRoll | Up |
| `pianoRoll.articulate` | Articulate... | pianoRoll | Alt+L |
| `pianoRoll.backgroundWave` | Background waveform on/off | pianoRoll | Alt+N |
| `pianoRoll.browseScores` | Browse scores | pianoRoll | - |
| `pianoRoll.centrePlayhead` | Centre the view on the playhead | pianoRoll | Shift+0 |
| `pianoRoll.chop` | Chop... | pianoRoll | Alt+U |
| `pianoRoll.chordHelper` | Chord helper... | pianoRoll | - |
| `pianoRoll.chordProgression` | Generate chord progression... | pianoRoll | Alt+P |
| `pianoRoll.claw` | Claw machine... | pianoRoll | Alt+W |
| `pianoRoll.colourSelected` | Colour the selected notes with the note colour | pianoRoll | Alt+C |
| `pianoRoll.copy` | Copy the selected notes | pianoRoll | Ctrl+C |
| `pianoRoll.copyMidiClipboard` | Copy to MIDI clipboard | pianoRoll | - |
| `pianoRoll.cut` | Cut the selected notes (all when none is selected) | pianoRoll | Ctrl+X |
| `pianoRoll.deleteAll` | Delete all the channel's notes | pianoRoll | - |
| `pianoRoll.deleteSpace` | Delete space (the time selection) | pianoRoll | Ctrl+Delete |
| `pianoRoll.deselect` | Deselect (notes and time) | pianoRoll | Ctrl+D |
| `pianoRoll.discardLengths` | Discard lengths | pianoRoll | Shift+D |
| `pianoRoll.duplicate` | Duplicate the selected notes (to the right) | pianoRoll | Ctrl+B |
| `pianoRoll.eventPaneAlternate` | Event editor: alternate size | pianoRoll | Shift+Enter |
| `pianoRoll.exportMidi` | Export as MIDI file... | pianoRoll | Ctrl+Shift+M |
| `pianoRoll.flam` | Flam... | pianoRoll | Alt+F |
| `pianoRoll.flip` | Flip... | pianoRoll | Alt+Y |
| `pianoRoll.follow` | Follow the playhead (auto scrolling) on/off | pianoRoll | - |
| `pianoRoll.gridHighlights` | Note grid highlights on/off | pianoRoll | Alt+B |
| `pianoRoll.groupNotes` | Group the selected notes | pianoRoll | Shift+G |
| `pianoRoll.importMidi` | Import MIDI file... | pianoRoll | Ctrl+M |
| `pianoRoll.insertControllerValue` | Insert current controller value | pianoRoll | Ctrl+I |
| `pianoRoll.insertSpace` | Insert space (the time selection) | pianoRoll | Ctrl+Insert |
| `pianoRoll.invertSelection` | Invert the note selection | pianoRoll | Shift+I |
| `pianoRoll.lfo` | LFO... | pianoRoll | Alt+O |
| `pianoRoll.limit` | Limit to a range... | pianoRoll | Alt+K |
| `pianoRoll.liveGridFixed` | Clip-launch editor: fixed or adaptive grid | pianoRoll | Ctrl+5 |
| `pianoRoll.liveGridNarrower` | Clip-launch editor: narrow the grid | pianoRoll | Ctrl+1 |
| `pianoRoll.liveGridSnap` | Clip-launch editor: snap to grid | pianoRoll | Ctrl+4 |
| `pianoRoll.liveGridTriplet` | Clip-launch editor: triplet grid | pianoRoll | Ctrl+3 |
| `pianoRoll.liveGridWider` | Clip-launch editor: widen the grid | pianoRoll | Ctrl+2 |
| `pianoRoll.liveQuantize` | Clip-launch editor: quantize | pianoRoll | Ctrl+U |
| `pianoRoll.liveQuantizeSettings` | Clip-launch editor: quantize settings... | pianoRoll | Ctrl+Shift+U |
| `pianoRoll.markerAdd` | Pattern time markers: Add one... | pianoRoll | Alt+T |
| `pianoRoll.markerAuto` | Pattern time markers: Add auto | pianoRoll | Ctrl+T |
| `pianoRoll.markerSignature` | Pattern time markers: Add time signature change... | pianoRoll | Shift+Alt+T |
| `pianoRoll.muteNotes` | Mute the selected notes (all when none is selected) | pianoRoll | Alt+M |
| `pianoRoll.nextChannel` | Next channel | pianoRoll | K |
| `pianoRoll.nextChannelWithNotes` | Next channel with notes | pianoRoll | J |
| `pianoRoll.octaveDown` | Transpose one octave down (the selected notes) | pianoRoll | Ctrl+Down |
| `pianoRoll.octaveUp` | Transpose one octave up (the selected notes) | pianoRoll | Ctrl+Up |
| `pianoRoll.openScore` | Open score... | pianoRoll | - |
| `pianoRoll.paste` | Paste notes | pianoRoll | Ctrl+V |
| `pianoRoll.pasteMidiClipboard` | Paste from MIDI clipboard... | pianoRoll | Ctrl+Shift+V |
| `pianoRoll.portamento` | Portamento on/off (the selected notes) | pianoRoll | Ctrl+P |
| `pianoRoll.previousChannel` | Previous channel | pianoRoll | G |
| `pianoRoll.previousChannelWithNotes` | Previous channel with notes | pianoRoll | H |
| `pianoRoll.previousView` | Previous view (before the zoom to the selection) | pianoRoll | - |
| `pianoRoll.quantize` | Quantize... | pianoRoll | Alt+Q |
| `pianoRoll.quantizeHalf` | Quantize starts 50% (halfway to the grid) | pianoRoll | - |
| `pianoRoll.quantizeStarts` | Quantize starts | pianoRoll | Shift+Q |
| `pianoRoll.quickQuantize` | Quick quantize (starts and lengths) | pianoRoll | Ctrl+Q |
| `pianoRoll.randomise` | Randomise... | pianoRoll | Alt+R |
| `pianoRoll.restoreSelection` | Restore selection | pianoRoll | - |
| `pianoRoll.riffMachine` | Riff machine... | pianoRoll | Alt+E |
| `pianoRoll.runLastScript` | Run last script again | pianoRoll | Ctrl+Alt+Y |
| `pianoRoll.saveScore` | Save score as... | pianoRoll | - |
| `pianoRoll.scaleLevels` | Scale levels... | pianoRoll | Alt+X |
| `pianoRoll.scaleSnap` | Snap notes to the scale on/off | pianoRoll | - |
| `pianoRoll.selectAll` | Select all notes | pianoRoll | Ctrl+A |
| `pianoRoll.selectByColour` | Select the notes of the same colour | pianoRoll | Shift+C |
| `pianoRoll.selectOddSteps` | Select odd (swung) notes | pianoRoll | Shift+O |
| `pianoRoll.selectRandomMore` | Select more at random | pianoRoll | Shift+M |
| `pianoRoll.selectRandomOne` | Select one at random | pianoRoll | Shift+R |
| `pianoRoll.selectTimeAround` | Select time around selection | pianoRoll | Ctrl+Enter |
| `pianoRoll.shiftLeft` | Shift left (the selected notes, one grid step) | pianoRoll | Shift+Left |
| `pianoRoll.shiftRight` | Shift right (the selected notes, one grid step) | pianoRoll | Shift+Right |
| `pianoRoll.shiftSelectsInDraw` | Piano roll: Shift selects with the Draw tool too, and only adds, on/off (LYNX) | pianoRoll | - |
| `pianoRoll.showChordName` | Show chord name for selection on/off | pianoRoll | - |
| `pianoRoll.shrinkToGrid` | Shrink to grid | pianoRoll | - |
| `pianoRoll.sliceInsertSpace` | Slice & insert space | pianoRoll | Ctrl+Alt+Insert |
| `pianoRoll.slide` | Slide notes on/off (new notes) | pianoRoll | S |
| `pianoRoll.snapToggle` | Snap on/off (the main snap) | pianoRoll | Backspace |
| `pianoRoll.songBarsRuler` | Piano roll ruler: song bars on/off | pianoRoll | - |
| `pianoRoll.stackedLanes` | Piano roll: stacked controller lanes on/off (LYNX) | pianoRoll | - |
| `pianoRoll.stampNone` | Stamp: none (single notes) | pianoRoll | Shift+N |
| `pianoRoll.strum` | Strum... | pianoRoll | Alt+S |
| `pianoRoll.timeNext` | Select next time | pianoRoll | Ctrl+Right |
| `pianoRoll.timePrevious` | Select previous time | pianoRoll | Ctrl+Left |
| `pianoRoll.toStart` | Move the playback marker to start | pianoRoll | Home |
| `pianoRoll.tool.brush` | Tool: Paint | pianoRoll | B |
| `pianoRoll.tool.drumPaint` | Tool: Paint drum sequencer | pianoRoll | N |
| `pianoRoll.tool.eraser` | Tool: Delete | pianoRoll | D |
| `pianoRoll.tool.knife` | Tool: Slice | pianoRoll | C |
| `pianoRoll.tool.lasso` | Tool: Select | pianoRoll | E |
| `pianoRoll.tool.listen` | Tool: Playback | pianoRoll | Y |
| `pianoRoll.tool.mute` | Tool: Mute | pianoRoll | T |
| `pianoRoll.tool.pencil` | Tool: Draw | pianoRoll | P |
| `pianoRoll.tool.zoom` | Tool: Zoom | pianoRoll | Z |
| `pianoRoll.transposeDown` | Transpose down (the selected notes, a semitone) | pianoRoll | Shift+Down |
| `pianoRoll.transposeUp` | Transpose up (the selected notes, a semitone) | pianoRoll | Shift+Up |
| `pianoRoll.trimSpace` | Trim to the time selection | pianoRoll | - |
| `pianoRoll.ungroupNotes` | Ungroup the selected notes | pianoRoll | Alt+G |
| `pianoRoll.unmuteNotes` | Unmute the selected notes (all when none is selected) | pianoRoll | Shift+Alt+M |
| `pianoRoll.zoom1` | Zoom: one bar | pianoRoll | Shift+1 |
| `pianoRoll.zoom2` | Zoom: four bars | pianoRoll | Shift+2 |
| `pianoRoll.zoom3` | Zoom: sixteen bars | pianoRoll | Shift+3 |
| `pianoRoll.zoomAll` | Zoom to show everything | pianoRoll | Shift+4 |
| `pianoRoll.zoomIn` | Zoom in | pianoRoll | PageUp |
| `pianoRoll.zoomOut` | Zoom out | pianoRoll | PageDown |
| `pianoRoll.zoomSelection` | Zoom to the selection | pianoRoll | Shift+5 |

### `rack.*` — 49

Channel rack: selection, clone, zip, arrange.

| id | what it does | context | keys |
|---|---|---|---|
| `rack.changeIcon` | Change the selected channel's icon | channelRack | F3 |
| `rack.clone` | Clone the selected channels | channelRack | Alt+C |
| `rack.copy` | Copy the selected channels' steps | channelRack | Ctrl+C |
| `rack.cut` | Cut the selected channels' steps | channelRack | Ctrl+X |
| `rack.deleteSelected` | Delete the selected channels | channelRack | Alt+Delete |
| `rack.extendDown` | Extend the selection down | channelRack | Shift+Down |
| `rack.extendUp` | Extend the selection up | channelRack | Shift+Up |
| `rack.filterNext` | Next filter group | channelRack | PageDown |
| `rack.filterPrevious` | Previous filter group | channelRack | PageUp |
| `rack.follow` | Follow the playhead (page along with the playing step) on/off | channelRack | - |
| `rack.graphEditor` | Step graph lanes on/off | channelRack | Ctrl+K |
| `rack.groupSelected` | Put the selected channels in a new filter group | channelRack | Alt+G |
| `rack.mixerSelectors` | Show mixer track selectors | channelRack | Alt+M |
| `rack.moveDown` | Move the selected channels down | channelRack | Alt+Down |
| `rack.moveUp` | Move the selected channels up | channelRack | Alt+Up |
| `rack.mute1` | Mute or unmute channel 1 | channelRack | 1 |
| `rack.mute10` | Mute or unmute channel 10 | channelRack | 0 |
| `rack.mute2` | Mute or unmute channel 2 | channelRack | 2 |
| `rack.mute3` | Mute or unmute channel 3 | channelRack | 3 |
| `rack.mute4` | Mute or unmute channel 4 | channelRack | 4 |
| `rack.mute5` | Mute or unmute channel 5 | channelRack | 5 |
| `rack.mute6` | Mute or unmute channel 6 | channelRack | 6 |
| `rack.mute7` | Mute or unmute channel 7 | channelRack | 7 |
| `rack.mute8` | Mute or unmute channel 8 | channelRack | 8 |
| `rack.mute9` | Mute or unmute channel 9 | channelRack | 9 |
| `rack.paste` | Paste steps into the selected channels | channelRack | Ctrl+V |
| `rack.pianoRollView` | Piano-roll view of all channels on/off | channelRack | - |
| `rack.rename` | Rename and color the selected channel | channelRack | F2 |
| `rack.restretchAll` | Restretch all | channelRack | Ctrl+Alt+R |
| `rack.rotateLeft` | Rotate the selected channels' steps left | channelRack | Ctrl+Shift+Left |
| `rack.rotateRight` | Rotate the selected channels' steps right | channelRack | Ctrl+Shift+Right |
| `rack.selectAll` | Select all channels | channelRack | Ctrl+A |
| `rack.selectNext` | Select the channel below | channelRack | Down |
| `rack.selectPrevious` | Select the channel above | channelRack | Up |
| `rack.selectionControls` | Channel rack: knobs and mute switches act on every selected channel, on/off (LYNX) | channelRack | - |
| `rack.sendToInserts` | Route to free mixer track | channelRack | Ctrl+L |
| `rack.shiftDragSelection` | Channel rack: Shift+drag on a knob moves every selected channel's, on/off (LYNX) | channelRack | - |
| `rack.solo1` | Solo channel 1 | channelRack | Ctrl+1 |
| `rack.solo10` | Solo channel 10 | channelRack | Ctrl+0 |
| `rack.solo2` | Solo channel 2 | channelRack | Ctrl+2 |
| `rack.solo3` | Solo channel 3 | channelRack | Ctrl+3 |
| `rack.solo4` | Solo channel 4 | channelRack | Ctrl+4 |
| `rack.solo5` | Solo channel 5 | channelRack | Ctrl+5 |
| `rack.solo6` | Solo channel 6 | channelRack | Ctrl+6 |
| `rack.solo7` | Solo channel 7 | channelRack | Ctrl+7 |
| `rack.solo8` | Solo channel 8 | channelRack | Ctrl+8 |
| `rack.solo9` | Solo channel 9 | channelRack | Ctrl+9 |
| `rack.unzipAll` | Unzip all | channelRack | Alt+U |
| `rack.zipSelected` | Zip selected | channelRack | Alt+Z |

### `mixer.*` — 22

Mixer strips: solo/mute, links, render, waveforms.

| id | what it does | context | keys |
|---|---|---|---|
| `mixer.altSoloSelected` | Alt solo the selected mixer track(s) (with the tracks that feed them) | mixer | Alt+S |
| `mixer.audioEditor` | Open the audio editor | mixer | Ctrl+E |
| `mixer.audioEditorRecord` | Open the audio editor and record | mixer | Shift+E |
| `mixer.changeIcon` | Change the selected mixer track's icon | mixer | F3 |
| `mixer.deleteEffect` | Delete the selected effect slot's plugin | mixer | - |
| `mixer.deleteTracks` | Delete the selected mixer tracks | mixer | Delete |
| `mixer.inputMonitoring` | Input monitoring on/off (selected mixer track) | global | - |
| `mixer.linkChannels` | Route selected channels to this track | mixer | Ctrl+L |
| `mixer.linkChannelsFrom` | Route selected channels starting from this track | mixer | Ctrl+Shift+L |
| `mixer.moveLeft` | Move the selected inserts left | mixer | Alt+Left |
| `mixer.moveRight` | Move the selected inserts right | mixer | Alt+Right |
| `mixer.rename` | Rename, color and icon of the selected mixer track | mixer | F2 |
| `mixer.renderArmed` | Disk recording: render the armed tracks to wave file(s) | mixer | Alt+R |
| `mixer.renderSelected` | Disk recording: render the selected tracks to wave file(s) | mixer | Shift+Alt+R |
| `mixer.saveTrackState` | Save the selected mixer track's state as... | mixer | Ctrl+Shift+S |
| `mixer.selectLinkedChannels` | Select the channels linked to the selected insert | mixer | Alt+L |
| `mixer.selectNext` | Select the next mixer track | mixer | Right, Ctrl+Right, Shift+Right |
| `mixer.selectPrevious` | Select the previous mixer track | mixer | Left, Ctrl+Left, Shift+Left |
| `mixer.soloSelected` | Solo the selected mixer track(s) | mixer | S |
| `mixer.unmuteAll` | Un-mute all / restore (mixer) | global | - |
| `mixer.unsoloAll` | Un-solo all / restore (mixer) | global | - |
| `mixer.waveforms` | Waveforms instead of the peak meters | mixer | Alt+W |

### `channel.*` — 1

Selected-channel actions.

| id | what it does | context | keys |
|---|---|---|---|
| `channel.soloSelected` | Solo the selected channel (from any window) | global | - |

### `record.*` — 9

Recording behaviour: punch, loop, count-in, take modes.

| id | what it does | context | keys |
|---|---|---|---|
| `record.blend` | Blend recorded notes on/off (off: replace) | global | Ctrl+B |
| `record.captureAutomation` | Capture automation: the moves just made without recording become automation | global | - |
| `record.captureMidi` | Capture MIDI: the notes just played without recording into the pattern | global | Ctrl+Shift+Alt+R |
| `record.countIn` | Count-in before recording on/off | global | Ctrl+P |
| `record.loop` | Loop record on/off | global | - |
| `record.punch` | Punch in/out on the loop region on/off | global | - |
| `record.quickAudio` | Record audio now: arm the selected insert and record (press again to stop) | global | Shift+R |
| `record.stepEdit` | Step edit on/off | global | Ctrl+E |
| `record.waitForInput` | Recording waits for the first note on/off | global | Ctrl+I |

### `automation.*` — 3

Automation lane writes (volume/pan/last tweaked).

| id | what it does | context | keys |
|---|---|---|---|
| `automation.lastTweaked` | Create automation clip for the last tweaked control | global | - |
| `automation.pan` | Create pan automation for the selected channel (Mixer: the selected insert) | global | - |
| `automation.volume` | Create volume automation for the selected channel (Mixer: the selected insert) | global | - |

### `audioEditor.*` — 4

Editor window: transient navigation and cuts.

| id | what it does | context | keys |
|---|---|---|---|
| `audioEditor.extendToNextTransient` | Audio editor / Clip View: extend the selection to the next transient | global | - |
| `audioEditor.extendToPrevTransient` | Audio editor / Clip View: extend the selection to the previous transient | global | - |
| `audioEditor.nextTransient` | Audio editor / Clip View: cursor to the next transient | global | - |
| `audioEditor.prevTransient` | Audio editor / Clip View: cursor to the previous transient | global | - |

### `tools.*` — 4

Utility commands (sample analysis, consolidate, stop sound).

| id | what it does | context | keys |
|---|---|---|---|
| `tools.analyseSample` | Analyse sample: the tempo, key and loudness of an audio file, and use them in the project | global | - |
| `tools.consolidateSelection` | Consolidate playlist selection (from selection start) | global | Ctrl+Alt+C |
| `tools.consolidateSelectionSongStart` | Consolidate playlist selection (from song start) | global | Ctrl+Shift+Alt+C |
| `tools.stopSound` | Stop sound (all notes off) | global | Ctrl+H |

### `panel.*` — 7

Show/focus the main panels.

| id | what it does | context | keys |
|---|---|---|---|
| `panel.browser` | Show, focus or hide the Browser | global | Alt+F8 |
| `panel.channelRack` | Show, focus or hide the Channel Rack | global | F6 |
| `panel.maximisePlaylist` | Maximize or restore the Playlist | global | Enter |
| `panel.mixer` | Show, focus or hide the Mixer | global | F9 |
| `panel.pianoRoll` | Show, focus or hide the Piano Roll | global | F7 |
| `panel.playlist` | Show, focus or hide the Playlist | global | F5 |
| `panel.quickAdd` | Quick-add palette: instruments and effects (press again to close) | global | - |

### `view.*` — 25

Windows, pickers, settings dialogs, detail panes.

| id | what it does | context | keys |
|---|---|---|---|
| `view.alignChannelEditors` | Align all channel editors | global | Shift+F12 |
| `view.audioEditor` | Open the audio editor | global | - |
| `view.closePluginWindows` | Close all plugin windows | global | Alt+F12 |
| `view.closeUnfocusedWindows` | Close all windows except the focused one | global | Ctrl+F12 |
| `view.closeWindows` | Close all windows (plugins, channel settings, tools) | global | F12 |
| `view.commandPalette` | Command palette: find and run any command, menu item, LYNX extra or setting | global | Ctrl+Shift+Y |
| `view.detailClip` | Clip-launch workflow: clip view | global | Ctrl+Alt+3 |
| `view.detailDevices` | Clip-launch workflow: device view | global | Ctrl+Alt+4 |
| `view.detailInfo` | Clip-launch workflow: show or hide the Info View | global | Shift+/ |
| `view.detailSwitch` | Clip-launch workflow: switch between clip view and device view | global | Shift+Tab |
| `view.detailToggle` | Clip-launch workflow: show or hide the detail view | global | Ctrl+Alt+L |
| `view.hotSwap` | Hot-swap: link the Browser to the selected device, instrument or sample (again: end) | global | Q |
| `view.midiSettings` | MIDI settings (press again to close) | global | F10 |
| `view.notes` | Show or hide the Notes window (project, track, insert, marker and clip notes) | global | - |
| `view.pluginDatabase` | Plugin database (in the Browser) | global | Shift+F8 |
| `view.pluginPicker` | Plugin picker: every generator and effect, the categories as tabs (press again to close) | global | F8 |
| `view.projectInfo` | Project info (press again to close) | global | F11 |
| `view.projectPicker` | Project picker: the patterns and channels (press again to close) | global | Ctrl+F8 |
| `view.sampleBrowser` | Sample browser (separate window) | global | - |
| `view.settings` | Settings (press again to close) | global | Ctrl+, |
| `view.tempoTapper` | Tempo tapper (tap the tempo) | global | Ctrl+F5 |
| `view.toolbar` | Show or hide the toolbar panels | global | Ctrl+F11 |
| `view.touchKeyboard` | Show or hide the Touch keyboard | global | Alt+F7 |
| `view.tracker` | Show or hide the Tracker (the pattern's notes as rows and channels) | global | Shift+F7 |
| `view.typingPiano` | Typing keyboard to piano on/off | global | Ctrl+T |

### `browser.*` — 24

Sample/preset browser: navigation, preview, collections.

| id | what it does | context | keys |
|---|---|---|---|
| `browser.clearCollections` | Remove the selected item from every collection | browser | 0 |
| `browser.closeFolder` | Close the folder (or go to the parent folder) | browser | Left |
| `browser.collapseAll` | Collapse structure (close every folder) | browser | Ctrl+Up |
| `browser.collection1` | Collection 1 (Starred): add or remove the selected item | browser | 1 |
| `browser.collection2` | Collection 2: add or remove the selected item | browser | 2 |
| `browser.collection3` | Collection 3: add or remove the selected item | browser | 3 |
| `browser.collection4` | Collection 4: add or remove the selected item | browser | 4 |
| `browser.collection5` | Collection 5: add or remove the selected item | browser | 5 |
| `browser.collection6` | Collection 6: add or remove the selected item | browser | 6 |
| `browser.collection7` | Collection 7: add or remove the selected item | browser | 7 |
| `browser.findNext` | Next search match | browser | F3 |
| `browser.findPrevious` | Previous search match | browser | F2, Shift+F3 |
| `browser.historyBack` | Previous location | browser | Backspace, Ctrl+[ |
| `browser.historyForward` | Next location | browser | Shift+Backspace, Ctrl+] |
| `browser.load` | Load the file into the selected channel | browser | Enter |
| `browser.next` | Next file (preview) | browser | Down |
| `browser.openFolder` | Open the folder | browser | Right |
| `browser.paste` | Paste files copied in the file manager into the selected folder | browser | Ctrl+V |
| `browser.previewLive` | Preview the selected file (Clip-launch layout) | browser | Shift+Enter |
| `browser.previous` | Previous file (preview) | browser | Up |
| `browser.rename` | Rename the selected plugin (Plugin database) | browser | - |
| `browser.search` | Search the Browser | global | Ctrl+F |
| `browser.swapNext` | Next file into the selected channel | browser | Shift+Down |
| `browser.swapPrevious` | Previous file into the selected channel | browser | Shift+Up |

### `layout.*` — 2

Layout styles and the track-only view.

| id | what it does | context | keys |
|---|---|---|---|
| `layout.convertTrackOnly` | Convert project to Track-only | playlist | - |
| `layout.trackOnly` | Track-only mode on/off | playlist | - |

### `options.*` — 1

Global option toggles.

| id | what it does | context | keys |
|---|---|---|---|
| `options.multilink` | Multilink to controllers on/off | global | Ctrl+J |

### `editing.*` — 1

Workflow-extra toggles.

| id | what it does | context | keys |
|---|---|---|---|
| `editing.tempTools` | Hold a tool key for a temporary tool on/off | playlist | - |

### `snap.*` — 1

Global snap switch.

| id | what it does | context | keys |
|---|---|---|---|
| `snap.toggle` | Snap on/off, from any window (the main snap) | global | - |

### `help.*` — 3

Help windows — GUI only.

| id | what it does | context | keys |
|---|---|---|---|
| `help.searchActions` | Search every LYNX action and run it | global | - |
| `help.shortcuts` | Shortcut sheet (press again to close) | global | F1 |
| `help.toolsGuide` | Tools guide: every window, tool, instrument and effect, with Show me | global | - |
