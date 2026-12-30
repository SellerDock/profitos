# Integracje: Empik i Shopify

Obok Allegro ProfitOS pobiera sprzedaż z Empik Marketplace (Mirakl) i sklepów Shopify. Dane trafiają do tych samych widoków (dashboard, zamówienia, produkty, magazyn). Koszt zakupu jest wspólny dla kanałów i łączy się po SKU, więc najlepiej ustaw w Empiku i Shopify takie same SKU jak w Allegro.

Gdy SKU nie ma karty produktu, ProfitOS szuka jej po kodzie EAN oferty albo po samym SKU, jeśli jest kodem EAN. Zestawy (np. „2 x …”) pomija, a z kilku kart pojedynczego produktu wybiera jedyną z aktywną ofertą. Gdy nadal pasuje kilka kart, niczego nie zgaduje. W pozostałych przypadkach powstaje nowa karta, której koszt i stawkę VAT trzeba uzupełnić (Empik nie zawsze podaje VAT; domyślnie 23%). Najpierw zsynchronizuj Allegro, potem dodaj pozostałe kanały.

Konta dodajesz w **Ustawienia → Konta sprzedaży**. Klucze są sprawdzane przed zapisaniem, przechowywane w bazie w postaci zaszyfrowanej i nigdy nie są zwracane przez API. Klucz szyfrujący wynika z `SECRET_KEY`: po jego zmianie trzeba połączyć konta Empik i Shopify ponownie.

## Skąd wziąć klucze

### Empik

W panelu sprzedawcy otwórz **Moje konto → ustawienia użytkownika → Klucz API**, wygeneruj klucz i wklej go w formularzu.

### Shopify

Aplikacja z Dev Dashboard (zalecane):

1. Utwórz aplikację w Shopify Dev Dashboard.
2. Nadaj uprawnienia `read_orders`, `read_all_orders`, `read_products`.
3. Zainstaluj aplikację w swoim sklepie.
4. W formularzu podaj adres sklepu (`nazwa-sklepu.myshopify.com`), Client ID i Client Secret.

Zamiast tego możesz podać token Admin API istniejącej aplikacji niestandardowej (`shpat_…`) z tymi samymi uprawnieniami.

Bez `read_all_orders` Shopify udostępnia tylko zamówienia z ostatnich 60 dni.

## Co jest liczone

| | Empik | Shopify |
|---|---|---|
| Sprzedaż | pozycje od etapu wysyłki; anulowane i odrzucone nie są sprzedażą | zamówienia opłacone oraz realizowane za pobraniem; anulowane nie są sprzedażą |
| Prowizje i opłaty | prowizja Empik (brutto) | opłaty Shopify Payments, także od anulowanych zamówień (Shopify ich nie oddaje): koszt z datą zamówienia, bez sprzedaży, sztuk i kosztu towaru |
| Zwroty | zwroty i częściowe anulowania, wraz ze zwróconą prowizją | zwroty, także kwotowe |
| Oferty i stany | oferty sklepu | warianty produktów |

Zamówienia testowe Shopify są pomijane. Dane kupujących (nazwiska, adresy, e-maile) nie są pobierane z Shopify ani zapisywane z Empiku.

## Ograniczenia

- Zamówienia ze wszystkich kanałów liczą się do limitu zamówień pakietu (wersja hostowana).
- Nie ma kosztów kurierów.
- Nie ma abonamentu Empik ani innych pozycji z faktur Empiku.
- Opłaty PayU, Przelewy24 i innych zewnętrznych operatorów płatności nie są dostępne w API Shopify.
- Kwoty w walutach innych niż PLN są pomijane w wynikach.
- Shopify udostępnia bez `read_all_orders` tylko ostatnie 60 dni.
- Prowizja Empik jest liczona przy założeniu, że cena, ilość i `total_commission` pozycji nie są pomniejszane o zwroty, a zwroty są raportowane osobno. Sprawdzono to na prawdziwych zamówieniach z pełnym zwrotem (grudzień 2026); częściowe zwroty porównaj po pierwszym imporcie z panelem Empiku.
- Cena sztuki jest zaokrąglana do groszy, więc przy kilku sztukach suma może różnić się o kilka groszy.
- Zwrot towaru w Shopify z potrąceniem (np. opłata za zwrot) zdejmuje sprzedane sztuki i ich koszt, a przychód pomniejsza tylko o faktycznie oddane pieniądze. Gdy nie oddano żadnych pieniędzy (np. usunięcie nieopłaconych pozycji), odejmowana jest pełna wartość sztuk.

## Zmienne środowiskowe (opcjonalne)

- `EMPIK_API_BASE_URL` – domyślnie `https://marketplace.empik.com`.
- `SHOPIFY_API_VERSION` – domyślnie `2026-10`.
