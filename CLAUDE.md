# Smart Energy Manager – CLAUDE.md

## Projektmål (prioritetsordning)

1. **Negativt säljpris & nattcykel** – två delar:
   - *Morgon-urladdning*: använd Solcast-prognos och gårdagens förbrukning för att bedöma om vi ska ladda ur batteriet när säljpriset är som högst (typiskt tidig morgon).
   - *Kvällsfylling (sommar)*: när solen slutar producera ska batteriet innehålla tillräcklig energi för att täcka husförbrukningen tills solen nästa dag producerar tillräckligt för att täcka huset – och dessutom ha marginal att hinna ladda upp batteriet inför nästa solcykel. Behovet beräknas dynamiskt från förbrukningsprognos och Solcast-prognos för morgondagen, inte från en fast SOC-gräns.
2. **Maximera egenförbrukning** – solenergi ska i första hand användas i huset och lagras i batteri, inte exporteras i onödan.
3. **Maximera vinst vid export** – när el ändå levereras till nätet ska det ske när spotpriset är högt (sälj dyrt, undvik att sälja billigt).
4. **Köp nätenergi till lägsta möjliga pris** – när batteriet behöver laddas från nätet ska det ske under de billigaste timmarna/kvartarna.
5. **Förbrukningsprognos** – gårdagens faktiska förbrukning kombinerat med temperaturdata används för att prediktera dagens förbrukning och fatta bättre laddningsbeslut.

---

## Vad är detta?

Home Assistant custom integration (`custom_components/smart_energy_manager`) som styr energiflöden i hemmet baserat på spotpris (Nordpool), solproduktion (Solcast) och batteristatus. Projektet körs på en riktig HA-instans. De rena modulerna testas med `pytest` (`tests/`, körs utan HA), resten verifieras skarpt.

Tillhörande **SEM LM Bridge** (`C:\Users\Fredrik\Documents\sem_lm_bridge\bridge.py`) är ett separat Python-service på en VM med Ollama. Det publicerar laddningsbeslut via MQTT var 300:e sekund. Bridge-koden delas **inte** av detta repo och måste kopieras manuellt till VM:en efter ändringar.

---

## Repo-layout

```
custom_components/smart_energy_manager/
  coordinator.py        # DataUpdateCoordinator – hämtar state, bygger plan, kör controller, applicerar beslut
  energy_planner.py     # Plandatatyper – DayPlan/PlannedSlot (V-planeraren borttagen i B5.4.1)
  battery_care.py       # Ren logik – egen fulladdning före Sonnens underhållsladdning
  dp_planner.py         # Ren logik – planen för 48 h med dynamisk programmering, inkl. bilens nätladdning
  energy_controller.py  # Ren logik – EnergyState → ControlDecision; apply_battery_plan() skriver batteriet
  price_scheduler.py    # Nordpool-schemaläggning, headroom, negativt-pris-logik
  heat_planner.py       # Rena funktioner för värmepump/varmvatten (steg 7)
  savings_tracker.py    # Daglig besparing mot hus utan batteri
  solar_snow.py         # Ren logik – snötäckta paneler: solfaktor per dygn till planen
  heat_pump_alarm.py    # Ren logik – värmepumpens kompressorlarm och patron-energikontroll
  frontend.py           # Serverar korten (frontend/) och håller Lovelace-resursen på aktuell version
  floor_zones.py        # Ren logik – golvvärmezoner (rumsbörvärden), värmeandel, sänkningsvärdet (H0)
  binary_sensor.py      # "Värmepump i larm"
  sensor.py             # Alla HA-sensorer inkl. batterikostnadsackumulatorer
  legionella.py         # Legionella-schemaläggning för varmvatten
  select.py             # Bilvals-entitet per laddare
  switch.py / number.py # Manöverentiteter
  const.py              # Alla konstanter och CONFIG-nycklar
  config_flow.py        # UI-konfigurering i HA

www/
  sem-charger-card.js       # Lovelace-kort för laddare
  sem-energy-plan-card.js   # Lovelace-kort för dagsplanen
dist/smart-energy-manager-cards.js  # Bundle av båda korten (byggs med build_hacs_bundle.py, som också skriver custom_components/…/frontend/)

tests/                  # pytest utan HA (stub i conftest.py), inkl. sommarbacktesten
testdata/backtest.py    # Spelar upp historik genom planerare + controller + executor
docs/decisions.md       # Daterade beslut och flyttade incidentberättelser (P01…, C01…)
```

