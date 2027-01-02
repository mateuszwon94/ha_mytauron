from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import re


AMOUNT = r"-?\d+(?:[ ,.\u00a0]\d{3})*,\d+"
ROW = re.compile(
    rf"(?P<name>.+?)\s+(?P<quantity>-?\d+(?:,\d+)?)\s+(?P<unit>kWh|(?:zł/)?mc)\s+"
    rf"(?P<price>{AMOUNT})\s+(?P<net>{AMOUNT})\s+(?P<vat>\d+)\s+"
    rf"(?P<tax>{AMOUNT})\s+(?P<gross>{AMOUNT})(?=\s|$)", re.IGNORECASE
)
ROW_2024 = re.compile(
    rf"(?P<name>.+?)\s+(?P<unit>kWh|(?:zł/)?mc)\s+(?P<quantity>-?\d+(?:,\d+)?)\s+"
    rf"(?:(?:-?\d+(?:,\d+)?)\s+)?(?P<price>{AMOUNT})\s+(?P<net>{AMOUNT})\s+"
    rf"(?P<vat>\d+)\s+(?P<tax>{AMOUNT})\s+(?P<gross>{AMOUNT})(?=\s|$)", re.IGNORECASE
)
SECTION = re.compile(
    r"(?ims)^\s*Sprzedaż energii elektrycznej\s*$"
    r"(?P<sales>.*?)^\s*Razem za sprzedaż energii\s+(?P<sales_total>[^\n]+)"
    r"\s*^\s*Dystrybucja energii elektrycznej\s*$"
    r"(?P<distribution>.*?)^\s*Razem za dystrybucję energii\s+(?P<distribution_total>[^\n]+)"
)
SECTION_2024 = re.compile(
    r"(?ims)^\s*Rozliczenie Sprzedaży Energii Elektrycznej za okres[^\n]*\n"
    r"(?P<sales>.*?)^\s*Ogółem wartość\s*:\s*(?P<sales_total>[^\n]+)"
    r"\s*^\s*Rozliczenie opłat za usługi dystrybucji za okres[^\n]*\n"
    r"(?P<distribution>.*?)^\s*Ogółem wartość\s*:\s*(?P<distribution_total>[^\n]+)"
)
VARIABLE_NAMES = (
    "energia elektryczna czynna", "energia czynna", "składnik zmienny stawki sieciowej",
    "stawka jakościowa", "opłata oze", "opłata kogeneracyjna",
)
FIXED_NAMES = ("opłata mocowa", "stawka opłaty abonamentowej", "składnik stały stawki sieciowej",
               "stawka opłaty przejściowej", "opłata handlowa", "opłata abonamentowa")
LEGACY_VARIABLE_NAMES = ("energia elektryczna czynna", "opłata dystr. zm.", "opłata oze", "opłata kogeneracyjna")
LEGACY_FIXED_NAMES = ("opłata dystrybucyjna stała", "opłata przejściowa", "opłata mocowa", "opłata abonamentowa")
TARIFF_NAMES = {"całodobowa", "dzienna", "nocna", "szczytowa", "pozaszczytowa", "szczyt", "pozaszczyt"}
PAGE_BREAK = "\n\f\n"
LEGACY_SECTION = re.compile(
    r"(?ims)^\s*Sprzedaż energii\s*$\s*(?P<sales>.*?)"
    r"^\s*Dystrybucja energii\s*$\s*(?P<distribution>.*?)"
    r"^\s*Razem\s*$.*?^\s*Podsumowanie zużycia\s*$"
    r".*?^\s*w tym sprzedaż energii\s*$\s*(?P<sales_summary>.*?)"
    r"^\s*w tym dystrybucja energii\s*$\s*(?P<distribution_summary>.*?)^\s*Razem\s*$"
)


@dataclass(frozen=True)
class CostBreakdown:
    fixed: Decimal
    variable: Decimal
    sales: Decimal
    distribution: Decimal
    estimated_vat: bool = False


def parse_amount(value: str) -> Decimal:
    return Decimal(re.sub(r"[ .\u00a0]", "", value).replace(",", "."))


def extract_pdf_text(reader) -> str:
    return PAGE_BREAK.join(page.extract_text() or "" for page in reader.pages)


