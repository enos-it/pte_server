# pte_server

## Nastavitve baze

Kopirajte `param.example.ini` v `param.ini` v mapi aplikacije ter v razdelku
`[database]` nastavite `db_host`, `db_user`, `db_password` in `db_name`.
Vsa polja so obvezna. Datoteka `param.ini` vsebuje geslo in je izključena iz
Gita; ne delite je. Nastavitve se preberejo ob dostopu do baze, ne glede na
trenutno delovno mapo.

## Spletni pregled meritev

Zaženite aplikacijo z `python app.py` in v brskalniku odprite
`http://localhost:5000/`. Stran prikazuje meritve vseh uporabnikov z imeni
šifrantov, najnovejše najprej, po 50 zapisov na stran. Čas je prikazan v
časovnem pasu brskalnika; gumb za osvežitev ponovno naloži trenutno stran.
Meritve lahko filtrirate po lokaciji, skupini in podskupini ter iščete po
delu imena merilnega mesta ali uporabnika, ki je meritev vnesel. Filtri veljajo za vse meritve, ne le za trenutno
stran, in jih lahko kombinirate.
Gumb »Izvozi v Excel« prenese vse meritve, ki ustrezajo izbranim filtrom,
ne glede na trenutno stran. Čas v datoteki je zapisan v UTC; če je zunaj
podprtega časovnega razpona, je zapisan kot število milisekund.
Za izvoz mora biti nameščen `openpyxl` (`python -m pip install openpyxl`).

Stran uporablja `GET /api/measures?page=1`, ki vrne objekt z `measures`,
`page` in `hasNext`. Neobvezni parametri `siteId`, `groupId`, `subGroupId` in
`meterName` in `enteredBy` omejijo rezultate pred razdelitvijo na strani; možnosti za prve tri
filtre vrne `GET /api/measure-filters`. Ta pregled in API nimata prijave ali omejitve dostopa in
razkrivata meritve vseh uporabnikov; dostop do aplikacije zato omejite na
zaupanja vredno omrežje oziroma ga zaščitite na strežniku.
`GET /api/export/measures` sprejme enake filtre in vrne datoteko XLSX.

## Meritve in šifranti

Nova shema vsebuje šifrante `sites`, `meter_groups`, `subgroups`, `units`,
`meter_names` in `chip_suppliers` (dobavitelji sekancev). Vsak zapis ima celoštevilski `id` in `name`; imena so enolična
razen v `meter_names`, kjer se lahko razlikujejo le po velikosti črk. Nastavite
aplikacijo na novo prazno bazo. Ustavite aplikacijo in za inicializacijo zaženite:

```powershell
python init_db.py
```

Skripta uporablja nastavitve baze iz `param.ini`, ustvari manjkajoče tabele in
enkrat izvede `reference_data.sql` kot UTF-8. Baza mora že obstajati in biti
prazna; skripta zavrne bazo, ki vsebuje podatke. Tabele se sicer ustvarijo tudi
ob prvem dostopu aplikacije do baze, vendar brez začetnih vrednosti šifrantov.
ID-ji `meter_names` v tej datoteki so določeni skladno z mobilnim šifrantom.
Šifrant `chip_suppliers` vsebuje začetne dobavitelje GAJ LES, ERŽEN, MEGALES in TISA.
Šifrant `meters` vsebuje 102 števca iz `meters_data.sql`: `code` je izvorni ID,
`reportCode` je neobvezna oznaka poročila, `siteId`, `groupId`, `subGroupId`
in `unitId` pa so tuji ključi obstoječih šifrantov. `meterNameId` se sklicuje
na `meter_names`; ime števca ostane tudi besedilo v `name`. Ob inicializaciji
se manjkajoča natančna imena iz `meter_names_data.sql` dodajo brez spreminjanja
obstoječih ID-jev. Za manjkajočo podskupino
se uporabi zapis s praznim imenom (pri začetnih podatkih ID 17). Poleg imena
sta shranjena še `decimals` in `cumulative`; če slednji v izvoru ni naveden,
je njegova vrednost `NULL`, ne samodejno `false`.

Za dodajanje šifranta v obstoječo bazo z že napolnjenimi šifranti zaženite:

```powershell
python init_meters_db.py
```

Skripta ustvari manjkajočo tabelo `meters` in jo napolni, če je prazna.
Obstoječih števcev ne prepisuje; če tabela vsebuje podatke ali manjka zahtevana
vrednost v šifrantih, javi napako. ID-je povezav poišče po imenih, zato ni
odvisna od njihovih številčnih vrednosti. Obstoječih meritev ne spreminja.

Če tabela `meters` v obstoječi MySQL bazi še nima stolpca `meterNameId`,
ustavite aplikacijo, varnostno kopirajte bazo in zaženite:

```powershell
python migrate_meter_names.py
```

Skripta poveže vsak števec po natančnem besedilu `meters.name`, manjkajoča imena
doda v `meter_names` in nastavi obvezni tuji ključ. Obstoječih meritev in že
izpolnjenih povezav ne spreminja; ponovni zagon je dovoljen. MySQL spremembe
sheme potrjuje ločeno, zato je treba ob napaki po odpravi vzroka skripto ponovno
zagnati. Če ima stara tabela `meter_names` še omejitev enoličnosti imena, jo je
treba pred migracijo odstraniti.

