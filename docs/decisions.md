# Beslut

Daterade beslut och incidenter som styr hur koden ser ut. En post per beslut;
koden pekar hit i stället för att bära långa förklaringar inline.

---

## 2026-10-24 – Svar på öppna frågor inför fas B (HANDOFF.md avsnitt 8)

| # | Fråga | Beslut | Underlag |
|---|---|---|---|
| 1 | Hård reserv: fast 2 kWh + EV-marginal eller härledd från uppmätt underskott före soluppgång? | **Beslutas i fas B**, när DP:n kan backtestas med båda varianterna. Trackern (`_export_margin_*`, solar takeover) får ligga kvar och samla data tills dess. | – |
| 2 | Rundgångsverkningsgrad | **0,848** (uppmätt) i planering och backtest. Ändras i config och `testdata/backtest.py` först i fas B, så att baslinjen flyttas en gång. | Anläggningens AC-räknare, CHANGELOG 0.9.59 |
| 3 | Nedre SOC-gräns | **8 %** på sensorn `sensor.sonnenbatterie_271100_state_battery_percentage_real` ("verklig"). Användar-SOC-sensorn används inte. Config (idag 5) och backtest (idag 20) ändras i fas B. | Lägsta verkliga SOC 8 % (19–20 sep 2026); användar-SOC visade då 0 % |
| 4 | Arkivera Solcast per slot | **Ja**, fas A steg 2b. | – |
| 5 | `econ_peak`-vetot i exekutorn | **Tas bort i fas B** när exekutorn skrivs om till ren fysik. Ingen känd incident som det skyddar mot. | – |
| 6 | Nätavgift och köppris | **Ingen effekttariff**, fast överföringsavgift per kWh. Elhandel: Lerum Energi, rörligt kvartspris. Faktura sep 2026 (inkl. moms): elöverföring 38,95 öre, energiskatt 45,00 öre, rörliga kostnader 4,85 öre, fasta påslag 4,88 öre, spot × 1,25; nätnytta vid export 6,50 öre. Nordpool-sensorn är utan moms. ⇒ verkligt köp = **1,25 × spot + 0,937 kr/kWh**; konfigurationen ger 1,25 × spot + 1,2325 (0,45 och 0,536 är gamla värden). Rätt config exkl. moms: `grid_fees_sek_kwh` = 0,3116 + 0,0778 (elhandelns påslag) = **0,389**, `energy_tax_sek_kwh` = **0,36**. Säljsidan (spot + 0,065) stämmer. | Faktura 496467895 (2026-10-09), `docs/v1_implementation_plan.md` ("Det finns ingen effekttariff på abonnemanget") |
| 7 | EV-deadline | `input_datetime.kia_laddklar_senast` är konfigurerad men stod på ett passerat datum (2026-09-14 07:00). **Uppdateras manuellt när bilen behövs.** Ingen kodändring. | Config entry 2026-10-24 |
| 8 | Statistik för värmepump/golvvärme | **Redan på** för `boiler_hppower`, `boiler_curflowtemp`/`rettemp`, `thermostat_hc1_currtemp`, Shelly-kretsen och `ivt_total_active_power`. Bara `number.thermostat_hc1_seltemp` saknar långtidsstatistik. | Statistikuttag 2026-10-19/20 |

Inga HA-inställningar ändrades i samband med besluten. Köppriset (fråga 6),
min-SOC 8 % (fråga 3) och η 0,848 (fråga 2) ändras **tillsammans i fas B**, i
config och i `testdata/backtest.py`, så att baslinjen flyttas en gång.

---

## Kodkommentarer flyttade från koden (2026-10-24, v0.9.63)

Längre förklaringar och incidentberättelser som tidigare låg inline. Koden
har kvar en rad med varför och en hänvisning hit (t.ex. `Se docs/decisions.md P04.`).
Texten är oförändrad; rad- och versionshänvisningar i den gäller när den skrevs.

### energy_planner.py

#### P01 – Oanvända build_plan-argument

```text
solar_forecast_tomorrow_kwh och solar_takeover_dt konsumeras inte
längre av logiken nedan (v1.0 steg 3): V:s merit-order-allokering
ser redan morgondagens sol_p10 per slot via ps.slots. Kvar i
signaturen bara för att inte behöva röra coordinator.py:s anrop
innan steg 4:s städning. battery_avg_cost_sek_kwh används
däremot fortfarande, som en broms mot regel 4 (export) – se
kommentaren där. current_outdoor_temp_c/weather_forecast (se
_simulate_drought_days) är fristående från ps.slots/V och valfria
– None/tom lista ger exakt tidigare beteende.
```

#### P02 – Lastnivå: max mot verklig förbrukning

```text
Samma mönster som _auto_mode() (v0.7.6): predicted_daily_kwh
(temperaturmodell) täcker bara uppvärmning/varmvatten, inte den
generella hushållsbaslasten – ta max mot verklig förbrukning.
Föredrar det 7-dygns rullande snittet (netto exkl. extra
varmvatten-energi, se coordinator._get_rolling_consumption_kwh())
framför en enda dags gårdagssiffra – en enstaka ovanligt hög dag
(elpatron, EV, varmvatten) ska inte ensam blåsa upp golvet för hela
natten (docs/forbrukningsanalys.md avsnitt 8). Faller tillbaka till
gårdagen ensam tills 7 dygn hunnit rulla över sedan funktionen
driftsattes. Projektionen använder house_load_avg_w (glidande
medel) om den finns, annars momentan house_load_w – en enstaka
kokplatta/dusch ska inte läsas som "hela natten".
```

#### P03 – Lastform skalas mot _eff_daily_kwh

```text
v1.0 steg 1A: lastens FORM (24 timhinkar, rullande <=21-dygnssnitt,
normaliserat per dygn – se coordinator._get_load_shape()) skild från
NIVÅN. P50 för allmän planering, P75 för underskottsprojektionen i
V (en smalt högre försiktighetsmarginal). Faller tillbaka till den
platta hourly_load_kw tills 21 dygns formhistorik hunnit byggas
upp, eller för enskilda timmar utan täckning i fönstret.

Live-incident 2026-09-23: en mild kväll (14,9°C, 0 gradtimmar) gav
predicted_daily_kwh=1,0 kWh (bara varmvattnets baslinje - gradtim-
modellen täcker ALDRIG hushållets generella baslast, se
kommentaren vid _eff_daily_kwh ovan). Formen skalades mot den
råa 1,0 kWh:en istället för _eff_daily_kwh, så varenda timmes
projicerade last - dag som natt, inklusive morgondagens pristopp
06:30-09:00 - kollapsade mot nästan noll. Underskottet (deficit_kwh)
blev aldrig >0,01 kWh, så regel 2 (köp>V → täck ur batteriet)
triggade aldrig alls; hela natten och morgondagens toppris blev
"idle" istället för cover_load. _eff_daily_kwh reagerar ändå direkt
uppåt på en kall dag (gradtimmen slår igenom via max()) - den
skyddar bara mot att NIVÅN kollapsar under den redan uppmätta
baslasten på en mild dag, exakt samma golv hourly_load_kw redan
har några rader ovan.
```

#### P04 – Marginalvärdet V och _cap_by_time

```text
--- v1.0 steg 3: marginalvärdet V --------------------------------
"Vattenvärdet" av en kWh i batteriet just nu: allokera den
tillgängliga batterienergin (ovan hård gräns + buffert) mot en
rankad lista av framtida "möjligheter" (täcka ett underskott ELLER
exportera, se _opportunities nedan) i värdeordning, dyrast först,
begränsat av effekt per slot OCH av vad solen hinner fylla på
innan respektive slots tidpunkt (inte en delad pool som kan tas i
fel kronologisk ordning). V = värdet (köp- eller säljpris) i den
billigaste möjlighet som fick tilldelning.

_cap_by_time: kronologisk, prisfri simulering av hur mycket
batteriet SOM MEST kan innehålla vid varje framtida tidpunkt om
det bara någonsin laddas av sol (aldrig urladdas) – den övre
gränsen "vad solen fyller på däremellan" sätter för en slot sent i
horisonten. Använder PESSIMISTISK sol (p10) och P75-last, samma
försiktighetskonvention som resten av reservlogiken – inte
förväntad (p50) sol. Ett optimistiskt antagande här skapar en
cirkularitet: om capacity-prognosen antar att all sol fångas ser
kvällens underskott lätt-täckt ut redan mitt på dagen, V faller,
regel 1 säljer solen direkt istället för att spara den – vilket
gör antagandet falskt i efterhand. Verifierat i backtest: gav en
tydlig regression (53% besparing mot steg 2:s 91%, mitt-på-dagen-
sol som skulle laddat batteriet för natten exporterades istället
för nästan inget). Se docs/v1_implementation_plan.md, Steg 3
implementerat.
Live-incident 2026-09-22: batteriet stod redan på 96% SOC vid
planeringstillfället, så _running_cap (redan vid taket) kunde
aldrig växa - trots att Solcast lovade 41 kWh (P10!) sol under
dagen. Morgonens och kvällens urladdningsmöjligheter tvingades då
konkurrera om exakt samma, orörliga pool (nuvarande nivå minus
reserv) i _slack_min_from nedan - kvällens högre pris vann alltid,
och morgontoppen (billigare men FÖRE middagssolen) fick ingenting
trots att en morgonurladdning fysiskt hinner fyllas på av
middagssolen långt innan kvällen. _banked_extra_kwh fångar upp
solöverskott som annars hade klippts bort av min()-taket här och
gör det tillgängligt som utrymme för SENARE möjligheter - exakt
det utrymme en tidigare urladdning skulle frigjort för solen att
fylla i.
```

#### P05 – Golv innan morgondagens priser publicerats

```text
Live-incident 2026-09-22, del 2: Nordpool publicerar imorgondagens
priser runt 13-14, så future_slots (byggt uteslutande av ps.slots)
tar effektivt slut vid midnatt fram tills dess - merit-ordern är
då helt blind för imorgon, oavsett hur säker Solcast-prognosen
redan är. Användaren påpekade korrekt: vi vet redan att solen inte
räcker imorgon, prisokunskapen ändrar inte DEN sanningen. Så länge
ps.slots inte når in i morgondagen, höj golvet med det förväntade
underskottet (dagens lastnivå som proxy för imorgon, minus
Solcasts redan kända prognos) - ett EXTRA, TEMPORÄRT skydd som
försvinner automatiskt så fort riktiga priser (och därmed regel
2/3/4:s egen, prismedvetna hantering av morgondagen) kommer in.
max(), inte +, mot det befintliga golvet - samma stapelskydd som
_drought_markup redan använder mot _uncertainty_markup ovan.
Kapat vid batt_max_kwh - kan aldrig reservera mer än batteriet
fysiskt rymmer, till skillnad från v1:s drought-golv (borttaget)
som saknade den spärren och mättade nästan varje vinterdag.
```

#### P06 – En gemensam merit-order

```text
Merit-order över ALLA framtida "möjligheter" en kWh batteri kan
användas till – inte två separata pass (köpsida/säljsida) som
visade sig kunna falla mellan stolarna och sätta V=0.0 (t.ex. när
batteriet exakt räckte till alla underskott utan någon marginal
kvar för säljsidans egen allokering, eller när batteriet redan låg
UNDER den bevarade reserven vid horisontens start så ingenting
kunde tilldelas alls – båda upptäckta i backtest, se
docs/v1_implementation_plan.md, Steg 3 implementerat).

Varje slot bidrar med upp till två "möjligheter" efter varandra,
ur samma effektbudget: först att täcka slotens eget underskott
(värde = köppris, det den sparar), sedan – med vad som blir över
av effekten – att exportera (värde = säljpris, det den tjänar).
Rankas dyrast/mest värdefullt först, vilket automatiskt prioriterar
lasttäckning före export när båda konkurrerar om samma kWh (köp>sälj
alltid – matchar CLAUDE.md:s prioritet 2 före 3 utan specialfall).
```

#### P07 – Kronologisk marginal-tracker

```text
Kronologisk marginal-tracker: en kandidat vid t_i tas bara emot om
den ryms UNDER TAKET VID VARJE framtida tidpunkt >= t_i, inte bara
vid t_i självt. En tidigare version jämförde bara mot summan av
REDAN accepterade möjligheter med start < t_i – men genomgången
sker i VÄRDEORDNING, inte kronologisk ordning, så en senare (i
tiden) hög-värderad möjlighet kunde accepteras FÖRE en tidigare
lågvärderad möjlighet ens prövats, utan att reservera utrymme åt
den – battericap räknades då flera gånger om. Verifierat i
backtest: total accepterad volym låg på 62–70 kWh mot fysiskt
tillgängliga ~22 kWh (batt_max−reserverat) innan den här fixen.
```

#### P08 – Regel 4:s öronmärkning

```text
Regel 4:s motsvarighet till regel 3:s solprognos-fix (docs/
v1_implementation_plan.md): hur mycket av DEN HÄR sloten fick
merit-ordern faktiskt tilldelat som exportmöjlighet (tier2,
värderad till s.sell_sek)? Utan det här slaget tömde regel 4
batteriet ner till golvet varje gång dagens pris klarade
tröskeln, oavsett om merit-ordern redan reserverat samma
kapacitet åt en bättre möjlighet senare i horisonten – exakt
samma sorts blind fläck som regel 3 hade på köpsidan, bara att
merit-ordern här redan VET (via _accepted) hur mycket som är
tryggt att släppa nu, den användes bara inte av exekveringen.
```

#### P09 – Regel 2:s öronmärkning

```text
Regel 2:s motsvarighet till regel 4:s öronmärkning ovan (tier1,
värderad till s.buy_sek) - live-incident 2026-09-16: V var korrekt
och hade redan öronmärkt kapacitet åt morgontoppen 07:00-07:15 i
merit-ordern, men regel 2 kollade bara det platta reservgolvet
(_reserved_kwh), aldrig vad som specifikt var reserverat åt just
DEN sloten - så vanlig självkonsumtion timme efter timme på natten
(varje enskild timme klarade sitt eget köp>V+cykel-test) åt upp
samma kapacitet morgontoppen redan hade fått, långt innan toppen
ens kom. Batteriet var tomt vid 5-tiden istället för att räcka
till 07:00.
```

#### P10 – Torkrisk-påslag

