# Methodology

## Obuhvat

Glavni prikaz obrađuje Betslip v2 release od 15. avgusta 2025. Pre-release je 18. jul–14. avgust, a Post-release 15. avgust–11. septembar: po 28 dana. Postoje dva globalna filtera: Observation period i Platform. Executive overview u karticama koristi izabrani period, a za promenu uvek poredi oba navedena perioda sa istim izborom platforme.

Web prelazi na novu verziju na release datum; Android i iOS korisnici usvajaju verziju sa odlaganjem od 0 do 8 dana. Post-release je zato kalendarski period koji obuhvata i postepeno usvajanje native verzije, a ne samo sesije korisnika koji su već prešli na nju.

Podaci i generator su lokalni. Manifest u data/ beleži seed, konfiguraciju, broj redova, verziju šeme i SHA-256 otiske. Nema veze sa operatorom, platnim sistemom, GA4, Firebase ili FullStory. Generisanje je determinističko; brojevi u aplikaciji i izveštaju računaju se iz događaja.

## Jedinice i funnel

- Active players: različiti user_id sa sesijom u izboru.
- Sessions: različiti session_id, po UTC datumu početka sesije.
- Betslip conversion: sesije sa otvorenim betslipom i postavljenom opkladom / sve sesije sa otvorenim betslipom.
- Funnel analysis: event_opened → market_selected → selection_added → betslip_opened → bet_placement_started → bet_placed. Svaka naredna faza zahteva prethodne faze redom u istoj sesiji. Ponovljeni početni događaj ne poništava već validan niz.
- Step conversion: broj sesija u fazi / broj u prethodnoj fazi. Total conversion: broj u fazi / broj u prvoj fazi. Prazan imenilac daje nedostupnu stopu.
- Model ima jedan betslip i najviše jednu opkladu po sesiji. Za više betslipova u produkciji bio bi potreban betslip_id i odvojeno definisanje sesijskih i betslip metrika.

Duplikati event_id se ne računaju ponovo u analitičkim tabelama; proveravaju se i u sirovim podacima. Kontradiktorni terminalni ishodi isključeni su iz friction poređenja i prijavljuju se kroz provere kvaliteta.

## Segment explorer

Platform deli sesije po platformi. U ovom modelu svaki korisnik ima jednu fiksnu platformu: grupe se ne preklapaju, pa zbir Players po platformama daje ukupan broj različitih aktivnih korisnika u izboru. Uz All platforms, Mobile u Executive overview objedinjuje Android, iOS i Mobile Web, a Desktop predstavlja Desktop Web. Uz konkretnu platformu, njen naziv koriste grafikon, poređenje, detaljna tabela i CSV; prikazuje se samo jedna populacija.

Player status je svojstvo sesije: new označava acquisition sesiju, returning neku kasniju sesiju. Jedan korisnik može biti u obe status grupe u istom izabranom periodu, pa se njihovi Players brojevi ne sabiraju da bi se dobio ukupan broj različitih korisnika. Niža stopa neke grupe sama po sebi ne znači da je pripadnost toj grupi uzrok.

## Friction detector

Porede se učešća ponašanja u napuštenim i završenim otvorenim betslipovima. Gap je razlika tih učešća u procentnim poenima.

Naslov Odds changes zaključka u Executive overview izričito navodi obuhvat: All platforms ili izabranu platformu. Uz All platforms taj zaključak uključuje i Desktop; nije predstavljen kao zaseban dokaz samo za Mobile. Izveštaj dodatno prikazuje jasno označeno Mobile poređenje.

- Odds changed: najmanje jedan odds_changed.
- Repeated selection removal (2+): najmanje dva selection_removed.
- Multiple price changes (2+): najmanje dva odds_changed.
- Long betslip duration (>120s): više od 120 sekundi u betslipu.
- Deposit failure: najmanje jedan deposit_failed.

Ponašanja se preklapaju. Duža sesija pruža više prilika za promenu kvote; trajanje i uklanjanje selekcija mogu biti posledice poteškoće. Poređenje ne izoluje uzrok i nije procena verovatnoće odustajanja izazvanog ponašanjem.

