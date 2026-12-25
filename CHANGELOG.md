# Changelog

All notable changes to the QGIS AI Agent plugin are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
The short form of each entry is the `changelog=` field in `metadata.txt`, which
is what the QGIS Plugin Manager renders.

## [Unreleased]

## [2.3.0] - 2026-12-25

### Added

- Data sources can be browsed by country, theme and publisher, and a dataset's page says what it
  covers, its licence and its publisher before you load it.
- Skills: write how you do a task once, or import a file, and the AI agent follows it. Name a skill
  with @, or type / in an empty message.
- Examples run on your own layers: pick the layer, and the sentence lands in your chat.
- A Read-only mode: the AI agent answers questions and changes nothing.
- A permission card can be answered "For this chat". Deleting still asks every time.
- Copy a whole answer or one code block. A table pasted in a spreadsheet stays a table.
- The time a request was sent shows on hover and in the exported chat.
- A card left unanswered for a minute calls you a second time.
- When a coordinate shift is only approximate, the card says so and names the missing grid file.
- AI images: name a polygon layer (a lot, a flood extent, a field) and the edit stays inside it, on
  accounts where it is available.

### Changed

- While an image is made, the map stays as it is: the chat row shows the progress.
- Undo brings back a whole answer at once and says what it does not cover.
- The team card asks less before you can book a call with the TerraLab team.
- Statistics, layer lists, styles and layouts are faster on large layers.

### Removed

- The Earth Engine connection. Its sign-in failed too often; satellite images come from the other
  sources.

### Fixed

- QGIS stays responsive with very large rasters, slow map servers, network folders and long layer
  lists, above all on Windows.
- A map that runs out of time comes back as far as it was drawn.
- A layer whose file is gone is refused with its reason instead of exported empty.
- Saving an SQL layer or a joined layer over the file it reads keeps its rows; the file could end up
  empty.
- An analysis whose result would replace a file it reads is refused before anything is deleted, also
  when the layer is named only in a query, an expression, an extent or a step of a model.
- In a long address list, an address the service did not answer is asked again, and reads "not
  looked up" instead of "not found".
- On Windows, a result named after a word of its own filter can be written a second time.
- Two analyses that write to the same GeoPackage run one after the other. Together they could freeze
  QGIS for good.
- On Windows, edits saved in a CSV or GeoJSON layer while the AI agent reads or packs its file are kept.
  QGIS could say the save worked and keep the old rows.

## [2.2.0] - 2026-12-07

### Added

- AI images of an area, placed on the map: mark up the zone first, watch it fill in on the map, then
  keep the credit and licence of the imagery it was drawn from.
- Object detection over an area: the AI agent finds one kind of object and saves the results as a
  GeoPackage layer, with live progress and a refine step.
- On new Free and Pro accounts, dictation writes your words in the message box as you speak. Team
  accounts and accounts kept in Europe still get the text when you stop.
- Export this chat as a Markdown file and a Python script that replays its steps.
- A Contact us page in Settings for a bug, a question, a student request or a team demo.
- A Tools page in Settings that shows what the AI agent can do, with examples.
- One Personalization tab: memory is a switch, and Manage lists your saved notes. "Memory updated"
  shows under the answer that saved one.
- A question from the AI agent can show a picture of your project next to an option.
- A title, credits line or logo the AI agent puts on the map is a 'Map notes' layer: hide it or
  delete it from the Layers panel like any layer.
- When the AI agent changes the project CRS, the answer says so and offers a one-click Restore.

### Changed

- Every AI image and object detection asks first, at every level, and its card says that a picture of
  the area is sent.
- A Processing algorithm from another plugin asks before it runs, at every level.
- The AI agent only runs QGIS's own tools and a short list of plugins that were tested with it.
- Object detection has a monthly allowance in km², set by your plan. A zone that does not fit is
  refused before anything is sent.
- AI images are made by AI Agent itself, without driving the AI Edit plugin.
- Settings > Privacy says where your data is stored and how long chats are kept on your plan.
- Less leaves your computer: your home folder is shown as ~, your account name is never sent, and
  typing suggestions wait for a short pause.
- The right Processing algorithm is found more often.
- A file a code step overwrites can be undone instead of being refused.
- Faster data loading and search: remote data additions are 58% faster at p95 (44% faster on average),
  OpenStreetMap downloads are 39% faster at p95, open data searches are 56% faster at p95, dataset
  catalog searches are 43% faster at p95, and algorithm help answers in milliseconds instead of ~1 s.
- Faster undo and fewer project rewrites: quiescent GeoPackage undo copies and Windows rollbacks use
  fast sequential/atomic paths, unchanged files are kept without re-copying at the end of a run, and
  undo snapshots stay reusable across map pans on vector-tile, mesh, point-cloud, and web-service layers.
- Smoother styling, layout, and export workflows: single-band raster styling, print layout preparation,
  and streamed raster inputs prepare off the main thread; multi-layer visibility changes freeze the
  canvas once; raster exports and permanent layer saves use all CPU threads; and long streamed replies
  paint smoothly.

### Fixed

- After a run, the plugin no longer rewrites your project, and a failed undo never saves an empty
  project over your file.
- Your message shows as soon as you send it, and the next one comes back when you empty the box.
- OpenStreetMap data loads across the 180° line, and PMTiles extracts are sized correctly.
- Fewer freezes and crashes around layouts, 3D views, layers whose file is gone.
- Eliminated main-thread freezes when counting remote vector layers (previously up to ~2 min),
  inspecting remote extents or legend classes, and sampling VRT or remote rasters after Processing
  runs (previously 9 to 309 s).
- More reliable Processing and remote data calls: raster calculator extent conflicts are repaired
  automatically, stalled 0% tasks are detected instead of waiting out the full timeout, non-range
  servers and oversized PMTiles extracts fail fast with actionable advice, and large WMS services no
  longer truncate the layer list.
- Windows fixes in Settings: dropdowns close on a click, long names trim, windows fit the screen.
- Faster terrain, hydrology, spatial statistics, OpenStreetMap, GTFS and file merge tools, often
  several times faster on large inputs.

## [2.1.0] - 2026-12-01

### Added

- Maps styled with a cartographer's defaults: category colours, diverging colours for signed values,
  readable labels and framed print layouts.