```text
v2, "Torkrisk-påslag från SMHI:s väderprognos": ett prospektivt
komplement till _uncertainty_markup (som bara reagerar
RETROAKTIVT på redan uppmätt låg produktion). Ersätter v1:s
separata, obundna kWh-golv (`_drought_reserve_kwh`, borttaget) –
det gav en dokumenterad regression eftersom husets dygnslast
(30-70+ kWh) vida överstiger batteriets kapacitet, så ett absolut
underskottsgolv mättade nästan varje vinterdag, inte bara vid
genuina torkor. max(), inte +, håller den nya signalen inom samma
redan verifierat säkra tak (3,0×) _uncertainty_markup redan
använder. Se docs/v1_implementation_plan.md.
```

#### P11 – V_charge: η och inget torkpåslag

```text
Regel 1 och 3 LADDAR ny energi in i batteriet – bara
eta_roundtrip-andelen av det överlever till att kunna användas/
säljas senare, så tröskeln för att spara/nätladda måste vara
strängare än för att ta UT redan lagrad energi (regel 2/4, ingen
ytterligare förlust där, den skedde redan vid laddningstillfället).
Utan den här faktorn (första implementationsförsöket) blev
regel 3+4 tillsammans en nästan fri arbitrage-loop – 12 öres
marginal räckte för att motivera en hel laddcykel trots ~15 %
rundgångsförlust, vilket i backtest gav SÄMRE resultat än steg 2
(62 % besparing mot 91 %) istället för bättre. Se
docs/v1_implementation_plan.md, Steg 3 implementerat.

V_charge bygger MEDVETET INTE på V (med torkpåslaget) utan räknas
om från grunden utan _drought_markup: kalibreringssvepet i docs/
v1_implementation_plan.md visade att torkpåslaget på köpsidan
kostade mer än det sparade även vid den mest konservativa
trösklingen (planade ut på 3,6 % mot 3,9 % utan mekanismen alls)
– systemet nätladdade för ivrigt dagar innan gratis sol ändå var
på väg (t.ex. 2-5 feb 2026, 8-27 kWh/dygn inför torkan 6-7 feb).
Torkrisk-signalen ska bara göra systemet mer obenäget att GÖRA
SIG AV MED energi (regel 2/4, via V), inte mer angeläget att
KÖPA ny (regel 1/3).
```

#### P12 – Säljsidans merit-order för solöverskott

```text
v1.0 steg 5, punkt 1+3: merit-order på säljsidan för dagens
solöverskott. Regel 1:s huvudloop nedan går igenom future_slots
KRONOLOGISKT och fyller batteriet giriga – så länge V_charge>sälj
och rum finns. Det kan fylla från en förmiddagsslot med
medelmåttigt säljpris och sedan sakna rum för en billigare (mer
värd att spara, t.ex. mitt på dagen vid solöverskott) slot som
råkar komma senare kronologiskt. Förbered istället en
prioritetsordning: rangordna alla överskottsslots som klarar
V-tröskeln efter säljpris STIGANDE (billigast/mest värt att spara
först) och dela ut det tillgängliga rummet (batt_max − nuvarande
batt_kwh) i den ordningen. Huvudloopen använder sedan
min(verkligt rum just då, denna prioritetsandel) som tak – aldrig
mer generöst än endera, men respekterar rangordningen när rummet
är den bindande begränsningen. Samma mekanism ger effektivt även
punkt 3 ("morgontoppen före kvällstoppen") gratis: en dyrare
förmiddagsslot som konkurrerar om samma rum med en billigare
eftermiddagsslot förlorar prioritetsordningen, exporteras direkt
istället – vilket lämnar rum kvar åt den billigare eftermiddags-
solen att fylla batteriet med.
Rummet delas bara mellan slots i SAMMA sammanhängande dagsljus-
fönster – inte hela 48h-horisonten. Annars kan en billigare slot
imorgon felaktigt reservera bort rum från en dyrare men ändå
värd-att-spara slot idag, trots att natten emellan (regel 2:s
egenförbrukning) redan hinner frigöra nytt rum. Kandidatlistan
avbryts vid första genuina mörka underskottsslot efter nu.
```

#### P13 – Regel 3 billigast först

```text
Regel 3-kandidater (idle-slots som klarar köp+cykel<V_charge) samlas
här istället för att laddas direkt i kronologisk ordning - annars
tar loopen bara FÖRSTA slot som klarar tröskeln, inte den BILLIGASTE
inom fönstret (live-incident 2026-09-15: V_charge steg till 2,87
kr/kWh, varpå praktiskt taget alla kvällstimmar klarade tröskeln,
och planen började nätladda direkt kl 21:15 för 2,19 kr/kWh istället
för att vänta på natten nästan-gratis timmar efter midnatt).
Allokeras billigast-först i ett andra pass nedan.
```

#### P14 – Regel 3 drar av väntad sol

```text
Ladda bara den del av room_kwh som solen (p10 blandat
mot p50, se _GRID_CHARGE_SOLAR_BLEND) INTE redan väntas
fylla gratis inom horisonten – _fill_cap_end_kwh visar
hur fullt batteriet blir av enbart sol vid horisontens slut.
Utan den här spärren nätladdade regel 3 för fullt även
när prognosen samtidigt visade rikligt med sol bara
timmar bort (live-incident 2026-09-10, se
docs/v1_implementation_plan.md) – V-beräkningen VET om
framtida sol (via _cap_by_time/_opportunities), men
regel 3 läste aldrig den kunskapen innan den här fixen.
```

#### P15 – Regel 4 bromsas av battery_avg_cost

```text
Regel 4:s tröskel är max(V, battery_avg_cost) + cykel, inte
bara V. V beräknas om varje planeringscykel mot en 48h-
horisont som vandrar framåt i tiden – en affär som var
lönsam när energin laddades (V högt då) kan se lönsam ut
för export senare även om V sjunkit under tiden, eftersom
V bara jämförs mot NUET, inte mot vad energin faktiskt
kostade. Verifierat i backtest: grid_charge-snittpriset
(1,47 kr/kWh) låg FAKTISKT ÖVER export-snittpriset
(1,43 kr/kWh) innan den här spärren – handeln var i
praktiken ett nollsummespel trots att varje enskilt beslut
följde V korrekt vid sitt eget tillfälle. battery_avg_cost
(bokförd kostnad, se sensor.py:s ackumulator) är den enda
tillgängliga bromsen mot just den glidande-horisont-effekten.
```

#### P16 – EV-schemat

```text
v1.0 steg 6, punkt 1: bilen som schemalagd last. Ett fristående
merit-order-schema (INTE kopplat till batteriets V eller
_opportunities – EV-energin drar inte på batteriets kapacitet,
det är en oberoende nät-/soldragning med sin egen deadline):
rangordna slots fram till deadline efter köppris STIGANDE, fyll
behovet från de billigaste först, begränsat av bilens maxeffekt.

Punkt 2 (fas-1-samordning) hanteras här bara som en enkel, säker
regel: undvik att lägga EV-laddning i samma slot som batteriets
egen grid_charge (den enda batteriåtgärden som aktivt drar NY
nätkraft samtidigt – 8 kW batteri + 3,7 kW bil är exakt den
kombination Steg 6 själv varnar för). Ingen fullständig per-fas-
modell finns ännu i planeraren (bara en skalär batterieffekt, ingen
fasuppdelning) – det kräver mer indata (max_current_per_phase,
spänning, bilens effektiva faser) än vad build_plan() tar emot
idag. Se docs/v1_implementation_plan.md, Steg 6 implementerat.

Punkt 3 (invarianten "bilen laddas bara ur solöverskott eller
uttryckligt schemalagda slots") är en EXEKVERINGSregel, inte en
planeringsregel – kräver att coordinator.py/energy_controller.py
faktiskt läser och respekterar det här schemat, vilket INTE görs
här (se stoppet inför att röra levande styrlogik, samma skäl som
steg 4 pausades).
```

### energy_controller.py

#### C01 – Absorptionstrappan vid negativt pris

```text
── Negativt säljpris just nu: absorptionstrappan (P4-2) ────────
Steg, KASKADVIS (varje steg äter av det som blir kvar efter
föregående, inte ömsesidigt uteslutande – annars nås steg 2+
aldrig så länge batteriet bara är under 100% SOC, vilket är nästan
alltid, oavsett om batteriets maxeffekt räcker för hela överskottet):
OBS: remaining_w räknas mot vad EV-steget BER om (MAX_EV_CURRENT), inte
vad _apply_phase_limits() i slutändan faktiskt beviljar – i sällsynta fall
med samtidig fasbegränsning kan strypningen därför bli något för snäll
(kvarvarande export missas), men aldrig farlig: fasskyddet klämmer ändå
till den verkliga effekten oavsett vad trappan trodde skulle absorberas.
  1. Batteri – full effekt (nät ELLER sol, oavsett – man får betalt för att äta)
  2. Varmvatten
  3. Värme (etapp 5 – kräver P5-3:s börvärdesförskjutning, ej implementerat än)
  4. Bil
  5. Strypning av växelriktaren (P4-1-kalibrerad: procent räknas mot
     märkeffekt, ~30-50s svarstid)
```

#### C02 – Kvällsfylling mot Solcast

```text
Kvällsfylling: Solcast-prognosen för platsen avgör om solen räcker
för att fylla batteriet innan solnedgång.

Logik: summera förväntad solenergi (kWh) från Solcast-slots fram till
solnedgång. Om den summan understiger vad batteriet behöver för att nå
evening_min_soc → starta kvällsfylling nu, oavsett säljpris.

Fungerar automatiskt för alla årstider eftersom Solcast känner till
exakt panelvinkel och plats.
```

#### C03 – Formad lastprognos i kvällsmålet

```text
Formad prognos istället för platt snitt: samma _load_kw_at-
mönster som energy_planner.py redan använder för V/V_charge
(load_shape_p75, 21-dygns rullande P75 per timme). Ett platt
hourly_load_kw × hours_dark sprider förbrukningen jämnt över
hela mörkret - missar morgontoppen helt och underskattar
behovet (upptäckt 2026-09-15: evening_target_soc räknades
till 11,5% trots att verklig förbrukning tömde batteriet
till 5%-golvet timmar innan solen tog över). Faller tillbaka
på det platta snittet per timme utan formdata (idag alla
natt-/morgontimmar, tills v0.9.37s fortlöpande sparning
hunnit bygga upp riktig historik för dem).
```

#### C04 – Varmvattendumpens överskottskrav (ersatt 2026-10-24, se posten om Extra VV)

```text
v1.0 steg 7 punkt 6 (första halvan): dumpa till varmvatten istället
för att sälja, när V_charge < sälj_nu - regel 1:s ELSE-gren (samma
jämförelse som avgör om batteriet laddas, se heat_planner.
should_dump_to_hot_water()s docstring). extra_hot_water är en ren
PÅ/AV-brytare som drar elpatronens FULLA effekt oavsett hur litet
överskottet var vid triggertillfället - ett tidigare 100W-golv
kunde slå på en 6 kW-brytare på ett par hundra watt sol, vilket i
praktiken importerade resten från nät/batteri (upptäckt 2026-09-14,
flimrade på/av i skymningen). Kräv därför att överskottet täcker
en stor andel (self.extra_hot_water_min_surplus_ratio) av elpatronens
verkliga effekt innan dumpen tillåts.
```

#### C05 – EV billigast-timmar

```text
EV billigast-timmar-laddning: vintern har ofta för lite sol för att
sol-loopen ovan (som bara laddar bilen från solöverskott) någonsin
aktiverar den. Speglar CLAUDE.md:s vinter-mål ("billigast-timmar-
laddning av batteri OCH bil") utan ett separat driftläge – körs
alltid i auto när sol är låg och priset just nu är billigt. Måttlig
ström (inte MAX_EV_CURRENT): batteriet har fortfarande prioritet
(CLAUDE.md prioritet #2), och fasskyddet (_apply_phase_limits)
klämmer till om fas 1 (EV + batteri + elpatron) blir för belastad.
```

#### C06 – Negativt pris i exekutorn

```text
P4-2: negativt-pris-trappan i _auto_mode() har redan satt det
fullständiga beslutet (batteri/varmvatten/bil/strypning i
kaskad). Dagsplanen känner inte till negativa priser alls (den
planerar mot percentiler av dagens EGNA priser) - utan den här
spärren skrev raderna nedan blint över trappans beslut med
planens vanliga cover_load/export-logik varje cykel.
_auto_mode()s eget fasskyddsanrop körde med update_memory=False
(se dess kommentar) eftersom DEN HÄR funktionen äger det
slutgiltiga minnesskrivandet i auto-läge - så det måste göras
här på varje returväg, annars fryser minnet kvar på ett gammalt
värde (eller, värre, på ett värde från en tidigare cykel vars
eget minnesskrivande också hoppades över).
```

#### C07 – Ingen prefer_sell vid solar_charge

```text
Live-incident 2026-09-22: batteriet stod stilla på 16% SOC i
40+ minuter med 7+ kW solöverskott tillgängligt, trots att
planen sa solar_charge. `prefer_sell` (menat för idle/
cover_load-grenen nedan, där PLANEN inte alls räknat med
överskott just nu) jämförde säljpriset mot ett statiskt,
föråldrat golv (evening_target ~11,5%, bara min-SOC+EV-
marginal) - helt orelaterat till planens FAKTISKA mål för
dagen (t.ex. 99% SOC). Eftersom batteriet redan råkade ligga
över det gamla golvet och säljpriset var över 0,80 kr,
river exekutorn tyst upp planens egen, betydligt bättre
informerade V_charge>sälj-bedömning för just den här sloten.
Planen har redan avgjort att spara är mer värt än sälja här -
exekutorn ska inte lägga ett eget, kruddare veto ovanpå det.
```

#### C08 – Fasskyddets baslast

```text
Elmätarens avläsningar innehåller redan alla nuvarande laster:
sol, batteri, EV, värmepump, elpatron.
Vi applicerar bara delta för det som beslutet ändrar.

Baslasten byggs från VERKLIG uppmätt ström (grid_current_lX) när den
finns, inte bara effekt/spänning - en riktig CSV-jämförelse
(2026-09-11) visade att effekt-approximationen missar reaktiv/
tomgångsström (upp till +8,7A avvikelse vid låg effekt, konvergerar
mot korrekt vid hög last). Strömsensorn rapporterar bara magnitud,
så importriktningen (tecken) tas fortfarande från effekten.
current_a <= 0 (ej konfigurerad/inget state) faller tillbaka på
gamla beteendet: effekt rakt av.
```

