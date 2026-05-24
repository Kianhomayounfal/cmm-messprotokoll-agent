import re
import pandas as pd
import pdfplumber


PDF_PATH = "Messprotokoll.pdf"
CSV_PATH = "messprotokoll_dataset.csv"


def to_float_de(value: str):
    """
    Convert German decimal strings like '9,019' or '-0,100' to float.
    Returns None if conversion fails.
    """
    if value is None:
        return None

    value = str(value).strip()
    if not value:
        return None

    # keep minus sign, convert German decimal comma to dot
    value = value.replace(".", "").replace(",", ".")
    try:
        return float(value)
    except ValueError:
        return None


def extract_header_metadata(page_text: str):
    """
    Extract global metadata from the first page header.
    Also extracts:
      - ^Temp. Werkst.
      - Koeffizient
      - Korrekturwert <µ/m>

    Important:
    If values are explicitly 'unbekannte Maschine' or 'unbekanntes Nest',
    they are kept as text in the dataset.
    """
    metadata = {
        "zeichnungsnummer": None,
        "motornummer": None,
        "bauteilname": None,
        "revision": None,
        "datum_zeit": None,
        "maschine": None,
        "nest": None,
        "temp_werkst": None,
        "koeffizient": None,
        "korrekturwert_um": None,
    }

    lines = [line.strip() for line in page_text.splitlines() if line.strip()]

    for i, line in enumerate(lines):
        if line.startswith("Zeichnungsnummer"):
            metadata["zeichnungsnummer"] = line.replace("Zeichnungsnummer", "").strip()

        elif line.startswith("Motornummer"):
            metadata["motornummer"] = line.replace("Motornummer", "").strip()

        elif line.startswith("Bauteilname"):
            metadata["bauteilname"] = line.replace("Bauteilname", "").strip()

        elif line.startswith("Revision"):
            metadata["revision"] = line.replace("Revision", "").strip()

        elif line.startswith("Datum / Zeit"):
            metadata["datum_zeit"] = line.replace("Datum / Zeit", "").strip()

        elif line.startswith("Maschine"):
            value = line.replace("Maschine", "").strip()
            metadata["maschine"] = value if value else None

        elif line == "Nest":
            found_nest = None
            for j in range(i + 1, min(i + 10, len(lines))):
                candidate = lines[j].strip()
                if not candidate or candidate == "Nest":
                    continue
                if "Nest" in candidate or "nest" in candidate:
                    found_nest = candidate
                    break
                if "unbekannt" in candidate.lower():
                    found_nest = candidate
                    break
            metadata["nest"] = found_nest

        elif line.startswith("0 ^Temp. Werkst."):
            value = line.replace("0 ^Temp. Werkst.", "").strip()
            metadata["temp_werkst"] = to_float_de(value)

        elif line == "Koeffizient":
            # first valid decimal number after this line
            for j in range(i + 1, min(i + 6, len(lines))):
                candidate = lines[j].strip()
                if re.fullmatch(r"-?\d+,\d+", candidate):
                    metadata["koeffizient"] = to_float_de(candidate)
                    break

        elif line.startswith("Korrekturwert <µ/m>"):
            value = line.replace("Korrekturwert <µ/m>", "").strip()
            if value:
                metadata["korrekturwert_um"] = to_float_de(value)
            else:
                for j in range(i + 1, min(i + 4, len(lines))):
                    candidate = lines[j].strip()
                    if re.fullmatch(r"-?\d+(,\d+)?", candidate):
                        metadata["korrekturwert_um"] = to_float_de(candidate)
                        break

    return metadata


def is_measurement_line(line: str):
    """
    Keep only actual measurement rows.

    Examples:
      136 KC_F DM9_54_E1 9,019 9,000 0,015 0,000 0,019 0,004
      1 Pos_DM9_54_E1.Y 0,029 0,000 0,100 -0,100 0,029
      2 Pos_DM9_54_E1.Z -16,515 -16,500 0,100 -0,100 -0,015
    """
    line = line.strip()

    # must start with row number
    if not re.match(r"^\d+\s+", line):
        return False

    # exclude obvious non-measurement lines
    bad_starts = [
        "Seite",
        "Name ",
        "Bauteilname",
        "Auftragsnummer",
        "Auftrag",
        "Prüfer",
        "Zeit",
        "Bewertung",
        "Prüfplan",
        "Mess- ID",
        "Motornummer",
        "Zeichnungsnummer",
        "Revision",
        "Maschine",
        "Datum / Zeit",
        "Teile Ident",
        "Arbeitsgang",
        "Messgrund",
        "Anzahl Messwerte",
        "Palette",
        "DMC",
        "Bemerkung",
        "FACS_User",
    ]
    if any(line.startswith(x) for x in bad_starts):
        return False

    # exclude section headers
    if "►" in line:
        return False

    # exclude special first measurements, handled separately as metadata
    if line.startswith("0 ^Temp. Werkst."):
        return False
    if line.startswith("Koeffizient"):
        return False
    if line.startswith("Korrekturwert <µ/m>"):
        return False

    # must contain enough decimal values
    nums = re.findall(r"-?\d+,\d+", line)
    return len(nums) >= 4