- A live line while a long chat is compacted, then a divider where it happened.
- Wide tables in answers scroll sideways instead of squeezing their columns.
- A PostgreSQL read the database proves read-only runs with no card; every write keeps its card.
- ArcGIS sign-in is on by default, with one sign-in per ArcGIS Online organisation.
- A new mascot character, calmer motion and one consistent look across the panel.

### Changed

- Any change to a layer on a server (PostGIS, WFS-T and others) asks first, at every level.
- Passwords of layer sources and saved connections are hidden in every result, log and error.
- Voice, typing suggestions, reports and machine details wait for the privacy notice; Help improve
  starts off on Pro.
- The rating card keeps its reason chips and drops the free text.

### Fixed

- Fewer freezes: raster sampling, 3D tiles, select by location and print layouts run off the main
  thread.
- Fewer crashes in layouts, clipping, grids and missing layer files; crash reports carry more detail.
- Many tool fixes: Processing on Windows, WFS and WCS servers, PMTiles, zips, exports and field
  calculations on large layers.

## [2.0.4] - 2026-11-19

### Changed

- The plugin page and the support fallback list the previous contact addresses again.

## [2.0.3] - 2026-11-19

### Added

- A new Settings window: one General page with the interface language, Learn tutorials, a More AI
  plugins page, a keyboard shortcuts page and a plan card that fits your account.
- A Typing suggestions switch on the General page turns the grey suggestions in the message box off.
- Reset settings on the General page puts language, response style, suggestions and notifications back
  to their defaults.
- Word reports with headings, text, pictures and tables.
- Print layouts in every QGIS paper size (ANSI, Arch, Legal, B).
- Unsaved edits and memory layers come back after QGIS closes during a run.
- A sound and a badge when a run finishes, asks a question or waits for an approval, set in Settings.
- A quiet line says what is running after 30 s with nothing new.

### Changed

- The permission mode you pick is kept across a QGIS restart and a new chat.
- Folders open only through a card, and writes stay in the folders you gave.
- Removing a layer this chat added, or saving over the open project's own file, asks no card.
- Files of an unsaved project go to QGIS's default output folder.

### Fixed

- Many fixes in Processing, renders of large rasters and PDFs, DXF and GeoPackage exports,
  layouts, hydrology and CSV loading.
- A spent quota hides the message box instead of greying it.

## [2.0.2] - 2026-11-17

### Added

- Grey suggestions in the message box: Tab takes the whole suggestion, or word by word; they know
  the chat and the map.
- A pasted link, coordinate, geometry or long text becomes a card in the message box; drafts keep
  their chips, cards and attachments, and the box shows the selection the AI agent sees.
- An @ menu to pick layers and data sources, each source with its logo.
- A layer clicked in the chat flashes on the map without moving the view; delete cards preview
  what goes in red on the map.
- After a crash, a card asks what you were doing, and the next report carries the details needed
  to fix it.
- "Did this do what you wanted?" can show beside the thumbs at the end of a run.
- A folded line under the answer says which coordinate transformation QGIS used.

### Changed

- One "Help improve AI Agent" switch and a shorter first-run notice.
- A large WCS area is downloaded in pieces; a WMS or ArcGIS layer the plugin could not reach is
  tried again through QGIS's own network settings.
- Esc twice stops a run; the chat, the header and Settings work with screen readers.

### Fixed

- Many crashes and freezes: layers whose file is gone, attribute tables open during a change,
  layout pages drawn in a separate QGIS, 3D views on drivers that cannot run them, GDAL 3.6.
- Changing the project CRS no longer opens the Select Transformation dialog.
- A trial refused for a declined card says so, with one button to try another card.

## [2.0.1] - 2026-11-13

### Fixed

- The plugin page shows a sharp 512 px logo, and the update and About cards draw the mark at
  full resolution instead of an enlarged 64 px icon.
- A download handed back after more than 60 s keeps its licence and year.

## [2.0.0] - 2026-11-12

### Added

- Voice dictation in the message box: press, speak, and the words land in the box. The first use
  shows a short notice of what happens to the voice, with a link to the privacy policy.
- A live AI agent mascot: on the home, in the header once a chat starts and on the sign-in card.
  It reacts to steps, cards and dictation, can be carried and thrown, and can be turned off in
  Settings. The toolbar, menu and Plugin Manager icons are the mascot too.
- A Memory page on every plan, to see, edit and clear what the AI agent keeps for a project.

### Changed

- Effort is picked on a slider and starts at Low on every chat; the permission and effort menus
  are calmer and open from the box.
- Pro and trial offers are one bubble, one offer per screen; the sign-in card is centred, with a
  larger free-account button.
- The empty panel asks "How can I help?".
- An Arabic or Hebrew answer reads right to left; Chinese and Japanese cards use their own
  punctuation.

### Fixed

- Several WFS layers added together no longer close QGIS; a layout export written in a code step
  runs in a separate QGIS so the window keeps responding.
- A new 3D view aims at its real ground and content and builds its point cloud once.
- Stop, sign-out mid-run, a dropped connection and a server restart no longer lose or repeat a
  step or a queued message; Undo keeps a file you saved by hand meanwhile.
- A spent monthly allowance opens again by itself at the new period.
- Code copied from a step runs as pasted in the QGIS Python console.

## [1.9.5] - 2026-11-10

### Added

- An opened step links to the QGIS window where its work can be checked; joins and zonal
  statistics open their Processing dialog, and 3D calls open on what they did.
- A removed row of the queue offers Undo; Ctrl+Enter sends a feedback.
- An example's files show under its prompt, and Try in chat attaches them. A dataset with a
  thumbnail shows it on its source page and in the search results.
- The header buttons, the + and the two chips are reached with Tab; the permissions sheet takes
  the arrow keys.

### Changed

- Question cards show their choices as tiles, the chosen one in the accent tint, with
  Recommended as a chip on the label's line and the card's progress as bars.
- An opened step is one card: what came back first, the chosen settings before QGIS's defaults,
  a layer's QGIS icon, a colour's swatch, a failure as a tinted note and sources that open.
- Data sources by country sort by continent, then country, then kind of publisher; a source that
  covers several countries sits above them.
- After the first good run, a panel you closed opens once more.
- On Windows the sign-in key is sealed for your Windows user and never kept in QGIS's
  authentication database.
- Small targets take 24 px, card buttons show a keyboard focus ring, and placeholders and
  warnings read clearly in both themes.

### Fixed

- Undo returns a file an earlier run made and a later run replaced, says so when QGIS was killed
  mid-restore, and changes nothing when a file is held or read-only.