---

## Nyckelbegrepp

### Driftlägen (`operating_mode`)
- `auto` – planstyrt läge (DayPlan + exekutor); det finns inget separat vinterläge, säsong är indata
- `force_charge_ev` – tvångsladdning av bil
- `force_charge_battery` – tvångsladdning av batteri
- `manual` – inga automatiska beslut

### Beslutspipeline (var 30:e sekund)
1. `coordinator._async_update_data()` hämtar alla sensor-states; varje steg är en egen metod (`_read_prices`, `_read_house_load_w`, `_build_price_schedule`, `_compute_solar_takeover_dt`, `_read_outdoor_temps`, `_update_consumption_trackers`, `_build_energy_state`, `_maybe_rebuild_plan`, `_apply_active_plan`, `_decide_and_execute`, `_coordinator_data`)
2. Bygger `EnergyState` med laddare, batteri, sol, priser
3. `DPPlanner.build_plan()` (`dp_planner.py`) bygger om DayPlan i en arbetstråd (var 15:e min, när priserna ändras eller när Legionellas fönster ändras). Dygnsnivån för lasten kommer från `calibrated_daily_levels()` (delad med backtestens standard `--load-level calib`). Planen får Legionellas fönster som känd last (`LegionellaManager.planned_window`), laddtak per kvart från fasgränsen (B4.1) och schemalägger bilens nätladdning (`coordinator._plan_ev_demand()`, B5.2). `plan_if_fresh()` släpper en plan som är äldre än 30 min; då styr kontrollerns regler utan plan.
4. `EnergyController.compute()` returnerar `ControlDecision` (EV, varmvatten, fasskydd, preliminärt batteri)
5. `EnergyController.apply_battery_plan()` ersätter batteridelen med planens slot, klämd mot verkligheten – enda stället som skriver batterieffekt (delas med backtesten)
6. Coordinator applicerar beslut via HA-tjänster

### Fasströmsgräns
`20A × 3 faser × 230V = 13 800 W` total faskapacitet. `_apply_phase_limits()` i energy_controller reglerar mot `max_current_per_phase` minus `DEFAULT_PHASE_CURRENT_MARGIN` (17 − 2 = 15 A) och varnar bara när den *uppmätta* strömmen är över den konfigurerade gränsen (17 A); 15–17 A är normal reglering och loggas på debug. Batteriladdningen får öka högst `BATTERY_CHARGE_RAMP_W_PER_S` (50 W/s ≈ 1 500 W per cykel) från det lägsta av senaste kommandot och Sonnens återläsning – Sonnen tappar ibland laddningen till 0 W på egen hand, och utan rampen lade fasskyddet hela glappet ovanpå (C09-baslinjen är kommandot). Sänkningar sker direkt. Övergången laddar → 0 W trots kommando loggas som varning ("Sonnen tappade laddningen"), en gång per tapp, men inte inom 5 procentenheter från max-SOC där Sonnen själv slutar ta emot laddning.

### Batterikostnad
- Solenergi till batteri bokförs till **säljpris** (alternativkostnad)
- Nätenergi till batteri bokförs till **köppris**
- Urladdning skriver ner kostnaden proportionellt: `cost *= new_energy / old_energy`
- Kostnaden nollställs när SOC ≤ min-SOC + 5 punkter (Sonnen slutar urladdas runt 8 %, över den konfigurerade min-SOC), så fel inte ackumuleras cykel efter cykel
- `BatteryAccumulatedCostSensor` är master-ackumulatorn; `BatteryAveragePriceSensor` läser direkt från den (ingen egen ackumulator)

