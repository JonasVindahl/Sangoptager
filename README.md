# Sangoptager

Én Windows-app der erstatter hele det gamle setup (OBS + VLC + script):
den optager **mikrofon + det PC'en afspiller** (melodien) som to separate spor,
mixer dem med justerbar **lydbalance** og gemmer direkte som MP3 (320 kbps) i
sync-mappen — med præcis samme navngivning og MP3-tags som det gamle system,
så det eksisterende bibliotek ikke knækker.

## Sådan bruges den

1. Åbn **Sangoptager** — vinduet ligger altid øverst.
2. Start melodien på PC'en, tryk **● Optag** og syng.
   De to niveaumetre (*Stemme* og *Melodi*) viser at begge kilder har signal.
3. Tryk **■ Stop** → skriv sangens navn → **Gem** (eller **Slet optagelse**).
4. Filen lander i `<sync-mappe>\ÅÅÅÅ-MM\` og synkroniseres af Nextcloud/Syncthing.

Lydbalancen kan justeres både under optagelsen og i gem-dialogen — mixet sker
først når der trykkes Gem. Med **Auto** slået til (standard fra v1.18.0)
lægger appen selv stemmen over melodien, og skyderen finjusterer derfra; se
*Auto-balance* nedenfor. **▶ Lyt** i gem-dialogen afspiller mixet med den
valgte balance, før der gemmes. Var stemmen eller melodien nær-stille under
optagelsen (glemt mikrofon, musikken spillede ikke), eller blev stemmen så
kraftig at lyden blev forvrænget, advarer dialogen, før der gemmes. Alle sange loudness-normaliseres (EBU R128, kan slås fra i ⚙),
så afspilningslisten ikke hopper i lydstyrke. Crasher noget undervejs, ligger
de rå spor stadig klar, og appen tilbyder at gemme dem næste gang den åbnes.
Mellemrumstasten starter/stopper også optagelsen. Titel-feltet foreslår
eksisterende sangtitler fra biblioteket, mens der skrives. Forsvinder
mikrofonen midt i en optagelse (USB/Bluetooth), advarer statuslinjen efter
2 sekunder; forsvinder **melodien** undervejs — typisk fordi lyden skiftede
til en anden højttaler — nævner gem-dialogen det bagefter. Er der under
500 MB fri diskplads, spørger appen inden optagelsen, og svigter disken
midt i det hele, siger statuslinjen til med det samme. Appen kan kun køre i
én instans — endnu et dobbeltklik fronter bare det åbne vindue.
Fejlsøgning: `%APPDATA%\Sangoptager\app.log`.

**En optagelse går ikke tabt:** Fra Stop og til sangen ligger i sync-mappen,
er der ingen vej, hvor optagelsen forsvinder af sig selv.

- Fejler gemmet, uanset årsag, bliver optagelsen liggende, knappen bliver gul
  ("Gem eller slet optagelsen"), og en kopi af de rå spor lægges i arkivet i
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
- Lydbalancen i hovedvinduet flytter sig ikke med musehjulet eller
  Home/End/PgUp/PgDn, så den ikke ændres ved et uheld, mens der scrolles.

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

**Auto-balance (fra v1.18.0):** Knappen **Auto** ved lydbalancen slår den til
og fra, både i hovedvinduet og i gem-dialogen. Den er slået til som standard,
også i en installation, der opdateres fra en ældre version, og valget huskes.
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
udlæsningen viser, hvor meget skyderen flytter derfra, fx `auto · stemme 2,8 dB
op`. Står skyderen helt ude (kun stemme eller kun melodi), rører Auto den
ikke. Efter **▶ Lyt** står det i gem-dialogen, hvad Auto gjorde, fx "Auto har
skruet stemmen 8,1 dB ned i forhold til melodien". Slås Auto fra, er skyderen
og dens udlæsning som før.

Auto ændrer aldrig balancen undervejs i sangen: det er én fast flytning på
højst 12 dB. En sang med store udsving i melodien (stille vers, højt omkvæd)
rammes derfor kun i gennemsnit, og så kan skyderen stadig bruges. Er der under
5 sekunders sang, er melodien stille, mens der synges (a cappella), eller
fejler målingen, gemmes sangen med skyderens balance, som uden Auto. Målingen
er et ekstra gennemløb af sporene og koster et par sekunder ved gem og
prøvelyt. Resultatet står i loggen (`Auto-balance: stemmen … LU over melodien
i … s sang → flyttes … dB, balance … → …`) og i arkivets `info.json`.

**Niveaumetrene** er inddelt i dB som et studiemeter, ikke i lineær amplitude.
Bunden ligger ved -60 dBFS, og der er lige langt mellem hver 6 dB hele vejen,
så en aflæsning betyder det samme uanset hvor på bjælken den står: er stregen
på -6, er der 6 dB tilbage til loftet. To streger på den tomme del af bjælken
markerer farveskiftene, så skalaen også kan aflæses, når udslaget er lille.

Hver bjælke viser to ting på én gang. **Fyldet** er RMS — den oplevede
lydstyrke. Den **hvide streg** er sporets højeste sampleværdi (peak), og det er
den, farverne og dB-udlæsningen hører til: grønt indtil -12 dB, gult derfra,
rødt fra -6 dB. Afstanden mellem fyld og streg er stemmens dynamik, typisk
12-15 dB — derfor kan et pænt RMS sagtens dække over toppe der rammer loftet.

Sker det, er det ikke længere en farve, men en **rød blok yderst på bjælken**
og teksten **KLIP** i stedet for dB-tallet. Først dér er lyden reelt
forvrænget, og hverken lydbalancen eller normaliseringen kan rette op på det
bagefter. Klipper stemmen i mere end et sekund i alt, siger gem-dialogen til
med råd om at synge længere fra mikrofonen eller skrue ned for mikrofonens
niveau i Windows. Fra v1.17.0 siger advarslen også, at stemmen så bliver
lavere i forhold til melodien, og at lydbalancen skal flyttes mod Stemme og
forholdet høres med Lyt, før der gemmes. Det råd manglede i v1.16.0: dér blev
mikrofonen skruet ned, balancen blev stående, og sangen blev gemt med stemmen
for lavt. Med Auto slået til (v1.18.0) siger advarslen i stedet, at
Auto-balancen lægger stemmen på plads igen. Flyttede man også skyderen, ville
stemmen ende for højt.

**Synkronisering:** Melodisporet skal dække nøjagtig samme tidsrum som
mikrofonen — fra Optag til Stop. Det kræver to modtræk, fordi WASAPI-loopback
kun leverer data, mens der faktisk afspilles lyd.

For det første afspiller appen selv konstant, uhørlig stilhed på melodikildens
enhed, så længe der optages. Så har Windows altid noget at rendere, endpointet
sover ikke, og loopbacken leverer uafbrudt.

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
gem-dialogen. De rå spor arkiveres desuden i
`%APPDATA%\Sangoptager\raa_spor\` (seneste 10 optagelser / 14 dage), så en
skæv optagelse kan re-mixes i stedet for at skulle synges om.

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
lydbalancen sammen i et lille vindue. Det samme gælder enhedsnavne, der er så
lange, at de fylder flere linjer.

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
ikke vente på næste opstart, ligger der et **"Søg nu"** under ⚙ →
*Opdatering*, som svarer med det samme — også når alt er opdateret. Skete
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

Indstillinger (⚙): valg af **mikrofon** og **melodikilde** (hvilken højttaler
melodien afspilles på), sync-mappe, kunstnernavn og manuelt opdaterings-tjek. Gemmes i
`%APPDATA%\Sangoptager\config.json`. Skift til Syncthing = peg bare
sync-mappen et andet sted hen.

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
den bundlede ffmpegs måleblokke, opretter appens dialoger uden at
vise dem og bygger de SSL-kontekster updateren bruger. Hvert trin skrives som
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
| `sangoptager/library.py` | Navngivning (inverteret dato), parsing og ID3-retagging — porteret 1:1 fra det gamle script |
| `sangoptager/ui/` | PySide6-GUI: hovedvindue, gem-dialog, indstillinger |
| `sangoptager/settings.py` | `config.json` + temp-mappe til rå spor |

Det gamle system ligger i `V1_OBS.zip` som reference.