- Two QGIS windows of one user keep their own drafts, answers, messages and sessions.
- Fewer freezes: behind a silent proxy (PAC) host, when Windows asks which app opens a link, while
  a 3D view loads, and on GDAL's lookups of another install's projection database.
- A run cut by a plugin update or disable says so, instead of saying QGIS closed.
- More files load: a CSV in a folder with an accent on QGIS 3.28, a shapefile with a wrong
  encoding, a ZIP holding a point cloud or an .xyz grid, a folder of shapefiles in several code
  pages, TMS basemaps with {-y}.
- The chat signs in through a proxy that uses the Windows session, and GDAL trusts the Windows
  certificate store.
- Closing QGIS no longer stops on "Active Tasks" for the plugin's own requests, and "More from
  TerraLab" no longer closes QGIS.

## [1.9.4] - 2026-11-06

### Added

- A data source's page has a "Use in chat" button that puts only that source's mention in the
  message box, so you type your own task next to it.
- Project memory: the AI agent keeps notes per project, which Settings can show or clear (Clear
  asks first). An unsaved project or a lost connection now says why instead of a greyed button.
- A pasted private or signed link reads as one lock chip in your message: its signature stays on
  this computer.

### Changed

- Thumbs under an answer toggle: click the same thumb again to take it back, or the other to
  switch. The feedback form is a framed card with quick reasons for a thumbs down.
- Each kind of tool in the step list wears its own colour, so consecutive steps no longer look
  alike.
- No more hover boxes over sources, links, layer names and steps in the chat; icon buttons keep
  their names.
- A data source reached through a map service (WFS, WMS) links to its site's home page rather
  than the raw service address.

### Removed

- The proactive triggers setting (watched folder and schedules).

### Fixed

- After a crash QGIS reopens the chat it died under, with Retry, and a Windows shutdown is no
  longer reported as a crash.
- Fewer freezes before code runs in large projects; save asks before writing over your project
  file.

## [1.9.3] - 2026-10-29

### Added

- A thumb up or down under every finished answer: one vote per answer, kept with the chat, with an
  optional "Tell us more" that says the conversation and recent logs go with it.
- Send feedback replaces Report a problem: one dialog from the home footer, Settings and error
  cards.
- The map glides to where the AI agent works, never zooms in on its own, and gives the view back.
- A quiet "Make a report" suggestion under an analysis answer fills the message box, never sends.
- "+N more" under a result list opens the rest, "Show less" folds it; search results and pages
  read open their site on click.
- A first look at a file reads point clouds, CAD tables, folder members, tile containers and NetCDF
  time.

### Changed

- A slow load hands back to the AI agent after 60 seconds, its row names the host it waits on, and
  a layer that arrives later is still credited, licensed and stacked like the others.
- One HTML report file per title in a conversation: a new version replaces the old one.
- Fewer permission cards in Balanced and fewer obvious questions.
- The Pro offer card shows from three free tasks left and can be closed.

### Fixed

- Saving with Ctrl+S or by the AI agent writes its layers without freezing QGIS, and the
  "not saved to disk" bar goes once they are written.
- No more QGIS freezes reading a large project's layers, counting DXF or KML features, on the first
  temporary file, or checking a GeoPackage on a network drive.
- QGIS saves and quits when its temporary folder was deleted, and never saves emptier label
  positions or styles.
- Undo brings back features a request deleted, files Windows held for a moment, and asks no
  transformation or edit question it does not need; a failed restore says why.
- A run no longer opens the Layout Designer by itself.
- A code card decision no longer fails on an offline network share; a report rewritten under
  OneDrive leaves one file.
- A GeoPackage or MBTiles of raster tiles loads as a raster; odd LAS headers no longer stop a
  first look.

## [1.9.2] - 2026-10-27

### Added

- Before loading a local file, the AI agent reads its layers, fields, extent, encoding and raster
  bands; every raster description states its nodata value and what each band holds.
- In Balanced, code that only adds layers and new data files runs without a permission card.
- New memory layers made during a run are written to disk at its end, without blocking QGIS.

### Changed

- The panel opens faster the first time: Processing tool descriptions are kept on disk.
- A WFS layer with an area or a filter loads without first counting the whole layer.
- A PDF map render is drawn at the size it is looked at.

### Fixed

- Shapefiles whose DBF declares no code page, or whose code page QGIS overrides, read correctly.
- A zip whose datasets sit in zips inside it loads; .txt and .tsv tables stay tables; GRIB files
  load as rasters; tables load without a CRS warning.
- netCDF, HDF4 and .xls files open from Windows folders with non-ANSI names.
- Behind a company proxy or with a certificate added to QGIS, GDAL downloads now go through.
- A STAC raster on a server that ignores ranged requests is downloaded instead of refused.
- Code that clears a print layout no longer closes QGIS; non-UTF-8 files open in the Windows code
  page.
- Natural regions and parks are found before a street with the same name; a bare "station" is the
  town's railway station.

## [1.9.1] - 2026-10-24

### Added

- A running call's row says what it is doing on a second line, counts its seconds and shows its
  download; a long map draw during a run says Drawing the map.
- The trial buttons in Settings and on the plan wall open a secure checkout, and a capped trial can
  start its plan at once.
- An answered round of questions shows each question above its answer.

### Changed

- Place search without a map view finds towns, streets and kinds of place, in local names for
  non-Latin queries.
- The panel connects faster on its first open and its first Send.

### Fixed

- Field statistics, styles by class, field calculator writes and GeoPackage listings no longer
  freeze or lock QGIS; a project opened from a network share no longer freezes the first read.
- Code runs that only read or write files run outside QGIS, and no longer ask every web layer its
  feature count.
- A basemap added to an empty project keeps the chosen CRS, and degrees given to a metre layer are
  refused with the reason.
- Tighter checks on expressions, file paths and remote addresses that code from the agent uses.

## [1.9.0] - 2026-10-20

### Added

- The panel, the Examples library and the data-source pages speak Vietnamese, Arabic, Russian,
  Ukrainian, Turkish and Korean, and the server's status lines follow.
- Examples and Data sources open as two windows: a searchable home, sections by country and region,
  a page per source with its examples and datasets, and a Data sources pill under the chat box.
- `set_layer_style` can use a symbol from the style library, an SVG or image marker, or a marker
  shape on every class. Geocoding retries a missed address in looser forms and flags it approximate.
