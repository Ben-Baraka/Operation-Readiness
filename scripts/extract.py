"""Dump the Operational Readiness System Matrix into src/data/matrix.json."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import openpyxl

SRC = Path(r"c:\Users\benba\Downloads\Operational_Readiness_System_Matrix Rev1.xlsx")
OUT = Path(__file__).resolve().parents[1] / "src" / "data" / "matrix.json"


def cell(v):
    if v is None:
        return None
    if isinstance(v, dt.datetime):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


def sheet_rows(ws, header_row: int):
    headers = [cell(c.value) for c in ws[header_row]]
    rows = []
    for raw in ws.iter_rows(min_row=header_row + 1, values_only=True):
        values = [cell(v) for v in raw]
        if all(v in (None, "", "-") for v in values):
            continue
        # skip section titles / notes that don't look like data
        first = values[0]
        if isinstance(first, str) and first.upper().startswith(("HOW ", "RULE ", "EVALUATION", "THE GOLDEN", "TOTAL ")):
            continue
        rec = {}
        for h, v in zip(headers, values):
            if h is None or str(h).strip() == "":
                continue
            rec[str(h).strip()] = v
        if any(v not in (None, "", "-") for v in rec.values()):
            rows.append(rec)
    return rows


def col_list(ws, col: str, start: int = 5):
    out = []
    for row in range(start, (ws.max_row or start) + 1):
        v = cell(ws[f"{col}{row}"].value)
        if v in (None, "", "-"):
            continue
        out.append(v)
    return out


def kv_block(ws, start: int, end: int, key_col="A", val_col="B"):
    items = []
    for row in range(start, end + 1):
        k = cell(ws[f"{key_col}{row}"].value)
        v = cell(ws[f"{val_col}{row}"].value)
        if k is None:
            continue
        items.append({"item": k, "detail": v})
    return items


def main():
    wb = openpyxl.load_workbook(SRC, data_only=True)
    readme = wb["00_Read_Me"]
    pick = wb["16_Picklists"]
    score = wb["06_Risk_Scoring"]
    rcm = wb["07_RCM_Logic"]
    insp = wb["10_Inspection_Sheet"]
    rd_score = wb["12_Readiness_Score"]
    matching = wb["23_Matching_Ref"]
    mi = wb["25_MI_Template"]

    data = {
        "meta": {
            "title": cell(readme["A1"].value),
            "subtitle": cell(readme["A2"].value),
            "purpose": cell(readme["B5"].value),
            "engineeringUse": cell(readme["B6"].value),
            "developerUse": cell(readme["B7"].value),
            "colourLegend": cell(readme["B8"].value),
            "scoringConvention": cell(readme["B9"].value),
            "standards": cell(readme["B10"].value),
            "assumption": cell(readme["B11"].value),
            "index": sheet_rows(readme, 15),
            "librarySteps": sheet_rows(readme, 43),
        },
        "modules": sheet_rows(wb["01_Module_Map"], 4),
        "dataModel": sheet_rows(wb["02_Data_Model"], 4),
        "traceability": sheet_rows(wb["03_Traceability"], 4),
        "goldenThread": cell(wb["03_Traceability"]["A19"].value),
        "assets": sheet_rows(wb["04_Asset_Register"], 4),
        "fmeca": sheet_rows(wb["05_FMECA"], 4),
        "fmecaNotes": [
            cell(wb["05_FMECA"]["A18"].value),
            cell(wb["05_FMECA"]["A19"].value),
        ],
        "scoring": {
            "severity": sheet_rows(score, 5)[:5],
            "occurrence": [
                {
                    "Score": cell(score[f"A{r}"].value),
                    "Rating": cell(score[f"B{r}"].value),
                    "Expected frequency": cell(score[f"C{r}"].value),
                    "Failures per year": cell(score[f"D{r}"].value),
                }
                for r in range(14, 19)
            ],
            "detection": [
                {
                    "Score": cell(score[f"A{r}"].value),
                    "Rating": cell(score[f"B{r}"].value),
                    "Definition": cell(score[f"C{r}"].value),
                }
                for r in range(22, 27)
            ],
            "bands": sheet_rows(score, 29)[:4],
            "matrix": {
                "headers": [1, 2, 3, 4, 5],
                "rows": [
                    {"s": 5, "classes": ["C", "B", "A", "A", "A"]},
                    {"s": 4, "classes": ["D", "C", "B", "A", "A"]},
                    {"s": 3, "classes": ["D", "C", "C", "B", "B"]},
                    {"s": 2, "classes": ["D", "D", "C", "C", "B"]},
                    {"s": 1, "classes": ["D", "D", "D", "D", "C"]},
                ],
            },
            "note": cell(score["A42"].value),
        },
        "rcm": {
            "rules": sheet_rows(rcm, 4)[:8],
            "evalOrder": [cell(rcm[f"A{r}"].value) for r in range(15, 22)],
            "validation": cell(rcm["A23"].value),
        },
        "tasks": [r for r in sheet_rows(wb["08_Task_Library"], 4) if r.get("Task ID")],
        "actions": [r for r in sheet_rows(wb["09_Proactive_Actions"], 4) if str(r.get("Action ID", "")).startswith("A-")],
        "inspection": {
            "sheetId": cell(insp["B4"].value),
            "route": cell(insp["D4"].value),
            "frequency": cell(insp["B5"].value),
            "equipment": cell(insp["D5"].value),
            "reference": cell(insp["B7"].value),
            "duration": cell(insp["D7"].value),
            "checkpoints": [r for r in sheet_rows(insp, 9) if r.get("No.")],
            "completed": cell(insp["K26"].value),
            "compliance": cell(insp["K27"].value),
            "notes": [cell(insp["A29"].value), cell(insp["A30"].value)],
        },
        "readinessElements": [
            r for r in sheet_rows(wb["11_Readiness_Elements"], 4) if r.get("Element ID")
        ],
        "readinessScore": {
            "categories": [
                r
                for r in sheet_rows(rd_score, 4)
                if r.get("Readiness category") and r.get("Readiness category") != "OVERALL PLANT READINESS"
            ],
            "overall": next(
                (
                    r
                    for r in sheet_rows(rd_score, 4)
                    if r.get("Readiness category") == "OVERALL PLANT READINESS"
                ),
                None,
            ),
            "gates": sheet_rows(rd_score, 22)[:4],
            "notes": [cell(rd_score["A28"].value), cell(rd_score["A29"].value)],
        },
        "roles": sheet_rows(wb["13_Roles"], 4),
        "workflows": sheet_rows(wb["14_Workflows"], 4),
        "kpis": sheet_rows(wb["15_KPIs"], 4),
        "picklists": {
            str(pick.cell(4, c).value): col_list(pick, openpyxl.utils.get_column_letter(c))
            for c in range(1, pick.max_column + 1)
            if pick.cell(4, c).value
        },
        "backlog": sheet_rows(wb["17_Backlog"], 4),
        "libEquipment": sheet_rows(wb["18_Lib_Equipment"], 4),
        "libFailureModes": sheet_rows(wb["19_Lib_Failure_Modes"], 4),
        "libStrategy": sheet_rows(wb["20_Lib_Strategy"], 4),
        "libOpContext": sheet_rows(wb["21_Lib_Op_Context"], 4),
        "libActions": sheet_rows(wb["22_Lib_Actions"], 4),
        "matching": {
            "intro": [cell(matching["A1"].value), cell(matching["A2"].value)],
            "rows": sheet_rows(matching, 4),
        },
        "libInstructions": sheet_rows(wb["24_Lib_Instructions"], 4),
        "miTemplate": {
            "title": cell(mi["A1"].value),
            "rows": sheet_rows(mi, 4),
        },
    }

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {OUT} ({OUT.stat().st_size:,} bytes)")
    for k, v in data.items():
        if isinstance(v, list):
            print(f"  {k}: {len(v)}")
        elif isinstance(v, dict):
            print(f"  {k}: dict({len(v)})")


if __name__ == "__main__":
    main()