#### C09 – Fasskyddets batteribaslinje

```text
Batteri: ta bort nuvarande effekt, lägg till beslutets effekt (per fas).
Baslinjen är SEM:s EGET senast skickade kommando (_last_battery_command_w),
inte Sonnen-batteriets egen statusåterläsning (state.battery_power_w).
Den sensorn uppdaterar oregelbundet (uppmätt 2026-09-14: 422/465
mellanrum = 30s, men 14 st 60s, en 120s) och är inte synkad med
SEM:s egen 30s-cykel eller med elmatare_current_lX (baslasten ovan),
som hinner med snabbare. Diskrepansen gjorde att fasskyddet
systematiskt underskattade batteriets redan pågående bidrag -
loads[ph] fick både den redan-höjda verkliga strömmen OCH nästan
hela det nya 8000W-målet ovanpå, vilket gav falska 20A+-utslag och
en självförstärkande pendling mellan fullt 8000W och hårt klämt
värde var 30:e sekund. SEM:s eget kommando är känt med noll
fördröjning och alltid exakt en cykel gammalt (konsekvent),
istället för en extern sensor vars ålder varierar oförutsägbart.

Tillägg 2026-12-01: kommandot är fel baslinje när Sonnen inte
följer det (eget tapp till 0 W). Ökningen begränsas därför av en
laddramp räknad från min(kommando, återläsning) – se posten
2026-12-01 nedan.
```

#### C10 – Fasminnet uppdateras en gång per cykel

```text
Spara det FAKTISKT klämda kommandot till nästa cykels baslinje
(se kommentaren vid current_batt_per_phase ovan). update_memory=False
för anrop vars beslut kan skrivas över senare SAMMA cykel (_auto_mode()s
egna anrop, när apply_plan_executor() sedan ersätter batteridelen) -
annars stör det preliminära beslutet minnet innan det slutgiltiga
anropet hinner läsa föregående cykels VERKLIGA värde (upptäckt
2026-09-14: gav samma 8000W↔klämt-pendling som v0.9.34 skulle löst,
fast nu orsakad av anropsordningen istället för Sonnen-sensorlagg).
```

---

## 2026-10-24 – Extra VV: kompressor eller patron, och dumpens regler (v0.9.64)

**Mätt (IVT AirModule 9 kW, 21 Extra VV-starter 14–24 okt, ute ~2–15 °C):**

| Tank vid start | Pannan |
|---|---|
| 45,0–45,3 °C | bara kompressorn (`hpactivity` = hot water), ~3,5 kW / ~15 A på L2 |
| 48,0–48,1 °C | kompressorn först, patronen när kompressorn slutat |
| 48,9–56,5 °C | patronen direkt (~20 s), steg 1+2 = 66 % ≈ 5,8 kW, kopplad mellan L1 och L3 (13,4 A på båda) |

Värmepumpens fasströmsensorer: `sensor.ivt_phase_a_current` = L2 (kompressorn), `_b`/`_c` = L1/L3 (patronen ligger mellan dem, så ordningen spelar ingen roll). Strömmarna kommer ~7 s före EMS-ESP:s stegstatus.

**Fel som rättades:**
- Fasskyddet räknade alltid Extra VV som patron på L1/L3. När kompressorn gick på L2 och kontrollern ville stänga av (minimitiden höll den på) drogs 3 kW bort från L1 och L3 → falsk "export 20 A" → batteriets urladdning ströps till 39–600 W i ~10 min medan huset köpte 3,9 kW (24 okt 14:24–14:34). Den verkliga överlasten på L2 (18,5 A) syntes inte.
- Dumpens egen last låg i huslasten, så nästa cykel såg "inget överskott": av/på med minimitiden som takt (14 okt: 13 starter på 3 h).
- Minimitiden lades på efter fasskyddet.

**Beslut (alternativ 1):** dumpen startar bara om överskottet täcker HELA den last pannan väntas välja (kompressor under 47 °C, annars patron) och värmen är värd mer än säljpriset (patron: snittköp 24 h / 3,5; kompressor: snittköp). Pågående dumps last räknas tillbaka. Täcker överskottet under 50 % av lasten avbryts dumpen förbi minimitiden; fasskyddet stänger av den på samma sätt. Fasskyddet räknar med uppmätt ström när sensorerna finns.

**Kvar:** gränsen 47 °C och COP 3,5 är mätta i milt väder; kontrollera vid kyla. Kompressorn ensam (~15 A) ligger nära fasmarginalen på L2 (17 A − 2 A) när ingen sol går att räkna av.

---

## 2026-10-25 – Fas B, steg B0: ny baslinje (v0.9.66)

Infört i HA (alternativen) och i `testdata/backtest.py` SETTINGS samtidigt: `grid_fees_sek_kwh` 0,389, `energy_tax_sek_kwh` 0,36 (köp = 1,25 × spot + 0,937 enligt faktura), `battery_min_soc` 8, `eta_roundtrip` 0,848. Kontroll i drift: `sensor.smart_energy_manager_buy_price` 0,9363 kr vid spot 0.

Fel hittat på vägen: `number.smart_energy_manager_battery_min_soc` återställde sitt gamla värde (5) efter reload och skrev det till kontrollern medan planeraren läste 8 ur options. Rättat i `number.py` (återställ bara om nyckeln saknas i options); live-läget rättat med `number.set_value` 8.

**Baslinjer B0** (oraklet = `testdata/oracle_dp.py`, perfekt framförhållning, samma batterimodell):

| Period | Dagens planerare | Cykler | Orakel | Andel |
|---|---|---|---|---|
| Sommar (`testdata/history`, 10 d) | 146,25 kr | 5,53 | 211,94 kr | 69 % |
| Vinter (`history_jan_apr2026`, 2026-01-01…04-30) | 833,81 kr | 25,60 | 1 899,91 kr | 44 % |

Besparingen sjönk mot förut (157 / 914 kr) för att köpet nu är ~0,30 kr/kWh billigare – lagrad energi är mindre värd. **Godkänt för DP-planeraren (B2/B3): vinter ≥ 1 330 kr (≈ 70 % av oraklet), sommar ≥ 146 kr.**

---

## 2026-10-25 – Fas B, steg B1: indata (v0.9.67)

**Batteriets effekt mot SOC** (timstatistik jan–apr och aug–okt 2026, ~2 700 timmar):
- Laddning: full effekt (~8 kW) ända upp till 98 % SOC; vid 99 % ~3,9 kW. Max-SOC är 99, så ingen effektkurva behövs.
- Urladdning: följer beordrad effekt fullt ned till ~10 %; 8–10 % ungefär 70 % av beordrat; vid 8 % stopp (5 W, sett i flera timmar 20–21 sep).
- ⇒ DP-planeraren räknar med konstant 8 kW åt båda hållen inom 8–98 %, hård nedre gräns 8 %.
- **Kontroll med sekunddata 2026-12-04** (nätladdning 1 dec 05:00–07:30, 846 sampel): Sonnen följde kommandot exakt (kvot 1,00, ±10 W) från 61 till 97 %, även när kommandot ändrades (5,8 → 7,6 kW). Vid 98 % i snitt 5,9 kW (avtrappning i slutet av procenten), vid 99 % 3,7 kW och sedan stopp. Det berör högst ~0,3 kWh vid max-SOC 99 – ingen kurva behövs. ~2,6 min per procent vid 7,6 kW ger ~30,8 kWh lagrat med √η, i linje med konfigurerade 30,69 kWh.

**Lastnivå per dygn från väderprognosen:** `coordinator._daily_load_kwh_by_date()` räknar gradtimmodellen per prognosdygn (SMHI dygnsmedel (max+min)/2, bara kommande dygn – idag behåller dämpad temperatur + desinficeringstillägg); `EnergyPlanner.build_plan(daily_load_kwh_by_date=…)` skalar lastformen per dygn med förbrukningsgolvet kvar. Backtest `--temp-oracle` (verklig dygnsmedeltemp som perfekt prognos): sommar 146,25 → 146,25 kr, vinter 833,81 → **825,56 kr (−1 %)**. En kallare morgondag höjer V och V-planeraren håller/köper mer – samma strukturfel som HANDOFF 4.1. **Beslut: inte inkopplad i drift med V-planeraren; kopplas in med DP-planeraren och mäts där.**

## 2026-10-25 – Fas B, steg B2: DP-planeraren (v0.9.68)

**Modell:** tillstånd = (slot, lagrad energi i 0,1 kWh-steg mellan min-SOC och max-SOC), bakåtrekursion med numpy över hela den kända prishorisonten. Last = dygnsnivå × p50-timform (samma som V-planeraren), sol = Solcast p50; första sloten proratas. Kostnad = köp × import − sälj × export + 0,05 kr/kWh × urladdning. η 0,848 delas lika per ben (√η). Reserv = min-SOC + 2 kWh + EV-marginal – under den bara laddning (reservbeslutet, fråga 1, tas i B3). Slutvärde = (E − e_min) × medelköp sista 24 h × √η; saknas morgondagens priser värderas energi upp till morgondagens underskott till max köp.

**Översättning till exekutorns åtgärder:** export klassas bara när batteriexporten > ett steg × √η, och `target_power_w` = −exporten/h (bara exportdelen – exekutorn laddar ur |mål| + husets underskott, att ta med lasten hade dubblat urladdningen). Annars `cover_load`; k = 0 med underskott → `hold_battery`. V = differens av cost-to-go, `marginal_value_charge` = V × √η.

**Backtest:**

| | V (B0) | DP | DP + `--load-oracle` | DP + `--temp-oracle` | Orakel |
|---|---|---|---|---|---|
| Sommar | 146,25 | 153,30 (72 %) | 170,06 (80 %) | – | 211,94 |
| Vinter | 833,81 | 1 033,74 (54 %) | 1 175,13 (62 %) | 1 031,21 | 1 899,91 |

Cykler: sommar 6,89 (V 5,53), vinter 43,87 (V 25,60; med perfekt last 49,30). Exekutorn överstyr sällan: 0 econ_peak, 169 verkligt överskott, 56 verkligt underskott. Öppet: 1 616 planerade grid_charge-slots men bara 1 199 laddade – utreds i B3.

**Slutsatser:** DP slår V tydligt på vintern (strukturfelet 4.1 är borta – proben laddar ur genom båda topparna) men når inte acceptansmålet 1 330 kr. Lastprognosfelet kostar ~140 kr; temperaturnivån per dygn ger ingenting (≈ 0), så den förblir urkopplad. Resterande gap mot oraklet ligger i horisont/slutvärde/reserv → B3.

## 2026-10-25 – Fas B, steg B3: mätfel, lastnivå, reserv (v0.9.69)

**Mätfel i backtesten (påverkade båda planerarna):**
1. *Fasbas:* simuleringen delade controller med körningen på historikens SOC och fasskyddet utgick från uppmätt faseffekt, inklusive det verkliga batteriet. Exempel 3 jan 01:45–04:00: historiken laddade 4,3–5 kW, simuleringen ville ladda 7,8 kW, fasskyddet såg ~13 kW batteri och ströp till 0; SOC stod på 51,6 %. 409 av 2 225 DP-grid_charge-slots (vinter). Efter rättning (egen `sim_controller`, fas += (sim_förra − verklig)/3, strömmar nollade så att effektvägen används) återstår 2 – verkliga fasgränser.
2. *Lastformens timme:* byggdes per UTC-timme, slogs upp per lokal timme (`dt.astimezone().hour`, samma i produktion); dessutom skrev varje kvart över den förra så formen var timmens :45-kvart. Nu lokalt, medel per timme. Produktionen (`_update_hourly_shape`, `now.hour`) var rätt.
3. *Slutlager:* lagerjusterad besparing = besparing + (E_slut − E_start) × snittköp × √η. Oraklet har samma slutvärdering (`value = −(E − E_start) × snittköp × √η`).

Rättningarna 1–2 ändrar baslinjerna: V sommar 146,25 → 147,80, vinter 833,81 → 880,64.

**Lastnivå:** dygnsnivån i drift är i praktiken max(gårdag, 7 d), eftersom gradtimmodellen (bas 1, k 2,39, t_bal 12) ligger ~20 kWh/dygn under helhusförbrukningen (snitt 45,8 kWh vintertid). Uppmätt fel per dygn (jan–apr + aug–sep):

| Nivå | Bias | MAE (kWh) |
|---|---|---|
| gårdagens last | +0,15 | 5,59 |
| 7 d snitt | +0,76 | 6,33 |
| max(gårdag, 7 d) – drift | +3,05 | 6,70 |
| 7 d + 2,53 × ΔDD (t_bal 15) | +0,05 | 3,23 |

Kalibreringen (bas 13,2, k 2,53 vid t_bal 15) är gjord på samma data den mäts på (2 parametrar, ~160 dygn). I DP används nivån utan golv (`daily_load_kwh_by_date` är auktoritativ i `DPPlanner`).

**Backtest, DP, kalibrerad nivå** (besparing / lagerjusterad):

| Variant | Sommar | Vinter | Cykler vinter |
|---|---|---|---|
| reserv 0, cykel 0,05 | 172,55 / 207,27 | 1 324,89 / 1 336,45 | 57,8 |
| + `--temp-oracle` | 172,45 / 207,18 | 1 326,88 / 1 338,46 | 57,5 |
| reserv 2 | 166,62 / 201,35 | 1 302,25 / 1 313,76 | 56,5 |
| reserv 0, cykel 0,10 | 170,07 / 204,80 | 1 325,29 / 1 337,00 | 53,5 |
| reserv 0, perfekt last | 175,53 / 209,67 | 1 359,10 / 1 369,78 | 58,4 |
| V (jämförelse) | 147,80 / 171,37 | 880,64 / 872,30 | 27,6 |
| Orakel | – / 237,82 | – / 1 898,72 | |

Utan kalibrerad nivå (golvet kvar): reserv 0 1 222,20, reserv 2 1 196,02; före lastformsrättningen reserv 4 1 160,27 och syntetiskt tredje dygn −22 kr mot snittköp-slutvärdet.