- A run that ends without a result says what happened, whether the project changed and what to do,
  in the user's language. The 7-day Pro trial is offered from the panel, with a company invoice route.

### Changed

- The history says what each request changed and lives as long as its chat. Undo never empties a
  project it cannot read back, never writes an older copy over a file edited by hand, and frees
  Windows' hold on a removed layer's file.
- Each tool result names the object it opened, and a loaded layer carries its licence and attribution.

### Fixed

- The first Send in a large project, and the first read on a network share, no longer freeze QGIS.
- On Windows the panel follows the logical DPI and draws Segoe UI with each script's own face, and
  GRASS writes its output for a user with an accented name.
- Remote data: boxes read once on the call's clock, ten catalog hosts with incomplete TLS chains
  load, NetCDF variables and zipped text tables load, and older GDAL builds no longer fail on zips
  and previews.
- A CRS change no longer waits on the Select Transformation dialog, and layout legends filtered by
  their map are recomputed before each export.

## [1.8.1] - 2026-10-16

### Added

- A Pro card shows in the panel when the plan turns Pro, with the monthly tasks or the trial's end
  date.

### Fixed

- A free account lands on an effort level it can run after sign-in.
- The plugins.qgis.org Qt6 check passes: the 3D terrain warp and the processing number checks read
  their QGIS enums by name, on QGIS 3 and QGIS 4 alike.

## [1.8.0] - 2026-10-16

### Added

- 3D views: `set_layer_elevation` gives points and lines a 3D symbol in their 2D colours, and
  `configure_3d_map_view` works on QGIS 3.36 to 3.41, can look from under the ground, hide the
  terrain once the view has loaded, and set the camera height over boreholes.
- Long steps show the time left and the size downloaded; background jobs stay on their line until
  they end, and web rows name the site they read.
- Every layer the agent adds carries a source record: the layer chip shows its source line and a
  layout gets a Sources block. Results last on any project save, and working layers are grouped.
- A message typed in the chat box answers the waiting question card. Installs wait for the plugin
  to finish installing before the run carries on.
- The server's fixed run endings (stopped, cut off, too many requests) show in the user's language.

### Changed

- Paid accounts and the 7-day trial start on the Low level; Medium and High stay one slider move
  away. The allowance in the panel counts tasks, in every language of the plugin.
- Code the agent runs shows a card only for what Undo cannot take back and for the user's own
  layers. Its snippets behave like the QGIS Python console.
- Layout exports add no furniture or credit line of their own and name the credits no label
  carries.
- The "Left in your project" card under answers is gone.
- Commands no run used in 30 days are removed from the plugin.

### Fixed

- A reopened project whose 3D view uses a DEM in another CRS than the project's finishes loading
  and closes without closing QGIS; a large DEM without overviews loads in under a second.
- An ArcGIS layer that does not open, or a layer whose source is gone, no longer closes QGIS.
- Spanish streets, towns and postcodes found through CartoCiudad land at their real place.
- Saving a project into a GeoPackage lists its tables without freezing QGIS; a shared project
  offline keeps its run history.
- Links with non-ASCII characters open, DWG files GDAL cannot read are named as such, and the
  TerraLab exports folder is always one a file can be written in.
- The map keeps the user's view when an undo changes the project CRS.

## [1.7.1] - 2026-10-11

### Changed

- Permission cards offer two buttons, Allow and Deny. The run-wide and project-wide grants are gone
  from the cards; Autopilot is where a user stops being asked. Grants saved by earlier versions
  still apply.
- When the agent looks at the QGIS window with a 3D view open, each 3D view is drawn from its own
  scene, so the agent no longer reports a working 3D view as blank.
- Connecting is quicker: the plugin tries every server address at once, falls back to the last one
  that worked when name lookup fails, and keeps web connections open so a later request takes one
  round trip instead of three.
- When the server lacks the plugin's session details it asks for them on the open connection
  instead of closing it and connecting again.
- Place searches send their follow-up lookups together and are often answered on the server,
  saving one to five seconds outside Europe.

### Fixed

- Code the agent runs asks first before unpickling data, and a Python formula given to a processing
  tool shows the code card. A report's own code cannot send its data to an unknown site.
- File reads stay inside the resolved project and attachment folders; XML datasets have their
  sources checked before they open.
- Editing a KMZ in place is refused, since saving it would empty the file. A project whose Area of
  interest is a file-backed layer never empties that file.
- Sign-in reads the activation key AI Edit stored on Windows. Result rows with a cached site logo
  display again, and the Pro price groups its thousands.
- The Word layer report leaves out passwords from a layer's source; PDFs read from the web share
  one size budget.

## [1.7.0] - 2026-10-10

### Added

- Question cards: when the agent needs a choice, it asks one question at a time. Pick an option
  (the recommended one is tagged), tick several where it says so, or write your own answer. Skip
  leaves a question open, and every answer goes together when you press Send.
- Answers can carry clean tables, key figures, bar charts, callouts and step lists, drawn as
  native widgets. Plain tables lose their grid lines and align numbers on the right.
- Memory notes are saved at once and shown as "Added to memory" with an Undo link. A note that is
  a setting (units, reply language, layer names) changes that setting. Settings can switch this
  off and delete all notes.
- Data sources sit on one page in the example library: the six most used first, then every
  category. Each source page shows its logo, a short description with Show more, its website and
  its licence and terms.
- Before a paid AI Segmentation or AI Edit run, the area it will cover is drawn on the map as the
  shared Area of interest layer, with its size on the card. After the result, a card lets you keep
  it, open the tool's panel or adjust it.

### Changed

- Permission cards ask in plain words, with the web address behind Show the address. A card says
  when data comes from a site outside the sources the agent knows.
- Search results and sources in a run's steps show the provider's logo.
- The report button under answers is gone: the agent makes a report when you ask for one.
- Run clocks leave out the time a card waits for your answer.
- On paid plans the switch that lets us read a chat to fix a bug can be turned on or off.

### Fixed

- A Processing algorithm run from code no longer freezes QGIS: the window answers, Stop ends it,
  and removing its layer during the run is safe.
- Pro chats keep their context after a QGIS restart or a server update.
- WMS layers keep their date and dimensions; heavy WFS layers fall back to the view's box; a
  feature link behind a redirect loads as WFS; zipped files are read by member; a file with no
  CRS takes the one asked for.
- WMTS tile sets, ArcGIS layers without a known CRS and relative paths in code work.
- The free-run limit says when other accounts on this computer used the free runs, with a
  contact address.

