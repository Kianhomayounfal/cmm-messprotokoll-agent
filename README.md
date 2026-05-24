# CMM Messprotokoll Agent

A Streamlit app that parses Zeiss CMM measurement reports (Messprotokolle),
extracts structured tolerance data, classifies measurements as OK/NOK,
and generates visualisations — all from a raw PDF upload.

## Features
- Automatic PDF parsing and data extraction from Zeiss CMM reports
- Deviation calculation and tolerance classification (OK / NOK)
- Interactive visualisations: OK/NOK distribution, deviation by feature type
- Header metadata extraction (part number, motor, revision, machine, temperature)
- One-click CSV export ready for ML pipelines

## Built for
Part of a broader manufacturing AI project at BRP Rotax focused on
pre-machining deviation prediction for CNC machined components.

## How to run

pip install streamlit pdfplumber pandas matplotlib
streamlit run messprotokoll_agent_app.py

## Files
- messprotokoll_agent_app.py — main Streamlit app
- Messprotokol_To_Csv.py — standalone PDF to CSV converter
- Visualization_Protkoll.py — standalone visualisation script

## Note
A Zeiss CMM Messprotokoll PDF is required to run the app.
Sample data is not included as it contains proprietary production data.
