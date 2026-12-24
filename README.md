# Sangoptager

Én Windows-app der erstatter hele det gamle setup (OBS + VLC + script):
den optager **mikrofon + det PC'en afspiller** (melodien) som to separate spor,
mixer dem med justerbar **lydbalance** og gemmer direkte som MP3 (320 kbps) i
sync-mappen — med præcis samme navngivning og MP3-tags som det gamle system,
så det eksisterende bibliotek ikke knækker.

## Sådan bruges den

1. Åbn **Sangoptager** — vinduet ligger altid øverst.
2. Første gang, og når appen beder om det: tryk **Stem mikrofonen**, syng det
   kraftigste sted i sangen, og drej på mikrofonens MIC-knap, til der står
   **Passer**.
3. Start melodien på PC'en, tryk **Optag** og syng. Under uret står der, hvordan
   stemmen ligger, og om melodien spiller.
4. Tryk **Stop** → skriv sangens navn → **Gem** (eller **Slet**).
5. Filen lander i `<sync-mappe>\ÅÅÅÅ-MM\` og synkroniseres af Nextcloud/Syncthing.

Lydbalancen står i gem-dialogen — mixet sker først, når der trykkes Gem. Med
**Auto-balance** slået til (standard fra v1.18.0) lægger appen selv stemmen
over melodien, og skyderen finjusterer derfra; se *Auto-balance* nedenfor.
**Lyt først** afspiller mixet med den valgte balance, før der gemmes. Var
stemmen eller melodien nær-stille under optagelsen (glemt mikrofon, musikken
spillede ikke), eller blev stemmen forvrænget, siger dialogen det, før der
gemmes. Alle sange loudness-normaliseres (EBU R128, kan slås fra under
Indstillinger), så afspilningslisten ikke hopper i lydstyrke. Crasher noget
undervejs, ligger de rå spor stadig klar, og appen tilbyder at gemme dem næste
gang den åbnes. Mellemrumstasten starter/stopper også optagelsen. Titel-feltet
foreslår eksisterende sangtitler fra biblioteket, mens der skrives. Forsvinder
mikrofonen midt i en optagelse (USB/Bluetooth), siger hovedvinduet det efter
2 sekunder; forsvinder **melodien** undervejs — typisk fordi lyden skiftede
til en anden højttaler — nævner gem-dialogen det bagefter. Er der under
500 MB fri diskplads, spørger appen inden optagelsen, og svigter disken
midt i det hele, siger hovedvinduet til med det samme. Appen kan kun køre i
én instans — endnu et dobbeltklik fronter bare det åbne vindue.
Fejlsøgning: `%APPDATA%\Sangoptager\app.log`.

## Stem mikrofonen (fra v1.19.0)

Forvrænget lyd kan ikke reddes bagefter. Den opstår i mikrofonen, når der
synges kraftigere, end dens A/D-omsætter kan måle, og det bestemmes af
mikrofonens egen **MIC-knap** (på Samson G-Track Pro den øverste af de tre).
Til og med v1.18.0 var rådet at skrue ned for mikrofonens niveau i Windows.
Det er en digital dæmpning efter mikrofonen: lyden bliver svagere, og
forvrængningen bliver siddende.

Stemningen virker som en guitarstemmer. Måleren har tre felter, *for lavt*,
*passer* og *for højt*, og teksten siger, hvilken vej knappen skal drejes.
Passer betyder, at de højeste toppe ligger **9-18 dB under loftet**. Når det
har passet i tre sekunder i alt, er mikrofonen stemt, og det bliver stående,
selv om der holdes en pause. Datoen vises i hovedvinduet. Blev en sang
forvrænget mindst tre steder, står der *skal stemmes*, og gem-dialogen har en
knap til det.

Under optagelsen viser den samme måler, hvordan stemmen ligger. Her er rådet
ved forvrængning **"gå lidt tilbage"** og aldrig at dreje på knappen: Auto-
balancen flytter hele sangen med ét tal, så et skift på knappen midt i sangen
ville kunne høres.

**Sådan kendes en skåret top:** Målt på ni rigtige sange fra en G-Track Pro
skærer mikrofonen af et sted mellem 0,93 og 1,0 af fuld skala, og toppen bliver
ikke helt flad, men hælder lidt. Et tjek på 0 dB, som i v1.18.0, så derfor kun
en mindre del af forvrængningen: 0,1-0,7 sekund pr. sang, hvor der nu findes op
til 63 steder. Appen ser i stedet på formen: mange samples i træk tæt på bølgens
højeste og et brat fald lige udenfor. En rund top falder altid blødt, uanset
hvor dyb tonen er. Af 109.600 buffere, der med sikkerhed var rene, tager reglen
fejl af 7. Tallene bag grænserne står ved `FLAT_SHAPES` i `audio/capture.py`.

Formen er den samme, når niveauet i Windows er skruet ned, og toppene derfor
ligger på fx 0,5. Højden på en skåret top er mikrofonens reelle loft, og måleren
regnes i forhold til det. Loftet huskes til næste sang og glemmes, når der
vælges en anden mikrofon. At Windows' niveau er en ren digital dæmpning efter
mikrofonen, er udledt og ikke målt; sangene er optaget med niveauet på 100 %.

Måleren viste til og med v1.18.0 to bjælker med dB-tal, farveskift og `KLIP`.
Den krævede, at man vidste, hvad -6 dB betyder, og den sagde ikke, hvad man
skulle gøre ved det.

## Rapportér en dårlig optagelse (fra v1.19.0)

**Optagelser** nederst i hovedvinduet er listen over det, der er optaget. Ud
for hver sang er der en knap, **Rapportér**: sæt kryds ved det, der var galt,
eller skriv det, og tryk Send. Appen lægger så en mappe i
`<sync-mappe>\_rapporter\` med de rå spor, MP3'en, `info.json`, loggen,
`rapport.txt` til mennesker og `rapport.json` til programmer.

Appen sender ikke selv noget. Det er synkroniseringen, der i forvejen flytter
sangene, der tager rapporten med, så der er ingen server, konto eller
adgangskode, der kan holde op med at virke. Mappen har en tom `.ndignore`, så
Navidrome ikke viser de rå spor som sange. Et script, der laver spillelister ud
fra mapperne, skal selv springe mapper med `.ndignore` over.

**Fra rapport til rettelse:**

1. Syncthing sender filerne i tilfældig rækkefølge. `rapport.json` har en liste
   over dem med størrelser, så modtageren kan se, om alt er nået frem.
2. `python scripts/rapport.py se <mappe>` måler på de rå spor og siger, hvad der
   er galt, og hvad der bør gøres: skårne toppe med tidspunkter, stille spor,
   huller i melodien, forskydning mellem stemme og melodi, og balancen.
3. Kan sangen reddes, laver `scripts/rapport.py ret <mappe> --ud sang.mp3` den
   igen fra de rå spor, evt. med `--balance` og `--flyt-melodi`. Den lægges oven
   i den gamle; stien står som `mp3` i `rapport.json`. Er det en fejl i appen,
   rettes den i koden, og optagelsen er prøven på, at det hjalp.
4. Skriv et kort svar i `svar.txt` i rapportens mappe. Når det er synkroniseret
   tilbage, står det ud for sangen under Optagelser.

Med en G-Track Pro ligger melodien 40-50 ms for tidligt i forhold til stemmen.
Det er målt på den svage musik fra hovedtelefonerne, som mikrofonen fanger, i fem
af ni rigtige sange; i de sidste fire var den for svag til et svar. Loopback
optager lyden, før den når ud i hovedtelefonerne, og der synges efter det, der
høres. Appen retter det ikke endnu.

Læg aldrig en rapport i GitHub-repoet. Det er offentligt, og en rapport
rummer en privat optagelse.

## Sådan virker det

**En optagelse går ikke tabt:** Fra Stop og til sangen ligger i sync-mappen,
er der ingen vej, hvor optagelsen forsvinder af sig selv.

- Fejler gemmet, uanset årsag, bliver optagelsen liggende, knappen skifter
  til "Gem eller slet", og en kopi af de rå spor lægges i arkivet i
  en mappe mærket `IKKE GEMT`. De kopier ryddes aldrig automatisk.
- Lukkes vinduet midt i en optagelse, stoppes den først, og gem-dialogen
  kommer frem. Lukkes det, mens der gemmes, gør gemmet sig færdigt, og vinduet
  lukker selv bagefter.
- Lukkes gem-dialogen med X eller Esc, mens prøvelyt bliver lavet, afbrydes
  prøvelyttet, og optagelsen venter stadig på Gem eller Slet.
- Dialogen om en ikke-gemt optagelse fra sidst har knapperne **Gendan** og
  **Slet**. Esc og X sletter ikke noget: optagelsen bliver liggende, og
  knappen spørger igen.
- Kan optagelsen ikke starte (lydkortet svarer ikke), ryddes det halve forsøg
  op, og næste tryk på Optag begynder forfra.
- To tryk på Optag/Stop inden for 0,4 sekund tæller som ét, og en holdt
  mellemrumstast gentager ikke. Tidligere kunne et dobbelttryk starte og
  stoppe en optagelse på under et sekund.
- De rå spor kopieres til arkivet, kontrolleres og slettes først derefter fra
  temp-mappen. En optagelse ligger altså enten hel i arkivet eller slet ikke,
  også hvis strømmen går midt i det. Lykkes det ikke, bliver sporene liggende,
  og næste tryk på Optag spørger, hvad der skal ske med dem. Går noget galt i
  oprydningen bagefter, meldes sangen stadig som gemt, for det er den.
- Lydbalancen flytter sig ikke med musehjulet eller Home/End/PgUp/PgDn, så den
  ikke ændres ved et uheld, mens der scrolles.
- Stemmes mikrofonen fra gem-dialogen, røres den ventende optagelse ikke, heller
  ikke hvis mikrofonen ikke kan åbnes.

**Normalisering:** Ved gem måles stemmen, melodien og hele mixet (EBU R128) i
ét gennemløb, og mixet får derefter **én fast forstærkning**, så det rammer
-16 LUFS. Forstærkningen ændres aldrig undervejs i sangen. En limiter (loft
-1,5 dBFS) sættes kun på, når toppene ellers ville gå over loftet. For en
optagelse med normalt niveau er resultatet det samme som før.

Til og med v1.16.0 klarede ffmpegs `loudnorm` normaliseringen. Den skifter
uden besked til en tilstand, der regulerer undervejs, når optagelsen er stille
og stemmens toppe høje, og så dykkede melodien, hver gang stemmen kom ind. Det
skete, da mikrofonen blev skruet ned efter klip-advarslen i v1.16.0.

Måletallene skrives i loggen ved hvert gem (`Måling: stemme … LUFS, melodi …
LUFS (forskel …), mix … LUFS, peak … → gain …`), så et skævt forhold mellem
stemme og melodi kan ses bagefter. Til og med v1.17.0 rettede appen ikke selv
på forholdet mellem de to spor. Det blev bestemt af mikrofonens niveau,
melodiens lydstyrke og lydbalancen: blev mikrofonen skruet ned, skulle
balancen flyttes tilsvarende mod Stemme. Fra v1.18.0 klarer Auto-balancen det,
når den er slået til.

Stemmen lægges altid midt i lydbilledet (mikrofonens kanaler midles til mono),
melodien bevares i stereo, og MP3'en er altid stereo 44,1 kHz, uanset hvilken
mikrofon der er valgt. Er optagelsen tavs eller for kort til at måle, gemmes
den uden forstærkning i stedet for at fejle, og en næsten tavs optagelse
løftes højst 24 dB. Fejler ffmpeg, står returkoden og hele fejlteksten i
`app.log`.

**Auto-balance (fra v1.18.0):** Slås til og fra under Indstillinger. (I v1.18.0
sad der en Auto-knap ved lydbalancen; skyderen og knappen er flyttet, så
hovedvinduet kun viser det, der skal bruges, mens der synges.) Den er slået til
som standard, også i en installation, der opdateres fra en ældre version, og
valget huskes. Skiftes der, sættes skyderen på midten, for den betyder noget
andet med Auto end uden.
Ved opdateringen sættes skyderen på midten, hvis den stod et andet sted: en
gammel balance var en kompensation uden Auto og ville ellers blive lagt oven i
det, Auto finder.

Med Auto måler appen ved gem, hvor højt der synges i forhold til melodien, og
flytter balancen, så stemmen ligger **6 LU over melodien** dér, hvor der
synges. Tallet er fundet ved lytning. På ni rigtige optagelser med den samme
balance lå stemmen fra 2 til 14 LU over melodien, alt efter hvor tæt der blev
sunget på mikrofonen, mikrofonens niveau og hvor højt videoen spillede. Mixet
om til +6 LU lød de godt, og Auto finder de samme balancer inden for 0,01.

Der måles kun i de sungne afsnit. Lydstyrken af begge spor aflæses hver
100 ms (400 ms-blokke som i EBU R128), og de blokke, hvor stemmesporet er over
sin egen relative gate (10 LU under gennemsnittet), tæller som sang. Et langt
instrumentalt intro eller outro påvirker derfor ikke resultatet. Forsvinder
melodien et stykke under sangen, tæller de stille blokke ikke med.

Skyderen er finjustering omkring det, Auto finder. Midten er præcis Auto, og
teksten over skyderen siger, hvilken vej den er flyttet, fx "Auto, mere
stemme". Står skyderen helt ude (kun stemme eller kun melodi), rører Auto den
ikke. Efter **Lyt først** står det i gem-dialogen, hvad Auto gjorde, fx "Auto
har skruet stemmen ned, så den passer til melodien". Tallet står i loggen.

Auto ændrer aldrig balancen undervejs i sangen: det er én fast flytning på
højst 12 dB ned eller 20 dB op. Grænsen opad var 12 dB til og med v1.18.0. En
stemt mikrofon giver en svagere stemme mod melodien, og så var 12 dB ikke
altid nok til at nå op over den. En sang med store udsving i melodien (stille vers, højt omkvæd)
rammes derfor kun i gennemsnit, og så kan skyderen stadig bruges. Er der under
5 sekunders sang, er melodien stille, mens der synges (a cappella), eller
fejler målingen, gemmes sangen med skyderens balance, som uden Auto. Målingen
er et ekstra gennemløb af sporene og koster et par sekunder ved gem og
prøvelyt. Resultatet står i loggen (`Auto-balance: stemmen … LU over melodien
i … s sang → flyttes … dB, balance … → …`) og i arkivets `info.json`.

**Synkronisering:** Melodisporet skal dække nøjagtig samme tidsrum som
mikrofonen — fra Optag til Stop. Det kræver to modtræk, fordi WASAPI-loopback
kun leverer data, mens der faktisk afspilles lyd.

For det første afspiller appen selv konstant, uhørlig stilhed på melodikildens
enhed, så længe der optages. Så har Windows altid noget at rendere, endpointet
sover ikke, og loopbacken leverer uafbrudt. (Fra v1.13.0 til v1.18.0 blev
   stilheden sendt til loopback-enheden, som ingen udgang har. Det fejlede ved
   hver optagelse, og kun udfyldningen herunder virkede.)

For det andet — som sikkerhedsnet, hvis det skulle svigte — sammenlignes ved
hver buffer den forløbne tid med hvor meget sporet har modtaget. Mangler der
over et halvt sekund, fyldes hullet med stilhed. Tærsklen er sat højt med
vilje: buffere leveres nogle gange i små bundter, og en lavere grænse ville
indsætte stilhed, der aldrig var der. Uden dette forsvandt sekunderne fra en
pause i videoen helt ud af sporet, og resten af sangen lå for tidligt — hvilket
ramte omkring hver tiende optagelse.

Mixet forskyder aldrig noget. Tre tidligere forsøg på at rette timingen dér
gjorde det kun værre — ADC-tidsstempler uden fælles nulpunkt (v1.3.0–v1.6.0),
sporlængde-differencen (v1.9.0, som også indeholdt pausen efter musikken
stoppede) og en målt forskydning med for lavt loft (v1.10.0). Problemet hørte
hjemme i optagelsen. Disk-skrivning sker i en
separat tråd, og tabte buffere (overbelastet PC) udløser en advarsel i
gem-dialogen.

**De rå spor:** Fra v1.19.0 gemmes stemme og melodi hver for sig for **alle**
optagelser i `%APPDATA%\Sangoptager\raa_spor\`, så en skæv optagelse kan
re-mixes i stedet for at skulle synges om. Før var det de seneste 10 i højst 14
dage, og så var sporene ofte væk, når nogen opdagede, at en sang lød forkert.

Sporene pakkes som FLAC, der fylder omkring det halve af WAV og ikke ændrer en
eneste sample. WAV-filen slettes først, når FLAC-filen er læst tilbage og
kontrolleret. En sang på fire minutter fylder anslået 40-60 MB, altså omtrent
4-6 GB pr. 100 sange. Er der **under 10 GB fri** på disken, slettes de ældste
spor, til der er plads igen: ved start og efter hvert gem. Den nyeste optagelse,
kopier mærket `IKKE GEMT` og mapper, appen ikke selv har lavet, slettes aldrig,
og MP3'erne i sync-mappen røres ikke. Under Indstillinger står, hvor mange der er, og hvor meget de fylder.

**Selv-opdatering:** Appen tjekker GitHub Releases ved opstart. Er der en ny
version, vises et banner med "Opdatér nu" — appen downloader, verificerer
zippens SHA256 mod releasens `.sha256`-fil, udskifter sig selv og genstarter.
Mangler `.sha256`-filen i releasen, installeres der ikke, og banneret viser
"Hent manuelt" i stedet for en knap, der kun kan fejle.

Appen genstarter aldrig midt i noget. Er der trykket Optag, mens opdateringen
blev hentet, venter installationen: banneret siger, at den nye version er
hentet, og knappen "Installér nu" bliver først aktiv, når optagelsen er gemt
eller slettet. Kan den nye version ikke startes efter udskiftningen, skifter
banneret til "Hent manuelt" i stedet for at blive stående på "Genstarter…".
Bannerets tekst ombrydes, og vinduet giver banneret plads, så det ikke klemmer
resten sammen i et lille vindue.

Tjek og download går over HTTPS med **Windows' egen certifikatkontrol** (pakken
`truststore`), den samme som browseren bruger. Pythons indbyggede kontrol
kender kun de rodcertifikater, der tilfældigvis allerede ligger i Windows'
lager, og hos brugeren fejlede hvert andet tjek derfor med "unable to get
issuer certificate", uden at det kunne ses andre steder end i loggen. Virker
Windows' kontrol ikke, prøves de rodcertifikater appen selv har med
(`certifi`) og til sidst Pythons egen. Certifikatkontrollen slås aldrig fra,
og loggen siger hvilken vej der virkede.

Den installerede version står i **øverste venstre hjørne** ved siden af navnet,
så man altid kan se, om en opdatering rent faktisk er slået igennem. Vil man
ikke vente på næste opstart, ligger der et **"Søg nu"** under
Indstillinger, som svarer med det samme — også når alt er opdateret. Skete
udskiftningen ikke — updateren fejlede i tavshed — opdager appen det ved næste
opstart og skifter banneret ud med "Hent manuelt", der åbner download-siden,
i stedet for at tilbyde den samme opdatering igen og igen. Banneret kommer
ved hver opstart, indtil den nye version faktisk kører.

Opdateringen rammer **den mappe appen faktisk kører fra** (`sys.executable`),
ikke en hardkodet sti — så en genvej på skrivebordet peger på samme exe
bagefter og bliver ved med at virke, uanset hvor mappen ligger. Kun appens
egen `_internal\`-mappe spejles (`/MIR`); selve programmappen kopieres
additivt, så filer man selv har lagt der ikke slettes. Kan mappen ikke skrives
(fx `C:\Program Files`), siger banneret det i stedet for at hente forgæves.
Selve udskiftningen sker i **appens egen proces**. Tidligere klarede en
bat-fil det med robocopy, men den fejlede hver eneste gang hos brugeren,
selvom appens egen skrivetest i samme mappe lykkedes — netop mønstret for
Windows' Kontrolleret mappeadgang, der beskytter bl.a. Dokumenter mod
fremmede processer. Filer i brug kan ikke overskrives, men de kan omdøbes:
den gamle udgave flyttes til `.gammel` og ryddes ved næste opstart. Fejler
noget undervejs, rulles alt tilbage, så installationen aldrig efterlades
halvfærdig, og appen kører videre som før.

Oprydningen sletter kun de filer, udskiftningen selv har flyttet til side. De
skrives i `opdatering_udskiftede_filer.json` i programmappen, før noget røres.
Andre filer, der tilfældigvis har `.gammel` i navnet, bliver liggende, og en
sikkerhedskopi slettes ikke, hvis originalen mangler.

**Indstillinger:** valg af **mikrofon** og **melodikilde** (hvilken højttaler
melodien afspilles på), sync-mappe, kunstnernavn, normalisering, Auto-balance og
manuelt opdaterings-tjek. Alt gælder, når vinduet lukkes, og gemmes i
`%APPDATA%\Sangoptager\config.json`. Skift til Syncthing = peg bare
sync-mappen et andet sted hen.

**Udseendet (fra v1.19.0):** Farverne betyder altid det samme. Blå er det, man
kan trykke på, grøn er kun *Passer*, og rød er kun forvrængning, fejl og den
lille lampe under optagelse. Der står altid et ord ved farven, så den aldrig
bærer beskeden alene. Skriften er Atkinson Hyperlegible Next (SIL Open Font
License, ligger i `sangoptager/ui/fonts/`), som er tegnet til at være let at
læse for folk med nedsat syn, og ingen tekst er under 16 px. Knapperne bliver
liggende samme sted, uanset hvad der vises. Er skærmen lav (1080 pixels ved
175 % giver kun omkring 530), får advarslerne i gem-dialogen og rækkerne i
Indstillinger en rullebjælke, så Gem og Færdig altid kan nås.

## Filformat (kompatibelt med det gamle bibliotek)

- Filnavn: `INVDATO_INVTID_Titel.mp3` — dato/tid er "inverteret" (9999-år osv.)
  så nyeste optagelse sorterer først alfabetisk.
- Mappe pr. måned = album: `2026-07\`
- ID3-tags: titel, album=`ÅÅÅÅ-MM`, kunstner (standard "Far"), dato,
  tracknummer hvor **nyeste = 1**. Hele månedsmappen gennemgås ved hvert gem,
  men kun filer med forkerte tags skrives — så Syncthing og Navidrome ikke
  skal re-synkronisere hele måneden, hver gang der gemmes én sang.
- Syncthings konfliktkopier (`…sync-conflict-….mp3`) ignoreres, så de hverken
  får tracknumre eller dukker op som sange i biblioteket.

## Udvikling (macOS/Linux)

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest tests/
.venv/bin/python run.py   # GUI — kun mikrofon; systemlyd-optagelse er Windows-only
```