## [1.6.0] - 2026-10-08

### Added

- A safer sign-in: QGIS keeps a secret of its own, and your key goes only to the QGIS that started
  the sign-in. If the browser cannot hand it back, the card asks for the 6-character code shown in
  the browser. Several wrong codes close the sign-in. An older website flow still works as before.
- Over 60 new open data sources the agent can load for free, among them land cover, snow, surface
  temperature and climate series, Copernicus Land Monitoring products, flood and disaster layers,
  US national layers and historical Swiss maps, with each licence read on the provider's page.
  The agent also finds more public data portals and catalogues by name.
- After a code step, the agent says what really changed in the project, and whether a new layer is
  visible and in view.

### Changed

- QGIS stays responsive while a raster read over the network is opened and computed.
- QGIS starts faster: the plugin reuses what it already downloaded instead of fetching it again.
- Attribute reads ask only for the columns they need, so counts and queries on large layers return
  sooner.
- When a layer name has no exact match in a web service, the agent lists every close name.

### Fixed

- A menu or plugin action that opens a dialog answers as soon as the dialog is up, instead of
  waiting until you close it.
- WFS 1.1.0 layers, folders of files, zipped rasters, OGC API boxes and very large service
  documents load correctly.
- Watersheds over a small area keep the elevation model's detail; statistics grouped by an
  expression work; a distance in projected units runs and says its length on the ground.
- A layer that code removes and puts back keeps its data; a file the agent wrote reads back.
- Overture clips to a layer of many polygons, and long remote downloads answer with what they
  found instead of timing out.
- If QGIS is closed during a freeze, the next start reports what held it so we can fix it.

## [1.5.7] - 2026-10-07

### Added

- When the site offers the 7-day Pro trial, the panel says so: the run limit card, the low-runs line and the header button read "Try Pro free for 7 days" with "No commitment, cancel in one click", and open the pricing page, which states the price and the date. Without the offer nothing changes.
- Settings has a History retention row: how long your run records stay on our servers, for every
  TerraLab plugin, from no copies (0 days) to one year or until you delete them. Your chats stay on
  this computer.
- The example library has a real before and after slider, arrow keys and Escape, Ctrl+F, and a
  message when a search finds nothing. Data source categories nest in the left rail.
- The effort chip opens during a run; the new level applies from your next message.
- Your unsent message is kept for each chat, even after QGIS closes.

### Changed

- Files a run writes show as compact rows with a coloured badge per file type; the other files it
  wrote fold under them as working files.
- "Allow for this run" on a code card also covers later scripts that use the same libraries.
  Removing layers or features still asks.
- Working layers of a finished run are grouped on their own, with no card in the chat.
- A link whose text hides its address shows the address and asks before opening.

### Fixed

- QGIS no longer freezes while the agent saves a restore point before running its code. Code that cannot overwrite a file no longer copies every file of the project first, the copies other code needs are made in the background, and the restore point no longer asks the disk about every layer. On a 228-layer project read from a slow network disk, the first piece of code froze QGIS 90 s and now 1.7 s, each later one 6.2 s and now 0.9 s.
- When the agent's code is stopped to ask your permission, QGIS no longer freezes while the project is put back: only the layers the code changed are restored, the others stay as they are. On a project of 113 layers the pause went from 7.5 s to under 1 s; a customer's Windows project of about 120 layers had frozen 3 minutes each time.
- 3D views take the 2D style's colours and the layer's elevation on QGIS 3.28 to 4.1, also in a
  reopened project.
- A named place loads inside its outline instead of a square around it.
- Code that froze QGIS for minutes now runs where Stop can end it, and `import scipy` and `osgeo`
  work in code on Windows.
- The panel reopens where you left it, tabbed or moved, and a closed panel costs nothing at QGIS
  start.

## [1.5.6] - 2026-10-03

### Added

- Undo changes and Redo changes under each answer put the map back to how it was before or after
  that request, with a Map history sheet listing every version kept. A confirmation appears only
  when the undo would lose something (your own edits, a file the run wrote, a later request).
- The memory note the agent proposes at the end of a run is a card you add or decline. A declined
  note is not proposed again for the next 3 conversations.
- Settings has a Memory section: a switch, the saved notes, and a field to add your own.
- Example library tiles show their category, the category rail folds, and tile notes run to two
  lines.

### Changed

- TerraLab's own open data reads as "TerraLab Open Data" with the TerraLab logo in the chat and
  the sources sheet, one card per source.
- GIS data links and the Open button on file cards load the layer in this QGIS, matched by its
  file path.
- Report a problem shows our address with a Copy email address button instead of opening a mail
  app.
- The attach menu says "Add files from your computer".
- Dates follow each language's own day and month order.
- A step the agent retried and got right reads as a success; the failed tries stay behind a small
  link.
- OpenStreetMap themes name OpenStreetMap as their source.
- Making layers permanent, writing an HTML report, saving a 3D view and packaging a project run
  without an approval card; a step that deletes data still asks.
- Nominatim, OpenStreetMap routing and the public Overpass servers are always asked at their
  published rate limit, so they keep answering.
- An empty Examples page says so instead of staying blank.

### Fixed

- QGIS no longer freezes for about 27 s while a large Overture or OSM building layer finishes
  loading; the longest pause is now about a third of a second.
- No more pause at the start of a run while the undo history tidies up.
- A restored memory layer is no longer mistaken for a manual edit when its feature ids moved.
- A link ends at Chinese or Japanese punctuation instead of swallowing it.
- A Processing input or result file served by a host that ignores range requests loads again.
- A QGIS proxy that cannot be reached is named as the cause within a minute.
- The Area of interest keeps its shapes when the project is saved and reopened.

## [1.5.5] - 2026-10-02

### Added

- A remote raster (Cloud Optimized GeoTIFF, STAC asset or raster web address) can load only the box
  you need, saved as a local GeoTIFF, instead of the whole file followed by a clip.
- Print layouts: labels, maps and legends take a frame, a background colour and a font colour or
  family, when added and later on an item already on the sheet.
- Categorized styles take each value's own colour, legend label and size or width.
- Layer statistics can be grouped, filtered and measured, and raster value ranges counted.
- Layer groups can be folded or unfolded.
- A WFS layer can be copied with a filter the service applies, so the copy holds only the matches.
- Each source under an answer shows its licence, access, scene dates and resolution behind a
  chevron, with a button to copy the credits.