**Slutsatser:** acceptansmålet (70 % av oraklet vintertid) är nått med kalibrerad nivå. Kvarvarande gap mot oraklet (~530 kr) är horisonten (DP ser ≤ 36 h priser) och exekutorns verklighetsklämning – inte lastprognosen (33 kr kvar). Slutvärde = snittköp sista 24 h behålls. Öppna beslut (användaren): reservmarginal (fråga 1) och cykelkostnad – besparingen i backtesten räknar inte slitage, så 0,10 med 4 färre cykler är i praktiken bättre om slitaget är verkligt.

**Beslut 2026-10-25 (användaren):** reservmarginal **0 kWh** över min-SOC och cykelkostnad **0,10 kr/kWh** för DP. Införda som `DPPlanner`-standard; backtesten ger DP 0,10 om inte `--cycle-cost` anges, V behåller driftens 0,05. Driftens `cycle_cost_sek_kwh` (HA-inställning, 0,05) ändras först när DP tar över (B5) – den styr V-planeraren i dag. Utfall med kalibrerad nivå: sommar 170,07 / 204,80, vinter 1 325,29 / 1 337,00 kr, 53,5 fullcykler vintertid.

## 2026-10-25 – Fas B, steg B4: skuggläge (v0.9.70)

**Vad:** `coordinator` bygger `_day_plan_b` med `DPPlanner` direkt efter V-planen (samma utlösare: var 15:e min eller när prisschemat ändras), i `hass.async_add_executor_job` och egen `try`. Exekutorn och alla befintliga sensorer läser bara `_day_plan`. Sensorer `plan_b_*` (unique_id `sem_plan_b_*`) delar klass med V-planens via `_plan()`.

**Indata som skiljer sig från V:** `daily_load_kwh_by_date` = `calibrated_daily_levels(_daily_consumption_history, idag, _forecast_mean_temp_by_date)` – samma funktion som backtestens `--load-level calib` (backtesten anropar den nu, siffrorna oförändrade 170,07 / 1 325,29). Inget EV-schema (`ev_energy_needed_kwh`), ingen `load_shape_p75`, inget torkriskpåslag – DP har inga motsvarigheter än. Reserv 0, cykel 0,10 (DP-standard).

**Temperatur i dygnshistoriken:** `_temp_samples`/`_yesterday_avg_temp` fylls bara när ingen dämpad utetempsensor finns, och live finns en (`sensor.thermostat_dampedoutdoortemp`). Därför en egen ackumulator av momentan utetemp (`sensor.boiler_outdoortemp`, samma som kalibreringen) som skrivs som `mean_temp_c` vid dygnsskiftet. En omstart mitt på dygnet ger medel av resten av dygnet – godtaget.

**Skillnad backtest–drift:** backtesten kalibrerades och körs mot total huslast; drift använder `net_kwh` (exkl. dump). Dumpen är SEM-styrd last som inte ska planeras in, så drift är det riktiga – nivån kan ligga något lägre än i backtesten dumpdagar.

**Utvärdering före B5:** jämför plan A/B i planloggen (`plan_b` per ögonblicksbild) och `daily_load_kwh_by_date` mot faktisk dygnsförbrukning under minst en–två veckor.

## 2026-10-26 – Fas B, steg B4.1: kända laster och fasutrymme i plan B (v0.9.71)

**Händelse 26 okt:** Legionella (switch 05:30–07:37, patron steg 1+2 05:51–06:37, ~6,2 kW på L1/L3). Plan B planerade `grid_charge` 7 865 W 06:00–06:45 och 7 882 W 07:00. Riktiga SEM: SOC 76 → 77 % medan patronen gick (fasskyddet ströp), sedan 77 → 95 % på ~50 min. 7,9 kW/3 = 11,4 A + patron 13,4 A ≈ 25 A mot 17 A.

**Jämförelse samma dag, 00–21** (backtest med HA-statistik, DP med egen SOC-bana, verkligheten räknad med samma energibalans): verklig SEM 27,68 kr (SOC 73,8 → ~80,7 %), plan B 28,19 kr (→ 84,0 %); lagerjusterat ~0,5 kr till plan B. Backtestens V-planerare tömde däremot batteriet under natten (14 % kl 16) – den återger inte drift-V (saknar Solcast p10, SMHI, verklig historik). **Skugglägets utvärdering görs därför mot det verkliga utfallet, inte mot backtestens V.**

**Ändring:**
- `LegionellaManager.planned_window`: pågående körning (start + `legionella_duration_minutes`), fönstret som väntas in, eller (nu, nu + körtid) vid start; annars None.
- `DPPlanner.build_plan(known_loads=[(start, slut, kW, faser)], phase_limit_a, grid_voltage)`: kända laster läggs på lasten och sina faser; laddtak per kvart = 3 × min över faser (gräns − (last − sol)/3 − känd last på fasen), högst batteriets maxeffekt. Urladdning/export begränsas inte här (exekutorns fasskydd tar exportriktningen).
- Coordinator: `phase_limit_a = controller.max_current_effective` (17 − 2 A), patroneffekt/faser från inställningarna; plan B byggs om när Legionella-fönstret ändras (V:s utlösare oförändrade).

**Kända förenklingar:** grundlasten antas jämnt fördelad – värmepumpens kompressor på L2 gör L2 tyngre i verkligheten, så taket är något optimistiskt vintertid. Legionella modelleras som patron hela körtiden (verkligen: kompressor först, patron ~45 min) – konservativt. EV-schema och Extra VV saknas fortfarande i plan B (B5); dygn med EV-laddning redovisas separat i utvärderingen.

**Backtest (DP, kalibrerad nivå, fasgräns):** sommar 170,07 / 204,80 (oförändrad), vinter 1 325,29 → **1 328,11** / 1 339,82 kr.

**Utvärderingsmetod (inför B5):** hämta HA-statistik (`period=5minute` eller `hour`) för sol, huslast, utetemp, SOC, nätfaser, batteri-inout och värmepump samt Nordpool-historik till en `history`-mapp (samma filformat som `testdata/history`, läsaren framåtfyller valfri upplösning); kör `backtest.py <mapp> --date-from <dag>T23:00 --date-to <dag>T23:00 --planner dp --load-level calib` per dygn och jämför `sim_cost − sim_export_rev` mot verkligheten räknad som Σ (last + batteri_inout − sol) × köp/sälj, lagerjusterat. 5-minutersdata krävs för att patron- och EV-toppar inte ska smetas ut av timmedel.

## 2026-10-29 – Osäkerhetspåslaget på V börjar vid kvot 0,6 (v0.9.72)

**Händelse 27–29 okt:** produktionskvoten (3 dygn faktisk/Solcast) föll 1,24 → 0,78 → 0,74 → 0,84. `_uncertainty_markup` rampade från 0,9, så V fick +87 % (0,74) resp. +39 % (0,84): 3,3–4,3 kr. Planen höll batteriet på ~96 % från 27 okt 14:00 och köpte från nätet för upp till 3,82 kr (28 okt 18–19: köp 3,49 < V 4,26; 29 okt 18:15: köp 3,36 < V 3,91, rå V 2,80). Fullt batteri gjorde dessutom att solen 28–29 okt såldes direkt för ~1,1 kr. Plan B (DP, utan påslag) ville ladda ur 1,5 kW samtidigt. Batteriets snittpris (0,85 kr) var normalt.

**Orsak:** rampen 0,9→0,3 var tänkt för snötäckta paneler (coordinatorns docstring säger "kvot < 0,6"), men höstens små dygnsproduktioner ger kvoter på 0,7–0,9 av rent prognosbrus. Backtesten matar aldrig kvoten (alltid 1,0 → 10 %), så påslaget var aldrig provat där.

**Ändring:** 10 % för kvot ≥ 0,6, linjärt till 3,0× vid 0,3 (oförändrat tak och snöfall). Torkpåslaget oförändrat. Test: `tests/test_uncertainty_markup.py` (rampen + kvällsscenariot, rött på gamla rampen). Backtest oförändrad: sommar 147,80, vinter 880,64 kr.

## 2026-10-30 – Regel 3 värderas utan P05-reserven (v0.9.73)

**Händelse 30 okt 10:30:** `grid_charge` 6,6 kW i 15 min, 1,34 kWh köpt för 3,14 kr ("nätladda 3.14+cykel<V·η 3.71"). Morgondagens priser saknades, så P05 höjde reserven till 24,7 kWh mot 24,9 kWh i batteriet; merit-ordern tilldelade bara kvartarna runt 17:30 och V blev 4,37 kr. Solpåfyllningen (p10/p50-blandning) räknades 1,7 kWh för låg. Kvarten 10:30 valdes som billigaste LEDIGA, eftersom 11–14 var bokade för solladdning. Utfall: fullt kl 12:45 och 7,4 kWh såld för ~1,6 kr; nettokostnad ~2 kr. V föll till 3,27 kr när priserna kom.

**Ändring:** när P05-höjningen är aktiv körs merit-ordern en gång till med basreserven, och enbart regel 3 använder resultatet (`V_grid_charge`). Regel 1, 2 och 4 samt reserven är oförändrade: att regel 1 fick lägre V hade sålt sol som ska täcka morgondagen.

**Verifiering:** `tests/test_grid_charge_unknown_tomorrow.py` (köptestet rött på gamla koden). Backtest: sommar 147,80 (oförändrad), vinter 880,64 → 880,70 kr. Liten effekt i backtesten, vilket säger att felet är ovanligt där; backtestens prognoser och prisfönster återger inte drift helt.

## 2026-11-02 – Plan B utan facit, första avläsningen

**Verktyg i `testdata/backtest.py`:** `--no-foresight` (morgondagens priser dolda till kl 13 lokal tid), `--solcast-archive FIL` (planerna använder senaste arkivbilden av Solcast p50/p10, energibalansen verklig sol), `--until ISO-UTC` (stopp vid sista mätvärdet). Utan `--until` framfylls sista batterieffekten, vilket gav den återspelade SOC:n 0 % mot verkliga 52 %. Med stoppet: 57,6 mot 54,0 %.

**Resultat 27 okt 18:45 – 2 nov 19:00 (6,0 dygn), lagerjusterat, slitage 0,10 kr/kWh, kvartar med |rest| > 0,25 kWh räknade som bil:** nuvarande 296,90 kr, plan B 224,83 kr, referens utan batteri 327,86 kr. Facit på sol och pris gav plan B +83,10 kr, facit bara på sol +81,99 kr, utan facit **+72,07 kr**. Från 30 okt (efter v0.9.72, 3,8 dygn): +58,21 kr.

**Kvarvarande osäkerhet:** ~5 kWh mindre nätavvikelse (~13 kr) ligger kvar på den verkliga sidan. Arkivet har två prognosbilder per dygn, live uppdateras oftare. Perioden hade ovanligt stor prisspridning. Plan B saknar EV-schema, och dess verkliga batteribeteende vid 96 kWh urladdning är inte prövat.

## 2026-11-05 – Plan B utan facit, 9 dygn

Samma metod som 2026-11-02, arkiv t.o.m. 5 nov 13:00. 27 okt 18:45 – 5 nov 19:00 (9,0 dygn): nuvarande 505,30 kr, plan B 402,62 kr, referens 561,07 kr, plan B **+102,67 kr** (+90,25 kr från 30 okt, 6,8 dygn). Facit på solen gav +121,34 kr. Urladdning 159 mot 58 kWh. Med ett arkiv utan 3 nov kl 13 blev 3 nov 114,71 kr i stället för 79,97 – planen körde på inaktuell prognos.

## 2026-11-09 – Antagen morgondag ersätter P05-golvet (v0.9.74)

**Händelse 9 nov 09:15:** SOC 99 %, köp 4,5–4,8 kr, kvällstopp 6,9 kr. Planen: idle hela dygnet, "V=7.61kr/kWh (rå 6.92) satt av bästa säljpris | reserv 30.4kWh exporterbart 0.0kWh". Morgondagens sol 4,6 kWh gav ett P05-underskott större än batteriet; golvet kapades vid fullt, ingen möjlighet kunde tilldelas och V föll tillbaka på `max(värde)`. Plan B ville täcka huset från 14:30, exportera 17–18 och nätladda 21:30–24 för 3,2–3,9 kr.

**Prövat och förkastat (väg 1):** låta P05 bara gälla export och värdera regel 2 med basreserven. Då tömdes batteriet till dagens pris även dagar med jämna priser (test: 81 → 28 % före midnatt) – morgondagens behov syntes inte alls.

**Ändring (väg 2):** `PriceSchedule.reference_day` (dagens alla slots, även passerade) och `PriceSchedule.solar_forecast` (Solcasts halvtimmar). Utan morgondagens priser lägger planeraren till en antagen morgondag (dagens priser +1 dygn, sol från Solcast) i `_merit_slots`, som bara används av `_cap_by_time`, möjligheterna och merit-ordern. Framåtsimuleringen, planens slots och sensorerna ser bara riktiga slots. P05 körs endast om referensdagen saknas (backtest, tester). v0.9.73:s basreserv-pass blir därmed inaktivt live.

**Uppstart (samma version):** första planen efter omstarten 9 nov 11:05:55 byggdes med SOC 50 % (`_get_state_float(..., default=50.0)`, Sonnen svarade 11:06:00) och gav V 6,20 kr i 15 min. Planen (och plan B) byggs nu bara när SOC-sensorn har ett värde.

**Verifiering:** `tests/test_assumed_tomorrow.py`. 9 nov-fallet: täcker 15–20, 99 → 73 %; samma fall med det gamla golvet: ingen urladdning. Jämna priser: 81 → 60 %, ingen nätladdning. Backtest oförändrad (147,80 / 880,70) – den ser alltid 24 h priser. Plan B (DP) har ingen antagen morgondag; den värderar kvarvarande energi med snittköpet.

## 2026-11-10 – Ersättningstak på den antagna morgondagen (v0.9.74, forts.)

**Händelse 10 nov:** nattladdning 81 → 99 % för ~2,4 kr (bra), sedan "håller batteriet" 04:00–09:30 med V 6,22–6,28 kr (rå 5,71, satt av 14:45) medan köpet steg 2,4 → 6,22 kr. Planen kl 09:30 skulle hålla till 16, täcka 16–19 och sluta på 73 %, trots köp 4,8–7,1 kr hela dagen. Användaren satte Sonnen på automatik 06:48. Plan B täckte 15–21 och laddade 22–24.

