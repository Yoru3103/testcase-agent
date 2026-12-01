import json
from collections import Counter
from pathlib import Path

from openpyxl import load_workbook


COLUMNS = ("case_id", "steps", "expected", "sdk_context")


def _text(cell) -> str:
    value = cell.value
    if isinstance(value, str) and cell.data_type != "f":
        return value.strip()
    return ""


def _write_json(path: Path, data: dict) -> None:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def import_cases(source: Path, sheet_name: str, out_dir: Path) -> dict:
    if source.suffix.lower() != ".xlsx":
        raise ValueError("请提供 .xlsx 格式的用例表")

    workbook = load_workbook(
        source, read_only=True, data_only=False, keep_links=False
    )
    try:
        if sheet_name not in workbook.sheetnames:
            raise ValueError(f"工作表不存在：{sheet_name}")
        sheet = workbook[sheet_name]
        if not hasattr(sheet, "iter_rows"):
            raise ValueError(f"请选择包含用例数据的工作表：{sheet_name}")

        rows = sheet.iter_rows()
        header = [_text(cell) for cell in next(rows, ())]
        invalid = [name for name in COLUMNS if header.count(name) != 1]
        if invalid:
            raise ValueError(f"表头缺失或重复：{', '.join(invalid)}")

        positions = {name: header.index(name) for name in COLUMNS}
        inputs = []
        for row_no, cells in enumerate(rows, start=2):
            if not any(cell.value is not None for cell in cells):
                continue
            fields = {
                name: _text(cells[index]) if index < len(cells) else ""
                for name, index in positions.items()
            }
            inputs.append((row_no, fields))
    finally:
        workbook.close()

    counts = Counter(fields["case_id"].casefold() for _, fields in inputs)
    cases_dir = out_dir / "cases"
    out_dir.mkdir(parents=True, exist_ok=False)
    cases_dir.mkdir()

    report_rows = []
    for row_no, fields in inputs:
        case_id = fields["case_id"]
        row = {"row": row_no, "case_id": case_id or None}
        issues = [f"{name} 需要填写文本" for name in COLUMNS if not fields[name]]
        if case_id and counts[case_id.casefold()] > 1:
            issues.append(f"用例 ID 重复：{case_id}")

        if issues:
            row.update(status="Need_Clarification", issues=issues)
        else:
            file = cases_dir / f"row-{row_no:04d}.json"
            case = {"case_id": case_id}
            for name in COLUMNS[1:]:
                case[name] = [
                    line.strip() for line in fields[name].splitlines() if line.strip()
                ]
            _write_json(file, case)
            row.update(status="ready", case_file=file.relative_to(out_dir).as_posix())

        report_rows.append(row)

    ready = sum(row["status"] == "ready" for row in report_rows)
    report_path = out_dir / "import-report.json"
    report = {
        "workbook": source.name,
        "sheet": sheet_name,
        "ready_count": ready,
        "needs_clarification_count": len(report_rows) - ready,
        "rows": report_rows,
    }
    _write_json(report_path, report)
    return {**report, "report_file": str(report_path.resolve())}