### Changed

- Maps render in one pass: about twice as fast with a basemap (an OpenStreetMap basemap and two
  layers went from 7.2 s to 2.8 s).
- Band statistics of a raster read over the network are sampled in the background: about 5 times
  faster, and QGIS no longer freezes while they are computed.
- Large layers, WFS and OGC API layers, style changes and GeoPackage exports are read off the main
  thread, so QGIS stays responsive.
- On a slow or unstable connection the panel connects about 3 times faster and comes back from a
  drop in a few seconds instead of about 27.
- The 11 translations are reworded to read naturally and use QGIS's own terms; the shared zone
  layer is named "Area of interest" in the user's language.
- The chat no longer shows a "QGIS stopped responding" line.
- The sign-in card no longer shows a 4-character match code.
- Web layers the agent adds cannot reach this computer or the local network unless you typed
  the address.
- The chat is plainer: an allowed card leaves nothing behind and a denied one a single line, code
  cards say in words what the code does, and answers no longer carry thumbs or a copy button.
- Local files, Processing results, WMS and WMTS layers and layout exports are built off the main
  thread, so QGIS keeps responding while they load or render.
- Settings open on Connectors; Billing is folded into Account with a Manage plan button.
- Dates, months and status lines follow the panel's language.

### Fixed

- A result download cut mid-way resumes from the byte it reached instead of failing.
- OpenStreetMap areas split across map tiles come back as one feature each (Slovenia: 212
  municipalities, not 234 or 258), and coastal areas selected by an outline are kept whole.
- WMS, WMTS and WCS layers whose name holds a colon load.
- An OpenStreetMap download with lines and polygons no longer reports an error after adding its
  layers.
- Colours written with transparency (#rrggbbaa) read the same way everywhere.
- Graduated and categorized line styles keep their class colours.
- A code step QGIS stops to ask permission for no longer reloads the project when it had changed
  nothing: on a project of 255 layers the window was blocked for 18 to 37 s each time.
- Stop ends a large KML split, an identify on an ArcGIS layer or a run with the link down within
  a second.
- Styling or measuring a layer added in the same step finds it instead of answering that the layer
  does not exist.
- A request that only builds a print layout gets its own Undo, and Undo on an earlier request warns
  that it also removes that layout instead of dropping it silently.
- The shared Area of interest keeps its shape when the project is saved and reopened.
- With a QGIS proxy that cannot be reached, the panel says so within about 45 s instead of asking
  you to sign out and in again.
- Processing on a raster web address whose server cannot send part of a file works again.

## [1.5.3] - 2026-09-28

### Changed

- "Allow for this run" covers only code the plugin can check before it runs; other code keeps its own
  card every time. A message typed during the run asks again.
- Refusing a card for code stopped mid-run discards the edits that code started, and keeps the edits
  that were already open.
- The new messages of 1.5.1 are translated in the 11 languages.

## [1.5.2] - 2026-09-28

The content of 1.5.1, which the QGIS plugin repository never published.

## [1.5.1] - 2026-09-28

### Added

- "Update now" installs the new version in one click and reloads the plugin, with no QGIS restart.
  The update offer shows when the panel opens, and "Later" holds until QGIS restarts.
- Code cards in Balanced mode offer "Allow for this run": the run's later snippets that read or
  write run without a card. Deleting data still asks, and the next run asks again.
- When the server cannot be reached for about a minute, the panel says why: the network cause
  (name resolution, proxy, certificate) or that the server is not answering.

### Changed

- HTML reports load nothing from unknown sites and embed only pictures inside the allowed folders.
- Autopilot asks before a tool sends data to an address nobody but the agent wrote.
- A zipped raster download opens the tile you name in one step.

### Fixed

- Updating the plugin no longer stops on an empty "Plugin dependencies" window.

## [1.5.0] - 2026-09-28

### Added

- Messages typed while the agent works wait in a queue above the message box. A text message
  reaches the running task at its next step; each queued row can be sent now or removed.
- Edit your last message: its attachments come back, and the turn it replaces leaves the chat.
  A failed run offers Undo and retry.
- Every layer the agent adds records where it came from in its metadata: the source, its licence
  and credit, the tool and inputs that made it. Secrets and expiring links are left out.
- QGIS calls you back when a run finishes, stops, or waits for your answer, and each answer has a
  Copy button.
- A thumbs down asks what went wrong, optionally: three choices and a free line.

### Changed

- A stopped or failed run keeps its Undo, and the layers a call added are never taken back out of
  the project on their own.
- Fewer approval cards: code that only reads asks less, and a Processing output written to a new
  file no longer asks.
- The panel says what the run is doing between steps, and the agent's error messages state facts.
- Hosted basemaps are named after their data (OpenStreetMap Light and Dark, Sentinel-2 2021).
- Signing in brings QGIS back to the front on macOS 14 and later.

### Fixed

- A crash in QGIS 3.44 during a long land-cover run.
- QGIS no longer freezes while account details load, while listing a web layer's field values or
  while identifying features on a WMS layer.
- A project with its own layer drawing order shows the run's layers where they belong.
- A CSV or VRT inside a zip loads, and a headerless CSV keeps its first record.

## [1.4.1] - 2026-09-24

### Changed

- A load is never refused or questioned for its number of features: a table, a file or a city's
  buildings go into the project on the first call, whatever their size, and a download of any size
  is written to disk instead of refused past 100 MB. Only data QGIS would have to hold in memory
  (points read from JSON, an ArcGIS service) keeps a ceiling, set from what this computer can hold.
- Fewer approval cards for code that only reads: checking a value's type or reading a named
  attribute no longer asks.
- Clipping Overture data to a country or city finds the boundary faster.

### Fixed

- A raster style with a typed minimum and maximum keeps that range instead of being refused.
- Paris open data searches work again, on the city's new portal address.
- Planetary Computer imagery loads with one signed access for all its files.

## [1.4.0] - 2026-09-23

### Added

- Any file up to 200 MB can be attached to a message: PDF, Word, PowerPoint, Excel, text, Markdown,
  HTML or XML. The panel previews it and the agent reads it.
- A run can end with a self-contained HTML report the user keeps, and the files a run produced show
  as cards under its answer, each opening with one click.
- The Examples library: 46 guided examples with pictures. An example whose data is not in the
  project asks one question with fixed choices, then runs its steps. Data sources have their own
  page inside the library, one picture card per connector.
- The agent can look at what it delivered (a map, a print layout page, a file on disk) before it
  answers, without opening a second project.
- A free account sees how many free runs are left under the message box, with one click to Pro.
- Styles classify by a QGIS expression, take fixed class limits, reverse ramps and draw features
  with no value; layout maps take their own CRS and layers and leave the project's view alone.

### Changed

- Fewer approval cards. Autopilot runs Python code without asking, calls that wait together share
  one card with one Allow or Deny, reading a public web page needs no card, and a code card says in
  plain words what the code does, with the Python behind one link.
- The plan is its own card above the work it pilots and says how far it got; the activity block
  keeps each call on one short line while the agent works.
- Going back shows one row per request with Undo or Put back. Unsaved edits are saved before a
  restore and kept under "Your own changes", and a code rollback never throws away an unsaved edit.
- The message box grows to 40% of the panel's height; chat history shows on an empty chat only.
- The first start after an install or an update is about a third faster, and long chats paint and
  resize faster.
- The agent reads and writes only inside the project, its attachments and the TerraLab exports
  folder; it no longer lists the user's other folders.

### Fixed

- Deleting a chat deletes its file, its undo index and its snapshots.
- On Windows, panel labels and buttons are no longer cut; saves reach the user's own folders on
  OneDrive or a server share; deep project folders, GeoPackage tables and Excel CSVs with accents
  work; and a file held by another program gets a clear next step.
- Vector basemaps (OpenFreeMap Positron, Liberty, Dark) draw their streets on QGIS 3.44.
- A large raster no longer freezes QGIS while a layout page draws, and a 300 dpi print keeps its
  300 dpi.
- A large ArcGIS feature service the user agreed to load is loaded: the yes (or a request for the
  whole area) now reaches it, where it was refused again with the same count.
- An OpenStreetMap query always stays inside the area of the call, so a query written without the
  area no longer searches the whole world for minutes; a slow query no longer marks the
  OpenStreetMap server as down for the next five minutes.
- When the OpenStreetMap server refuses a query, the agent reads the server's own reason (the line
  and the mistake) instead of a bare "HTTP 400".