### Proaktiv absorption
`compute()` sänker laddningstaket med `ps.recommended_headroom` (5 % per negativ kvart inom 2 h, max 30 %) – men bara i sitt preliminära beslut; när en plan finns skriver exekutorn över batteridelen och det är planen (som ser de negativa priserna) som lämnar utrymme. `battery_max_soc` själv ändras aldrig. Startar **inte** varmvatten eller EV-laddning proaktivt – det sker först när priset är faktiskt negativt eller redan passerat (`had_negative_today`).

### Batteriplanen – dynamisk programmering
`DPPlanner` löser hela 48 h-horisonten på en gång över (kvart, lagrad energi i 0,1 kWh-steg) mot kända priser, Solcast p50 och lastprognosen, med η delad lika på laddning/urladdning och egen cykelkostnad (0,10 kr/kWh, B3). V = värdegradienten vid aktuell SOC; `marginal_value_charge_sek_kwh` (V_charge = V × √η) är tröskeln exekutorn och varmvattendumpen jämför säljpriset mot. Varje kvart får en åtgärd (`grid_charge`, `solar_charge` med nätdel `grid_charge_w`, `cover_load`, `export`, `idle`) och `hold_battery`. Exekutorn (`apply_battery_plan` → `_execute_dp_slot()`) klämmer bara mot fysiken (B5.3); hur mycket av ett verkligt solöverskott batteriet tar avgör `plan_surplus_charge_w()`, som `_compute_loads` också använder så att pannans soldriftstak (pvmaxcomp) och varmvattendumpen bara får det batteriet lämnar (B5.4.2). Utan plan laddar batteriet överskott och täcker underskott, inget mer. Saknas morgondagens priser värderas lagrad energi upp till morgondagens väntade underskott till dagens högsta köppris (P05, `protected_kwh`); `plan_summary()` skriver planens nästa steg och det skyddet i klartext (`DayPlan.summary`, kortet och "Plan: anledning"). `protect_unpublished=0` stänger av skyddet för backtestjämförelser (2026-12-20: skyddet behålls). V-planeraren (regel 1–4, merit-ordning) togs bort i B5.4.1; historiken finns i `docs/decisions.md` P01–P16 och i v0.9.80.

### Underhållsfulladdning
Sonnen underhållsladdar själv efter ~30 dagar utan full laddning, med full effekt och utan att lyda SEM. `battery_care.FullChargeScheduler` (sensorn i `battery_care_entity`, attribut `seconds_since_full_charge`) beställer därför en egen: dag 23–27 bara om billigaste fönstret är ≤ 90 % av snittet, från dag 28 oavsett pris. DP får `full_charge_by` (taket 100 %, straff för brist då) och exekutorn lyfter max-SOC så länge planen har fältet satt. Är bufferten full men räknaren inte nollställd väntar den 3 dygn. Medan Sonnen laddar själv skriver exekutorn 0/0 och Legionella startar inte. Se `docs/decisions.md` 2026-12-26.

### Snötäckta paneler
`solar_snow.update_snow_state()` räknar panelerna som täckta när dagens produktion (`actual_solar_daily_entity`) är under 30 % av Solcasts prognos hittills (minst 1 kWh prognos) och det är ≤ 0 °C; fri igen när senaste timmen ger ≥ 50 % av prognosen (minst 0,3 kWh). Fri samma dag (`cleared_on`) kan bara täckas igen av senaste timmen (< 30 % i minusgrader), inte av dagskvoten. `solar_factors()` för täckningen framåt med SMHI:s dygnsprognos (fri vid dygnsmax ≥ 1,5 °C, ny snö inom −5…+5 °C täcker, `NEW_SNOW_RATIO` 0,15) och ger `{datum: kvot}` som DP multiplicerar Solcasts sol med. Tillståndet sparas i `.storage/smart_energy_manager_snow` så att nattens planering minns dagens mätning. Backtesten matar inga faktorer.