def parse_measurement_line(line: str):
    """
    Parse row into:
    row_id, name, messwert, nennmass, plus_tol, minus_tol, pdf_dev, extra

    Handles:
    - 5 numeric values: messwert, nennmass, +tol, -tol, deviation
    - 6 numeric values: messwert, nennmass, +tol, -tol, extra, deviation
    """
    line = line.strip()

    m = re.match(r"^(\d+)\s+(.*)$", line)
    if not m:
        return None

    row_id = int(m.group(1))
    rest = m.group(2)

    num_matches = list(re.finditer(r"-?\d+,\d+", rest))
    if len(num_matches) < 4:
        return None

    first_num_start = num_matches[0].start()
    name = rest[:first_num_start].strip()

    num_strings = [x.group(0) for x in num_matches]
    num_values = [to_float_de(x) for x in num_strings]

    messwert = nennmass = plus_tol = minus_tol = pdf_dev = extra_col = None

    if len(num_values) == 5:
        messwert, nennmass, plus_tol, minus_tol, pdf_dev = num_values
    elif len(num_values) >= 6:
        messwert, nennmass, plus_tol, minus_tol, extra_col, pdf_dev = num_values[:6]
    else:
        return None

    return {
        "row_id": row_id,
        "name": name,
        "messwert": messwert,
        "nennmass": nennmass,
        "plus_tol": plus_tol,
        "minus_tol": minus_tol,
        "pdf_deviation": pdf_dev,
        "extra_col_from_pdf": extra_col,
        "raw_line": line,
    }


def classify_row(messwert, nennmass, plus_tol, minus_tol):
    """
    deviation = messwert - nennmass
    okay if deviation is within [minus_tol, plus_tol]
    """
    if None in (messwert, nennmass, plus_tol, minus_tol):
        return None, None, None

    deviation = messwert - nennmass
    abs_deviation = abs(deviation)

    if minus_tol <= deviation <= plus_tol:
        label = "okay"
    else:
        label = "not okay"

    return deviation, abs_deviation, label


def main():
    rows = []
    global_meta = {}

    with pdfplumber.open(PDF_PATH) as pdf:
        if len(pdf.pages) > 0:
            first_page_text = pdf.pages[0].extract_text() or ""
            global_meta = extract_header_metadata(first_page_text)

        print("GLOBAL META:", global_meta)

        for page_num, page in enumerate(pdf.pages, start=1):
            text = page.extract_text()
            if not text:
                continue

            for line in text.splitlines():
                if not is_measurement_line(line):
                    continue

                parsed = parse_measurement_line(line)
                if not parsed:
                    continue

                deviation, abs_deviation, label = classify_row(
                    parsed["messwert"],
                    parsed["nennmass"],
                    parsed["plus_tol"],
                    parsed["minus_tol"],
                )

                parsed["deviation"] = deviation
                parsed["abs_deviation"] = abs_deviation
                parsed["label"] = label
                parsed["page"] = page_num

                # add header metadata to every row
                parsed.update(global_meta)

                rows.append(parsed)

    df = pd.DataFrame(rows)

    if df.empty:
        print("No measurement rows found.")
        return

    # helper columns
    df["tolerance_width"] = df["plus_tol"] - df["minus_tol"]
    df["distance_to_upper_limit"] = df["plus_tol"] - df["deviation"]
    df["distance_to_lower_limit"] = df["deviation"] - df["minus_tol"]

    preferred_cols = [
        "zeichnungsnummer",
        "motornummer",
        "bauteilname",
        "revision",
        "datum_zeit",
        "maschine",
        "nest",
        "temp_werkst",
        "koeffizient",
        "korrekturwert_um",
        "page",
        "row_id",
        "name",
        "messwert",
        "nennmass",
        "plus_tol",
        "minus_tol",
        "pdf_deviation",
        "deviation",
        "abs_deviation",
        "label",
        "tolerance_width",
        "distance_to_upper_limit",
        "distance_to_lower_limit",
        "extra_col_from_pdf",
        "raw_line",
    ]

    df = df[[c for c in preferred_cols if c in df.columns]]

    df.to_csv(CSV_PATH, index=False, encoding="utf-8")
    print(f"\nSaved {len(df)} rows to {CSV_PATH}")

    print("\nExtracted top metadata:")
    print(df[[
        "zeichnungsnummer",
        "motornummer",
        "bauteilname",
        "revision",
        "datum_zeit",
        "maschine",
        "nest",
        "temp_werkst",
        "koeffizient",
        "korrekturwert_um"
    ]].iloc[0])

    print("\nCheck top special values:")
    print(df[["temp_werkst", "koeffizient", "korrekturwert_um"]].head())

    print("\nLabel counts:")
    print(df["label"].value_counts(dropna=False))


if __name__ == "__main__":
    main()