import io
import re
import tempfile
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
import pdfplumber
import streamlit as st


st.set_page_config(page_title="Messprotokoll Agent", layout="wide")


# -----------------------------
# Parsing logic
# -----------------------------
def to_float_de(value: str):
    if value is None:
        return None
    value = str(value).strip()
    if not value:
        return None
    value = value.replace(".", "").replace(",", ".")
    try:
        return float(value)
    except ValueError:
        return None


@st.cache_data(show_spinner=False)
def extract_header_metadata(page_text: str):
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
            metadata["temp_werkst"] = to_float_de(line.replace("0 ^Temp. Werkst.", "").strip())
        elif line == "Koeffizient":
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


def is_measurement_line(line: str) -> bool:
    line = line.strip()
    if not re.match(r"^\d+\s+", line):
        return False

    bad_starts = [
        "Seite", "Name ", "Bauteilname", "Auftragsnummer", "Auftrag", "Prüfer",
        "Zeit", "Bewertung", "Prüfplan", "Mess- ID", "Motornummer",
        "Zeichnungsnummer", "Revision", "Maschine", "Datum / Zeit", "Teile Ident",
        "Arbeitsgang", "Messgrund", "Anzahl Messwerte", "Palette", "DMC",
        "Bemerkung", "FACS_User",
    ]
    if any(line.startswith(x) for x in bad_starts):
        return False
    if "►" in line:
        return False
    if line.startswith("0 ^Temp. Werkst.") or line.startswith("Koeffizient") or line.startswith("Korrekturwert <µ/m>"):
        return False

    nums = re.findall(r"-?\d+,\d+", line)
    return len(nums) >= 4


def parse_measurement_line(line: str):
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
    if None in (messwert, nennmass, plus_tol, minus_tol):
        return None, None, None
    deviation = messwert - nennmass
    abs_deviation = abs(deviation)
    label = "okay" if minus_tol <= deviation <= plus_tol else "not okay"
    return deviation, abs_deviation, label


def get_feature_type(name: str):
    name = str(name)
    if ".Y" in name:
        return "Pos.Y"
    if ".Z" in name:
        return "Pos.Z"
    if name.startswith("Rundheit"):
        return "Rundheit"
    if name.startswith("Pos"):
        return "Pos"
    if "KC_F" in name:
        return "KC_F"
    if name.startswith("DM"):
        return "DM"
    return "Other"


def parse_pdf_to_dataframe(pdf_bytes: bytes) -> pd.DataFrame:
    rows = []
    with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
        tmp.write(pdf_bytes)
        tmp_path = tmp.name

    try:
        with pdfplumber.open(tmp_path) as pdf:
            global_meta = {}
            if pdf.pages:
                first_page_text = pdf.pages[0].extract_text() or ""
                global_meta = extract_header_metadata(first_page_text)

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
                        parsed["messwert"], parsed["nennmass"], parsed["plus_tol"], parsed["minus_tol"]
                    )
                    parsed["deviation"] = deviation
                    parsed["abs_deviation"] = abs_deviation
                    parsed["label"] = label
                    parsed["page"] = page_num
                    parsed.update(global_meta)
                    rows.append(parsed)
    finally:
        Path(tmp_path).unlink(missing_ok=True)

    df = pd.DataFrame(rows)
    if df.empty:
        return df

    df["tolerance_width"] = df["plus_tol"] - df["minus_tol"]
    df["distance_to_upper_limit"] = df["plus_tol"] - df["deviation"]
    df["distance_to_lower_limit"] = df["deviation"] - df["minus_tol"]
    df["feature_type"] = df["name"].astype(str).apply(get_feature_type)

    preferred_cols = [
        "zeichnungsnummer", "motornummer", "bauteilname", "revision", "datum_zeit",
        "maschine", "nest", "temp_werkst", "koeffizient", "korrekturwert_um",
        "page", "row_id", "name", "feature_type", "messwert", "nennmass",
        "plus_tol", "minus_tol", "pdf_deviation", "deviation", "abs_deviation",
        "label", "tolerance_width", "distance_to_upper_limit", "distance_to_lower_limit",
        "extra_col_from_pdf", "raw_line",
    ]
    return df[[c for c in preferred_cols if c in df.columns]]