### Soltidpunkt (solar takeover)
`solar_takeover_dt` = första framtida Solcast-slot där p10 täcker gårdagens snittlast (fallback soluppgång + 3 h). Planen använder den inte; den följer med i `DayPlan` bara för planeringskortets "Sol-takeover". Observationen av verklig takeover, 60/40-blandningen och pretakeover-marginalen med sina två Stores togs bort i 0.9.88 (`_remove_retired_stores()` raderar filerna).

### Legionella – rörligt intervall (5–9 dagar), billigaste fönstret
`LegionellaManager.should_run_now()` jämför *datum*: från `min`-dagen (standard 5) är det dags, och senast slutet av `max`-dagen (standard 9) körs det bästa kända fönstret oavsett pris. Mellan dem väljs billigaste körfönstret (körtid × **effektivt pris**) bland kvartarna i Nordpools kända prisdata, dygnets alla timmar. Effektivt pris = solöverskott (p10 minus husets last, mot 6 kW patron) värderat till säljpris, resten till köppris. Före max-dagen körs bara om bästa fönstret är ≤ 90 % av snittet i det kända; dagar bortom prishorisonten ses via Solcasts `forecast_day_3..7` (härledda ur imorgon-entiteten) och väntas in om de är minst 10 % billigare. Nödstart undviker natten 23–06. `next_due` = senaste körning + min-dagar.

### Planlogg
`coordinator._maybe_log_plan()` sparar fyra planögonblicksbilder per dygn (00/06/14/20, 36 h, motivering per slot) i `.storage/smart_energy_manager_plan_log` (senaste 40) – kopiera filen vid granskning istället för att gissa varför ett beslut togs.

### Daglig besparing och Solcast-arkiv
`savings_tracker.DailySavingsTracker` integrerar varje cykel nät- och batterieffekt till köp-/säljpris mot en referens utan batteri (`ref_nät = nät − batterieffekt`) → sensorn "Besparing idag" (`sem_daily_savings`), 30 dygn i `.storage/smart_energy_manager_daily_savings`. Lagerjusterad sedan 0.9.87: dygnets förändring av `BatteryAccumulatedCostSensor`s kostnad (skrivs till `coordinator._battery_stock_cost_sek`, `None` tills sensorn återställts) läggs till kassaflödet, så nätladdning syns som marginal dygnet energin används; manuell nollställning av ackumulatorn ger ett hopp samma dygn. `coordinator._maybe_archive_solcast()` sparar Solcast p50/p10/p90 per slot efter 06 och 13 (60 dygn) i `.storage/smart_energy_manager_solcast_archive` – använd det, inte backtestens syntetiska p10, för att utvärdera prognosberoende beslut.

### Extra VV – kompressor eller patron
`switch.thermostat_dhw_charge…` (Extra VV) startar pannans egen varmvattenladdning; pannan väljer kompressorn (~3,5 kW, `heat_pump_phase`) när tanken är under `DHW_COMPRESSOR_MAX_TANK_TEMP_C` (47 °C) och annars patronen (~5,8 kW mellan `heat_pump_patron_phases`). `EnergyController._hot_water_expected_load()` modellerar det; fasskyddet lägger till förväntad last vid start och drar bara bort uppmätt drag (`heat_pump_phase_current_a`) vid stopp. Dumpen kräver full täckning, lönsamhet mot säljpris (patron: snittköp/3,5) och räknar tillbaka sin egen last; `extra_hot_water_hard_stop` går förbi coordinatorns minimitid. Se `docs/decisions.md` 2026-10-24.

