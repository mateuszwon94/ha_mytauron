# Mój Tauron dla Home Assistant

<img src="custom_components/tauron/brand/icon.png" alt="Logo TAURON" width="96" align="right">

[![Wydanie](https://img.shields.io/github/v/release/mateuszwon94/ha_mytauron?label=wydanie)](https://github.com/mateuszwon94/ha_mytauron/releases/latest)
[![Licencja](https://img.shields.io/github/license/mateuszwon94/ha_mytauron?label=licencja)](LICENSE)

Salda, płatności i faktury z portalu [Mój TAURON](https://moj.tauron.pl) w Twoim Home Assistant. Zobaczysz, ile i do kiedy masz zapłacić, ile energii obejmuje ostatnia faktura i z czego składa się jej kwota.

**Co zyskujesz:**

- 💰 saldo, zaległości i termin następnej płatności
- 🧾 ostatnią fakturę ze zużyciem i okresem rozliczeniowym
- 📊 podział kosztów na część stałą i zmienną oraz sprzedaż i dystrybucję
- 📈 historię wartości ze starych faktur na wykresach sensorów
- 🏠 obsługę wielu płatników i punktów poboru na jednym koncie
- 🔒 dostęp tylko do odczytu: integracja niczego nie opłaca ani nie zmienia na koncie

> [!NOTE]
> To nieoficjalna integracja, niezwiązana z firmą TAURON. Korzysta ze strony `moj.tauron.pl`, więc zmiany w portalu mogą wymagać jej aktualizacji.

## Instalacja

Potrzebujesz konta w portalu [Mój TAURON](https://moj.tauron.pl). Integracja powstała i była rozwijana na Home Assistant 2026.11.3.

### Marketplace (zalecane, Home Assistant 2026.11 lub nowszy)

[![Otwórz to repozytorium w Marketplace w swoim Home Assistant.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=mateuszwon94&repository=ha_mytauron&category=integration)

1. Kliknij przycisk powyżej i otwórz stronę integracji w swoim Home Assistant.
2. Zainstaluj integrację.
3. Jeśli Home Assistant poprosi o restart, uruchom go ponownie.

<details>
<summary>Przycisk nie działa? Dodaj repozytorium ręcznie</summary>

1. Przejdź do **Ustawienia** > **Marketplace**.
2. W prawym górnym rogu wybierz dodawanie z linku (**Add from link**).
3. Wklej `https://github.com/mateuszwon94/ha_mytauron` i potwierdź. Home Assistant może poprosić o połączenie z kontem GitHub.
4. Znajdź **Mój Tauron** na liście i zainstaluj.

</details>

### Ręcznie

1. Pobierz kod źródłowy (**Source code**) z [najnowszego wydania](https://github.com/mateuszwon94/ha_mytauron/releases/latest) i rozpakuj go.
2. Skopiuj cały katalog `custom_components/tauron` do `/config/custom_components/tauron`.
3. Uruchom ponownie Home Assistant.

## Konfiguracja

[![Dodaj integrację Mój Tauron do swojego Home Assistant.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=tauron)

1. Kliknij przycisk powyżej albo przejdź do **Ustawienia** > **Urządzenia oraz usługi** > **Dodaj integrację** i wyszukaj **Mój Tauron**.
2. Podaj login i hasło do portalu Mój TAURON. Zaznacz **Pobierz historię faktur**, jeśli chcesz uzupełnić wykresy danymi ze starych faktur.
3. Gotowe. Pierwsze pobieranie może chwilę potrwać, bo integracja analizuje faktury PDF.

Dane odświeżają się **co 6 godzin**. Interwał zmienisz w opcjach integracji (minimum to 1 godzina), a przycisk **Wymuś odświeżenie** pobiera dane od razu.

Po zmianie hasła lub loginu użyj opcji ponownej konfiguracji w menu integracji. Encje i ich historia zostaną zachowane.

## Dostępne dane

Każdy płatnik i każdy punkt poboru to osobne urządzenie w Home Assistant. Sensory oznaczone ⚪ są domyślnie wyłączone; włączysz je w ustawieniach encji.

### Płatnik

| Sensor | Opis |
| --- | --- |
| Saldo | Saldo całkowite |
| Saldo przeterminowane, bieżące i razem | Zaległości, bieżące należności i ich suma |
| Należności i odsetki ⚪ | Składniki każdego z powyższych sald |
| Następna płatność i jej termin | Ile i do kiedy zapłacić |
| Liczba otwartych faktur | Faktury oczekujące na rozliczenie |
| Kwota otwartych dokumentów | Łączna kwota do zapłaty |
| Nieprzeczytane wiadomości konta | Wspólne dla całego konta |

### Punkt poboru

| Sensor | Opis |
| --- | --- |
| Numer punktu poboru | Numer PPE |
| Adres, medium, taryfa, moc umowna, numer licznika ⚪ | Dane punktu poboru |
| Ostatnia faktura | Kwota brutto, u prosumenta przed odjęciem depozytu; pozostałe dane faktury są w atrybutach |
| Data ostatniej faktury | Data wystawienia |
| Zużycie na ostatniej fakturze | Zużycie w kWh |
| Początek, koniec i liczba dni okresu faktury | Okres rozliczeniowy odczytany z PDF |
| Część stała i część zmienna | Opłaty niezależne i zależne od zużycia |
| Sprzedaż i dystrybucja | Podział kwoty na energię i jej dostarczenie |
| Średnia cena zmienna energii | Część zmienna na 1 kWh |
| Numer, status, typ, termin płatności, kwota netto, sposób rozliczenia VAT ⚪ | Szczegóły ostatniej faktury |
| Do zapłaty po depozycie, zużyty depozyt, energia oddana ⚪ | Rozliczenie prosumenta (net-billing) z faktury |
| Ostatnia korekta: kwota, data, numer i numer korygowanej faktury ⚪ | Najnowsza faktura korygująca |

## Historia faktur

Integracja może pobrać wszystkie faktury z archiwum i uzupełnić nimi wykresy sensorów. Każda wartość obowiązuje od dnia wystawienia faktury do wystawienia następnej.

- **Przy dodawaniu integracji:** zaznacz **Pobierz historię faktur**.
- **W istniejącej integracji:** włącz to samo pole w jej opcjach.
- **Ponownie, na żądanie:** w **Narzędzia deweloperskie** > **Akcje** uruchom **Importuj historię faktur** (`tauron.import_history`). Akcja analizuje wszystkie faktury od nowa i poprawia zapisane wartości. Użyj jej po aktualizacji, która poprawia odczyt faktur, albo po włączeniu kolejnego sensora.

Import działa w tle, a przy kilkudziesięciu fakturach trwa zwykle kilka minut. Starsze dane zobaczysz w panelu **Historia** po wybraniu dłuższego okresu.

Historię mają włączone sensory liczbowe punktu poboru: kwoty, zużycie, liczba dni, koszty, średnia cena i kwota korekty. Numery, statusy i daty jej nie mają, bo Home Assistant przechowuje długoterminowo tylko liczby. Faktury, której nie da się odczytać lub przypisać do jednego punktu, import nie uwzględnia.

## Zapisywanie faktur PDF

Integracja może zapisywać nowe faktury i korekty do wybranego folderu, na przykład na dysku sieciowym (NAS). Domyślnie jest to wyłączone.

1. Dysk sieciowy dodaj w **Ustawienia** > **System** > **Pamięć masowa**, z zastosowaniem „Multimedia”. Pojawi się jako `/media/nazwa`.
2. W opcjach integracji zaznacz **Zapisuj faktury PDF do folderu**, a w następnym kroku wybierz folder i datę, od której zapisywać faktury. Na dysku sieciowym użyj podfolderu, np. `/media/nazwa/prad`: gdy dysk się odłączy, podfolder zniknie i faktury nie trafią na dysk lokalny.

Pliki mają nazwy takie jak `2026-01 Tauron E_AB_123456_0003_26.pdf`. Faktura, której numer jest już w nazwie dowolnego pliku PDF w folderze, jest pomijana. Gdy folder jest niedostępny, integracja pokazuje wpis w **Naprawach** i ponawia próbę przy następnym odświeżeniu, a sensory działają dalej.

## Przykład: przypomnienie o płatności

Automatyzacja wysyła powiadomienie o 9:00, gdy do terminu płatności zostały najwyżej 3 dni. Podmień nazwy encji na swoje; znajdziesz je na stronie urządzenia płatnika.

```yaml
alias: Przypomnienie o rachunku za prąd
triggers:
  - trigger: time
    at: "09:00:00"
conditions:
  - condition: template
    value_template: >-
      {% set termin = states('sensor.NASTEPNA_PLATNOSC_TERMIN') | as_datetime(none) %}
      {{ termin is not none and 0 <= (termin.date() - now().date()).days <= 3 }}
actions:
  - action: persistent_notification.create
    data:
      title: Rachunek za prąd
      message: >-
        Do zapłaty {{ states('sensor.NASTEPNA_PLATNOSC') }} zł,
        termin: {{ states('sensor.NASTEPNA_PLATNOSC_TERMIN') }}.
```

## Najczęstsze pytania

<details>
<summary>Dlaczego część sensorów faktury ma stan „nieznany”?</summary>

Integracja pokazuje tylko dane, których jest pewna. Wartość jest nieznana, gdy:

- faktury nie da się przypisać do dokładnie jednego punktu poboru,
- PDF ma nierozpoznany układ albo suma pozycji nie zgadza się z kwotą faktury,
- w PDF jest więcej niż jeden możliwy okres rozliczeniowy.

Koszty, których nie udało się odczytać, są sprawdzane ponownie po dobie.

</details>

<details>
<summary>Czy podział kosztów jest dokładny?</summary>

Tak, jeśli VAT jest podany przy każdej pozycji faktury. Na starszych fakturach bywa podany tylko zbiorczo i wtedy części stała i zmienna są szacowane. Atrybut `vat_method` ma w takim przypadku wartość `estimated`, a dla dokładnych danych `direct`.

</details>

<details>
<summary>Czy korekty zmieniają dane ostatniej faktury?</summary>

Nie. Korekty mają osobne sensory i nie są doliczane do ostatniej faktury ani jej kosztów.

</details>

<details>
<summary>Gdzie są przechowywane moje dane?</summary>

W Twoim Home Assistant. Login i hasło są w konfiguracji integracji, a sesja i wyniki analizy faktur w katalogu `.storage`. Pliki PDF nie są zapisywane, chyba że włączysz to w opcjach. Integracja łączy się bezpośrednio z portalem TAURON. Chroń kopie zapasowe Home Assistant, bo zawierają te dane.

</details>

<details>
<summary>Jak zgłosić problem?</summary>

[Utwórz zgłoszenie](https://github.com/mateuszwon94/ha_mytauron/issues) i dołącz wersję Home Assistant, wersję integracji oraz błąd z **Ustawienia** > **System** > **Logi**. Przed wysłaniem usuń login, numery faktur, numery PPE i adresy.

</details>

## Skrypty pomocnicze

Tymczasowe skrypty do sprawdzania danych na komputerze, **niepotrzebne do działania integracji**. Wymagają Pythona 3.14. Pobierz repozytorium i w jego katalogu uruchom w PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe .\scripts\show_invoice.py
```

| Skrypt | Co robi | Przydatne opcje |
| --- | --- | --- |
| `smoke_test.py` | Sprawdza logowanie, salda i pobieranie faktury PDF | |
| `show_invoice.py` | Pokazuje szczegóły i koszty najnowszej faktury | `--number NUMER` wybiera inną fakturę |
| `summarize_invoices.py` | Wyświetla tabelę z 5 ostatnich faktur | `--limit 0` pokazuje wszystkie |
| `inspect_invoice_ppe.py` | Sprawdza dopasowanie faktur do punktów poboru, bez danych osobowych | `--limit 0` sprawdza wszystkie |

Przy kilku płatnikach dodaj `--payer NUMER` do `show_invoice.py` lub `summarize_invoices.py`.

> [!WARNING]
> Skrypty pytają o login i hasło, ale ich nie zapisują. Zapisują za to sesję w `.cache/tauron/session.json`. Daje ona dostęp do konta, więc usuń ten plik po zakończeniu. Nie udostępniaj wyników, bo mogą zawierać dane osobowe i finansowe.

<details>
<summary>Dla programistów</summary>

Testy działają bez połączenia z portalem:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

Integracja zawiera własną kopię pypdf 6.21.4 w `custom_components/tauron/_vendor`, aby nie kolidować z integracjami, które wymagają innej wersji. Aby ją zaktualizować:

```powershell
python -m pip download --no-deps pypdf==WERSJA
python scripts/vendor_pypdf.py PLIK_WHEEL
```

</details>

## Podziękowania i licencja

Integracja korzysta z bibliotek [tauron-api](https://github.com/grelade/tauron-api) i [pypdf](https://github.com/py-pdf/pypdf). Kod jest dostępny na [licencji MIT](LICENSE), a dołączona kopia pypdf na [licencji BSD](custom_components/tauron/_vendor/pypdf/LICENSE). TAURON i jego logo są znakami towarowymi ich właściciela.