Primeri sesija koriste isti period, platformu, ponašanje i ishod kao izbor na stranici. Dostupne su sve odgovarajuće sesije, hronološki, uz Previous example i Next example. Nema ručnog izbora dramatičnog primera niti nasumičnog uzorka. Timeline je dnevnik događaja, a ne video ili snimak ekrana.

## Cohorts & retention

Jedina osnova je acquisition: poznat datum acquired_at, unutar potvrđenog pokrića podataka. Prvo pojavljivanje ranije registrovanog korisnika u isečku nije nova registracija. Platform se određuje na acquisition sesiji.

D1, D7 i D30 znače novu sesiju na tačno N-ti UTC kalendarski dan od acquisition datuma, na bilo kojoj platformi. Sesija koja samo prelazi ponoć nije novi povratak. To nisu kumulativni povratak, povratak bilo kada posle N dana ili funnel.

Praćenje u prezentaciji završava se 14. septembra 2025, pre narednog perioda koji ima drugačiju eksperimentalnu postavku. Imenilac za svaki dan sadrži samo korisnike za koje je taj ciljni dan potpuno pokriven podacima. Ako pokriće izvora nije poznato, korisnici se ne proglašavaju zrelim na osnovu poslednjeg zabeleženog događaja.

Stopa je zbir korisnika koji su se vratili / zbir korisnika sa dovoljnim praćenjem, a ne običan prosek procenata kohorti. Nedostajuća D30 ćelija nije nula. Post-release D30 opisuje samo najranije registracije i nije stopa za ceo period. Poređenje D1 sa D30 takođe ne znači da se porede isti korisnici kada se imenitelji razlikuju.

Nedeljne kohorte dele se na granici release datuma i ograničavaju na izabrani period; tabela prikazuje stvarne anchor_start i anchor_end, cohort_size i posebne retained/eligible brojeve.

## Neizvesnost i zaključci

Release comparison je pre/post opservaciono poređenje. Interval od 95% koristi 1.000 bootstrap uzoraka na nivou korisnika. Ponovljene sesije istog korisnika ostaju zajedno; korisnik koji postoji u oba perioda zadržava oba skupa sesija. Time se ne uklanjaju kalendarski efekti, sportski raspored ili neizmerene razlike između populacija.

CSV i izveštaj sadrže i proveru promene miksa platformi: pre-release težine primenjuju se na platforme prisutne u oba perioda. Prikazuje se pokriće zajedničkih platformi u oba perioda. Ova standardizacija proverava samo sastav platformi, ne sve moguće uzroke.

Friction je eksplorativan pregled, bez automatskog proglašavanja „statistički značajnog uzroka“. Zaključak treba da navede opažanje, imenilac, ograničenje i sledeći način provere. Event log ne govori da li je korisnik video ili razumeo kontrolu za prihvatanje nove kvote.

## Provere i izveštaji

Methodology u aplikaciji prikazuje rezultat stvarnih provera celog izvora: identiteti, duplikati, obavezna polja, redosled događaja, terminalni ishodi, selekcije, funding i granice posmatranja. Detaljan ugovor događaja nalazi se u [tracking_plan.csv](tracking_plan.csv) i sportsbook_lab/tracking.py.

reports/default-findings.md i reports/default-results.json generišu se istim analitičkim funkcijama kao prikaz. Komanda python -m sportsbook_lab.report --check samo poredi: ne popravlja podatke niti prepisuje zastareo izveštaj.

Izvorni generator i analitički modul zadržavaju ranije istraživačke funkcije za A/B analizu i dodatne dimenzije, sa regresionim testovima. One nisu deo menija, globalnih izbora, glavnih zaključaka ili retention praćenja ove prezentacije. Ne predstavljati njihove rezultate kao deo ove release analize.

## Granice modela

Generator predstavlja pojednostavljene tokove registrovanih korisnika. Ne modeluje stvarne bilanse, profit, ishode sportskih događaja, gubitak saglasnosti za praćenje, potpuni raspored takmičenja ili pouzdanost produkcionog identiteta između uređaja. Strukturne provere i testovi potvrđuju definisane obračune; ne potvrđuju realnu komercijalnu korist.