Tabela `chip_deliveries` hrani zaključene dostave sekancev in se prek `supplierId`
sklicuje na dobavitelja. Stanje je `FINISHED` ali `DELETED`; pri mehkem izbrisu
vrstica ostane v bazi, podatka `deletedBy` in `deletedMs` pa sta lahko prazna.

## Obhodi

Tabele `inspection_points`, `inspections` in `inspection_items` hranijo kontrolne
točke, obhode ter njihove odgovore. Vsak odgovor ima enoličen par obhoda in točke;
`pointText` ohrani besedilo ob pregledu. Stanje obhoda je `FINISHED` ali `DELETED`,
časovne vrednosti pa so milisekunde. Komentar je dovoljen samo pri odgovoru ni OK.
Za novo bazo `init_db.py` naloži 27 točk iz `inspection_points.sql`.

Za dodajanje tabel in začetnih kontrolnih točk v obstoječo bazo zaženite:

```powershell
python init_inspection_db.py
```

Skripta ne spreminja obstoječih tabel ali podatkov in napolni šifrant le, če je
prazen; če vsebuje vsaj eno točko, ga pusti nespremenjenega. Sam model ne
preverja števila odgovorov ali pravic uporabnikov.

`POST /api/inspections` sprejme neprazen JSON seznam zaključenih obhodov.
Obhod vsebuje UUID v `id` (ali `OID`), polja iz tabele `inspections` in seznam
`items` s polji `pointId`, `pointText`, `ok`, `comment` in `answeredMs`.
Vsak obhod mora vsebovati natanko 27 različnih obstoječih točk, tudi če so te
medtem postale neaktivne; `okCount` in `failCount` morata ustrezati odgovorom.
Za `ok: true` mora biti `comment` izpuščen, `null` ali prazen niz; prazen niz se
shrani kot `null`. Stanje je `FINISHED`
ali `DELETED`; pri brisanju se pošlje tudi celoten seznam odgovorov.
Ob ponovnem pošiljanju istega UUID se podatki obhoda posodobijo in odgovori v
celoti zamenjajo. Celoten paket se shrani v eni transakciji. Odgovor je
`{"count", "created", "updated"}` s statusom 200; neveljavni podatki vrnejo
400 z opisom, napaka strežnika pa 500. Če isti paket vsebuje enak UUID večkrat,
je zavrnjen.

API nima prijave in ne preverja, ali je uporabnik izvajalec ali administrator.
Dostop zato omejite na zaupanja vredno omrežje oziroma ga zaščitite na strežniku.

## API in meritve

`GET /api/reference-data` vrne vse šifrante za mobilno napravo kot
`{"sites", "groups", "subGroups", "units", "meterNames", "chipSuppliers", "meters", "inspectionPoints"}`.
Vsi seznami so urejeni po `id`. Zapisi običajnih šifrantov vsebujejo `id` in
`name`, zapisi `meters` pa `id`, `code`, `reportCode`, `siteId`, `groupId`,
`subGroupId`, `unitId`, `meterNameId`, `name`, `decimals` in `cumulative`.
`inspectionPoints` vsebuje vse kontrolne točke, tudi neaktivne, s polji `id`,
`area`, `component` (lahko `null`), `text`, `sortOrder` in `active` (boolean).
`meterNameId` je ID iz seznama `meterNames` in se uporabi pri pošiljanju meritve.
Polji `reportCode`
in `cumulative` sta lahko `null`.

`POST /api/chip/deliveries` sprejme neprazen JSON seznam dostav in vsako vpiše ali posodobi
(upsert) po `OID` (polje `OID` ali `id`). Tehtanja `wetG`, `dryG`, `tareG` in `moisture` so
polja s tremi vrednostmi; `weighings` je seznam tehtanj dostave (`weighingId`, `arrivedMs`,
`grossKg`, `tareKg`, `netKg`), ki se shrani v `chip_weighings`, ob posodobitvi pa se seznam
v celoti nadomesti. Veljavnost polj in
obstoj `supplierId` se preverita za vse zapise; ob napaki se ne shrani nič. Odgovor:
`{"count", "created", "updated"}`.
Skripta je namenjena praznim tabelam in ni migracija obstoječih podatkov.
V obstoječi bazi je treba pred dodajanjem novih imen odstraniti omejitev
enoličnosti stolpca `meter_names.name`; `create_all` je ne odstrani.
Šifrante lahko nato urejate v bazi; zapisov, na katere se meritve sklicujejo,
ni mogoče izbrisati, dokler obstajajo njihove meritve.

`POST /api/measures` sprejme neprazno polje meritev. Namesto `meterId` morajo
vse meritve vsebovati `siteId`, `groupId`, `subGroupId`, `unitId` in
`meterNameId`: pozitivne celoštevilske primarne ključe obstoječih zapisov
ustreznih šifrantov. Izjema je `subGroupId: 0`, ki se pri vnosu preslika v
`17` (»none«); zapis z ID-jem 17 mora obstajati v šifrantu podskupin.
ID-je lahko preverite v teh tabelah. Ostala polja ostanejo
`id` (OID), `value`, `timestampMs` in `enteredBy`. Tudi odgovor
`GET /api/measures/<user_id>` vsebuje pet novih ID-jev namesto `meterId`.

Ta shema je namenjena novi bazi. `create_all` obstoječe tabele `measures` ne
spremeni; za prenos obstoječih meritev je potrebna ločena migracija s pravili
za preslikavo njihovih vrednosti `meterId`.