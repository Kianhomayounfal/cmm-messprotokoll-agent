import re
import math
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
    value = value.strip().replace(".", "").replace(",", ".")
    try:
        return float(value)
    except ValueError:
        return None


def is_measurement_line(line: str) -> bool:
    """
    Keep only actual measurement rows.
    Good examples:
      136 KC_F DM9_54_E1 9,019 9,000 0,015 0,000 0,019 0,004
      1 Pos_DM9_54_E1.Y 0,029 0,000 0,100 -0,100 0,029
      2 Pos_DM9_54_E1.Z -16,515 -16,500 0,100 -0,100 -0,015
    """
    line = line.strip()

    # Must start with row number
    if not re.match(r"^\d+\s+", line):
        return False

    # Exclude obvious non-data lines
    bad_starts = [
        "Seite", "Name ", "Bauteilname", "Auftragsnummer", "Prüfer",
        "Zeit", "Bewertung", "Prüfplan", "Mess- ID"
    ]
    if any(line.startswith(x) for x in bad_starts):
        return False

    # Exclude section header lines
    if "►" in line:
        return False

    # Must contain several numeric fields at the end
    nums = re.findall(r"[-]?\d+,\d+", line)
    return len(nums) >= 4


def parse_measurement_line(line: str):
    """
    Parse row into:
    row_id, name, messwert, nennmass, plus_tol, minus_tol, pdf_dev, extra
    Handles rows with 5 numeric values and rows with 6 numeric values.
    """
    line = line.strip()

    # Row id
    m = re.match(r"^(\d+)\s+(.*)$", line)
    if not m:
        return None
    row_id = int(m.group(1))
    rest = m.group(2)

    # Find all German-decimal numbers
    num_matches = list(re.finditer(r"[-]?\d+,\d+", rest))
    if len(num_matches) < 4:
        return None

    # Name is everything before the first numeric value
    first_num_start = num_matches[0].start()
    name = rest[:first_num_start].strip()

    num_strings = [x.group(0) for x in num_matches]
    num_values = [to_float_de(x) for x in num_strings]

    # Typical cases:
    # 5 numbers: messwert, nennmass, +tol, -tol, deviation
    # 6 numbers: messwert, nennmass, +tol, -tol, something, deviation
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
    Calculate deviation and label.
    Rule:
      deviation = messwert - nennmass
      okay if deviation is within [minus_tol, plus_tol]
    This works for both:
      - unilateral tolerance (e.g. -Tol = 0.000)
      - bilateral tolerance (e.g. -Tol = -0.100)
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

    with pdfplumber.open(PDF_PATH) as pdf:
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

                rows.append(parsed)

    df = pd.DataFrame(rows)

    # Optional helper columns
    df["tolerance_width"] = df["plus_tol"] - df["minus_tol"]
    df["distance_to_upper_limit"] = df["plus_tol"] - df["deviation"]
    df["distance_to_lower_limit"] = df["deviation"] - df["minus_tol"]

    # Put columns in nicer order
    preferred_cols = [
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
    print(f"Saved {len(df)} rows to {CSV_PATH}")

    # Small summary
    print("\nLabel counts:")
    print(df["label"].value_counts(dropna=False))


if __name__ == "__main__":
    main()