### Larmbevakning av värmepumpen
`heat_pump_alarm.HeatPumpAlarmMonitor` (ren logik) larmar när pannans kompressoraktivitet visar "alarm" i ≥ 10 min (källa `larm`), när kompressorn gått i larm ≥ 3 gånger inom 2 h oavsett längd (`återkommande`, koderna under utlösningarna samlas i `trip_codes`), eller när patronens uppvärmningsräknare ökat ≥ 5 kWh på 6 h medan kompressorns stått still och kompressorn inte går (`energi`). Upphör när aktiviteten inte längre är larm (unavailable räknas inte; faller tillbaka till `återkommande` om den regeln fortfarande gäller), 2 h efter senaste utlösningen, respektive när kompressorn går eller dess räknare ökar. `coordinator._check_heat_pump_alarm()` skickar HA-notis + valfri notify-entitet (via `notify.send_message`) eller gammal notify-tjänst vid start/slut – live är det `notify.sm_s926b` ("Fredrik Mobil"); `notify.mobile_app_sm_s926b` är en annan telefon av samma modell; prover och larmläge sparas i `.storage/smart_energy_manager_heat_pump_alarm`. En aktiv felkod medan kompressorn går är bara attribut. Bakgrund: kompressorlarmet 3–16 dec 2026 och utlösningarna natten 17 dec, `docs/decisions.md` 2026-12-16 och 2026-12-17.

### Golvvärmezoner (H1) och möjlig besparing
`floor_zones.FloorZoneManager` sänker rumstermostaternas börvärden (Uponor `climate.set_temperature`, inte pannans `seltemp`) per zon: `max(golv, normal − sänkning)`, aldrig över rummets vanliga värde. Zonerna (Sällan använda, Sovrum, Vistelse, Kontor, Våtrum) och golven ställs i alternativsteget "Golvvärmezoner"; brytaren "Golvvärmezoner" och numren "Sänkning <zon>" (0–4 K, sparas i Store, inte options, så att en ändring inte laddar om). Rummens vanliga värden sparas i `.storage/smart_energy_manager_floor_zones`; en handändring blir nytt normalvärde efter `WRITE_GRACE` (3 min, termostaternas fördröjning). Av, `manual` och urladdning av integrationen återställer rummen. "Värmeandel <zon>" = tidsandel med `hvac_action = heating` senaste 24 h, ytviktad ("Rumsytor"); PWM-attributet är ett steg, inte en andel. "Golvvärme – möjlig besparing" räknar kl 06 gårdagens bästa sänkning med H0-modellen (`best_setback`, bara timmar med import ≥ 0,5 kWh och SOC ≤ min-SOC + 2); H2 (prisstyrd sänkning) väntar tills säsongssumman passerar ~200 kr. Se `docs/golvvarme_styrning.md` 7.1.

### EV-vakthund
Om bil är vald, laddning är beordrad men `charger_power < 50 W` i >5 minuter → `_active_cars[charger_name]` återställs till `NO_CAR_SELECTED`. Hanteras i `coordinator._build_charger_states()` via `_charge_command_times`.

### Bilval
`select.py` exponerar en `select`-entitet per laddare. `coordinator._active_cars[charger_name]` är master. Auto-rensas vid SOC-mål och av EV-vakthunden.

---

## Viktiga konstanter (const.py)

| Konstant | Värde | Beskrivning |
|---|---|---|
| `UPDATE_INTERVAL` | 30 s | Koordinatorns uppdateringsfrekvens |
| `NO_CAR_SELECTED` | `"unknown"` | Sentinel för "ingen bil vald" |
| `MIN_SOLAR_FOR_EV_1PHASE` | 1 400 W | Minsta solöverskott för 1-fas EV-laddning |
| `MIN_SOLAR_FOR_EV_3PHASE` | 4 140 W | Minsta solöverskott för 3-fas EV-laddning |
| `MIN_EV_CURRENT` | 6 A | Minsta tillåtna laddström |
| `MAX_EV_CURRENT` | 16 A | Maximalt laddström |
| `NEGATIVE_PRICE_THRESHOLD` | 0.0 SEK/kWh | Gräns för "negativt pris" |

---

## Utvecklingsflöde

Kör `python -m pytest` (≈10 s, inkl. sommarbacktesten som regressionstest) och båda backtesterna före varje commit; skriv siffrorna i CHANGELOG-posten. Vinterbacktesten körs med `--date-from 2026-01-01 --date-to 2026-04-30` (utan filter blir siffran en annan). Allt som rör HA-glue verifieras dessutom i en riktig HA-instans.