def make_csv_download(df: pd.DataFrame) -> bytes:
    return df.to_csv(index=False, encoding="utf-8").encode("utf-8")


# -----------------------------
# UI
# -----------------------------
st.title("Messprotokoll → CSV + Visualization")
st.caption("Upload a Messprotokoll PDF, extract the dataset, inspect it, and download the CSV.")

with st.sidebar:
    st.header("How it works")
    st.write(
        "1. Upload one PDF.\n"
        "2. The app extracts measurement rows.\n"
        "3. It computes deviation-based labels.\n"
        "4. You get charts and CSV export."
    )
    st.info("This is a focused app now. Later you can make it more agentic with comparisons, anomaly summaries, and report generation.")

uploaded_file = st.file_uploader("Upload Messprotokoll PDF", type=["pdf"])

if uploaded_file is None:
    st.stop()

pdf_bytes = uploaded_file.read()

with st.spinner("Parsing PDF and building dataset..."):
    df = parse_pdf_to_dataframe(pdf_bytes)

if df.empty:
    st.error("No measurement rows were found in this PDF.")
    st.stop()

col1, col2, col3, col4 = st.columns(4)
col1.metric("Rows", len(df))
col2.metric("OK", int((df["label"] == "okay").sum()))
col3.metric("NOK", int((df["label"] == "not okay").sum()))
col4.metric("Feature types", int(df["feature_type"].nunique()))

st.subheader("Header metadata")
meta_cols = [
    "zeichnungsnummer", "motornummer", "bauteilname", "revision", "datum_zeit",
    "maschine", "nest", "temp_werkst", "koeffizient", "korrekturwert_um",
]
available_meta_cols = [c for c in meta_cols if c in df.columns]
meta_df = pd.DataFrame([df[available_meta_cols].iloc[0].to_dict()])
st.dataframe(meta_df, use_container_width=True)

st.subheader("Dataset preview")
st.dataframe(df, use_container_width=True, height=320)

st.download_button(
    "Download CSV dataset",
    data=make_csv_download(df),
    file_name=f"{Path(uploaded_file.name).stem}_dataset.csv",
    mime="text/csv",
)

st.subheader("Visualizations")

left, right = st.columns(2)

with left:
    fig1, ax1 = plt.subplots(figsize=(6, 4))
    label_counts = df["label"].value_counts()
    ax1.bar(label_counts.index, label_counts.values)
    ax1.set_title("Count of OK vs NOK")
    ax1.set_xlabel("Label")
    ax1.set_ylabel("Count")
    st.pyplot(fig1)

with right:
    fig2, ax2 = plt.subplots(figsize=(6, 4))
    for label in df["label"].dropna().unique():
        subset = df[df["label"] == label]
        ax2.hist(subset["abs_deviation"].dropna(), bins=20, alpha=0.6, label=label)
    ax2.set_title("Absolute Deviation Distribution")
    ax2.set_xlabel("abs_deviation")
    ax2.set_ylabel("Frequency")
    ax2.legend()
    st.pyplot(fig2)

left2, right2 = st.columns(2)

with left2:
    fig3, ax3 = plt.subplots(figsize=(6, 4))
    labels = sorted(df["label"].dropna().unique())
    grouped = [df[df["label"] == label]["deviation"].dropna() for label in labels]
    if grouped:
        ax3.boxplot(grouped, tick_labels=labels)
    ax3.set_title("Deviation by Label")
    ax3.set_xlabel("Label")
    ax3.set_ylabel("Deviation")
    st.pyplot(fig3)

with right2:
    fig4, ax4 = plt.subplots(figsize=(7, 4))
    cross = pd.crosstab(df["feature_type"], df["label"])
    cross.plot(kind="bar", stacked=True, ax=ax4)
    ax4.set_title("OK/NOK by Feature Type")
    ax4.set_xlabel("Feature Type")
    ax4.set_ylabel("Count")
    plt.xticks(rotation=30)
    st.pyplot(fig4)

with st.expander("Show quick summary"):
    st.write("Label counts")
    st.dataframe(df["label"].value_counts(dropna=False).rename_axis("label").reset_index(name="count"), use_container_width=True)

    st.write("Feature type x label")
    st.dataframe(pd.crosstab(df["feature_type"], df["label"]), use_container_width=True)