**Orsak:** den antagna morgondagen kopierade dagens 7 kr-toppar; merit-ordern sparade halva batteriet till dem utan att se att energin kan köpas tillbaka i natt för ~2,4 kr. Påslaget på 10 % lyfte dessutom V 5,71 → 6,28 kr över morgonens 6,01–6,22 kr.

**Prövat (vinterbacktest, lagerjusterat, bas 872,39 kr):** ersättningstak på alla slots 858,38 (−14); påslag 0 % vid kvot ≥ 0,6 837,45 (−35); båda 793,75 (−79). Taket förutsätter nätladdning som regel 3 inte alltid gör; påslaget kompenserar troligen för låg lastmodell (P02).

**Ändring:** taket `min(värde, billigaste köp före slotten / η + cykel)` gäller bara den antagna morgondagens möjligheter. Regel 3 värderas alltid utan tak och med basreserven (taket gjorde annars nätladdning olönsam per definition – den billiga kvarten är själv ersättningen). Påslaget oförändrat 10 %. Backtest identisk med 0.9.73 (147,80 / 880,70). Test: `test_expensive_day_uses_the_battery_today_and_refills_at_night`; 10 nov 08:15 ger täckning 08–10 och 15–21, 95 → 49 %, nätladdning 23.

## 2026-11-10 – Plan B utan facit, slutavläsning

27 okt 18:45 – 10 nov 11:15 (13,7 dygn), arkiv t.o.m. 10 nov 06:00, priser dolda till 13, lagerjusterat, slitage 0,10 kr/kWh, billaddning borträknad: nuvarande 973,05 kr, plan B 802,26 kr, referens utan batteri 1 082,20 kr. Plan B **+170,79 kr** (12,5 kr/dygn); från 30 okt +158,13 kr på 11,5 dygn. Facit på solen gav +192,65 kr. Urladdning 248,7 mot 95,5 kWh. Återspelad SOC 83,5 mot verkliga 84,0 %.

Avvikelser i det verkliga utfallet: 9–10 nov körde 0.9.74:s första version (P05-låsning 9 nov, V-uppblåsning 10 nov), 10 nov 06:48–11:01 styrde Sonnens automatik. Plan B har legat 9–14 kr/dygn före vid varje avläsning (2, 5 och 10 nov). Beslut om B5 tas av användaren.

## 2026-11-10 – Fas B, steg B5.1: väljare för planerare (v0.9.75)

**Beslut:** efter slutavläsningen (+170,79 kr på 13,7 dygn utan facit) får plan B styra, stegvis. Återställningspunkt: release v0.9.74.

**Ändring:** `select.smart_energy_manager_planerare` (RestoreEntity, standard V) sätter `coordinator.selected_planner`. `dp_planner.select_active_plan()` väljer planen till exekutorn och faller tillbaka på V om plan B saknas eller är mer än 15 min förbi `valid_until`; `sensor.smart_energy_manager_aktiv_planerare` visar utfallet. Exekutorn är oförändrad – samma väg som utvärderingen simulerade. EV-schemat hämtas alltid från V-planen (B5.2 flyttar in det i DP). `plan_marginal_value_charge_sek_kwh` (varmvattendumpen) och exportgolvet tas från den aktiva planen. Planeringskortet byter till plan B-sensorn när `active_planner` = dp.

**Verifiering:** `tests/test_active_planner.py` (5 tester). Backtest oförändrad: sommar 147.80, vinter 880.70 kr.

**Nästa:** B5.2 EV i DP, B5.3 exekutor som ren fysik (bara om backtesten visar att det inte kostar), B5.4 städning (attributstorlek, np.float64, cykelkostnadsinställningen).

## 2026-11-11 – Plan B:s export: premie och lastmarginal prövade, förkastade

**Fråga:** användaren upplevde plan B:s kvällsurladdning som aggressiv (10 nov: 11 kWh export 15:45–18:30 till 4,8–5,55 kr, batteriet tomt 21:15; 11 nov: export till 4,1–4,5 kr inför billig morgondag). Utfallet 10–11 nov: ~52 kr besparing mot hus utan batteri, aldrig köp i kvällstoppen.

**Prövat** (parametrar i `DPPlanner`, backade efter mätningen): A = exportpremie X kr/kWh på batteriexport, B = husets last × 1,2 i DP:n.

| Variant | Utan facit 13,7 d (B bättre än V) | Sommar | Vinter |
|---|---|---|---|
| Bas | +170,79 | 204,80 | 1 339,82 |
| A 0,5 | +153,68 | – | – |
| A 1,0 | +145,08 | 131,79 | 1 293,25 |
| B 1,2 | +166,14 | 199,91 | 1 317,42 |
| A 1,0 + B 1,2 | +147,12 | 126,69 | 1 279,54 |

Basens simulering tog aldrig slut i dygnets dyraste fjärdedel under de 13,7 dygnen – B skyddade mot något som inte inträffade. A tar bort affärer med 0,5–1,5 kr marginal (snitt export 2,83 kr/kWh) och går bara jämnt upp vid verkligt slitage ~0,6 kr/kWh.

**Beslut (användaren):** plan B behålls oförändrad. Enda kvarvarande skäl att exportera mindre är verklig slitagekostnad – mät i så fall cykelkostnaden (alternativ C) med batteriets pris och cykelgaranti.

## 2026-11-11 – Fasvarningar och billaddning på batteriexport (v0.9.76)

**Utredning:** 951 fasvarningar 11 nov 00:30–16:40. Två orsaker:
1. 16:15–16:37 (L1, 17–18 A): plan B exporterade 8 kW ur batteriet, sol 0 W. `compute()` räknade överskott vid nätexport som `export + batteriladdning`, så batteriexporten blev "sol" och Amina beordrades 13–16 A (Kia vald, bilen drog inget). Fasskyddet lade beslutets 13–16 A på uppmätta 3,8 A. Verklig L1 ≤ ~10 A (export).
2. Natt/morgon (L2, "Pass 0" 18–22 A): exekutorn begärde full laddning varje cykel och fasskyddet ströp – varningen visade beslutets ström, inte uppmätt. Uppmätt L2 ~15 A, topp ~17 A 05:45 när kompressorn gick på L2 (plan B:s laddtak antar jämn fasfördelning; bara Legionella är känd last).

**Ändring:** överskott vid export = `min(sol, export + laddning − urladdning)`. "Pass N … överskriden" loggas som varning bara i pass 0 när den uppmätta fasströmmen redan är över gränsen, annars debug; ny varning om en fas fortfarande är över efter alla pass. Ej gjort (C): plan B:s laddtak från uppmätt fasobalans för aktuell kvart – avvakta tills bruset är borta.

**Verifiering:** `tests/test_ev_surplus_and_phase_log.py` (4 tester, 2 faller utan rättningen). Backtest oförändrad 147,80 / 880,70.

## 2026-11-12 – Solandel i plan B:s laddsteg och kortets sollinje (v0.9.77)

**Observation:** 12 nov 09:00 visade kortet "Nätladdning" 10:30–11:30 (434 W) trots att 12:00–13:30 var billigare. Plan B laddade inte för priset: Solcast p50 ~2 kW mot husets ~1,6 kW gav några hundra watt överskott, och DP:s minsta steg (0,1 kWh lagrat ≈ 434 W AC) var större än överskottet. Etiketten var solar_charge bara om hela steget rymdes i överskottet, annars grid_charge – och exekutorn köpte då nätdelen till fullt pris (2,78–2,90 kr, över V_charge 2,59). 13:45 (köp 2,59 = V_charge) var en ren nätladdning på gränsen.

**Ändring:** solar_charge när minst hälften av steget är sol; exekutorns solar_charge laddar från verkligt överskott. Kortets sollinje använder Solcast p50 per halvtimme och en skala efter dagens topp med kW-etikett (förut fast 0–12 kW utan axel, avläst mot kr-axeln).

**Även:** 10:26 samma dag exporterades 2,5 kW (sol 3,8, hus 1,3 kW, SOC 9 %): kvarten var grid_charge och köp 2,93 ≥ 1,2 × billigaste 12 h → `econ_peak`-grenen, som bara täckte underskott. Grenen laddar nu verkligt solöverskott > 100 W. `econ_peak` är V-tidens logik och tas bort i B5.4. Backtesterna oförändrade.

**Mätning (plan B, `--planner dp --load-level calib`, lagerjusterat):** vinter 1 339,82 → 1 357,82; sommar 204,80 → 205,02; utan facit 27 okt–10 nov 304,83 → 320,10 kr. V-backtesterna påverkas inte.

## 2026-11-14 – Utvärdering: plan B styr sedan 10 nov

**Period:** 10 nov 13:00 – 14 nov 09:00 (3,8 dygn), plan B styrande sedan 10 nov 12:39.

| Variant | Lagerjusterad besparing | Per dygn |
|---|---|---|
| Plan B, verkligt utfall (uppmätt nät + batteri) | 121,55 kr | 32,0 kr |
| Plan B, simulerad samma dygn | 129,37 kr | 34,0 kr |
| V, simulerad samma dygn | 66,77 kr | 17,6 kr |

Plan B +62,6 kr mot V (~16 kr/dygn), i linje med utvärderingen före bytet (+170,79 kr på 13,7 dygn, 12,5 kr/dygn). Verkligt utfall 94 % av simulerat; skillnaden: fasskyddets strypning, exporten 12 nov förmiddag (v0.9.77), modellens energibalans (återspelad import −5,6 %).

Verkligt per dygn (besparing → lagerjusterad à 3,14 kr/kWh): 10 nov (från 13) 122,0 → 60,3; 11 nov 42,3 → 35,4; 12 nov −1,3 → 4,5; 13 nov −19,8 → 25,6 (laddning 8 → 86 %); 14 nov till 09 10,6 → −4,1. Sensorn "Besparing idag" saknar lagerjustering – minusdagar med påfyllt batteri är inga förluster.

**Metod:** `testdata/backtest.py <nov14> --date-from 2026-11-10T12:45 --date-to 2026-11-14 --load-level calib --no-foresight --until 2026-11-14T08:00 --planner v|dp` (v0.9.77; med v0.9.76 129,17 kr). Sol = utfall för båda planerarna (lokalt Solcast-arkiv slutar 10 nov; 34 kWh sol under perioden). Verkligt utfall: timmedel av elmätare och batterieffekt mot referens utan batteri (nät + batteriurladdning), köp 1,25 × (spot + 0,749), sälj spot + 0,065. Datafilerna är personliga och committas inte.

## 2026-11-16 – Solladdning när solen sviker: nätdelen i stället för urladdning (v0.9.78)

**Observation (kontroll av v0.9.77 live):** solandelen syns som avsett ("DP: laddar 876W, 70 % sol", `solar_charge`). Men 15 nov 12:00–12:30 (köp 1,53–1,55 kr) gav solen 1,1–1,9 kW mot husets 1,5–2,6 kW i stället för Solcasts ~600 W överskott. Exekutorns `solar_charge`-gren föll då i egenförbrukningsreserven (skydd från incidenten 2026-09-11) och växlade var 30:e sekund mellan "laddar" och "verkligt underskott → egenförbrukning": i snitt ~400 W urladdning mot planens 876 W laddning, ~0,65 kWh som ersatte 4,20 kr-el på kvällen (~1,5–2 kr). Före 0.9.77 var samma kvart `grid_charge` och laddade från nätet.

**Ändring:** `PlannedSlot.grid_charge_w` = mål × (1 − solandel) för plan B:s laddsteg, och laddsteg får `hold_battery = True` (planloggens kolumn `hold_battery` visar därför 1 även på plan B:s laddkvartar). Exekutorn: laddning = verkligt överskott + nätdelen; ingen urladdning – men bara när köp ≤ `marginal_value_charge_sek_kwh` (V_charge). Annars gäller den gamla reserven. V-planens slots har 0/False och beter sig som förut.

**Prövat först (utan priskrav):** utan facit 27 okt–10 nov 320,10 → 316,39 kr. Kvartarna där solen svek låg på 2,2–3,7 kr, där egenförbrukning var bättre än att köpa nätdelen (+12,6 kr direkt, −8,9 kr igen senare). Med priskravet: 320,10 (identiskt), 10–14 nov 129,37 (identiskt), sommar 205,02 → 205,45, vinter 1 357,82 → 1 357,44. V oförändrad 147,80 / 880,70.

**Verifiering:** `tests/test_dp_solar_share.py` (5 nya: nätdel och hold i plan B, ingen sol → köper nätdelen, mer sol → överskott + nätdel, dyrt köp → egenförbrukning, V:s reserv kvar).

## 2026-11-16 – Plan B:s laddtak och fasobalans: mätt, ingen ändring (alternativ C)

**Mätning (10 nov 12:40 – 16 nov 19:00, plan B styrande):** timmedel av `plan_b_laddningseffekt` (planens mål) mot `plan_executor_laddning` (exekutorns börvärde efter fasskyddet) i timmar med nätladdning. Förlorad laddenergi totalt ~16 kWh:

| Tillfälle | Förlust | Orsak |
|---|---|---|
| 15 nov 02–06:45 (köp 1,1 kr) | 11,1 kWh | Amina 8 A på L1 ("billig timme", V:s EV-schema); L1 1,9 kW före batteriladdningen mot L2 0,5 / L3 0,4 kW. Exekutorn fick 5,3 kW i stället för 7,6–7,8 kW. |
| 11 nov 05:45–06:30 | 1,7 kWh | Värmepumpen på en fas; fasskyddet rampade upp 0,4 → 6,5 kW. |
| 13 nov 12–13 | 0,9 kWh | Dag, last + nätladdning 7,9 kW. |
| 13 nov 21:45, 14 nov 23:45, 11 nov natt | 0,9 + 0,6 + 0,3 kWh | Kvällslast / korta strypningar. |

Husets egen grundobalans (16 nov 01:45: L1 0,23, L2 0,76, L3 0,41 kW) förklarar bara några kWh på sex dygn. Planen läggs om var 15:e minut och flyttar den strypta laddningen till närliggande billiga kvartar (15 nov: SOC 13 → 88 % före 06:45 ändå), så kostnaden är liten – uppskattningsvis under 2 kr.