- The agent can move a whole layer group up or down the Layers panel, with every layer in it.

## [1.3.2] - 2026-09-21

### Added

- The agent can run SQL in the database behind a saved connection (a PostGIS query, an update, a new
  index) after showing the statement for approval; rows stop at 1,000 and layers from that
  connection reload so a change shows on the map.

### Changed

- A short connection drop (under 15 seconds, for example while the service restarts) no longer
  shows a warning: Send waits with its arrow and the run keeps going. The plugin reconnects at
  once when the service says it is restarting.
- A filtered OpenStreetMap or Overture download fetches only the matching features, so large
  areas that used to fail as too big now load.
- City districts and other boundaries from OpenStreetMap load as polygons, clipped to the place
  asked for, without the neighbouring areas.
- The area of a fetched box is reported as the box's area, so the agent no longer quotes it as
  the area of the features.
- A CSV with no stated CRS is placed from where its points land, and a layer with a wrong CRS
  can be relabelled in one step.

### Fixed

- Hosted map tiles that QGIS's own reader could not reach behind a proxy load through the
  plugin's connection.
- Reading an ArcGIS, WFS or OGC API feature service no longer freezes QGIS while features
  arrive, including from Python the agent runs.
- Raster statistics give the true minimum and maximum of a local raster, not a sample's.
- The raster calculator computes the area asked for instead of a whole satellite tile.
- An ArcGIS item's REST address opens as the item.

## [1.3.1] - 2026-09-21

### Added

- Undo from the chat takes back an edit already saved to its file, the same way as the Undo
  arrow in the panel.
- An approval card for a Processing run or a GeoPackage save says what happens on disk: the file
  created or replaced, and whether the input is overwritten or only read.

### Changed

- Python code the agent runs asks for approval only when it changes files or the project: a
  snippet that only reads runs without a card (about 1 card in 17 code requests instead of 11).
  A snippet that writes, deletes or edits still shows its own card.
- Python run by the agent can now open zip archives, find files with wildcards, make a
  scratch folder and use `pathlib` paths. Every path still passes the same file check, and
  the permission card still asks before any code runs.
- Point labels take the Cartographic placement by default, and labels gain priority, drawing
  order, obstacle, capitalization, letter spacing, opacity and repeat distance, so a map can
  put town names in front and let region and relief names sit back.
- A processing chain the agent built can be saved as a Graphical Modeler model and opened in
  the Model Designer, laid out top to bottom with inputs on top and each output beside its step.
  A saved model can ask for a point clicked on the map, an extent, the project's CRS and
  bounded numbers with a help line each, and frames its parts in coloured boxes.
- Several layers reprojected in one batch come out named after their source and CRS
  (`roads_28992`) instead of "Reprojected", or after a pattern the agent gives; a table
  written into a GeoPackage is named after the table, not the file.
- A finished project can be packaged as one GeoPackage: every layer as a table, small rasters
  inside, each style as the table's default and the project itself, so the file opens styled
  from the Browser on another computer. Web layers keep their address and large rasters go in
  a folder beside it.

### Fixed