1. Redigera filer lokalt
2. Kopiera `custom_components/smart_energy_manager/` till HA via Samba/SCP
3. Starta om HA-integrationen (Developer Tools → YAML → Reload) eller starta om hela HA
4. Kontrollera loggar under `Settings → System → Logs` eller filtrera på `smart_energy_manager`
5. För kortändringar: redigera `www/sem-*.js` och kör `python build_hacs_bundle.py` – bundlen i `custom_components/smart_energy_manager/frontend/` är den integrationen serverar (`/smart_energy_manager/smart-energy-manager-cards.js`, resursen får `?v=<version>` automatiskt) och checkas in tillsammans med `dist/`. Hårdladda webbläsaren (Ctrl+Shift+R).

**För SEM LM Bridge:**
- Redigera `C:\Users\Fredrik\Documents\sem_lm_bridge\bridge.py` eller `backtest.py`
- Kopiera till VM: `scp bridge.py backtest.py olama@<VM-IP>:/opt/sem-lm-bridge/`
- Starta om service på VM: `sudo systemctl restart sem-lm-bridge`

---

## Kodkonventioner

- **Inga kommentarer** som förklarar vad koden gör – bara varför (dolda begränsningar, workarounds)
- **Inga abstraktioner i förtid** – tre likadana rader är bättre än en prematur helper
- Logga på svenska med `_LOGGER.info/warning/error`
- Pris i SEK/kWh genomgående
- Effekt alltid i Watt internt (skalning från kW sker i coordinator med `_grid_scale`/`_ev_scale`)
- `RestoreEntity` används för sensorer som behöver överleva HA-omstart

---

## Obligatoriska uppdateringar vid varje ändring

När du gör en funktionell ändring i integrationen **måste** du alltid:

1. **Uppdatera changelogen** – lägg till en post överst i **CHANGELOG.md och CHANGELOG.sv.md** om ändringen är användarsynlig. Format (sedan 2026-11-18): rubrik `## x.y.z – ÅÅÅÅ-MM-DD – kort rubrik`, grupper **Nytt/Ändrat/Rättat/Borttaget/Städat** (EN: New/Changed/Fixed/Removed/Cleaned up) med en–två meningar per punkt om vad som ändrats för användaren, och sist en rad **Verifierat:** med pytest och backtestsiffror. Utredning och mätningar skrivs i `docs/decisions.md`, inte i changelogen. Bumpa versionsnumret (badge i README.md/README.sv.md + `manifest.json`). README.md/README.sv.md visar bara den SENASTE posten som 1–3 korta punkter (ersätt den befintliga, kopiera inte in historiken, ingen lista över äldre versioner) följt av raden "Äldre versioner: [CHANGELOG…]" – lägg aldrig en changelog-post direkt i README utan att också skriva den till CHANGELOG. Alla fyra filerna ska hållas i synk parvis (en på engelska, en på svenska).

2. **Uppdatera språkfiler** – om du lägger till eller byter namn på en konfigurationsnyckel, entitet, tjänst eller driftläge ska `translations/sv.json` och `translations/en.json` uppdateras med motsvarande text. Kontrollera att båda filerna har identiska nycklar.

Gör dessa uppdateringar i samma svar som koden – aldrig i efterhand.

---

## Vanliga fallgropar

- **Dropdown kollapsar i Lovelace-kortet**: `_update()` anropas vid varje HA-state-uppdatering – återskapa aldrig `innerHTML` om DOM-elementet redan finns
- **Solceller laddar batteri från nätet**: `_sanitize()` i bridge.py måste begränsa `battery_charge_w` till solöverskott när `solar_w > 100`
- **SOC-sensor opålitlig**: Lita inte blint på EV SOC – vakthunden hanterar fallet där bilen inte laddar trots kommando
- **Fasbalans**: Värmepatroner, sol-inverter och EV-laddare sitter på specifika faser – ändra aldrig fasval utan att uppdatera `_apply_phase_limits()`
- **`price_schedule` kan vara None**: Kontrollera alltid `if ps and ps.xxx` i energy_controller