def continuation_rows(text: str) -> str | None:
    pages = text.split(PAGE_BREAK)
    first_header = re.split(r"Wartość\s+brutto\s*\(zł\)", pages[0], flags=re.IGNORECASE)
    if len(first_header) != 2:
        return None
    rows = [first_header[1]]
    for page in pages[1:]:
        header = re.search(r"(?im)^\s*Opis\s*/\s*strefa\b", page)
        if not header:
            return None
        preamble = page[:header.start()]
        if re.search(r"\b(?:kWh|(?:zł/)?mc)\s+-?\d", preamble, re.IGNORECASE):
            return None
        continuation_header = re.split(r"Wartość\s+brutto\s*\(zł\)", page[header.start():], flags=re.IGNORECASE)
        if len(continuation_header) != 2:
            return None
        rows.append(continuation_header[1])
    return "\n".join(rows)


def matches_charge(name: str, prefixes: tuple[str, ...]) -> bool:
    return any(name == prefix or any(name == f"{prefix} {tariff}" for tariff in TARIFF_NAMES)
               for prefix in prefixes)


def parse_section(text: str, section: str, row_pattern=ROW) -> tuple[Decimal, Decimal] | None:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    lines = [line for line in lines if not re.match(r"^(Szczegóły rozliczenia|Nazwa\b)", line, re.IGNORECASE)]
    remaining = " ".join(lines)
    fixed = Decimal(0)
    variable = Decimal(0)
    found = False
    previous_variable = False
    while remaining.strip():
        match = row_pattern.match(remaining.lstrip())
        if not match:
            return None
        name = " ".join(match["name"].lower().split())
        unit = match["unit"].lower().removeprefix("zł/")
        amount = parse_amount(match["gross"])
        variable_match = matches_charge(name, VARIABLE_NAMES)
        fixed_match = matches_charge(name, FIXED_NAMES)
        if unit == "kwh" and (variable_match or (previous_variable and name in TARIFF_NAMES)):
            variable += amount
            previous_variable = True
        elif fixed_match and unit == "mc":
            fixed += amount
            previous_variable = False
        else:
            return None
        found = True
        remaining = remaining.lstrip()[match.end():]
    return (fixed, variable) if found else None


def parse_legacy_section(text: str, section: str) -> tuple[Decimal, Decimal] | None:
    fixed = Decimal(0)
    variable = Decimal(0)
    current = None
    numbers = []
    found = False
    for line in [line.strip() for line in text.splitlines() if line.strip()] + ["END"]:
        normalized = " ".join(line.lower().split())
        variable_match = matches_charge(normalized, LEGACY_VARIABLE_NAMES)
        fixed_match = matches_charge(normalized, LEGACY_FIXED_NAMES)
        if variable_match or fixed_match or line == "END":
            if current is not None:
                if len(numbers) < 2:
                    return None
                if current == "variable":
                    variable += numbers[-1]
                else:
                    fixed += numbers[-1]
                found = True
            if fixed_match and section != "distribution":
                return None
            current = "variable" if variable_match else "fixed" if fixed_match else None
            numbers = []
        elif normalized == "całodobowa" and current == "variable" and not numbers:
            continue
        elif current is not None and re.fullmatch(r"[\d\s.,()ISO+\-]+", line, re.IGNORECASE):
            if re.fullmatch(AMOUNT, line):
                numbers.append(parse_amount(line))
        else:
            return None
    return (fixed, variable) if found else None