**Beslut:** uppmätt fasfördelning i plan B (steg 1) görs inte nu. Den dominerande orsaken är billaddning som plan B inte ser; den hör till B5.2 – bilen som känd last med sina faser i DP:s laddtak, på samma sätt som Legionellas patron (B4.1).

## 2026-11-16 – Fas B, steg B5.2: bilens nätladdning i plan B (v0.9.79)

**Bakgrund:** mätningen ovan – 11 av 16 kWh strypt planerad laddning kom från Amina 8 A på L1 ("billig timme", C05), som plan B inte såg.

**Ändring:** `DPPlanner.build_plan(ev_demand=...)` schemalägger bilen efter batteriplanen: billigast först före deadline, i kvartar där batteriet inte laddar (som V:s P16). Räcker de inte tar bilen även batteriets laddkvartar och batteriplanen byggs om med bilen som `cap_only_loads` – bara i fasgränsen, inte i energibalansen (exekutorn laddar aldrig ur till bilen; huslasten räknas utan bilen). Behovet (`coordinator._plan_b_ev_demand`): bil med deadline som V (16 A × faser); annars, under C05:s villkor (lite sol idag/imorgon), 8 A till nästa 07:00 med behov (mål − SOC) × kapacitet, eller alla kvartar fram till 07:00 om det är okänt. Användaren valde 8 A och 07:00. När plan B styr följer exekutorn plan B:s `ev_charge_w` och `EnergyState.plan_owns_ev_grid` stänger av C05. Solladdning av bilen och fasskyddet oförändrade; V-läget oförändrat.

**Verifiering:** `tests/test_dp_ev_schedule.py` (6 tester): bilen undviker batteriets laddkvartar, en hel natts bil sänker laddtaket till ≤ 3,7 kW i delade kvartar (utan bil > 7 kW), C05 kvar under V och av under plan B, plan B-kvart ger 8 A. Backtesterna oförändrade (bilen är bortrensad ur datan) – nyttan verifieras live en natt med bilen inkopplad.

## 2026-11-17 – Fas B, steg B5.3: exekutorn för plan B klämmer bara mot fysiken (v0.9.80)

**Problem (HANDOFF.md 4.6):** `apply_plan_executor` hade kvar policy som planen redan avgjort: `econ_peak` (köp ≥ 1,2 × billigaste 12 h stoppade planerad nätladdning och laddade ur – 12 nov 10:26), `prefer_sell` (sälj ≥ `sell_solar_min_price` 0,80 och SOC ≥ kvällsmålet exporterade oplanerat överskott) och kvällsmålet från `_auto_mode`.

**Ändring:** `DayPlan.planner` ("v"/"dp"); plan B:s kvart går till `EnergyController._execute_dp_slot`. grid_charge = planens effekt + verkligt överskott; solar_charge som v0.9.78; export = |plan| + husets underskott ned till min-SOC; cover_load/idle: verkligt underskott täcks (inte vid `hold_battery`), oplanerat överskott > 100 W lagras om sälj < V_charge, annars säljs det. Max-SOC stoppar laddning. V-planen går den gamla vägen (oförändrad) tills V tas bort i B5.4; `_auto_mode`:s batteripolicy (steg 4) och `sell_solar_min_price` städas då.

**Mätning (plan B, lagerjusterat):** sommar 205,45 → 212,95; vinter 1 357,44 → 1 357,69; utan facit 27 okt–10 nov 320,10 → 321,80; 10–14 nov 129,37 → 129,86. V oförändrad 147,80 / 880,70. Sommar per orsak: 62 kvartar där överskott nu säljs (sälj ≥ V_charge) −34,57 kr nettokostnad, följdeffekt (mindre lagrat) +28,47 kr, slut-SOC 94,1 → 96,2 %. `econ_peak` förekom inte i sommarhistoriken på plan B:s nätladdning.

**Verifiering:** `tests/test_dp_executor.py` (8 tester; econ_peak-fallet laddar ur på V-vägen och laddar på plan B-vägen).

## 2026-11-17 – Fas B, steg B5.4.1: plan B är enda planeraren (v0.9.81)

**Beslut:** V-planeraren tas bort. DP har styrt sedan 2026-11-10 (B5.1) och slagit V både i backtest och mot verkligt utfall (2026-11-14). Användaren valde att ta bort `plan_b_*`-sensorerna och låta de vanliga plansensorerna visa DP-planen; historiken i `plan_b_*` slutar.

**Ändring:** koordinatorn bygger bara DP-planen (samma villkor som plan B: utgången plan, nya priser, nytt Legionella-fönster). `select_active_plan()` → `plan_if_fresh()`: en plan äldre än `valid_until` + 15 min släpps och kontrollerns regler utan plan styr (inte V). Bilens nätladdning kommer bara från planen; V:s deadline-schema och C05 ("billig timme") borta, flaggan `plan_owns_ev_grid` borta, etiketten "plan". `EnergyPlanner` och V:s påslag (`_uncertainty_markup`, `_drought_markup`, `_simulate_drought_days`, `_GRID_CHARGE_SOLAR_BLEND`) borta; `energy_planner.py` har bara `DayPlan`/`PlannedSlot`. Väljaren, sensorn för aktiv planerare och `plan_b_*` tas bort ur entitetsregistret vid start (`__init__._remove_retired_entities`). Planloggens poster är DP-planen med `planner` och `daily_load_kwh_by_date`. Backtesten kör bara DP, `--load-level calib` standard. Tester som bara gällde V borttagna; sommarens regressionstest mäter DP:s lagerjusterade besparing (212,95).

**Kvar till B5.4.2:** `DayPlan.planner` och V-grenen i `apply_plan_executor` (oåtkomlig i drift), `_auto_mode`:s batteripolicy (steg 4) och `sell_solar_min_price`, samt HA-inställningen `cycle_cost_sek_kwh` som ingen läser längre (DP har egen 0,10). Väderprognosen hämtas fortfarande, men bara för prognosdygnens medeltemperatur.

**Mätning:** backtesterna oförändrade på öret: sommar 212,95, vinter 1 357,69, utan facit 27 okt–10 nov 321,80, 10–14 nov 129,86 (lagerjusterat). Max-SOC-invarianten i sommarbacktesten håller nu (DP-vägen laddar inte vid max) och är inte längre xfail.

## 2026-11-18 – Fas B, steg B5.4.2: batteriets överskottsandel från planen, steg 4 borta (v0.9.82)

**Mätning före ändring (backtestens sim-bana, mätskript i sessionens scratchpad):** steg 4:s förslag (ladda inte om sälj ≥ `sell_solar_min_price` 0,80 och ≥ 0,9 × billigaste köp) jämfört med planens regel. Sommar: 107 av 377 överskottskvartar skilde sig (73 där planen lagrar men steg 4 trodde att den inte gjorde det); energi under pvmaxcomp-taket 109,6 → 62,3 kWh; dumpens täckningsvillkor slår om i 58 kvartar. Vinter: 740 av 892; 112,8 → 11,2 kWh; 66 kvartar. Avvikelserna mellan regeln och exekutorns faktiska laddning (15/191 kvartar) var alla grid_charge/solar_charge där planens nätdel läggs ovanpå hela överskottet – ofarligt för andelen. Backtesten matar inte `plan_marginal_value_charge_sek_kwh` till kontrollern, så dumpens huvudregel slår aldrig till där (0 dumpkvartar); driften matar den.

**Beslut (användaren):** en delad funktion i stället för en kopia av regeln. `plan_surplus_charge_w(action, v_charge, sell, surplus, can_charge, max_w)`: laddande kvart → allt, export → inget, övriga → allt om överskott > 100 W och sälj < V_charge, ingen plan → allt. Används i `_execute_dp_slot` och i `_auto_mode` (förtur före EV-loopen när Sonnen faktiskt laddar > 100 W, sedan andelen efter EV).

**Ändring:** exekutorns V-gren, `DayPlan.planner`, `_auto_mode`:s kvällsmål/kvällsfyllning/`prefer_sell`/`wait_solar`/opportunistisk nätladdning/econ-peak-egenförbrukning, `sell_solar_min_price`, `evening_min_soc`, `ControlDecision.evening_target_soc`, `switch.sem_opportunistic_charge` (registerstädning), `cycle_cost_sek_kwh` ur config flow och const borttagna. Utan plan: ladda överskott, täck underskott; batteritexter i beslutet bara utan plan ("(ingen plan)"), annars skriver exekutorn "Plan <åtgärd>: …".

**Efter ändringen:** kvarvarande skillnad mellan kontrollerns andel och exekutorns är (a) mätartefakt (V_charge från föregående plan i skriptet) och (b) kontrollerns överskottsrättning med nätexport (`min(sol, export + laddning − urladdning)`), som exekutorn inte har – den ger pannan/dumpen mindre, aldrig dubbelräknat. Att ge exekutorn samma rättade överskott ändrar batteribeteendet och är ett eget beslut.

**Mätning:** backtesterna oförändrade på öret (sommar 212,95, vinter 1 357,69, utan facit 321,80, nov14 129,86, lagerjusterat). pvmaxcomp och dump ingår inte i backtestens kostnad – utvärderas live.

## 2026-11-18 – Fasvarningar på L2: reglering, inte överlast (v0.9.83)

**Utredning:** 38 varningar "Pass 0: fas L2 import överskriden 15,1–20,1A (max 15,0A)" 04:42–06:09 (HA på v0.9.80). Elmätaren (`sensor.elmatare_current_l2`, 5-minutersstatistik): snitt 15,0–15,2 A i varje fönster 04:00–06:15, max 16–18 A (18,0 A 05:15–05:25), huvudsäkringens 20 A aldrig nådd. L1/L3 10–11 A. L2 bar värmepumpens kompressor (`sensor.ivt_phase_a_current` = L2, 4–6 A) och ~6 A på Elmhus kanal B. Varningen grindades på uppmätt > `max_current_effective` (15 A = regleringsmålet) men skrev ut `phase_current` = uppmätt + (nytt kommando − förra)/3, alltså med planens ostrypta 8 kW – "20,1 A" var aldrig uppmätt. Strypt laddning mot planen: timmarna 04/05/06 plan 8,0/5,7/2,6 kW, exekutor 6,7/4,7/2,4 kW (≈ 2,5 kWh, delvis flyttad till senare kvartar när planen byggs om).

**Ändring:** varning bara när uppmätt ström > `max_current` (konfigurerade 17 A); texten visar uppmätt och med beslutet. "Inget mer att strypa" samma regel. Ingen ändring i regleringen.

**Öppet:** värmepumpens last på L2 stryper nattladdningen (alternativ C, fasobalans i planens laddtak – mätt och bortvalt 2026-11-16 då bilen dominerade). Tas upp igen bara på användarens begäran.

## 2026-11-18 – Fas B, steg B5.4.3: städning (v0.9.83)

`np.float64` → `float` i planens slots (`target_power_w`, `battery_soc_est_pct`). Slottider i plansensorns attribut minutupplösta (15,4 kB live med 97 slots före ändringen; bilens `ev_charge_w` kan lägga till några hundra byte). `_fetch_weather_forecast` → `_update_forecast_temps` (bara dygnsmedeltemperaturen), `_daily_load_kwh_by_date` borta, `EnergyState.load_shape_p75`/`sun_next_*`/`battery_avg_cost_sek_kwh` borta. Backtesterna oförändrade på öret. Fas B är därmed klar; nästa är fas C (struktur) enligt HANDOFF.md.

## 2026-11-19 – Snötäckta solpaneler (v0.9.84)

**Utfall 19 nov:** första snön. Panelerna gav 0,7 kWh mot Solcast 6,0 kWh (12 %), −4,2 °C. Planen räknade med sol mitt på dagen (urladdning 377–755 W, solladdning 09:30); exekutorn täckte i stället det verkliga underskottet (1,5–3,3 kW/h mot planens 0,6–1,8) och batteriet var tomt 19:45 i slutet av kvällstoppen. Kvällens plan för 20 nov: nätladdning bara till ~21 % och ~9 kWh sol 09–13 till kvällstoppen 15–19 – med kvarliggande snö köps den toppen för ~4 kr. Produktionskvoten (3 dygn) visade 1,35 och DP använde den inte; V:s snöskydd (påslag på V, `_simulate_drought_days`) försvann i B5.4.1.

**Beslut (användaren):** snödetektering som räknar ned planens sol, inte en manuell brytare.

**Ändring:** `solar_snow.py` (ren logik). Täckt: dagens faktiska/prognos hittills < 0,30 (prognos ≥ 1 kWh) och ≤ 0 °C. Fri: senaste timmen ≥ 0,50 av prognosen (≥ 0,3 kWh), eller dagens kvot ≥ 0,30. Framåt: SMHI dygnsmax ≥ 1,5 °C → fri; snö (`snowy`, `snowy-rainy`) inom −5…+5 °C → täckt med 0,15; dygn utan prognos ärver. DP: `solar_factor_by_date` multiplicerar `s.solar_kwh`; morgondagens underskott (utan priser) får också faktorn. Planen byggs om direkt när täckningen ändras. Tillstånd i `.storage/smart_energy_manager_snow`.

**Känd svaghet:** en mulen dag i minusgrader som Solcast missat räknas som snö tills panelerna ger halva prognosen en timme eller SMHI visar töväder. Kostnaden är då nätladdning som solen hade kunnat ersätta.

**Mätning:** backtesterna oförändrade (de matar inga faktorer, och backtestens solprognos är utfallet). Test: med 2,6 kr natt, 4,2 kr kväll och 20 kWh sol i morgon nätladdar planen 17,6 kWh med sol och 29,6 kWh med faktor 0,12. Utvärderas live.

## 2026-11-20 – Snödetekteringen: första dygnet och pendling (v0.9.85)

**Utfall 20 nov:** snöplanen nätladdade ~16 kWh 00:30–06:00 för 2,44–2,55 kr (före v0.9.84 ~4 kWh) och täckte morgontoppen ur batteriet. Panelerna gav 0,7 kWh fram till 10:33; snön gled av ~10:45 och detekteringen släppte 10:56 (senaste timmen ≥ 50 %). Solladdning 11:00–13:15, dygnet 15,0 kWh mot Solcast 14,7, batteriet 51 % kl 19. Kostnaden för att ha räknat med snö var liten: nattens ~2,5 kr / 0,85 ≈ 3,0 kr mot kvällens 3,0–3,4 kr, och energin ligger kvar i batteriet.

