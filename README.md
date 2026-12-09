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
Tabela `chip_deliveries` hrani zaključene dostave sekancev in se prek `supplierId`
sklicuje na dobavitelja. Stanje je `FINISHED` ali `DELETED`; pri mehkem izbrisu
vrstica ostane v bazi, podatka `deletedBy` in `deletedMs` pa sta lahko prazna.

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