# Historia zmian

Format opiera się na [Keep a Changelog](https://keepachangelog.com/pl/1.1.0/).

## [Niewydane]

## [1.9.0] – 2026-12-30

### Dodano

- Integracje Empik Marketplace i Shopify: zamówienia, prowizje Empik, opłaty Shopify Payments, zwroty, oferty i stany magazynowe w tych samych widokach co Allegro. Opłata Shopify Payments od anulowanego zamówienia jest liczona jako koszt, bez sprzedaży. Opis: [docs/integracje.md](docs/integracje.md).
- Produkty z Empiku i Shopify o nieznanym SKU łączą się z istniejącą kartą po kodzie EAN, jeśli da się ją wskazać jednoznacznie.
- Klucze Empiku i Shopify są przechowywane w bazie w postaci zaszyfrowanej.

### Zmieniono

- Zamówienia z Empiku i Shopify liczą się do limitu zamówień pakietu w wersji hostowanej.
- „Prowizja” na dashboardzie obejmuje wszystkie kanały sprzedaży.
- Aktualizacja wymaga migracji bazy (uruchamia się automatycznie przy starcie w instalacji self-hosted).

## [1.8.1] – 2026-12-30

### Dodano

- Publiczne strony ProfitOS są dostępne dla wyszukiwarek wraz z opisami, mapą witryny i danymi aplikacji.

### Zmieniono

- Instalacje na własnym serwerze i panel aplikacji wysyłają nagłówek `noindex`, dzięki czemu nie pojawiają się w wynikach wyszukiwania.

## [1.8.0] – 2026-12-30

### Dodano

- Wyniki dashboardu są liczone w tle i gotowe przy wejściu: kafelki, wykres dzienny i listy produktów dla wszystkich kont. Zakończone dni są pamiętane przez dobę, okresy obejmujące dzisiaj – przez około godzinę. Zmiana kosztów, VAT, mapowań lub importu reklam od razu usuwa stare wyniki. Liczenie w tle wyłącza `DASHBOARD_WARMER_ENABLED=false`.
- Przycisk „Odśwież” na dashboardzie przelicza wyniki z ostatnio pobranych danych Allegro.

### Zmieniono

- Zwroty i korekty dotyczące zakończonych dni mogą być widoczne dopiero po nocnym przeliczeniu lub po kliknięciu „Odśwież”.
- Dashboard sprawdza nowe wyniki co 5 minut zamiast co minutę.

## [1.7.1] – 2026-12-29

### Poprawiono

- Dashboard ładuje się szybciej: dla okresów do 14 dni (także wykres dzienny) zapytania czytają tylko dane z wybranego okresu, a podsumowanie liczy się jednym zapytaniem zamiast trzech. Wyniki bez zmian.
- Bieżący miesiąc i porównania do tej samej godziny korzystają z pamięci podręcznej.
- Kompilacja JIT PostgreSQL jest wyłączona dla połączeń aplikacji, bo trwała wielokrotnie dłużej niż same zapytania.

## [1.7.0] – 2026-12-16

### Dodano

- Import dziennych kosztów Mink według numeru oferty dla instalacji z podłączonym raportem. W podsumowaniu i w szczegółach produktu wydatki Mink są widoczne osobno. Usunięcie pliku Allegro Ads pozostawia koszty Mink.

### Poprawiono

- ProfitOS porównuje koszty reklam z opłatami NSP oddzielnie dla każdego konta i dnia emisji. Dopóki Allegro nie zaksięguje opłat za dany dzień, w wyniku pozostają znane koszty z pliku i Mink.

## [1.6.1] – 2026-12-16

### Poprawiono

- Import Allegro Ads z XLSX i CSV rozpoznaje raporty dzienne z kolumnami „Początek okresu” i „Koniec okresu” oraz starsze raporty z kolumną „Okres”. Odczytuje też nowe kolumny CPC brutto, ROAS brutto i wartości sprzedaży. Pomija zakresy wielodniowe.

## [1.6.0] – 2026-12-13

### Dodano

- Eksport zysku SKU (`format` 2) zawiera informacje o kompletności synchronizacji i brakujących kosztach zakupu (#13). Dotychczasowe pola bez zmian; odbiorca, który akceptuje tylko `format` 1, wymaga aktualizacji. Wymaga migracji bazy.

### Poprawiono

- Zamówienia na granicy okresów są liczone tylko raz, a daty z przesunięciem strefy czasowej są przeliczane na UTC (#12).
- Zamówienia anulowane przez sprzedającego nie zawyżają sprzedaży i zysku – opłaty Allegro pozostają w wyniku konta (#11). Wymaga migracji bazy; status realizacji zamówień pobranych przed aktualizacją uzupełni się przy kolejnej synchronizacji w jej zakresie dni.
- Nieudane obliczenie danych pulpitu nie zostawia w pamięci blokady klucza (#14).

## [1.5.0] – 2026-12-03

### Poprawiono (audyt obliczeń zysku z 13.11.2026, #6 i #7)

- Tryb netto liczy VAT opłat Allegro ze stawki zapisanej przy każdym wpisie billingu (pole `tax` z Allegro), a nie zawsze 23%. Wpis z adnotacją bez stawki (np. zwolnienie) ma 0%, wpis bez danych o stawce – 23% jak dotąd. Wymaga migracji bazy; wpisy pobrane przed aktualizacją uzupełnią się przy kolejnej synchronizacji.
- Dostawa liczona jest jako wynik: zapłata kupującego za dostawę minus opłaty Allegro za przesyłkę (przewoźnicy rozliczani przez Allegro poza Smart, w tym dostawy zagraniczne HB1/HB8). Wynik trafia do zysku konta jako osobna linia „Wynik na dostawie” i nie jest przypisywany do produktów. Zamówienia bez kosztu przesyłki w billingu nie są liczone.
- Zapłata kupującego za dostawę jest pomniejszana o zwroty dostawy i liczona tylko dla zamówień opłaconych, tak jak przychód.
- Kwoty ze znakiem nie mają już podwójnego znaku: uznanie w kolumnie kosztów pokazuje się jako „+1,75 zł” zamiast „--1,75 zł”.

### Dodano

- Status synchronizacji: dashboard ostrzega, gdy ostatnia udana synchronizacja jest starsza niż 3 godziny, zakończyła się błędem lub import jest wstrzymany. Strona importu pokazuje stan każdego konta.
- Widok zamówień pokazuje zwrot pieniędzy (kwota, rodzaj: zwrot, anulowanie, częściowy) i zysk po zwrocie.
- Plik NOTICE z listą komponentów zewnętrznych i ich licencji (#8).

### Zmieniono

- Ścieżka logowania operatora pochodzi z konfiguracji budowania (`VITE_OPERATOR_LOGIN_PATH`, domyślnie `/operator-login`) zamiast stałego adresu w kodzie. Instalacje, które korzystały z dotychczasowego adresu, ustawiają go w tej zmiennej.
- Czytelniejsze oznaczenia stanu synchronizacji i zwrotów w jasnym motywie.
- Testy nie zgłaszają już ostrzeżeń o przestarzałym `datetime.utcnow()`.

### Bezpieczeństwo

- Limity nieudanych logowań liczone osobno dla pary e-mail + IP, dla konta i dla adresu IP; nagłówek `X-Forwarded-For` honorowany tylko od zaufanych proxy (`TRUSTED_PROXIES`) (#2).
- Wzorce mapowania SKU są sprawdzane przed użyciem: limit długości oraz odrzucanie konstrukcji grożących ReDoS (zagnieżdżone kwantyfikatory, odwołania wsteczne, lookaround) (#4).

## [1.4.0] – 2026-12-02

### Poprawiono (audyt obliczeń zysku z 13.11.2026, #1)

- Raporty liczą koszt zakupu obowiązujący w dniu sprzedaży, a nie dzisiejszy. Okres obejmujący kilka cen zakupu jest dzielony na części wyceniane osobno. Sprzedaż sprzed pierwszego wpisu w historii kosztów wyceniamy najstarszym znanym kosztem i pokazujemy, ilu sztuk to dotyczy.
- Widok zamówień bierze koszt z dnia zakupu i ustala go tymi samymi regułami co dashboard (alias oferty, zestaw „N x”, mnożnik), więc zestawy bez własnej karty nie pokazują już „brak kosztu” (audyt #8). Zysk zamówienia jest opisany jako wynik wstępny – bez reklam, kosztów wspólnych konta i zwrotów.
- Zysk w podsumowaniu obejmuje koszty Allegro, których nie da się przypisać do produktu (np. koszty konta w okresie bez sprzedaży), jako osobną linię „Koszty nieprzypisane do produktów” (audyt #3). Oferta z reklamą, ale bez sprzedaży, dostaje własny wiersz produktu.

- Opłaty Allegro o kodach spoza znanych list nie znikają już z wyniku: trafiają do pozycji „Inne opłaty Allegro”, a dashboard pokazuje listę nierozpoznanych kodów. DPG (promowanie na stronie działu) liczone jest jako promowanie, FLS jako magazynowanie fulfillment. U sprzedawców korzystających z dopłat InPost (ITR) zysk był dotąd zawyżony o te opłaty.

### Dodano

- Przełącznik „Koszt historyczny / Koszt obecny” w nagłówku: tryb obecny liczy wynik dzisiejszymi kosztami zakupu, np. do analizy cen.
- Eksport `export_sku_profit_components` zawiera opcjonalne pole `cost_segments` (format nadal 1).

### Zmieniono

- Teksty interfejsu i komunikaty dla użytkownika używają półpauzy „–” zamiast pauzy „—”, także jako znak braku wartości w tabelach.

## [1.3.0] – 2026-12-01

### Dodano

- Przycisk „Rozłącz” przy koncie Allegro: usuwa tokeny i wstrzymuje synchronizację, zachowując zamówienia, oferty i powiązania produktów. Usunięcie konta wymaga teraz potwierdzenia.
- Ustawienie Magazynu „Stan kilku ofert tego samego SKU”: wspólny zapas (największy stan, domyślnie) albo rozdzielony zapas (suma stanów).

### Poprawiono (audyt obliczeń zysku z 13.11.2026)

- Zamówienie lub produkt bez ceny zakupu nie pokazuje już zawyżonego zysku: zamówienie ma oznaczenie „brak kosztu”, a marża w podsumowaniu liczy się tylko z produktów z kosztem, z informacją, jaka część przychodu ma koszt.
- Tryb brutto odejmuje opłaty i korekty Allegro w kwotach brutto (wcześniej zawsze netto).
- Częściowy zwrot pieniędzy za zestaw „2 x” nie obniża już kosztu towaru o połowę.
- Suma opłat Allegro zachowuje znak, gdy uznania przewyższają koszty.
- Pobieranie zamówień i opłat dzieli przepełnione okno czasowe zamiast gubić wpisy ponad 10 000.
- Import reklam rozpoznaje kwoty ze spacją jako separatorem tysięcy („1 234,56 PLN”); nieczytelna kwota przerywa import z numerem wiersza zamiast zapisać 0.

### Zmieniono

- Konto Allegro usunięte z ProfitOS można ponownie dodać w tej samej przestrzeni; przypisanie do innej przestrzeni nadal jest blokowane.
- Synchronizacja ofert pobiera cały katalog sprzedawcy i od razu zakłada brakujące karty produktów, ale tylko z ofert aktywnych. Stany liczone są w sztukach (z mnożnikiem zestawu), a nieznany stan pokazuje się jako „Brak danych” zamiast 0.

## [1.2.0] – 2026-11-07

### Bezpieczeństwo

- Podłączanie konta Allegro (OAuth) jest jednorazową transakcją przypisaną do przeglądarki, która je rozpoczęła (#1). Parametr `state` zawiera losowy kod zapisany także w ciasteczku `apos_oauth` (httponly, SameSite=Lax); w bazie trzymamy tylko jego skrót. Powrót z Allegro bez tego ciasteczka, ponowne użycie tego samego `state` oraz transakcja starsza niż 15 minut są odrzucane. Firma i konto pochodzą z zapisanej transakcji, nie z treści `state`.
- Nowa tabela `allegro_oauth_transactions` (migracja `20261107_0023`).

### Zmieniono

- W aplikacji Android konto Allegro podłącza się w przeglądarce – aplikacja otwiera Allegro poza WebView, więc powrót nie trafiłby do tej samej sesji. Ustawienia pokazują w aplikacji wyjaśnienie zamiast przycisku.

## [1.1.2] – 2026-11-07

### Poprawiono

- Tworzenie pierwszego administratora (`bootstrap`) sprawdza adres e-mail tymi samymi regułami co logowanie. Wcześniej dało się utworzyć konto, na które nie można się zalogować, a ponowna konfiguracja była już zablokowana.
- Testy backendu przerywają się, gdy `DATABASE_URL` aplikacji wskazuje inną bazę niż `POSTGRES_HOST`/`POSTGRES_DB` bazy testowej (#7).

## [1.1.1] – 2026-11-07

### Poprawiono

- Regulamin (`/terms`, `/regulamin`) otwiera się bez logowania – wcześniej nieudane odświeżenie sesji przekierowywało na stronę logowania.

## [1.1.0] – 2026-11-07

### Dodano

- Tryb `hosted`: pula 1000 zamówień na start dla nowych firm, potem darmowe 200 zamówień miesięcznie; firmy istniejące zachowują okres próbny.
- Pakiety roczne: zamówienie przez klienta, faktura w iFirmie lub numer wpisany ręcznie, oznaczanie płatności, wyższy pakiet od dnia opłaty i odnowienie od końca bieżącego.
- Przypomnienia e-mail i baner w panelu: przekroczenie limitu, propozycja wyższego pakietu, odnowienie i wygaśnięcie pakietu.
- Panel operatora „Zamówienia pakietów” oraz przychód z pakietów rocznych.

### Zmieniono

- Regulamin w wersji 2026-11-07 (pula startowa, pakiety roczne, płatności).
- Zadania harmonogramu z `misfire_grace_time`, żeby spóźniony przebieg nie był pomijany.

## [1.0.1] – 2026-11-06

### Poprawiono

- Tytuł karty przeglądarki bierze nazwę produktu z konfiguracji (`BRAND_PRODUCT_NAME`).

## [1.0.0] – 2026-11-06

Pierwsze wydanie open source.

### Dodano

- Samodzielną instalację z Compose i Caddy oraz konfigurację marki i adresów.
- Tryby `selfhosted` i `hosted`, konfigurację dostępną we frontendzie oraz CLI do zakładania instalacji jednej firmy.
- Integrację profit-by-ean z opcjonalnym odszyfrowaniem Financial Vault po stronie serwera, domyślnie wyłączonym.
- Testy izolacji firm i klasyfikacji tras oraz syntetyczne testy rozliczeń, zwrotów i dostaw.
- Konfigurowalny User-Agent Allegro.
- Walidację `SECRET_KEY` i logowanie administratora instalacji self-hosted.
- Limity przesyłanych plików.

### Poprawiono

- Bezpieczeństwo wylogowania i izolację danych w przeglądarce.

### Zmieniono

- Usunięto tryb testów na bazie produkcyjnej i starsze pomocnicze mechanizmy.
- Ograniczono wzorce mnożników SKU do właściwej firmy.