**Bugg:** 10:56–11:00 bytte planen fem gånger mellan "vilar" och "håller batteriet". Fri-regeln (senaste timmen) släppte täckningen; nästa cykel täckte dagskvoten (morgonens snö, < 30 %) igen. **Ändring:** `SnowState.cleared_on`; fri samma dag täcks bara av senaste timmen (< 30 % av prognosen, ≥ 0,3 kWh, ≤ 0 °C). Sparas i Store. Test spelar upp förloppet.

## 2026-11-21 – Städrelease och golvvärmetest (v0.9.86)

**Min/max-SOC-numren:** listan 20 nov påstod att numren bara når kontrollern och inte överlever omstart. Fel: `_persist_to_options()` skriver till `entry.options`, uppdateringslyssnaren laddar om integrationen och DP-planeraren byggs med det nya värdet. Bara beskrivningstexterna var fel (automatisk sänkning före negativa priser, kvällsmål) och är rättade.

**"+" i beslutstexten:** exekutorn skriver `{power_w:+.0f}W`; sensorns regex tog bara `-?\d+W`, så "+0W" blev "+".

**Faser:** kompressorn på L2 bekräftad av användaren och mätt natten till 20 nov (`ivt_phase_a` 5–9 A snitt, max 14,5 A, L2 reglerad kring 15 A medan L1/L3 hade 6–10 A ledigt – underlag för alternativ C). Patronens L1/L3 inte sedd köra.

**Golvvärmetest 20–21 nov:** se docs/golvvarme_styrning.md 4.6. Börvärdet 21,5 → 19 °C kl 22–01 sänkte framledningen ~4–5 K, huset föll 0,2 K, ~2 kWh värme flyttades till återhämtningen 01–03 utan nettobesparing.

## 2026-11-23 – Golvvärmestyrningen (steg 7) läggs på is

**Underlag:** G0-testet 22 nov (docs/golvvarme_styrning.md 4.7). En kvällssänkning (15:30–21, `seltemp` 19 och rumsbörvärden −1 K) sparar ~2,9 kWh el. Återhämtningen de följande tre timmarna kostar ~2,5 kWh och natten därefter ~0,3 kWh.

**Räkning:** profilen spelades upp mot spotpriserna jan–apr 2026 (`testdata/history_jan_apr2026`, 109 dygn med ute < 8 °C). Den räknar med perfekt framförhållning, en sänkning per dygn och att den bara körs när den lönar sig. När batteriet täckte timmen (nätimport ≤ 0,3 kW) värderas elen till nattladdningens pris (snittet av de fyra billigaste timmarna det senaste dygnet / 0,9) i stället för spot.

| Variant | Lönsamma dygn | Värde jan–apr |
|---|---|---|
| Fast 15:30–21, utan batteri | 105 | 107 kr |
| Fast 15:30–21, med batteriet | 77 | 30 kr |
| Bästa fönstret per dygn, utan batteri | 109 | 140 kr |
| Bästa fönstret per dygn, med batteriet | 108 | 66 kr |
| Bästa fönstret, minst 1 kr per tillfälle, med batteriet | 20 | 26 kr |

Kvällspriset (16–21) låg minst 0,5 kr över återhämtningstimmarna (21–24) 18 dygn och minst 1 kr 2 dygn. Bästa enskilda dygn: +5,8 kr utan batteri, +1,3 kr med.

**Beslut:** batteriet tar redan kvällstoppen, så golvvärmens lager är värt ~70 kr för jan–apr och grovt ~100 kr för en hel uppvärmningssäsong. Det är under gränsen 200 kr per år, och då är förluster, husets kvarvarande underskott (0,25 K kallare nästa morgon) och komforten inte medräknade. **Steg 7 byggs inte.** `heat_planner.is_preheat_profitable()` och `elpatron_avoidance_setpoints()` får ligga kvar okopplade. Frågan tas upp igen om prisskillnaden mellan kväll och natt växer (mer än ~30 dygn per vinter med minst 1 kr) eller om batteriet byts mot ett mindre.

**Förvärmning:** förvärm aldrig när Solcast väntar sol. Den 22 nov köpte förvärmningen 08–11 ~1,6 kWh el extra, och solen värmde ändå rummen till börvärdet mitt på dagen.

**Elpatronen:** `auxheaterstatus` visade heating två gånger 22 nov (10:19–10:37 och 20:40–21:37) med `auxheaterlevel` 0 % och 0,0–0,2 A på L1/L3. Status-flaggan räcker inte för att avgöra om patronen går. Använd nivån eller fasströmmarna.

**Solcast-dämpning (HA-inställning, ingen kod):** ett berg skuggar panelerna från ~14 vintertid. Mätt 22 nov med azimut 126 (tidigare felaktigt −126, alltså sydost): 10–13 gav 0,95–1,01 av prognosen, 13–14 0,88, 14–15 0,17 och 15–16 0,14. Dämpning per timme satt 23 nov: 13 = 0,9, 14 = 0,15, 15 = 0,1, övriga 1,0. Ska tas bort när berget slutar skugga (februari–mars). Solcast-arkivet före 22 nov ~10:25 har fel azimut, och snölarmet 22 nov 09:22 var ett falsklarm av samma orsak.


## 2026-11-29 – Lagerjustering i "Besparing idag" (0.9.87)

**Underlag:** 11–28 nov gav "Besparing idag" 342 kr på 18 dygn, men dygnen svängde mellan −31 och +84 kr. Minusdygnen slutade med laddat batteri och följdes av ett plusdygn: 13/14 nov −18/+34, 15/16 nov −29/+29, 22/23 nov −31/+40. 29 nov visade −65 kr kl 11:34 efter att batteriet laddats 8 → 93 % (29 kWh à 2,2–2,3 kr). Summan över perioden var rätt eftersom SOC var 8 % både 10 nov 23:00 och 28 nov 24:00; det var dygnsfördelningen som var fel.

**Beslut:** lagret värderas till kostnad med batterikostnadsackumulatorn (nät till köppris, sol till säljpris – samma priser som referensen i trackern), och dygnets förändring läggs till kassaflödet. Nätladdning och lagrad sol blir då ≈ 0 kr samma dygn, och marginalen syns dygnet energin används.

**Förkastat:** värdering till DP-planens marginalvärde V. Det värderar lagret framåt (vad det kan bli värt), svänger med prisprognosen och skulle bokföra vinst innan den har uppstått. Backtestens värdering (periodens snittköp × √η) kräver hela periodens priser och går inte att använda löpande.

**Kända avvikelser:** ackumulatorn nollställs när SOC ≤ min-SOC + 5; resten (≈ 5 % av batteriet) skrivs då av som kostnad det dygnet och kommer tillbaka när den laddas ur. Manuell nollställning via tjänsten ger ett hopp samma dygn. Tracker och ackumulator delar upp sol/nät olika när batteriet laddar samtidigt som huset importerar (ackumulatorn: överskott = sol − huslast), så ett laddningsdygn hamnar nära men inte exakt på noll. Historik före 0.9.87 räknas inte om.

## 2026-11-29 – Fas C1: soltidsobservationen och pretakeover-marginalen bort (0.9.88)

**Underlag:** HANDOFF 5.2 – "if the DP reserve uses the measured pre-takeover deficit, keep the tracker and feed it; else delete both Stores". DP-planeraren tar `solar_takeover_dt` som argument men lägger den bara i `DayPlan` (dp_planner.py), och reserven räknas ur lastprognosen. Observationen (överskott > 0 i ≥ 15 min, senaste 14 dagar), 60/40-blandningen med Solcast och veckologgen över underskottet 30 min före övertagandet (~150 rader, två Stores) lästes alltså bara av planeringskortets text "Sol-takeover ~kl".

**Beslut:** observation, blandning och veckologg tas bort, Store-filerna raderas vid start. Solcast-beräkningen (första framtida slot där p10 ≥ gårdagens snittlast, fallback soluppgång + 3 h) behålls för kortet. Blandningen kunde dessutom flytta en morgondagstid till idag, eftersom den räknade om till minuter från midnatt och bara rullade fram ett dygn när tiden redan passerat. Samtidigt borttaget: `ControlDecision.ev_decisions`, `PriceSlot.net_buy_sek`, `PriceSchedule.is_best_opportunity_now` (inga anrop i repot).

## 2026-11-30 – Fas C2: `_async_update_data` uppdelad (0.9.89)

**Underlag:** HANDOFF 5.5 – funktionen hade vuxit till 560 rader (efter C1) med tio jobb i följd. Ordningen och alla sidoeffekter (Store-skrivningar, `_legionella_last_on_time`, temperaturmedel, dumpintegration) är oförändrade; varje steg är flyttat ordagrant till en egen metod. Huvudfunktionen är ~90 rader.

**Verifiering:** koordinatorn har inga enhetstester och backtesten går inte genom den, så gammal (HEAD) och ny koordinator kördes sida vid sida med en påhittad HA (MagicMock-hass, fasta sensorvärden, fyra cykler à 30 s per scenario) och jämfördes på EnergyState, ControlDecision, planens slots och alla tjänsteanrop. Sex scenarier: kväll med urladdningsplan, natt (idle → nätladdning), dag med 4,5 kW sol, Legionella på, kväll där exekutorn laddar ur 2 400 W, natt där den nätladdar 7 814 W. Alla identiska. Skriptet (`c2_smoke.py`) låg i sessionens scratchpad och är inte incheckat.

## 2026-12-01 – Fasskyddet: laddramp efter Sonnens tapp (0.9.90)

**Underlag – 10 dygn (21 nov–1 dec), timmar med någon fas > 17 A:** 19 timmar. 13 under nätladdning (6 av dem > 20 A), 5 utan batteriladdning (huset och värmepumpen själva, bl.a. 24,8 A 29 nov 17:00), 1 med delvis laddning (24,0 A 22 nov 08:00, G0-testet).

**Natten till 1 dec, sampel för sampel (00:15–03:13):** Sonnen följde kommandot väl (408 laddsampel, 1,2 % mer än 500 W från kommandot) men släppte laddningen till 0 W på egen hand tre gånger: 00:15:31, 00:41:10 och ~01:04. Kommandot är baslinjen i fasberäkningen (C09), så fasskyddet trodde att ~3 kW gick, såg L2 falla till 10,7 A och lade hela glappet ovanpå:

| Tid | Kommando | Sonnen | L2 |
|---|---|---|---|
| 00:40:54 | 2 967 W | −3 033 W | 15,1 A |
| 00:41:10 | – | 0 W (eget tapp) | 10,7 A |
| 00:41:24 | 5 934 W | 0 → −5 936 W | |
| 00:41:40 | | −5 936 W | 20,2 A |
| 00:41:54 | 3 105 W | | 19,1 A |

Tappet ~01:04 gav samma hopp (0 → 7,6 kW) men med lägre värmepumpslast (L2 16,2 A). Topparna 00:23–00:25 (17,1–17,3 A) kom med batteriet stilla – värmepumpen (`ivt_phase_a` 15–16 A) och huset; SEM har då inget att strypa på L2. Laddentiteten bytte värde 00:41:01 (3 036) utan att SEM skrev, nio sekunder före tappet – orsaken till tappen ligger i Sonnen eller dess HA-integration och är inte utredd.

**Beslut:** laddningen får öka högst 50 W/s (1 500 W per 30 s-cykel) från min(senaste kommandot, Sonnens återläsning). Återläsningen kan bara bromsa ökningen, aldrig räknas in i fasbelastningen, så C09:s pendling (släpande sensor gav dubbelräkning) kommer inte tillbaka. Sänkningar sker direkt. Första anropet efter start saknar tidsbas och begränsas inte. Tappen loggas på info ("Sonnen laddar inte trots kommando …") för att kunna räknas.

**Förkastat:** större fasmarginal än 2 A – kostar ~690 W laddeffekt per ampere varje natt och hjälper inte mot toppar som huset och värmepumpen ger själva.

**Mätbarhet:** backtesten går i 15-minuterssteg (rampen tillåter 45 kW per steg) och påverkas inte; utvärderas live på antalet varningar och toppar > 17 A under nätladdning.

## 2026-12-03 – Fas C3: namnbyten, fas C klar (0.9.91)

`EnergyController._auto_mode` → `_compute_loads` (batteripolicyn är borta sedan B5.4.2; metoden räknar laster, EV, varmvatten och fasskydd) och `apply_plan_executor` → `apply_battery_plan`, enligt HANDOFF fas C. Äldre poster i decisions.md och changelogen behåller de gamla namnen. sensor.py som tabell (HANDOFF "low value, do last") görs inte: risken att `unique_id` eller attribut ändras och historiken i HA tappas väger tyngre än ~500 rader.

Laddrampen (0.9.90) natten 2→3 dec: nätladdning 22:45–00:59, kommandot ökade i steg om högst 1 501 W, inga tapp från Sonnen 22:45–00:15, fasmax L1 12,9 / L2 15,4 / L3 13,9 A. Info-raden om tapp syns inte i HA:s logg med standardnivån (warning).

## 2026-12-08 – Sonnens tapp loggas som varning (0.9.92)

Info-raden från 0.9.90 syntes inte med HA:s standardnivå (se 2026-12-03), och villkoret "två kommandon > 1 kW och återläsning < 50 W" slår även till de första cyklerna efter en start, eftersom Sonnens återläsning släpar 30–180 s. Varningen kräver nu dessutom att föregående cykels återläsning var > 1 kW, alltså övergången laddar → 0 W. Det ger en rad per tapp utan att skräpa ner loggen.

**Spår till orsaken:** Sonnen svarade `401 Unauthorized` på SEM:s skrivning av laddeffekten 5 dec 01:05:18 och 7 dec 01:05:11 (en misslyckad cykel vardera), och tappet 1 dec slutade ~01:05. Hypotes, inte bekräftad: Sonnen-integrationen eller batteriet förnyar sin token runt 01:05. Varningarna och 401-raderna jämförs över några nätter innan något ändras.

**Läget 4–8 dec:** besparing +86,54 (4 dec, kvällstopp 4–5 kr), −0,97, +7,66, −3,00 kr – spot 155–200 öre hela dygnet 5 och 7 dec, så cykling lönade sig inte. 30 dygn +583 kr. Nätladdning natten till 8 dec: L1/L3 stadigt 14,5–15,2 A; fyra korta toppar 19–23 A när patronen (L1/L3) startade, borta nästa cykel.