def extract_legacy_costs(text: str, gross_total: Decimal) -> set[CostBreakdown] | None:
    candidates = set()
    for match in LEGACY_SECTION.finditer(text):
        sales = parse_legacy_section(match["sales"], "sales")
        distribution = parse_legacy_section(match["distribution"], "distribution")
        sales_amounts = [parse_amount(value) for value in re.findall(AMOUNT, match["sales_summary"])]
        distribution_amounts = [parse_amount(value) for value in re.findall(AMOUNT, match["distribution_summary"])]
        if len(sales_amounts) != 3 or len(distribution_amounts) != 3:
            continue
        sales_net, sales_vat, sales_gross = sales_amounts
        distribution_net, distribution_vat, distribution_gross = distribution_amounts
        if sales_gross + distribution_gross != gross_total:
            continue
        if not sales or not distribution:
            return None
        if (sum(sales) != sales_net or sum(distribution) != distribution_net
                or sales_net + sales_vat != sales_gross
                or distribution_net + distribution_vat != distribution_gross):
            return None
        if (not sales_net and sales_vat) or (not distribution_net and distribution_vat):
            return None
        fixed_vat = Decimal(0)
        for (fixed, _variable), net, vat in ((sales, sales_net, sales_vat),
                                             (distribution, distribution_net, distribution_vat)):
            if net:
                fixed_vat += (vat * fixed / net).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        fixed_total = sales[0] + distribution[0] + fixed_vat
        candidates.add(CostBreakdown(fixed_total, gross_total - fixed_total,
                                     sales_gross, distribution_gross, estimated_vat=True))
    return candidates


def extract_costs(text: str, gross_total: Decimal) -> CostBreakdown | None:
    candidates = set()
    for match in (*SECTION.finditer(text), *SECTION_2024.finditer(text)):
        sales_amounts = re.findall(AMOUNT, match["sales_total"])
        distribution_amounts = re.findall(AMOUNT, match["distribution_total"])
        if len(sales_amounts) != 3 or len(distribution_amounts) != 3:
            continue
        sales_total = parse_amount(sales_amounts[-1])
        distribution_total = parse_amount(distribution_amounts[-1])
        if sales_total + distribution_total != gross_total:
            continue
        sales_text = match["sales"]
        distribution_text = match["distribution"]
        row_pattern = ROW
        if match.re is SECTION_2024:
            sales_header = re.split(r"Wartość\s+brutto\s*\(zł\)", sales_text, flags=re.IGNORECASE)
            distribution_rows = continuation_rows(distribution_text)
            if len(sales_header) != 2 or distribution_rows is None:
                return None
            sales_text = sales_header[1]
            distribution_text = distribution_rows
            row_pattern = ROW_2024
        sales = parse_section(sales_text, "sales", row_pattern)
        distribution = parse_section(distribution_text, "distribution", row_pattern)
        if not sales or not distribution or sum(sales) != sales_total or sum(distribution) != distribution_total:
            return None
        candidates.add(CostBreakdown(sales[0] + distribution[0], sales[1] + distribution[1],
                                     sales_total, distribution_total))
    if not candidates:
        candidates = extract_legacy_costs(text, gross_total)
    return next(iter(candidates)) if candidates is not None and len(candidates) == 1 else None


@dataclass(frozen=True)
class ProsumerSummary:
    """Net-billing settlement from the first page of an invoice."""

    gross: Decimal
    to_pay: Decimal
    deposit_used: Decimal
    imported: Decimal | None
    exported: Decimal | None


def extract_prosumer(text: str) -> ProsumerSummary | None:
    """Return the settlement of a prosumer invoice, or None unless its amounts add up."""
    def single(pattern):
        found = {parse_amount(value) for value in re.findall(rf"(?im)^\s*{pattern}\s*$", text)}
        return next(iter(found)) if len(found) == 1 else None

    energy = r"\s+(\d+(?:[ \u00a0]\d{3})*(?:,\d+)?)\s*kWh"
    gross = single(rf"3\. Wynik rozliczenia \(1\+2\)\s+({AMOUNT})\s*zł")
    deposit = single(rf"\d\. Rozliczenie depozytu (?:Nota nr \S+\s+)?\([\d+]+\)\s+({AMOUNT})\s*zł")
    to_pay = single(rf"Wartość za energię elektryczną i usługi dystrybucji Do zapłaty\s+({AMOUNT})\s*zł")
    if gross is None or deposit is None or to_pay is None or gross - deposit != to_pay:
        return None
    return ProsumerSummary(gross, to_pay, deposit, single("Pobrano z sieci" + energy),
                           single("Wprowadzono do sieci" + energy))


def average_price(costs: CostBreakdown | None, consumption: Decimal | None) -> Decimal | None:
    if costs is None or consumption is None or consumption <= 0:
        return None
    return (costs.variable / consumption).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)