"""Reuse the course data loader and validator. Only load the reviewed checker."""
from contextlib import contextmanager
import csv
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

CHECKER = "07_驗收工具/check_schedule.py"
CHECKSUM = "2a017fd735b95958e74adf8755caa2b7ea9a4218ccd64016ede6ed6deddd1e0d"
MANUAL = "02_工單與排程/現況人工排程_20261214-20261227.csv"


@contextmanager
def dataset(archive):
    with TemporaryDirectory() as directory, ZipFile(archive) as z:
        if sha256(z.read(CHECKER)).hexdigest() != CHECKSUM:
            raise ValueError("課程檢核器版本不同，請確認內容再更新 course.py 的 SHA-256。")
        root = Path(directory)
        for member in z.namelist():
            if member == CHECKER or member.endswith((".csv", ".xlsx")):
                z.extract(member, root)
        spec = spec_from_file_location("course_checker", root / CHECKER)
        checker = module_from_spec(spec)
        spec.loader.exec_module(checker)
        yield checker, checker.read_schedule(root / MANUAL)


def export(checker, data, rows, folder, name, base=None, at=None, *, quiet=False):
    """Score the serialized CSV so timestamps and quantities match the deliverable."""
    path = folder / f"{name}.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["機台", "工單編號", "料號", "數量", "換線開始", "生產開始", "生產結束"])
        for r in sorted(rows, key=lambda b: (b["press"], b["ps"])):
            cs = "" if r["cs"] is None else checker.ts(r["cs"])
            writer.writerow([r["press"], r["order"], r["sku"], r["qty"], cs,
                             checker.ts(r["ps"]), checker.ts(r["pe"])])
    violations, kpi, orders = checker.check(data, checker.read_schedule(path), base, at)
    report = {"KPI": kpi, "違規": violations}
    (folder / f"{name}_kpi.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    orders.to_csv(folder / f"{name}_orders.csv", index=False, encoding="utf-8-sig")
    if violations:
        raise ValueError(f"{name} 未通過課程檢核，請查看 {name}_kpi.json。{violations[:2]}")
    if not quiet:
        print(name, kpi, flush=True)
    return kpi