## 2026-12-16 – H0: golvvärmesänkning när batteriet är slut, och kompressorlarmet 3–16 dec

**H0 (zonstyrd sänkning vid höga priser):** analys 1 nov–16 dec i docs/golvvarme_styrning.md 4.8. Med fungerande kompressor (november) var en sänkning de timmar batteriet var slut värd 7 kr på 30 dygn med facit; utan batterivillkor 85 kr. **Beslut:** H1–H2 (zoner, prisstyrd sänkning) byggs inte; beslutet 2026-11-23 står sig.

**Kompressorlarm:** `sensor.boiler_lastcode` = `H01(5293) 03.12.2026 13:00 - now`, `sensor.boiler_hpactivity` = `compressor alarm`. Kompressorn (`ivt_phase_a`, L2) låg på 0,2 A i dygnsmedel från 4 dec, `boiler_hppower` 0; patronen (L1/L3, `auxheaterlevel` 24–54 % i dygnsmedel) värmde ensam. Värmepumpens el 4–16 dec ~1 050 kWh mot ~1/3 med kompressorn (COP ~3): **~700 kWh extra, grovt 1 500–2 000 kr**. Upptäcktes först i H0-analysen, 13 dygn efter. Larmet avslutades 16 dec 20:49 (återställt), kompressorn startade 20:50; ny kod `H01(5445) 16.12.2026 20:51 - now` med kompressorn igång. Kod 5293 och 5445 finns inte i installationsmanualen för AirModule. Fasvarningarna "inget mer att strypa" och topparna 19–23 A på L1/L3 från 5 dec var patronen.

**Plan: larmbevakning för värmepumpen (byggd i 0.9.93, notis till `notify.mobile_app_sm_s926b`)**

Mål: ett larm som stoppar kompressorn ska synas inom en halvtimme, inte efter två veckor.

1. **Upptäckt** (ren funktion, testbar utan HA):
   - *Larm:* `boiler_hpactivity` = `compressor alarm` i minst 10 min.
   - *Felkod:* `boiler_lastcode` slutar på `- now` (aktiv kod); koden och starttiden tolkas ur texten (`H01(5293) 03.12.2026 13:00 - now`). En aktiv kod medan kompressorn går (5445 den 16 dec) är bara information.
   - *Energikontroll* (fångar larm som inte syns i koden): senaste 24 h värmde patronen (`auxelecheatnrgconsheating` ökar, eller `auxheaterlevel` > 0) medan kompressorns elräknare (`nrgconscompheating`) stod still och utetemperaturen var över `mintempsilent`/kompressorns gräns. Legionella och varmvattnets patrondrift räknas bort.
2. **Avisering:** persistent notification i HA plus valfri `notify`-tjänst (konfigurerbar, t.ex. `notify.mobile_app_sm_s926b`), en gång när larmet börjar och en när det upphör, med kod, starttid och uppskattad merkostnad per dygn. Ingen återställning av pannan från SEM.
3. **Entiteter:** `binary_sensor` "Värmepump i larm" (attribut: kod, sedan, källa larm/energi), `sensor` "Patronens el senaste dygnet". Översättningar sv/en, konfigurationsnycklar för entiteterna (förval EMS-ESP-namnen ovan) och notify-tjänsten.
4. **Planen:** under larm är uppvärmningen ~3 gånger dyrare per kWh värme. Första steget ändrar inget i DP; lastprognosen följer redan den verkliga förbrukningen. Prövas separat om larm blir vanliga.
5. **Verifiering:** test som spelar upp 3 dec (larm), 16 dec (återställning + 5445 med kompressorn igång) och en vanlig Legionella-körning (patron utan larm, ska inte ge avisering). Skarpt: aviseringen provas med ett konstgjort tillstånd i HA (Developer Tools → States) innan den lämnas på.


## 2026-12-17 – Värmepumpslarm: återkommande utlösningar (0.9.94)

**Natten 17 dec** (efter återställningen 16 dec 20:49): H01(5445) kom och gick 00:20–01:30 med kompressorn igång. 01:54 H01(5463), därefter löste kompressorn ut **11 gånger 01:55–05:40** med A01(5514): "compressor alarm" i 30–40 s, "off" ~6 min, "heating" 5–15 min, larm igen. Normal drift från 05:46. Patronens uppvärmningsräknare ökade 3 kWh hela natten (3421→3424) och kompressorns räknare steg hela tiden (36385→36390), eftersom kompressorn levererade mellan utlösningarna. **Pumpen reparerades 10–11 samma dag**; A01(5408) 10:46–10:50 och pannans avbrott i HA 10:13–10:19 är reparationen. Efter den: vanliga cykler, inga nya koder.

**Varför 0.9.93 missade det:** inget larm varade 10 min (`ALARM_CONFIRM`), och energikontrollen kräver ≥ 5 kWh patron på 6 h med stillastående kompressor. Det är rätt för de två fallen den byggdes för, men en kompressor som löser ut var 15:e minut i fyra timmar är samma fel på väg, och inget skulle ha sagts.

**Beslut (användaren 2026-12-17):** tredje regel `återkommande`: ≥ 3 larmstarter (övergång till "alarm" i `hpactivity`) inom 2 h, oavsett längd. Larmstart = första cykel med larm; unavailable mellan två larmcykler räknas inte som ny start. Koderna som är aktiva under utlösningarna samlas (`trip_codes`). Upphör 2 h efter senaste utlösningen. Prioritet larm > återkommande > energi: ett 10-minuterslarm under återkommande-läget tar över, och när det återställs faller källan tillbaka till återkommande om ≥ 3 starter fortfarande ligger inom 2 h. Ingen merkostnad i notisen – patronen tar inte över när kompressorn startar om själv.

**Uppspelning av natten** (test `test_repeated_short_trips_raise_alarm_night_17_dec`, 30 s-cykler ur HA-historiken): larm 02:44 (tredje utlösningen), "sedan 17/12 01:55", koder H01(5463), A01(5514); upphör 07:40. Två utlösningar ger inget larm.

Samtidigt: "Elpatron uppvärmning senaste dygnet" hade `device_class energy` + `state_class measurement`, som HA varnar för. Device class borttagen (rullande dygnssumma, ska inte in i energipanelen).

**Notisen nådde fel telefon (samma kväll, 0.9.95).** Två Galaxy S24+ (SM-S926B) är registrerade i mobilappen: "Fredrik Mobil" (entitet `notify.sm_s926b`, ingen `notify.mobile_app_*`-tjänst) och en annan "SM-S926B" (`notify.sm_s926b_2` och tjänsten `notify.mobile_app_sm_s926b`). Testnotiser A (tjänsten) och B (`notify.send_message` mot `notify.sm_s926b`) visade att bara B når användaren. Notisfältet tömdes i HA i väntan på rättningen; 0.9.95 skickar via `notify.send_message` när fältet är en befintlig notify-entitet, annars som tjänst.

## 2026-12-20 – Golvvärmezoner (H1) och besparingssensorn byggs (0.9.98)

**Bakgrund:** H0 (docs/golvvarme_styrning.md 4.8) gav ~30–60 kr per säsong för en sänkning när batteriet är slut, under grinden 200 kr som H2 (prisstyrd sänkning) skulle kräva. Användaren vill ändå ha fasta sänkningar per zon för de rum som används sällan, och ett löpande mått på vad prisstyrningen hade varit värd.

**Beslut:**
- H1 = fasta sänkningar per zon på rumstermostaterna (Uponor `climate`), inte på pannans `seltemp`. Fem zoner med golv 17–20 °C; standardsänkning 0 och brytaren av, så inget ändras förrän användaren ställer in det.
- Rummets vanliga börvärde lagras i en Store. En handändring blir nytt normalvärde (efter 3 min fördröjningsfönster); återställning vid av, `manual` och urladdning.
- Värmeandelen räknas på `hvac_action = heating`, tidsviktad. PWM-attributet är ett steg, inte en andel (mätt 2026-11).
- Sensorn "Golvvärme – möjlig besparing" kör H0-modellen dagligen kl 06 på mätta timrader, och H2 tas upp först när säsongssumman passerar ~200 kr. Kontroll: 4 dec-exemplet ger 3 × 6,24 − 3,3 × 3,07 = 8,59 kr (`test_best_setback_matches_h0_on_4_dec`).

## 2026-12-20 – Skyddet före prispubliceringen (P05) behålls; planen förklaras i kortet (0.9.97)

**Bakgrund:** 19 dec 11:04 – 20 dec stod batteriet på 98–99 % utan urladdning. 19 dec kväll (köp 2,5–2,8 kr) och natten (2,4–2,7 kr) sparade planen batteriet till 20 dec (köp 2,9–3,36 kr) – rätt, eftersom ingen billig natt fanns att ladda om på (2,6 kr / 0,848 ≈ 3,1 kr per kWh i batteriet). 20 dec 09:30 visade kortet hela dygnet "idle": måndagens priser saknades, och DP värderar då lagrad energi upp till morgondagens väntade underskott (42 kWh → hela batteriet) till dagens högsta köppris 3,33 kr. En urladdning ger högst 3,33 × √η, så före ~13 kan planen aldrig ladda ur. Inget i kortet sa det.

**Utredning:** backtest med `--no-foresight` (morgondagens priser dolda till 13, som live), lagerjusterat:

| Variant | Sommar | Vinter jan–apr |
|---|---|---|
| Skydd, snitt 24 h (som nu) | 217,61 | 1 353,19 |
| Utan skydd, snitt 24 h (`--dp protect_unpublished=0`) | 217,61 | 1 342,14 |
| Repeat utan skydd (`--dp terminal_mode=repeat --dp protect_unpublished=0`) | 216,34 | 1 356,54 |
| Repeat + skydd (`--dp terminal_mode=repeat`) | 216,34 | 1 366,32 |

- Skyddet är värt +11 kr på vintern mot snittvärdering; sommaren påverkas inte (solen fyller morgondagens behov).
- "Dagens priser i morgon" (repeat) i stället för skyddet: +3 kr vinter, −1 kr sommar – inom bruset.
- Repeat + skydd: +13 kr vinter, −1 kr sommar, ~+12 kr/år. Det håller fortfarande batteriet före 13, så det ändrar inte det som syntes i kortet.

**Beslut:** skyddet behålls oförändrat; ingen ändring av slutvärdet för ~12 kr/år. `protect_unpublished` finns kvar som backtestparameter. I stället förklarar planen sig: `plan_summary()` → `DayPlan.summary` (kortet, "Plan: anledning", planloggen) och `protected_kwh`/`protect_price_sek`. Kortets "Kvällsmål" (V-planerarens reserv 8 %) ersatt med "Vid midnatt".

## 2026-12-24 – EV-reserven i batteriplanen tas bort (0.9.100)

**Iakttagelse 23 dec:** batteriet låg på 15–16 % från 17 till midnatt medan huset köpte för ~2,4–2,5 kr, trots att natten därpå kostade ~1,1 kr i köp. Planen 16:45 skulle ladda ur 16:45–18:45 (1,5 kW, 17 → 9 %). Kia valdes 16:58; planen 17:00 hade `reserv 5.0kWh` (min-SOC 2,5 + EV-marginal 2,5 kWh = 16 %) och kvällsurladdningen försvann. V föll från 2,19 till 1,77 och sedan 1,33 kr/kWh.

**Orsak:** `ev_reserve_margin_kwh` (standard 2,5 kWh) lades på reserven när en vald bil låg under SOC-målet och solprognosen var låg. Den är från V-planeraren, där den sparade batterienergi åt bilen. Sedan B5.2 schemalägger DP bilens nätladdning själv (natten 23→24 dec: 7,3 kWh i 16 kvartar), så reserven hindrade bara batteriet från att täcka huset. Bilens SOC-sensor står dessutom still när bilen sover (13 % hela natten), så villkoret "under målet" gällde hela kvällen.

**Kostnad:** ~2,4 kWh som inte laddades ur vid ~2,48 kr ersattes med nattel för ~1,15 kr / η ≈ 1,36 kr, minus cykelkostnad → ~2,5 kr den kvällen; återkommer varje kväll en bil väljs före kvällstoppen.

**Beslut:** reserven i DP är bara min-SOC (B3: reserv 0); inställningen `ev_reserve_margin_kwh` tas bort. Backtesten matade aldrig EV-reserven, så siffrorna är oförändrade.

## 2026-12-26 – Sonnens underhållsladdning; SEM fulladdar själv i god tid (0.9.101)

**Iakttagelse:** 14:51 startade Sonnen `INFO_BATTERY_CARE` (orsak Maintenance) när SOC nått 7 %, 2 603 064 s (30,1 dygn) efter senaste fulladdningen, och laddade med 9,9 kW. SEM beordrade samtidigt urladdning, utan effekt. Uppmätt fasström 14:50–17:33: L1 upp till 37,1 A och ~26 min över 20 A, L2 upp till 25,9 A, L3 17,1 A (huvudsäkring 20 A, höll). Elpatronen var av; SEM loggade "inget mer att strypa" men kunde inget göra. Köppris ~1,05–1,10 kr mot ~0,87 kr kommande natt, ~5 kr extra.

**Antaganden:** gränsen ~30 dagar bygger på denna enda händelse. 98 % natten 23→24 dec nollställde inte räknaren, så SEM går till 100 %. **Att verifiera:** att räknaren nollställs av kvällens laddning respektive av SEM:s egen. Gör den inte det försöker SEM igen tidigast efter 3 dygn.

**Beslut:** dag 23/28 och 100 % (bekräftat av användaren). Straff i DP (10 kr/kWh vid tidpunkten) i stället för ett fast fönster, så att planen själv väljer billigaste kvartarna och fasskyddet får stryka i dem. Extra VV behövde ingen spärr – fasskyddet räknar redan dess last; Legionella gjorde det inte.

**Utfall 28–30 dec:** underhållet pågick 26 dec 14:51 – 28 dec 18:53 (52 h). Batteriet stod på 98–99 % utan urladdning från ~18:00 den 26:e och slutade först när verklig SOC nått 100 %; räknaren nollställdes då. 30 dec nådde batteriet 100 % i vanlig drift och räknaren började om när nivån gick ner till 99 %. Tröskeln 99,5 % i `battery_care` behålls. Om 99 % räcker är okänt.