## Bygning til Windows

### Automatisk (GitHub Actions — anbefalet)

Hvert push til `main` bygger appen på en Windows-runner i skyen: tests køres,
ffmpeg hentes og bundles, og den færdige app uploades som artifact
(**Actions-fanen → seneste kørsel → "Sangoptager-windows"**).
Zippen indeholder ALT — Python, Qt, lydbiblioteker og ffmpeg — så på
mål-PC'en er det bare: pak ud → dobbeltklik `Sangoptager.exe`.

Før noget udgives, starter workflow'en den byggede exe med `--selvtest`. Den
importerer alle appens moduler, finder den bundlede ffmpeg, mixer to korte
toner til en MP3, tagger og læser den igen, prøver at auto-balancen kan læse
den bundlede ffmpegs måleblokke, pakker et spor som FLAC, indlæser skriften,
opretter appens dialoger uden at vise dem og bygger de SSL-kontekster updateren
bruger. Hvert trin skrives som
en linje i kørslens log. Fejler ét, stopper kørslen, og intet udgives. Testene
i `tests/` kører mod kildekoden og kan ikke opdage, at PyInstaller har glemt
et modul eller en datafil; det kan selvtesten.

**En udgivelse** laves ved at bumpe `__version__` i `sangoptager/__init__.py`
og merge til `main`. Workflow'en opretter selv tag, release,
`Sangoptager-windows.zip` og `.sha256`-filen. Lav ikke tags i hånden: finder
workflow'en et `v…`-tag uden et release, stopper den. Reglerne står i
`CLAUDE.md`.