- A clip to a country, a region or a city keeps only the areas inside it: a neighbour that
  shares a border (Loreto and Amazonas around Brazil's states) is no longer kept.
- A WFS link without a layer name loads the layer it names, or lists the layers the service
  offers when there are several, instead of refusing.
- Nothing in the chat is wider than the panel: a long address, path or code word wraps inside
  its card. The address card is one sentence, with the full address behind Show the address.
- Python written for PyQt5 or PyQt6 runs on QGIS 4, which ships only one of them.
- Watershed outlets resolve to the exact point feature or coordinates given, and a basin that
  reaches the edge of the elevation model is cut where the data ends, with a warning.
- A watershed on a fine elevation model is computed at a coarser cell that fits instead of being
  refused, and the result states the cell size used.
- A download or a service the agent could not read says what the service answered, not only
  that it failed.
- An invalid geometry that stops a Processing run or a Python snippet is named as such, in any
  QGIS language, so the agent repairs the geometry instead of guessing at the cause.
- A layer id the agent writes with the layer's own spelling finds that exact layer, never a
  layer with the same name.
- A large Overture area that goes over the download size is fetched again in smaller pieces
  instead of failing, and says so when it is still too large.
- The highest and lowest values of a local raster are measured on every pixel, so a summit is
  no longer missed.
- An ArcGIS item's web address loads as the item it names.
- Removing a layer that the same run added no longer asks for approval; a layer that was in
  the project before still does.
- A scale bar in a print layout has two segments by default, so it fits beside the map.

## [1.3.0] - 2026-09-20

### Added

- Styling reaches the whole of QGIS: every renderer, symbol layer, effect and blend mode by
  name, sub-symbols, diagrams, label placement, raster classes and rating tables, point cloud
  and mesh styling, and conditional formatting in the attribute table.
- Print layouts and reports: legends curated entry by entry, `.qpt` templates, atlas at a fixed
  scale, coordinate grids, 3D map items, elevation profiles, nested reports and DOCX exports,
  and a preview that draws the project's layer order before printing.
- New ground: mesh and point cloud layers, 3D Tiles, 3D views with building extrusion, GTFS
  feeds, hot spots (Getis-Ord Gi*, local Moran's I), flow lines, animated maps as GIF or MP4,
  elevation models exported for Blender, SketchUp and 3D printing, and styles, models and
  scripts imported from QGIS Hub.
- Attribute forms, relations, snapping, temporal playback, canvas decorations, topology checks
  and Processing scripts are configured from the chat.
- One zone of interest shared with AI Edit and AI Segmentation: draw it once, every plugin
  works inside it.

### Changed

- A refusal about size now delivers the whole zone anyway: coarser pixels, tiled reads and
  background downloads instead of an empty result.
- An answer opens with the result rather than with the check that verified it, and a tool
  shows one card per answer instead of repeating the same question for each layer.
- Long tasks are allowed to finish: earlier turns are folded rather than cut off.

### Fixed

- The panel speaks the language QGIS is set to. A language stored by an earlier build no
  longer overrides it, and is removed at the next start.
- Watersheds, geocoded tables, merged folders, CAD and KML imports and CSV files keep their
  rows, encoding and coordinate system instead of losing them silently.
- A silent WMS server no longer freezes QGIS while a layer is built.

## [1.2.0] - 2026-09-18

### Added

- Undo history: step to any earlier point in a chat, see what each run changed, and go
  back without losing your own edits made since.
- Search filters connectors and examples as you type, and a data source card shows its
  licence and when it was last loaded.

### Changed

- The composer keeps an unsent message and resends it automatically once the connection
  to the agent service drops and comes back.
- Long conversations are compacted instead of cut off, and your own messages stay
  visible either way.

### Fixed

- A layer removed from the project no longer leaves stale references behind, and a 3D
  map view no longer crashes QGIS when its layer is removed.
- Georeferencing and layout extents keep the right coordinate system across canvas
  reprojections.
- All 11 translated locales are complete again: every interface string ships with its
  translation, none left in English.
- On Windows: long folder paths, CSV files saved by Excel, mapped network drives, OneDrive
  folders and `%VAR%` paths now work across loading, exports, downloads and undo.
- Layouts report a legend, scale bar or north arrow cut off by the page edge.

## [1.1.0] - 2026-09-15

### Added

- Charts: a histogram, bar, scatter or line chart of a layer's fields, saved as an image.
- Animation over time: a layer with a date, a year or a start and end field plays on the
  QGIS time controller, and the frames can be exported.
- Watersheds and streams traced from an elevation model in one step.
- Georeferencing: a scanned map or photo is placed from control points, with the error
  of each point reported.
- Typing @ in the message box lists the layers of your project.

### Changed

- Undo restores memory layers of any size, shapefiles, MapInfo tables and GeoPackages
  on a network share, and the history of a project survives a QGIS restart.
- When a step fails, the panel says why and what to try: a timeout, a dropped
  connection, a wrong coordinate system or a join that matched nothing.
- Searching for data works as well in French, German, Spanish, Italian or Portuguese
  as in English, and more datasets load from hosted copies instead of slow public services.
- Without the QuickMapServices plugin, the default basemap is a streets map that still
  loads when one of its tile servers is down.

### Fixed

- Chats are filed under the signed-in account, so a second person on the same computer
  does not see the first one's conversations.
- Signing in works when QGIS keeps its credentials behind a master password.
- On Windows, typing a letter with AltGr no longer triggers a plugin shortcut, and
  exports survive a file locked by an antivirus or OneDrive.
- The thumbs up and down under an answer show the vote you cast.

## [1.0.2] - 2026-09-12

### Added

- Your memory is a folder of Markdown files on your own computer. Open it from the
  settings, reword or delete a note there, and the next conversation follows it.

### Changed

- Satellite imagery arrives as a GeoTIFF file on your disk instead of several layers
  reading from a remote store, so a project with several scenes stays responsive.
- Only a file you would go looking for asks for your approval. A scratch result the
  run writes for itself no longer stops the work with a permission card.
- A tool that modifies the project reports what it actually left behind, measured in
  the project afterwards rather than taken from the tool's own account of itself.
- A basemap you did not ask for becomes a question instead of a silent addition.

### Fixed

- A vegetation index computed from Sentinel imagery reads the bands it needs, so it
  measures the ground rather than the clouds.
- A run in flight survives a reconnection: the panel replays how the run ended
  instead of reporting it as lost.
- Searching open data keeps working when one of the search services is unavailable.

## [1.0.1] - 2026-09-11

### Changed

- The panel follows a light QGIS theme: bubbles, cards, code blocks and buttons keep
  their shape and contrast.
- The history sheet opens at the height it needs, one readable line per group, and
  says when there is more below.

### Fixed

- Going back to an earlier step no longer holds the window, and keeps the
  conversation it restores.

## [1.0.0] - 2026-09-11

### Added

- First public release, after three months of daily use inside TerraLab on our own
  QGIS work.
- Hand it a task and it does the work: finds the data, runs the analysis, styles the
  map, builds the layout.
- You see every step before it runs, changes wait for your approval, and one click
  undoes anything it changed.
- Open data by theme and place: nearly 40 connectors, 300 datasets with their licence,
  30+ public portals, and Overture Maps for a bounding box.
- One conversation per project, and attach files, layers, selections or the map view
  to a message.

[Unreleased]: https://github.com/TerraLabAI/QGIS_AI-Agent/compare/v1.0.2...HEAD
[1.0.2]: https://github.com/TerraLabAI/QGIS_AI-Agent/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/TerraLabAI/QGIS_AI-Agent/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/TerraLabAI/QGIS_AI-Agent/releases/tag/v1.0.0