**Et prøvebyg uden udgivelse:** Actions-fanen → "Byg Windows-app" →
*Run workflow* → vælg grenen. Det bygger og selvtester grenen på Windows og
lægger zippen som artifact, men rører hverken tags eller releases.

Pull requests får desuden testene kørt på Linux (`.github/workflows/test.yml`).
Python og pakkerne i bygget er låst i `constraints-build.txt`, så et merge
ikke af sig selv trækker en ny Qt eller PyInstaller med ud til brugeren.

Bemærk: Første gang appen startes, kan Windows SmartScreen advare, fordi
exe'en ikke er kodesigneret — vælg "Flere oplysninger" → "Kør alligevel".

### Manuelt

På en Windows-maskine med Python 3.11+:

```bat
py -m venv .venv
.venv\Scripts\pip install -e .[build]
:: Hent ffmpeg (essentials-build) fra https://www.gyan.dev/ffmpeg/builds/
:: og læg ffmpeg.exe i resources\
.venv\Scripts\pyinstaller build.spec
```

Resultatet ligger i `dist\Sangoptager\` — kopiér mappen til fars PC og lav en
skrivebordsgenvej til `Sangoptager.exe`. Ingen OBS, VLC eller Python-installation
er nødvendig på hans maskine.

## Arkitektur

| Modul | Ansvar |
|---|---|
| `sangoptager/audio/capture.py` | Optager mic + WASAPI-loopback til to WAV-filer (PyAudioWPatch på Windows) |
| `sangoptager/audio/mixdown.py` | ffmpeg: equal-power balance-mix, auto-balancens forgennemløb, måling pr. spor, fast gain til -16 LUFS (limiter ved behov) → MP3 320k |
| `sangoptager/audio/autobalance.py` | Auto-balance: stemme mod melodi i de sungne afsnit, flytning til +6 LU, omregning mellem balance og dB |
| `sangoptager/audio/tuning.py` | Stemning: niveauet i forhold til mikrofonens loft, zonerne og hvornår den er færdig |
| `sangoptager/audio/flac.py` | Pakker de rå spor som FLAC og kontrollerer dem, før WAV-filen slettes |
| `sangoptager/rawarchive.py` | Arkivet med de rå spor: gem, liste og oprydning ved lav diskplads |
| `sangoptager/report.py` | Rapport om en dårlig optagelse til sync-mappen |
| `sangoptager/library.py` | Navngivning (inverteret dato), parsing og ID3-retagging — porteret 1:1 fra det gamle script |
| `sangoptager/ui/` | PySide6-GUI: hovedvindue, stemning, gem-dialog, optagelser og rapport, indstillinger, tema og skrift |
| `sangoptager/settings.py` | `config.json` + temp-mappe til rå spor |

Det gamle system ligger i `V1_OBS.zip` som reference.
